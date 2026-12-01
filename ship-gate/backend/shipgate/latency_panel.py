"""Decision latency from the audit log. No seeded numbers."""

from __future__ import annotations


def _iso_ms(events: list[dict], kind: str) -> str | None:
    for event in events:
        if event.get("kind") == kind and event.get("ts"):
            return str(event["ts"])
    return None


def _span_ms(start: str | None, end: str | None) -> float | None:
    if not start or not end:
        return None
    from datetime import datetime

    try:
        left = datetime.fromisoformat(start)
        right = datetime.fromisoformat(end)
    except ValueError:
        return None
    return (right - left).total_seconds() * 1000.0


def _percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * fraction
    low = int(rank)
    high = min(low + 1, len(ordered) - 1)
    weight = rank - low
    return ordered[low] * (1 - weight) + ordered[high] * weight


def decision_latency(events_by_gate: dict[str, list[dict]]) -> dict:
    samples: list[float] = []
    for events in events_by_gate.values():
        held = _iso_ms(events, "gate.opened")
        paged = _iso_ms(events, "page.pushed")
        speech = _iso_ms(events, "voice.alerted")
        answer = _iso_ms(events, "reviewer.verdict") or _iso_ms(events, "voice.decision")
        verdict = None
        for event in events:
            if event.get("kind") == "tool.go":
                verdict = str(event.get("ts") or "")
        if verdict is None:
            for event in events:
                payload = event.get("payload") or {}
                if event.get("kind") == "reviewer.verdict" and payload.get("verdict") == "pass":
                    verdict = str(event.get("ts") or "")
        if not all((held, paged, speech, answer, verdict)):
            continue
        span = _span_ms(held, verdict)
        if span is None:
            continue
        samples.append(span)
    if not samples:
        return {
            "n": 0,
            "median_ms": None,
            "p95_ms": None,
            "stages": ["t0 held", "t1 paged", "t2 speech start", "t3 answer", "t4 verdict"],
            "note": "No measured decisions. n = 0.",
        }
    return {
        "n": len(samples),
        "median_ms": _percentile(samples, 0.5),
        "p95_ms": _percentile(samples, 0.95),
        "stages": ["t0 held", "t1 paged", "t2 speech start", "t3 answer", "t4 verdict"],
        "note": "Computed from the audit log. Not a seeded bench.",
    }
