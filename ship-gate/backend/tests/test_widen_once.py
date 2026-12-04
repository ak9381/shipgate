"""One spoken widen moves exactly one ring (review 4 Dec 2026, S6).

The widen route is unsigned. Before this fix one accepted "widen" could be replayed through it: three calls gave
50, 90 and 100 percent. Now each call needs a fresh spoken widen.
"""

from __future__ import annotations

from shipgate.live_relay import handle_live_tool

from tests.test_live_relay import GOOD


def _rolling(client) -> tuple[str, str, str]:
    opened = client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()
    gid, sid, sha = opened["gate_id"], opened["session_id"], opened["gate"]["artefact_sha256"]
    assert handle_live_tool("submit_reason", {}, sid, heard=GOOD)["accepted"] is True
    assert handle_live_tool("say_go", {"digest_prefix": sha[:8]}, sid, heard="go " + sha[:4])["accepted"] is True
    assert client.post(f"/api/v1/gates/{gid}/tools/ship", headers={"X-Shipgate-Voice-Session": sid}).status_code == 200
    return gid, sid, sha


def _widen(client, gid, sid):
    return client.post(f"/api/v1/gates/{gid}/tools/widen", headers={"X-Shipgate-Voice-Session": sid})


def test_one_spoken_widen_cannot_be_replayed(client):
    gid, sid, sha = _rolling(client)
    said = client.post(f"/api/v1/voice/{sid}/utterance", json={"text": "widen", "artefact_sha256": sha}).json()
    assert said["accepted"] is True
    assert _widen(client, gid, sid).status_code == 200
    assert client.get(f"/api/v1/gates/{gid}").json()["rollout"]["percent"] == 50
    for _ in range(2):
        replay = _widen(client, gid, sid)
        assert replay.status_code == 409
        assert "no spoken widen" in replay.json()["reason"]
    assert client.get(f"/api/v1/gates/{gid}").json()["rollout"]["percent"] == 50


def test_each_fresh_spoken_widen_moves_one_ring(client):
    gid, sid, sha = _rolling(client)
    assert handle_live_tool("widen", {}, sid, heard="widen")["percent"] == 50
    assert handle_live_tool("widen", {}, sid, heard="widen")["percent"] == 90
    assert client.get(f"/api/v1/gates/{gid}").json()["rollout"]["percent"] == 90
