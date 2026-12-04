"""Voice latency is reported in two honest groups (4 Dec 2026: one median mixed plain replies ~1 s with
reviewer turns ~5 s and read as 4.6 s)."""
from shipgate.latency_panel import live_turn_latency


def _turn(ms, tools):
    return {"kind": "live.turn", "payload": {"real": True, "latency_ms": ms, "latency_source": "voice_energy", "tools": tools}}


def test_replies_and_checked_turns_are_reported_apart():
    events = {"g": [_turn(1000, []), _turn(1200, []), _turn(5000, ["submit_reason"]), _turn(1800, ["say_go"]), _turn(None, [])]}
    out = live_turn_latency(events)
    assert out["n"] == 4
    assert out["reply"]["n"] == 2 and out["reply"]["median_ms"] in (1000.0, 1100.0, 1200.0)
    assert out["after_check"]["n"] == 2
    assert "reviewer" in out["after_check"]["label"].lower()
