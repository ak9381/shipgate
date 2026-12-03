"""Text calls ask for low thinking, and a server deadline is not retried.

Found on 3 Dec 2026: every investigator call on the live service came back
"504 Gateway Timeout" about 19 s in. The prompt was small (2,212 chars); the
model was thinking past the 20 s deadline the client sends. The retry then hit
the same deadline, so each release sat on "Checking" for about 37 s and held
with gemini-failed. Both text calls (investigator and reviewer) now ask for a
low thinking level, and a 504 or a timeout fails closed at once instead of
waiting through a second deadline. A 500/502/503 is still retried once.
Nothing here dials Google.
"""

import pytest

from shipgate import llm, reviewer


class ServerError(Exception):
    def __init__(self, code):
        super().__init__(str(code))
        self.code = code


class _Resp:
    text = "pass"
    usage_metadata = None


@pytest.fixture
def seen(monkeypatch):
    calls = []
    outcomes = []

    class _Models:
        def generate_content(self, **kw):
            calls.append(kw)
            outcome = outcomes.pop(0) if outcomes else _Resp()
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

    class _Client:
        models = _Models()

    monkeypatch.setattr(llm, "make_client", lambda **_kw: _Client())
    monkeypatch.setattr(llm, "_retry_sleep", lambda _s: None)
    monkeypatch.setattr(llm, "reserve_call", lambda: None)
    monkeypatch.setenv("SHIPGATE_ALLOW_PAID_CALLS", "1")
    monkeypatch.setenv("SHIPGATE_GCP_PROJECT", "p")
    monkeypatch.setenv("SHIPGATE_GCP_REGION", "us-central1")
    monkeypatch.delenv("SHIPGATE_GEMINI_THINKING", raising=False)
    return calls, outcomes


def _level(call):
    return call["config"]["thinking_config"]["thinking_level"]


def test_investigator_asks_for_low_thinking(seen):
    calls, _ = seen
    llm.call_gemini("evidence", "draft")
    assert _level(calls[0]) == "low"


def test_reviewer_asks_for_minimal_thinking(seen):
    calls, _ = seen
    reviewer.gemini_review("I checked the diff and the canary", {"package": "esbuild"})
    assert _level(calls[0]) == "minimal"  # one-word answer; see test_gemini_latency.py


def test_thinking_level_can_be_set(seen, monkeypatch):
    calls, _ = seen
    monkeypatch.setenv("SHIPGATE_GEMINI_THINKING", "medium")
    llm.call_gemini("evidence", "draft")
    assert _level(calls[0]) == "medium"


def test_unknown_thinking_level_falls_back_to_low(seen, monkeypatch):
    calls, _ = seen
    monkeypatch.setenv("SHIPGATE_GEMINI_THINKING", "ultra")
    llm.call_gemini("evidence", "draft")
    assert _level(calls[0]) == "low"


def test_deadline_504_is_not_retried(seen):
    calls, outcomes = seen
    outcomes.extend([ServerError(504), _Resp()])
    with pytest.raises(llm.ModelFailed):
        llm.call_gemini("evidence", "draft")
    assert len(calls) == 1


def test_reviewer_deadline_504_fails_closed_without_retry(seen):
    calls, outcomes = seen
    outcomes.extend([ServerError(504), _Resp()])
    result = reviewer.gemini_review("I checked the diff and the canary", {"package": "esbuild"})
    assert result["verdict"] != "pass"
    assert len(calls) == 1


def test_503_is_still_retried_once(seen):
    calls, outcomes = seen
    outcomes.extend([ServerError(503), _Resp()])
    llm.call_gemini("evidence", "draft")
    assert len(calls) == 2
