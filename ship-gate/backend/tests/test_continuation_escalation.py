"""A continuation cannot clear an escalation it did not cause (review 4 Dec 2026, S7).

A continuation (the rest of one spoken answer that Live split at a pause) may re-review the joined answer only
when the escalation came from the count, on the first part of that same answer. A model "escalate" is never
cleared by a continuation, and chained continuations cannot reset the failed-answer count.
"""

from __future__ import annotations

from shipgate import engine, reviewer
from tests.test_live_relay import _open
from tests.test_live_split_answer import FIRST, LAST


def _reason(sid, text, continues=False):
    return engine.speak(sid, text, None, scripted_intent="reason", channel="gemini-live", continues=continues)


def _go(sid, sha):
    return engine.speak(sid, "go", sha, scripted_intent="go", channel="gemini-live")


def test_split_answer_that_escalated_by_count_is_still_rejoined(client):
    opened = _open(client)
    sid = opened["session_id"]
    _reason(sid, "just needed it")
    assert _reason(sid, FIRST)["reviewer"]["verdict"] == "escalate"
    assert _reason(sid, LAST, continues=True)["reviewer"]["verdict"] == "pass"


def test_model_escalate_is_never_cleared_by_a_continuation(client, monkeypatch):
    opened = _open(client)
    sid, sha = opened["session_id"], opened["gate"]["artefact_sha256"]
    real = reviewer.review_answer
    calls = {"n": 0}

    def stand_in(text, view):
        calls["n"] += 1
        if calls["n"] == 1:
            return {**real("x", view), "verdict": "escalate", "question": "Evasive.", "label": "stand-in"}
        return {**real(text, view), "verdict": "pass", "question": "", "label": "stand-in"}

    monkeypatch.setattr(reviewer, "review_answer", stand_in)
    assert _reason(sid, "trust me, just ship it")["reviewer"]["verdict"] == "escalate"
    after = _reason(sid, "it is fine", continues=True)
    assert after["reviewer"]["verdict"] == "escalate"
    assert _go(sid, sha)["accepted"] is False


def test_two_failed_answers_then_a_passing_continuation_stays_escalated_when_chained(client, monkeypatch):
    opened = _open(client)
    sid, sha = opened["session_id"], opened["gate"]["artefact_sha256"]
    _reason(sid, "just needed it")
    _reason(sid, "we want it")  # second separate answer: escalated by count
    # A first continuation of the escalating answer that still fails stays escalated.
    assert _reason(sid, "for stuff", continues=True)["reviewer"]["verdict"] == "escalate"
    # A chained continuation (the third part) cannot reset the count or clear it, even if it would pass.
    chained = _reason(sid, FIRST + " " + LAST, continues=True)
    assert chained["reviewer"]["verdict"] == "escalate"
    assert _go(sid, sha)["accepted"] is False


def test_chained_continuations_do_not_reset_the_failure_count(client):
    opened = _open(client)
    sid = opened["session_id"]
    assert _reason(sid, "just needed it")["reviewer"]["followups"] == 1
    assert _reason(sid, "really", continues=True)["reviewer"]["followups"] == 1
    # A second continuation in a row is a new answer: the count moves to 2 and escalates.
    third = _reason(sid, "honestly", continues=True)["reviewer"]
    assert third["followups"] == 2
    assert third["verdict"] == "escalate"
