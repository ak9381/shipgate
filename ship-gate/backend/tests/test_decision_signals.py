"""Decision signals: measured speech facts about a decision. Not identity, not emotion. They only tighten."""

from __future__ import annotations

import json
import math
import struct

import pytest

from shipgate import decision_signals as ds
from shipgate.engine import _submit_reason
from shipgate.store import store

GOOD = "I need tzdata-lite for the timezone fix, it is a new package and the install script fetches timezone data, I accept the risk"
UNSURE = "I think I need tzdata-lite for the timezone fix, maybe, it is a new package and the install script fetches timezone data, I accept the risk"
ONE_HEDGE = "I think I need tzdata-lite for the timezone fix, it is a new package and the install script fetches timezone data, I accept the risk"
SURE_AGAIN = "Definitely, I need tzdata-lite for the timezone fix, it is a new package and the install script fetches timezone data, I accept the risk"


def _open(client):
    opened = client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()
    assert opened["accepted"] is True
    return opened


def _say(client, sid, text, sha=None, timing=None):
    body = {"text": text, "artefact_sha256": sha}
    if timing is not None:
        body["timing"] = timing
    response = client.post(f"/api/v1/voice/{sid}/utterance", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def _pcm(freq: float, seconds: float, amp: float = 0.3, rate: int = 16000) -> bytes:
    count = int(rate * seconds)
    return b"".join(struct.pack("<h", int(amp * 32767 * math.sin(2 * math.pi * freq * i / rate))) for i in range(count))


def _silence(seconds: float, rate: int = 16000) -> bytes:
    return b"\x00\x00" * int(rate * seconds)


# Wording


def test_hedges_and_certainty_words_are_counted_verbatim_in_english_and_hinglish():
    words = ds.wording("I think maybe it is fine, not sure. Shayad, lagta hai theek hai, pata nahi")
    assert words["hedges"] == ["i think", "maybe", "not sure", "shayad", "lagta hai", "pata nahi"]
    assert words["certainty"] == [], "'sure' inside 'not sure' is a hedge, not certainty"
    sure = ds.wording("Definitely. Confirmed, pakka, bilkul. I am sure.")
    assert sure["hedges"] == []
    assert sure["certainty"] == ["definitely", "confirmed", "pakka", "bilkul", "sure"]


def test_certainty_band_rule_is_text_and_inputs_not_a_model():
    low = ds.certainty_band(hedges=2, certainty=0, longest_pause_s=None, prior_followups=0)
    assert low["band"] == "low" and low["unsure_points"] == 2
    assert ds.certainty_band(hedges=1, certainty=0, longest_pause_s=None, prior_followups=0)["band"] == "medium"
    assert ds.certainty_band(hedges=1, certainty=1, longest_pause_s=None, prior_followups=0)["band"] == "high"
    assert ds.certainty_band(hedges=1, certainty=0, longest_pause_s=2.4, prior_followups=0)["band"] == "low"
    assert ds.certainty_band(hedges=0, certainty=0, longest_pause_s=1.9, prior_followups=1)["band"] == "medium"
    assert low["rule"] == ds.RULE and "No model" in ds.RULE
    assert set(low["inputs"]) == {"hedges", "certainty_words", "longest_pause_s", "prior_followups"}


def test_speech_rate_and_pauses_from_transcript_timing():
    timing = {"source": "browser-speech", "response_ms": 1200, "speech_ms": 4000, "marks": [[0, 2], [300, 4], [600, 6], [3100, 8], [3400, 10], [4000, 12]]}
    measured = ds.measure_utterance("one two three four five six seven eight nine ten eleven twelve", timing)
    assert measured["words"] == 12
    assert measured["rate_wps"] == 3.0
    assert measured["pauses"]["count"] == 1
    assert measured["pauses"]["longest_s"] == 2.5
    assert measured["pauses"]["source"] == "transcript timing gaps"
    assert measured["response_s"] == 1.2
    bare = ds.measure_utterance("no timing here", None)
    assert bare["rate_wps"] is None and bare["pauses"]["source"] == "none" and bare["response_s"] is None


def test_bad_timing_values_are_dropped_not_trusted():
    measured = ds.measure_utterance("a b c", {"speech_ms": "fast", "response_ms": -5, "marks": "x", "voice": {"pitch_hz_mean": 999}})
    assert measured["rate_wps"] is None and measured["response_s"] is None
    assert measured["voice"] is None, "voice aggregates are only taken from the server's own PCM meter"


# Voice meter (synthetic PCM)


def test_sine_wave_gives_a_stable_pitch_and_no_audio_is_kept():
    meter = ds.VoiceMeter()
    pcm = _pcm(200.0, 1.0)
    for start in range(0, len(pcm), 1280):  # 40 ms phone frames, not a multiple of 30 ms
        meter.feed(pcm[start : start + 1280])
    summary = meter.summary()
    assert summary["label"] == "voice variation, not emotion"
    assert summary["voiced_frames"] >= 25
    assert abs(summary["pitch_hz_mean"] - 200.0) < 6.0
    assert summary["pitch_hz_var"] < 4.0
    assert summary["pitch_n"] >= 8
    assert summary["loudness_dbfs_var"] < 0.5
    assert -14.0 < summary["loudness_dbfs_mean"] < -10.0
    for value in vars(meter).values():
        assert not (isinstance(value, (bytes, bytearray)) and len(value) >= ds.FRAME_BYTES), "no audio kept beyond one partial frame"
    assert "bytes" not in json.dumps(summary)


def test_pcm_pauses_are_counted_between_voiced_runs():
    meter = ds.VoiceMeter()
    meter.feed(_pcm(180.0, 0.6) + _silence(0.9) + _pcm(180.0, 0.6) + _silence(0.1) + _pcm(180.0, 0.3))
    timing = meter.timing()
    assert timing["pauses"]["count"] == 1
    assert 0.85 <= timing["pauses"]["longest_s"] <= 0.95
    assert timing["pauses"]["source"] == "Live PCM energy"
    assert 2.3 <= timing["speech_ms"] / 1000 <= 2.6


def test_silence_alone_has_no_pitch_and_no_pauses():
    meter = ds.VoiceMeter()
    meter.feed(_silence(1.0))
    summary = meter.summary()
    assert summary["voiced_frames"] == 0 and summary["pitch_hz_mean"] is None
    assert meter.timing()["pauses"]["count"] == 0


# Policy hook: only tightens


def test_low_certainty_asks_exactly_one_more_question_then_a_go_still_needs_the_hash(client):
    opened = _open(client)
    sid, gid, sha = opened["session_id"], opened["gate_id"], opened["gate"]["artefact_sha256"]
    # One hedge plus a long pause: low band here. (Two hedges would be the voice check's Hedging question instead.)
    first = _say(client, sid, ONE_HEDGE, timing={"source": "browser-speech", "response_ms": 900, "speech_ms": 6000, "marks": [[0, 3], [2600, 6]]})
    assert first["accepted"] is False
    assert first["reviewer"]["verdict"] == "ask_follow_up"
    assert first["reviewer"]["question"] == ds.QUESTION
    assert first["reviewer"]["certainty"]["band"] == "low"
    go = _say(client, sid, "go " + sha, sha)
    assert go["accepted"] is False and go["reason"] == "reviewer has not passed"
    # The second unsure answer is not asked again: exactly one extra question.
    second = _say(client, sid, ONE_HEDGE)
    assert second["reviewer"]["verdict"] == "pass"
    gate = client.get(f"/api/v1/gates/{gid}").json()
    kinds = [event["kind"] for event in gate["audit_events"]]
    assert kinds.count("signals.question") == 1
    question = next(event for event in gate["audit_events"] if event["kind"] == "signals.question")
    assert question["payload"]["band"] == "low" and question["payload"]["rule"] == ds.RULE
    assert gate["status"] != "rolling_out"
    bound = _say(client, sid, "go " + sha, sha)
    assert bound["accepted"] is True
    shipped = client.post(f"/api/v1/gates/{gid}/tools/ship", headers={"X-Shipgate-Voice-Session": sid})
    assert shipped.status_code == 200


def test_confident_words_never_turn_a_failing_reason_into_a_pass(client):
    opened = _open(client)
    sid = opened["session_id"]
    result = _say(client, sid, "Definitely, confirmed, pakka, bilkul. Absolutely sure. Just needed it.")
    assert result["reviewer"]["verdict"] != "pass"
    assert result["accepted"] is False


def test_hook_output_is_never_more_permissive_than_its_input(client):
    opened = _open(client)
    session = store.get_session(opened["session_id"])
    gate = store.get_gate(opened["gate_id"])
    for verdict in ("ask_follow_up", "escalate", "pass"):
        for text in (GOOD, UNSURE, SURE_AGAIN, "maybe maybe maybe", ""):
            session.review = {}
            for event in list(store.events):
                if event["kind"] == "signals.question":
                    store.events.remove(event)
            out = ds.apply_reason_signals(gate, session, text, {"verdict": verdict, "question": "q", "label": "l"})
            if verdict != "pass":
                assert out["verdict"] == verdict
            else:
                assert out["verdict"] in {"pass", "ask_follow_up"}


def test_signals_failure_fails_closed_to_the_one_question(client, monkeypatch):
    opened = _open(client)
    sid = opened["session_id"]

    def broken(*_args, **_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(ds, "reason_certainty", broken)
    result = _say(client, sid, GOOD)
    assert result["accepted"] is False
    assert result["reviewer"]["question"] == ds.QUESTION
    assert result["reviewer"]["certainty"]["band"] == "unknown"


def test_confident_reason_passes_unchanged(client):
    opened = _open(client)
    result = _say(client, opened["session_id"], GOOD)
    assert result["reviewer"]["verdict"] == "pass"
    assert result["reviewer"]["certainty"]["band"] in {"medium", "high"}


# Per-decision record, routes and the console payload


def test_decision_record_routes_and_approver_summary(client):
    opened = _open(client)
    sid, gid, sha = opened["session_id"], opened["gate_id"], opened["gate"]["artefact_sha256"]
    client.post(f"/api/v1/voice/{sid}/prompt-spoken")
    _say(client, sid, GOOD, timing={"source": "browser-speech", "response_ms": 1500, "speech_ms": 5000, "marks": [[0, 4], [300, 8], [2900, 12], [3300, 23]]})
    _say(client, sid, "go " + sha, sha)
    one = client.get(f"/api/v1/gates/{gid}/signals").json()
    assert one["decision"] == "go"
    assert one["digest_bound"] == sha[:12]
    assert one["approver"] == "approver" and one["approver_source"] == "default: no declared approver"
    assert one["response"]["first_words_s"] == 1.5 and one["response"]["n"] == 1
    assert one["response"]["source"].startswith("phone")
    assert one["pauses"]["count"] == 1 and one["pauses"]["longest_s"] == 2.6
    assert one["speech_rate"]["n"] == 1 and one["speech_rate"]["wps_mean"] == 4.6
    assert one["wording"]["n"] == 1
    assert one["certainty"]["band"] in {"low", "medium", "high"}
    assert one["voice"] is None and one["voice_note"] == "no Live audio in this session"
    assert one["reviewer_path"] == ["pass"]
    assert one["note"] == "Measured speech facts. Not identity, not emotion. Signals can only add a question; they never approve."
    gate = client.get(f"/api/v1/gates/{gid}").json()
    assert gate["signals"]["decision"] == "go"
    assert "signals.decision" in [event["kind"] for event in gate["audit_events"]]
    listing = client.get("/api/v1/signals/decisions").json()
    assert listing["n"] == 1 and listing["decisions"][0]["gate_id"] == gid
    assert listing["rule"] == ds.RULE
    assert listing["approvers"][0]["approver"] == "approver"
    summary = client.get("/api/v1/approvers/approver/signals").json()
    assert summary["decisions"]["n"] == 1
    assert summary["outcomes"] == {"go": 1, "hold": 0, "stop": 0}
    assert summary["response_s"]["median"] == 1.5 and summary["response_s"]["n"] == 1
    assert summary["followup_rate"]["n"] == 1
    assert summary["hedge_rate"]["value"] == 0.0
    assert sum(summary["certainty"].values()) == 1
    assert sum(summary["time_of_day_utc"].values()) == 1
    assert summary["series"][0]["response_s"] == 1.5
    empty = client.get("/api/v1/approvers/nobody/signals").json()
    assert empty["decisions"]["n"] == 0 and empty["response_s"]["median"] is None


def test_a_hold_and_a_stop_are_recorded_once_each(client):
    opened = _open(client)
    sid, gid = opened["session_id"], opened["gate_id"]
    _say(client, sid, "hold")
    client.post(f"/api/v1/gates/{gid}/stop")
    events = [event for event in store.events_for(gid) if event["kind"] == "signals.decision"]
    assert [event["payload"]["decision"] for event in events] == ["hold", "stop"]
    listing = client.get("/api/v1/signals/decisions").json()
    assert listing["n"] == 1 and listing["decisions"][0]["decision"] == "stop"


def test_empty_state_has_n_zero(client):
    listing = client.get("/api/v1/signals/decisions").json()
    assert listing == {**listing, "n": 0, "decisions": [], "approvers": []}
    assert client.get("/api/v1/gates/g_nope/signals").status_code == 404


def test_declared_speaker_is_the_approver_and_voice_is_never_used_for_identity(client):
    opened = _open(client)
    sid = opened["session_id"]
    gate = store.get_gate(opened["gate_id"])
    session = store.get_session(sid)
    _submit_reason(gate, session, GOOD, "@priya")
    signals = ds.gate_signals(gate)
    assert signals["approver"] == "priya"
    assert signals["approver_source"] == "declared speaker field"
    text = json.dumps(signals).lower()
    for word in ("angry", "stressed", "lying", "emotion detected", "speaker identified", "voiceprint"):
        assert word not in text


def test_live_relay_feeds_the_meter_and_stores_no_audio(client, monkeypatch):
    from tests.test_live_relay import FakeClient, FakeSession, call, done, heard

    from shipgate import live_relay

    live_relay.reset_live_state()
    monkeypatch.setenv("SHIPGATE_LIVE", "gemini")
    monkeypatch.setenv("SHIPGATE_ALLOW_PAID_CALLS", "1")
    # The reason turn waits for the phone's audio: one binary message wakes it.
    session = FakeSession([[call("get_hold_reasons", call_id="t0")], [done()], [heard(GOOD), call("submit_reason", {"text": "x"}, "t1")], [done()]])
    fake = FakeClient(session)
    monkeypatch.setattr(live_relay, "_client_factory", lambda: fake)
    opened = _open(client)
    sid, gid = opened["session_id"], opened["gate_id"]
    pcm = _pcm(220.0, 0.6)
    with client.websocket_connect(f"/ws/live/{sid}") as ws:
        assert json.loads(ws.receive()["text"])["type"] == "ready"
        while True:
            message = json.loads(ws.receive()["text"])
            if message["type"] == "tool":
                break
        ws.send_bytes(pcm)
        while True:
            message = json.loads(ws.receive()["text"])
            if message["type"] == "tool" and message["name"] == "submit_reason":
                break
        ws.send_json({"type": "end"})
    live_relay.reset_live_state()
    signals = client.get(f"/api/v1/gates/{gid}/signals").json()
    assert signals["voice"]["label"] == "voice variation, not emotion"
    assert signals["voice"]["source"] == "Live PCM 16 kHz, server side"
    assert abs(signals["voice"]["pitch_hz_mean"] - 220.0) < 8.0
    dumped = json.dumps(store.events_for(gid))
    assert len(dumped) < 200_000
    for event in store.events_for(gid):
        for value in event["payload"].values():
            assert not isinstance(value, (bytes, bytearray))


def test_default_run_never_dials_google(client, monkeypatch):
    import builtins

    real_import = builtins.__import__

    def guard(name, *args, **kwargs):
        if name.startswith("google"):
            raise AssertionError("default run imported " + name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guard)
    opened = _open(client)
    sid, sha = opened["session_id"], opened["gate"]["artefact_sha256"]
    _say(client, sid, UNSURE)
    _say(client, sid, GOOD)
    _say(client, sid, "go " + sha, sha)
    assert client.get("/api/v1/signals/decisions").json()["n"] == 1
