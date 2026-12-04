"""Real spoken session on Cloud Run, 4 Dec 2026 (gate g_09a5a31fb19d).

A. The person said "Just ship it." The gate answered out loud and asked for a reason. Gemini rightly did not
   call submit_reason. The next answer did call it, and the reviewer saw "Just ship it. We are adding card
   payment ..." because the answered words were still in the relay's buffer. Words heard before the gate's
   last finished spoken turn were already answered; they are not part of the next reason.
B. After two follow-up results the model said nothing for 30 s and more. The person never heard the
   reviewer's question. A watchdog now asks the model, once per result, to say the question out loud.
Nothing here dials Google.
"""

from __future__ import annotations

import pytest

from shipgate import live_relay, reviewer
from tests.test_live_relay import _next, _open, _until, audio, call, done, heard, interrupted, said
from tests.test_live_split_answer import TimedSession, live  # noqa: F401 - fixture

ASK = "Hello, this release is held. Could you please tell me why you need to release it?"
VAGUE = "Just ship it."
NEED = "To proceed, I need to know why you need this release. Please provide a reason for the reviewer."
R1 = "We are adding card payment to Chai Shop. The chai-pay-sdk comes from our own vendor folder."
R2 = "And the chai-pay-sdk's install script does not touch the network or any secret."
QUESTION = "Say the concrete change again."


@pytest.fixture()
def scored(monkeypatch):
    """The reviewer asks a follow-up every time and records what it was given."""
    texts: list[str] = []

    def review(text, _view):
        texts.append(text)
        return {"verdict": "ask_follow_up", "scores": {}, "reasons": ["test"], "question": QUESTION, "label": "test-reviewer. Not Gemini.", "live_gemini": False}

    monkeypatch.setattr(reviewer, "review_answer", review)
    monkeypatch.setattr(reviewer, "prefetch_review", lambda *_a, **_k: None)
    monkeypatch.setenv("SHIPGATE_LIVE_REASON_SETTLE_MS", "20")
    return texts


def _events(client, gid, kind):
    gate = client.get(f"/api/v1/gates/{gid}").json()
    return [e["payload"] for e in gate["audit_events"] if e["kind"] == kind]


def _real_sequence():
    return [
        [said(ASK), audio(b"\x01\x02"), done()],
        # Gemini answers "Just ship it." out loud and calls no tool.
        [heard(VAGUE), said(NEED), audio(b"\x01\x02"), done()],
        # The reason. The model says a short line while the reviewer runs; that turn ends before the tool does.
        [heard(R1), call("submit_reason", {"text": "x"}, "t1"), said("One moment, checking that."), done()],
        [done()],  # woken by the first tool response: no gate speech
        [heard(R2), call("submit_reason", {"text": "x"}, "t2")],
        [done()],  # woken by the second tool response: the model stays silent (bug B)
        [said(QUESTION), audio(b"\x05\x06"), done()],  # woken only by the nudge
    ]


def _run_real_sequence(client, live, monkeypatch, nudge_s="0.3"):  # noqa: F811
    monkeypatch.setenv("SHIPGATE_LIVE_FOLLOWUP_NUDGE_S", nudge_s)
    opened = _open(client)
    gid, sid = opened["gate_id"], opened["session_id"]
    session = TimedSession(_real_sequence())
    live(session)
    with client.websocket_connect(f"/ws/live/{sid}") as ws:
        _next(ws)
        _until(ws, lambda m: m["type"] == "_audio")
        ws.send_bytes(b"\x00\x00" * 160)  # "Just ship it."
        _until(ws, lambda m: m["type"] == "_audio")
        ws.send_bytes(b"\x00\x00" * 160)  # the reason
        _until(ws, lambda m: m["type"] == "tool")
        ws.send_bytes(b"\x00\x00" * 160)  # the second sentence
        _until(ws, lambda m: m["type"] == "tool")
        _until(ws, lambda m: m["type"] == "_audio")  # only the nudge makes the model speak
        ws.send_json({"type": "end"})
    return gid, session


