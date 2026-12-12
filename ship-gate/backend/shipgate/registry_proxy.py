"""npm and PyPI registry proxy on the gate. This file holds the laptop token check.

The token is sgr1.<team>.<laptop>.<hex>, where hex = HMAC-SHA256(team key, "registry|<team>|<laptop>").
The team key comes from main._team_key (team keys and trial keys), or SHIPGATE_CI_HMAC_SECRET for team
"shared", so .npmrc and pip.conf never hold the signing key. npm sends it as a Bearer token; pip sends it as
the Basic auth password. SHIPGATE_REGISTRY_DENY (comma list of team.laptop) revokes one laptop.
Every refusal raises Unauthorized with one fixed message: the token is never logged or echoed.

decide() is the answer for one version: OSV asked fresh (MAL or unknown blocks; only MAL is written to the ledger), then the team ledger. Only a
version a person allowed (ledger "approved") is served. Everything else is held in one install burst per laptop (bursts.py). There is no clean cache.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import os
import re
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import timezone

PREFIX = "sgr1"
REFUSED = "fail closed: registry token missing or not valid"
LAPTOP = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,39}$")


class Unauthorized(Exception):
    def __init__(self) -> None:
        super().__init__(REFUSED)


def _sign(team: str, laptop: str, key: str) -> str:
    return hmac.new(key.encode(), f"registry|{team}|{laptop}".encode(), hashlib.sha256).hexdigest()


def token_for(team: str, laptop: str, key: str) -> str:
    """ValueError when the team, laptop or key cannot make a token that caller would accept."""
    if not team or "." in team or not LAPTOP.fullmatch(laptop or "") or not key:
        raise ValueError("cannot make a registry token for this team and laptop")
    return f"{PREFIX}.{team}.{laptop}.{_sign(team, laptop, key)}"


def _token(headers: Mapping[str, str]) -> str:
    raw = str(headers.get("authorization") or headers.get("Authorization") or "").strip()
    scheme, _, value = raw.partition(" ")
    value = value.strip()
    if scheme.lower() == "bearer":
        return value
    if scheme.lower() == "basic":
        try:
            decoded = base64.b64decode(value, validate=True).decode("utf-8")
        except (binascii.Error, ValueError):
            raise Unauthorized() from None
        return decoded.partition(":")[2]
    raise Unauthorized()


def _denied(team: str, laptop: str) -> bool:
    return f"{team}.{laptop}" in {d.strip() for d in os.environ.get("SHIPGATE_REGISTRY_DENY", "").split(",")}


def caller(headers: Mapping[str, str], team_key: Callable[[str], str]) -> tuple[str, str]:
    """(gate_team, laptop) for a valid token. gate_team is "" for the shared CI team."""
    parts = _token(headers).split(".")
    if len(parts) != 4 or parts[0] != PREFIX:
        raise Unauthorized()
    _prefix, team, laptop, sent = parts
    if not team or not LAPTOP.fullmatch(laptop) or _denied(team, laptop):
        raise Unauthorized()
    key = (os.environ.get("SHIPGATE_CI_HMAC_SECRET") or "").strip() if team == "shared" else team_key(team)
    if not key or not hmac.compare_digest(sent.encode(), _sign(team, laptop, key).encode()):
        raise Unauthorized()
    return ("" if team == "shared" else team), laptop


HELD = "held: answer on your phone, then run the install again"
BUSY = "gate busy; try again"
CHANGED = "the registry changed while it was checked; fail closed"


@dataclass
class Decision:
    action: str  # "serve" | "held" | "block" | "busy" (busy is a 503: the decide cap is full)
    reason: str
    gate_id: str = ""
    # True only for an OSV malicious listing: that block is written to the ledger. An outage is not.
    ledger_block: bool = False


@dataclass
class Facts:
    ecosystem: str
    name: str
    version: str
    file_hash: str
    body: dict
    report: dict
    osv_rows: list[dict] = field(default_factory=list)


def version_facts(ecosystem: str, name: str, version: str, file_hash: str, packument: dict | None = None) -> Facts | Decision:
    """Registry read, OSV and the install checks for one version. A Decision comes back only for a block."""
    from shipgate import registry_live, services
    from shipgate.advisories import OSVError, osv_query
    from shipgate.preinstall import evaluate

    spec = f"{name}@{version}"
    if ecosystem != "npm":
        return Decision("block", f"{ecosystem} packages are not served by this gate yet; fail closed")
    # _live_state starts the OSV read first, so the query below takes that fresh answer (one OSV call).
    body = services._live_state(f"install {spec}", spec, services.DEV_INSTALL_CONTEXT, packument=packument)
    read_at = _stamp()
    try:
        rows = osv_query(ecosystem, name, version)
    except OSVError:
        return Decision("block", f"advisory state for {spec} is unknown; fail closed")
    bad = sorted((row for row in rows if row.get("malicious")), key=lambda row: (not row["id"].startswith("MAL-"), row["id"]))
    if bad:
        return Decision("block", f"OSV marks {spec} as malicious ({bad[0]['id']}). Blocked.", ledger_block=True)
    # An empty hash on either side never matches: a file with no integrity is never served.
    if body.get("registry_failed") or not file_hash or (body.get("lock_integrity") or {}).get(spec) != file_hash:
        return Decision("block", CHANGED)
    body["_osv_live"] = {"rows": rows, "error": "", "read_at": read_at}
    report = evaluate(body, registry_live.now())
    if report["decision"] == "block":
        first = next((item["reason"] for item in report["checks"] if item["decision"] == "block"), "an install check blocked")
        return Decision("block", first)
    return Facts(ecosystem, name, version, file_hash, body, report, rows)


def _stamp() -> str:
    from shipgate import registry_live

    return registry_live.now().astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _decide_max() -> int:
    try:
        return max(1, int(os.environ.get("SHIPGATE_PROXY_DECIDE_MAX", "4")))
    except ValueError:
        return 4


# (cap, semaphore). Policy, not a measurement: SHIPGATE_PROXY_DECIDE_MAX, default 4, bounds memory on Cloud Run.
_slots: tuple[int, threading.BoundedSemaphore] | None = None
_slots_lock = threading.Lock()


def _semaphore() -> threading.BoundedSemaphore:
    global _slots
    cap = _decide_max()
    with _slots_lock:
        if _slots is None or _slots[0] != cap:
            _slots = (cap, threading.BoundedSemaphore(cap))
        return _slots[1]


def clear_caches() -> None:
    global _slots
    with _slots_lock:
        _slots = None


def decide(team: str, laptop: str, ecosystem: str, name: str, version: str, file_hash: str, packument: dict | None = None) -> Decision:
    """serve only a version this team's ledger says a person approved. Fixed order: OSV, blocked rows, approved row, held."""
    from shipgate import bursts, ledger

    slots = _semaphore()
    if not slots.acquire(blocking=False):
        return Decision("busy", BUSY)
    try:
        facts = version_facts(ecosystem, name, version, file_hash, packument)
        if isinstance(facts, Decision):
            if facts.ledger_block:
                row_key = ledger.key(team, ecosystem, name, version, file_hash)
                ledger.put(row_key, {"team": team, "ecosystem": ecosystem, "name": name, "version": version,
                                     "file_hash": file_hash, "state": "blocked", "gate_id": "", "who": "OSV",
                                     "reason": facts.reason, "at": _stamp(), "releases": []})
            bursts.note_blocked(team, laptop, name, version, facts.reason, malicious=facts.ledger_block)
            return facts
        blocked = next((row for row in ledger.by_version(team, ecosystem, name, version) if row.get("state") == "blocked"), None)
        if blocked is not None:
            bursts.note_blocked(team, laptop, name, version, "blocked for this team")
            return Decision("block", f"{name}@{version} is blocked for this team. Blocked.", str(blocked.get("gate_id") or ""))
        row = ledger.get(ledger.key(team, ecosystem, name, version, file_hash))
        if row and row.get("state") == "approved" and row.get("file_hash") == file_hash:
            return Decision("serve", "approved by a person", str(row.get("gate_id") or ""))
        # One gate and one call per laptop install burst.
        return bursts.join(team, laptop, facts)
    finally:
        slots.release()


def gate_allowed(gate) -> bool:
    """The server copy of the CLI's install_allowed: a spoken allow on the identity hash, or a spoken go on it that
    the ship tool re-hashed, after the gate opened."""
    from shipgate.store import store

    identity = gate.identity_sha256 or ""
    if gate.status != "clear" or gate.decision != "allow" or not identity:
        return False
    events = store.events_for(gate.id)
    opened = next((i for i, e in enumerate(events) if e.get("kind") == "gate.opened"), None)
    if opened is None:
        return False
    after = [(e.get("kind"), e.get("payload") or {}) for e in events[opened + 1:]]
    if any(k == "voice.decision" and p.get("intent") == "allow_install" and p.get("accepted") is True
           and p.get("identity_sha256", p.get("artefact_sha256")) == identity for k, p in after):
        return True
    go = any(k == "voice.decision" and p.get("intent") == "go" and p.get("accepted") is True and p.get("artefact_sha256") == identity for k, p in after)
    shipped = any(k == "tool.go" and p.get("artefact_sha256") == identity for k, p in after)
    return gate.announced_sha256 == identity and go and shipped
