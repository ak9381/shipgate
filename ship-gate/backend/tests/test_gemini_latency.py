"""Text calls are shaped for speed: short answers, light thinking, one client.

Measured on the live service on 3 Dec 2026 (warm): opening a gate took
4.2 to 7.9 s, of which the investigator call was 3.3 to 4.6 s; it wrote a
long markdown report although the phone speaks fixed plain reasons. A
reviewer turn took 2.0 to 3.4 s to return one word. Each call also built a
new client (new connection and auth).

Now: the investigator asks for a verdict line plus at most three cited lines
with an output cap; the reviewer uses low thinking (minimal was refused live) and a cap; the
client is built once per settings and reused. Both levels can be changed by
env var without a deploy of new code. Nothing here dials Google.
"""

import pytest

from shipgate import llm, reviewer


class _Resp:
    text = "Verdict: hold. Install script [E1:1]."
    usage_metadata = None


@pytest.fixture
def seen(monkeypatch):
    calls, built = [], []

    class _Models:
        def generate_content(self, **kw):
            calls.append(kw)
            return _Resp()

    class _Client:
        models = _Models()

    def _make(**kw):
        built.append(kw)
        return _Client()

    monkeypatch.setattr(llm, "make_client", _make)
    monkeypatch.setattr(llm, "_retry_sleep", lambda _s: None)
    monkeypatch.setattr(llm, "reserve_call", lambda: None)
    monkeypatch.setenv("SHIPGATE_ALLOW_PAID_CALLS", "1")
    monkeypatch.setenv("SHIPGATE_GCP_PROJECT", "p")
    monkeypatch.setenv("SHIPGATE_GCP_REGION", "us-central1")
    for name in ("SHIPGATE_GEMINI_THINKING", "SHIPGATE_REVIEW_THINKING"):
        monkeypatch.delenv(name, raising=False)
    return calls, built


def test_reviewer_uses_low_thinking_and_a_small_cap(seen):
    calls, _ = seen
    reviewer.gemini_review("I diffed install.js against the last version", {"package": "esbuild"})
    cfg = calls[0]["config"]
    assert cfg["thinking_config"]["thinking_level"] == "low"  # minimal was refused by the live model
    assert 0 < cfg["max_output_tokens"] <= 1024


def test_reviewer_thinking_can_be_raised_by_env(seen, monkeypatch):
    calls, _ = seen
    monkeypatch.setenv("SHIPGATE_REVIEW_THINKING", "medium")
    reviewer.gemini_review("I diffed install.js against the last version", {"package": "esbuild"})
    assert calls[0]["config"]["thinking_config"]["thinking_level"] == "medium"


def test_investigator_is_capped_and_asks_for_a_short_cited_verdict(seen):
    calls, _ = seen
    llm.call_gemini("[E1:1] gate", "Verdict: hold [E1:1]")
    cfg = calls[0]["config"]
    assert cfg["thinking_config"]["thinking_level"] == "low"
    assert 0 < cfg["max_output_tokens"] <= 1024
    prompt = calls[0]["contents"]
    assert "Verdict:" in prompt
    assert "at most three" in prompt


def test_client_is_built_once_and_reused(seen):
    calls, built = seen
    llm.call_gemini("[E1:1] gate", "draft")
    llm.call_gemini("[E1:1] gate", "draft")
    reviewer.gemini_review("I diffed install.js against the last version", {"package": "esbuild"})
    reviewer.gemini_review("I diffed install.js against the last version", {"package": "esbuild"})
    assert len(calls) == 4
    assert len(built) == 1


def test_a_failed_call_drops_the_cached_client(seen, monkeypatch):
    calls, built = seen

    class Boom(Exception):
        code = 400

    class _Bad:
        class models:
            @staticmethod
            def generate_content(**_kw):
                raise Boom("bad request")

    monkeypatch.setattr(llm, "make_client", lambda **kw: built.append(kw) or _Bad())
    with pytest.raises(llm.ModelFailed):
        llm.call_gemini("[E1:1] gate", "draft")
    with pytest.raises(llm.ModelFailed):
        llm.call_gemini("[E1:1] gate", "draft")
    assert len(built) == 2
