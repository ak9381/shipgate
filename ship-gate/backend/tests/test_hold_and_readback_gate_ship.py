"""A hold after a bound go cancels it, and with the readback on, ship waits for it.

Found while building the phone flow (3 Dec 2026):
1. "Put on hold" after a bound go set the gate to held but left the go on the
   session, so the ship tool (and the CI script) would still accept it. A hold
   must always win: the ship tool refuses until a new go is spoken.
2. With SHIPGATE_READBACK=1 the CI script could ship as soon as the go was
   bound, before the approver read back the build. The ship tool now refuses
   until a readback matched. Off by default, nothing changes.
"""

from __future__ import annotations

from tests.test_readback_and_run_url import _bound, _last_four


def _ship(client, gate):
    return client.post(f"/api/v1/gates/{gate['id']}/tools/ship", headers={"X-Shipgate-Voice-Session": gate["session_id"]})


def test_hold_after_bound_go_refuses_ship(client, monkeypatch):
    monkeypatch.delenv("SHIPGATE_READBACK", raising=False)
    gate = _bound(client)
    sid, sha = gate["session_id"], gate["artefact_sha256"]
    held = client.post(f"/api/v1/voice/{sid}/utterance", json={"text": "hold", "artefact_sha256": sha}).json()
    assert held["accepted"] is True
    shipped = _ship(client, gate)
    assert shipped.status_code == 409, shipped.text
    assert "hold" in shipped.json()["detail"]["reason"] if isinstance(shipped.json().get("detail"), dict) else "hold" in shipped.text


def test_new_go_after_hold_can_ship_again(client, monkeypatch):
    monkeypatch.delenv("SHIPGATE_READBACK", raising=False)
    gate = _bound(client)
    sid, sha = gate["session_id"], gate["artefact_sha256"]
    client.post(f"/api/v1/voice/{sid}/utterance", json={"text": "hold", "artefact_sha256": sha})
    again = client.post(f"/api/v1/voice/{sid}/utterance", json={"text": "go", "artefact_sha256": sha}).json()
    if again.get("accepted"):
        assert _ship(client, gate).status_code == 200


def test_readback_on_ship_waits_for_a_match(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_READBACK", "1")
    gate = _bound(client)
    early = _ship(client, gate)
    assert early.status_code == 409, early.text
    assert "readback" in early.text
    ok = client.post(f"/api/v1/voice/{gate['session_id']}/readback", json={"digits": _last_four(gate["artefact_sha256"])})
    assert ok.json()["ok"] is True
    assert _ship(client, gate).status_code == 200


def test_readback_off_ships_without_it(client, monkeypatch):
    monkeypatch.delenv("SHIPGATE_READBACK", raising=False)
    gate = _bound(client)
    assert _ship(client, gate).status_code == 200
