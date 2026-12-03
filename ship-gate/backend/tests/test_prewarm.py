"""Prewarm when a release starts: POST /api/v1/warm.

The service scales to zero. Measured 3 Dec 2026: the first release after idle
rang in ~3.3 s and its Gemini verdict took 10-19 s; a warm-up thread at startup
was starved because Cloud Run throttles CPU between requests (it finished 43 s
after the container started). The CI workflow, the console and the phone page
now call /api/v1/warm when they start. The warm-up runs inside that request so
the CPU is allocated. It runs at most once per SHIPGATE_WARM_EVERY_S (600 s),
never on the fake model, and counts against the daily cap. Nothing here dials Google.
"""

import pytest

from shipgate import llm


@pytest.fixture
def warm_calls(monkeypatch):
    made = []
    monkeypatch.setenv("SHIPGATE_LLM", "gemini")
    monkeypatch.setattr(llm, "warm_up", lambda: made.append(1) or True)
    llm.reset_warm()
    yield made
    llm.reset_warm()


def test_warm_runs_once_then_skips_inside_the_window(client, warm_calls):
    first = client.post("/api/v1/warm").json()
    second = client.post("/api/v1/warm").json()
    assert first["warmed"] is True and first["skipped"] is False
    assert second["skipped"] is True
    assert warm_calls == [1]


def test_warm_runs_again_after_the_window(client, warm_calls, monkeypatch):
    monkeypatch.setenv("SHIPGATE_WARM_EVERY_S", "1")
    clock = [1000.0]
    monkeypatch.setattr(llm, "_now_s", lambda: clock[0])
    client.post("/api/v1/warm")
    clock[0] += 2
    client.post("/api/v1/warm")
    assert warm_calls == [1, 1]


def test_failed_warm_backs_off_then_retries(client, monkeypatch):
    tries = []
    monkeypatch.setenv("SHIPGATE_LLM", "gemini")
    monkeypatch.setattr(llm, "warm_up", lambda: tries.append(1) and False)
    llm.reset_warm()
    clock = [1000.0]
    monkeypatch.setattr(llm, "_now_s", lambda: clock[0])
    a = client.post("/api/v1/warm").json()
    b = client.post("/api/v1/warm").json()
    assert a["warmed"] is False and b["skipped"] is True, "a failure backs off (60 s) instead of retrying at once"
    clock[0] += 61
    c = client.post("/api/v1/warm").json()
    assert c["skipped"] is False
    assert len(tries) == 2
    llm.reset_warm()


def test_fake_model_never_dials(client):
    llm.reset_warm()
    body = client.post("/api/v1/warm").json()
    assert body["warmed"] is False
    assert body["model"] == "fake"
    llm.reset_warm()


def test_warm_has_its_own_daily_limit(client, warm_calls, monkeypatch):
    monkeypatch.setenv("SHIPGATE_WARM_PER_DAY", "2")
    monkeypatch.setenv("SHIPGATE_WARM_EVERY_S", "1")
    clock = [1000.0]
    monkeypatch.setattr(llm, "_now_s", lambda: clock[0])
    for _ in range(5):
        client.post("/api/v1/warm")
        clock[0] += 5
    assert warm_calls == [1, 1]
