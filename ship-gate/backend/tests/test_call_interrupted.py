"""A call cut by something else on the phone (an incoming cellular call, the app sent to the background).

Seen twice on 4 Dec 2026: the dialer took focus, the WebView suspended, the Live socket closed ("disconnect")
and about 40 s later the silence timer held the gate. Safe, but the person came back to a dead call.

Rules kept here:
- The silence rule is not loosened. An interrupted call still holds on silence. Nothing ships.
- An interrupted call can be continued on the same session. While the gate is still held (not final),
  a silence hold that happened during the interruption can be reopened by the person coming back.
- The reviewer still has to pass, and the go still binds to the build digest. A pass given before the
  interruption stays: the same reason was checked against the same build.
- A plain silence (nobody stepped away) stays closed, as before. A final gate never reopens.
"""

from __future__ import annotations

import json
import time

from shipgate import engine, live_relay
from shipgate.call_record import summary_for
from shipgate.live_relay import handle_live_tool, kickoff_text
from shipgate.store import store

from tests.test_live_relay import GOOD, FakeClient, FakeSession, _next, _until, done, said


def _open(client):
    opened = client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()
    return opened["gate_id"], opened["session_id"], opened["gate"]["artefact_sha256"]


def _silence(sid):
    engine.prompt_spoken(sid)
    session = store.get_session(sid)
    session.deadline = time.monotonic() - 0.1
    store.apply_due_silence()


def _kinds(gid):
    return [e["kind"] for e in store.events_for(gid)] if hasattr(store, "events_for") else [
        e["kind"] for e in store.events if e.get("gate_id") == gid
    ]


def test_interrupt_is_recorded_once_and_nothing_moves(client):
    gid, sid, _sha = _open(client)
    before = client.get(f"/api/v1/gates/{gid}").json()["status"]
    r = client.post(f"/api/v1/voice/{sid}/interrupted", json={"source": "page_hidden"})
    assert r.status_code == 200 and r.json()["ok"] is True and r.json()["recorded"] is True
    again = client.post(f"/api/v1/voice/{sid}/interrupted", json={"source": "live_disconnect"}).json()
    assert again["recorded"] is False
    assert _kinds(gid).count("call.interrupted") == 1
    gate = client.get(f"/api/v1/gates/{gid}").json()
    assert gate["status"] == before and gate["session"]["state"] == "awaiting_decision"
    assert gate["session"]["interrupted"] is True


def test_interrupt_on_unknown_session_is_404(client):
    assert client.post("/api/v1/voice/v_nope/interrupted", json={}).status_code == 404
    assert client.post("/api/v1/voice/v_nope/resume").status_code == 404


def test_silence_still_holds_while_interrupted(client):
    gid, sid, _sha = _open(client)
    engine.call_interrupted(sid, "page_hidden")
    _silence(sid)
    gate = client.get(f"/api/v1/gates/{gid}").json()
    assert gate["status"] == "held" and gate["session"]["state"] == "closed"
    assert "call.interrupted" in _kinds(gid) and "voice.silence" in _kinds(gid)


def test_continue_mid_call_after_a_pass_goes_straight_to_go(client):
    gid, sid, sha = _open(client)
    assert handle_live_tool("submit_reason", {}, sid, heard=GOOD)["accepted"] is True
    engine.call_interrupted(sid, "page_hidden")
    r = client.post(f"/api/v1/voice/{sid}/resume")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True and body["held_by_silence"] is False and body["reviewer"] == "pass"
    assert body["say"] == "Nothing shipped. Your reason was accepted. To approve, say: Go."
    assert store.get_session(sid).state == "awaiting_decision"
    assert handle_live_tool("say_go", {}, sid, heard="go")["accepted"] is True
    assert store.get_session(sid).state == "bound"
    assert "call.resumed" in _kinds(gid)


def test_continue_pushes_a_nearly_spent_silence_window_out(client):
    _gid, sid, _sha = _open(client)
    engine.prompt_spoken(sid)
    engine.call_interrupted(sid, "page_hidden")
    store.get_session(sid).deadline = time.monotonic() + 0.2
    engine.resume_call(sid)
    assert store.get_session(sid).deadline - time.monotonic() > 1.0


