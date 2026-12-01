"""Voice on every change, and a fake reviewer before go or allow."""

import os
from datetime import datetime, timezone

from shipgate.preinstall import evaluate
from shipgate.reviewer import LABEL, review_answer
from tests.say import reason_text
from tests.test_preinstall import NOW, safe_npm


def _suspicious(client):
    return client.post(
        "/api/v1/install/check",
        json={
            "package_name": "lodahs",
            "version": "9.9.9",
            "published_at": "2026-11-30T12:00:00+00:00",
            "publisher": "new-user",
            "previous_publisher": "lodash-team",
            "scripts": {"postinstall": "node -e console.log(1)"},
            "file_names": ["binding.gyp"],
            "dependencies": [],
            "codeowners": "* @payments-reviewers @security-reviewers",
        },
    ).json()


def test_vague_answer_asks_a_follow_up(client):
    opened = _suspicious(client)
    spoken = client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={"text": "just needed it", "artefact_sha256": opened["artefact_sha256"]},
    ).json()
    assert spoken["accepted"] is False
    assert spoken["reviewer"]["verdict"] == "ask_follow_up"
    assert spoken["reviewer"]["scores"]["clarity"] == 0
    assert "concrete sentence" in spoken["reviewer"]["question"]
    assert "Not Gemini" in spoken["reviewer"]["label"]
    assert spoken["reviewer"]["live_gemini"] is False
    viewed = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
    assert "concrete sentence" in viewed["session"]["prompt"]
    assert viewed["page"]["sent"] is False
    assert viewed["page"]["transport"] == "fake"


def test_mismatched_reason_asks_a_follow_up(client):
    opened = _suspicious(client)
    spoken = client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={
            "text": "I need the logging dashboard because the charts are clearer and I accept the risk.",
            "artefact_sha256": opened["artefact_sha256"],
        },
    ).json()
    assert spoken["reviewer"]["verdict"] == "ask_follow_up"
    assert spoken["reviewer"]["scores"]["consistency"] == 0
    assert "does not match" in spoken["reviewer"]["question"]


def test_good_answer_passes_and_is_on_the_comment(client):
    opened = _suspicious(client)
    viewed = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
    spoken = client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={"text": reason_text(viewed), "artefact_sha256": opened["artefact_sha256"]},
    ).json()
    assert spoken["accepted"] is True
    assert spoken["reviewer"]["verdict"] == "pass"
    assert spoken["reviewer"]["live_gemini"] is False
    assert spoken["reviewer"]["label"] == LABEL
    record = client.get(f"/api/v1/gates/{opened['gate_id']}").json()["review_record"]
    assert record["reviewer"]["verdict"] == "pass"
    assert record["exact_hash"] == opened["artefact_sha256"]
    comment = client.get(f"/api/v1/gates/{opened['gate_id']}/review-comment").json()
    assert comment["sent"] is False
    assert comment["transport"] == "off"
    assert "Not Gemini" in comment["body"]
    assert "pass" in comment["body"]


def test_go_before_review_is_refused(client):
    opened = _suspicious(client)
    before = client.get(f"/api/v1/gates/{opened['gate_id']}").json()["status"]
    spoken = client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={"text": "go", "artefact_sha256": opened["artefact_sha256"]},
    ).json()
    assert spoken["accepted"] is False
    assert spoken["reason"] == "reviewer has not passed"
    assert client.get(f"/api/v1/gates/{opened['gate_id']}").json()["status"] == before


