"""Device-reported voice marks. Empty until a phone sends them. Not a live latency claim."""

from __future__ import annotations

MARKS = (
    "t0_ci_event_ns",
    "t1_alert_spoken_on_phone_ns",
    "t2_owner_speech_starts_ns",
    "t3_decision_recognised_ns",
    "t4_ship_or_hold_ns",
)


def record_device_mark(session_id: str, mark: str, ns: int) -> dict:
    from shipgate.store import store

    session = store.get_session(session_id)
    if session is None:
        return {"ok": False, "reason": "unknown session"}
    gate = store.get_gate(session.gate_id)
    if gate is None:
        return {"ok": False, "reason": "unknown gate"}
    if mark not in MARKS:
        return {"ok": False, "reason": "unknown mark"}
    if not isinstance(ns, int):
        return {"ok": False, "reason": "ns must be an int"}
    if not gate.latency:
        gate.latency = {}
    if gate.latency.get(mark) is None:
        gate.latency[mark] = ns
    return {"ok": True, "mark": mark, "ns": gate.latency.get(mark), "measured": False}


def percentiles(samples: list[dict]) -> dict:
    """p50 and p95 from real samples only. No samples means not measured."""
    if not samples:
        return {
            "label": "not measured",
            "n": 0,
            "cohort": "real-device",
            "live_gemini": False,
            "p50_ms": None,
            "p95_ms": None,
            "note": "No real-device voice run has been measured. Not live Gemini Live latency.",
        }

    def span(row: dict) -> float | None:
        start = row.get("t0_ci_event_ns")
        end = row.get("t4_ship_or_hold_ns")
        if not isinstance(start, int) or not isinstance(end, int) or end < start:
            return None
        return (end - start) / 1_000_000

    values = [item for item in (span(row) for row in samples) if item is not None]
    if not values:
        return percentiles([])
    ordered = sorted(values)

    def pick(percent: float) -> float:
        import math

        rank = min(max(math.ceil(len(ordered) * percent / 100) - 1, 0), len(ordered) - 1)
        return round(ordered[rank], 3)

    return {
        "label": "MEASURED",
        "n": len(values),
        "cohort": "real-device",
        "live_gemini": False,
        "p50_ms": pick(50),
        "p95_ms": pick(95),
        "note": "Device-reported t0 to t4. Not a claim that a Gemini Live session ran.",
    }
