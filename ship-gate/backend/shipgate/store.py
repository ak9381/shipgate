"""In-memory gates, sessions, replays, and the hash-chained audit log.

With SHIPGATE_STATE=firestore a copy is written through to Firestore and read back at startup
(state_store.py). Memory stays the source of truth while the process runs."""

from __future__ import annotations

import asyncio
import base64
import copy
import json
import logging
import os
import threading
import re
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from shipgate.chain import GENESIS, event_hash, verify_events
from shipgate.config import silence_seconds

log = logging.getLogger("shipgate.store")

# The same rule as registry_proxy.LAPTOP: a hostname's first label. Only a label, never used for auth.
LAPTOP_LABEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,39}$")
# Policy: rows per team. A trial team mints registry tokens for any label, so it gets a small cap of its own, and all
# trials together share one more cap. A full team only ever evicts its own oldest row, never another team's.
LAPTOPS_MAX = 500
TRIAL_LAPTOPS_MAX = 50
TRIALS_LAPTOPS_MAX = 500
GUARD_STATES = ("on", "off", "proxy")


def clean_laptop(value: object) -> str:
    """The laptop label when it is a short plain label, else "" (dropped, never repaired)."""
    return value if isinstance(value, str) and LAPTOP_LABEL.fullmatch(value) else ""


@dataclass
class Gate:
    id: str
    kind: str
    repo: str
    ref: str
    status: str
    announced_sha256: str
    artefact: bytes
    findings: list[dict]
    evidence_text: str
    evidence_nonce: str
    verdict_text: str
    provider: str
    provider_label: str
    live_gemini: bool
    fail_closed: bool
    decision: str
    session_id: str | None = None
    created_at: str = ""
    latency: dict = field(default_factory=dict)
    rollout: dict = field(default_factory=dict)
    campaign_id: str | None = None
    blast: dict = field(default_factory=dict)
    transaction: dict = field(default_factory=dict)
    swap_to: str = ""
    package: str = ""
    fingerprint: str = ""
    codeowners: str = ""
    shields: list = field(default_factory=list)
    checks: list = field(default_factory=list)
    tier: dict = field(default_factory=dict)
    image_digest: str = ""
    attestation: dict = field(default_factory=dict)
    rollout_name: str = ""
    identity_sha256: str = ""
    page: dict = field(default_factory=dict)
    review_record: dict = field(default_factory=dict)
    # Gemini Live usage and turn marks for this gate. Empty until a Live session runs.
    live: dict = field(default_factory=dict)
    # Sandbox integration run for this gate (sandbox_gate.py). Empty when none was asked for.
    sandbox: dict = field(default_factory=dict)
    # CI facts that are links, not evidence: {"run_url": "https://github.com/<owner>/<repo>/actions/runs/<id>"}.
    ci: dict = field(default_factory=dict)
    # The team whose per-team key signed the CI webhook (SHIPGATE_TEAM_KEYS). "" for the single shared key.
    team: str = ""
    # True while the Gemini investigator runs after the gate opened (engine.verdict_in_background).
    verdict_pending: bool = False
    # Wall-clock time (time.time()) the pending verdict was asked. Persisted, so any instance can see a lost one.
    verdict_pending_at: float = 0.0
    # The investigator tools run for this verdict (install_tools.TOOL_NAMES), in the order they ran.
    tool_calls: list = field(default_factory=list)
    # Fixed words about the investigation, built only from tool facts (install_tools.hold_words). Spoken and given
    # to Live. Never model text.
    hold_words: str = ""
    # A release dependency approved on a laptop (ci_deps.ledger_line): fixed words and a handle, never the reason.
    ledger_line: str = ""
    # A laptop install the person allowed, after npm ran: {"package", "lockfile_sha256", "packages": [[name, version]],
    # "snapshot": {file: sha256}, "known": [advisory ids at install time]}. Empty until the CLI reports it.
    installed: dict = field(default_factory=dict)
    # A laptop install burst through the registry proxy (bursts.py): {"team", "laptop", "members", "frozen", "blocked"}.
    burst: dict = field(default_factory=dict)
    # Which door asked for an install (engine.install_source) and the laptop label it sent. "" when not recorded.
    source: str = ""
    laptop: str = ""


