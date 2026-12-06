"""Demo releases take an answer from an unpaired laptop. CI releases still need the paired phone.

Production runs with SHIPGATE_DEVICE_AUTH=1. Before this change the console's own demo ("Try a release now",
"Answer on this laptop") got 401 "phone is not paired" on every answer. Owner decision, 6 Dec 2026: a gate
opened by the built-in demo line (POST /api/v1/talk, fixture service) may be answered without a paired phone.
The answer has no principal and the audit says so. A gate opened by the signed CI webhook, a Cloud Deploy
notification, an install or anything unknown keeps the 401.
"""

from __future__ import annotations

import pytest

from shipgate.store import store
from tests.say import say_reason

KEY = "k" * 48


@pytest.fixture()
def paired_mode(monkeypatch):
    monkeypatch.setenv("SHIPGATE_DEVICE_AUTH", "1")
    monkeypatch.setenv("SHIPGATE_DEVICE_KEY", KEY)


def _demo(client) -> tuple[str, str, str]:
    """The console's path: POST /api/v1/talk, then answer on gate.session_id."""
    opened = client.post("/api/v1/talk", json={"text": "ship demo-payments"})
    assert opened.status_code == 200, opened.text
    body = opened.json()
    gate = body["gate"]
    return body["gate_id"], gate["session_id"], gate["artefact_sha256"]


def _ci(client) -> tuple[str, str, str]:
    """A CI gate that even borrows the demo service name. Its kind is ci, so it is never a demo."""
    opened = client.post("/api/v1/ci/webhook", json={"repo": "demo-payments", "files": {"README.md": "x"}})
    assert opened.status_code == 200, opened.text
    body = opened.json()
    assert body["kind"] == "ci"
    return body["id"], body["session_id"], body["artefact_sha256"]


def _typed(client, sid: str, text: str, sha: str):
    return client.post(f"/api/v1/voice/{sid}/utterance", json={"text": text, "artefact_sha256": sha, "channel": "typed"})


def test_demo_gate_takes_an_unpaired_laptop_answer(client, paired_mode):
    gid, sid, sha = _demo(client)
    reason = say_reason(client, sid, sha)
    assert reason.status_code == 200, reason.text
    assert reason.json()["accepted"] is True
    go = _typed(client, sid, "go", sha)
    assert go.status_code == 200, go.text
    assert go.json()["accepted"] is True, go.json()
    assert store.get_session(sid).state == "bound"
    # No principal is invented for the laptop.
    assert not store.get_session(sid).principal


def test_demo_answer_is_marked_in_the_audit(client, paired_mode):
    gid, sid, sha = _demo(client)
    say_reason(client, sid, sha)
    _typed(client, sid, "go", sha)
    events = client.get(f"/api/v1/gates/{gid}").json()["audit_events"]
    marks = [e["payload"] for e in events if e["kind"] == "voice.unpaired_demo"]
    assert len(marks) == 2
    assert all(mark["principal"] == "" and mark["device"] == "unpaired" for mark in marks)
    assert {mark["route"] for mark in marks} == {"utterance"}
    go = [e["payload"] for e in events if e["kind"] == "voice.decision" and e["payload"].get("intent") == "go"]
    assert go and not go[-1].get("speaker")


def test_ci_gate_still_needs_the_paired_phone(client, paired_mode):
    gid, sid, sha = _ci(client)
    before = client.get(f"/api/v1/gates/{gid}").json()["status"]
    response = say_reason(client, sid, sha)
    assert response.status_code == 401
    assert "not paired" in response.json()["reason"]
    assert _typed(client, sid, "go", sha).status_code == 401
    gate = client.get(f"/api/v1/gates/{gid}").json()
    assert gate["status"] == before
    assert gate["session"]["state"] != "bound"
    assert not [e for e in gate["audit_events"] if e["kind"] == "voice.unpaired_demo"]


def test_unknown_session_is_refused(client, paired_mode):
    response = client.post("/api/v1/voice/no-such-session/utterance", json={"text": "go"})
    assert response.status_code == 401


