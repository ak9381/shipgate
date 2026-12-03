"""The phone rings before Gemini finishes; nothing ships until it has.

Measured on the live service (3 Dec 2026): warm, the gate waited 2.2-3.4 s
for the Gemini investigator before the phone could ring; the first call on a
fresh instance took 18 s and hit the deadline. The phone speaks fixed plain
reasons, and the model can only tighten the route, so the investigator now
runs after the gate opens (SHIPGATE_ASYNC_VERDICT, on by default with real
Gemini). While it runs the ship tool refuses. When it lands it can only
tighten: a block verdict blocks, a failed call holds. A go said while it ran
never ships a gate that then turns blocked.
"""

from __future__ import annotations

import pytest

from shipgate import engine, llm
from tests.say import reason_text


@pytest.fixture
def jobs(monkeypatch):
    """Capture the background job so each test decides when the verdict lands."""
    queued = []
    monkeypatch.setenv("SHIPGATE_ASYNC_VERDICT", "1")
    monkeypatch.setattr(engine, "_spawn", lambda fn, *args: queued.append((fn, args)))
    return queued


def _model(monkeypatch, text=None, fail=False):
    def _investigate(evidence_text, draft):
        if fail:
            raise llm.ModelFailed("model failed (ServerError). Fail closed.")
        return {"text": text or draft, "provider": "gemini", "label": "gemini", "live_gemini": False}

    monkeypatch.setattr(llm, "investigate", _investigate)


def _open(client):
    opened = client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()
    assert opened["accepted"] is True
    return opened["gate"]


def _say_reason_and_go(client, gate):
    sid, sha = gate["session_id"], gate["artefact_sha256"]
    voice = client.get(f"/api/v1/voice/{sid}").json()
    said = client.post(f"/api/v1/voice/{sid}/utterance", json={"text": reason_text(voice["gate"]), "artefact_sha256": sha}).json()
    assert said["accepted"] is True, said
    go = client.post(f"/api/v1/voice/{sid}/utterance", json={"text": "go", "artefact_sha256": sha}).json()
    assert go["accepted"] is True, go


def _ship(client, gate):
    return client.post(f"/api/v1/gates/{gate['id']}/tools/ship", headers={"X-Shipgate-Voice-Session": gate["session_id"]})


def _land(jobs):
    fn, args = jobs.pop(0)
    fn(*args)


def test_gate_opens_and_rings_before_the_verdict(client, jobs, monkeypatch):
    _model(monkeypatch)
    gate = _open(client)
    assert gate["verdict_pending"] is True
    assert gate["session_id"]
    assert gate["provider"] == "gemini-pending"
    assert len(jobs) == 1


def test_ship_refuses_while_the_verdict_is_pending(client, jobs, monkeypatch):
    _model(monkeypatch)
    gate = _open(client)
    _say_reason_and_go(client, gate)
    early = _ship(client, gate)
    assert early.status_code == 409, early.text
    assert "checking" in early.text.lower()
    _land(jobs)
    assert _ship(client, gate).status_code == 200


def test_landed_verdict_is_recorded(client, jobs, monkeypatch):
    _model(monkeypatch)
    gate = _open(client)
    _land(jobs)
    after = client.get(f"/api/v1/gates/{gate['id']}").json()
    assert after["verdict_pending"] is False
    assert after["provider"] == "gemini"
    kinds = [e["kind"] for e in after["audit_events"]]
    assert "verdict.pending" in kinds and "verdict.ready" in kinds
    assert kinds.index("verdict.pending") < kinds.index("verdict.ready")
    assert after["latency"]["verdict_ready_ns"] >= after["latency"]["evidence_ready_ns"]


def test_failed_model_holds_after_the_fact(client, jobs, monkeypatch):
    _model(monkeypatch, fail=True)
    gate = _open(client)
    _say_reason_and_go(client, gate)
    _land(jobs)
    after = client.get(f"/api/v1/gates/{gate['id']}").json()
    assert after["fail_closed"] is True
    assert after["provider"] in {"gemini-failed", "unavailable"}  # label depends on SHIPGATE_LLM
    assert after["status"] in {"held", "awaiting"} and after["decision"] != "allow"


def test_block_verdict_after_a_go_never_ships(client, jobs, monkeypatch):
    _model(monkeypatch)
    gate = _open(client)
    _say_reason_and_go(client, gate)
    draft = client.get(f"/api/v1/gates/{gate['id']}").json()["verdict"]
    cite = draft[draft.index("[E1:") : draft.index("]", draft.index("[E1:")) + 1]
    _model(monkeypatch, text=f"Verdict: block {cite}. Install script fetches a remote payload {cite}.")
    _land(jobs)
    after = client.get(f"/api/v1/gates/{gate['id']}").json()
    assert after["status"] == "blocked"
    refused = _ship(client, gate)
    assert refused.status_code == 409, refused.text
    assert client.get(f"/api/v1/gates/{gate['id']}").json()["status"] == "blocked"


def test_off_switch_keeps_the_old_synchronous_path(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_ASYNC_VERDICT", "0")
    _model(monkeypatch)
    gate = _open(client)
    assert gate["verdict_pending"] is False
    assert gate["provider"] == "gemini"


def test_fake_llm_stays_synchronous_by_default(client, monkeypatch):
    monkeypatch.delenv("SHIPGATE_ASYNC_VERDICT", raising=False)
    gate = _open(client)
    assert gate["verdict_pending"] is False


def test_background_verdict_gets_a_longer_deadline(monkeypatch):
    """The first call on a fresh instance took 18-19 s (3 Dec 2026). In the background nobody waits on it,
    so it gets SHIPGATE_VERDICT_TIMEOUT_MS (default 45 s) instead of failing closed at 20 s."""
    monkeypatch.delenv("SHIPGATE_VERDICT_TIMEOUT_MS", raising=False)
    monkeypatch.delenv("SHIPGATE_GEMINI_TIMEOUT_MS", raising=False)
    seen = []
    monkeypatch.setattr(llm, "investigate", lambda text, draft: seen.append(llm.timeout_options()["http_options"]["timeout"]) or {"text": draft, "provider": "gemini", "label": "gemini", "live_gemini": False})
    engine._investigate("[E1:1] x", "Verdict: hold [E1:1]")
    with llm.background_deadline():
        engine._investigate("[E1:1] x", "Verdict: hold [E1:1]")
    engine._investigate("[E1:1] x", "Verdict: hold [E1:1]")
    assert seen == [20000, 45000, 20000]
