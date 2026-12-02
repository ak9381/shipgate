"""One retry on a transient Vertex error, then fail closed.

On 3 Dec 2026 the live service got a ServerError (5xx) from Vertex on a call
that had succeeded an hour earlier. A single retry with a short backoff covers
a transient 5xx or timeout. A client error (4xx) is not retried. A second
failure still holds the gate. Nothing here dials Google.
"""

import pytest

from shipgate import llm


class ServerError(Exception):
    pass


class ClientError(Exception):
    pass


class _Resp:
    text = "report"
    usage_metadata = None


def _client_factory(outcomes, calls):
    class _Models:
        def generate_content(self, **_kw):
            calls.append(1)
            outcome = outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

    class _Client:
        models = _Models()

    return lambda **_kw: _Client()


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SHIPGATE_GCP_PROJECT", "p")
    monkeypatch.setenv("SHIPGATE_GCP_REGION", "us-central1")
    monkeypatch.setattr(llm, "_retry_sleep", lambda _s: None, raising=False)


def test_transient_server_error_is_retried_once(monkeypatch):
    calls = []
    monkeypatch.setattr(llm, "make_client", _client_factory([ServerError("503"), _Resp()], calls))
    assert llm.call_gemini("evidence", "draft") == "report"
    assert len(calls) == 2


def test_client_error_is_not_retried(monkeypatch):
    calls = []
    monkeypatch.setattr(llm, "make_client", _client_factory([ClientError("404"), _Resp()], calls))
    with pytest.raises(llm.ModelFailed):
        llm.call_gemini("evidence", "draft")
    assert len(calls) == 1


def test_second_failure_still_fails_closed(monkeypatch):
    calls = []
    monkeypatch.setattr(llm, "make_client", _client_factory([ServerError("503"), ServerError("503")], calls))
    with pytest.raises(llm.ModelFailed):
        llm.call_gemini("evidence", "draft")
    assert len(calls) == 2
