"""Modelled costs, priced from ship-gate/config/prices.json (Vertex list prices). Volumes are ASSUMPTION.

The measured cost per decision lives in decision_cost.py and is kept apart from this model.
Every price comes from prices.json with its source and read date. Nothing here is a bill.
"""

from __future__ import annotations

import math

from shipgate.cost_meter import load_prices

PRICE_SOURCE_RUN = "Cloud Run pricing us-central1, read 26 Nov 2026"

FREE_TIER = {
    "vCPU_s": 180_000,
    "GiB_s": 360_000,
    "requests": 2_000_000,
    "source": PRICE_SOURCE_RUN,
}

# One gated decision, modelled. Each value is an ASSUMPTION until a real run measures it.
DECISION_ASSUMPTIONS = [
    ("live_call_seconds", 60, "One Gemini Live call per decision lasts 60 s."),
    ("live_user_audio_seconds", 60, "The phone streams the mic for the whole call, so all 60 s are billed as input audio."),
    ("live_model_audio_seconds", 30, "The model speaks for 30 s in total."),
    ("live_turns", 4, "Four turns: explain the hold, ask why, score the reason, take the go or hold."),
    ("live_context_text_tokens", 1500, "System instruction, tool declarations and tool replies: 1500 text tokens in context each turn."),
    ("live_text_out_tokens_per_turn", 50, "50 text output tokens per turn for tool calls."),
    ("investigation_calls", 1, "One text investigation call on Gemini Flash."),
    ("investigation_tokens_in", 10000, "Evidence bundle in: 10000 tokens."),
    ("investigation_tokens_out", 1000, "Cited verdict out: 1000 tokens."),
    ("reviewer_calls", 1, "One text reviewer call scores the spoken reason."),
    ("reviewer_tokens_in", 200, "Reviewer prompt and reason: 200 tokens."),
    ("reviewer_tokens_out", 5, "Reviewer reply is one word: 5 tokens."),
]

# Monthly volumes. ASSUMPTION.
MONTH_ASSUMPTIONS = [
    ("developers", 10),
    ("scans_per_month", 1000),
    ("flash_verdict_events", 20),
    ("flash_verdict_tokens_in", 3000),
    ("flash_verdict_tokens_out", 400),
    ("investigation_events", 5),
    ("voice_calls", 50),
    ("cloud_run_usd", 0),
]

INTEGER_NAMES = {"live_turns", "investigation_calls", "reviewer_calls"}

FORMULAS = [
    "a = live_user_audio_seconds * audio_tokens_per_second / live_turns   (new input audio tokens per turn)",
    "b = live_model_audio_seconds * audio_tokens_per_second / live_turns  (output audio tokens per turn)",
    "c = live_text_out_tokens_per_turn",
    "T = live_turns. The Live API bills the whole context again on every turn, so turn k re-reads turns 1..k-1.",
    "live input audio tokens = a * T(T+1)/2 + b * T(T-1)/2",
    "live input text tokens = live_context_text_tokens * T + c * T(T-1)/2",
    "live output audio tokens = b * T ; live output text tokens = c * T",
    "line usd = tokens / 1e6 * price per 1M tokens",
    "per decision = live lines + investigation_calls * text call + reviewer_calls * text call",
    "voice = voice_calls * (live call + reviewer)",
    "flash = flash_verdict_events * text call(flash_verdict_tokens_in, flash_verdict_tokens_out)",
    "investigations = investigation_events * text call(investigation_tokens_in, investigation_tokens_out)",
    "cloud_run = 0 when the ASSUMPTION says the team stays inside the free tier",
    "total = flash + investigations + voice + cloud_run ; per_dev = total / developers",
]


def _price(table: dict, key: str) -> float | None:
    raw = table.get(key) if isinstance(table, dict) else None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    return float(raw)


