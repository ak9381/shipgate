"""Record-day settings (review 4 Dec 2026, D2, D4).

Live session limits come from env with the old values as defaults. A health spike pages only when the probe saw
at least SHIPGATE_HEALTH_MIN_FAILED failed requests (default 2) in its window, so one flaky request does not
page. Once paged, silence still rolls back.
"""

from __future__ import annotations

from shipgate import limits, live_relay
from shipgate.store import store

from tests.test_rollout_health_probe import _alerts, _post, _rolling


def test_live_limits_default_to_the_old_values(monkeypatch):
    for name in ("SHIPGATE_RL_LIVE_PER_10MIN", "SHIPGATE_LIVE_MAX_SESSIONS", "SHIPGATE_LIVE_MAX_SECONDS"):
        monkeypatch.delenv(name, raising=False)
    rule = limits.rules()["live"]
    assert rule.per_window == 3 and rule.window_s == 600.0
    assert live_relay.max_sessions() == 20
    assert live_relay.max_seconds() == 180


def test_live_limits_follow_env(monkeypatch):
    monkeypatch.setenv("SHIPGATE_RL_LIVE_PER_10MIN", "30")
    monkeypatch.setenv("SHIPGATE_LIVE_MAX_SESSIONS", "200")
    monkeypatch.setenv("SHIPGATE_LIVE_MAX_SECONDS", "240")
    assert limits.rules()["live"].per_window == 30
    assert live_relay.max_sessions() == 200
    assert live_relay.max_seconds() == 240


def _probe(rate: float, failed: int, ok: int) -> dict:
    return {"error_rate": rate, "baseline_error_rate": 0.0, "source": "chai-shop-checkout-probe", "window_s": 30,
            "samples": {"new": {"ok": ok, "failed": failed}, "previous": {"ok": 15, "failed": 0}}}


def test_one_failed_probe_request_does_not_page(client):
    gid, sid, _sha = _rolling(client)
    result = _post(client, gid, _probe(0.0667, 1, 14)).json()
    assert result["spike"] is False
    assert _alerts(gid) == 0
    assert store.get_session(sid).alert_reason != "health_spike"
    assert client.get(f"/api/v1/gates/{gid}").json()["status"] == "rolling_out"


def test_two_failed_probe_requests_page_and_silence_rolls_back(client):
    gid, sid, _sha = _rolling(client)
    assert _post(client, gid, _probe(0.1333, 2, 13)).json()["spike"] is True
    assert _alerts(gid) == 1
    client.post(f"/api/v1/voice/{sid}/silence")
    assert client.get(f"/api/v1/gates/{gid}").json()["status"] == "rolled_back"


def test_min_failed_is_configurable(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_HEALTH_MIN_FAILED", "1")
    gid, _sid, _sha = _rolling(client)
    assert _post(client, gid, _probe(0.0667, 1, 14)).json()["spike"] is True


def test_reports_without_counts_keep_the_rate_rule(client):
    gid, _sid, _sha = _rolling(client)
    assert _post(client, gid, {"error_rate": 0.2, "baseline_error_rate": 0.0}).json()["spike"] is True