def test_continue_after_a_silence_hold_with_a_pass_reopens_and_go_binds(client):
    gid, sid, sha = _open(client)
    assert handle_live_tool("submit_reason", {}, sid, heard=GOOD)["accepted"] is True
    engine.call_interrupted(sid, "live_disconnect")
    _silence(sid)
    assert store.get_session(sid).state == "closed"
    # Closed by silence: a go said now (before Continue) is refused. Nothing ships.
    assert handle_live_tool("say_go", {}, sid, heard="go")["accepted"] is False
    body = client.post(f"/api/v1/voice/{sid}/resume").json()
    assert body["ok"] is True and body["held_by_silence"] is True
    assert body["say"] == "Held by silence while you were away. Nothing shipped. Your reason was accepted. To approve, say: Go."
    session = store.get_session(sid)
    assert session.state == "awaiting_decision" and session.silence_consumed is False
    assert session.deadline is not None, "the silence rule runs again at once"
    assert client.get(f"/api/v1/gates/{gid}").json()["status"] == "held"
    assert handle_live_tool("say_go", {}, sid, heard="go")["accepted"] is True
    shipped = client.post(f"/api/v1/gates/{gid}/tools/ship", headers={"X-Shipgate-Voice-Session": sid, "X-Shipgate-Artefact-Sha256": sha})
    assert shipped.status_code == 200, shipped.text


def test_continue_after_a_silence_hold_without_a_pass_asks_why_again(client):
    gid, sid, _sha = _open(client)
    engine.call_interrupted(sid, "page_hidden")
    _silence(sid)
    body = client.post(f"/api/v1/voice/{sid}/resume").json()
    assert body["ok"] is True and body["held_by_silence"] is True and body["reviewer"] != "pass"
    assert body["say"].startswith("Held by silence while you were away. Nothing shipped.")
    assert "why" in body["say"].lower()
    # No go before a reviewer pass, resumed or not.
    assert handle_live_tool("say_go", {}, sid, heard="go")["accepted"] is False
    assert handle_live_tool("submit_reason", {}, sid, heard=GOOD)["accepted"] is True
    assert handle_live_tool("say_go", {}, sid, heard="go")["accepted"] is True


def test_resumed_call_still_holds_on_silence_again(client):
    gid, sid, _sha = _open(client)
    engine.call_interrupted(sid, "page_hidden")
    _silence(sid)
    engine.resume_call(sid)
    store.get_session(sid).deadline = time.monotonic() - 0.1
    store.apply_due_silence()
    assert store.get_session(sid).state == "closed"
    assert client.get(f"/api/v1/gates/{gid}").json()["status"] == "held"


def test_plain_silence_without_an_interruption_stays_closed(client):
    gid, sid, _sha = _open(client)
    _silence(sid)
    r = client.post(f"/api/v1/voice/{sid}/resume")
    assert r.status_code == 409 and r.json()["ok"] is False
    assert store.get_session(sid).state == "closed"


def test_a_final_gate_never_resumes(client):
    gid, sid, _sha = _open(client)
    engine.call_interrupted(sid, "page_hidden")
    client.post(f"/api/v1/gates/{gid}/stop")
    r = client.post(f"/api/v1/voice/{sid}/resume")
    assert r.status_code == 409 and r.json()["ok"] is False
    assert client.get(f"/api/v1/gates/{gid}").json()["status"] == "stopped"


def test_a_bound_session_is_not_resumed(client):
    gid, sid, _sha = _open(client)
    handle_live_tool("submit_reason", {}, sid, heard=GOOD)
    handle_live_tool("say_go", {}, sid, heard="go")
    assert engine.call_interrupted(sid, "page_hidden")["recorded"] is False
    r = client.post(f"/api/v1/voice/{sid}/resume")
    assert r.status_code == 409


def test_kickoff_after_continue_skips_the_reasons_and_carries_the_reviewer(client):
    gid, sid, _sha = _open(client)
    handle_live_tool("submit_reason", {}, sid, heard=GOOD)
    engine.call_interrupted(sid, "page_hidden")
    _silence(sid)
    engine.resume_call(sid)
    text = kickoff_text(store.get_gate(gid), store.get_session(sid), "n0nce")
    first, fenced = text.split("\n", 1)
    assert "Held by silence while you were away. Nothing shipped. Your reason was accepted. To approve, say: Go." in first
    data = json.loads(fenced)["data"]
    assert data["reviewer"] == "pass" and data["resumed"] is True and data["held_by_silence"] is True