def price_table(prices: dict | None = None) -> dict:
    """The rates this model uses, each from prices.json. A missing rate stays None."""
    prices = load_prices() if prices is None else prices
    live = prices.get("live") if isinstance(prices.get("live"), dict) else {}
    later = prices.get("text_from_2027") if isinstance(prices.get("text_from_2027"), dict) else {}
    return {
        "live_model": live.get("model"),
        "text_model": prices.get("text_model"),
        "live_in_audio": _price(live, "input_audio_usd_per_million"),
        "live_out_audio": _price(live, "output_audio_usd_per_million"),
        "live_in_text": _price(live, "input_text_usd_per_million"),
        "live_out_text": _price(live, "output_text_usd_per_million"),
        "audio_tokens_per_second": _price(live, "audio_tokens_per_second"),
        "text_in": _price(prices, "tokens_in_usd_per_million"),
        "text_out": _price(prices, "tokens_out_usd_per_million"),
        "text_in_2027": _price(later, "input_usd_per_million"),
        "text_out_2027": _price(later, "output_usd_per_million"),
        "read_on": prices.get("read_on"),
        "region": prices.get("region"),
        "sources": list(prices.get("sources") or []),
    }


def price_rows(table: dict) -> list[dict]:
    source = "prices.json: " + "; ".join(table["sources"]) if table["sources"] else "prices.json"
    rows = [
        (f"{table['live_model']} input audio", table["live_in_audio"]),
        (f"{table['live_model']} output audio", table["live_out_audio"]),
        (f"{table['live_model']} input text", table["live_in_text"]),
        (f"{table['live_model']} output text", table["live_out_text"]),
        (f"{table['text_model']} input through 31 Dec 2026", table["text_in"]),
        (f"{table['text_model']} output through 31 Dec 2026", table["text_out"]),
        (f"{table['text_model']} input from 1 Jan 2027", table["text_in_2027"]),
        (f"{table['text_model']} output from 1 Jan 2027", table["text_out_2027"]),
    ]
    out = [
        {"item": item, "usd": usd, "unit": "per 1M tokens", "source": source, "read_on": table["read_on"]}
        for item, usd in rows
        if usd is not None
    ]
    if table["audio_tokens_per_second"] is not None:
        out.append(
            {
                "item": f"{table['live_model']} audio tokens per second",
                "usd": None,
                "value": table["audio_tokens_per_second"],
                "unit": "tokens per second of audio",
                "source": source,
                "read_on": table["read_on"],
            }
        )
    return out


def _line(item: str, tokens: float, rate: float | None) -> dict:
    usd = None if rate is None else round(tokens / 1e6 * rate, 8)
    return {
        "item": item,
        "tokens": round(tokens, 3),
        "usd_per_million": rate,
        "usd": usd,
        "arithmetic": f"{round(tokens, 3)} / 1e6 * {rate} = {usd}" if rate is not None else "price missing",
    }


def live_call(values: dict, table: dict) -> dict:
    """One Live call with context billed again on every turn."""
    turns = max(1, int(values["live_turns"]))
    tps = table["audio_tokens_per_second"] or 0.0
    a = values["live_user_audio_seconds"] * tps / turns
    b = values["live_model_audio_seconds"] * tps / turns
    c = values["live_text_out_tokens_per_turn"]
    in_audio = a * turns * (turns + 1) / 2 + b * turns * (turns - 1) / 2
    in_text = values["live_context_text_tokens"] * turns + c * turns * (turns - 1) / 2
    lines = [
        _line("live input audio (context re-billed each turn)", in_audio, table["live_in_audio"]),
        _line("live input text (context re-billed each turn)", in_text, table["live_in_text"]),
        _line("live output audio", b * turns, table["live_out_audio"]),
        _line("live output text", c * turns, table["live_out_text"]),
    ]
    missing = table["audio_tokens_per_second"] is None or any(line["usd"] is None for line in lines)
    return {
        "per_turn": {"new_input_audio_tokens": a, "output_audio_tokens": b, "output_text_tokens": c, "turns": turns},
        "lines": lines,
        "usd": None if missing else round(sum(line["usd"] for line in lines), 8),
    }


