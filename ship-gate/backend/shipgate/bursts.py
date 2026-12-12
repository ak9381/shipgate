"""Install bursts: one gate and one call for every new version a laptop asks the registry proxy for.

The first version a laptop asks for that no person voiced opens an install gate, and the phone rings. Later
versions join that gate until the reason step starts; then the member set is frozen (the hash a person binds
never changes under them) and a new version opens a new burst. Blocked versions never join: they are listed
for the words only. After a voiced allow the reviewer accepted, every member is written to the team ledger.
"""

from __future__ import annotations

import os
import threading

from shipgate import ledger
from shipgate.chain import canonical, sha256_hex
from shipgate.registry_proxy import HELD, Decision, Facts
from shipgate.store import Gate, store

TOO_MANY = "too many open installs for this team; answer or stop one first"
CLEAN_WHY = "every check passed, and each new version still needs your voice."
MEMBER_KEYS = ("ecosystem", "name", "version", "file_hash")

# Member facts (the full package bodies) for each open burst, by gate id. Kept in memory only: after a restart a
# burst without them is not joined again, and the next version opens a new burst (fail closed, one more call).
_facts: dict[str, list[Facts]] = {}
_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def _team_lock(team: str) -> threading.Lock:
    # One lock per team, not per laptop, so the open-burst cap across a team's laptops holds under races.
    with _locks_guard:
        return _locks.setdefault(team, threading.Lock())


def _sorted(members: list[dict]) -> list[dict]:
    return sorted(({k: str(m[k]) for k in MEMBER_KEYS} for m in members), key=lambda m: tuple(m[k] for k in MEMBER_KEYS))


def artefact(members: list[dict]) -> bytes:
    return canonical(_sorted(members))


def identity(members: list[dict]) -> str:
    """sha256 of canonical JSON of the members sorted by (ecosystem, name, version, file_hash)."""
    return sha256_hex(artefact(members))


def frozen(gate: Gate) -> bool:
    """True once the reason step started (any reviewer record), any decision was spoken, or the gate stopped waiting."""
    session = store.get_session(gate.session_id) if gate.session_id else None
    return bool(session is None or session.review or session.decisions or gate.status != "awaiting" or gate.burst.get("frozen"))


def prompt(n_new: int, n_held: int, why: str, n_blocked: int) -> str:
    packages = "1 new package" if n_new == 1 else f"{n_new} new packages"
    held = "1 is held" if n_held == 1 else "none are held" if n_held == 0 else f"{n_held} are held"
    text = f"npm wants {packages}; {held}: {why or CLEAN_WHY}"
    if n_blocked > 0:
        text += " 1 was blocked and will not install." if n_blocked == 1 else f" {n_blocked} were blocked and will not install."
    return text


def _max_open() -> int:
    try:
        return max(1, int(os.environ.get("SHIPGATE_PROXY_BURSTS_MAX", "20")))
    except ValueError:
        return 20


def _bursts(team: str) -> list[Gate]:
    # shortcut: a linear scan over every gate, fine for one service; index by team if gate counts grow.
    return [g for g in store.list_gates() if g.kind == "preinstall" and g.burst and g.burst.get("team") == team]


def _merge(laptop: str, members: list[Facts], blocked: list[dict]) -> tuple[dict, str]:
    from shipgate import registry_live
    from shipgate.preinstall import evaluate
    from shipgate.services import DEV_INSTALL_CONTEXT

    report = evaluate({**DEV_INSTALL_CONTEXT, "phase": "merge", "package_name": f"npm install on {laptop}", "version": "",
                       "vuln_ids": [], "added_packages": [f.body for f in members]}, registry_live.now())
    why = " ".join(dict.fromkeys(str(c.get("why") or c.get("reason") or "") for c in report["checks"] if c["decision"] != "allow"))
    n_held = sum(1 for f in members if f.report.get("decision") != "allow")
    return report, prompt(len(members), n_held, why, len(blocked))


def _member(facts: Facts) -> dict:
    return {"ecosystem": facts.ecosystem, "name": facts.name, "version": facts.version, "file_hash": facts.file_hash}


