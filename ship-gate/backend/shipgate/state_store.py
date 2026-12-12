"""Optional Firestore copy of the in-memory state. Off by default.

SHIPGATE_STATE=memory (the default) keeps everything in memory, as before. Nothing from
google.cloud is imported. SHIPGATE_STATE=firestore writes gates, sessions, audit events,
replays, campaigns, allow-once grants, file fingerprints, approvals and laptops to Firestore, and reads them
back when the process starts, so open gates survive a Cloud Run restart or redeploy.

Rules:
- Memory stays the source of truth while the process runs. Writes go through one
  background thread. A failed write is logged, retried a few times and counted in
  /api/v1/health. It never blocks or breaks a request, and never allows a gate.
- One instance only (--max-instances=1). Two instances would each hold their own memory
  and overwrite each other's gate documents. Multi-instance consistency is out of scope,
  except for the audit chain: a deploy runs the old and the new revision side by side, so an
  event is written with create() (never set()) on its sequence slot. A taken slot means this
  instance's tip is stale; the store reads the saved events after it and retries.
- Any other SHIPGATE_STATE value, a missing library, a client that cannot be built, or a
  load that fails at startup: the process runs memory-only, logs an error, and health says
  state_backend=memory with the reason. It never writes over saved state it could not read.
- Live queues (console and phone subscribers) are never saved.
- Session clocks are time.monotonic() values, which mean nothing in a new process. They are
  saved as wall-clock times and turned back on load. A silence deadline that passed while
  the service was down fires at once, so the gate holds (fail closed). A call that was
  waiting for a decision comes back marked interrupted: the person must Continue.
- Firestore documents are capped at 1 MiB. The release bytes (artefact) go in their own
  document as base64. Bytes too large for one document are not saved; the load then has
  empty bytes, so the ship tool's re-hash cannot match and the gate cannot ship.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import threading
import time
from dataclasses import asdict, fields
from typing import Any, Callable

log = logging.getLogger("shipgate.state")

ENV = "SHIPGATE_STATE"
PREFIX_ENV = "SHIPGATE_STATE_PREFIX"
DATABASE_ENV = "SHIPGATE_STATE_DATABASE"
MEMORY = "memory"
FIRESTORE = "firestore"

# Firestore allows about 1 MiB per document. Keep each saved JSON string well under it.
MAX_DOC_CHARS = 900_000
MAX_ATTEMPTS = 5
# Seconds for one Firestore read or write on the append path, which runs under the store lock.
TIMEOUT_S = 5.0
# Audit events waiting for Firestore beyond this: new decisions are refused until the queue drains.
# A chosen limit, not a measured one.
MAX_EVENT_BACKLOG = 50
# A resync walks back at most this many slots, for at most this many seconds. Chosen limits.
MAX_RESYNC_WALK = 500
MAX_RESYNC_S = 10.0
# Session fields that hold time.monotonic() values.
MONOTONIC_FIELDS = ("deadline", "opened_at", "last_activity")

_lock = threading.RLock()
_client_factory: Callable[[], Any] | None = None
_status: dict = {"requested": MEMORY, "backend": MEMORY, "error": None}


def requested() -> str:
    raw = os.environ.get(ENV, "").strip().lower()
    return raw or MEMORY


def prefix() -> str:
    raw = os.environ.get(PREFIX_ENV, "").strip()
    return raw or "shipgate"


def database() -> str:
    return os.environ.get(DATABASE_ENV, "").strip() or "(default)"


def set_client_factory(factory: Callable[[], Any] | None) -> None:
    """Tests inject a fake Firestore client here. None restores the real google-cloud-firestore client."""
    global _client_factory
    with _lock:
        _client_factory = factory


def _default_client() -> Any:
    # Only reached when SHIPGATE_STATE=firestore. Import here so the default path never loads it.
    from google.cloud import firestore  # type: ignore[import-not-found]

    project = (os.environ.get("GOOGLE_CLOUD_PROJECT") or "").strip() or None
    return firestore.Client(project=project, database=database())


def _set_status(backend: str, error: str | None) -> None:
    with _lock:
        _status.update({"requested": requested(), "backend": backend, "error": error})


def status(persister: "FirestoreState | None" = None) -> dict:
    with _lock:
        body = {
            "state_backend": _status["backend"],
            "state_requested": _status["requested"],
            "state_persisted": _status["backend"] == FIRESTORE,
            "state_error": _status["error"],
        }
    if persister is not None:
        body.update(persister.counts())
    return body


def open_persister() -> "FirestoreState | None":
    """Build the Firestore writer when the flag asks for it. None means memory only."""
    wanted = requested()
    if wanted == MEMORY:
        _set_status(MEMORY, None)
        return None
    if wanted != FIRESTORE:
        reason = f"{ENV}={wanted} is not known; state is in memory only and will not survive a restart"
        log.error("%s", reason)
        _set_status(MEMORY, reason)
        return None
    try:
        factory = _client_factory or _default_client
        client = factory()
    except Exception as exc:
        reason = f"Firestore client could not start ({type(exc).__name__}); state is in memory only"
        log.error("%s: %s", reason, exc)
        _set_status(MEMORY, reason)
        return None
    return FirestoreState(client, prefix())


def mark_loaded(ok: bool, error: str | None = None) -> None:
    _set_status(FIRESTORE if ok else MEMORY, error)


# --- JSON with bytes ---------------------------------------------------------------------------------


def _default(value: Any) -> Any:
    if isinstance(value, (bytes, bytearray)):
        return {"__b64__": base64.b64encode(bytes(value)).decode("ascii")}
    if isinstance(value, (set, frozenset, tuple)):
        return list(value)
    return str(value)


def _hook(value: dict) -> Any:
    if len(value) == 1 and "__b64__" in value:
        return base64.b64decode(value["__b64__"])
    return value


def dumps(value: Any) -> str:
    return json.dumps(value, default=_default, sort_keys=True)


def loads(text: str) -> Any:
    return json.loads(text, object_hook=_hook)


def key_id(key: str) -> str:
    """A safe Firestore document id for any string key (no slashes, bounded length)."""
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


# --- session clocks ----------------------------------------------------------------------------------


def session_to_doc(session: Any) -> dict:
    body = asdict(session)
    mono, wall = time.monotonic(), time.time()
    for name in MONOTONIC_FIELDS:
        value = body.pop(name, None)
        body["wall_" + name] = None if value is None else wall - (mono - float(value))
    return body


def session_from_doc(body: dict, session_cls: type) -> Any:
    mono, wall = time.monotonic(), time.time()
    names = {item.name for item in fields(session_cls)}
    kwargs = {key: value for key, value in body.items() if key in names}
    for name in MONOTONIC_FIELDS:
        value = body.get("wall_" + name)
        if value is not None:
            kwargs[name] = mono - (wall - float(value))
        elif name == "deadline":
            kwargs[name] = None
    session = session_cls(**kwargs)
    # Fail closed: the phone and the Live call are gone. A call that waited for a decision needs the
    # person to come back and Continue. The silence rule still runs on the rebased deadline.
    if session.state == "awaiting_decision":
        session.interrupted = True
        session.resumed = {}
    return session


def gate_to_doc(gate: Any) -> dict:
    body = asdict(gate)
    body.pop("artefact", None)
    return body


def gate_from_doc(body: dict, artefact: bytes, gate_cls: type) -> Any:
    names = {item.name for item in fields(gate_cls)}
    kwargs = {key: value for key, value in body.items() if key in names}
    kwargs["artefact"] = artefact
    return gate_cls(**kwargs)


class AuditRefused(Exception):
    """The event cannot be audited, so the action that wrote it is refused (fail closed)."""


class ChainConflict(AuditRefused):
    """The audit slot is taken: another instance appended first, or this chain forked from the saved one."""


def _is_already_exists(exc: Exception) -> bool:
    # google.api_core.exceptions.AlreadyExists (a Conflict, HTTP 409), matched by name so the default
    # path never imports google.cloud.
    return any(cls.__name__ in ("AlreadyExists", "Conflict") for cls in type(exc).__mro__)


# --- the writer --------------------------------------------------------------------------------------


class FirestoreState:
    """Write-through copy of the store in Firestore. One background thread does every write."""

    def __init__(self, client: Any, prefix_name: str) -> None:
        self.client = client
        self.prefix = prefix_name
        self.store: Any = None
        self._cv = threading.Condition()
        self._dirty: dict[tuple[str, str], int] = {}
        self._payloads: dict[tuple[str, str], dict] = {}
        self._busy = False
        self._inflight_events = 0
        self._stopped = False
        self._artefact_sha: dict[str, str] = {}
        self.written = 0
        self.failed = 0
        self.dropped = 0
        self.last_error: str | None = None
        self._thread: threading.Thread | None = None

    def col(self, name: str) -> Any:
        return self.client.collection(f"{self.prefix}_{name}")

    # Queue ------------------------------------------------------------------------------------------

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="state-writer", daemon=True)
            self._thread.start()

    def mark(self, kind: str, key: str, payload: dict | None = None) -> None:
        with self._cv:
            if self._stopped:
                return
            item = (kind, str(key))
            self._dirty.setdefault(item, 0)
            if payload is not None:
                self._payloads[item] = payload
            self._cv.notify()

    def flush(self, timeout: float = 5.0) -> bool:
        """Wait until the queue is empty. Used by tests and at shutdown."""
        end = time.monotonic() + timeout
        with self._cv:
            while self._dirty or self._busy:
                left = end - time.monotonic()
                if left <= 0:
                    return False
                self._cv.wait(min(left, 0.05))
        return True

    def stop(self) -> None:
        with self._cv:
            self._stopped = True
            self._dirty.clear()
            self._payloads.clear()
            self._cv.notify_all()

    def _stop_wait(self, seconds: float) -> None:
        with self._cv:
            if not self._stopped:
                self._cv.wait_for(lambda: self._stopped, timeout=seconds)

    def event_backlog(self) -> int:
        """Audit events not yet saved (queued or being written)."""
        with self._cv:
            return self._inflight_events + sum(1 for item in self._dirty if item[0] == "event")

    def drop_pending_events(self) -> None:
        """Forget queued event writes. Used on a resync: they belong to a chain that was not saved."""
        with self._cv:
            for item in [item for item in self._dirty if item[0] == "event"]:
                self._dirty.pop(item, None)
                self._payloads.pop(item, None)

    def counts(self) -> dict:
        with self._cv:
            return {
                "state_pending": len(self._dirty),
                "state_written": self.written,
                "state_failed": self.failed,
                "state_dropped": self.dropped,
                "state_last_error": self.last_error,
                "state_event_backlog": self._inflight_events + sum(1 for item in self._dirty if item[0] == "event"),
            }

    def _run(self) -> None:
        while True:
            with self._cv:
                while not self._dirty and not self._stopped:
                    self._cv.wait()
                if self._stopped:
                    return
                batch = dict(self._dirty)
                payloads = {item: self._payloads.pop(item) for item in batch if item in self._payloads}
                self._dirty.clear()
                self._busy = True
                self._inflight_events = sum(1 for item in batch if item[0] == "event")
            retry = 0
            # Events first, in chain order, so a crash mid-batch leaves the shortest gap.
            for item in sorted(batch, key=lambda pair: (pair[0] != "event", pair)):
                try:
                    self._write(item, payloads.get(item))
                    with self._cv:
                        self.written += 1
                except ChainConflict as exc:
                    # Never overwrite a saved event. Retrying cannot help; the store resyncs on its next append.
                    log.error("audit event %s not saved: %s", item[1], exc)
                    with self._cv:
                        self.failed += 1
                        self.dropped += 1
                        self.last_error = "event conflict (chain forked)"
                    if self.store is not None:
                        self.store.chain_forked = True
                except Exception as exc:  # never raised into a request
                    attempts = batch[item] + 1
                    log.warning("state write failed for %s %s (try %s): %s", item[0], item[1], attempts, exc)
                    with self._cv:
                        self.failed += 1
                        self.last_error = f"{item[0]} write failed ({type(exc).__name__})"
                        # An audit event is never dropped: it is retried until it is saved or the chain resyncs.
                        if (attempts < MAX_ATTEMPTS or item[0] == "event") and not self._stopped:
                            self._dirty.setdefault(item, attempts)
                            if item in payloads:
                                self._payloads.setdefault(item, payloads[item])
                            retry = max(retry, attempts)
                        else:
                            self.dropped += 1
            with self._cv:
                self._busy = False
                self._inflight_events = 0
                self._cv.notify_all()
            if retry:
                self._stop_wait(min(30.0, 0.5 * 2 ** min(retry - 1, 6)))

    # Writes -----------------------------------------------------------------------------------------

    def _put(self, collection: str, doc_id: str, body: dict) -> None:
        self.col(collection).document(doc_id).set(body)

    def append_event(self, seq: int, payload: dict) -> None:
        """Compare-and-set on the chain: create slot seq, or raise ChainConflict if it is taken."""
        if len(payload["json"]) > MAX_DOC_CHARS:
            # A skipped slot would hold back every later event, so refuse the action instead.
            raise AuditRefused(f"event {seq} is too large to save ({len(payload['json'])} chars)")
        if seq > 0:
            # create() alone cannot see a fork that starts below this slot, so check the link too.
            before = self.read_event(seq - 1)
            if before is None:
                raise RuntimeError(f"audit slot {seq - 1} is not saved yet")  # transient: the writer retries
            if before.get("hash") != loads(payload["json"]).get("prev_hash"):
                raise ChainConflict(f"audit slot {seq - 1} holds a different event")
        try:
            self.col("events").document(f"{seq:012d}").create({"seq": seq, "json": payload["json"]}, retry=None, timeout=TIMEOUT_S)
        except Exception as exc:
            if _is_already_exists(exc):
                raise ChainConflict(f"audit slot {seq} is taken") from exc
            raise

    def read_event(self, seq: int) -> dict | None:
        snap = self.col("events").document(f"{seq:012d}").get(retry=None, timeout=TIMEOUT_S)
        return loads((snap.to_dict() or {})["json"]) if snap.exists else None

    def read_events_from(self, seq: int, limit: int = 200) -> list[dict]:
        """Saved events from slot seq on (after this instance's tip), in order, up to the first empty slot."""
        out: list[dict] = []
        while len(out) < limit:
            row = self.read_event(seq + len(out))
            if row is None:
                break
            out.append(row)
        return out

    def save_orphan(self, event: dict) -> None:
        """Keep a local event the shared chain never took, in full, keyed by its hash. Never overwrites."""
        try:
            self.col("events_orphaned").document(str(event.get("hash"))).create(
                {"json": dumps(event)}, retry=None, timeout=TIMEOUT_S
            )
        except Exception as exc:
            if not _is_already_exists(exc):
                raise

    def _write(self, item: tuple[str, str], payload: dict | None) -> None:
        kind, key = item
        if kind == "event":
            assert payload is not None
            self.append_event(int(payload["seq"]), payload)
            return
        if kind == "replay":
            assert payload is not None
            text = payload["json"]
            if len(text) > MAX_DOC_CHARS:
                log.error("%s %s is too large to save (%s chars); skipped", kind, key, len(text))
                return
            self._put(kind + "s", key, {"seq": payload["seq"], "json": text})
            return
        snap = self.store.snapshot_for_persist(kind, key) if self.store is not None else None
        if snap is None:
            return
        if kind == "gate":
            self._write_gate(key, snap)
        elif kind == "session":
            self._put("sessions", key, {"json": dumps(snap)})
        else:
            self._put(kind + "s", key_id(key), {"key": key, "json": dumps(snap)})

    def _write_gate(self, gate_id: str, snap: dict) -> None:
        artefact: bytes = snap.pop("artefact", b"") or b""
        sha = hashlib.sha256(artefact).hexdigest()
        if self._artefact_sha.get(gate_id) != sha:
            encoded = base64.b64encode(artefact).decode("ascii")
            if len(encoded) > MAX_DOC_CHARS:
                log.error("artefact for %s is %s bytes, too large to save; it will not ship after a restart", gate_id, len(artefact))
                body = {"skipped": True, "sha256": sha, "size": len(artefact)}
            else:
                body = {"skipped": False, "sha256": sha, "size": len(artefact), "b64": encoded}
            self._put("artefacts", gate_id, body)
            self._artefact_sha[gate_id] = sha
        text = dumps(snap["gate"])
        if len(text) > MAX_DOC_CHARS:
            log.error("gate %s is too large to save (%s chars); skipped", gate_id, len(text))
            return
        self._put("gates", gate_id, {"order": snap["order"], "json": text})

    # Load -------------------------------------------------------------------------------------------

    def read_all(self) -> dict:
        """Read every saved collection. Raises on any read error so the caller can stay memory-only."""
        out: dict = {}
        for name in ("gates", "artefacts", "sessions", "events", "replays", "campaigns", "one_shots", "fingerprints", "approvals", "laptops"):
            out[name] = [(doc.id, doc.to_dict() or {}) for doc in self.col(name).stream()]
        return out


# --- fake client for tests ---------------------------------------------------------------------------


class AlreadyExists(Exception):
    """Fake of google.api_core.exceptions.AlreadyExists."""


class _FakeSnapshot:
    def __init__(self, doc_id: str, data: dict | None) -> None:
        self.id = doc_id
        self._data = data
        self.exists = data is not None

    def to_dict(self) -> dict | None:
        return json.loads(json.dumps(self._data)) if self._data is not None else None


class _FakeDoc:
    def __init__(self, client: "FakeFirestore", collection: str, doc_id: str) -> None:
        self.client, self.collection, self.id = client, collection, doc_id

    def set(self, data: dict) -> None:
        self.client.check()
        with self.client.lock:
            self.client.data.setdefault(self.collection, {})[self.id] = json.loads(json.dumps(data))
            self.client.writes += 1

    def create(self, data: dict, **_kwargs) -> None:
        self.client.check()
        with self.client.lock:
            docs = self.client.data.setdefault(self.collection, {})
            if self.id in docs:
                raise AlreadyExists(f"{self.collection}/{self.id}")
            docs[self.id] = json.loads(json.dumps(data))
            self.client.writes += 1

    def get(self, **_kwargs) -> _FakeSnapshot:
        self.client.check()
        with self.client.lock:
            return _FakeSnapshot(self.id, self.client.data.get(self.collection, {}).get(self.id))


class _FakeCollection:
    def __init__(self, client: "FakeFirestore", name: str) -> None:
        self.client, self.name = client, name

    def document(self, doc_id: str) -> _FakeDoc:
        return _FakeDoc(self.client, self.name, doc_id)

    def stream(self):
        self.client.check()
        with self.client.lock:
            rows = list(self.client.data.get(self.name, {}).items())
        return iter(_FakeSnapshot(doc_id, body) for doc_id, body in sorted(rows))


class FakeFirestore:
    """In-memory stand-in for google.cloud.firestore.Client (collection, document, set, get, stream)."""

    def __init__(self) -> None:
        self.data: dict[str, dict[str, dict]] = {}
        self.lock = threading.Lock()
        self.fail: Exception | None = None
        self.writes = 0

    def check(self) -> None:
        if self.fail is not None:
            raise self.fail

    def collection(self, name: str) -> _FakeCollection:
        return _FakeCollection(self, name)