def text_call(tokens_in: float, tokens_out: float, calls: float, rate_in: float | None, rate_out: float | None, name: str) -> dict:
    lines = [
        _line(f"{name} input ({calls:g} call(s) x {tokens_in:g} tokens)", tokens_in * calls, rate_in),
        _line(f"{name} output ({calls:g} call(s) x {tokens_out:g} tokens)", tokens_out * calls, rate_out),
    ]
    missing = any(line["usd"] is None for line in lines)
    return {"lines": lines, "usd": None if missing else round(sum(line["usd"] for line in lines), 8)}


def per_decision_model(values: dict, table: dict) -> dict:
    live = live_call(values, table)
    investigation = text_call(
        values["investigation_tokens_in"], values["investigation_tokens_out"], values["investigation_calls"],
        table["text_in"], table["text_out"], "investigation",
    )
    reviewer = text_call(
        values["reviewer_tokens_in"], values["reviewer_tokens_out"], values["reviewer_calls"],
        table["text_in"], table["text_out"], "reviewer",
    )
    parts = (live["usd"], investigation["usd"], reviewer["usd"])
    total = None if any(part is None for part in parts) else round(sum(parts), 8)
    return {
        "label": "ASSUMPTION",
        "measured": False,
        "assumptions": [
            {"name": name, "value": values[name], "why": why, "label": "ASSUMPTION"} for name, _default, why in DECISION_ASSUMPTIONS
        ],
        "live": live,
        "investigation": investigation,
        "reviewer": reviewer,
        "lines": live["lines"] + investigation["lines"] + reviewer["lines"],
        "usd": total,
        "currency": "USD",
        "price_source": "; ".join(table["sources"]) or "prices.json",
        "price_read_on": table["read_on"],
        "region": table["region"],
        "measured_cost_at": "/api/v1/cost (decision_cost.py), measured from real runs only",
        "note": "Modelled, not measured. Not a bill.",
    }


def inr_conversion(usd: float | None, prices: dict) -> dict:
    """INR only when prices.json carries an official rate with its source and date."""
    fx = prices.get("usd_inr") if isinstance(prices.get("usd_inr"), dict) else {}
    rate = _price(fx, "rate")
    source = str(fx.get("source") or "").strip()
    read_on = str(fx.get("read_on") or "").strip()
    if usd is None or rate is None or not source or not read_on:
        return {"inr": None, "reason": "no official USD to INR rate with a date is configured. USD only."}
    return {"inr": round(usd * rate, 4), "rate": rate, "source": source, "read_on": read_on}


def _defaults() -> dict:
    values = {name: value for name, value in MONTH_ASSUMPTIONS}
    values.update({name: value for name, value, _why in DECISION_ASSUMPTIONS})
    return values


def _parse(raw, name: str) -> float | None:
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value) or value < 0:
        return None
    if name in INTEGER_NAMES:
        value = float(int(value))
        if name == "live_turns" and value < 1:
            return None
    return value


