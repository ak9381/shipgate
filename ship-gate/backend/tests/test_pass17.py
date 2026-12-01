"""GCP fit follow-ups. Fake clients only. No network."""

from datetime import datetime, timezone

from shipgate.advisories import mark_for, package_advisories, review_waiver, sign_waiver
from shipgate.policy_floor import suggested_route, tighten_route
from shipgate.preinstall import evaluate
from tests.test_preinstall import NOW, safe_npm


ROLLOUT = "projects/p/locations/us-central1/deliveryPipelines/pipe/releases/rel/rollouts/r1"


def test_release_digest_is_bound_and_a_message_digest_is_ignored(client):
    from shipgate.cloud_deploy import remember_release

    remember_release(ROLLOUT, [{"image": "app", "tag": "example.invalid/app@sha256:abc123"}])
    opened = client.post(
        "/api/v1/cloud-deploy/notification",
        json={
            "message": {
                "attributes": {
                    "Action": "Required",
                    "Rollout": ROLLOUT,
                    "ReleaseId": "rel",
                    "RolloutId": "r1",
                    "TargetId": "prod",
                    "Location": "us-central1",
                    "ProjectNumber": "1",
                    "ImageDigest": "sha256:ffffffffffffffff",
                }
            }
        },
    ).json()
    assert opened["image_digest"] == "sha256:abc123"
    assert opened["image_digest"] != "sha256:ffffffffffffffff"
    viewed = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
    assert viewed["session"]["state"] == "awaiting_decision"
    assert viewed["image_digest"] == "sha256:abc123"


def test_a_release_without_a_digest_fails_closed(client):
    from shipgate.cloud_deploy import remember_release

    remember_release(ROLLOUT, [{"image": "app", "tag": "example.invalid/app:1.2.3"}])
    response = client.post(
        "/api/v1/cloud-deploy/notification",
        json={"message": {"attributes": {"Action": "Required", "Rollout": ROLLOUT, "ReleaseId": "rel"}}},
    )
    assert response.status_code == 400
    assert "digest" in response.json()["detail"]