def test_widen_on_a_ci_gate_needs_the_paired_phone(client, paired_mode):
    gid, sid, _sha = _ci(client)
    response = client.post(f"/api/v1/gates/{gid}/tools/widen", headers={"X-Shipgate-Voice-Session": sid})
    assert response.status_code == 401
    # A demo session id cannot carry a CI gate's widen through.
    _dgid, demo_sid, _dsha = _demo(client)
    crossed = client.post(f"/api/v1/gates/{gid}/tools/widen", headers={"X-Shipgate-Voice-Session": demo_sid})
    assert crossed.status_code == 401
    assert client.post(f"/api/v1/gates/{gid}/tools/widen").status_code == 401


def test_predicate_is_narrow(client, paired_mode):
    from shipgate.policy import approver_allows
    from shipgate.services import is_demo_gate

    dgid, _dsid, _dsha = _demo(client)
    cgid, _csid, _csha = _ci(client)
    assert is_demo_gate(store.get_gate(dgid)) is True
    assert is_demo_gate(store.get_gate(cgid)) is False
    assert is_demo_gate(None) is False
    # A missing or unlisted speaker is still refused on a CI gate. A demo gate ships nothing, so any paired
    # phone may answer it (review 6 Dec 2026, I1).
    assert approver_allows(store.get_gate(cgid), None, "go")[0] is False
    assert approver_allows(store.get_gate(cgid), "mallory", "go")[0] is False
    assert approver_allows(store.get_gate(dgid), "mallory", "go")[0] is True
    for kind in ("ci", "cloud_deploy", "preinstall", "install"):
        gate = store.get_gate(dgid)
        saved = gate.kind
        gate.kind = kind
        try:
            assert is_demo_gate(gate) is False
        finally:
            gate.kind = saved
    gate = store.get_gate(dgid)
    saved = gate.repo
    gate.repo = "chai-shop"
    try:
        assert is_demo_gate(gate) is False
    finally:
        gate.repo = saved


def test_pairing_off_is_unchanged(client, monkeypatch):
    monkeypatch.delenv("SHIPGATE_DEVICE_AUTH", raising=False)
    gid, sid, sha = _demo(client)
    assert say_reason(client, sid, sha).status_code == 200
    cgid, csid, csha = _ci(client)
    assert say_reason(client, csid, csha).status_code == 200
    for gate_id in (gid, cgid):
        events = client.get(f"/api/v1/gates/{gate_id}").json()["audit_events"]
        assert not [e for e in events if e["kind"] == "voice.unpaired_demo"]


# Owner decision, 6 Dec 2026 (night): judges without the Android app hear Gemini Live on the laptop. The Live socket
# takes an unpaired caller on a built-in demo gate only. A CI gate still needs the paired phone.


def test_live_socket_takes_an_unpaired_laptop_on_a_demo_gate(client, paired_mode, monkeypatch):
    from shipgate import live_relay

    live_relay.reset_live_state()
    monkeypatch.delenv("SHIPGATE_LIVE", raising=False)
    gid, sid, _sha = _demo(client)
    with client.websocket_connect(f"/ws/live/{sid}") as ws:
        message = ws.receive_json()
    # Past the pairing check: with Live off in tests the relay answers relay_off, not "unpaired".
    assert message["type"] == "relay_off", message
    events = client.get(f"/api/v1/gates/{gid}").json()["audit_events"]
    marks = [e["payload"] for e in events if e["kind"] == "voice.unpaired_demo"]
    assert marks and marks[-1]["route"] == "live" and marks[-1]["principal"] == ""
    assert not store.get_session(sid).principal


def test_live_socket_still_refuses_an_unpaired_caller_on_a_ci_gate(client, paired_mode, monkeypatch):
    from shipgate import live_relay

    live_relay.reset_live_state()
    gid, sid, _sha = _ci(client)
    with client.websocket_connect(f"/ws/live/{sid}") as ws:
        message = ws.receive_json()
    assert message["type"] == "error" and message["code"] == "unpaired", message
    with client.websocket_connect("/ws/live/no-such-session") as ws:
        assert ws.receive_json()["code"] == "unpaired"
