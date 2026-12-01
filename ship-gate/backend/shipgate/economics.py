"""Modelled costs from the 26 Nov 2026 price sheet. Volumes are assumptions."""

from __future__ import annotations

PRICE_SOURCE_GEMINI = "Gemini Developer API pricing page, read 26 Nov 2026"
PRICE_SOURCE_RUN = "Cloud Run pricing us-central1, read 26 Nov 2026"
VERTEX_NOTE = "Vertex AI / Agent Platform prices may differ; ASSUMPTION until confirmed on the Vertex pricing page."

PRICES = [
    {"item": "gemini-3.5-flash-lite input", "usd": 0.30, "unit": "per 1M tokens", "source": PRICE_SOURCE_GEMINI},
    {"item": "gemini-3.5-flash-lite output", "usd": 2.50, "unit": "per 1M tokens", "source": PRICE_SOURCE_GEMINI},
    {"item": "gemini-3.8-flash input through 31 Dec 2026", "usd": 0.75, "unit": "per 1M tokens", "source": PRICE_SOURCE_GEMINI},
    {"item": "gemini-3.8-flash output through 31 Dec 2026", "usd": 3.75, "unit": "per 1M tokens", "source": PRICE_SOURCE_GEMINI},
    {"item": "gemini-3.8-flash input from 1 Jan 2027", "usd": 1.50, "unit": "per 1M tokens", "source": PRICE_SOURCE_GEMINI},
    {"item": "gemini-3.8-flash output from 1 Jan 2027", "usd": 7.50, "unit": "per 1M tokens", "source": PRICE_SOURCE_GEMINI},
    {"item": "gemini-3.8-live input audio", "usd": 0.005, "unit": "per minute", "source": PRICE_SOURCE_GEMINI},
    {"item": "gemini-3.8-live output audio", "usd": 0.018, "unit": "per minute", "source": PRICE_SOURCE_GEMINI},
    {"item": "gemini-3.8-live input text", "usd": 0.75, "unit": "per 1M tokens", "source": PRICE_SOURCE_GEMINI},
    {"item": "gemini-3.8-live output text", "usd": 4.50, "unit": "per 1M tokens", "source": PRICE_SOURCE_GEMINI},
    {"item": "Cloud Run CPU", "usd": 0.000024, "unit": "per vCPU-s", "source": PRICE_SOURCE_RUN},
    {"item": "Cloud Run memory", "usd": 0.0000025, "unit": "per GiB-s", "source": PRICE_SOURCE_RUN},
    {"item": "Cloud Run requests", "usd": 0.40, "unit": "per 1M requests", "source": PRICE_SOURCE_RUN},
]

FREE_TIER = {
    "vCPU_s": 180_000,
    "GiB_s": 360_000,
    "requests": 2_000_000,
    "source": PRICE_SOURCE_RUN,
}

FORMULAS = [
    "lite = events * (tokens_in / 1e6 * 0.30 + tokens_out / 1e6 * 2.50)",
    "flash = events * (tokens_in / 1e6 * flash_in + tokens_out / 1e6 * flash_out)",
    "voice = calls * (minutes * (0.005 + 0.018) + text_in / 1e6 * 0.75 + text_out / 1e6 * 4.50)",
    "cloud_run = 0 when the ASSUMPTION says the team stays inside the free tier",
    "total = lite + flash_verdicts + flash_investigations + voice + cloud_run",
    "per_dev = total / developers",
]


def default_assumptions() -> list[dict]:
    rows = [
        ("developers", 10),
        ("scans_per_month", 1000),
        ("flash_lite_events", 100),
        ("flash_lite_tokens_in", 2500),
        ("flash_lite_tokens_out", 150),
        ("flash_verdict_events", 20),
        ("flash_verdict_tokens_in", 3000),
        ("flash_verdict_tokens_out", 400),
        ("investigation_events", 5),
        ("investigation_tokens_in", 10000),
        ("investigation_tokens_out", 1000),
        ("voice_calls", 50),
        ("voice_minutes", 1.5),
        ("voice_text_in", 4000),
        ("voice_text_out", 400),
        ("cloud_run_usd", 0),
    ]
    return [{"name": name, "value": value, "label": "ASSUMPTION"} for name, value in rows]


def _num(raw, default: float) -> tuple[float, bool]:
    if raw is None or raw == "":
        return float(default), False
    return float(raw), True


