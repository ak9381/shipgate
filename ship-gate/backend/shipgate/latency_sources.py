"""Decision latency split by where the voice came from. No seeded numbers.

Sources:
- "gemini-live": decisions on gates whose audit log has a real Gemini Live turn ("live.turn" with
  real=True; injected fake clients never count), measured server side from the audit log
  (held to verdict). Per-turn Live marks (end of speech to first audio byte) are added from
  gate.live["turn_latency_ms"], which the relay fills only for a real client.
- "device": t0 to t4 marks the phone reported (device_latency.MARKS on gate.latency).
- "scripted": every other audit-log decision (fake model, scripted harness, typed lines).

Only "gemini-live" and "device" count as real voice. The console main view uses those only.
"""

from __future__ import annotations

from shipgate.latency_panel import decision_latency

REAL_VOICE = ("gemini-live", "device")


def _live_ran(gate, events: list[dict] | None) -> bool:
    from shipgate.decision_cost import real_live

    return real_live(events)


def _turns(gate) -> list[float]:
    live = getattr(gate, "live", None)
    raw = live.get("turn_latency_ms") if isinstance(live, dict) else None
    if not isinstance(raw, list):
        return []
    return [float(item) for item in raw if isinstance(item, (int, float)) and not isinstance(item, bool) and item >= 0]


def _summary(body: dict, source: str, measured_by: str) -> dict:
    return {
        "source": source,
        "n": body.get("n", 0),
        "median_ms": body.get("median_ms"),
        "p95_ms": body.get("p95_ms"),
        "label": "MEASURED" if body.get("n") else "not measured",
        "measured_by": measured_by,
    }


def by_source(gates, events_by_gate: dict[str, list[dict]]) -> dict:
    from shipgate.device_latency import percentiles

    live_ids = {gate.id for gate in gates if _live_ran(gate, events_by_gate.get(gate.id))}
    live_events = {gid: rows for gid, rows in events_by_gate.items() if gid in live_ids}
    scripted_events = {gid: rows for gid, rows in events_by_gate.items() if gid not in live_ids}
    live = _summary(decision_latency(live_events), "gemini-live", "server side, audit log held to verdict")
    turns = [value for gate in gates if gate.id in live_ids for value in _turns(gate)]
    if turns:
        from shipgate.latency_panel import _percentile

        live["turns"] = {"n": len(turns), "median_ms": _percentile(turns, 0.5), "p95_ms": _percentile(turns, 0.95)}
    device_rows = [dict(gate.latency) for gate in gates if isinstance(getattr(gate, "latency", None), dict)]
    device_rows = [row for row in device_rows if isinstance(row.get("t0_ci_event_ns"), int) and isinstance(row.get("t4_ship_or_hold_ns"), int)]
    device_body = percentiles(device_rows)
    device = {
        "source": "device",
        "n": device_body.get("n", 0),
        "median_ms": device_body.get("p50_ms"),
        "p95_ms": device_body.get("p95_ms"),
        "label": device_body.get("label"),
        "measured_by": "phone-reported t0 to t4 marks",
    }
    scripted = _summary(decision_latency(scripted_events), "scripted", "audit log; fake model or scripted harness, not a person on Live")
    sources = {"gemini-live": live, "device": device, "scripted": scripted}
    main = next((sources[name] for name in REAL_VOICE if sources[name]["n"]), None)
    return {
        "sources": sources,
        "main": main,
        "main_note": "Main view uses real voice only (gemini-live, then device). Scripted runs never show there.",
    }
