"""The approvals ledger: one row per (team, ecosystem, name, version, file hash) a person acted on.

A row exists only after a person acts: "approved" after a voiced allow the reviewer accepted, or "blocked".
A held version has no row. A "released" row only records that a release shipped the version: it never serves.
The rows live in the store table `approvals` (Firestore kind "approval").
"""

from __future__ import annotations

import hashlib
import re

from shipgate.store import store

# "released" only records that a release shipped this version. It is not an approval and never serves.
STATES = {"approved", "blocked", "released"}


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


MAX_RELEASES = 20
# A handle as the phone token carries it. Anything else is spoken as "a person", never read out.
_HANDLE = re.compile(r"[a-z0-9][a-z0-9._@-]{0,39}", re.IGNORECASE)
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


# Who writes a block without a person: the proxy's OSV read, or a release's own checks.
MACHINES = {"OSV", "release check"}


def _who(row: dict) -> str:
    who = str(row.get("who") or "")
    if who == "unpaired":
        return "an unpaired phone"
    return who if _HANDLE.fullmatch(who) else "a person"


def _blocked_line(row: dict) -> str:
    if str(row.get("who") or "") in MACHINES:
        if row.get("gate_id"):
            return f"blocked by a release on {_day(row)}: listed as malicious"
        return f"blocked for this team on {_day(row)}: listed as malicious"
    return f"blocked on a laptop by {_who(row)} on {_day(row)}"


def short_day(row: dict) -> str:
    """'11 Dec' for the phone; the ISO date when it does not parse."""
    from datetime import date

    try:
        day = date.fromisoformat(_day(row))
        return f"{day.day} {day.strftime('%b')}"
    except ValueError:
        return _day(row)


def _day(row: dict) -> str:
    at = str(row.get("at") or "")[:10]
    return at if _DATE.fullmatch(at) else "an unknown date"


def block(team: str, ecosystem: str, name: str, version: str, file_hash: str, *, gate_id: str, who: str, reason: str) -> None:
    """A blocked row. It blocks this version (any file) for every laptop of the team and every release of it."""
    row_key = key(team, ecosystem, name, version, file_hash)
    releases = (get(row_key) or {}).get("releases") or []
    put(row_key, {"team": team, "ecosystem": ecosystem, "name": name, "version": version, "file_hash": file_hash,
                  "state": "blocked", "gate_id": gate_id, "who": who, "reason": str(reason)[:200], "at": _now(), "releases": releases})


def note_release(team: str, ecosystem: str, name: str, version: str, file_hash: str, gate_id: str) -> None:
    """A release that carried this exact version. With no row yet, a "released" row records it (not an approval:
    it never serves), so a later re-check can find the releases that shipped this version."""
    row_key = key(team, ecosystem, name, version, file_hash)
    row = get(row_key)
    if row is None:
        row = {"team": team, "ecosystem": ecosystem, "name": name, "version": version, "file_hash": file_hash,
               "state": "released", "gate_id": gate_id, "who": "release", "reason": "", "at": _now(), "releases": []}
    if gate_id in (row.get("releases") or []):
        return
    row["releases"] = [*(row.get("releases") or []), gate_id][-MAX_RELEASES:]
    put(row_key, row)


def release_words(team: str, ecosystem: str, pairs: list[tuple[str, str, str]]) -> dict[tuple[str, str], dict]:
    """Per (name, version): a blocked row for the version (any file) wins, else the approved row for that exact file.
    A "released" row adds no words.

    "line" holds the reason a person spoke, labelled: console text only. "spoken" never does; the reason is untrusted
    and reaches a model only through the evidence fence. Words only: this never decides whether a call happens."""
    out: dict[tuple[str, str], dict] = {}
    for name, version, file_hash in pairs:
        rows = by_version(team, ecosystem, name, version)
        blocked = next((r for r in rows if r.get("state") == "blocked"), None)
        if blocked is not None:
            line = _blocked_line(blocked)
            out[(name, version)] = {"kind": "blocked", "line": line, "spoken": line, "reason": str(blocked.get("reason") or "")[:200]}
            continue
        row = get(key(team, ecosystem, name, version, file_hash)) if file_hash else None
        if row and row.get("state") == "approved":
            reason = str(row.get("reason") or "")[:200]
            spoken = f"approved on a laptop by {_who(row)} on {_day(row)}"
            out[(name, version)] = {"kind": "approved", "line": f"{spoken}. Their reason: {reason}", "spoken": spoken,
                                    "reason": reason, "who": _who(row), "day": short_day(row)}
    return out


def _now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()
