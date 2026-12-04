"""Gemini Live relay with a fake live client. No network, no google-genai import needed."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from shipgate import live_relay
from shipgate.live_relay import ERROR_TEXT, handle_live_tool

GOOD = "I need tzdata-lite for the timezone fix, it is a new package and the install script fetches timezone data, I accept the risk"


# Fake SDK objects


def _msg(server_content=None, tool_call=None, usage_metadata=None, go_away=None):
    return SimpleNamespace(
        server_content=server_content,
        tool_call=tool_call,
        usage_metadata=usage_metadata,
        go_away=go_away,
        voice_activity=None,
        voice_activity_detection_signal=None,
    )


def _content(**kw):
    base = dict(input_transcription=None, output_transcription=None, model_turn=None, interrupted=None, turn_complete=None)
    base.update(kw)
    return _msg(server_content=SimpleNamespace(**base))


def heard(text, finished=True):
    return _content(input_transcription=SimpleNamespace(text=text, finished=finished))


def said(text):
    return _content(output_transcription=SimpleNamespace(text=text, finished=True))


def audio(data: bytes):
    return _content(model_turn=SimpleNamespace(parts=[SimpleNamespace(inline_data=SimpleNamespace(data=data))]))


def done():
    return _content(turn_complete=True)


def interrupted():
    return _content(interrupted=True)


def call(name, args=None, call_id="c1"):
    return _msg(tool_call=SimpleNamespace(function_calls=[SimpleNamespace(name=name, args=args or {}, id=call_id)]))


def usage(in_audio=0, in_text=0, out_audio=0, out_text=0):
    def detail(modality, count):
        return SimpleNamespace(modality=SimpleNamespace(value=modality), token_count=count)

    return _msg(
        usage_metadata=SimpleNamespace(
            prompt_tokens_details=[detail("AUDIO", in_audio), detail("TEXT", in_text)],
            response_tokens_details=[detail("AUDIO", out_audio), detail("TEXT", out_text)],
            prompt_token_count=in_audio + in_text,
            response_token_count=out_audio + out_text,
            total_token_count=in_audio + in_text + out_audio + out_text,
        )
    )


class FakeSession:
    """Each send wakes the next scripted turn. receive() yields one turn per call, like the SDK."""

    def __init__(self, turns):
        self.turns = list(turns)
        self.realtime = []
        self.client_content = []
        self.tool_responses = []
        self._event = None

    def _wake(self):
        if self._event is None:
            self._event = asyncio.Event()
        self._event.set()

    async def send_client_content(self, **kw):
        self.client_content.append(kw)
        self._wake()

    async def send_realtime_input(self, **kw):
        self.realtime.append(kw)
        self._wake()

    async def send_tool_response(self, function_responses):
        self.tool_responses.append(function_responses)
        self._wake()

    async def receive(self):
        if self._event is None:
            self._event = asyncio.Event()
        await self._event.wait()
        self._event.clear()
        if not self.turns:
            await asyncio.sleep(3600)
            return
        for item in self.turns.pop(0):
            if isinstance(item, BaseException):
                raise item
            yield item


class FakeClient:
    def __init__(self, session=None, connect_error=None):
        self.session = session
        self.connect_error = connect_error
        self.seen = {}
        outer = self

        class Connect:
            async def __aenter__(self):
                if outer.connect_error:
                    raise outer.connect_error
                return outer.session

            async def __aexit__(self, *_exc):
                return False

        class Live:
            def connect(self, model=None, config=None):
                outer.seen["model"] = model
                outer.seen["config"] = config
                return Connect()

        self.aio = SimpleNamespace(live=Live())


@pytest.fixture()
def live_on(monkeypatch):
    live_relay.reset_live_state()
    monkeypatch.setenv("SHIPGATE_LIVE", "gemini")
    monkeypatch.setenv("SHIPGATE_ALLOW_PAID_CALLS", "1")
    built = []

    def install(client):
        monkeypatch.setattr(live_relay, "_client_factory", lambda: built.append(client) or client)
        return built

    yield install
    live_relay.reset_live_state()


def _open(client):
    opened = client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()
    assert opened["accepted"] is True
    return opened


def _next(ws):
    message = ws.receive()
    if message.get("bytes") is not None:
        return {"type": "_audio", "bytes": message["bytes"]}
    if message.get("type") == "websocket.close":
        return {"type": "_closed"}
    return json.loads(message["text"])


def _until(ws, predicate, limit=40):
    seen = []
    for _ in range(limit):
        message = _next(ws)
        seen.append(message)
        if predicate(message):
            return seen
    raise AssertionError(f"not seen: {seen}")


# Off by default


def test_live_socket_is_off_by_default_and_builds_no_client(client, monkeypatch):
    live_relay.reset_live_state()
    monkeypatch.delenv("SHIPGATE_LIVE", raising=False)
    built = []
    monkeypatch.setattr(live_relay, "_client_factory", lambda: built.append(1))
    opened = _open(client)
    with client.websocket_connect(f"/ws/live/{opened['session_id']}") as ws:
        message = _next(ws)
    assert message["type"] == "relay_off"
    assert message["live_gemini"] is False
    assert message["credential_in_app"] is False
    monkeypatch.setenv("SHIPGATE_LIVE", "gemini")
    monkeypatch.delenv("SHIPGATE_ALLOW_PAID_CALLS", raising=False)
    with client.websocket_connect(f"/ws/live/{opened['session_id']}") as ws:
        assert _next(ws)["type"] == "relay_off"
    assert built == []
    health = client.get("/api/v1/health").json()
    assert health["live_enabled"] is False
    assert health["live_model"] == "gemini-3.8-live"
    assert health["live_gemini"] is False
    assert health["live_provider_label"] == "off"


def test_config_matches_the_sdk_shapes(monkeypatch):
    monkeypatch.delenv("SHIPGATE_LIVE_VOICE", raising=False)
    monkeypatch.delenv("SHIPGATE_LIVE_LANGUAGE", raising=False)
    config = live_relay.live_config()
    assert config["response_modalities"] == ["AUDIO"]
    assert config["speech_config"] == {"voice_config": {"prebuilt_voice_config": {"voice_name": "Despina"}}, "language_code": "en-IN"}
    assert config["input_audio_transcription"] == {} and config["output_audio_transcription"] == {}
    declarations = config["tools"][0]["function_declarations"]
    assert {item["name"] for item in declarations} == {"get_hold_reasons", "submit_reason", "say_go", "hold", "stop", "widen", "rollback"}
    for item in declarations:
        assert set(item) <= {"name", "description", "parameters", "behavior"}
        if "parameters" in item:
            assert item["parameters"]["type"] == "OBJECT"
            assert set(item["parameters"]["required"]) <= set(item["parameters"]["properties"])
    # End of speech is tuned (1000 ms silence, 300 ms prefix). 500 ms split a real spoken reason on 4 Dec 2026
    # (see test_live_latency.py). SHIPGATE_LIVE_VAD=default restores the server's own.
    assert config["realtime_input_config"] == {"automatic_activity_detection": {"silence_duration_ms": 1000, "prefix_padding_ms": 300}}
    monkeypatch.setenv("SHIPGATE_LIVE_VOICE", "Sulafat")
    monkeypatch.setenv("SHIPGATE_LIVE_LANGUAGE", "none")
    config = live_relay.live_config()
    assert config["speech_config"] == {"voice_config": {"prebuilt_voice_config": {"voice_name": "Sulafat"}}}


# The full relay with a fake client


def test_relay_routes_tools_through_the_engine(client, live_on, monkeypatch):
    monkeypatch.setenv("SHIPGATE_ALLOW_FIXTURE_MUTATION", "1")
    opened = _open(client)
    gid, sid, sha = opened["gate_id"], opened["session_id"], opened["gate"]["artefact_sha256"]
    prefix = sha[:8]
    session = FakeSession(
        [
            [call("get_hold_reasons", call_id="t0")],
            [said("This is held. tzdata-lite is new and runs an install script."), audio(b"\x01\x02" * 10), usage(0, 300, 40, 12), done()],
            [heard("go " + prefix), call("say_go", {"digest_prefix": prefix}, "t1")],
            [said("The reviewer has not passed yet."), done()],
            [heard(GOOD), call("submit_reason", {"text": "model paraphrase"}, "t2")],
            [said("The reviewer passed."), audio(b"\x03\x04"), done()],
            [heard("haan go " + prefix), call("say_go", {"digest_prefix": prefix}, "t3")],
            [interrupted(), done()],
        ]
    )
    fake = FakeClient(session)
    built = live_on(fake)
    with client.websocket_connect(f"/ws/live/{sid}") as ws:
        ready = _next(ws)
        assert ready["type"] == "ready" and ready["model"] == "gemini-3.8-live"
        tools = []
        seen = _until(ws, lambda m: m["type"] == "_audio")
        tools += [m for m in seen if m["type"] == "tool"]
        assert tools[0]["name"] == "get_hold_reasons" and tools[0]["accepted"] is True
        assert any(m["type"] == "transcript" and m["who"] == "gate" for m in seen)
        ws.send_bytes(b"\x00\x00" * 160)
        seen = _until(ws, lambda m: m["type"] == "tool")
        assert {"type": "transcript", "who": "you", "text": "go " + prefix, "final": True} in seen
        assert seen[-1]["name"] == "say_go" and seen[-1]["accepted"] is False
        assert seen[-1]["reason"] == "reviewer has not passed"
        _until(ws, lambda m: m["type"] == "transcript" and m["who"] == "gate")
        ws.send_json({"type": "audio", "data": "AAAA"})
        seen = _until(ws, lambda m: m["type"] == "tool")
        assert seen[-1]["name"] == "submit_reason" and seen[-1]["accepted"] is True
        _until(ws, lambda m: m["type"] == "_audio")
        ws.send_bytes(b"\x00\x00" * 160)
        seen = _until(ws, lambda m: m["type"] == "tool")
        assert seen[-1]["name"] == "say_go" and seen[-1]["accepted"] is True
        _until(ws, lambda m: m["type"] == "interrupted")
        ws.send_json({"type": "end"})
        assert _until(ws, lambda m: m["type"] in {"closed", "_closed"})[-1]["type"] in {"closed", "_closed"}
    assert built == [fake]
    assert fake.seen["model"] == "gemini-3.8-live"
    assert session.realtime[0]["audio"]["mime_type"] == "audio/pcm;rate=16000"
    response = session.tool_responses[0][0]
    assert response["id"] == "t0" and response["name"] == "get_hold_reasons"
    assert response["response"]["fence"].startswith("untrusted-data-")
    assert response["response"]["data"]["hash_prefix"] == prefix
    gate = client.get(f"/api/v1/gates/{gid}").json()
    # The model bound a go but did not ship. The gate's own ship tool still re-hashes.
    assert gate["status"] != "rolling_out"
    assert gate["reviewer"]["verdict"] == "pass"
    assert gate["reviewer"]["transcript"] == GOOD, "the reviewer scored the person's words, not the model's"
    kinds = [event["kind"] for event in gate["audit_events"]]
    assert "live.turn" in kinds and "live.tool" in kinds and "live.interrupted" in kinds
    turns = [event["payload"] for event in gate["audit_events"] if event["kind"] == "live.turn"]
    assert all(item["provider"] == "gemini-live" for item in turns)
    assert all(item["real"] is False for item in turns)
    assert gate["live"]["usage"]["tokens_in_text"] == 300
    assert gate["live"]["usage"]["tokens_out_audio"] == 40
    assert gate["live"]["succeeded"] is True
    assert gate["live_provider_label"] == "gemini-live"
    assert client.get("/api/v1/health").json()["live_provider_label"] == "gemini-live"
    cost = client.get("/api/v1/cost").json()["live"]
    assert cost["tokens"]["tokens_out_text"] == 12
    assert cost["measured"] is True
    latency = client.get("/api/v1/latency/decisions").json()["live_turns"]
    assert latency["n"] == 0, "fake sessions never feed the latency panel"
    client.post(f"/api/v1/gates/{gid}/fixture/flip-artefact-bit")
    shipped = client.post(f"/api/v1/gates/{gid}/tools/ship", headers={"X-Shipgate-Voice-Session": sid})
    assert shipped.status_code == 409


# Tool rules, without a socket


def test_go_before_a_reviewer_pass_is_refused_by_the_tool(client):
    opened = _open(client)
    sid, sha = opened["session_id"], opened["gate"]["artefact_sha256"]
    result = handle_live_tool("say_go", {"digest_prefix": sha[:8]}, sid, heard="go " + sha[:8])
    assert result["accepted"] is False
    assert result["reason"] == "reviewer has not passed"
    gate = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
    assert gate["status"] != "rolling_out"
    assert "voice.decision" in [event["kind"] for event in gate["audit_events"]]


def test_go_needs_the_person_to_say_go_and_the_right_prefix_in_strict_mode(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_SPOKEN_BUILD", "1")
    opened = _open(client)
    sid, sha = opened["session_id"], opened["gate"]["artefact_sha256"]
    handle_live_tool("submit_reason", {"text": "x"}, sid, heard=GOOD)
    unsaid = handle_live_tool("say_go", {"digest_prefix": sha[:8]}, sid, heard="the invoices are wrong")
    assert unsaid["accepted"] is False and "did not say go" in unsaid["reason"]
    wrong = "0000" if not sha.startswith("0000") else "ffff"
    mismatched = handle_live_tool("say_go", {"digest_prefix": wrong}, sid, heard="go " + wrong)
    assert mismatched["accepted"] is False and "prefix" in mismatched["reason"]
    short = handle_live_tool("say_go", {"digest_prefix": sha[:2]}, sid, heard="go")
    assert short["accepted"] is False
    good = handle_live_tool("say_go", {"digest_prefix": sha[:8]}, sid, heard="haan go " + sha[:8])
    assert good["accepted"] is True and good["shipped"] is False
    assert client.get(f"/api/v1/gates/{opened['gate_id']}").json()["status"] != "rolling_out"


def test_reason_tool_scores_the_transcript_not_the_model_text(client):
    opened = _open(client)
    sid = opened["session_id"]
    empty = handle_live_tool("submit_reason", {"text": GOOD}, sid, heard="")
    assert empty["accepted"] is False
    weak = handle_live_tool("submit_reason", {"text": GOOD}, sid, heard="just needed it")
    assert weak["accepted"] is False and weak["verdict"] == "ask_follow_up"


def test_hold_and_stop_tools_only_tighten(client):
    opened = _open(client)
    sid, gid = opened["session_id"], opened["gate_id"]
    held = handle_live_tool("hold", {}, sid)
    assert held["accepted"] is True and held["status"] == "held"
    stopped = handle_live_tool("stop", {}, sid)
    assert stopped["accepted"] is True
    assert client.get(f"/api/v1/gates/{gid}").json()["status"] == "stopped"
    unknown = handle_live_tool("ship", {"artefact_sha256": opened["gate"]["artefact_sha256"]}, sid)
    assert unknown["accepted"] is False


def test_tool_call_pushes_a_console_snapshot(client):
    opened = _open(client)
    with client.websocket_connect(f"/ws/console/{opened['gate_id']}") as socket:
        assert socket.receive_json()["type"] == "snapshot"
        handle_live_tool("get_hold_reasons", {}, opened["session_id"])
        pushed = socket.receive_json()
        assert pushed["type"] == "gate"
        assert pushed["live_tool"] == {"name": "get_hold_reasons", "accepted": True}


# Errors and caps


@pytest.mark.parametrize("where", ["connect", "receive"])
def test_sdk_error_closes_cleanly_and_keeps_the_gate_held(client, live_on, where):
    opened = _open(client)
    error = RuntimeError("500 internal")
    fake = FakeClient(connect_error=error) if where == "connect" else FakeClient(FakeSession([[error]]))
    live_on(fake)
    with client.websocket_connect(f"/ws/live/{opened['session_id']}") as ws:
        seen = _until(ws, lambda m: m["type"] == "error")
    assert seen[-1] == {"type": "error", "text": ERROR_TEXT}
    gate = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
    assert gate["status"] in {"awaiting", "held"}
    assert gate["decision"] == "hold"
    assert "live.error" in [event["kind"] for event in gate["audit_events"]]
    assert gate["live_provider_label"] == "off"
    assert client.get("/api/v1/health").json()["live_gemini"] is False


def test_session_cap_is_enforced(client, live_on, monkeypatch):
    monkeypatch.setenv("SHIPGATE_LIVE_MAX_SESSIONS", "1")
    opened = _open(client)
    live_on(FakeClient(FakeSession([])))
    with client.websocket_connect(f"/ws/live/{opened['session_id']}") as ws:
        assert _next(ws)["type"] == "ready"
        ws.send_json({"type": "end"})
        _until(ws, lambda m: m["type"] in {"closed", "_closed"})
    with client.websocket_connect(f"/ws/live/{opened['session_id']}") as ws:
        refused = _next(ws)
    assert refused["type"] == "error" and refused["code"] == "cap"
    assert "Gate stays held" in refused["text"]


def test_time_cap_is_enforced(client, live_on, monkeypatch):
    monkeypatch.setenv("SHIPGATE_LIVE_MAX_SECONDS", "0.3")
    opened = _open(client)
    live_on(FakeClient(FakeSession([])))
    with client.websocket_connect(f"/ws/live/{opened['session_id']}") as ws:
        assert _next(ws)["type"] == "ready"
        closed = _until(ws, lambda m: m["type"] == "closed")[-1]
    assert closed["reason"] == "time cap"
    assert client.get(f"/api/v1/gates/{opened['gate_id']}").json()["status"] != "rolling_out"


def test_unknown_live_session_is_refused(client, live_on):
    live_on(FakeClient(FakeSession([])))
    with client.websocket_connect("/ws/live/missing") as ws:
        message = _next(ws)
    assert message["type"] == "error" and "unknown session" in message["text"]


# Latency panel


def test_live_latency_counts_only_real_turns():
    from shipgate.latency_panel import live_turn_latency

    events = {
        "g1": [
            {"kind": "live.turn", "payload": {"real": True, "latency_ms": 400.0, "latency_source": "vad_end"}},
            {"kind": "live.turn", "payload": {"real": False, "latency_ms": 5.0}},
            {"kind": "live.turn", "payload": {"real": True, "latency_ms": None}},
        ]
    }
    report = live_turn_latency(events)
    assert report["source"] == "gemini-live"
    assert report["n"] == 1 and report["median_ms"] == 400.0
    assert report["end_of_speech_from"] == {"vad_end": 1}
    assert live_turn_latency({})["n"] == 0


def test_gemini_never_names_the_person_and_ignores_background_talk():
    """Rehearsal 4 Dec 2026: with a real phone call nearby, Gemini opened with 'Hello Nitin.'"""
    from shipgate.live_relay import SYSTEM_INSTRUCTION

    assert "Never call them by a name" in SYSTEM_INSTRUCTION
    assert "Ignore background talk" in SYSTEM_INSTRUCTION