def quote(overrides: dict | None = None) -> dict:
    assumptions = default_assumptions()
    values = {row["name"]: row["value"] for row in assumptions}
    overridden = set()
    for key, raw in (overrides or {}).items():
        if key not in values or raw is None:
            continue
        values[key], changed = _num(raw, values[key])
        if changed:
            overridden.add(key)
    for row in assumptions:
        if row["name"] in overridden:
            row["value"] = values[row["name"]]
            row["label"] = "ASSUMPTION (user input)"
    lite = values["flash_lite_events"] * (
        values["flash_lite_tokens_in"] / 1e6 * 0.30 + values["flash_lite_tokens_out"] / 1e6 * 2.50
    )
    flash = values["flash_verdict_events"] * (
        values["flash_verdict_tokens_in"] / 1e6 * 0.75 + values["flash_verdict_tokens_out"] / 1e6 * 3.75
    )
    investigate = values["investigation_events"] * (
        values["investigation_tokens_in"] / 1e6 * 0.75 + values["investigation_tokens_out"] / 1e6 * 3.75
    )
    flash_2027 = values["flash_verdict_events"] * (
        values["flash_verdict_tokens_in"] / 1e6 * 1.50 + values["flash_verdict_tokens_out"] / 1e6 * 7.50
    )
    investigate_2027 = values["investigation_events"] * (
        values["investigation_tokens_in"] / 1e6 * 1.50 + values["investigation_tokens_out"] / 1e6 * 7.50
    )
    voice = values["voice_calls"] * (
        values["voice_minutes"] * (0.005 + 0.018)
        + values["voice_text_in"] / 1e6 * 0.75
        + values["voice_text_out"] / 1e6 * 4.50
    )
    cloud = float(values["cloud_run_usd"])
    total = round(lite + flash + investigate + voice + cloud, 8)
    developers = values["developers"] or 1
    total_2027 = round(lite + flash_2027 + investigate_2027 + voice + cloud, 8)
    return {
        "prices": PRICES,
        "free_tier": FREE_TIER,
        "vertex_note": VERTEX_NOTE,
        "assumptions": assumptions,
        "formula": FORMULAS,
        "result": {
            "lite_usd": lite,
            "flash_verdicts_usd": flash,
            "investigations_usd": investigate,
            "voice_usd": voice,
            "cloud_run_usd": cloud,
            "monthly_total_usd": total,
            "per_dev_usd": round(total / developers, 8),
            "monthly_total_2027_usd": total_2027,
            "per_dev_2027_usd": round(total_2027 / developers, 8),
            "shown_per_dev": "~$0.22" if abs(total / developers - 0.220875) < 1e-9 else None,
        },
        "note": "This build runs the fake model. These are modelled costs, not a bill.",
    }


def measured_summary(rows: list[dict] | None = None) -> dict:
    """Cost from token counts recorded on real calls. An empty log is not a price."""
    from shipgate.llm import MEASURED

    usage = list(MEASURED if rows is None else rows)
    if not usage:
        return {
            "n": 0,
            "label": "not measured",
            "input_tokens": None,
            "output_tokens": None,
            "usd": None,
            "source": PRICE_SOURCE_GEMINI,
            "note": "No measured token counts or per-call usage. Not a bill.",
        }
    incoming = sum(int(row.get("input_tokens") or 0) for row in usage)
    outgoing = sum(int(row.get("output_tokens") or 0) for row in usage)
    usd = round(incoming / 1e6 * 0.75 + outgoing / 1e6 * 3.75, 8)
    return {
        "n": len(usage),
        "label": "MEASURED",
        "input_tokens": incoming,
        "output_tokens": outgoing,
        "usd": usd,
        "source": PRICE_SOURCE_GEMINI,
        "note": "Flash input 0.75 and output 3.75 USD per 1M tokens, price sheet 26 Nov 2026. Not a bill.",
    }


def markdown() -> str:
    body = quote()
    lines = [
        "# Unit economics",
        "",
        "Prices below are copied from the 26 Nov 2026 price sheet. Volumes are labeled `ASSUMPTION`. "
        + VERTEX_NOTE,
        "",
        "## Prices used",
        "",
        "| Item | Price | Source |",
        "| --- | --- | --- |",
    ]
    for row in body["prices"]:
        lines.append(f"| {row['item']} | ${row['usd']} {row['unit']} | {row['source']} |")
    lines.extend(
        [
            "",
            f"Cloud Run free tier per month: {FREE_TIER['vCPU_s']} vCPU-s, {FREE_TIER['GiB_s']} GiB-s, {FREE_TIER['requests']} requests.",
            "",
            "## Assumptions",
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
            f"- lite = {result['lite_usd']}",
            f"- flash verdicts = {result['flash_verdicts_usd']}",
            f"- investigations = {result['investigations_usd']}",
            f"- voice = {result['voice_usd']}",
            f"- cloud run = {result['cloud_run_usd']}",
            f"- monthly total = {result['monthly_total_usd']}",
            f"- per developer = {result['per_dev_usd']} (shown as ~$0.22 when the defaults are used)",
            f"- 2027 flash rates monthly total = {result['monthly_total_2027_usd']}",
            f"- 2027 per developer = {result['per_dev_2027_usd']}",
            "",
            body["note"],
            "",
            "## Measured runs",
            "",
            "No measured token counts or per-call usage are on this machine. n = 0. Label: not measured. "
            "This is not a bill. The modelled totals above stay the 26 Nov 2026 sheet with ASSUMPTION volumes.",
            "",
            "## Per gated decision",
            "",
            "Each gated decision has three cost drivers: model tokens, text-to-speech, and the phone push. "
            "A cell is filled only from a real run. This machine has none, so each driver stays blank. n = 0. Not a bill.",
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
