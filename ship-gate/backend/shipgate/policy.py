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
        # Pairing on: the guard lets an unpaired laptop answer a demo gate only (services.is_demo_gate).
        # That answer has no principal, so the demo is the one case a missing speaker may decide.
        # CI, Cloud Deploy, installs and unknown gates still refuse a missing speaker.
        from shipgate.services import is_demo_gate

        if os.environ.get("SHIPGATE_DEVICE_AUTH") == "1" and is_demo_gate(gate):
            return True, "demo release: unpaired laptop answer, no approver"
        return False, "speaker missing"
    from shipgate.services import is_demo_gate

    if os.environ.get("SHIPGATE_DEVICE_AUTH") == "1" and is_demo_gate(gate):
        # A built-in demo gate ships nothing real (a fixture digest, in-memory rollout). Any paired phone may answer
        # it; its fixture CODEOWNERS are not real people (review 6 Dec 2026, I1). CI gates keep the owner rule.
        return True, "demo release: paired phone, demo ships nothing"
    names = allow_list(gate)
    # An install (shipgate install) has no CODEOWNERS: any paired approver may decide it. A release always needs a
    # listed owner, and a release with an empty list refuses everyone (fail closed).
    if not names and getattr(gate, "kind", "") == "preinstall":
        return True, "paired approver (install)"
    if name not in names:
        return False, "speaker is not an approver for this service"
    return True, "approver"