@dataclass
class Session:
    id: str
    gate_id: str
    state: str
    prompt: str
    alert_reason: str = ""
    deadline: float | None = None
    silence_consumed: bool = False
    # True while the first prompt waits to be spoken. The silence countdown starts on prompt_spoken.
    silence_pending: bool = False
    decisions: list = field(default_factory=list)
    # When the session opened, and the last sign of life on it (monotonic). An idle call closes after
    # SHIPGATE_RING_TIMEOUT_S counted from the last sign of life, not from the open (review, 3 Dec 2026).
    opened_at: float = field(default_factory=time.monotonic)
    last_activity: float = field(default_factory=time.monotonic)
    clock_samples: list = field(default_factory=list)
    clock_offset_ns: int = 0
    review: dict = field(default_factory=dict)
    # Wrong digest readbacks after a go (SHIPGATE_READBACK=1). The second one closes the session to held.
    readback_misses: int = 0
    readback_ok: bool = False
    # Something else on the phone cut the call (an incoming call, the app sent away). Cleared on Continue.
    interrupted: bool = False
    # Set by Continue for the next Live kickoff: {"held_by_silence": bool}. The relay uses it once.
    resumed: dict = field(default_factory=dict)
    # The approver named in the phone's signed token (SHIPGATE_DEVICE_AUTH=1). Empty when device auth is off.
    principal: str = ""


