"""Pass 20: real Gemini paths fail closed. Every client here is injected. Nothing dials Google."""

from __future__ import annotations

import pytest

from shipgate import llm


class Boom(Exception):
    pass


class _Models:
    def __init__(self, error: Exception | None, text: str = "pass") -> None:
        self.error = error
        self.text = text
        self.calls = 0

    def generate_content(self, **_kwargs):
        self.calls += 1
        if self.error is not None:
            raise self.error

        class _Reply:
            text = self.text
            usage_metadata = None

        return _Reply()


class _Client:
    def __init__(self, error: Exception | None, text: str = "pass") -> None:
        self.models = _Models(error, text)


@pytest.fixture()
def fake_clients(monkeypatch):
    made: list[dict] = []
    state = {"error": None, "text": "pass", "client": None}

    def factory(**options):
        made.append(options)
        state["client"] = _Client(state["error"], state["text"])
        return state["client"]

    monkeypatch.setattr(llm, "make_client", factory)
    llm.reset_budget()
    yield made, state
    llm.reset_budget()


def _gemini_env(monkeypatch):
    monkeypatch.setenv("SHIPGATE_LLM", "gemini")
    monkeypatch.setenv("SHIPGATE_ALLOW_PAID_CALLS", "1")
    monkeypatch.setenv("GEMINI_API_KEY", "test-not-a-key")
    monkeypatch.delenv("SHIPGATE_GCP_PROJECT", raising=False)
    # These tests check the synchronous error path; the background path is in test_verdict_in_background.py.
    monkeypatch.setenv("SHIPGATE_ASYNC_VERDICT", "0")


@pytest.mark.parametrize("error", [TimeoutError("read timed out"), Boom("403 PERMISSION_DENIED"), Boom("429 RESOURCE_EXHAUSTED")])
def test_investigator_error_gives_a_held_gate_not_a_500(client, monkeypatch, fake_clients, error):
    made, state = fake_clients
    state["error"] = error
    _gemini_env(monkeypatch)
    response = client.post("/api/v1/talk", json={"text": "ship demo-payments"})
    assert response.status_code == 200
    gate = response.json()["gate"]
    assert gate["status"] == "held"
    assert gate["decision"] == "hold"
    assert gate["fail_closed"] is True
    assert "model failed" in gate["verdict"]
    assert gate["live_gemini"] is False
    assert made, "the injected client was used"


def test_investigator_client_gets_a_request_timeout(client, monkeypatch, fake_clients):
    made, _state = fake_clients
    _gemini_env(monkeypatch)
    monkeypatch.setenv("SHIPGATE_GEMINI_TIMEOUT_MS", "1500")
    client.post("/api/v1/talk", json={"text": "ship demo-payments"})
    assert made[0]["http_options"]["timeout"] == 1500


def _reviewer_env(monkeypatch):
    monkeypatch.setenv("SHIPGATE_REVIEWER", "gemini")
    monkeypatch.setenv("SHIPGATE_ALLOW_PAID_CALLS", "1")
    monkeypatch.setenv("SHIPGATE_GCP_PROJECT", "test-project")
    monkeypatch.setenv("SHIPGATE_GCP_REGION", "us-central1")


@pytest.mark.parametrize("error", [TimeoutError("deadline"), Boom("403"), Boom("quota")])
def test_reviewer_error_fails_closed(monkeypatch, fake_clients, error):
    from shipgate.reviewer import review_answer

    made, state = fake_clients
    state["error"] = error
    _reviewer_env(monkeypatch)
    result = review_answer("I need lodahs and accept the install script risk", {"package": "lodahs", "findings": []})
    assert result["verdict"] == "ask_follow_up"
    assert result["model_failed"] is True
    assert "model failed" in result["label"].lower()
    assert result["live_gemini"] is False
    assert made[0]["http_options"]["timeout"] > 0


def test_reviewer_counts_against_the_call_cap(monkeypatch, fake_clients):
    from shipgate.reviewer import review_answer

    made, _state = fake_clients
    _reviewer_env(monkeypatch)
    monkeypatch.setenv("SHIPGATE_MAX_CALLS", "1")
    first = review_answer("I need lodahs and accept the install script risk", {"package": "lodahs", "findings": []})
    assert first["verdict"] == "pass"
    second = review_answer("I need lodahs and accept the install script risk", {"package": "lodahs", "findings": []})
    assert second["verdict"] == "ask_follow_up"
    assert len(made) == 1, "the second call was refused before a client was built"


def test_reviewer_failure_through_the_api_keeps_go_refused(client, monkeypatch, fake_clients):
    _made, state = fake_clients
    state["error"] = Boom("503 unavailable")
    opened = client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()
    _reviewer_env(monkeypatch)
    sid, sha = opened["session_id"], opened["gate"]["artefact_sha256"]
    reason = client.post(f"/api/v1/voice/{sid}/utterance", json={"text": "lodahs fixes the date bug, I accept the risk"})
    assert reason.status_code == 200
    assert reason.json()["reviewer"]["model_failed"] is True
    gate = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
    assert gate["reviewer"]["model_failed"] is True
    went = client.post(f"/api/v1/voice/{sid}/utterance", json={"text": "go", "artefact_sha256": sha}).json()
    assert went["accepted"] is False


def test_default_run_never_builds_a_client(client, monkeypatch):
    built = []
    monkeypatch.setattr(llm, "make_client", lambda **o: built.append(o))
    opened = client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()
    client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={"text": "lodahs fixes the date bug, I accept the new publisher and the install script"},
    )
    assert built == []
