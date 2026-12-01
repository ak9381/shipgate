"""Approver allow-list seeded from CODEOWNERS. Off unless SHIPGATE_APPROVER_POLICY=1."""

from __future__ import annotations

import os

from shipgate.analyse import parse_codeowners


def policy_enabled() -> bool:
    return os.environ.get("SHIPGATE_APPROVER_POLICY") == "1"


def allow_list(gate) -> set[str]:
    names: set[str] = set()
    blast = getattr(gate, "blast", None) or {}
    for owner in blast.get("owners") or []:
        names.add(str(owner).lstrip("@").lower())
    for _pattern, owners in parse_codeowners(getattr(gate, "codeowners", "") or ""):
        for owner in owners:
            names.add(str(owner).lstrip("@").lower())
    return names


def approver_allows(gate, speaker: str | None, intent: str) -> tuple[bool, str]:
    if not policy_enabled():
        return True, "policy off"
    if intent not in {"go", "load_it"}:
        return True, "not an approval"
    name = (speaker or "").strip().lstrip("@").lower()
    if not name:
        return False, "speaker missing"
    if name not in allow_list(gate):
        return False, "speaker is not an approver for this service"
    return True, "approver"
