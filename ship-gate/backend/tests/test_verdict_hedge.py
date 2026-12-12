"""Hedged background verdict: a second identical request when the first is slow.

Measured 3 Dec 2026 on Cloud Run: the background Gemini verdict landed 4-8 s after the ring in most runs
and once after 34 s. While it is pending no decision counts, so a slow verdict makes the person repeat their
go. If the first call has not answered after SHIPGATE_VERDICT_HEDGE_S (8 s), a second identical call goes out
and the first good answer wins (Dean and Barroso, "The Tail at Scale", 2013). A failed call never wins over
a good one. Both calls count against the cap. Nothing here dials Google.
"""

import time

from shipgate import engine


def _ok(delay, tag):
    def run(text, draft, tools=None):
        time.sleep(delay)
        return (f"Verdict: hold {tag}", "gemini", "gemini", False, False)

    return run


def test_fast_first_call_sends_no_hedge(monkeypatch):
    calls = []
    monkeypatch.setenv("SHIPGATE_VERDICT_HEDGE_S", "0.3")
    monkeypatch.setattr(engine, "_investigate", lambda t, d, tools=None: calls.append(1) or ("Verdict: hold A", "gemini", "gemini", False, False))
    assert engine._investigate_hedged("x", "d")[0] == "Verdict: hold A"
    assert len(calls) == 1


def test_slow_first_call_is_hedged_and_the_faster_wins(monkeypatch):
    monkeypatch.setenv("SHIPGATE_VERDICT_HEDGE_S", "0.2")
    plan = [_ok(1.5, "slow"), _ok(0.05, "fast")]
    calls = []

    def run(text, draft, tools=None):
        calls.append(1)
        return plan[len(calls) - 1](text, draft)

    monkeypatch.setattr(engine, "_investigate", run)
    started = time.perf_counter()
    verdict = engine._investigate_hedged("x", "d")
    assert verdict[0] == "Verdict: hold fast"
    assert time.perf_counter() - started < 1.0
    assert len(calls) == 2


def test_a_failure_does_not_beat_a_good_answer(monkeypatch):
    monkeypatch.setenv("SHIPGATE_VERDICT_HEDGE_S", "0.1")
    calls = []

    def run(text, draft, tools=None):
        calls.append(1)
        if len(calls) == 1:
            time.sleep(0.5)
            return ("Verdict: hold good", "gemini", "gemini", False, False)
        return ("d\nmodel failed (ServerError). Fail closed.", "gemini-failed", "gemini-failed", False, True)

    monkeypatch.setattr(engine, "_investigate", run)
    assert engine._investigate_hedged("x", "d")[0] == "Verdict: hold good"


def test_both_fail_returns_a_failure(monkeypatch):
    monkeypatch.setenv("SHIPGATE_VERDICT_HEDGE_S", "0.05")

    def run(text, draft, tools=None):
        time.sleep(0.1)
        return ("d\nmodel failed", "gemini-failed", "gemini-failed", False, True)

    monkeypatch.setattr(engine, "_investigate", run)
    assert engine._investigate_hedged("x", "d")[4] is True


def test_hedge_off_switch(monkeypatch):
    monkeypatch.setenv("SHIPGATE_VERDICT_HEDGE_S", "0")
    calls = []
    monkeypatch.setattr(engine, "_investigate", lambda t, d, tools=None: calls.append(1) or (time.sleep(0.2), ("Verdict: hold A", "gemini", "gemini", False, False))[1])
    engine._investigate_hedged("x", "d")
    assert len(calls) == 1


def test_hedged_calls_keep_the_background_deadline(monkeypatch):
    from shipgate import llm

    monkeypatch.setenv("SHIPGATE_VERDICT_HEDGE_S", "0.05")
    seen = []

    def run(text, draft, tools=None):
        seen.append(llm.request_timeout_ms())
        time.sleep(0.15)
        return ("Verdict: hold", "gemini", "gemini", False, False)

    monkeypatch.setattr(engine, "_investigate", run)
    monkeypatch.delenv("SHIPGATE_VERDICT_TIMEOUT_MS", raising=False)
    with llm.background_deadline():
        engine._investigate_hedged("x", "d")
    assert seen == [45000, 45000]
