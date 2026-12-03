"""Real fleet reporting (B12): a deploy job reports what each Cloud Run revision serves.

Contract (docs/CONNECT.md, "Canary on Cloud Run"):
  POST /api/v1/gates/{id}/fleet/report, HMAC signed like the CI webhook, body
    {"source": "cloud-run", "targets": [{"name": <revision>, "digest": "sha256:<hex>", "percent": 10}]}
  GET /api/v1/gates/{id}/rollout, what the deploy job polls to follow voice decisions.
Widen stays refused until every reported target serves the approved digest and the new build
serves at least the gate's percent. Unknown, unsigned or malformed reports are refused.
"""

from __future__ import annotations

import hashlib
import hmac
import json

from shipgate import fleet
from shipgate.live_relay import handle_live_tool
from shipgate.store import store

from tests.test_live_relay import GOOD

SECRET = "k" * 48


def _sign(raw: bytes, secret: str = SECRET) -> str:
    return "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()


def _post(client, gid: str, body: dict, secret: str | None = SECRET):
    raw = json.dumps(body).encode()
    headers = {"content-type": "application/json"}
    if secret:
        headers["x-shipgate-signature"] = _sign(raw, secret)
    return client.post(f"/api/v1/gates/{gid}/fleet/report", content=raw, headers=headers)


def _rolling(client) -> tuple[str, str, str]:
    opened = client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()
    gid, sid, sha = opened["gate_id"], opened["session_id"], opened["gate"]["artefact_sha256"]
    handle_live_tool("submit_reason", {}, sid, heard=GOOD)
    handle_live_tool("say_go", {"digest_prefix": sha[:8]}, sid, heard="go " + sha[:8])
    assert client.post(f"/api/v1/gates/{gid}/tools/ship", headers={"X-Shipgate-Voice-Session": sid}).status_code == 200
    approved = fleet.approved_digest(store.get_gate(gid))
    return gid, sid, "sha256:" + approved.removeprefix("sha256:")


def test_unsigned_or_badly_signed_reports_are_refused(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", SECRET)
    gid, _sid, approved = _rolling(client)
    body = {"source": "cloud-run", "targets": [{"name": "chai-shop-00002-new", "digest": approved, "percent": 10}]}
    assert _post(client, gid, body, secret=None).status_code == 401
    assert _post(client, gid, body, secret="wrong" * 10).status_code == 401
    assert _post(client, gid, body).status_code == 200
    assert _post(client, "g_missing", body).status_code == 404


def test_malformed_reports_fail_closed(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", SECRET)
    gid, _sid, approved = _rolling(client)
    bad = [
        {"targets": []},
        {"targets": "chai-shop"},
        {"targets": [{"name": "Bad Name!", "digest": approved, "percent": 10}]},
        {"targets": [{"name": "chai-shop-00002-new", "digest": "not-a-digest", "percent": 10}]},
        {"targets": [{"name": "chai-shop-00002-new", "digest": approved, "percent": 140}]},
        {"targets": [{"name": f"rev-{i}", "digest": approved, "percent": 1} for i in range(40)]},
    ]
    for body in bad:
        assert _post(client, gid, body).status_code == 400, body
    assert client.get(f"/api/v1/gates/{gid}").json()["fleet"] == {}


def test_widen_waits_for_every_revision_to_serve_the_approved_digest(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", SECRET)
    gid, sid, approved = _rolling(client)
    old = "sha256:" + "0" * 64
    report = _post(
        client,
        gid,
        {
            "source": "cloud-run",
            "targets": [
                {"name": "chai-shop-00002-new", "digest": approved, "percent": 10},
                {"name": "chai-shop-00003-odd", "digest": old, "percent": 0},
            ],
        },
    ).json()
    assert report["ok"] is True
    assert report["widen_refusal"] == "1 of 2 targets runs an old build."
    refused = handle_live_tool("widen", {}, sid, heard="widen")
    assert refused["accepted"] is False and refused["reason"] == "1 of 2 targets runs an old build."
    _post(client, gid, {"source": "cloud-run", "targets": [{"name": "chai-shop-00002-new", "digest": approved, "percent": 10}]})
    assert handle_live_tool("widen", {}, sid, heard="widen")["accepted"] is True
    assert client.get(f"/api/v1/gates/{gid}/rollout").json()["percent"] == 50


def test_widen_waits_until_the_new_build_serves_the_gate_percent(client):
    gid, sid, approved = _rolling(client)
    _post(client, gid, {"source": "cloud-run", "targets": [{"name": "chai-shop-00002-new", "digest": approved, "percent": 0}]}, secret=None)
    refused = handle_live_tool("widen", {}, sid, heard="widen")
    assert refused["accepted"] is False
    assert refused["reason"] == "The new build serves 0 percent. The gate is at 10 percent."


def test_rollout_state_follows_voice_decisions(client):
    opened = client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()
    gid = opened["gate_id"]
    state = client.get(f"/api/v1/gates/{gid}/rollout").json()
    assert state["action"] == "wait" and state["percent"] == 0 and state["shipped"] is False
    gid, sid, approved = _rolling(client)
    state = client.get(f"/api/v1/gates/{gid}/rollout").json()
    assert state["action"] == "serve" and state["percent"] == 10
    assert state["approved_digest"] == approved
    assert state["paused"] is False and state["rolled_back"] is False
    handle_live_tool("rollback", {}, sid)
    state = client.get(f"/api/v1/gates/{gid}/rollout").json()
    assert state["action"] == "roll_back" and state["percent"] == 0 and state["rolled_back"] is True
    assert client.get("/api/v1/gates/g_missing/rollout").status_code == 404


def test_paused_rollout_freezes_traffic(client):
    gid, _sid, _approved = _rolling(client)
    client.post(f"/api/v1/gates/{gid}/pause")
    state = client.get(f"/api/v1/gates/{gid}/rollout").json()
    assert state["action"] == "freeze" and state["paused"] is True and state["percent"] == 10


def test_fixture_fleet_still_refuses_unknown_targets(client):
    gid, _sid, approved = _rolling(client)
    gate = store.get_gate(gid)
    fleet.attach(gate, {"targets": [{"name": "edge-01", "ring": 0}]})
    assert _post(client, gid, {"targets": [{"name": "edge-99", "digest": approved}]}, secret=None).status_code == 400


def test_ci_gate_can_require_a_report_before_widen(monkeypatch):
    class Stub:
        kind = "ci"
        change_kind = "release"
        rollout = {"percent": 10}
        fleet = {}
        image_digest = ""
        announced_sha256 = "a" * 64

    assert fleet.widen_refusal(Stub()) is None
    monkeypatch.setenv("SHIPGATE_WIDEN_NEEDS_FLEET", "1")
    assert fleet.widen_refusal(Stub()) == "No deploy job has reported what the revisions serve yet."
