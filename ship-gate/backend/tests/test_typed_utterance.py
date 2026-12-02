"""A typed answer (judges tour, no mic) goes through the same gate rules and is labelled typed in the audit."""

from __future__ import annotations

from tests.say import reason_text


def _open(client):
    opened = client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()
    assert opened["accepted"] is True
    gate = client.get(f"/api/v1/gates/{opened['gate']['id']}").json()
    return gate


def _typed(client, sid, text, sha, channel="typed"):
    response = client.post(f"/api/v1/voice/{sid}/utterance", json={"text": text, "artefact_sha256": sha, "channel": channel})
    assert response.status_code == 200, response.text
    return response.json()


def _kinds(client, gate_id):
    gate = client.get(f"/api/v1/gates/{gate_id}").json()
    return gate, [event["kind"] for event in gate["audit_events"]]


def test_typed_bare_go_is_refused_and_labelled(client):
    gate = _open(client)
    result = _typed(client, gate["session_id"], "go", gate["artefact_sha256"])
    assert result["accepted"] is False
    _, kinds = _kinds(client, gate["id"])
    assert kinds[-1] == "voice.typed"
    assert kinds[-2] == "voice.decision"


def test_typed_go_binds_but_never_releases(client):
    gate = _open(client)
    sid, sha = gate["session_id"], gate["artefact_sha256"]
    voice = client.get(f"/api/v1/voice/{sid}").json()
    assert _typed(client, sid, reason_text(voice["gate"]), sha)["accepted"] is True
    assert _typed(client, sid, "go", sha)["accepted"] is True
    after, kinds = _kinds(client, gate["id"])
    assert "tool.go" not in kinds
    assert after["status"] not in {"rolling_out", "clear"}
    assert after["latency"].get("human_turn_channel") == "typed"
    typed = [event for event in after["audit_events"] if event["kind"] == "voice.typed"]
    assert len(typed) == 2
    assert typed[-1]["payload"]["intent"] == "go"


def test_other_channel_values_are_not_trusted(client):
    gate = _open(client)
    sid, sha = gate["session_id"], gate["artefact_sha256"]
    _typed(client, sid, "go", sha, channel="voice-websocket")
    after, kinds = _kinds(client, gate["id"])
    assert "voice.typed" not in kinds
    assert after["latency"].get("human_turn_channel") != "voice-websocket"
