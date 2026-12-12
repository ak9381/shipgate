"""Blocking ship and widen tools.

They re-read the artefact bytes and refuse when the digest differs from the
spoken decision. ADK tool wrappers are built only when the optional google-adk package imports.
No model client is constructed.
"""

from __future__ import annotations

import logging

from shipgate.chain import sha256_hex

log = logging.getLogger("shipgate.tools")

SHIP_SPEC = {
    "name": "ship",
    "description": "Blocking. Re-check the spoken artefact SHA-256, then enter rollout.",
    "blocking": True,
}
WIDEN_SPEC = {
    "name": "widen",
    "description": "Blocking. Re-check the spoken artefact SHA-256, then widen rollout.",
    "blocking": True,
}


def hash_ok(gate, decision: dict) -> tuple[bool, str]:
    recomputed = sha256_hex(gate.artefact)
    bound = decision.get("artefact_sha256") or ""
    if not decision.get("accepted"):
        return False, "spoken decision was not accepted"
    if recomputed != bound or recomputed != gate.announced_sha256:
        return False, "artefact hash changed"
    return True, recomputed


def note_run(runtime: str) -> None:
    """Stub on this branch: Task 10 (real-adk) records which runtime ran the investigator's tool step here."""


def adk_registration() -> dict:
    """Register blocking tools when google-adk imports. Never construct a paid model client."""
    local = [SHIP_SPEC, WIDEN_SPEC]
    try:
        from google.adk.tools.function_tool import FunctionTool
    except Exception as exc:
        log.info("google-adk is not installed (%s); using local blocking tools", type(exc).__name__)
        return {"mode": "local", "adk": False, "tools": local, "paid_call": False, "reason": "google-adk not installed"}
    registered = []
    for spec in local:
        try:
            registered.append(FunctionTool(spec))
        except Exception as exc:
            log.info("ADK tool wrapper skipped for %s: %s", spec["name"], exc)
            registered.append(spec)
    return {
        "mode": "adk" if any(item is not spec for item, spec in zip(registered, local)) else "local",
        "adk": True,
        "tools": registered or local,
        "blocking": True,
        "paid_call": False,
        "reason": "google-adk imported; no model client was constructed",
    }