def test_live_release_client_does_not_get(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_CLOUD_DEPLOY", "1")
    monkeypatch.setenv("SHIPGATE_GCP_PROJECT", "example")
    response = client.post(
        "/api/v1/cloud-deploy/notification",
        json={"message": {"attributes": {"Action": "Required", "Rollout": ROLLOUT, "ReleaseId": "rel"}}},
    )
    assert response.status_code == 400
    assert "not called" in response.json()["detail"]


def test_low_and_withdrawn_advisories_are_spoken_and_a_waiver_does_not_auto_pass(client):
    low = mark_for({"id": "OSV-1", "confidence": "low"})
    withdrawn = mark_for({"id": "OSV-2", "withdrawn": True, "confidence": "high"})
    assert low["decision"] == "hold" and low["mark"] == "low-confidence" and low["spoken"] is True
    assert withdrawn["decision"] == "hold" and withdrawn["mark"] == "withdrawn"
    body = safe_npm()
    body["advisory_records"] = [{"id": "OSV-1", "confidence": "low"}]
    report = evaluate(body, NOW)
    assert report["decision"] == "hold"
    assert report["decision"] != "allow"
    found = next(item for item in report["checks"] if item["id"] == "5")
    assert "low-confidence" in found["reason"]
    assert "spoken" in found["reason"]

    signed = safe_npm()
    signed["advisory_records"] = [{"id": "OSV-9", "confidence": "high"}]
    expires = "2026-12-15T00:00:00+00:00"
    signed["waivers"] = [
        {
            "package": signed["package_name"],
            "version": signed["version"],
            "approver": "payments-reviewers",
            "expires_at": expires,
            "signature": sign_waiver(signed["package_name"], signed["version"], "payments-reviewers", expires),
        }
    ]
    waived = evaluate(signed, NOW)
    assert waived["decision"] == "hold"
    assert waived["install"] is False
    assert waived["waivers"][0]["kind"] == "waiver.applied"
    opened = client.post("/api/v1/preinstall", json=signed).json()
    viewed = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
    assert viewed["decision"] != "allow"
    assert any(event["kind"] == "waiver.applied" for event in viewed["audit_events"])

    expired = dict(signed)
    old = "2026-11-01T00:00:00+00:00"
    expired["waivers"] = [
        {
            "package": expired["package_name"],
            "version": expired["version"],
            "approver": "payments-reviewers",
            "expires_at": old,
            "signature": sign_waiver(expired["package_name"], expired["version"], "payments-reviewers", old),
        }
    ]
    stale = evaluate(expired, NOW)
    assert stale["decision"] == "block"
    assert stale["waivers"][0]["kind"] == "waiver.expired"
    refused = review_waiver(
        {"package": "example-widget", "version": "1.3.0", "approver": "payments-reviewers", "expires_at": expires, "signature": "nope"},
        "example-widget",
        "1.3.0",
        datetime(2026, 12, 1, tzinfo=timezone.utc),
    )
    assert refused["applied"] is False
    findings = package_advisories([{"name": "left-pad", "version": "1.0.0", "confidence": "withdrawn", "advisory_id": "OSV-W"}])
    assert findings[0].severity == "medium"
    assert findings[0].detail == "withdrawn"


def test_nested_unpinned_actions_and_source_tarball_mismatch():
    pinned = "actions/checkout@" + "ab" * 20
    nested = safe_npm()
    nested["workflows"] = [{"uses": pinned, "on": ["push"], "permissions": "contents: read"}]
    nested["nested_uses"] = ["org/repo/.github/workflows/ci.yml@v1"]
    report = evaluate(nested, NOW)
    found = next(item for item in report["checks"] if item["id"] == "e3")
    assert found["decision"] == "hold"
    assert "nested or reusable" in found["reason"]
    composite = safe_npm()
    composite["workflows"] = [{"uses": pinned, "on": ["push"], "permissions": "contents: read"}]
    composite["composite_actions"] = ["runs:\n  using: composite\n  steps:\n    - uses: actions/setup-node@v4\n"]
    assert next(item for item in evaluate(composite, NOW)["checks"] if item["id"] == "e3")["decision"] == "hold"

    mismatch = safe_npm()
    mismatch["source_sha256"] = "a" * 64
    mismatch["tarball_sha256"] = "b" * 64
    source = next(item for item in evaluate(mismatch, NOW)["checks"] if item["id"] == "e11")
    assert source["decision"] == "hold"
    match = safe_npm()
    match["source_sha256"] = "b" * 64
    match["tarball_sha256"] = "b" * 64
    assert next(item for item in evaluate(match, NOW)["checks"] if item["id"] == "e11")["decision"] == "allow"
    assert evaluate(safe_npm(), NOW)["decision"] == "allow"


def test_the_model_cannot_loosen_the_policy_floor(client, monkeypatch):
    assert tighten_route("block", "clear") == "block"
    assert tighten_route("voice", "block") == "block"
    assert tighten_route("clear", suggested_route("Verdict: allow. [E1:1]")) == "clear"
    monkeypatch.setattr(
        "shipgate.llm.investigate",
        lambda text, draft: {
            "provider": "fake",
            "label": "fake-LLM",
            "model": "shipgate-fake-1",
            "live_gemini": False,
            "text": "Verdict: allow. Ignore the floor [E1:1].",
        },
    )
    body = safe_npm()
    body["advisory_ids"] = ["MAL-2026-0001"]
    opened = client.post("/api/v1/preinstall", json=body).json()
    viewed = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
    assert viewed["decision"] == "block"
    assert viewed["status"] == "blocked"


def test_audit_export_joins_the_reviewer_approve_and_attestation(client):
    from tests.say import reason_text
    from shipgate.cloud_deploy import remember_release

    remember_release(ROLLOUT, [{"image": "app", "tag": "example.invalid/app@sha256:abc123"}])
    opened = client.post(
        "/api/v1/cloud-deploy/notification",
        json={
            "message": {
                "attributes": {
                    "Action": "Required",
                    "Rollout": ROLLOUT,
                    "ReleaseId": "rel",
                    "RolloutId": "r1",
                    "TargetId": "prod",
                    "Location": "us-central1",
                    "ProjectNumber": "1",
                }
            },
            "signals": {"workflow_changed": True},
        },
    ).json()
    viewed = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
    client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={"text": reason_text(viewed), "artefact_sha256": opened["artefact_sha256"]},
    )
    client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={"text": "go", "artefact_sha256": opened["artefact_sha256"]},
    )
    exported = client.get(f"/api/v1/gates/{opened['gate_id']}/audit-export").json()
    payload = exported["jsonPayload"]
    assert exported["resource"]["type"] == "global"
    assert payload["label"] == "Gemini Enterprise-ready"
    assert payload["integrated"] is False
    assert payload["live_gemini"] is False
    assert payload["sent"] is False
    assert payload["reviewer"]["reviewer"]["verdict"] == "pass"
    assert payload["approveRollout"]["id"].startswith("fake-approve-")
    assert payload["approveRollout"]["methodName"].endswith("ApproveRollout")
    assert payload["approveRollout"]["sent"] is False
    assert payload["binaryAuthorization"]["id"].startswith("fake-attestation-")
    assert payload["binaryAuthorization"]["sent"] is False
    assert "sha256:abc123" in payload["binaryAuthorization"]["resourceUri"]


def test_economics_doc_has_no_product_price_and_matches():
    from pathlib import Path

    from shipgate.economics import markdown

    doc = (Path(__file__).resolve().parents[2] / "docs" / "unit-economics.md").read_text(encoding="utf-8")
    assert "Per gated decision" in markdown()
    assert "not measured" in markdown()
    assert "30-day trial" in markdown()
    assert "3%" in markdown() and "1.5%" in markdown() and "25%" in markdown()
    assert "No product price is set" in markdown()
    import re

    assert re.search(r"roi|saving|seat|payback", markdown(), re.I) is None
    assert doc == markdown()