def quote(overrides: dict | None = None, prices: dict | None = None) -> dict:
    prices = load_prices() if prices is None else prices
    table = price_table(prices)
    values = _defaults()
    overridden = set()
    for key, raw in (overrides or {}).items():
        if key not in values or raw is None or raw == "":
            continue
        parsed = _parse(raw, key)
        if parsed is None:
            continue
        values[key] = parsed
        overridden.add(key)
    assumptions = [
        {"name": name, "value": values[name], "label": "ASSUMPTION (user input)" if name in overridden else "ASSUMPTION"}
        for name, _default in MONTH_ASSUMPTIONS
    ]
    decision = per_decision_model(values, table)
    for row in decision["assumptions"]:
        if row["name"] in overridden:
            row["label"] = "ASSUMPTION (user input)"

    def text_usd(tokens_in, tokens_out, rate_in, rate_out):
        if rate_in is None or rate_out is None:
            return None
        return tokens_in / 1e6 * rate_in + tokens_out / 1e6 * rate_out

    flash_one = text_usd(values["flash_verdict_tokens_in"], values["flash_verdict_tokens_out"], table["text_in"], table["text_out"])
    flash_one_2027 = text_usd(values["flash_verdict_tokens_in"], values["flash_verdict_tokens_out"], table["text_in_2027"], table["text_out_2027"])
    inv_one = text_usd(values["investigation_tokens_in"], values["investigation_tokens_out"], table["text_in"], table["text_out"])
    inv_one_2027 = text_usd(values["investigation_tokens_in"], values["investigation_tokens_out"], table["text_in_2027"], table["text_out_2027"])
    rev_one = text_usd(values["reviewer_tokens_in"], values["reviewer_tokens_out"], table["text_in"], table["text_out"])
    rev_one_2027 = text_usd(values["reviewer_tokens_in"], values["reviewer_tokens_out"], table["text_in_2027"], table["text_out_2027"])
    live_usd = decision["live"]["usd"]
    developers = values["developers"] or 1
    cloud = float(values["cloud_run_usd"])

    def month(flash_rate, inv_rate, rev_rate):
        if None in (flash_rate, inv_rate, rev_rate, live_usd):
            return None, None, None, None
        flash = values["flash_verdict_events"] * flash_rate
        investigate = values["investigation_events"] * inv_rate
        voice = values["voice_calls"] * (live_usd + values["reviewer_calls"] * rev_rate)
        return flash, investigate, voice, flash + investigate + voice + cloud

    flash, investigate, voice, total = month(flash_one, inv_one, rev_one)
    _f, _i, _v, total_2027 = month(flash_one_2027, inv_one_2027, rev_one_2027)

    def rounded(value):
        return None if value is None else round(value, 8)

    return {
        "prices": price_rows(table),
        "price_source": "ship-gate/config/prices.json",
        "price_read_on": table["read_on"],
        "price_region": table["region"],
        "free_tier": FREE_TIER,
        "assumptions": assumptions,
        "formula": FORMULAS,
        "per_decision": decision,
        "per_decision_inr": inr_conversion(decision["usd"], prices),
        "result": {
            "per_decision_usd": decision["usd"],
            "flash_verdicts_usd": rounded(flash),
            "investigations_usd": rounded(investigate),
            "voice_usd": rounded(voice),
            "cloud_run_usd": cloud,
            "monthly_total_usd": rounded(total),
            "per_dev_usd": None if total is None else round(total / developers, 8),
            "monthly_total_2027_usd": rounded(total_2027),
            "per_dev_2027_usd": None if total_2027 is None else round(total_2027 / developers, 8),
        },
        "label": "ASSUMPTION",
        "note": "Modelled from Vertex list prices in prices.json. Volumes are ASSUMPTION until measured. Not a bill.",
    }


def measured_summary(rows: list[dict] | None = None, prices: dict | None = None) -> dict:
    """Cost from token counts recorded on real text calls. An empty log is not a price."""
    from shipgate.llm import MEASURED

    table = price_table(prices)
    source = "prices.json, read " + str(table["read_on"] or "unknown date")
    usage = list(MEASURED if rows is None else rows)
    if not usage:
        return {
            "n": 0,
            "label": "not measured",
            "input_tokens": None,
            "output_tokens": None,
            "usd": None,
            "source": source,
            "note": "No measured token counts or per-call usage. Not a bill.",
        }
    incoming = sum(int(row.get("input_tokens") or 0) for row in usage)
    outgoing = sum(int(row.get("output_tokens") or 0) for row in usage)
    usd = None
    if table["text_in"] is not None and table["text_out"] is not None:
        usd = round(incoming / 1e6 * table["text_in"] + outgoing / 1e6 * table["text_out"], 8)
    return {
        "n": len(usage),
        "label": "MEASURED",
        "input_tokens": incoming,
        "output_tokens": outgoing,
        "usd": usd,
        "source": source,
        "note": f"Text input {table['text_in']} and output {table['text_out']} USD per 1M tokens from prices.json. Not a bill.",
    }


