"""Measured cost per decision: real usage recorded on a gate times the list prices in prices.json.

The modelled sheet in economics.py stays separate and is labelled ASSUMPTION.

What counts as measured:
- Gemini Live tokens (tokens_in_audio, tokens_out_audio, tokens_in_text, tokens_out_text) from
  gate.live["usage"], but only on a gate whose audit log has a "live.turn" event with real=True.
  A fake or injected Live client never counts.
- Text reviewer tokens from gate.live (reviewer_tokens_in / reviewer_tokens_out) or
  gate.review_record (tokens_in / tokens_out, or a "usage" dict with those keys), priced with
  tokens_in_usd_per_million / tokens_out_usd_per_million.
No measured usage means usd is None with reason "no measured run yet".
"""

from __future__ import annotations

from shipgate.cost_meter import load_prices

LIVE_FIELDS = ("tokens_in_audio", "tokens_out_audio", "tokens_in_text", "tokens_out_text")
LIVE_PRICE_KEYS = {
    "tokens_in_audio": "input_audio_usd_per_million",
    "tokens_out_audio": "output_audio_usd_per_million",
    "tokens_in_text": "input_text_usd_per_million",
    "tokens_out_text": "output_text_usd_per_million",
}
NO_RUN = "no measured run yet"


def _count(raw) -> int:
    """A token count, or 0. Bools, negatives, text and junk are not counts."""
    if isinstance(raw, bool):
        return 0
    if isinstance(raw, int):
        return raw if raw > 0 else 0
    if isinstance(raw, float) and raw.is_integer() and raw > 0:
        return int(raw)
    return 0


def real_live(events: list[dict] | None) -> bool:
    for event in events or []:
        payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
        if event.get("kind") == "live.turn" and payload.get("real") is True:
            return True
    return False


def gate_usage(gate, events: list[dict] | None = None) -> dict:
    """Token counts recorded on one gate. Every field may be missing."""
    live = getattr(gate, "live", None)
    live = live if isinstance(live, dict) else {}
    counts = {name: 0 for name in LIVE_FIELDS}
    counts["unpriced"] = 0
    if real_live(events):
        usage = live.get("usage") if isinstance(live.get("usage"), dict) else {}
        for name in LIVE_FIELDS:
            counts[name] = _count(usage.get(name))
        counts["unpriced"] = _count(usage.get("tokens_in_other")) + _count(usage.get("tokens_out_other"))
    review = getattr(gate, "review_record", None)
    review = review if isinstance(review, dict) else {}
    review_usage = review.get("usage") if isinstance(review.get("usage"), dict) else review
    counts["reviewer_tokens_in"] = _count(live.get("reviewer_tokens_in")) or _count(review_usage.get("tokens_in"))
    counts["reviewer_tokens_out"] = _count(live.get("reviewer_tokens_out")) or _count(review_usage.get("tokens_out"))
    return counts


def _price(table, key: str) -> float | None:
    raw = table.get(key) if isinstance(table, dict) else None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    return float(raw)


def price_usage(counts: dict, prices: dict) -> dict:
    """USD for one gate. A missing price for a used component means no number at all."""
    live_prices = prices.get("live") if isinstance(prices.get("live"), dict) else {}
    breakdown: dict[str, float] = {}
    missing: list[str] = []
    for name in LIVE_FIELDS:
        if not counts.get(name):
            continue
        rate = _price(live_prices, LIVE_PRICE_KEYS[name])
        if rate is None:
            missing.append("live." + LIVE_PRICE_KEYS[name])
            continue
        breakdown["live_" + name.removeprefix("tokens_")] = counts[name] / 1e6 * rate
    for name, key in (("reviewer_tokens_in", "tokens_in_usd_per_million"), ("reviewer_tokens_out", "tokens_out_usd_per_million")):
        if not counts.get(name):
            continue
        rate = _price(prices, key)
        if rate is None:
            missing.append(key)
            continue
        breakdown[name.replace("_tokens", "")] = counts[name] / 1e6 * rate
    if missing:
        return {"usd": None, "breakdown": {}, "missing_prices": missing}
    return {
        "usd": round(sum(breakdown.values()), 8),
        "breakdown": {key: round(value, 8) for key, value in breakdown.items()},
        "missing_prices": [],
    }


def per_decision(gates, events_by_gate: dict[str, list[dict]] | None = None, prices: dict | None = None) -> dict:
    """Mean cost per decision over gates with measured usage. None until a real run."""
    prices = load_prices() if prices is None else prices
    events_by_gate = events_by_gate or {}
    read_on = str(prices.get("read_on") or "unknown date")
    source = f"measured usage x list price read {read_on}"
    rows = []
    missing: set[str] = set()
    for gate in gates:
        gate_id = getattr(gate, "id", "")
        counts = gate_usage(gate, events_by_gate.get(gate_id))
        if not any(counts[name] for name in (*LIVE_FIELDS, "reviewer_tokens_in", "reviewer_tokens_out")):
            continue
        priced = price_usage(counts, prices)
        if priced["usd"] is None:
            missing.update(priced["missing_prices"])
            continue
        rows.append({"gate_id": gate_id, "usd": priced["usd"], "breakdown": priced["breakdown"], "tokens": counts})
    if not rows:
        return {
            "usd": None,
            "breakdown": {},
            "n": 0,
            "label": "not measured",
            "reason": NO_RUN if not missing else "price missing for " + ", ".join(sorted(missing)),
            "source": source,
            "read_on": read_on,
            "gates": [],
            "unpriced_tokens": 0,
            "note": "Not a bill.",
        }
    count = len(rows)
    keys = sorted({key for row in rows for key in row["breakdown"]})
    return {
        "usd": round(sum(row["usd"] for row in rows) / count, 8),
        "breakdown": {key: round(sum(row["breakdown"].get(key, 0.0) for row in rows) / count, 8) for key in keys},
        "n": count,
        "label": "MEASURED",
        "reason": None,
        "source": source,
        "read_on": read_on,
        "gates": rows,
        "unpriced_tokens": sum(row["tokens"].get("unpriced", 0) for row in rows),
        "note": (
            "Mean over measured decisions. Live counts come from usage_metadata per turn, which already "
            "includes the context the Live API bills again on every turn. Not a bill."
        ),
    }


def cost_body(gates, events_by_gate: dict[str, list[dict]], pushes: int, releases_per_month: float | None) -> dict:
    """Fields added to /api/v1/cost. usd_per_decision is measured or null, never modelled."""
    prices = load_prices()
    measured = per_decision(gates, events_by_gate, prices)
    usd = measured["usd"]
    return {
        "usd_per_decision": usd,
        "usd_per_month": None if usd is None or releases_per_month is None else round(usd * float(releases_per_month), 8),
        "measured": usd is not None,
        "per_decision": measured,
        "modelled": {
            "label": "ASSUMPTION",
            "where": "/api/v1/economics",
            "note": "Modelled volumes, kept apart from the measured number.",
        },
    }