def _refresh(gate: Gate, members: list[Facts], blocked: list[dict]) -> bool:
    from shipgate import engine

    with engine.gate_lock(gate.id):
        if frozen(gate):
            return False
        report, words = _merge(gate.burst["laptop"], members, blocked)
        before = dict(gate.burst)
        gate.burst = {**gate.burst, "members": [_member(f) for f in members], "blocked": blocked}
        if not engine.refresh_burst(gate.id, report, artefact(gate.burst["members"]), words):
            gate.burst = before
            return False
        _facts[gate.id] = members
        return True


def _open(team: str, laptop: str, facts: Facts) -> Decision:
    from shipgate import engine
    from shipgate.services import DEV_INSTALL_CONTEXT, open_dev_install

    member = _member(facts)
    body = {**DEV_INSTALL_CONTEXT, "phase": "merge", "package_name": f"npm install on {laptop}", "version": "",
            "vuln_ids": [], "added_packages": [facts.body], "registry_live": True, "line": f"install burst on {laptop}",
            "registry_source": facts.body.get("registry_source") or "", "registry_read_at": facts.body.get("registry_read_at") or ""}
    opened = open_dev_install(body, artefact([member]))
    gate = store.get_gate(str(opened.get("gate_id") or ""))
    if gate is None:
        return Decision("block", "the install gate did not open; fail closed")
    with engine.gate_lock(gate.id):
        gate.team = team
        gate.burst = {"team": team, "laptop": laptop, "members": [member], "frozen": False, "blocked": []}
        gate.identity_sha256 = identity([member])
        report, words = _merge(laptop, [facts], [])
        engine.refresh_burst(gate.id, report, artefact([member]), words)
        _facts[gate.id] = [facts]
    return Decision("held", HELD, gate.id)


def join(team: str, laptop: str, facts: Facts) -> Decision:
    """Held with the burst's gate id: the version joins this laptop's open burst, or opens one."""
    member = _member(facts)
    with _team_lock(team):
        bursts = _bursts(team)
        mine = [g for g in bursts if g.burst.get("laptop") == laptop]
        for gate in mine:
            # Already in a burst that still waits for a person (open or frozen): same gate, no second call.
            if gate.status not in {"blocked", "rejected", "stopped", "paused", "rolled_back"} and member in gate.burst.get("members", []):
                return Decision("held", HELD, gate.id)
        for gate in mine:
            if gate.id in _facts and not frozen(gate) and _refresh(gate, [*_facts[gate.id], facts], list(gate.burst.get("blocked") or [])):
                return Decision("held", HELD, gate.id)
        if sum(1 for g in bursts if not frozen(g)) >= _max_open():
            return Decision("block", TOO_MANY)
        return _open(team, laptop, facts)


def note_blocked(team: str, laptop: str, name: str, version: str, reason: str) -> None:
    """A blocked version is listed on the laptop's open burst for the words. It never joins the member set."""
    with _team_lock(team):
        for gate in _bursts(team):
            if gate.burst.get("laptop") != laptop or gate.id not in _facts or frozen(gate):
                continue
            blocked = list(gate.burst.get("blocked") or [])
            if not any(b["name"] == name and b["version"] == version for b in blocked):
                _refresh(gate, _facts[gate.id], [*blocked, {"name": name, "version": version, "reason": reason}])
            return


def approve(gate: Gate) -> None:
    """After a voiced allow the reviewer accepted: every member is approved in the team ledger. A spoken block
    writes blocked rows. Anything else writes nothing."""
    from shipgate.engine import _now

    burst = gate.burst or {}
    record = gate.review_record or {}
    if gate.status == "clear" and gate.decision == "allow" and (record.get("reviewer") or {}).get("verdict") == "pass":
        state, reason = "approved", str(record.get("why_needed") or "")[:200]
    elif gate.status == "blocked" and gate.decision == "block":
        state, reason = "blocked", "blocked on the phone"
    else:
        return
    who = str(record.get("approver_principal") or "") or "unpaired"
    team = str(burst.get("team") or "")
    gate.burst = {**burst, "frozen": True}
    for m in burst.get("members") or []:
        row = {"team": team, **m, "state": state, "gate_id": gate.id, "who": who, "reason": reason, "at": _now(), "releases": []}
        ledger.put(ledger.key(team, m["ecosystem"], m["name"], m["version"], m["file_hash"]), row)
    _facts.pop(gate.id, None)
