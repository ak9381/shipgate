"""Approver allow-list seeded from CODEOWNERS. On with SHIPGATE_APPROVER_POLICY=1 or SHIPGATE_DEVICE_AUTH=1."""

from __future__ import annotations

import os

from shipgate.analyse import parse_codeowners


APPROVALS = {"go", "load_it", "widen", "allow_install", "allow_once"}


def policy_enabled() -> bool:
    return os.environ.get("SHIPGATE_APPROVER_POLICY") == "1" or os.environ.get("SHIPGATE_DEVICE_AUTH") == "1"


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
    if intent not in APPROVALS:
        return True, "not an approval"
    name = (speaker or "").strip().lstrip("@").lower()
    if not name:
        return False, "speaker missing"
    names = allow_list(gate)
    # An install (shipgate install) has no CODEOWNERS: any paired approver may decide it. A release always needs a
    # listed owner, and a release with an empty list refuses everyone (fail closed).
    if not names and getattr(gate, "kind", "") == "preinstall":
        return True, "paired approver (install)"
    if name not in names:
        return False, "speaker is not an approver for this service"
    return True, "approver"
