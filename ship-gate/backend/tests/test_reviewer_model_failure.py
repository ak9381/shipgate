"""A reviewer model failure is not the person's failed answer, and escalation never names the speaker.

Live 4 Dec 2026 (gate g_8d369910d2d4): Vertex returned a ServerError on the first reason, that counted as a
failed answer, the next answer made two, and the gate "escalated to ak9381", the person speaking.
"""

from __future__ import annotations

from shipgate import reviewer
from shipgate.live_relay import handle_live_tool
from shipgate.store import store

from tests.test_live_relay import GOOD


def _open(client):
    opened = client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()
    return opened["gate_id"], opened["session_id"]


def test_model_failure_does_not_count_as_a_failed_answer(client, monkeypatch):
    _gid, sid = _open(client)
    real = reviewer.review_answer
    monkeypatch.setattr(reviewer, "review_answer", lambda text, view: reviewer._reviewer_failed("model failed (ServerError). Fail closed."))
    for _ in range(3):
        out = handle_live_tool("submit_reason", {}, sid, heard=GOOD)
        assert out["accepted"] is False
    assert store.get_session(sid).review["verdict"] != "escalate"
    monkeypatch.setattr(reviewer, "review_answer", real)
    assert handle_live_tool("submit_reason", {}, sid, heard=GOOD)["accepted"] is True


def test_escalation_never_names_the_speaker(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_APPROVER_POLICY", "1")
    gid, sid = _open(client)
    store.get_gate(gid).codeowners = "* @solo\n"
    store.get_session(sid).principal = "solo"
    for _ in range(2):
        handle_live_tool("submit_reason", {}, sid, heard="because")
    review = store.get_session(sid).review
    assert review["verdict"] == "escalate"
    assert review["escalated_to"] != "solo"
    assert "solo" not in review["question"]
