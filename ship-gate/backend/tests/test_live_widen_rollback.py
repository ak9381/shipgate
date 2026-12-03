"""Widen and roll back by voice in Gemini Live (B5). Fake sessions only; nothing dials Google.

The two new tools run the same engine paths as a spoken widen or roll back on the phone. Widen keeps
every guard: an active rollout, a spoken widen, every target in the current ring on the approved
digest, and the ship tool's re-hash. Roll back only tightens.
"""

from __future__ import annotations

from shipgate import engine, fleet, live_relay
from shipgate.live_relay import handle_live_tool
from shipgate.store import store

from tests.test_live_relay import GOOD


def _rolling(client) -> tuple[str, str, str]:
    opened = client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()
    gid, sid, sha = opened["gate_id"], opened["session_id"], opened["gate"]["artefact_sha256"]
    assert handle_live_tool("submit_reason", {}, sid, heard=GOOD)["accepted"] is True
    assert handle_live_tool("say_go", {"digest_prefix": sha[:8]}, sid, heard="go " + sha[:8])["accepted"] is True
    shipped = client.post(f"/api/v1/gates/{gid}/tools/ship", headers={"X-Shipgate-Voice-Session": sid})
    assert shipped.status_code == 200, shipped.text
    assert client.get(f"/api/v1/gates/{gid}").json()["rollout"]["percent"] == 10
    return gid, sid, sha


def test_seven_tools_and_widen_rollback_are_blocking():
    declarations = {item["name"]: item for item in live_relay.tool_declarations()}
    assert set(declarations) == {"get_hold_reasons", "submit_reason", "say_go", "hold", "stop", "widen", "rollback"}
    assert declarations["widen"]["behavior"] == "BLOCKING"
    assert declarations["rollback"]["behavior"] == "BLOCKING"
    assert "call widen" in live_relay.SYSTEM_INSTRUCTION
    assert "call rollback" in live_relay.SYSTEM_INSTRUCTION


def test_widen_is_refused_before_a_rollout(client):
    opened = client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()
    sid, gid = opened["session_id"], opened["gate_id"]
    result = handle_live_tool("widen", {}, sid, heard="widen it")
    assert result["accepted"] is False
    assert "active rollout" in result["reason"]
    gate = client.get(f"/api/v1/gates/{gid}").json()
    assert gate["rollout"]["percent"] == 0
    # The refusal left no spoken widen behind for a later rollout to reuse.
    assert not any(d.get("intent") == "widen" for d in store.get_session(sid).decisions)


def test_widen_needs_the_person_to_say_widen(client):
    gid, sid, _sha = _rolling(client)
    result = handle_live_tool("widen", {}, sid, heard="okay thanks")
    assert result["accepted"] is False and "did not say widen" in result["reason"]
    assert client.get(f"/api/v1/gates/{gid}").json()["rollout"]["percent"] == 10


def test_widen_moves_to_the_next_ring_when_every_target_matches(client):
    gid, sid, sha = _rolling(client)
    result = handle_live_tool("widen", {}, sid, heard="widen kar do")
    assert result["accepted"] is True, result
    assert result["percent"] == 50
    gate = client.get(f"/api/v1/gates/{gid}").json()
    assert gate["rollout"]["percent"] == 50
    kinds = [event["kind"] for event in gate["audit_events"]]
    assert "tool.widen" in kinds
    tool = [e for e in gate["audit_events"] if e["kind"] == "tool.widen"][-1]
    assert tool["payload"]["artefact_sha256"] == sha


def test_widen_is_refused_while_a_target_runs_another_digest(client):
    gid, sid, sha = _rolling(client)
    gate = store.get_gate(gid)
    fleet.attach(gate, {"targets": [{"name": "rev-a", "ring": 0}, {"name": "rev-b", "ring": 0}]})
    approved = fleet.approved_digest(gate)
    fleet.report(gate, "rev-a", approved)
    fleet.report(gate, "rev-b", "0" * 64)
    result = handle_live_tool("widen", {}, sid, heard="widen")
    assert result["accepted"] is False
    assert result["reason"] == "1 of 2 targets runs an old build."
    assert client.get(f"/api/v1/gates/{gid}").json()["rollout"]["percent"] == 10
    fleet.report(gate, "rev-b", approved)
    assert handle_live_tool("widen", {}, sid, heard="widen")["accepted"] is True


def test_widen_still_rehashes_the_bytes(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_ALLOW_FIXTURE_MUTATION", "1")
    gid, sid, _sha = _rolling(client)
    client.post(f"/api/v1/gates/{gid}/fixture/flip-artefact-bit")
    result = handle_live_tool("widen", {}, sid, heard="widen")
    assert result["accepted"] is False and "hash" in result["reason"], result
    gate = client.get(f"/api/v1/gates/{gid}").json()
    assert gate["rollout"]["percent"] == 10


def test_rollback_rolls_a_moving_rollout_back(client):
    gid, sid, _sha = _rolling(client)
    result = handle_live_tool("rollback", {}, sid, heard="roll it back")
    assert result["accepted"] is True and result["status"] == "rolled_back"
    gate = client.get(f"/api/v1/gates/{gid}").json()
    assert gate["status"] == "rolled_back" and gate["rollout"]["percent"] == 0
    assert "tool.rollback" in [event["kind"] for event in gate["audit_events"]]
    # Nothing moves it forward again.
    assert handle_live_tool("widen", {}, sid, heard="widen")["accepted"] is False
    assert client.post(f"/api/v1/gates/{gid}/tools/ship", headers={"X-Shipgate-Voice-Session": sid}).status_code == 409


def test_rollback_before_a_rollout_only_holds(client):
    opened = client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()
    sid, gid, sha = opened["session_id"], opened["gate_id"], opened["gate"]["artefact_sha256"]
    handle_live_tool("submit_reason", {}, sid, heard=GOOD)
    handle_live_tool("say_go", {"digest_prefix": sha[:8]}, sid, heard="go " + sha[:8])
    result = handle_live_tool("rollback", {}, sid)
    assert result["accepted"] is True and result["status"] == "held"
    # A rollback after the go cancels that go: the ship tool refuses.
    shipped = client.post(f"/api/v1/gates/{gid}/tools/ship", headers={"X-Shipgate-Voice-Session": sid})
    assert shipped.status_code == 409


def test_rollback_never_loosens_a_stopped_gate(client):
    opened = client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()
    sid, gid = opened["session_id"], opened["gate_id"]
    client.post(f"/api/v1/gates/{gid}/stop")
    result = handle_live_tool("rollback", {}, sid)
    assert result["status"] == "stopped"
    assert client.get(f"/api/v1/gates/{gid}").json()["status"] == "stopped"


def test_spoken_roll_back_on_the_phone_takes_the_same_path(client):
    gid, sid, _sha = _rolling(client)
    assert engine.parse_intent("roll back")[0] == "rollback"
    assert engine.parse_intent("rollback kar do")[0] == "rollback"
    said = client.post(f"/api/v1/voice/{sid}/utterance", json={"text": "roll back"}).json()
    assert said["accepted"] is True and said["status"] == "rolled_back"
    assert client.get(f"/api/v1/gates/{gid}").json()["rollout"]["percent"] == 0
