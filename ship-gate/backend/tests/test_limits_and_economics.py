"""Rate limits, daily spend caps, the demo key, the health flags and the modelled per-decision cost.

Every client here is injected. Nothing dials Google.
"""

from __future__ import annotations

import pytest

from shipgate import limits, live_relay, llm

KEY = "test-demo-key-not-real"


@pytest.fixture(autouse=True)
def _fresh_limits():
    limits.limiter.reset()
    llm.reset_budget()
    live_relay.reset_live_state()
    yield
    limits.limiter.reset()
    llm.reset_budget()
    live_relay.reset_live_state()


def _from(ip: str, **extra) -> dict:
    return {"X-Forwarded-For": ip, **extra}


def _talk(client, headers=None):
    return client.post("/api/v1/talk", json={"text": "ship demo-payments"}, headers=headers or {})


# Per-client limits


def test_talk_is_limited_per_address_with_a_plain_429(client):
    for _ in range(6):
        assert _talk(client, _from("203.0.113.5")).status_code == 200
    refused = _talk(client, _from("203.0.113.5"))
    assert refused.status_code == 429
    body = refused.json()
    assert "Too many gate requests" in body["detail"]
    assert body["fail_closed"] is True
    assert int(refused.headers["retry-after"]) >= 1
    assert _talk(client, _from("203.0.113.6")).status_code == 200, "another address has its own bucket"


def test_a_faked_left_hop_does_not_buy_a_new_bucket(client):
    for n in range(6):
        assert _talk(client, _from(f"10.0.0.{n}, 198.51.100.7")).status_code == 200
    assert _talk(client, _from("10.9.9.9, 198.51.100.7")).status_code == 429


