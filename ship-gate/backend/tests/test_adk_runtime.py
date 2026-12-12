"""Which agent runtime ran: ADK or the local tool loop. Health must never claim ADK it did not use.

No test here dials a model. The fake google.adk modules stand in for the package; the last test uses the
real package when it is installed (skipped otherwise) with a scripted model, so nothing leaves the machine.
"""

import importlib.machinery
import sys
import time
import types

import pytest

from shipgate import llm, tools


class FakeBox:
    """Stands in for install_tools.ToolBox: four no-argument methods that return plain text."""

    def __init__(self):
        self.read = []

    def _text(self, name):
        self.read.append(name)
        return f"{name} text"

    def osv_lookup(self):
        return self._text("osv_lookup")

    def registry_facts(self):
        return self._text("registry_facts")

    def install_scripts(self):
        return self._text("install_scripts")

    def file_list_diff(self):
        return self._text("file_list_diff")


@pytest.fixture(autouse=True)
def _fresh_runtime():
    tools.reset_runtime()
    yield
    tools.reset_runtime()


def _module(name, **attrs):
    mod = types.ModuleType(name)
    mod.__spec__ = importlib.machinery.ModuleSpec(name, None)
    mod.__dict__.update(attrs)
    return mod


def fake_adk(monkeypatch, calls, sleep=0.0):
    """A fake google.adk whose Runner calls every declared tool once, like a model asking for all four."""

    class Agent:
        def __init__(self, **kw):
            self.kw = kw

    class RunConfig:
        def __init__(self, **kw):
            self.kw = kw

    class Gemini:
        def __init__(self, **kw):
            self.kw = kw

    class Session:
        id = "s1"

    class Service:
        def create_session_sync(self, **kw):
            return Session()

    class InMemoryRunner:
        def __init__(self, agent, app_name):
            self.agent = agent
            self.session_service = Service()

        def run(self, **kw):
            calls.append(kw)
            time.sleep(sleep)
            self.agent.kw["before_model_callback"](callback_context=None, llm_request=None)
            for fn in self.agent.kw["tools"]:
                ctx = types.SimpleNamespace(actions=types.SimpleNamespace(skip_summarization=False))
                fn(tool_context=ctx)
                assert ctx.actions.skip_summarization is True
            yield "event"

    class Content:
        def __init__(self, role, parts):
            self.parts = parts

    class Part:
        def __init__(self, text):
            self.text = text

    google = sys.modules.get("google") or _module("google")
    for name, mod in {
        "google": google,
        "google.adk": _module("google.adk"),
        "google.adk.agents": _module("google.adk.agents", Agent=Agent, RunConfig=RunConfig),
        "google.adk.runners": _module("google.adk.runners", InMemoryRunner=InMemoryRunner),
        "google.adk.models": _module("google.adk.models", Gemini=Gemini),
        "google.genai": _module("google.genai"),
        "google.genai.types": _module("google.genai.types", Content=Content, Part=Part),
    }.items():
        monkeypatch.setitem(sys.modules, name, mod)


def test_health_says_local_when_adk_is_missing(client, monkeypatch):
    monkeypatch.setitem(sys.modules, "google.adk", None)
    body = client.get("/api/v1/health").json()
    runtime = body["agent_runtime"]
    assert runtime["installed"] is False
    assert runtime["mode"] == "local"
    assert runtime["last_run"] is None
    assert "not installed" in runtime["reason"]
    assert tools.adk_runner(FakeBox()) is None


def test_health_says_installed_not_run_until_a_run(client, monkeypatch):
    fake_adk(monkeypatch, [])
    monkeypatch.setenv("SHIPGATE_LLM", "gemini")
    runtime = client.get("/api/v1/health").json()["agent_runtime"]
    assert runtime["installed"] is True
    assert runtime["mode"] == "adk"
    assert runtime["last_run"] is None
    assert "not yet run" in runtime["reason"]


def test_fake_mode_never_uses_adk(client, monkeypatch):
    for name in [n for n in sys.modules if n == "google.adk" or n.startswith("google.adk.")]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setenv("SHIPGATE_LLM", "fake")
    box = FakeBox()
    assert llm.adk_tool_step(box) is None
    llm.investigate("evidence", "draft")
    runtime = client.get("/api/v1/health").json()["agent_runtime"]
    assert runtime["mode"] == "local"
    assert runtime["last_run"] is None
    assert box.read == []
    assert "google.adk" not in sys.modules


def test_adk_refuses_without_paid_calls_and_records_nothing(monkeypatch):
    calls = []
    fake_adk(monkeypatch, calls)
    monkeypatch.setenv("SHIPGATE_LLM", "gemini")
    monkeypatch.delenv("SHIPGATE_ALLOW_PAID_CALLS", raising=False)
    step = llm.adk_tool_step(FakeBox())
    with pytest.raises(llm.PaidCallsDisabled):
        step("evidence", "draft")
    assert calls == []
    assert tools.agent_runtime()["last_run"] is None