def markdown() -> str:
    body = quote()
    decision = body["per_decision"]
    lines = [
        "# Unit economics",
        "",
        f"Prices come from `ship-gate/config/prices.json`: Vertex list prices, {body['price_region']}, read on "
        f"{body['price_read_on']}. Volumes are labeled `ASSUMPTION`. Nothing here is measured or a bill.",
        "",
        "## Prices used",
        "",
        "| Item | Price | Source |",
        "| --- | --- | --- |",
    ]
    for row in body["prices"]:
        price = f"{row['value']} {row['unit']}" if row.get("usd") is None else f"${row['usd']} {row['unit']}"
        lines.append(f"| {row['item']} | {price} | {row['source']} |")
    lines.extend(
        [
            "",
            f"Cloud Run free tier per month: {FREE_TIER['vCPU_s']} vCPU-s, {FREE_TIER['GiB_s']} GiB-s, "
            f"{FREE_TIER['requests']} requests ({PRICE_SOURCE_RUN}).",
            "",
            "## One decision, modelled",
            "",
            "`ASSUMPTION` until measured. One gated decision is one Gemini Live call, one text investigation call "
            "and one text reviewer call.",
            "",
        ]
    )
    for row in decision["assumptions"]:
        lines.append(f"- `{row['label']}` {row['name']} = {row['value']}. {row['why']}")
    lines.extend(["", "| Line | Tokens | USD per 1M | USD |", "| --- | --- | --- | --- |"])
    for line in decision["lines"]:
        lines.append(f"| {line['item']} | {line['tokens']} | {line['usd_per_million']} | {line['usd']} |")
    lines.extend(
        [
            f"| **Total per decision** | | | **{decision['usd']}** |",
            "",
            f"USD only: {body['per_decision_inr']['reason'] if body['per_decision_inr']['inr'] is None else body['per_decision_inr']}",
            "",
            "## Monthly assumptions",
            "",
        ]
    )
    for row in body["assumptions"]:
        lines.append(f"- `{row['label']}` {row['name']} = {row['value']}")
    result = body["result"]
    lines.extend(
        [
            "",
            "## Arithmetic",
            "",
            *[f"- `{item}`" for item in body["formula"]],
            "",
            f"- per decision = {result['per_decision_usd']}",
            f"- flash verdicts = {result['flash_verdicts_usd']}",
            f"- investigations = {result['investigations_usd']}",
            f"- voice = {result['voice_usd']}",
            f"- cloud run = {result['cloud_run_usd']}",
            f"- monthly total = {result['monthly_total_usd']}",
            f"- per developer = {result['per_dev_usd']}",
            f"- 2027 text rates monthly total = {result['monthly_total_2027_usd']}",
            f"- 2027 per developer = {result['per_dev_2027_usd']}",
            "",
            body["note"],
            "",
            "## Measured runs",
            "",
            "Measured cost per decision is separate: `GET /api/v1/cost` (decision_cost.py) prices real usage only. "
            "With no real run it stays blank. n = 0. Label: not measured. This is not a bill.",
            "",
            "## Per gated decision",
            "",
            "Each gated decision has three cost drivers: model tokens, text-to-speech, and the phone push. "
            "A cell is filled only from a real run. This file has none, so each driver stays blank. n = 0. Not a bill.",
            "",
            "| Driver | Measured | n |",
            "| --- | --- | --- |",
            "| tokens | not measured | 0 |",
            "| text-to-speech | not measured | 0 |",
            "| push | not measured | 0 |",
            "",
            "Gemini Enterprise has a 30-day trial on Business, Standard, and Plus. "
            "Standard or Plus is required to register a custom ADK or A2A agent. "
            "Agent Platform is billed separately, pay as you go. No product price is set in this file.",
            "",
            "Marketplace revenue share, schedule effective 21 April 2025: a new private offer is 3% under $1M, "
            "2% from $1M to under $10M, and 1.5% at $10M or more. A standard offer is 3%. "
            "Channel shifts, migrations, and native renewals are 1.5%. "
            "Private-offer commit drawdown is capped at 25% of the commitment.",
            "",
            "Sources: https://cloud.google.com/gemini-enterprise/faq ; "
            "https://docs.cloud.google.com/gemini/enterprise/docs/register-and-manage-an-adk-agent ; "
            "https://cloud.google.com/terms/marketplace-revenue-share-schedule ; "
            "https://cloud.google.com/blog/topics/partners/upgrades-to-google-cloud-marketplace-for-partners",
            "",
        ]
    )
    return "\n".join(lines)
