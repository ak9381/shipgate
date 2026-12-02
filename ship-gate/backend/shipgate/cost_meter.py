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


LIVE_PRICE_KEYS = {
    "tokens_in_audio": "input_audio_usd_per_million",
    "tokens_in_text": "input_text_usd_per_million",
    "tokens_out_audio": "output_audio_usd_per_million",
    "tokens_out_text": "output_text_usd_per_million",
}


def live_usage(lives: list[dict]) -> dict:
    """Gemini Live tokens measured from usage_metadata, per gate, priced from prices.json 'live' when present."""
    used = [item for item in lives if (item or {}).get("usage")]
    totals: dict = {}
    for item in used:
        for key, value in item["usage"].items():
            totals[key] = int(totals.get(key) or 0) + int(value or 0)
    audio_in_s = round(sum(float(item.get("audio_in_s") or 0) for item in used), 3)
    audio_out_s = round(sum(float(item.get("audio_out_s") or 0) for item in used), 3)
    prices = load_prices().get("live") or {}
    usd = None
    if used and all(prices.get(key) is not None for key in LIVE_PRICE_KEYS.values()):
        usd = sum(int(totals.get(field) or 0) / 1e6 * float(prices[key]) for field, key in LIVE_PRICE_KEYS.items())
    unpriced = int(totals.get("tokens_in_other") or 0) + int(totals.get("tokens_out_other") or 0)
    return {
        "gates": len(used),
        "tokens": totals,
        "audio_in_s": audio_in_s,
        "audio_out_s": audio_out_s,
        "usd_total": usd,
        "usd_per_decision": (usd / len(used)) if usd is not None and used else None,
        "unpriced_tokens": unpriced,
        "measured": bool(used),
        "note": (
            "Tokens from Gemini Live usage_metadata, summed per turn. Audio seconds measured from bytes relayed. Not a bill."
            if used
            else "No Gemini Live session has run. Nothing measured."
        ),
    }
