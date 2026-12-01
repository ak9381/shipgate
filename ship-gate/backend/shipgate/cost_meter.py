"""Per-decision cost. Prices stay empty until a cited page supplies them."""

from __future__ import annotations

import json
from pathlib import Path

CONFIG = Path(__file__).resolve().parents[2] / "config" / "prices.json"


def load_prices() -> dict:
    if not CONFIG.exists():
        return {"tokens_in_usd_per_million": None, "tokens_out_usd_per_million": None, "tts_usd_per_minute": None, "push_usd_each": None, "sources": [], "note": "price file missing"}
    return json.loads(CONFIG.read_text(encoding="utf-8"))


def quote_usage(tokens_in: int, tokens_out: int, tts_minutes: float, pushes: int, releases_per_month: float | None) -> dict:
    prices = load_prices()
    needed = (
        prices.get("tokens_in_usd_per_million"),
        prices.get("tokens_out_usd_per_million"),
        prices.get("tts_usd_per_minute"),
        prices.get("push_usd_each"),
    )
    per_decision = None
    per_month = None
    if all(item is not None for item in needed):
        per_decision = (
            tokens_in / 1e6 * float(prices["tokens_in_usd_per_million"])
            + tokens_out / 1e6 * float(prices["tokens_out_usd_per_million"])
            + tts_minutes * float(prices["tts_usd_per_minute"])
            + pushes * float(prices["push_usd_each"])
        )
        if releases_per_month is not None:
            per_month = per_decision * float(releases_per_month)
    return {
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "tts_minutes": tts_minutes,
        "pushes": pushes,
        "releases_per_month": releases_per_month,
        "usd_per_decision": per_decision,
        "usd_per_month": per_month,
        "prices": prices,
        "measured": tokens_in + tokens_out + pushes > 0,
        "note": prices.get("note") or "Not a bill.",
    }