def test_daily_limit_per_address(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_RL_MUTATE_PER_MIN", "100")
    monkeypatch.setenv("SHIPGATE_RL_MUTATE_PER_DAY", "2")
    assert _talk(client, _from("203.0.113.9")).status_code == 200
    assert _talk(client, _from("203.0.113.9")).status_code == 200
    refused = _talk(client, _from("203.0.113.9"))
    assert refused.status_code == 429
    assert "Daily limit" in refused.json()["detail"]


def test_bucket_refills_over_time():
    limiter = limits.Limiter()
    start = 1_800_000_000.0
    for _ in range(6):
        assert limiter.take("mutate", "a", now=start)[0]
    assert limiter.take("mutate", "a", now=start)[0] is False
    assert limiter.take("mutate", "a", now=start + 11)[0] is True, "6 per minute refills one token every 10 s"


def test_install_check_and_investigate_share_the_mutate_bucket(client):
    opened = _talk(client).json()
    for _ in range(6):
        assert client.post(f"/api/v1/gates/{opened['gate_id']}/investigate", headers=_from("192.0.2.1")).status_code == 200
    assert client.post("/api/v1/install/check", json={"package_name": "x"}, headers=_from("192.0.2.1")).status_code == 429


def test_voice_utterances_are_limited_generously(client, monkeypatch):
    opened = _talk(client).json()
    sid = opened["session_id"]
    for _ in range(30):
        assert client.post(f"/api/v1/voice/{sid}/utterance", json={"text": "hold"}, headers=_from("192.0.2.2")).status_code == 200
    assert client.post(f"/api/v1/voice/{sid}/utterance", json={"text": "hold"}, headers=_from("192.0.2.2")).status_code == 429


def test_reads_are_never_limited(client):
    for _ in range(40):
        assert client.get("/api/v1/health", headers=_from("192.0.2.3")).status_code == 200


def test_429_carries_cors_headers(client):
    for _ in range(6):
        _talk(client, _from("192.0.2.4"))
    refused = client.post("/api/v1/talk", json={"text": "ship x"}, headers=_from("192.0.2.4", Origin="https://example.test"))
    assert refused.status_code == 429
    assert refused.headers.get("access-control-allow-origin") in {"*", "https://example.test"}


# Demo key


def test_demo_key_skips_per_address_limits(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_DEMO_KEY", KEY)
    for _ in range(10):
        assert _talk(client, _from("192.0.2.10", **{"X-Shipgate-Demo-Key": KEY})).status_code == 200
    for _ in range(6):
        _talk(client, _from("192.0.2.11", **{"X-Shipgate-Demo-Key": "wrong"}))
    assert _talk(client, _from("192.0.2.11", **{"X-Shipgate-Demo-Key": "wrong"})).status_code == 429


def test_demo_key_unset_means_the_header_does_nothing(client, monkeypatch):
    monkeypatch.delenv("SHIPGATE_DEMO_KEY", raising=False)
    for _ in range(6):
        _talk(client, _from("192.0.2.12", **{"X-Shipgate-Demo-Key": ""}))
    assert _talk(client, _from("192.0.2.12", **{"X-Shipgate-Demo-Key": ""})).status_code == 429


def test_fixture_flip_is_owner_only_when_a_key_is_set(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_ALLOW_FIXTURE_MUTATION", "1")
    monkeypatch.setenv("SHIPGATE_DEMO_KEY", KEY)
    gid = _talk(client).json()["gate_id"]
    assert client.post(f"/api/v1/gates/{gid}/fixture/flip-artefact-bit").status_code == 403
    assert client.post(f"/api/v1/gates/{gid}/fixture/flip-artefact-bit", headers={"X-Shipgate-Demo-Key": "nope"}).status_code == 403
    assert client.post(f"/api/v1/gates/{gid}/fixture/flip-artefact-bit", headers={"X-Shipgate-Demo-Key": KEY}).status_code == 200


def test_health_shows_limits_but_never_the_key(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_DEMO_KEY", KEY)
    response = client.get("/api/v1/health")
    body = response.json()
    assert KEY not in response.text
    assert body["limits"]["mutate"] == {"per_window": 6, "window_seconds": 60, "per_day": 60}
    assert body["limits"]["live"] == {"per_window": 3, "window_seconds": 600, "per_day": 20}
    assert body["limits"]["demo_key_configured"] is True
    caps = body["caps_remaining"]
    assert caps["live_seconds_per_day"] == 1800
    assert caps["paid_text_calls_per_day"] == 8
    assert caps["paid_text_calls_today"] == 0, "paid calls are off by default, so none remain"
    assert caps["paid_text_calls_remaining"] == 0 and caps["live_seconds_remaining"] == 0
    assert caps["paid_text_calls_used"] == 0 and caps["live_seconds_used"] == 0
    assert body["last_real_gemini_text_call_at"] is None


# Global daily caps


def test_text_call_cap_is_per_utc_day(monkeypatch):
    monkeypatch.setenv("SHIPGATE_MAX_CALLS", "1")
    monkeypatch.setattr(limits, "utc_day", lambda now=None: "2026-12-03")
    llm.reserve_call()
    with pytest.raises(llm.PaidCallsDisabled, match="daily call cap"):
        llm.reserve_call()
    assert llm.calls_remaining_today() == 0
    monkeypatch.setattr(limits, "utc_day", lambda now=None: "2026-12-04")
    assert llm.calls_remaining_today() == 1
    llm.reserve_call()


def test_text_cap_hit_fails_closed_and_health_shows_zero(client, monkeypatch):
    built = []
    monkeypatch.setattr(llm, "make_client", lambda **options: built.append(options))
    monkeypatch.setenv("SHIPGATE_LLM", "gemini")
    monkeypatch.setenv("SHIPGATE_ALLOW_PAID_CALLS", "1")
    monkeypatch.setenv("GEMINI_API_KEY", "test-not-a-key")
    monkeypatch.delenv("SHIPGATE_GCP_PROJECT", raising=False)
    monkeypatch.setenv("SHIPGATE_MAX_CALLS", "1")
    llm.reserve_call()
    caps = client.get("/api/v1/health").json()["caps_remaining"]
    assert caps["paid_text_calls_today"] == caps["paid_text_calls_remaining"] == 0
    assert caps["paid_text_calls_used"] == 1
    opened = _talk(client).json()
    gate = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
    assert gate["decision"] != "allow"
    assert gate["provider"] == "gemini-disabled"
    assert built == [], "over the cap no client is built"


def test_live_daily_seconds_cap_refuses_and_phone_gets_the_cap_code(client, monkeypatch):
    from tests.test_live_relay import FakeClient, FakeSession

    monkeypatch.setenv("SHIPGATE_LIVE", "gemini")
    monkeypatch.setenv("SHIPGATE_ALLOW_PAID_CALLS", "1")
    monkeypatch.setenv("SHIPGATE_LIVE_MAX_SECONDS_DAY", "60")
    monkeypatch.setattr(live_relay, "_client_factory", lambda: FakeClient(FakeSession([])))
    opened = _talk(client).json()
    assert live_relay.reserve_seconds() == 60
    caps = client.get("/api/v1/health").json()["caps_remaining"]
    assert caps["live_seconds_today"] == caps["live_seconds_remaining"] == 0
    assert caps["live_seconds_used"] == 60
    with client.websocket_connect(f"/ws/live/{opened['session_id']}") as ws:
        refused = ws.receive_json()
    assert refused["type"] == "error" and refused["code"] == "cap"
    assert "Gate stays held" in refused["text"]
    gate = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
    assert gate["decision"] == "hold"


def test_live_reservation_is_refunded_after_a_short_session():
    live_relay.reset_live_state()
    allotted = live_relay.reserve_seconds()
    assert allotted == 180
    assert live_relay.seconds_remaining_today() == 1800 - 180
    live_relay.release_seconds(allotted, 12.5)
    assert live_relay.seconds_remaining_today() == 1800 - 12.5


def test_live_sessions_are_limited_per_address(client, monkeypatch):
    from tests.test_live_relay import FakeClient, FakeSession

    monkeypatch.setenv("SHIPGATE_LIVE", "gemini")
    monkeypatch.setenv("SHIPGATE_ALLOW_PAID_CALLS", "1")
    monkeypatch.setenv("SHIPGATE_RL_LIVE_PER_10MIN", "1")
    monkeypatch.setattr(live_relay, "_client_factory", lambda: FakeClient(FakeSession([])))
    opened = _talk(client).json()
    url = f"/ws/live/{opened['session_id']}"
    with client.websocket_connect(url, headers=_from("198.51.100.20")) as ws:
        assert ws.receive_json()["type"] == "ready"
        ws.send_json({"type": "end"})
    with client.websocket_connect(url, headers=_from("198.51.100.20")) as ws:
        refused = ws.receive_json()
    assert refused["type"] == "error" and refused["code"] == "cap"
    assert "browser speech" in refused["text"]
    with client.websocket_connect(url, headers=_from("198.51.100.20", **{"X-Shipgate-Demo-Key": KEY})) as ws:
        assert ws.receive_json()["code"] == "cap", "a key header without SHIPGATE_DEMO_KEY set does nothing"
    monkeypatch.setenv("SHIPGATE_DEMO_KEY", KEY)
    with client.websocket_connect(url, headers=_from("198.51.100.20", **{"X-Shipgate-Demo-Key": KEY})) as ws:
        assert ws.receive_json()["type"] == "ready"
        ws.send_json({"type": "end"})


# Health flag for a real text call


def test_fake_text_client_never_sets_the_verified_time(monkeypatch):
    class Reply:
        text = "ok [E1:1]"
        usage_metadata = None

    class Fake:
        models = type("M", (), {"generate_content": lambda self, **kw: Reply()})()

    monkeypatch.setattr(llm, "make_client", lambda **options: Fake())
    monkeypatch.setenv("GEMINI_API_KEY", "test-not-a-key")
    monkeypatch.delenv("SHIPGATE_GCP_PROJECT", raising=False)
    llm.call_gemini("[E1:1] x", "draft")
    assert llm.last_real_text_call_at() is None


def test_real_client_type_sets_the_verified_time(client, monkeypatch):
    import sys
    import types

    try:
        from google import genai
    except ImportError:
        # google-genai is the optional "gemini" extra. Stand in its Client type so the check still runs.
        genai = types.SimpleNamespace(Client=type("Client", (), {}))
        google = types.ModuleType("google")
        google.genai = genai
        monkeypatch.setitem(sys.modules, "google", google)
        monkeypatch.setitem(sys.modules, "google.genai", genai)
    llm.note_real_text_call(object())
    assert llm.last_real_text_call_at() is None, "only the real client type counts"
    real = genai.Client.__new__(genai.Client)
    llm.note_real_text_call(real)
    stamp = client.get("/api/v1/health").json()["last_real_gemini_text_call_at"]
    assert stamp and stamp.endswith("+00:00")


# Modelled per-decision cost


def test_per_decision_arithmetic_from_vertex_prices(client):
    body = client.get("/api/v1/economics").json()
    decision = body["per_decision"]
    assert decision["label"] == "ASSUMPTION" and decision["measured"] is False
    assert decision["price_read_on"] == "2026-12-02"
    assert "cloud.google.com/model-garden/pricing" in decision["price_source"]
    lines = {line["item"].split(" (")[0]: line for line in decision["lines"]}
    # a = 60 s * 25 / 4 = 375 new input audio tokens a turn; b = 30 s * 25 / 4 = 187.5 out a turn.
    # Input audio re-billed: 375 * (1+2+3+4) + 187.5 * (0+1+2+3) = 3750 + 1125 = 4875 tokens.
    assert lines["live input audio"]["tokens"] == 4875
    assert lines["live input audio"]["usd"] == pytest.approx(4875 / 1e6 * 3.00)
    # Text context 1500 a turn x 4 plus earlier tool text 50 * 6 = 6300 tokens.
    assert lines["live input text"]["tokens"] == 6300
    assert lines["live input text"]["usd"] == pytest.approx(6300 / 1e6 * 0.75)
    assert lines["live output audio"]["usd"] == pytest.approx(750 / 1e6 * 12.00)
    assert lines["live output text"]["usd"] == pytest.approx(200 / 1e6 * 4.50)
    assert lines["investigation input"]["usd"] == pytest.approx(10000 / 1e6 * 0.75)
    assert lines["investigation output"]["usd"] == pytest.approx(1000 / 1e6 * 3.75)
    expected = 0.014625 + 0.004725 + 0.009 + 0.0009 + 0.0075 + 0.00375 + 0.00015 + 0.00001875
    assert decision["usd"] == pytest.approx(expected)
    assert body["result"]["per_decision_usd"] == pytest.approx(0.04066875)
    assert body["per_decision_inr"]["inr"] is None
    assert "USD only" in body["per_decision_inr"]["reason"]
    names = {row["name"] for row in decision["assumptions"]}
    assert {"live_call_seconds", "live_user_audio_seconds", "live_model_audio_seconds", "live_turns", "live_context_text_tokens"} <= names
    assert all(row["label"] == "ASSUMPTION" for row in decision["assumptions"])


def test_one_turn_bills_no_re_read_context(client):
    body = client.get("/api/v1/economics", params={"live_turns": 1, "live_text_out_tokens_per_turn": 0}).json()
    lines = {line["item"].split(" (")[0]: line for line in body["per_decision"]["lines"]}
    assert lines["live input audio"]["tokens"] == 60 * 25
    assert lines["live input text"]["tokens"] == 1500
    labels = {row["name"]: row["label"] for row in body["per_decision"]["assumptions"]}
    assert labels["live_turns"] == "ASSUMPTION (user input)"


def test_junk_overrides_are_ignored_not_a_500(client):
    response = client.get("/api/v1/economics", params={"live_turns": "abc", "voice_calls": "-5", "developers": "nan"})
    assert response.status_code == 200
    assert response.json()["per_decision"]["usd"] == pytest.approx(0.04066875)


def test_missing_price_gives_no_number_and_inr_needs_a_dated_source():
    from shipgate.cost_meter import load_prices
    from shipgate.economics import inr_conversion, quote

    prices = load_prices()
    broken = {**prices, "live": {**prices["live"], "output_audio_usd_per_million": None}}
    assert quote(prices=broken)["per_decision"]["usd"] is None
    assert inr_conversion(0.04, {"usd_inr": {"rate": 90.0}})["inr"] is None
    dated = inr_conversion(0.04, {"usd_inr": {"rate": 90.0, "source": "https://example.test/rate", "read_on": "2026-12-03"}})
    assert dated["inr"] == pytest.approx(3.6)


def test_modelled_and_measured_stay_apart(client):
    economics = client.get("/api/v1/economics").json()
    assert economics["measured"]["label"] == "not measured"
    cost = client.get("/api/v1/cost").json()
    assert cost["usd_per_decision"] is None
    assert cost["modelled"]["label"] == "ASSUMPTION"
