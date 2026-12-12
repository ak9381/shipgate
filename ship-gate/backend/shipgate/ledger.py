"""The approvals ledger: one row per (team, ecosystem, name, version, file hash) a person acted on.

A row exists only after a person acts: "approved" after a voiced allow the reviewer accepted, or "blocked".
A held version has no row. The rows live in the store table `approvals` (Firestore kind "approval").
"""

from __future__ import annotations

import hashlib

from shipgate.store import store

STATES = {"approved", "blocked"}


def key(team: str, ecosystem: str, name: str, version: str, file_hash: str) -> str:
    return hashlib.sha256(f"{team}|{ecosystem}|{name}|{version}|{file_hash}".encode()).hexdigest()


def get(key: str) -> dict | None:
    return store.get_approval(key)


def put(key: str, row: dict) -> None:
    if row.get("state") not in STATES:
        raise ValueError("a ledger row is either approved or blocked")
    store.put_approval(key, row)


def by_version(team: str, ecosystem: str, name: str, version: str) -> list[dict]:
    return store.approvals_for(team, ecosystem, name, version)
