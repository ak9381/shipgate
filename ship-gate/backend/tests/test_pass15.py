from tests.say import say_reason
"""Release-decision adapter. Live Cloud Deploy and Binary Authorization calls stay off."""

from pathlib import Path

import pytest
from fastapi import HTTPException

ROOT = Path(__file__).resolve().parents[3]


def _note(digest: str = "sha256:abc123", signals: dict | None = None) -> dict:
    from shipgate.cloud_deploy import remember_release

    rollout = "projects/p/locations/us-central1/deliveryPipelines/pipe/releases/rel/rollouts/r1"
    remember_release(rollout, [{"image": "app", "tag": "example.invalid/app@" + digest}])
    body = {
        "message": {
            "attributes": {
                "Action": "Required",
                "Rollout": rollout,
                "ReleaseId": "rel",
                "RolloutId": "r1",
                "TargetId": "prod",
                "Location": "us-central1",
                "ProjectNumber": "1",
            }
        }
    }
    if signals:
        body["signals"] = signals
    return body


def test_unsigned_non_loopback_is_refused_when_the_secret_is_unset(monkeypatch):
    from shipgate.main import _require_hmac

    monkeypatch.delenv("SHIPGATE_CI_HMAC_SECRET", raising=False)
    _require_hmac(b"{}", None, "testclient")
    with pytest.raises(HTTPException) as raised:
        _require_hmac(b"{}", None, "203.0.113.9")
    assert raised.value.status_code == 401


def test_clean_release_still_asks_the_phone_and_risky_asks_with_the_full_why(client):
    clean = client.post("/api/v1/cloud-deploy/notification", json=_note()).json()
    assert clean["tier"]["tier"] == "clean"
    assert clean["tier"]["phone"] is True
    assert clean["sent"] is False
    viewed = client.get(f"/api/v1/gates/{clean['gate_id']}").json()
    assert viewed["session"]["state"] == "awaiting_decision"
    assert "nothing risky found" in viewed["session"]["prompt"]
    assert any(event["kind"] == "tier.recorded" for event in viewed["audit_events"])

    voice = client.post(
        "/api/v1/cloud-deploy/notification",
        json=_note(signals={"workflow_changed": True}),
    ).json()
    assert voice["tier"]["tier"] == "risky"
    assert voice["tier"]["phone"] is True
    asked = client.get(f"/api/v1/gates/{voice['gate_id']}").json()
    assert asked["session"]["state"] == "awaiting_decision"
    assert "workflow" in asked["session"]["prompt"]


def test_spoken_go_uses_the_principal_and_a_fake_approve(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_IDENTITY", "fake")
    opened = client.post(
        "/api/v1/cloud-deploy/notification",
        json=_note(signals={"workflow_changed": True}),
    ).json()
    client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={
            "text": "I need this change for prod. I accept the risk. Findings: workflow.",
            "artefact_sha256": opened["artefact_sha256"],
        },
        headers={"x-shipgate-test-principal": "payments-reviewers"},
    )
    say_reason(client, opened['session_id'], opened["artefact_sha256"])
    spoken = client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={"text": "Go.", "artefact_sha256": opened["artefact_sha256"], "speaker": "someone-else"},
        headers={"x-shipgate-test-principal": "payments-reviewers"},
    ).json()
    assert spoken["accepted"] is True
    viewed = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
    assert viewed["attestation"]["sent"] is False
    assert viewed["attestation"]["transport"] == "fake"
    assert viewed["attestation"]["principal"] == "payments-reviewers"
    assert any(event["kind"] == "clouddeploy.approve" and event["payload"]["sent"] is False for event in viewed["audit_events"])
    review = client.get("/api/v1/audit/review", params={"gate_id": opened["gate_id"]}).json()
    assert "payments-reviewers" in review["release"]["who_spoke"]


def test_canary_stop_and_silence_fail_and_break_glass_needs_two_people(monkeypatch):
    from shipgate.cloud_deploy import break_glass, verify_canary

    assert verify_canary("stop") == 1
    assert verify_canary("silence") == 1
    assert verify_canary("") == 1
    assert verify_canary("go") == 0
    monkeypatch.delenv("SHIPGATE_BREAK_GLASS", raising=False)
    assert break_glass(["a", "b"], "plane down")["ok"] is False
    monkeypatch.setenv("SHIPGATE_BREAK_GLASS", "1")
    assert break_glass(["a"], "plane down")["ok"] is False
    opened = break_glass(["a", "b"], "plane down")
    assert opened["ok"] is True
    assert opened["sent"] is False
    assert "local override" in opened["marked"]


def test_new_install_script_allow_entry_is_held():
    from datetime import datetime, timezone

    from tests.test_preinstall import safe_npm
    from shipgate.preinstall import evaluate

    body = safe_npm()
    body["script_allow"] = ["left-pad"]
    body["previous_script_allow"] = []
    report = evaluate(body, datetime(2026, 12, 1, tzinfo=timezone.utc))
    found = next(item for item in report["checks"] if item["id"] == "e10")
    assert found["decision"] == "hold"
    assert "new install-script allow-list entry" in found["reason"]


def test_repo_workflows_are_pinned():
    from shipgate.preinstall import repo_workflow_report

    report = repo_workflow_report(ROOT)
    assert report["decision"] == "allow", report["reason"]
