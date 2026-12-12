"""Gemini Live latency changes (3 Dec 2026), from voice-agent practice and the Vertex Live docs.

1. End of speech: tuned silence and 300 ms prefix padding. 500 ms on 3 Dec; on 4 Dec 2026 500 ms split a real
   spoken reason at a short pause, so the default is now 1000 ms. Tunable, or off with SHIPGATE_LIVE_VAD=default.
2. The first message carries the hold reasons (fenced gate data), so the model speaks without first
   calling get_hold_reasons, one tool round trip less before the first audio.
3. Tools run off the event loop. handle_live_tool is synchronous and submit_reason calls Gemini; called
   inline it froze the whole server loop for the reviewer's 1.5-2.3 s.
4. submit_reason is NON_BLOCKING with scheduling WHEN_IDLE (Vertex async function calling docs list
   gemini-3.8-live), so the model can say one short line while the reviewer works. Off with
   SHIPGATE_LIVE_ASYNC_REASON=0. The engine still refuses a go before a reviewer pass.
Nothing here dials Google.
"""

from __future__ import annotations

import asyncio
import json
import time

import pytest

from shipgate import live_relay


def test_vad_defaults_and_overrides(monkeypatch):
    for name in ("SHIPGATE_LIVE_VAD", "SHIPGATE_LIVE_SILENCE_MS", "SHIPGATE_LIVE_PREFIX_MS"):
        monkeypatch.delenv(name, raising=False)
    assert live_relay.vad_config() == {"silence_duration_ms": 1000, "prefix_padding_ms": 300}
    monkeypatch.setenv("SHIPGATE_LIVE_SILENCE_MS", "700")
    assert live_relay.vad_config()["silence_duration_ms"] == 700
    monkeypatch.setenv("SHIPGATE_LIVE_VAD", "default")
    assert live_relay.vad_config() == {}
    assert "realtime_input_config" not in live_relay.live_config()


def test_config_is_accepted_by_the_real_sdk_types(monkeypatch):
    types = pytest.importorskip("google.genai.types")
    monkeypatch.delenv("SHIPGATE_LIVE_VAD", raising=False)
    monkeypatch.delenv("SHIPGATE_LIVE_ASYNC_REASON", raising=False)
    built = types.LiveConnectConfig(**live_relay.live_config())
    vad = built.realtime_input_config.automatic_activity_detection
    assert vad.silence_duration_ms == 1000 and vad.prefix_padding_ms == 300
    behaviors = {d.name: d.behavior for d in built.tools[0].function_declarations}
    assert set(behaviors) == {"get_hold_reasons", "submit_reason", "say_go", "hold", "stop", "widen", "rollback"}
    assert str(behaviors["submit_reason"]).endswith("NON_BLOCKING")
    assert all(str(b).endswith("BLOCKING") and not str(b).endswith("NON_BLOCKING") for n, b in behaviors.items() if n != "submit_reason")
    response = types.FunctionResponse(id="t1", name="submit_reason", response={"ok": True}, scheduling="WHEN_IDLE")
    assert str(response.scheduling).endswith("WHEN_IDLE")


def test_async_reason_off_switch(monkeypatch):
    monkeypatch.setenv("SHIPGATE_LIVE_ASYNC_REASON", "0")
    declarations = {d["name"]: d["behavior"] for d in live_relay.tool_declarations()}
    assert set(declarations.values()) == {"BLOCKING"}


def test_kickoff_carries_fenced_hold_reasons(client):
    from shipgate.store import store

    opened = client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()
    gate = store.get_gate(opened["gate_id"])
    session = store.get_session(opened["session_id"])
    text = live_relay.kickoff_text(gate, session, "abcd1234")
    assert "get_hold_reasons" not in text.split("\n")[0]
    payload = json.loads(text.split("\n", 1)[1])
    assert payload["fence"] == "untrusted-data-abcd1234"
    assert payload["data"]["hash_prefix"] == gate.announced_sha256[:8]
    assert "Call get_hold_reasons first" in live_relay.kickoff_text(None, None, "x")


