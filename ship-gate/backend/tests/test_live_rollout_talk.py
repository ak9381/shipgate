"""Talk to widen: a second Gemini Live call on the same session while the rollout is live. Fakes only.

After the go and the ship tool the first call ends, and the rollout sits at 10 percent. The phone can open
the call again on the same (bound) session. The kickoff then says the rollout state and asks widen or not.
Silence on that call changes nothing: no countdown runs on a bound session. A spoken hold during a live
rollout rolls it back, the same safe route the health alert takes.
"""

from __future__ import annotations

import json
import time

from shipgate import engine, live_relay
from shipgate.live_relay import handle_live_tool, kickoff_text
from shipgate.store import store

from tests.test_live_relay import GOOD, FakeClient, FakeSession, _next, _until, said, done


def _rolling(client) -> tuple[str, str, str]:
    opened = client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()
    gid, sid, sha = opened["gate_id"], opened["session_id"], opened["gate"]["artefact_sha256"]
    assert handle_live_tool("submit_reason", {}, sid, heard=GOOD)["accepted"] is True
    assert handle_live_tool("say_go", {"digest_prefix": sha[:8]}, sid, heard="go " + sha[:8])["accepted"] is True
    shipped = client.post(f"/api/v1/gates/{gid}/tools/ship", headers={"X-Shipgate-Voice-Session": sid})
    assert shipped.status_code == 200, shipped.text
    return gid, sid, sha


def _fenced(text: str) -> dict:
    return json.loads(text.split("\n", 1)[1])


def test_kickoff_during_a_rollout_says_the_state_and_asks_widen(client):
    gid, sid, _sha = _rolling(client)
    gate, session = store.get_gate(gid), store.get_session(sid)
    text = kickoff_text(gate, session, "n0nce")
    first = text.split("\n", 1)[0]
    assert "rollout" in first.lower() and "widen" in first.lower()
    assert "held release" not in first
    data = _fenced(text)["data"] if "data" in _fenced(text) else _fenced(text)
    flat = json.dumps(data)
    assert '"percent": 10' in flat
    assert "not reported" in flat  # no health report yet: never claim healthy
    assert '"next_percent": 50' in flat


def test_kickoff_reports_health_from_the_probe(client):
    gid, sid, _sha = _rolling(client)
    engine.rollout_health(gid, 0.0, 0.0)
    flat = json.dumps(_fenced(kickoff_text(store.get_gate(gid), store.get_session(sid), "n0nce")))
    assert '"health": "healthy"' in flat


def test_kickoff_for_a_held_gate_is_unchanged(client):
    opened = client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()
    text = kickoff_text(store.get_gate(opened["gate_id"]), store.get_session(opened["session_id"]), "n0nce")
    assert text.startswith(live_relay.KICKOFF)


def test_reopened_call_widens_on_the_same_session(client):
    gid, sid, sha = _rolling(client)
    assert store.get_session(sid).state == "bound"
    result = handle_live_tool("widen", {}, sid, heard="widen it")
    assert result["accepted"] is True and result["percent"] == 50
    state = client.get(f"/api/v1/gates/{gid}/rollout").json()
    assert state["action"] == "serve" and state["percent"] == 50


def test_silence_on_a_reopened_call_changes_nothing(client, monkeypatch):
    gid, sid, _sha = _rolling(client)
    session = store.get_session(sid)
    assert session.deadline is None
    # The relay pushes activity on every turn. On a bound session that arms nothing.
    engine.activity(sid, "live_gate_turn")
    assert store.get_session(sid).deadline is None
    monkeypatch.setenv("SHIPGATE_RING_TIMEOUT_S", "30")
    session.last_activity = time.monotonic() - 3600
    store.apply_due_silence()
    store.apply_due_ring()
    gate = client.get(f"/api/v1/gates/{gid}").json()
    assert gate["status"] == "rolling_out" and gate["rollout"]["percent"] == 10


def test_spoken_hold_during_a_rollout_rolls_it_back(client):
    gid, sid, _sha = _rolling(client)
    result = handle_live_tool("hold", {}, sid)
    assert result["accepted"] is True
    gate = client.get(f"/api/v1/gates/{gid}").json()
    assert gate["status"] == "rolled_back" and gate["rollout"]["percent"] == 0
    assert client.get(f"/api/v1/gates/{gid}/rollout").json()["action"] == "roll_back"


def test_relay_reopens_on_a_bound_session_and_sends_the_rollout_kickoff(client, monkeypatch):
    gid, sid, _sha = _rolling(client)
    live_relay.reset_live_state()
    monkeypatch.setenv("SHIPGATE_LIVE", "gemini")
    monkeypatch.setenv("SHIPGATE_ALLOW_PAID_CALLS", "1")
    session = FakeSession([[said("The rollout is at 10 percent. Widen?"), done()]])
    fake = FakeClient(session)
    monkeypatch.setattr(live_relay, "_client_factory", lambda: fake)
    try:
        with client.websocket_connect(f"/ws/live/{sid}") as ws:
            assert _next(ws)["type"] == "ready"
            _until(ws, lambda m: m.get("type") == "transcript" and m.get("who") == "gate")
            ws.send_json({"type": "end"})
        opening = session.client_content[0]["turns"]["parts"][0]["text"]
        assert "rollout" in opening.lower() and "widen" in opening.lower()
    finally:
        live_relay.reset_live_state()
    assert client.get(f"/api/v1/gates/{gid}").json()["status"] == "rolling_out"
