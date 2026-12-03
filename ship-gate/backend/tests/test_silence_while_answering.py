"""Silence must not close a call while the person is answering or the model is still checking.

QA round 2 (3 Dec 2026):
1. The 8 s silence timer closed the gate while someone was typing a long reason. Typing now counts:
   POST /api/v1/voice/<sid>/activity {"kind": "typing"} pushes the countdown out by one silence window.
2. A go said while the Gemini verdict was pending was refused (correct), then the silence timer closed the
   gate before the verdict landed, so the approver could never say go. Silence now waits while the verdict
   is pending: the countdown is pushed out instead of closing.
3. The refusal names Gemini only when the model is Gemini.
"""

import time

from shipgate import engine, llm
from shipgate.store import store


def _open(client):
    return client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()


def test_typing_pushes_the_silence_countdown(client):
    opened = _open(client)
    sid = opened["session_id"]
    client.post(f"/api/v1/voice/{sid}/prompt-spoken")
    session = store.get_session(sid)
    assert session.deadline is not None
    session.deadline = time.monotonic() + 0.5  # about to run out
    r = client.post(f"/api/v1/voice/{sid}/activity", json={"kind": "typing"})
    assert r.status_code == 200 and r.json()["ok"] is True
    assert session.deadline - time.monotonic() > 1.0
    session.deadline = time.monotonic() - 0.1
    store.apply_due_silence()
    assert store.get_session(sid).state == "closed", "without typing, silence still closes"


def test_activity_on_an_unknown_session_is_refused(client):
    r = client.post("/api/v1/voice/v_nope/activity", json={"kind": "typing"})
    assert r.status_code == 404


def test_silence_waits_while_the_verdict_is_pending(client, monkeypatch):
    jobs = []
    monkeypatch.setenv("SHIPGATE_ASYNC_VERDICT", "1")
    monkeypatch.setattr(engine, "_spawn", lambda fn, *a: jobs.append((fn, a)))
    monkeypatch.setattr(llm, "investigate", lambda t, d: {"text": d, "provider": "gemini", "label": "gemini", "live_gemini": False})
    opened = _open(client)
    sid = opened["session_id"]
    client.post(f"/api/v1/voice/{sid}/prompt-spoken")
    session = store.get_session(sid)
    session.deadline = time.monotonic() - 0.1
    store.apply_due_silence()
    assert store.get_session(sid).state != "closed", "the verdict is still pending"
    assert session.deadline is not None and session.deadline > time.monotonic()
    fn, args = jobs.pop(0)
    fn(*args)
    session.deadline = time.monotonic() - 0.1
    store.apply_due_silence()
    assert store.get_session(sid).state == "closed", "once it lands, silence closes as before"


def test_pending_refusal_names_the_real_model(client, monkeypatch):
    jobs = []
    monkeypatch.setenv("SHIPGATE_ASYNC_VERDICT", "1")
    monkeypatch.setattr(engine, "_spawn", lambda fn, *a: jobs.append((fn, a)))
    opened = _open(client)
    said = client.post(f"/api/v1/voice/{opened['session_id']}/utterance", json={"text": "go", "artefact_sha256": opened["gate"]["artefact_sha256"]}).json()
    assert said["accepted"] is False and "still checking" in said["reason"]
    assert "Gemini" not in said["reason"], "the fake model is not Gemini"


def test_landing_verdict_gives_a_full_window_to_say_go(client, monkeypatch):
    """Phone QA round 3: the verdict landed 1.5 s before the old deadline and silence closed the call."""
    from shipgate.config import silence_seconds

    jobs = []
    monkeypatch.setenv("SHIPGATE_ASYNC_VERDICT", "1")
    monkeypatch.setattr(engine, "_spawn", lambda fn, *a: jobs.append((fn, a)))
    monkeypatch.setattr(llm, "investigate", lambda t, d: {"text": d, "provider": "gemini", "label": "gemini", "live_gemini": False})
    opened = _open(client)
    sid = opened["session_id"]
    client.post(f"/api/v1/voice/{sid}/prompt-spoken")
    session = store.get_session(sid)
    session.deadline = time.monotonic() + 0.5
    fn, args = jobs.pop(0)
    fn(*args)
    assert session.deadline - time.monotonic() > silence_seconds() - 1
