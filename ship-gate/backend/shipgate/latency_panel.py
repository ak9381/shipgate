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


def live_turn_latency(events_by_gate: dict[str, list[dict]]) -> dict:
    """Per-answer Gemini Live latency: end of the person's speech to the first gate audio byte after it, server side.
    That audio may come in a later turn (after a submit_reason result), so it includes the reviewer's time.

    Only turns from a real google-genai session count. Turns from injected fakes are never shown.
    """
    samples: list[float] = []
    reply: list[float] = []
    checked: list[float] = []
    sources: dict[str, int] = {}
    for events in events_by_gate.values():
        for event in events:
            payload = event.get("payload") or {}
            if event.get("kind") != "live.turn" or payload.get("real") is not True:
                continue
            value = payload.get("latency_ms")
            if not isinstance(value, (int, float)):
                continue
            samples.append(float(value))
            (checked if payload.get("tools") else reply).append(float(value))
            key = str(payload.get("latency_source") or "unknown")
            sources[key] = sources.get(key, 0) + 1
    return {
        "source": "gemini-live",
        "n": len(samples),
        "median_ms": _percentile(samples, 0.5),
        "p95_ms": _percentile(samples, 0.95),
        "end_of_speech_from": sources,
        # Two honest groups (4 Dec 2026): a plain reply, and a turn that waited for the reviewer or another gate tool.
        "reply": {"label": "Gemini's reply: end of your voice to its first audio", "n": len(reply),
                  "median_ms": _percentile(reply, 0.5), "p95_ms": _percentile(reply, 0.95)},
        "after_check": {"label": "After a check: includes the Gemini reviewer or a gate tool", "n": len(checked),
                        "median_ms": _percentile(checked, 0.5), "p95_ms": _percentile(checked, 0.95)},
        "note": (
            "Measured on the server per spoken answer: end of speech (the last mic frame with voice in it, else Gemini's end-of-speech signal) "
            "to the first gate audio byte after it, which may come in a later turn after a tool call, so it includes "
            "the reviewer's time. Typed answers are not counted."
            if samples
            else "No real Gemini Live turn measured. n = 0."
        ),
    }


def decision_latency(events_by_gate: dict[str, list[dict]]) -> dict:
    live = live_turn_latency(events_by_gate)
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
            "live_turns": live,
        }
    return {
        "n": len(samples),
        "median_ms": _percentile(samples, 0.5),
        "p95_ms": _percentile(samples, 0.95),
        "stages": ["t0 held", "t1 paged", "t2 speech start", "t3 answer", "t4 verdict"],
        "note": "Computed from the audit log. Not a seeded bench.",
        "live_turns": live,
    }
