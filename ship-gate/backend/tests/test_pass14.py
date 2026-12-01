from tests.say import say_reason
"""Shield offer and Gemini Enterprise-ready governance. Both stay local."""

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FINDING = {
    "rule_id": "EXAMPLE-2026-0001",
    "severity": "high",
    "summary": "example advisory with no fixed version",
    "no_fix": True,
    "fixed_in": [],
}


def _open(client):
    return client.post(
        "/api/v1/install/check",
        json={"package_name": "demo-payments", "version": "0.1.0", "scripts": {}, "dependencies": [], "file_names": []},
    ).json()


def test_shield_blocks_the_attack_and_passes_normal_traffic():
    from shipgate.shield import ATTACK, NORMAL, decide, offer, template_for

    rule = template_for(FINDING)
    assert decide(rule, ATTACK) == "block"
    assert decide(rule, NORMAL) == "pass"
    built = offer(FINDING, now=1_000.0)
    assert built is not None
    assert built["tests"]["ok"] is True
    assert len(built["sha256"]) == 64


def test_a_fixed_advisory_is_not_offered():
    from shipgate.shield import offer

    fixed = dict(FINDING)
    fixed["fixed_in"] = ["1.2.3"]
    fixed["no_fix"] = False
    assert offer(fixed, now=1.0) is None


def test_load_it_requires_the_shield_hash_and_silence_does_not_load(client):
    opened = _open(client)
    offered = client.post(f"/api/v1/gates/{opened['gate_id']}/shields/offer", json=FINDING).json()
    digest = offered["shield"]["sha256"]
    say_reason(client, opened['session_id'], "0" * 64)
    wrong = client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={"text": "load it", "artefact_sha256": "0" * 64},
    ).json()
    assert wrong["accepted"] is False
    assert wrong["reason"] == "shield hash does not match"
    stayed = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
    assert stayed["shields"][0]["loaded"] is False
    assert stayed["status"] == opened["status"]

    other = _open(client)
    client.post(f"/api/v1/gates/{other['gate_id']}/shields/offer", json=FINDING)
    client.post(f"/api/v1/voice/{other['session_id']}/silence")
    quiet = client.get(f"/api/v1/gates/{other['gate_id']}").json()
    assert quiet["shields"][0]["state"] == "not_loaded"
    assert quiet["shields"][0]["loaded"] is False
    assert any(event["kind"] == "shield.not_loaded" for event in quiet["audit_events"])

    say_reason(client, opened['session_id'], digest)
    loaded = client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={"text": "load it", "artefact_sha256": digest, "speaker": "akash-k-raju"},
    ).json()
    assert loaded["accepted"] is True
    assert loaded["shipped"] is False
    after = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
    assert after["shields"][0]["loaded"] is True
    assert after["status"] == opened["status"]
    assert any(event["kind"] == "shield.loaded" for event in after["audit_events"])


def test_shield_is_removed_when_a_fix_ships_or_the_ttl_ends(client):
    opened = _open(client)
    offered = client.post(f"/api/v1/gates/{opened['gate_id']}/shields/offer", json=FINDING).json()
    expires = offered["shield"]["expires_at"]
    removed = client.post(
        f"/api/v1/gates/{opened['gate_id']}/shields/retire",
        json={"fixed_versions": ["9.9.9"]},
    ).json()
    assert removed["removed"]
    viewed = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
    assert viewed["shields"][0]["state"] == "removed"
    assert any(event["kind"] == "shield.removed" for event in viewed["audit_events"])

    second = _open(client)
    client.post(f"/api/v1/gates/{second['gate_id']}/shields/offer", json=FINDING)
    client.post(f"/api/v1/gates/{second['gate_id']}/shields/retire", json={"now": expires + 10})
    aged = client.get(f"/api/v1/gates/{second['gate_id']}").json()
    assert aged["shields"][0]["removed_reason"] == "ttl"


def test_approver_policy_refuses_a_speaker_who_is_not_listed(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_APPROVER_POLICY", "1")
    monkeypatch.setenv("SHIPGATE_IDENTITY", "fake")
    opened = _open(client)
    gate = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
    from shipgate.store import store

    store.get_gate(opened["gate_id"]).codeowners = "* @payments-reviewers"
    say_reason(client, opened['session_id'], opened["artefact_sha256"])
    refused = client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={"text": "Go.", "artefact_sha256": opened["artefact_sha256"], "speaker": "payments-reviewers"},
        headers={"x-shipgate-test-principal": "stranger"},
    ).json()
    assert refused["accepted"] is False
    assert refused["reason"] == "policy_refused"
    assert client.get(f"/api/v1/gates/{opened['gate_id']}").json()["status"] == gate["status"]
    say_reason(client, opened['session_id'], opened["artefact_sha256"])
    allowed = client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={"text": "Go.", "artefact_sha256": opened["artefact_sha256"], "speaker": "stranger"},
        headers={"x-shipgate-test-principal": "@payments-reviewers"},
    ).json()
    assert allowed["accepted"] is True
    review = client.get("/api/v1/audit/review", params={"gate_id": opened["gate_id"]}).json()
    assert review["gemini_enterprise_api"] is False
    assert any(name.lstrip("@") == "payments-reviewers" for name in review["release"]["who_spoke"])
    assert review["release"]["chain_ok"] is True


def test_enterprise_status_is_ready_not_integrated(client):
    body = client.get("/api/v1/governance/enterprise").json()
    assert body["integrated"] is False
    assert body["registered"] is False
    assert body["label"] == "Gemini Enterprise-ready"
    assert body["licensing"] == "to confirm"
    script = subprocess.run(["sh", str(ROOT / "deploy" / "register-gemini-enterprise.sh")], capture_output=True, text=True)
    assert script.returncode == 2
    agent = subprocess.run(["sh", str(ROOT / "deploy" / "agent-engine.sh")], capture_output=True, text=True)
    assert agent.returncode == 2
