"""Runtime switches. Read on each call so tests can change them."""

from __future__ import annotations

import os

DEFAULT_LLM = "fake"


def llm_mode() -> str:
    return os.environ.get("SHIPGATE_LLM", DEFAULT_LLM).strip().lower() or DEFAULT_LLM


def provider_label() -> str:
    mode = llm_mode()
    if mode == "fake":
        return "fake-LLM"
    if mode == "gemini":
        return "gemini"
    return "unknown"


def live_gemini() -> bool:
    from shipgate.live_relay import any_live_session

    return any_live_session()


def silence_seconds() -> float:
    raw = os.environ.get("SHIPGATE_SILENCE_SECONDS", "8")
    try:
        value = float(raw)
    except ValueError:
        return 8.0
    return max(0.05, value)


def advisory_mode() -> str:
    return os.environ.get("SHIPGATE_ADVISORY_MODE", "live").strip().lower() or "live"


def paid_calls_allowed() -> bool:
    return os.environ.get("SHIPGATE_ALLOW_PAID_CALLS") == "1"


def fixture_mutation_allowed() -> bool:
    return os.environ.get("SHIPGATE_ALLOW_FIXTURE_MUTATION") == "1"


def readback_enabled() -> bool:
    """Digest readback step on the phone. Off until desk trials pass. Extra proof only, never a release path."""
    return os.environ.get("SHIPGATE_READBACK") == "1"
