"""Pass 21: the demo story uses a genuine new package (tzdata-lite). lodahs stays as the held lookalike.

Also the phone page fixes: unknown voice messages, tap-to-stop, silence after the prompt is spoken,
plain replies reach the reviewer, and a short spoken prompt.
"""

from __future__ import annotations

import time

import pytest

from shipgate.reviewer import LABEL, review_answer

GOOD = "I need tzdata-lite for the timezone fix, it is a new package and the install script fetches timezone data, I accept the risk"


def _open(client, text: str = "ship demo-payments") -> dict:
    opened = client.post("/api/v1/talk", json={"text": text}).json()
    assert opened["accepted"] is True, opened
    return opened


def _say(client, session_id: str, text: str, sha: str | None = None, **extra) -> dict:
    body = {"text": text, **({"artefact_sha256": sha} if sha else {}), **extra}
    return client.post(f"/api/v1/voice/{session_id}/utterance", json=body).json()


def _view(opened: dict) -> dict:
    return {"package": opened["gate"]["package"], "findings": opened["gate"]["findings"]}


# 1. Fixture story


def test_ship_demo_payments_uses_the_genuine_new_package(client):
    opened = _open(client)
    gate = opened["gate"]
    assert gate["package"] == "tzdata-lite"
    assert gate["status"] in {"awaiting", "held"}
    assert opened["decision"] != "allow"
    held = {item["name"] for item in gate["checks"] if item["decision"] != "allow"}
    assert "published age" in held
    assert "install scripts" in held
    assert "typosquat" not in held
    assert "maintainer change" not in held
    provenance = [item for item in gate["checks"] if item["name"] == "provenance"]
    assert provenance and provenance[0]["decision"] == "allow"


@pytest.mark.parametrize(
    "text",
    [
        GOOD,
        "tzdata-lite chahiye timezone fix ke liye, new package hai aur install script timezone data fetch karta hai, risk accept karta hoon",
        "We need tzdata lite for invoices in IST, it is brand new and it fetches timezone data on install, I am okay with that",
    ],
)
def test_natural_reasons_for_tzdata_lite_pass(client, text):
    assert review_answer(text, _view(_open(client)))["verdict"] == "pass"


@pytest.mark.parametrize(
    "text",
    [
        "just needed it",
        "I need tzdata-lite for the timezone fix please let it through now",
        "it is a new package and the install script fetches timezone data, I accept the risk",
        "I need tzdata-lite for the timezone fix, it is a new package and the install script fetches timezone data",
    ],
)
def test_weak_reasons_for_tzdata_lite_do_not_pass(client, text):
    assert review_answer(text, _view(_open(client)))["verdict"] != "pass"


