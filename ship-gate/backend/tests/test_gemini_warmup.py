"""One small Gemini call at startup, so the first real release is not the slow one.

Measured on the live service (3 Dec 2026): the first investigator call on a
fresh instance took 18.4 s and hit the deadline; every call after it took
2.2-3.4 s. A warm-up call runs in the background at startup. It counts
against the daily cap like any call, runs only with real Gemini and paid
calls on, can be turned off with SHIPGATE_WARMUP=0, and never raises.
Nothing here dials Google.
"""

import pytest

from shipgate import llm


class _Resp:
    text = "ok"
    usage_metadata = None


@pytest.fixture
def seen(monkeypatch):
    calls = []

    class _Models:
        def generate_content(self, **kw):
            calls.append(kw)
            return _Resp()

    class _Client:
        models = _Models()

    monkeypatch.setattr(llm, "make_client", lambda **_kw: _Client())
    monkeypatch.setenv("SHIPGATE_LLM", "gemini")
    monkeypatch.setenv("SHIPGATE_ALLOW_PAID_CALLS", "1")
    monkeypatch.setenv("SHIPGATE_GCP_PROJECT", "p")
    monkeypatch.setenv("SHIPGATE_GCP_REGION", "us-central1")
    monkeypatch.delenv("SHIPGATE_WARMUP", raising=False)
    llm.reset_budget()
    yield calls
    llm.reset_budget()


def test_warmup_makes_one_small_call(seen):
    assert llm.warm_up() is True
    assert len(seen) == 1
    cfg = seen[0]["config"]
    assert cfg["thinking_config"]["thinking_level"] == "minimal"
    assert cfg["max_output_tokens"] <= 256


def test_warmup_counts_against_the_cap(seen, monkeypatch):
    monkeypatch.setenv("SHIPGATE_MAX_CALLS", "1")
    llm.reserve_call()
    assert llm.warm_up() is False
    assert seen == []


def test_warmup_off_switch(seen, monkeypatch):
    monkeypatch.setenv("SHIPGATE_WARMUP", "0")
    assert llm.warm_up() is False
    assert seen == []


def test_warmup_never_runs_on_the_fake(seen, monkeypatch):
    monkeypatch.setenv("SHIPGATE_LLM", "fake")
    assert llm.warm_up() is False
    assert seen == []


def test_warmup_never_runs_without_paid_calls(seen, monkeypatch):
    monkeypatch.delenv("SHIPGATE_ALLOW_PAID_CALLS", raising=False)
    assert llm.warm_up() is False
    assert seen == []


def test_warmup_swallows_errors(seen, monkeypatch):
    class _Bad:
        class models:
            @staticmethod
            def generate_content(**_kw):
                raise RuntimeError("boom")

    monkeypatch.setattr(llm, "make_client", lambda **_kw: _Bad())
    assert llm.warm_up() is False
