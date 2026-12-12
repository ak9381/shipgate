"""A deploy job's health probe reports every few seconds (docs/CONNECT.md, "Canary on Cloud Run").

POST /api/v1/gates/{id}/rollout/health, HMAC signed like the fleet report when a key is set, body
    {"error_rate": 0.2, "baseline_error_rate": 0.0, ...extra probe fields are ignored}
A probe repeats itself, so the alert must be idempotent: the first spike pages the phone once; later
spike reports only update the numbers. They never restart the silence countdown (silence must still
roll back) and never re-page a person who already answered the alert with a spoken go.
"""

from __future__ import annotations

import hashlib
import hmac
import json

from shipgate.live_relay import handle_live_tool
from shipgate.store import store

from tests.test_live_relay import GOOD

SECRET = "p" * 48
SPIKE = {"error_rate": 0.2, "baseline_error_rate": 0.0, "source": "chai-shop-probe", "window_s": 30,
         "samples": {"new": {"ok": 12, "err": 3}, "previous": {"ok": 15, "err": 0}}}


def _post(client, gid: str, body: dict, secret: str | None = None):
    raw = json.dumps(body).encode()
    headers = {"content-type": "application/json"}
    if secret:
        headers["x-shipgate-signature"] = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return client.post(f"/api/v1/gates/{gid}/rollout/health", content=raw, headers=headers)


def _rolling(client) -> tuple[str, str, str]:
    opened = client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()
    gid, sid, sha = opened["gate_id"], opened["session_id"], opened["gate"]["artefact_sha256"]
    handle_live_tool("submit_reason", {}, sid, heard=GOOD)
    handle_live_tool("say_go", {"digest_prefix": sha[:8]}, sid, heard="go " + sha[:8])
    assert client.post(f"/api/v1/gates/{gid}/tools/ship", headers={"X-Shipgate-Voice-Session": sid}).status_code == 200
    return gid, sid, sha


def _alerts(gid: str) -> int:
    return sum(1 for event in store.events_for(gid) if event.get("kind") == "voice.alerted" and (event.get("payload") or {}).get("reason") == "health_spike")


def test_probe_body_with_extra_fields_is_accepted(client):
    gid, sid, _sha = _rolling(client)
    result = _post(client, gid, SPIKE)
    assert result.status_code == 200, result.text
    assert result.json()["spike"] is True
    assert store.get_session(sid).alert_reason == "health_spike"


def test_repeated_spike_reports_page_once_and_keep_the_silence_deadline(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_SILENCE_SECONDS", "30")
    gid, sid, _sha = _rolling(client)
    assert _post(client, gid, SPIKE).json()["spike"] is True
    deadline = store.get_session(sid).deadline
    assert deadline is not None
    again = _post(client, gid, {**SPIKE, "error_rate": 0.25})
    assert again.status_code == 200 and again.json()["spike"] is True
    assert store.get_session(sid).deadline == deadline
    assert _alerts(gid) == 1
    assert store.get_gate(gid).rollout["error_rate"] == 0.25
    client.post(f"/api/v1/voice/{sid}/silence")
    assert client.get(f"/api/v1/gates/{gid}").json()["status"] == "rolled_back"


def test_a_spoken_keep_is_not_re_paged_by_the_next_probe_report(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_SILENCE_SECONDS", "30")
    gid, sid, sha = _rolling(client)
    _post(client, gid, SPIKE)
    kept = client.post(f"/api/v1/voice/{sid}/utterance", json={"text": "Go.", "artefact_sha256": sha}).json()
    assert kept["accepted"] is True
    _post(client, gid, SPIKE)
    session = store.get_session(sid)
    assert session.deadline is None
    assert session.state != "awaiting_decision"
    assert _alerts(gid) == 1
    assert client.get(f"/api/v1/gates/{gid}").json()["status"] == "rolling_out"


def test_reports_are_signed_when_a_key_is_set(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", SECRET)
    gid, sid, _sha = _rolling(client)
    assert _post(client, gid, SPIKE).status_code == 401
    assert _post(client, gid, SPIKE, secret="wrong" * 10).status_code == 401
    assert _post(client, gid, SPIKE, secret=SECRET).status_code == 200
    assert _post(client, "g_missing", SPIKE, secret=SECRET).status_code == 404
    assert store.get_session(sid).alert_reason == "health_spike"


def test_malformed_reports_fail_closed(client):
    gid, _sid, _sha = _rolling(client)
    for body in ({}, {"error_rate": "lots"}, {"error_rate": -0.1}, {"error_rate": 1.5}, {"error_rate": 0.2, "baseline_error_rate": 7}):
        assert _post(client, gid, body).status_code in {400, 422}, body
    assert store.get_gate(gid).rollout["error_rate"] is None


def _js_function(name: str) -> str:
    from pathlib import Path

    js = (Path(__file__).resolve().parents[1] / "shipgate" / "static" / "phone.js").read_text(encoding="utf-8")
    start = js.index(f"function {name}(")
    return js[start : js.index("\n}\n", start)]


def test_a_polling_phone_on_the_released_screen_rings_for_the_alert(client, monkeypatch):
    """Cloud Build canary, 12 Dec 2026: the go closed Live, the phone sat on RELEASED, and its voice socket was
    gone, so the socket's "alert" never arrived. The gate list the phone polls carries the alert; the page must
    ring from it, and silence still rolls back."""
    monkeypatch.setenv("SHIPGATE_SILENCE_SECONDS", "30")
    gid, sid, _sha = _rolling(client)
    _post(client, gid, SPIKE)
    polled = next(g for g in client.get("/api/v1/gates").json()["gates"] if g["id"] == gid)
    assert polled["session_id"] == sid
    assert polled["session"]["state"] == "awaiting_decision"
    assert polled["session"]["alert_reason"] == "health_spike"
    body = _js_function("applySession")
    assert "alertLive(" in body and "onAlert(" in body, "a polled alert on the same gate never rings"
    assert "openSocket()" in body, "the alert call needs its voice socket back"
    client.post(f"/api/v1/voice/{sid}/silence")
    assert client.get(f"/api/v1/gates/{gid}").json()["status"] == "rolled_back"
