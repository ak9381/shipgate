"""Final states are sticky (review 4 Dec 2026, S1, S4, S5).

A blocked, rejected, stopped, paused or rolled back gate never moves back to held, awaiting or rolling out:
not by a spoken hold, an unrecognised sentence, a Live tool, a silence or a ship call. A new release needs
a new gate.
"""

from __future__ import annotations

import pytest

from shipgate import engine
from shipgate.live_relay import handle_live_tool
from shipgate.store import store

from tests.test_live_relay import GOOD


def _open(client) -> tuple[str, str, str]:
    opened = client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()
    return opened["gate_id"], opened["session_id"], opened["gate"]["artefact_sha256"]


def _say(client, sid: str, text: str, sha: str | None = None, intent: str | None = None) -> dict:
    body: dict = {"text": text}
    if sha is not None:
        body["artefact_sha256"] = sha
    if intent is not None:
        body["scripted_intent"] = intent
    return client.post(f"/api/v1/voice/{sid}/utterance", json=body).json()


def _ship(client, gid: str, sid: str):
    return client.post(f"/api/v1/gates/{gid}/tools/ship", headers={"X-Shipgate-Voice-Session": sid})


def _status(client, gid: str) -> str:
    return client.get(f"/api/v1/gates/{gid}").json()["status"]


@pytest.mark.parametrize("unblock", ["hold", "hmm what is this about"])
def test_blocked_gate_stays_blocked_after_talk_then_reason_go_ship(client, unblock):
    gid, sid, sha = _open(client)
    store.get_gate(gid).status = "blocked"
    _say(client, sid, unblock)
    assert _status(client, gid) == "blocked"
    _say(client, sid, GOOD, intent="reason")
    go = _say(client, sid, "go", sha=sha, intent="go")
    assert go["accepted"] is False
    shipped = _ship(client, gid, sid)
    assert shipped.status_code == 409
    gate = client.get(f"/api/v1/gates/{gid}").json()
    assert gate["status"] == "blocked"
    assert gate["rollout"].get("percent", 0) == 0


def test_blocked_gate_stays_blocked_through_live_tools(client):
    gid, sid, sha = _open(client)
    store.get_gate(gid).status = "blocked"
    handle_live_tool("hold", {}, sid, heard="wait")
    assert _status(client, gid) == "blocked"
    handle_live_tool("submit_reason", {}, sid, heard=GOOD)
    result = handle_live_tool("say_go", {"digest_prefix": sha[:8]}, sid, heard="go " + sha[:4])
    assert result["accepted"] is False
    handle_live_tool("widen", {}, sid, heard="widen")
    assert _status(client, gid) == "blocked"
    assert _ship(client, gid, sid).status_code == 409


def _rolling(client) -> tuple[str, str, str]:
    gid, sid, sha = _open(client)
    assert handle_live_tool("submit_reason", {}, sid, heard=GOOD)["accepted"] is True
    assert handle_live_tool("say_go", {"digest_prefix": sha[:8]}, sid, heard="go " + sha[:4])["accepted"] is True
    assert _ship(client, gid, sid).status_code == 200
    return gid, sid, sha


def test_rolled_back_gate_cannot_ship_again_after_hold_and_go(client):
    gid, sid, sha = _rolling(client)
    assert engine.rollback(gid, sid)["effect"] == "rolled_back"
    _say(client, sid, "hold")
    assert _status(client, gid) == "rolled_back"
    _say(client, sid, "go", sha=sha, intent="go")
    shipped = _ship(client, gid, sid)
    assert shipped.status_code == 409
    gate = client.get(f"/api/v1/gates/{gid}").json()
    assert gate["status"] == "rolled_back"
    assert gate["rollout"]["percent"] == 0


def test_rollback_closes_the_session(client):
    gid, sid, _sha = _rolling(client)
    engine.rollback(gid, sid)
    assert store.get_session(sid).state == "closed"


def test_rejected_gate_refuses_a_second_go(client):
    gid, sid, sha = _open(client)
    _say(client, sid, GOOD, intent="reason")
    wrong = ("0" if sha[0] != "0" else "1") + sha[1:]
    first = _say(client, sid, "go", sha=wrong, intent="go")
    assert first["accepted"] is False
    assert _status(client, gid) == "rejected"
    second = _say(client, sid, "go", sha=sha, intent="go")
    assert second["accepted"] is False
    assert _ship(client, gid, sid).status_code == 409
    assert _status(client, gid) == "rejected"


def test_pipeline_mismatch_is_final(client):
    gid, sid, sha = _open(client)
    _say(client, sid, GOOD, intent="reason")
    assert _say(client, sid, "go", sha=sha, intent="go")["accepted"] is True
    bad = client.post(
        f"/api/v1/gates/{gid}/tools/ship",
        headers={"X-Shipgate-Voice-Session": sid, "X-Shipgate-Artefact-Sha256": "f" * 64},
    )
    assert bad.status_code == 409
    assert _status(client, gid) == "rejected"
    assert _ship(client, gid, sid).status_code == 409
    assert _status(client, gid) == "rejected"


@pytest.mark.parametrize("final", ["stopped", "paused"])
def test_stopped_and_paused_stay_final(client, final):
    gid, sid, sha = _open(client)
    _say(client, sid, GOOD, intent="reason")
    assert _say(client, sid, "go", sha=sha, intent="go")["accepted"] is True
    store.get_gate(gid).status = final
    _say(client, sid, "hold")
    _say(client, sid, "go", sha=sha, intent="go")
    assert _ship(client, gid, sid).status_code == 409
    assert _status(client, gid) == final


def test_silence_leaves_a_rejected_gate_rejected(client):
    gid, sid, sha = _open(client)
    _say(client, sid, GOOD, intent="reason")
    wrong = ("0" if sha[0] != "0" else "1") + sha[1:]
    _say(client, sid, "go", sha=wrong, intent="go")
    store.get_session(sid).silence_consumed = False
    engine.silence_transition(sid, "client")
    assert _status(client, gid) == "rejected"