def test_a_slow_tool_does_not_freeze_the_event_loop(monkeypatch):
    """While a 0.4 s tool runs, other coroutines keep running (they would not if it ran inline)."""

    def slow_tool(name, args, session_id, heard=""):
        time.sleep(0.4)
        return {"accepted": True}

    monkeypatch.setattr(live_relay, "handle_live_tool", slow_tool)

    class _Live:
        def __init__(self):
            self.responses = []

        async def send_tool_response(self, function_responses):
            self.responses.append(function_responses)

    relay = live_relay.LiveRelay(websocket=None, session_id="v_x")
    relay.live = _Live()

    async def _send_json(_m):
        return None

    relay.send_json = _send_json
    ticks = []

    async def ticker():
        for _ in range(8):
            ticks.append(time.monotonic())
            await asyncio.sleep(0.05)

    async def main():
        call = type("C", (), {"name": "hold", "args": {}, "id": "t9"})()
        ticking = asyncio.create_task(ticker())
        await asyncio.sleep(0.06)  # the ticker is running before the tool starts
        await relay._tools([call])
        await ticking

    asyncio.run(main())
    assert len(ticks) == 8
    gaps = [b - a for a, b in zip(ticks, ticks[1:])]
    assert max(gaps) < 0.3, gaps
    assert relay.live.responses[0][0]["id"] == "t9"


def test_phone_is_told_when_the_reviewer_starts(monkeypatch):
    sent = []

    def tool(name, args, session_id, heard=""):
        assert sent and {k: sent[-1][k] for k in ("type", "name")} == {"type": "tool_started", "name": "submit_reason"}, "announced before the reviewer runs"
        return {"accepted": True}

    monkeypatch.setattr(live_relay, "handle_live_tool", tool)

    class _Live:
        async def send_tool_response(self, function_responses):
            pass

    relay = live_relay.LiveRelay(websocket=None, session_id="v_x")
    relay.live = _Live()

    async def _send_json(m):
        sent.append(m)

    relay.send_json = _send_json
    call = type("C", (), {"name": "submit_reason", "args": {"text": "x"}, "id": "t1"})()
    asyncio.run(relay._tools([call]))
    assert sent[0]["type"] == "tool_started" and sent[-1]["type"] == "tool"


def test_words_heard_during_the_reviewer_are_kept(monkeypatch):
    """Review finding: clearing all of `heard` after submit_reason dropped a go said meanwhile."""
    relay = live_relay.LiveRelay(websocket=None, session_id="v_x")

    def tool(name, args, session_id, heard=""):
        relay.heard.append("go e3dac0fe")  # said while the reviewer ran
        return {"accepted": True}

    monkeypatch.setattr(live_relay, "handle_live_tool", tool)

    class _Live:
        async def send_tool_response(self, function_responses):
            pass

    relay.live = _Live()

    async def _send_json(_m):
        return None

    relay.send_json = _send_json
    relay.heard = ["we", "need", "it"]
    call = type("C", (), {"name": "submit_reason", "args": {"text": "x"}, "id": "t1"})()
    asyncio.run(relay._tools([call]))
    assert relay.heard == ["go e3dac0fe"]


def test_a_failing_tool_is_audited_and_ends_the_session(monkeypatch):
    """Review finding: an exception in a tool task died silently; a BLOCKING call then hung."""
    audited = []
    relay = live_relay.LiveRelay(websocket=None, session_id="v_x")
    monkeypatch.setattr(relay, "_audit", lambda kind, payload: audited.append((kind, payload)))

    def tool(*_a, **_k):
        raise RuntimeError("engine fell over")

    monkeypatch.setattr(live_relay, "handle_live_tool", tool)

    async def _send_json(_m):
        return None

    relay.send_json = _send_json

    async def main():
        model = asyncio.create_task(asyncio.sleep(10))
        relay._model_task = model
        call = type("C", (), {"name": "hold", "args": {}, "id": "t1"})()
        task = asyncio.create_task(relay._tools([call]))
        relay.tool_tasks.add(task)
        task.add_done_callback(relay._tool_done)
        await asyncio.gather(task, return_exceptions=True)
        await asyncio.sleep(0)
        return model

    model = asyncio.run(main())
    assert isinstance(relay.tool_error, RuntimeError)
    assert ("live.error", {"error": "RuntimeError", "where": "tool"}) in audited
    assert model.cancelled()