def test_kickoff_for_a_fresh_call_is_unchanged(client):
    gid, sid, _sha = _open(client)
    assert kickoff_text(store.get_gate(gid), store.get_session(sid), "n0nce").startswith(live_relay.KICKOFF)


def _relay(client, monkeypatch, sid, end: bool):
    live_relay.reset_live_state()
    monkeypatch.setenv("SHIPGATE_LIVE", "gemini")
    monkeypatch.setenv("SHIPGATE_ALLOW_PAID_CALLS", "1")
    session = FakeSession([[said("This is held. Why do you need it?"), done()]])
    monkeypatch.setattr(live_relay, "_client_factory", lambda: FakeClient(session))
    try:
        with client.websocket_connect(f"/ws/live/{sid}") as ws:
            assert _next(ws)["type"] == "ready"
            _until(ws, lambda m: m.get("type") == "transcript" and m.get("who") == "gate")
            if end:
                ws.send_json({"type": "end"})
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and not any(
            e["kind"] == "live.closed" for e in store.events if e.get("gate_id") == store.get_session(sid).gate_id
        ):
            time.sleep(0.02)
    finally:
        live_relay.reset_live_state()
    return session


def test_a_dropped_live_socket_marks_the_call_interrupted(client, monkeypatch):
    gid, sid, _sha = _open(client)
    _relay(client, monkeypatch, sid, end=False)
    assert "call.interrupted" in _kinds(gid)
    assert store.get_session(sid).state == "awaiting_decision"


def test_an_ended_live_call_is_not_an_interruption(client, monkeypatch):
    gid, sid, _sha = _open(client)
    _relay(client, monkeypatch, sid, end=True)
    assert "call.interrupted" not in _kinds(gid)


def test_relay_kickoff_after_continue_and_the_flag_is_used_once(client, monkeypatch):
    gid, sid, _sha = _open(client)
    handle_live_tool("submit_reason", {}, sid, heard=GOOD)
    engine.call_interrupted(sid, "page_hidden")
    engine.resume_call(sid)
    fake = _relay(client, monkeypatch, sid, end=True)
    opening = fake.client_content[0]["turns"]["parts"][0]["text"]
    assert "Your reason was accepted. To approve, say: Go." in opening
    assert getattr(store.get_session(sid), "resumed", None) in (None, {}, "")


def test_summary_shows_interrupted_at_the_right_point_and_outcome_after_continue(client):
    gid, sid, sha = _open(client)
    store.append_event(gid, "live.turn", {"session_id": sid, "user_text": "", "gate_text": "This is held. Why?", "tools": [], "real": False}, engine._now())
    handle_live_tool("submit_reason", {}, sid, heard=GOOD)
    store.append_event(gid, "live.turn", {"session_id": sid, "user_text": GOOD, "gate_text": "Your reasoning was sound. To approve, say: Go.", "tools": [], "real": False}, engine._now())
    engine.call_interrupted(sid, "page_hidden")
    _silence(sid)
    gate = store.get_gate(gid)
    held = summary_for(gate, [e for e in store.events if e.get("gate_id") == gid])
    assert held["outcome"] == "held"
    engine.resume_call(sid)
    mid = summary_for(gate, [e for e in store.events if e.get("gate_id") == gid])
    assert mid["outcome"] == "open", "a silence hold before Continue does not end the call"
    store.append_event(gid, "live.turn", {"session_id": sid, "user_text": "", "gate_text": "Held by silence while you were away.", "tools": [], "real": False}, engine._now())
    handle_live_tool("say_go", {}, sid, heard="go")
    store.append_event(gid, "live.turn", {"session_id": sid, "user_text": "Go.", "gate_text": "Bound.", "tools": [], "real": False}, engine._now())
    final = summary_for(gate, [e for e in store.events if e.get("gate_id") == gid])
    assert final["outcome"] == "bound"
    texts = [item["text"] for item in final["transcript"]]
    i_int = texts.index("Interrupted")
    assert texts.index("Your reasoning was sound. To approve, say: Go.") < i_int
    assert i_int < texts.index("Silence. Held.") < texts.index("Back on the call") < texts.index("Held by silence while you were away.")
