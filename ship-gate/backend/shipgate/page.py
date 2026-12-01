"""Phone page for a held install. Fake transport unless SHIPGATE_PUSH=1, and even then this process does not send it."""

from __future__ import annotations

import os


def build_page(gate_id: str, session_id: str | None, why: str) -> dict:
    live = os.environ.get("SHIPGATE_PUSH") == "1"
    return {
        "title": "Install held",
        "body": why[:240],
        "data": {"gate_id": gate_id, "session_id": session_id or "", "screen": "why"},
        "sent": False,
        "transport": "live-not-called" if live else "fake",
        "live_gemini": False,
    }