class Store:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.loop: asyncio.AbstractEventLoop | None = None
        self._stop = threading.Event()
        self.watcher: threading.Thread | None = None
        self.gates: dict[str, Gate] = {}
        self.order: list[str] = []
        self.sessions: dict[str, Session] = {}
        self.events: list[dict] = []
        self.replays: list[dict] = []
        self.campaigns: dict[str, dict] = {}
        self.one_shots: dict[str, dict] = {}
        self.file_fingerprints: dict[str, dict] = {}
        # Approvals ledger rows (ledger.py), keyed by ledger.key.
        self.approvals: dict[str, dict] = {}
        # Team laptops for the Laptops panel, keyed "team|laptop" (note_laptop).
        self.laptops: dict[str, dict] = {}
        self.console_subs: dict[str, list] = defaultdict(list)
        self.voice_subs: dict[str, list] = defaultdict(list)
        self.chain_needs_look = False
        # Set when this instance's chain no longer extends the saved one. The next append resyncs first.
        self.chain_forked = False
        # Firestore writer (state_store.FirestoreState). None in the default memory mode.
        self.persist = None

    def reset(self) -> None:
        # Tests use this. It never deletes anything in Firestore. It detaches the writer, so a fresh
        # chain started after a reset cannot overwrite the saved one.
        if self.persist is not None:
            self.persist.stop()
            self.persist = None
        with self._lock:
            self.gates = {}
            self.order = []
            self.sessions = {}
            self.events = []
            self.replays = []
            self.campaigns = {}
            self.one_shots = {}
            self.file_fingerprints = {}
            self.approvals = {}
            self.laptops = {}
            self.console_subs = defaultdict(list)
            self.voice_subs = defaultdict(list)
            self.chain_needs_look = False
            self.chain_forked = False
        path = audit_path()
        if path.exists():
            path.write_text("")
        side = unverified_path()
        if side.exists():
            side.write_text("")

    def start_watcher(self) -> None:
        if self.watcher and self.watcher.is_alive():
            return
        self._stop = threading.Event()

        def run() -> None:
            while not self._stop.is_set():
                try:
                    self.apply_due_silence()
                except Exception:
                    log.exception("silence watcher")
                try:
                    self.apply_due_sandbox()
                except Exception:
                    log.exception("sandbox watcher")
                try:
                    self.apply_due_ring()
                except Exception:
                    log.exception("ring watcher")
                self._stop.wait(0.05)

        self.watcher = threading.Thread(target=run, name="silence-watcher", daemon=True)
        self.watcher.start()

    def stop_watcher(self) -> None:
        self._stop.set()

    def append_event(self, gate_id: str, kind: str, payload: dict, ts: str, decision: bool = False) -> dict:
        """Append to the hash chain. decision=True marks an event that records a decision: it is refused
        (AuditRefused) while the Firestore event queue is over its bound, so no decision goes unaudited."""
        with self._lock:
            event, saved = self._link_and_save(gate_id, kind, payload, ts, decision)
            self.events.append(event)
            self._append_jsonl(event)
            if self.persist is not None:
                if not saved:
                    from shipgate.state_store import dumps

                    seq = len(self.events) - 1
                    self.persist.mark("event", f"{seq:012d}", {"seq": seq, "json": dumps(event)})
                self._persist_gate_locked(gate_id)
        try:
            from shipgate.governance import fanout_audit

            fanout_audit(event)
        except Exception:
            log.exception("audit fanout")
        # Cloud Logging audit sink. Off by default; never blocks or allows a gate.
        try:
            from shipgate.audit_sink import emit_event

            emit_event(event)
        except Exception:
            log.exception("audit sink")
        return event

    def _link_and_save(self, gate_id: str, kind: str, payload: dict, ts: str, decision: bool = False) -> tuple[dict, bool]:
        """Link the event to the tip. With Firestore, claim its slot first (create, never overwrite).
        A taken slot means another instance appended: take in its events and link again. If the saved
        chain forked below this instance's tip, resync to it and link the same event again. Returns
        (event, saved). Raises AuditRefused when the event cannot be audited; the action is refused."""
        from shipgate.state_store import MAX_EVENT_BACKLOG, AuditRefused, ChainConflict, dumps

        def link() -> dict:
            prev = self.events[-1]["hash"] if self.events else GENESIS
            return {
                "gate_id": gate_id,
                "kind": kind,
                "payload": payload,
                "ts": ts,
                "prev_hash": prev,
                "hash": event_hash(prev, gate_id, kind, payload, ts),
            }

        def resync() -> bool:
            # Only a decision may be refused. Other events (gate open, pause, stop, silence) record a change
            # already made, so they are queued (never dropped) when the saved chain cannot be read.
            try:
                self._resync_locked()
                return True
            except Exception as exc:
                if decision:
                    raise AuditRefused(f"audit chain cannot resync ({type(exc).__name__}); decision refused") from exc
                log.warning("audit resync failed (%s); event queued", type(exc).__name__)
                return False

        if self.persist is None:
            return link(), False
        if self.chain_forked and not resync():
            return link(), False
        backlog = self.persist.event_backlog()
        if decision and backlog > MAX_EVENT_BACKLOG:
            raise AuditRefused("audit events are not reaching Firestore; decisions are refused until the queue drains")
        if backlog:
            # Events are already waiting: queue behind them without a Firestore call under the store lock.
            return link(), False
        resyncs = 0
        for _attempt in range(12):
            event = link()
            prev = event["prev_hash"]
            seq = len(self.events)
            try:
                self.persist.append_event(seq, {"seq": seq, "json": dumps(event)})
                return event, True
            except ChainConflict:
                newer = self.persist.read_events_from(seq)
            except AuditRefused:
                raise
            except Exception as exc:
                # Firestore unreachable: keep today's rule. Memory and the local file hold the event and
                # the writer retries it, still with create(), so it can never overwrite another event.
                log.warning("audit event %s not saved yet (%s); queued", seq, type(exc).__name__)
                return event, False
            if newer and verify_events(newer, prev)["ok"]:
                for row in newer:
                    self.events.append(row)
                    self._append_jsonl(row)
                continue
            # The saved chain forked below this tip. Follow it (the store is the authority), then retry.
            resyncs += 1
            if resyncs > 3:
                break
            log.error("audit chain forked at slot %s; resyncing from the saved chain", seq)
            self.chain_forked = True
            if not resync():
                return link(), False
        if not decision:
            return link(), False  # queued; the writer saves it or a later resync keeps it as an orphan
        raise ChainConflict("audit event could not be saved after retries; decision refused")

    def _resync_locked(self) -> None:
        """Follow the saved chain from the last event both agree on. Local events the saved chain never
        took are kept in full (events_orphaned in Firestore and the local unverified file) and named in a
        chain.resync event. Never writes over a saved event or the local audit file. Raises (the action
        is refused, and the next append tries again) if Firestore cannot be read."""
        from datetime import datetime, timezone

        import time as _time

        from shipgate.governance import LocalJsonlSink
        from shipgate.state_store import MAX_RESYNC_S, MAX_RESYNC_WALK, AuditRefused

        self.chain_forked = True
        keep = len(self.events)
        started = _time.monotonic()
        while keep > 0:
            if len(self.events) - keep >= MAX_RESYNC_WALK or _time.monotonic() - started > MAX_RESYNC_S:
                raise AuditRefused("audit resync walk-back limit reached; restart to reload the saved chain")
            row = self.persist.read_event(keep - 1)
            if row is not None and row.get("hash") == self.events[keep - 1].get("hash"):
                break
            keep -= 1
        saved: list[dict] = []
        while True:
            more = self.persist.read_events_from(keep + len(saved))
            saved.extend(more)
            if len(more) < 200:
                break
        lost = self.events[keep:]
        for row in lost:
            self.persist.save_orphan(row)
        self.persist.drop_pending_events()
        for row in lost:
            LocalJsonlSink().emit(row, broken=True)
        self.events = self.events[:keep] + saved
        self.chain_needs_look = not verify_events(self.events)["ok"]
        self.chain_forked = False
        self.append_event(
            "local",
            "chain.resync",
            {
                "lost_count": len(lost),
                "lost_hashes": [row.get("hash") for row in lost][:50],
                "orphaned_to": "events_orphaned",
                "from_slot": keep,
            },
            datetime.now(timezone.utc).isoformat(),
        )

    def load_audit(self) -> dict:
        path = audit_path()
        if not path.exists():
            self.chain_needs_look = False
            return {"ok": True, "loaded": 0}
        events = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                events.append(json.loads(line))
        report = verify_events(events)
        with self._lock:
            self.events = events
            self.chain_needs_look = not report["ok"]
        return report

    def _append_jsonl(self, event: dict) -> None:
        from shipgate.governance import LocalJsonlSink

        LocalJsonlSink().emit(event, broken=self.chain_needs_look)

    def chain_report(self) -> dict:
        with self._lock:
            # Verifying re-hashes every event, and each listed gate asks: verify once per chain change, hand out copies.
            key = (id(self.events), len(self.events), self.events[-1].get("hash") if self.events else "", self.chain_forked, self.chain_needs_look)
            cached = getattr(self, "_chain_cache", None)
            if cached is not None and cached[0] == key:
                return copy.deepcopy(cached[1])
            report = self._chain_report_locked()
            # Not cached while the chain needs a look: its count is read from a file that changes on its own.
            self._chain_cache = None if self.chain_needs_look else (key, copy.deepcopy(report))
            return report

    def _chain_report_locked(self) -> dict:
        report = verify_events(list(self.events))
        if self.chain_forked:
            report["ok"] = False
            report["note"] = "This instance's chain forked from the saved one; it resyncs on the next append"
            report["unverified_count"] = 0
        elif self.chain_needs_look:
            report["ok"] = False
            report["note"] = "Chain needs a look"
            report["unverified_count"] = len(_read_jsonl(unverified_path()))
        else:
            report["unverified_count"] = 0
        return report

    def events_for(self, gate_id: str) -> list[dict]:
        with self._lock:
            return [event for event in self.events if event["gate_id"] == gate_id]

    def add_gate(self, gate: Gate) -> None:
        with self._lock:
            self.gates[gate.id] = gate
            self.order.append(gate.id)
            self._persist_gate_locked(gate.id)

    def get_gate(self, gate_id: str) -> Gate | None:
        with self._lock:
            return self.gates.get(gate_id)

    def list_gates(self) -> list[Gate]:
        with self._lock:
            return [self.gates[gid] for gid in reversed(self.order) if gid in self.gates]

    def add_session(self, session: Session) -> None:
        with self._lock:
            self.sessions[session.id] = session
            if self.persist is not None:
                self.persist.mark("session", session.id)

    def get_session(self, session_id: str) -> Session | None:
        with self._lock:
            return self.sessions.get(session_id)

    def session_for_gate(self, gate_id: str) -> Session | None:
        with self._lock:
            for session in self.sessions.values():
                if session.gate_id == gate_id:
                    return session
            return None

    def remember_campaign(self, fingerprint: str, gate_id: str) -> str | None:
        with self._lock:
            current = self.campaigns.get(fingerprint)
            if current is None:
                self.campaigns[fingerprint] = {"id": "c_" + fingerprint[:8], "gates": [gate_id]}
                self._persist_key("campaign", fingerprint)
                return None
            current["gates"].append(gate_id)
            self._persist_key("campaign", fingerprint)
            return current["id"]

    def fingerprint_index(self) -> dict[str, dict]:
        with self._lock:
            return dict(self.file_fingerprints)

    def remember_fingerprint(self, digest: str, gate_id: str, rule_id: str, path: str) -> None:
        with self._lock:
            self.file_fingerprints.setdefault(
                digest,
                {"gate_id": gate_id, "rule_id": rule_id, "path": path},
            )
            self._persist_key("fingerprint", digest)

    @staticmethod
    def _one_shot_key(artefact_sha: str, team: str) -> str:
        # A team's grant is only for that team: trial B or an unsigned caller with the same bytes cannot use it.
        return f"{team}|{artefact_sha}" if team else artefact_sha

    def grant_one_shot(self, artefact_sha: str, gate_id: str, team: str = "") -> None:
        key = self._one_shot_key(artefact_sha, team)
        with self._lock:
            self.one_shots[key] = {"remaining": 1, "source_gate": gate_id}
            self._persist_key("one_shot", key)

    def consume_one_shot(self, artefact_sha: str, team: str = "") -> bool:
        key = self._one_shot_key(artefact_sha, team)
        with self._lock:
            row = self.one_shots.get(key)
            if not row or row.get("remaining", 0) < 1:
                return False
            row["remaining"] -= 1
            self._persist_key("one_shot", key)
            return True

    def get_approval(self, key: str) -> dict | None:
        with self._lock:
            row = self.approvals.get(key)
            return copy.deepcopy(row) if row is not None else None

    def put_approval(self, key: str, row: dict) -> None:
        with self._lock:
            self.approvals[key] = copy.deepcopy(row)
            self._persist_key("approval", key)

    def approvals_for(self, team: str, ecosystem: str, name: str, version: str) -> list[dict]:
        want = (team, ecosystem, name, version)
        with self._lock:
            return [
                copy.deepcopy(row)
                for row in self.approvals.values()
                if (row.get("team"), row.get("ecosystem"), row.get("name"), row.get("version")) == want
            ]

    def note_laptop(self, team: str, laptop: str, *, guard: str | None = None, decision: dict | None = None, create: bool = False) -> None:
        """Mark a laptop seen. Only a signed heartbeat or a valid registry token may create its row (create=True)."""
        from datetime import datetime, timezone

        laptop = clean_laptop(laptop)
        if not laptop:
            return
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        key = f"{team}|{laptop}"
        with self._lock:
            row = self.laptops.get(key)
            if row is None:
                if not create:
                    return
                trial = team.startswith("trial-")
                mine = [k for k, r in self.laptops.items() if r["team"] == team]
                if len(mine) >= (TRIAL_LAPTOPS_MAX if trial else LAPTOPS_MAX):
                    # shortcut: the evicted row's Firestore copy stays; load_state trims to the caps again.
                    del self.laptops[min(mine, key=lambda k: self.laptops[k]["last_seen"])]
                elif trial and sum(1 for r in self.laptops.values() if r["team"].startswith("trial-")) >= TRIALS_LAPTOPS_MAX:
                    return  # every trial together is full: no new trial row, and no other team's row is touched
                row = self.laptops[key] = {"team": team, "laptop": laptop, "guard": "off", "last_seen": now, "last_decision": {}}
            if guard in GUARD_STATES:
                row["guard"] = guard
            if decision:
                row["last_decision"] = {k: str(decision.get(k) or "") for k in ("package", "decision", "gate_id")} | {"at": now}
            row["last_seen"] = now
            self._persist_key("laptop", key)

    def laptops_for(self, teams: set[str] | None) -> list[dict]:
        """None is the owner: every row outside a trial. A set of trial teams sees only those teams' rows."""
        with self._lock:
            rows = [
                copy.deepcopy(row)
                for row in self.laptops.values()
                if (not str(row.get("team") or "").startswith("trial-") if teams is None else row.get("team") in teams)
            ]
        return sorted(rows, key=lambda row: row.get("last_seen") or "", reverse=True)

    def add_replay(self, replay: dict) -> None:
        with self._lock:
            self.replays.append(replay)
            if self.persist is not None:
                from shipgate.state_store import dumps

                seq = len(self.replays) - 1
                self.persist.mark("replay", f"{seq:012d}", {"seq": seq, "json": dumps(replay)})

    def replays_for(self, gate_id: str | None = None) -> list[dict]:
        with self._lock:
            if gate_id is None:
                return list(self.replays)
            return [item for item in self.replays if item["gate_id"] == gate_id]

    def arm(self, session: Session, reason: str, prompt: str, state: str) -> None:
        session.state = state
        session.prompt = prompt
        session.alert_reason = reason
        session.deadline = time.monotonic() + silence_seconds()
        session.silence_consumed = False
        session.silence_pending = False
        self.persist_session(session)

    def clear_deadline(self, session: Session) -> None:
        session.deadline = None
        self.persist_session(session)

    def apply_due_silence(self) -> None:
        now = time.monotonic()
        with self._lock:
            due = [
                session.id
                for session in self.sessions.values()
                if session.deadline is not None and now >= session.deadline and not session.silence_consumed
            ]
        for session_id in due:
            self.apply_silence(session_id, source="timeout")

    def touch(self, session: Session | None) -> None:
        """A sign of life on this call (an utterance, the prompt spoken, a Live session, a re-arm)."""
        if session is not None:
            session.last_activity = time.monotonic()
            self.persist_session(session)

    def apply_due_ring(self) -> None:
        """An idle call stops ringing (QA, 3 Dec 2026: two live gates rang for over an hour).

        A session waiting for a decision with no silence countdown running closes to held after
        SHIPGATE_RING_TIMEOUT_S (300 s) without a sign of life, twice that once a reason was given.
        A gate whose sandbox is still running is left alone. Nothing ships."""
        try:
            limit = max(30.0, float(os.environ.get("SHIPGATE_RING_TIMEOUT_S", "300")))
        except ValueError:
            limit = 300.0
        now = time.monotonic()
        with self._lock:
            due = []
            for session in self.sessions.values():
                if session.state != "awaiting_decision" or session.deadline is not None or session.silence_consumed:
                    continue
                gate = self.gates.get(session.gate_id)
                if gate is not None and (getattr(gate, "sandbox", None) or {}).get("state") == "running":
                    continue
                if now - session.last_activity >= (limit * 2 if session.review else limit):
                    due.append(session.id)
        for session_id in due:
            self.apply_silence(session_id, source="ring_timeout")

    def apply_due_sandbox(self) -> None:
        """A sandbox run that did not report by its deadline holds the gate."""
        now = time.time()
        with self._lock:
            due = [
                gate.id
                for gate in self.gates.values()
                if (getattr(gate, "sandbox", None) or {}).get("state") == "running" and now >= float(gate.sandbox.get("deadline") or 0)
            ]
        if due:
            from shipgate.engine import sandbox_timeout

            for gate_id in due:
                sandbox_timeout(gate_id)

    def apply_silence(self, session_id: str, source: str) -> dict | None:
        from shipgate.engine import silence_transition

        return silence_transition(session_id, source)

    # --- Firestore write-through (SHIPGATE_STATE=firestore). All no-ops in memory mode. -------------

    def persist_gate(self, gate_id: str) -> None:
        """Queue a save of this gate and its sessions. engine._publish_gate calls it after a change."""
        if self.persist is None:
            return
        with self._lock:
            self._persist_gate_locked(gate_id)

    def persist_session(self, session: Session | None) -> None:
        if self.persist is not None and session is not None:
            self.persist.mark("session", session.id)

    def _persist_gate_locked(self, gate_id: str) -> None:
        if self.persist is None or gate_id not in self.gates:
            return
        self.persist.mark("gate", gate_id)
        for session in self.sessions.values():
            if session.gate_id == gate_id:
                self.persist.mark("session", session.id)

    def _persist_key(self, kind: str, key: str) -> None:
        if self.persist is not None:
            self.persist.mark(kind, key)

    def snapshot_for_persist(self, kind: str, key: str) -> dict | None:
        """A copy of one record for the writer thread, taken under the store lock."""
        from shipgate import state_store

        with self._lock:
            if kind == "gate":
                gate = self.gates.get(key)
                if gate is None:
                    return None
                order = self.order.index(key) if key in self.order else len(self.order)
                return {"gate": state_store.gate_to_doc(gate), "artefact": bytes(gate.artefact or b""), "order": order}
            if kind == "session":
                session = self.sessions.get(key)
                return state_store.session_to_doc(session) if session is not None else None
            table = {
                "campaign": self.campaigns,
                "one_shot": self.one_shots,
                "fingerprint": self.file_fingerprints,
                "approval": self.approvals,
                "laptop": self.laptops,
            }.get(kind)
            if table is None or key not in table:
                return None
            return state_store.loads(state_store.dumps(table[key]))

    def load_state(self) -> dict:
        """Startup load. Memory mode reads the local audit file as before. Firestore mode rebuilds
        gates, sessions, events (in chain order), replays and the small tables from Firestore."""
        from shipgate import state_store

        if self.persist is not None:
            return {"ok": True, "backend": "firestore", "note": "already attached"}
        persister = state_store.open_persister()
        if persister is None:
            report = self.load_audit()
            report["backend"] = "memory"
            return report
        try:
            saved = persister.read_all()
        except Exception as exc:
            # Fail closed: never write over saved state we could not read.
            reason = f"Firestore load failed ({type(exc).__name__}); state is in memory only"
            log.error("%s: %s", reason, exc)
            state_store.mark_loaded(False, reason)
            report = self.load_audit()
            report["backend"] = "memory"
            return report
        report = self._rebuild(saved, persister)
        backfill_from = report.pop("backfill_from")
        persister.store = self
        self.persist = persister
        persister.start()
        for seq in range(backfill_from, len(self.events)):
            persister.mark("event", f"{seq:012d}", {"seq": seq, "json": state_store.dumps(self.events[seq])})
        state_store.mark_loaded(True, None)
        log.warning(
            "state_backend=firestore prefix=%s gates=%s sessions=%s events=%s chain_ok=%s",
            persister.prefix, report["gates"], report["sessions"], report["count"], report["ok"],
        )
        report["backend"] = "firestore"
        return report

    def _rebuild(self, saved: dict, persister) -> dict:
        from shipgate import state_store

        artefacts = {doc_id: body for doc_id, body in saved["artefacts"]}
        gates: list[tuple[int, Gate]] = []
        for doc_id, body in saved["gates"]:
            try:
                art = artefacts.get(doc_id) or {}
                raw = b"" if art.get("skipped") or not art.get("b64") else base64.b64decode(art["b64"])
                gate = state_store.gate_from_doc(state_store.loads(body["json"]), raw, Gate)
                gates.append((int(body.get("order", 0)), gate))
                persister._artefact_sha[gate.id] = str(art.get("sha256") or "")
            except Exception:
                log.exception("could not load saved gate %s; skipped", doc_id)
        gates.sort(key=lambda pair: pair[0])
        sessions: dict[str, Session] = {}
        for doc_id, body in saved["sessions"]:
            try:
                session = state_store.session_from_doc(state_store.loads(body["json"]), Session)
                sessions[session.id] = session
            except Exception:
                log.exception("could not load saved session %s; skipped", doc_id)

        def in_order(rows: list) -> list:
            return [state_store.loads(body["json"]) for _id, body in sorted(rows, key=lambda row: int(row[1].get("seq", 0)))]

        def table(rows: list) -> dict:
            return {body["key"]: state_store.loads(body["json"]) for _id, body in rows if "key" in body}

        saved_events = in_order(saved["events"])
        # The local audit file may hold events Firestore missed (a failed write). Use it only when it
        # extends the saved chain and verifies; otherwise Firestore wins and the file is rewritten.
        events = saved_events
        local = _read_jsonl(audit_path())
        if (
            len(local) > len(saved_events)
            and [row.get("hash") for row in local[: len(saved_events)]] == [row.get("hash") for row in saved_events]
            and verify_events(local)["ok"]
        ):
            events = local
        elif local != saved_events:
            path = audit_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("".join(json.dumps(row, sort_keys=True) + "\n" for row in events), encoding="utf-8")
        report = verify_events(events)
        with self._lock:
            self.gates = {gate.id: gate for _order, gate in gates}
            self.order = [gate.id for _order, gate in gates]
            self.sessions = sessions
            self.events = list(events)
            self.replays = in_order(saved["replays"])
            self.campaigns = table(saved["campaigns"])
            self.one_shots = table(saved["one_shots"])
            self.file_fingerprints = table(saved["fingerprints"])
            self.approvals = table(saved.get("approvals", []))
            self.laptops = _trim_laptops(table(saved.get("laptops", [])))
            # A saved chain that does not verify shows "Chain needs a look", as a broken local file does.
            self.chain_needs_look = not report["ok"]
        report.update({"gates": len(gates), "sessions": len(sessions), "backfill_from": len(saved_events)})
        return report

    def subscribe(self, channel: str, key: str, queue: asyncio.Queue) -> None:
        with self._lock:
            target = self.console_subs if channel == "console" else self.voice_subs
            target[key].append(queue)

    def unsubscribe(self, channel: str, key: str, queue: asyncio.Queue) -> None:
        with self._lock:
            target = self.console_subs if channel == "console" else self.voice_subs
            target[key] = [item for item in target[key] if item is not queue]

    def publish(self, channel: str, key: str, message: dict) -> None:
        with self._lock:
            target = self.console_subs if channel == "console" else self.voice_subs
            queues = list(target.get(key, []))
            loop = self.loop
        for queue in queues:
            if loop is not None and loop.is_running():
                loop.call_soon_threadsafe(queue.put_nowait, message)
            else:
                try:
                    queue.put_nowait(message)
                except Exception:  # noqa: BLE001 - a full or closed subscriber queue must not break the gate
                    pass


def _trim_laptops(rows: dict[str, dict]) -> dict[str, dict]:
    """The newest rows within the caps note_laptop keeps (per team, and all trials together)."""
    kept: dict[str, dict] = {}
    count: dict[str, int] = defaultdict(int)
    trials = 0
    for key in sorted(rows, key=lambda k: str(rows[k].get("last_seen") or ""), reverse=True):
        team = str(rows[key].get("team") or "")
        trial = team.startswith("trial-")
        if count[team] >= (TRIAL_LAPTOPS_MAX if trial else LAPTOPS_MAX) or (trial and trials >= TRIALS_LAPTOPS_MAX):
            continue
        count[team] += 1
        trials += trial
        kept[key] = rows[key]
    return kept


def audit_path() -> Path:
    raw = os.environ.get("SHIPGATE_AUDIT_PATH")
    if raw:
        return Path(raw)
    return Path(__file__).resolve().parents[1] / ".shipgate-audit" / "audit.jsonl"


def unverified_path() -> Path:
    path = audit_path()
    return path.with_name(path.name + ".unverified")


def _read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


store = Store()
