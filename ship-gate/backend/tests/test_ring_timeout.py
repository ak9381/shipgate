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
    session.opened_at = time.monotonic() - seconds


def test_unanswered_gate_closes_after_the_ring_timeout(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_SILENCE_STARTS_ON", "spoken")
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


def test_a_gate_with_a_decision_is_left_alone(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_SILENCE_STARTS_ON", "spoken")
    opened = _open(client)
    sid = opened["session_id"]
    client.post(f"/api/v1/voice/{sid}/utterance", json={"text": "hold", "artefact_sha256": opened["gate"]["artefact_sha256"]})
    _age(sid, 10_000)
    store.apply_due_ring()
    assert store.get_session(sid).state != "closed"


def test_a_reason_doubles_the_wait(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_SILENCE_STARTS_ON", "spoken")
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
    monkeypatch.setattr(engine, "llm_mode_is_gemini", lambda: False)
    assert _open(client)["gate"]["latency"]["cohort"] == "local-scripted-fake"
