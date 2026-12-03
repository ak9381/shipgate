"""Preemptive review: start the Gemini reviewer when the person's transcript is final.

LiveKit Agents calls this "preemptive generation" (start work as soon as a final transcript arrives).
Measured 3 Dec 2026 on Gemini Live: typed reason to the model's submit_reason call about 0.6 s, then the
reviewer 2-2.5 s. The reviewer scores the person's own words and the package name only, so a review
started on the final transcript is the same review. It is used once, only for the same normalized text
and package, only while fresh; otherwise the reviewer is called as before. Speculative calls go through
the same cap. SHIPGATE_REVIEW_PREFETCH=0 turns it off. Nothing here dials Google.
"""

from __future__ import annotations

import time

import pytest

from shipgate import live_relay, reviewer

GOOD = "We need esbuild to bundle the console and I checked the install script only fetches the binary"


@pytest.fixture
def dial(monkeypatch):
    calls = []

    def fake(text, gate_like, project, region):
        calls.append(text)
        time.sleep(0.2)
        return {"verdict": "pass", "label": "gemini-reviewer", "scores": {}, "reasons": [], "question": "", "live_gemini": False, "followups": 0}

    monkeypatch.setattr(reviewer, "_dial_vertex_review", fake)
    monkeypatch.setenv("SHIPGATE_REVIEWER", "gemini")
    monkeypatch.setenv("SHIPGATE_ALLOW_PAID_CALLS", "1")
    monkeypatch.setenv("SHIPGATE_GCP_PROJECT", "p")
    monkeypatch.setenv("SHIPGATE_GCP_REGION", "us-central1")
    monkeypatch.delenv("SHIPGATE_REVIEW_PREFETCH", raising=False)
    reviewer.clear_review_prefetch()
    yield calls
    reviewer.clear_review_prefetch()


def test_prefetched_review_is_reused_once(dial):
    view = {"package": "esbuild"}
    assert reviewer.prefetch_review(GOOD, view) is True
    time.sleep(0.3)
    started = time.perf_counter()
    assert reviewer.review_answer("  " + GOOD.upper() + " ", view)["verdict"] == "pass"
    assert time.perf_counter() - started < 0.1
    assert len(dial) == 1
    reviewer.review_answer(GOOD, view)
    assert len(dial) == 2, "used once"


def test_different_text_or_package_is_not_reused(dial):
    reviewer.prefetch_review(GOOD, {"package": "esbuild"})
    reviewer.review_answer(GOOD + " today", {"package": "esbuild"})
    reviewer.review_answer(GOOD, {"package": "lodash"})
    assert len(dial) == 3


def test_stale_prefetch_is_ignored(dial, monkeypatch):
    clock = [10.0]
    monkeypatch.setattr(reviewer, "_clock", lambda: clock[0])
    reviewer.prefetch_review(GOOD, {"package": "esbuild"})
    clock[0] += 120
    reviewer.review_answer(GOOD, {"package": "esbuild"})
    assert len(dial) == 2


def test_off_switch_and_non_gemini_reviewer(dial, monkeypatch):
    monkeypatch.setenv("SHIPGATE_REVIEW_PREFETCH", "0")
    assert reviewer.prefetch_review(GOOD, {"package": "esbuild"}) is False
    monkeypatch.delenv("SHIPGATE_REVIEW_PREFETCH")
    monkeypatch.setenv("SHIPGATE_REVIEWER", "rules")
    assert reviewer.prefetch_review(GOOD, {"package": "esbuild"}) is False
    assert dial == []


def test_relay_prefetches_on_a_final_transcript_only(monkeypatch):
    seen = []
    monkeypatch.setattr(reviewer, "prefetch_review", lambda text, view: seen.append(text) or True)

    class _Gate:
        id, package, repo, kind = "g_1", "esbuild", "demo-payments", "release"

    relay = live_relay.LiveRelay(websocket=None, session_id="v_x")
    monkeypatch.setattr(relay, "_gate", lambda: _Gate())
    monkeypatch.setattr(live_relay, "_gate_view_for", lambda gate: {"package": gate.package})
    relay.heard = ["go e3dac0fe"]
    relay._prefetch_review()
    relay.heard = GOOD.split(" ")
    relay._prefetch_review()
    assert seen == [GOOD]


def test_typed_answer_prefetches_too(monkeypatch):
    import asyncio

    seen = []
    monkeypatch.setattr(reviewer, "prefetch_review", lambda text, view: seen.append(text) or True)

    class _Gate:
        id, package, repo, kind = "g_1", "esbuild", "demo-payments", "release"

    class _WS:
        def __init__(self):
            self.items = [{"type": "websocket.receive", "text": '{"type": "text", "text": "%s"}' % GOOD}, {"type": "websocket.disconnect"}]

        async def receive(self):
            return self.items.pop(0)

    class _Live:
        async def send_realtime_input(self, **kw):
            pass

    relay = live_relay.LiveRelay(websocket=_WS(), session_id="v_x")
    relay.live = _Live()
    monkeypatch.setattr(relay, "_gate", lambda: _Gate())
    monkeypatch.setattr(live_relay, "_gate_view_for", lambda gate: {"package": gate.package})
    assert asyncio.run(relay._from_phone()) == "disconnect"
    assert seen == [GOOD]
