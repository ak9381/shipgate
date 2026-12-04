"""The mid-rollout health alert speaks through Gemini Live with its own words (rehearsal 4 Dec 2026, gate
g_e927b429368d: the alert fell back to the release kickoff 'why do you need this?' and the phone used the
browser voice instead of Gemini Live)."""
import json
from types import SimpleNamespace

from shipgate import live_relay


def _gate(rate=0.2, base=0.0):
    return SimpleNamespace(status="rolling_out", rollout={"percent": 10, "error_rate": rate, "baseline_error_rate": base},
                           package="chai-pay-sdk@1.4.0", repo="chai-shop", announced_sha256="eeef25f7" + "0" * 56,
                           findings=[], tier={}, id="g_x")


def test_health_alert_gets_its_own_kickoff_with_the_measured_rates(monkeypatch):
    monkeypatch.setattr("shipgate.fleet.widen_refusal", lambda gate: "")
    session = SimpleNamespace(alert_reason="health_spike", review={})
    text = live_relay.kickoff_text(_gate(), session, "n1")
    assert text.startswith(live_relay.ALERT_KICKOFF)
    data = json.loads(text.split("\n", 1)[1])
    assert "errors jumped" in json.dumps(data)
    assert data["data"]["error_percent"] == 20.0 if "data" in data else "20.0" in json.dumps(data)


def test_alert_kickoff_says_silence_rolls_back_and_never_widens():
    assert "roll" in live_relay.ALERT_KICKOFF.lower() and "silence" in live_relay.ALERT_KICKOFF.lower()
    assert "never widen" in live_relay.ALERT_KICKOFF.lower()


def test_rates_are_given_as_whole_percents(monkeypatch):
    """Gemini read error_rate 0.2 as 'zero point two percent' (rehearsal 4 Dec 2026); it is 20 percent."""
    monkeypatch.setattr("shipgate.fleet.widen_refusal", lambda gate: "")
    state = live_relay._rollout_state(_gate(rate=0.2, base=0.0))
    assert state["error_percent"] == 20 and state["baseline_error_percent"] == 0
    assert "error_rate" not in state and "baseline_error_rate" not in state