def test_happy_path_reason_go_bound_then_bit_flip_refused(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_ALLOW_FIXTURE_MUTATION", "1")
    opened = _open(client)
    gid, sid, sha = opened["gate_id"], opened["session_id"], opened["gate"]["artefact_sha256"]
    early = _say(client, sid, "go", sha)
    assert early["accepted"] is False and early["reason"] == "reviewer has not passed"
    reason = _say(client, sid, GOOD)
    assert reason["reviewer"]["verdict"] == "pass"
    assert reason["reviewer"]["label"] == LABEL
    went = _say(client, sid, "go", sha)
    assert went["accepted"] is True and went["intent"] == "go"
    assert client.post(f"/api/v1/gates/{gid}/fixture/flip-artefact-bit").status_code == 200
    shipped = client.post(f"/api/v1/gates/{gid}/tools/ship", headers={"X-Shipgate-Voice-Session": sid})
    assert shipped.status_code == 409
    assert client.get(f"/api/v1/gates/{gid}").json()["status"] != "rolling_out"


def test_happy_path_ships_when_the_bytes_are_unchanged(client):
    opened = _open(client)
    gid, sid, sha = opened["gate_id"], opened["session_id"], opened["gate"]["artefact_sha256"]
    _say(client, sid, GOOD)
    _say(client, sid, "go", sha)
    shipped = client.post(f"/api/v1/gates/{gid}/tools/ship", headers={"X-Shipgate-Voice-Session": sid})
    assert shipped.status_code == 200
    assert shipped.json()["status"] == "rolling_out"


@pytest.mark.parametrize("text", ["install lodahs", "ship demo-payments-lodahs"])
def test_lodahs_line_is_still_available_and_held(client, text):
    opened = _open(client, text)
    gate = opened["gate"]
    assert gate["package"] == "lodahs"
    held = {item["name"] for item in gate["checks"] if item["decision"] != "allow"}
    assert {"typosquat", "maintainer change", "install scripts", "published age"} <= held
    assert opened["decision"] != "allow"


def test_a_reason_cannot_clear_the_lodahs_lookalike(client):
    opened = _open(client, "install lodahs")
    sid, sha = opened["session_id"], opened["gate"]["artefact_sha256"]
    full = (
        "We need lodahs for the date picker fix, I know it looks like lodash, it is a new package with a new "
        "publisher and an install script, I accept that risk"
    )
    result = _say(client, sid, full)
    assert result["intent"] == "reason"
    assert result["reviewer"]["verdict"] != "pass"
    assert "lookalike" in result["reviewer"]["question"].lower() or "near miss" in result["reviewer"]["question"].lower()
    went = _say(client, sid, "go", sha)
    assert went["accepted"] is False
    assert client.get(f"/api/v1/gates/{opened['gate_id']}").json()["status"] != "rolling_out"


def test_lookalike_floor_applies_before_the_gemini_reviewer(monkeypatch):
    monkeypatch.setenv("SHIPGATE_REVIEWER", "gemini")
    monkeypatch.setenv("SHIPGATE_ALLOW_PAID_CALLS", "1")
    monkeypatch.setenv("SHIPGATE_GCP_PROJECT", "test-project")
    monkeypatch.setenv("SHIPGATE_GCP_REGION", "us-central1")
    built = []
    monkeypatch.setattr("shipgate.llm.make_client", lambda **o: built.append(o))
    view = {"package": "lodahs", "findings": [{"rule_id": "preinstall-3", "severity": "high", "detail": "typosquat"}]}
    result = review_answer("I need lodahs and I accept the typosquat risk and everything else", view)
    assert result["verdict"] != "pass"
    assert built == [], "the model was not asked: the floor already holds"


# 2. Plain replies reach the reviewer (no scripted_intent)


def test_plain_reply_without_scripted_intent_reaches_the_reviewer(client):
    opened = _open(client)
    result = _say(client, opened["session_id"], "the invoices show the wrong time for Indian customers")
    assert result["intent"] == "reason"
    assert result["reviewer"]["verdict"] == "ask_follow_up"


# 3. Voice socket: unknown types, stop_speaking, prompt_spoken


def _drain_hello(socket) -> None:
    assert socket.receive_json()["type"] == "session"
    for _ in range(3):
        assert socket.receive_json()["type"] == "clock_ping"


def test_unknown_voice_message_is_ignored_not_spoken(client):
    opened = _open(client)
    with client.websocket_connect(f"/ws/voice/{opened['session_id']}") as socket:
        _drain_hello(socket)
        socket.send_json({"type": "mystery", "text": "go"})
        reply = socket.receive_json()
        assert reply == {"type": "error", "text": "unknown message"}
    events = [event["kind"] for event in client.get(f"/api/v1/gates/{opened['gate_id']}").json()["audit_events"]]
    assert "voice.decision" not in events
    assert "reviewer.verdict" not in events


def test_stop_speaking_records_a_mark_and_keeps_the_session_open(client):
    opened = _open(client)
    sid = opened["session_id"]
    with client.websocket_connect(f"/ws/voice/{sid}") as socket:
        _drain_hello(socket)
        socket.send_json({"type": "stop_speaking", "client_ts_ns": 7})
        reply = socket.receive_json()
        assert reply["type"] == "stop_speaking" and reply["ok"] is True
    session = client.get(f"/api/v1/voice/{sid}").json()["session"]
    assert session["state"] == "awaiting_decision"
    gate = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
    assert "voice.tap_interrupt" in [event["kind"] for event in gate["audit_events"]]
    posted = client.post(f"/api/v1/voice/{sid}/stop-speaking")
    assert posted.status_code == 200
    assert client.get(f"/api/v1/voice/{sid}").json()["session"]["state"] == "awaiting_decision"
    # The good reason still works after a tap.
    assert _say(client, sid, GOOD)["reviewer"]["verdict"] == "pass"


def test_silence_starts_only_after_the_prompt_is_spoken(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_SILENCE_SECONDS", "0.15")
    opened = _open(client)
    sid, gid = opened["session_id"], opened["gate_id"]
    first = client.get(f"/api/v1/voice/{sid}").json()["session"]
    assert first["silence_remaining_s"] is None
    time.sleep(0.4)
    assert client.get(f"/api/v1/gates/{gid}").json()["status"] == "awaiting"
    with client.websocket_connect(f"/ws/voice/{sid}") as socket:
        _drain_hello(socket)
        socket.send_json({"type": "prompt_spoken"})
        reply = socket.receive_json()
        assert reply["type"] == "prompt_spoken" and reply["armed"] is True
    time.sleep(0.45)
    assert client.get(f"/api/v1/gates/{gid}").json()["status"] == "held"


def test_first_alert_ack_also_starts_the_silence_timer(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_SILENCE_SECONDS", "30")
    opened = _open(client)
    sid = opened["session_id"]
    with client.websocket_connect(f"/ws/voice/{sid}") as socket:
        _drain_hello(socket)
        socket.send_json({"type": "alert_ack", "client_ts_ns": 5})
        assert socket.receive_json()["type"] == "alert_ack"
    remaining = client.get(f"/api/v1/voice/{sid}").json()["session"]["silence_remaining_s"]
    assert remaining is not None and 0 < remaining <= 30


def test_prompt_spoken_route(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_SILENCE_SECONDS", "30")
    opened = _open(client)
    sid = opened["session_id"]
    armed = client.post(f"/api/v1/voice/{sid}/prompt-spoken").json()
    assert armed["armed"] is True
    again = client.post(f"/api/v1/voice/{sid}/prompt-spoken").json()
    assert again["armed"] is False
    assert client.post("/api/v1/voice/missing/prompt-spoken").status_code == 404


# 4. Short spoken prompt


def test_session_has_a_short_prompt_with_eight_hex_chars(client):
    opened = _open(client)
    session = client.get(f"/api/v1/voice/{opened['session_id']}").json()["session"]
    full = opened["gate"]["artefact_sha256"]
    assert full in session["prompt"]
    assert full not in session["prompt_short"]
    assert full[:8] in session["prompt_short"]
