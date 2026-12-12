"""A decision that cannot be audited is refused, and nothing it would have changed stays changed."""

from __future__ import annotations

import pytest

from shipgate import state_store
from shipgate.store import store
from tests.say import reason_text


@pytest.fixture
def refuse_decisions(monkeypatch):
    real = store.append_event
    on = {"refuse": False}

    def append(gate_id, kind, payload, ts, decision=False):
        if decision and on["refuse"]:
            raise state_store.AuditRefused("forced: audit unavailable")
        return real(gate_id, kind, payload, ts, decision=decision)

    monkeypatch.setattr(store, "append_event", append)
    return on


def _open_with_reason(client):
    gate = client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()["gate"]
    voice = client.get(f"/api/v1/voice/{gate['session_id']}").json()
    said = _say(client, gate, reason_text(voice["gate"]))
    assert said["accepted"] is True, said
    return gate


def _say(client, gate, text):
    return client.post(
        f"/api/v1/voice/{gate['session_id']}/utterance", json={"text": text, "artefact_sha256": gate["artefact_sha256"]}
    ).json()


def _state(gate_id, session_id):
    gate, session = store.get_gate(gate_id), store.get_session(session_id)
    return (gate.status, gate.decision, dict(gate.rollout), session.state, len(session.decisions), dict(store.one_shots))


@pytest.mark.parametrize("words", ["allow once", "go"])
def test_a_spoken_decision_that_cannot_be_audited_changes_nothing(client, refuse_decisions, words):
    gate = _open_with_reason(client)
    before = _state(gate["id"], gate["session_id"])
    refuse_decisions["refuse"] = True
    refused = client.post(
        f"/api/v1/voice/{gate['session_id']}/utterance",
        json={"text": f"{words} {gate['artefact_sha256'][:8]}", "artefact_sha256": gate["artefact_sha256"]},
    )
    assert refused.status_code == 503 and "nothing changed" in refused.json()["detail"]
    assert _state(gate["id"], gate["session_id"]) == before
    refuse_decisions["refuse"] = False
    assert _say(client, gate, f"{words} {gate['artefact_sha256'][:8]}")["accepted"] is True


def test_a_ship_that_cannot_be_audited_does_not_roll_out(client, refuse_decisions):
    gate = _open_with_reason(client)
    assert _say(client, gate, "go " + gate["artefact_sha256"][:8])["accepted"] is True
    before = _state(gate["id"], gate["session_id"])
    refuse_decisions["refuse"] = True
    shipped = client.post(f"/api/v1/gates/{gate['id']}/tools/ship", headers={"X-Shipgate-Voice-Session": gate["session_id"]})
    assert shipped.status_code == 503
    assert _state(gate["id"], gate["session_id"]) == before
    assert store.get_gate(gate["id"]).status != "rolling_out"