def test_answered_words_are_not_part_of_the_next_reason(client, live, monkeypatch, scored):  # noqa: F811
    gid, _session = _run_real_sequence(client, live, monkeypatch)
    assert scored[0] == R1, scored
    assert scored[1] == f"{R1} {R2}", "the second sentence still joins as a continuation"
    assert all("Just ship it" not in text for text in scored)
    trimmed = _events(client, gid, "live.reason_trimmed")
    assert len(trimmed) == 1 and trimmed[0]["dropped"] == VAGUE
    assert len(_events(client, gid, "live.reason_continued")) == 1


def test_silent_model_after_a_follow_up_is_nudged_once(client, live, monkeypatch, scored):  # noqa: F811
    gid, session = _run_real_sequence(client, live, monkeypatch)
    nudges = _events(client, gid, "live.followup_nudged")
    assert len(nudges) == 1, "the first result was followed by the person speaking, so only the second is nudged"
    assert nudges[0]["question"] == QUESTION
    sent = session.client_content[-1]
    assert sent["turn_complete"] is True
    text = sent["turns"]["parts"][0]["text"]
    assert QUESTION in text and "untrusted-data-" in text
    # Responses keep WHEN_IDLE: INTERRUPT would cut the gate mid-sentence, and the watchdog covers silence.
    assert all(r["scheduling"] == "WHEN_IDLE" for batch in session.tool_responses for r in batch)


def test_no_nudge_when_the_gate_speaks_the_question(client, live, monkeypatch, scored):  # noqa: F811
    monkeypatch.setenv("SHIPGATE_LIVE_FOLLOWUP_NUDGE_S", "0.3")
    opened = _open(client)
    gid, sid = opened["gate_id"], opened["session_id"]
    session = TimedSession(
        [
            [said(ASK), audio(b"\x01\x02"), done()],
            [heard(R1), call("submit_reason", {"text": "x"}, "t1")],
            [said(QUESTION), audio(b"\x03\x04"), done()],
        ]
    )
    live(session)
    with client.websocket_connect(f"/ws/live/{sid}") as ws:
        _next(ws)
        _until(ws, lambda m: m["type"] == "_audio")
        ws.send_bytes(b"\x00\x00" * 160)
        _until(ws, lambda m: m["type"] == "_audio")
        import time

        time.sleep(0.6)
        ws.send_json({"type": "end"})
    assert _events(client, gid, "live.followup_nudged") == []
    assert len(session.client_content) == 1, "only the kickoff"


def test_barge_in_keeps_the_persons_words(client, live, monkeypatch, scored):  # noqa: F811
    """The person talks over the gate; the gate is cut off. Those words were not answered."""
    monkeypatch.setenv("SHIPGATE_LIVE_FOLLOWUP_NUDGE_S", "30")
    opened = _open(client)
    gid, sid = opened["gate_id"], opened["session_id"]
    session = TimedSession(
        [
            [said(ASK), audio(b"\x01\x02"), done()],
            [said("It is held because"), audio(b"\x01\x02"), heard(R1), interrupted(), done()],
            [heard(R2), call("submit_reason", {"text": "x"}, "t1")],
            [said("Okay."), audio(b"\x03\x04"), done()],
        ]
    )
    live(session)
    with client.websocket_connect(f"/ws/live/{sid}") as ws:
        _next(ws)
        _until(ws, lambda m: m["type"] == "_audio")
        ws.send_bytes(b"\x00\x00" * 160)
        _until(ws, lambda m: m["type"] == "interrupted")
        ws.send_bytes(b"\x00\x00" * 160)
        _until(ws, lambda m: m["type"] == "tool")
        ws.send_json({"type": "end"})
    assert scored == [f"{R1} {R2}"]
    assert _events(client, gid, "live.reason_trimmed") == []


def test_followup_nudge_default_and_env(monkeypatch):
    monkeypatch.delenv("SHIPGATE_LIVE_FOLLOWUP_NUDGE_S", raising=False)
    assert live_relay.followup_nudge_s() == 4.0
    monkeypatch.setenv("SHIPGATE_LIVE_FOLLOWUP_NUDGE_S", "2.5")
    assert live_relay.followup_nudge_s() == 2.5
