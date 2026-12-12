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


def put(row_key: str, row: dict) -> None:
    """ValueError (fail closed) for a bad state, an approved row missing who, gate or file hash, or a row whose
    fields do not rebuild its key."""
    if row.get("state") not in STATES:
        raise ValueError("a ledger row is either approved or blocked")
    if row["state"] == "approved" and not all(row.get(field) for field in ("gate_id", "who", "file_hash")):
        raise ValueError("an approved ledger row needs gate_id, who and file_hash")
    parts = [str(row.get(field) or "") for field in ("team", "ecosystem", "name", "version", "file_hash")]
    if row_key != key(*parts):
        raise ValueError("a ledger row must match its key")
    store.put_approval(row_key, row)


def by_version(team: str, ecosystem: str, name: str, version: str) -> list[dict]:
    return store.approvals_for(team, ecosystem, name, version)