def test_adk_run_is_recorded_when_it_runs(monkeypatch):
    calls = []
    fake_adk(monkeypatch, calls)
    monkeypatch.setenv("SHIPGATE_LLM", "gemini")
    monkeypatch.setenv("SHIPGATE_ALLOW_PAID_CALLS", "1")
    monkeypatch.setenv("GEMINI_API_KEY", "test-not-a-key")
    monkeypatch.setattr(llm, "reserve_call", lambda: None)
    box = FakeBox()
    out = llm.adk_tool_step(box)("evidence", "draft")
    assert len(calls) == 1
    assert calls[0]["run_config"].kw == {"max_llm_calls": 2}
    assert out["runtime"] == "adk"
    assert out["tool_calls"] == list(tools.TOOL_NAMES)
    assert out["excerpts"] == [(name, f"{name} text") for name in tools.TOOL_NAMES]
    runtime = tools.agent_runtime()
    assert runtime["last_run"] == "adk" and runtime["mode"] == "adk"


def test_adk_failure_fails_closed_and_is_not_recorded(monkeypatch):
    calls = []
    fake_adk(monkeypatch, calls)
    monkeypatch.setenv("SHIPGATE_LLM", "gemini")
    monkeypatch.setenv("SHIPGATE_ALLOW_PAID_CALLS", "1")
    monkeypatch.setenv("GEMINI_API_KEY", "test-not-a-key")

    def broke():
        raise RuntimeError("quota")

    monkeypatch.setattr(llm, "reserve_call", broke)
    with pytest.raises(llm.ModelFailed):
        llm.adk_tool_step(FakeBox())("evidence", "draft")
    assert tools.agent_runtime()["last_run"] is None


def test_adk_run_past_the_deadline_fails_closed(monkeypatch):
    calls = []
    fake_adk(monkeypatch, calls, sleep=1.0)
    monkeypatch.setenv("SHIPGATE_LLM", "gemini")
    monkeypatch.setenv("SHIPGATE_ALLOW_PAID_CALLS", "1")
    monkeypatch.setenv("GEMINI_API_KEY", "test-not-a-key")
    monkeypatch.setenv("SHIPGATE_ADK_DEADLINE_S", "0.2")
    monkeypatch.setattr(llm, "reserve_call", lambda: None)
    started = time.monotonic()
    with pytest.raises(llm.ModelFailed, match="timed out"):
        llm.adk_tool_step(FakeBox())("evidence", "draft")
    assert time.monotonic() - started < 0.9
    assert tools.agent_runtime()["last_run"] is None


def test_real_adk_model_takes_our_client_settings(monkeypatch):
    """Only with google-adk installed: catches a wrong Gemini(...) signature. Building a client dials nothing."""
    pytest.importorskip("google.adk")
    from google.adk.models import Gemini

    monkeypatch.setenv("GEMINI_API_KEY", "test-not-a-key")
    monkeypatch.delenv("SHIPGATE_GCP_PROJECT", raising=False)
    model = tools._adk_model()
    assert isinstance(model, Gemini)
    assert model.model == "gemini-3.8-flash"
    assert model.client_kwargs["api_key"] == "test-not-a-key"
    assert model.api_client._api_client._http_options.timeout == llm.request_timeout_ms()


def test_real_adk_runs_the_tools_with_a_scripted_model(monkeypatch):
    """Only when google-adk is installed (the image extra). The model is scripted: no network."""
    pytest.importorskip("google.adk")
    from google.adk.models.base_llm import BaseLlm
    from google.adk.models.llm_response import LlmResponse
    from google.genai import types as gtypes

    seen = []

    class Scripted(BaseLlm):
        model: str = "scripted"

        async def generate_content_async(self, llm_request, stream=False):
            seen.append(llm_request)
            parts = [gtypes.Part(function_call=gtypes.FunctionCall(name=n, args={})) for n in tools.TOOL_NAMES]
            yield LlmResponse(content=gtypes.Content(role="model", parts=parts))

    monkeypatch.setenv("SHIPGATE_LLM", "gemini")
    monkeypatch.setenv("SHIPGATE_ALLOW_PAID_CALLS", "1")
    monkeypatch.setenv("GEMINI_API_KEY", "test-not-a-key")
    monkeypatch.setattr(llm, "reserve_call", lambda: None)
    monkeypatch.setattr(tools, "_adk_model", lambda: Scripted())
    box = FakeBox()
    out = llm.adk_tool_step(box)("evidence <<fence>>", "draft")
    assert sorted(out["tool_calls"]) == sorted(tools.TOOL_NAMES)
    # skip_summarization: the tool text never goes back to the model, so it is called once.
    assert len(seen) == 1
    assert tools.agent_runtime()["last_run"] == "adk"
