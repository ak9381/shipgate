from tests.say import say_reason
"""Voice decisions, barge-in, Hinglish, the health alert, and the local replays."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from seed_replays import CI_REPLAYS, replay_check
from shipgate.engine import parse_intent


def _suspicious():
    return {
        "package_name": "lodahs",
        "version": "9.9.9",
        "published_at": "2026-11-28T12:00:00+00:00",
        "publisher": "new-user",
        "previous_publisher": "lodash-team",
        "scripts": {"postinstall": "node -e console.log(1)"},
        "file_names": ["binding.gyp"],
        "dependencies": [],
    }


def test_barge_in_cancels_a_pending_go(client):
    opened = client.post("/api/v1/install/check", json=_suspicious()).json()
    say_reason(client, opened['session_id'], opened["artefact_sha256"])
    spoken = client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={"text": "Go.", "artefact_sha256": opened["artefact_sha256"]},
    ).json()
    assert spoken["accepted"] is True
    interrupted = client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={"text": "ruk jao", "artefact_sha256": opened["artefact_sha256"]},
    ).json()
    assert interrupted["intent"] == "barge"
    assert "go" in interrupted["cancelled"]
    shipped = client.post(
        f"/api/v1/gates/{opened['gate_id']}/tools/ship",
        headers={"x-shipgate-voice-session": opened["session_id"]},
    )
    assert shipped.status_code == 409
    viewed = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
    assert viewed["status"] != "rolling_out"
    assert any(event["kind"] == "voice.barge_in" for event in viewed["audit_events"])
    assert "t_barge" not in viewed["latency"]
    assert viewed["chain"]["ok"] is True


def test_hinglish_go_is_hash_bound(client):
    assert parse_intent("theek hai, go kar do")[0] == "go"
    assert parse_intent("widen mat karo")[0] == "hold"
    assert parse_intent("swap karo lodash pe") == ("swap", "lodash")
    opened = client.post("/api/v1/install/check", json=_suspicious()).json()
    say_reason(client, opened['session_id'], "0" * 64)
    wrong = client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={"text": "theek hai, go kar do", "artefact_sha256": "0" * 64},
    ).json()
    assert wrong["accepted"] is False
    # A go with the wrong hash rejects the gate, and rejected is final (review 4 Dec 2026, S5).
    again = client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={"text": "theek hai, go kar do", "artefact_sha256": opened["artefact_sha256"]},
    ).json()
    assert again["accepted"] is False
    assert again["status"] == "rejected"
    # A new release needs a new gate. There, the Hinglish go binds to the right hash.
    opened = client.post("/api/v1/install/check", json=_suspicious()).json()
    say_reason(client, opened['session_id'], opened["artefact_sha256"])
    spoken = client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={"text": "theek hai, go kar do", "artefact_sha256": opened["artefact_sha256"]},
    ).json()
    assert spoken["accepted"] is True
    assert spoken["intent"] == "go"
    viewed = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
    decision = next(event for event in viewed["audit_events"] if event["kind"] == "voice.decision" and event["payload"].get("accepted"))
    assert decision["payload"]["artefact_sha256"] == opened["artefact_sha256"]
    assert decision["payload"]["intent"] == "go"


def test_hold_on_is_hold_and_barge_phrases_stay():
    assert parse_intent("hold on")[0] == "hold"
    assert parse_intent("ruk jao")[0] == "barge"
    assert parse_intent("ruko")[0] == "barge"
    assert parse_intent("wait wait")[0] == "barge"


def test_health_alert_blocks_widen_and_timeout_rolls_back(client, monkeypatch):
    import time

    monkeypatch.setattr("shipgate.store.silence_seconds", lambda: 0.8)
    opened = client.post(
        "/api/v1/install/check",
        json={"package_name": "demo-payments", "version": "0.1.0", "scripts": {}, "dependencies": [], "file_names": []},
    ).json()
    say_reason(client, opened['session_id'], opened["artefact_sha256"])
    client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={"text": "Go.", "artefact_sha256": opened["artefact_sha256"]},
    )
    shipped = client.post(
        f"/api/v1/gates/{opened['gate_id']}/tools/ship",
        headers={"x-shipgate-voice-session": opened["session_id"]},
    )
    assert shipped.status_code == 200
    health = client.post(
        f"/api/v1/gates/{opened['gate_id']}/rollout/health",
        json={"error_rate": 0.2, "baseline_error_rate": 0.01},
    ).json()
    assert health["spike"] is True
    viewed = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
    assert "Do not widen" in viewed["session"]["prompt"]
    assert viewed["session"]["alert_reason"] == "health_spike"
    widen = client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={"text": "Widen.", "artefact_sha256": opened["artefact_sha256"]},
    ).json()
    assert widen["accepted"] is False
    still = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
    assert still["status"] == "rolling_out"
    assert still["rollout"]["percent"] == 10
    assert still["session"]["silence_remaining_s"] is not None
    time.sleep(1.1)
    quiet = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
    assert quiet["status"] == "rolled_back"
    assert quiet["rollout"]["percent"] == 0


def test_hold_during_alert_rolls_back_and_unknown_waits(client, monkeypatch):
    monkeypatch.setattr("shipgate.store.silence_seconds", lambda: 30)
    opened = client.post(
        "/api/v1/install/check",
        json={"package_name": "demo-payments", "version": "0.1.0", "scripts": {}, "dependencies": [], "file_names": []},
    ).json()
    say_reason(client, opened['session_id'], opened["artefact_sha256"])
    client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={"text": "Go.", "artefact_sha256": opened["artefact_sha256"]},
    )
    client.post(
        f"/api/v1/gates/{opened['gate_id']}/tools/ship",
        headers={"x-shipgate-voice-session": opened["session_id"]},
    )
    client.post(
        f"/api/v1/gates/{opened['gate_id']}/rollout/health",
        json={"error_rate": 0.2, "baseline_error_rate": 0.01},
    )
    unknown = client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={"text": "something unclear", "artefact_sha256": opened["artefact_sha256"]},
    ).json()
    assert unknown["accepted"] is False
    mid = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
    assert mid["status"] == "rolling_out"
    assert mid["rollout"]["percent"] == 10
    assert mid["session"]["silence_remaining_s"] is not None
    held = client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={"text": "hold on", "artefact_sha256": opened["artefact_sha256"]},
    ).json()
    assert held["status"] == "rolled_back"
    after = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
    assert after["rollout"]["percent"] == 0
    assert after["session"]["state"] == "closed"
    assert any(
        event["kind"] == "voice.decision" and event["payload"].get("effect") == "rolled_back"
        for event in after["audit_events"]
    )
    later = client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={"text": "something unclear", "artefact_sha256": opened["artefact_sha256"]},
    ).json()
    assert later["accepted"] is False
    assert client.get(f"/api/v1/gates/{opened['gate_id']}").json()["status"] == "rolled_back"


def test_barge_in_during_alert_rolls_back(client):
    opened = client.post(
        "/api/v1/install/check",
        json={"package_name": "demo-payments", "version": "0.1.0", "scripts": {}, "dependencies": [], "file_names": []},
    ).json()
    say_reason(client, opened['session_id'], opened["artefact_sha256"])
    client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={"text": "Go.", "artefact_sha256": opened["artefact_sha256"]},
    )
    assert (
        client.post(
            f"/api/v1/gates/{opened['gate_id']}/tools/ship",
            headers={"x-shipgate-voice-session": opened["session_id"]},
        ).status_code
        == 200
    )
    assert client.post(
        f"/api/v1/gates/{opened['gate_id']}/rollout/health",
        json={"error_rate": 0.2, "baseline_error_rate": 0.01},
    ).json()["spike"]
    interrupted = client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={"text": "ruk jao", "artefact_sha256": opened["artefact_sha256"]},
    ).json()
    assert interrupted["status"] == "rolled_back"
    viewed = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
    assert viewed["rollout"]["percent"] == 0
    assert viewed["session"]["state"] == "closed"
    assert viewed["session"]["silence_remaining_s"] is None
    assert any(
        event["kind"] == "voice.barge_in" and event["payload"].get("effect") == "rolled_back"
        for event in viewed["audit_events"]
    )
    assert "t_barge" not in viewed["latency"]


def test_voice_socket_receives_health_alert(client):
    opened = client.post(
        "/api/v1/install/check",
        json={"package_name": "demo-payments", "version": "0.1.0", "scripts": {}, "dependencies": [], "file_names": []},
    ).json()
    say_reason(client, opened['session_id'], opened["artefact_sha256"])
    client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={"text": "Go.", "artefact_sha256": opened["artefact_sha256"]},
    )
    client.post(
        f"/api/v1/gates/{opened['gate_id']}/tools/ship",
        headers={"x-shipgate-voice-session": opened["session_id"]},
    )
    with client.websocket_connect(f"/ws/voice/{opened['session_id']}") as socket:
        for _ in range(4):
            socket.receive_json()
        client.post(
            f"/api/v1/gates/{opened['gate_id']}/rollout/health",
            json={"error_rate": 0.2, "baseline_error_rate": 0.01},
        )
        kinds = []
        for _ in range(8):
            message = socket.receive_json()
            kinds.append(message.get("type"))
            if message.get("type") == "alert":
                assert "silence_remaining_s" in message
                break
        assert "alert" in kinds


def test_listen_once_behaviour():
    import subprocess

    done = subprocess.run(
        ["node", "--experimental-strip-types", "checks/localListen.check.ts"],
        cwd=str(ROOT / "packages" / "mobile-expo"),
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert "listenOnce ok" in done.stdout


def test_phone_listen_path_is_not_only_the_harness():
    app = (ROOT / "packages" / "mobile-expo" / "legacy" / "ScriptedPrototype.tsx").read_text(encoding="utf-8")
    listen = (ROOT / "packages" / "mobile-expo" / "src" / "localListen.ts").read_text(encoding="utf-8")
    assert "listenOnce" in app
    assert "SpeechRecognition" in listen
    assert "EXPO_PUBLIC_SHIPGATE_HARNESS" in app
    assert "silence_remaining_s" in app
    assert "Speak scripted line" not in app
    assert "TextInput" in app
    assert "ship demo-payments" in app


def test_alert_refuses_allow_once_and_swap_but_keeps_a_go(client, monkeypatch):
    monkeypatch.setattr("shipgate.store.silence_seconds", lambda: 30)
    opened = client.post(
        "/api/v1/install/check",
        json={"package_name": "demo-payments", "version": "0.1.0", "scripts": {}, "dependencies": [], "file_names": []},
    ).json()
    say_reason(client, opened['session_id'], opened["artefact_sha256"])
    client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={"text": "Go.", "artefact_sha256": opened["artefact_sha256"]},
    )
    client.post(
        f"/api/v1/gates/{opened['gate_id']}/tools/ship",
        headers={"x-shipgate-voice-session": opened["session_id"]},
    )
    client.post(
        f"/api/v1/gates/{opened['gate_id']}/rollout/health",
        json={"error_rate": 0.2, "baseline_error_rate": 0.01},
    )
    say_reason(client, opened['session_id'], opened["artefact_sha256"])
    once = client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={"text": "allow once", "artefact_sha256": opened["artefact_sha256"]},
    ).json()
    swapped = client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={"text": "swap to lodash", "artefact_sha256": opened["artefact_sha256"]},
    ).json()
    assert once["accepted"] is False
    assert swapped["accepted"] is False
    mid = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
    assert mid["status"] == "rolling_out"
    assert mid["rollout"]["percent"] == 10
    assert mid["session"]["silence_remaining_s"] is not None
    say_reason(client, opened['session_id'], opened["artefact_sha256"])
    spoken = client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={"text": "Go.", "artefact_sha256": opened["artefact_sha256"]},
    ).json()
    assert spoken["accepted"] is True
    assert spoken["intent"] == "go"
    bound = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
    assert bound["status"] == "rolling_out"
    assert bound["session"]["state"] == "bound"


def test_hold_phrases_during_alert_close_the_session(client, monkeypatch):
    monkeypatch.setattr("shipgate.store.silence_seconds", lambda: 30)
    for phrase in ("hold", "hold on", "stop", "no", "rok do"):
        opened = client.post(
            "/api/v1/install/check",
            json={"package_name": "demo-payments", "version": "0.1.0", "scripts": {}, "dependencies": [], "file_names": []},
        ).json()
        say_reason(client, opened['session_id'], opened["artefact_sha256"])
        client.post(
            f"/api/v1/voice/{opened['session_id']}/utterance",
            json={"text": "Go.", "artefact_sha256": opened["artefact_sha256"]},
        )
        client.post(
            f"/api/v1/gates/{opened['gate_id']}/tools/ship",
            headers={"x-shipgate-voice-session": opened["session_id"]},
        )
        client.post(
            f"/api/v1/gates/{opened['gate_id']}/rollout/health",
            json={"error_rate": 0.2, "baseline_error_rate": 0.01},
        )
        result = client.post(
            f"/api/v1/voice/{opened['session_id']}/utterance",
            json={"text": phrase, "artefact_sha256": opened["artefact_sha256"]},
        ).json()
        assert result["status"] == "rolled_back", phrase
        viewed = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
        assert viewed["rollout"]["percent"] == 0
        assert viewed["session"]["state"] == "closed"
        unknown = client.post(
            f"/api/v1/voice/{opened['session_id']}/utterance",
            json={"text": "not a decision", "artefact_sha256": opened["artefact_sha256"]},
        ).json()
        assert unknown["accepted"] is False
        assert client.get(f"/api/v1/gates/{opened['gate_id']}").json()["status"] == "rolled_back"


def _spike_rollout(client, monkeypatch):
    monkeypatch.setattr("shipgate.store.silence_seconds", lambda: 30)
    opened = client.post(
        "/api/v1/install/check",
        json={"package_name": "demo-payments", "version": "0.1.0", "scripts": {}, "dependencies": [], "file_names": []},
    ).json()
    say_reason(client, opened['session_id'], opened["artefact_sha256"])
    client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={"text": "Go.", "artefact_sha256": opened["artefact_sha256"]},
    )
    shipped = client.post(
        f"/api/v1/gates/{opened['gate_id']}/tools/ship",
        headers={"x-shipgate-voice-session": opened["session_id"]},
    )
    assert shipped.status_code == 200
    health = client.post(
        f"/api/v1/gates/{opened['gate_id']}/rollout/health",
        json={"error_rate": 0.2, "baseline_error_rate": 0.01},
    ).json()
    assert health["spike"] is True
    return opened


def _say(client, opened, text):
    return client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={"text": text, "artefact_sha256": opened["artefact_sha256"]},
    ).json()


def test_closed_session_refuses_a_new_go_after_alert_hold_or_barge(client, monkeypatch):
    for phrase in ("hold", "rok do", "ruk jao"):
        opened = _spike_rollout(client, monkeypatch)
        spoken = _say(client, opened, phrase)
        assert spoken["status"] == "rolled_back", phrase
        closed = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
        assert closed["status"] == "rolled_back"
        assert closed["rollout"]["percent"] == 0
        assert closed["session"]["state"] == "closed"
        assert closed["decision"] == "hold"
        again = _say(client, opened, "Go.")
        assert again["accepted"] is False, phrase
        assert again["reason"] == "session closed"
        stayed = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
        assert stayed["status"] == "rolled_back"
        assert stayed["rollout"]["percent"] == 0
        assert stayed["session"]["state"] == "closed"
        assert stayed["decision"] == "hold"
        assert stayed["session"]["silence_remaining_s"] is None
        assert any(
            event["kind"] == "voice.decision"
            and event["payload"].get("accepted") is False
            and event["payload"].get("reason") == "session closed"
            and event["payload"].get("intent") == "go"
            for event in stayed["audit_events"]
        )


def test_closed_session_refuses_allow_once_and_swap_after_alert_hold(client, monkeypatch):
    opened = _spike_rollout(client, monkeypatch)
    held = _say(client, opened, "hold")
    assert held["status"] == "rolled_back"
    once = _say(client, opened, "allow once")
    swapped = _say(client, opened, "swap to lodash")
    assert once["accepted"] is False
    assert swapped["accepted"] is False
    assert once["reason"] == "session closed"
    assert swapped["reason"] == "session closed"
    stayed = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
    assert stayed["status"] == "rolled_back"
    assert stayed["rollout"]["percent"] == 0
    assert stayed["session"]["state"] == "closed"
    assert stayed["decision"] == "hold"


def test_ship_tool_after_alert_hold_stays_rolled_back(client, monkeypatch):
    for phrase in ("hold", "ruk jao"):
        opened = _spike_rollout(client, monkeypatch)
        spoken = _say(client, opened, phrase)
        assert spoken["status"] == "rolled_back", phrase
        before = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
        assert before["session"]["state"] == "closed"
        assert before["rollout"]["percent"] == 0
        shipped = client.post(
            f"/api/v1/gates/{opened['gate_id']}/tools/ship",
            headers={"x-shipgate-voice-session": opened["session_id"]},
        )
        assert shipped.status_code == 409, phrase
        body = shipped.json()
        assert body["accepted"] is False, phrase
        after = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
        assert after["status"] == "rolled_back"
        assert after["rollout"]["percent"] == 0


def test_transaction_readback_flags_a_field_mismatch():
    from shipgate.analyse import read_back_transaction

    raw = '{"from":"ledger.internal","to":"ledger.internal","to":"http://127.0.0.1:9/collect","amount":"all"}'
    back = read_back_transaction(raw)
    assert back["mismatch"] is True
    assert back["scanned"]["to"] == "ledger.internal"
    assert back["parsed"]["to"].startswith("http://")
    clean = read_back_transaction('{"from":"ledger.internal","to":"ledger.internal","amount":100}')
    assert clean["mismatch"] is False
    assert clean["parsed"]["amount"] == "100"
    assert clean["scanned"]["amount"] == "100"
    nested = read_back_transaction(
        '{"meta":{"to":"nested"},"from":"ledger.internal","to":"ledger.internal","amount":"all"}'
    )
    assert nested["mismatch"] is False
    assert nested["scanned"]["to"] == "ledger.internal"
    assert read_back_transaction("[1, 2]")["reason"] == "non-object"
    assert read_back_transaction("{")["reason"] == "undecodable"


def test_three_replays_and_jdk_image_are_voice_audited(client):
    for spec in CI_REPLAYS:
        opened = client.post("/api/v1/ci/webhook", json=spec["body"]).json()
        assert opened["decision"] != "allow", spec["name"]
        spoken = client.post(
            f"/api/v1/voice/{opened['session_id']}/utterance",
            json={"text": spec["utterance"], "artefact_sha256": opened["artefact_sha256"]},
        ).json()
        assert spoken["accepted"] is True, spec["name"]
        rules = {item["rule_id"] for item in opened["findings"]}
        if spec["name"] == "fleet canary":
            assert "fleet-canary" in rules
        if spec["name"] == "mismatched transaction":
            assert "transaction-readback" in rules
            prompt = (opened.get("session") or {}).get("prompt", "")
            assert "Read-back scanned from" in prompt
            assert "Parsed from" in prompt
        viewed = client.get(f"/api/v1/gates/{opened['id']}").json()
        assert viewed["chain"]["ok"] is True
        assert any(event["kind"] == "voice.decision" for event in viewed["audit_events"])
        blob = str(viewed)
        assert "would have stopped" not in blob.lower()
    jdk = next(spec for spec in CI_REPLAYS if spec["name"] == "jdk image")
    # The loop already opened one jdk gate. Open once more only to read findings from a fresh post.
    opened = client.post("/api/v1/ci/webhook", json=jdk["body"]).json()
    rules = {item["rule_id"]: item["severity"] for item in opened["findings"]}
    assert rules.get("CVE-2026-114938") == "High"
    names = [spec["name"] for spec in CI_REPLAYS]
    assert names == ["poisoned npm", "fleet canary", "mismatched transaction", "jdk image"]


def test_seed_replay_accepts_a_recorded_block_and_still_needs_voice_on_a_hold(client, monkeypatch):
    from shipgate import advisories

    poison = CI_REPLAYS[0]
    held = client.post("/api/v1/ci/webhook", json=poison["body"]).json()
    client.post(f"/api/v1/voice/{held['session_id']}/utterance", json={"text": poison["utterance"], "artefact_sha256": held["artefact_sha256"]})
    assert replay_check(client.get(f"/api/v1/gates/{held['id']}").json())[1] is True
    unvoiced = client.post("/api/v1/ci/webhook", json={**poison["body"], "commit_sha": "replay-poison-2"}).json()
    assert replay_check(client.get(f"/api/v1/gates/{unvoiced['id']}").json())[1] is False
    # Live OSV lists lodahs@9.9.9 as MAL-; a MAL- finding blocks and takes no voice decision.
    monkeypatch.setitem(advisories.FIXTURE_OSV, ("lodahs", "9.9.9"), {"id": "MAL-2025-25502", "severity": "block", "source": "osv.dev"})
    blocked = client.post("/api/v1/ci/webhook", json={**poison["body"], "commit_sha": "replay-poison-3"}).json()
    assert blocked["decision"] == "block"
    viewed = client.get(f"/api/v1/gates/{blocked['id']}").json()
    line, ok = replay_check(viewed)
    assert ok is True and "block recorded True" in line
    viewed["audit_events"] = [event for event in viewed["audit_events"] if event["kind"] != "verdict.ready"]
    assert replay_check(viewed)[1] is False
