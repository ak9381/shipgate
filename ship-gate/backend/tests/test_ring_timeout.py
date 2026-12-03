"""An unanswered gate stops ringing.

QA (3 Dec 2026): two gates on the live service had rung for over an hour. The phone never spoke the
prompt, so the silence countdown never started (it starts when the prompt is spoken). Every visitor's
console followed those calls. Now a session whose prompt was never spoken and that has no decision
closes to held after SHIPGATE_RING_TIMEOUT_S (300 s; twice that if a reason was given). Audited as
voice.silence with source ring_timeout. Nothing ships.
"""

import time

from shipgate.store import store


def _open(client):
    return client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()


def _age(session_id, seconds):
    session = store.get_session(session_id)
    session.last_activity = time.monotonic() - seconds


def _sha(opened):
    return opened["gate"]["artefact_sha256"]


def test_unanswered_gate_closes_after_the_ring_timeout(client):
    opened = _open(client)
    sid = opened["session_id"]
    store.apply_due_ring()
    assert store.get_session(sid).state == "awaiting_decision", "not yet"
    _age(sid, 301)
    store.apply_due_ring()
    session = store.get_session(sid)
    gate = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
    assert session.state == "closed"
    assert gate["status"] == "held" and gate["decision"] == "hold"
    assert any(e["kind"] == "voice.silence" and e["payload"].get("source") == "ring_timeout" for e in gate["audit_events"])


def test_abandoned_after_a_not_understood_answer_also_closes(client):
    """Review round 2: an unrecognised utterance cleared the silence deadline and left a decision, so the
    old rule (no decisions, prompt never spoken) never fired and the gate rang forever."""
    opened = _open(client)
    sid = opened["session_id"]
    client.post(f"/api/v1/voice/{sid}/prompt-spoken")
    client.post(f"/api/v1/voice/{sid}/utterance", json={"text": "banana purple", "artefact_sha256": _sha(opened)})
    session = store.get_session(sid)
    _age(sid, 10_000)
    if session.deadline is not None:
        session.deadline = time.monotonic() - 1  # the silence countdown ran out meanwhile
    store.apply_due_silence()
    store.apply_due_ring()
    assert store.get_session(sid).state == "closed", "one of the two watchers must close an abandoned call"


def test_any_sign_of_life_restarts_the_clock(client):
    """Review round 2: the clock counted from gate open, so a pickup at 4:50 was cut off at 5:00."""
    opened = _open(client)
    sid = opened["session_id"]
    _age(sid, 290)
    client.post(f"/api/v1/voice/{sid}/stop-speaking", json={})
    store.apply_due_ring()
    assert store.get_session(sid).state == "awaiting_decision"
    assert time.monotonic() - store.get_session(sid).last_activity < 5


def test_a_held_call_left_idle_closes_but_stays_held(client):
    opened = _open(client)
    sid = opened["session_id"]
    client.post(f"/api/v1/voice/{sid}/utterance", json={"text": "hold", "artefact_sha256": _sha(opened)})
    _age(sid, 10_000)
    store.apply_due_ring()
    gate = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
    assert gate["status"] == "held" and gate["decision"] == "hold"


def test_a_running_sandbox_is_left_alone(client):
    opened = _open(client)
    sid = opened["session_id"]
    store.get_gate(opened["gate_id"]).sandbox = {"state": "running"}
    _age(sid, 10_000)
    store.apply_due_ring()
    assert store.get_session(sid).state == "awaiting_decision"


def test_a_reason_doubles_the_wait(client):
    opened = _open(client)
    sid = opened["session_id"]
    store.get_session(sid).review = {"verdict": "ask_follow_up"}
    _age(sid, 400)
    store.apply_due_ring()
    assert store.get_session(sid).state == "awaiting_decision"
    _age(sid, 601)
    store.apply_due_ring()
    assert store.get_session(sid).state == "closed"


def test_latency_cohort_names_the_real_model(client, monkeypatch):
    from shipgate import engine, llm

    monkeypatch.setenv("SHIPGATE_ASYNC_VERDICT", "0")
    monkeypatch.setattr(llm, "investigate", lambda t, d: {"text": d, "provider": "gemini", "label": "gemini", "live_gemini": False})
    monkeypatch.setattr(engine, "llm_mode_is_gemini", lambda: True)
    gate = _open(client)["gate"]
    assert gate["latency"]["cohort"] == "gemini-text"
    monkeypatch.setattr(llm, "investigate", lambda t, d: (_ for _ in ()).throw(llm.ModelFailed("boom")))
    assert _open(client)["gate"]["latency"]["cohort"] == "gemini-failed", "a failed call is not gemini-text"


def test_ring_timeout_says_what_happened(client):
    opened = _open(client)
    sid = opened["session_id"]
    client.post(f"/api/v1/voice/{sid}/utterance", json={"text": "hold", "artefact_sha256": _sha(opened)})
    _age(sid, 10_000)
    store.apply_due_ring()
    gate = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
    event = [e for e in gate["audit_events"] if e["kind"] == "voice.silence"][-1]
    assert event["payload"] == {"source": "ring_timeout", "effect": "hold_expired"}
    assert store.get_session(sid).prompt == "The hold timed out. Nothing shipped."
    assert gate["status"] == "held"

    other = _open(client)
    _age(other["session_id"], 10_000)
    store.apply_due_ring()
    assert store.get_session(other["session_id"]).prompt == "No one answered. Nothing shipped."