def test_two_failed_answers_escalate(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_IDENTITY", "fake")
    opened = _suspicious(client)
    from shipgate.store import store

    store.get_gate(opened["gate_id"]).codeowners = "* @payments-reviewers @security-reviewers"
    first = client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={"text": "just needed it", "artefact_sha256": opened["artefact_sha256"]},
        headers={"x-shipgate-test-principal": "payments-reviewers"},
    ).json()
    assert first["reviewer"]["verdict"] == "ask_follow_up"
    second = client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={"text": "just needed it", "artefact_sha256": opened["artefact_sha256"]},
        headers={"x-shipgate-test-principal": "payments-reviewers"},
    ).json()
    assert second["reviewer"]["verdict"] == "escalate"
    assert second["reviewer"]["escalated_to"] == "security-reviewers"
    still = client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={"text": "go", "artefact_sha256": opened["artefact_sha256"]},
    ).json()
    assert still["accepted"] is False
    assert still["reason"] == "reviewer has not passed"
    viewed = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
    assert any(event["kind"] == "reviewer.verdict" and event["payload"]["verdict"] == "escalate" for event in viewed["audit_events"])


def test_silence_after_a_follow_up_does_not_allow(client):
    opened = _suspicious(client)
    client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={"text": "just needed it", "artefact_sha256": opened["artefact_sha256"]},
    )
    quiet = client.post(f"/api/v1/voice/{opened['session_id']}/silence").json()
    assert quiet["status"] != "clear"
    viewed = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
    assert viewed["decision"] != "allow"
    assert any(event["kind"] == "reviewer.silence" for event in viewed["audit_events"])


def test_live_reviewer_switch_does_not_dial(monkeypatch):
    monkeypatch.setenv("SHIPGATE_REVIEWER", "gemini")
    result = review_answer("I need this change for lodahs and I accept the risk.", {"package": "lodahs", "findings": []})
    assert result["live_gemini"] is False
    assert "Not Gemini" in result["label"]
    assert os.environ["SHIPGATE_REVIEWER"] == "gemini"


def test_maven_go_cargo_and_oci_fixtures():
    maven = safe_npm()
    maven["ecosystem"] = "maven"
    maven["package_name"] = "com.example:example-widget"
    maven["resolved"] = "https://repo1.maven.org/maven2/com/example/example-widget/1.3.0/example-widget-1.3.0.jar"
    assert evaluate(maven, NOW)["decision"] == "allow"
    outside = dict(maven)
    outside["resolved"] = "git+https://example.invalid/widget.git"
    assert evaluate(outside, NOW)["decision"] != "allow"

    gradle = dict(maven)
    gradle["ecosystem"] = "gradle"
    gradle["resolved"] = "https://plugins.gradle.org/m2/com/example/example-widget/1.3.0/example-widget-1.3.0.jar"
    assert evaluate(gradle, NOW)["decision"] == "allow"

    go = safe_npm()
    go["ecosystem"] = "go"
    go["package_name"] = "example.com/widget"
    go["resolved"] = "https://proxy.golang.org/example.com/widget/@v/v1.3.0.zip"
    assert evaluate(go, NOW)["decision"] == "allow"

    cargo = safe_npm()
    cargo["ecosystem"] = "cargo"
    cargo["resolved"] = "https://static.crates.io/crates/example-widget/example-widget-1.3.0.crate"
    assert evaluate(cargo, NOW)["decision"] == "allow"

    image = safe_npm()
    image["ecosystem"] = "oci"
    image["package_name"] = "example.invalid/widget"
    image["resolved"] = "example.invalid/widget@sha256:" + "c" * 64
    assert evaluate(image, NOW)["decision"] == "allow"
    latest = dict(image)
    latest["resolved"] = "example.invalid/widget:latest"
    report = evaluate(latest, datetime(2026, 12, 1, tzinfo=timezone.utc))
    source = next(item for item in report["checks"] if item["id"] == "6")
    assert source["decision"] == "block"


def test_install_wait_blocks_on_timeout():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "scripts" / "shipgate_install.py"
    spec = importlib.util.spec_from_file_location("shipgate_install", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.wait_for_decision(lambda: {"decision": "hold", "status": "awaiting"}, 0) == 3
    assert module.decide({"decision": "allow", "review_record": {"reviewer": {"verdict": "pass"}}}) == "allow"
