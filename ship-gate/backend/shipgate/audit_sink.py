"""Cloud Logging audit sink for the hash chain. Off by default.

SHIPGATE_AUDIT_SINK=cloud-logging writes each audit chain event as one structured
Cloud Logging entry (log name shipgate-audit). Any other value writes nothing.

Rules:
- The sink never blocks or allows a gate. Writes run on one background worker and
  every failure is recorded as status, never raised into the gate path.
- "integrated" is true for a gate only after every one of its chain events was
  written without error. The insertId of each entry is the event hash, set by
  Ship Gate on the write; the client returns nothing, so a write that returned
  without error is the evidence. Anything else stays "integrated: false".
- This is a Cloud Logging audit sink. It is not a Gemini Enterprise governance
  integration. The Live API sits under Gemini Enterprise Agent Platform.
"""

from __future__ import annotations

import logging
import os
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, Callable

log = logging.getLogger("shipgate.audit_sink")

ENV = "SHIPGATE_AUDIT_SINK"
CLOUD_LOGGING = "cloud-logging"
LOG_NAME = "shipgate-audit"
LABEL = "Cloud Logging audit sink"
PLATFORM_NOTE = (
    "Cloud Logging audit sink, not a Gemini Enterprise governance integration. "
    "The Gemini Live API sits under Gemini Enterprise Agent Platform."
)

_lock = threading.RLock()
_by_gate: dict[str, dict] = {}
_written_hashes: dict[str, str] = {}
_last_error: str | None = None
_futures: list[Future] = []
_executor: ThreadPoolExecutor | None = None
_client: Any = None
_client_factory: Callable[[], Any] | None = None


def mode() -> str:
    raw = os.environ.get(ENV, "").strip().lower()
    if raw == CLOUD_LOGGING:
        return CLOUD_LOGGING
    if raw in {"", "off", "local", "none"}:
        return "off"
    return "unknown"


def project() -> str:
    return (os.environ.get("SHIPGATE_GCP_PROJECT") or os.environ.get("GOOGLE_CLOUD_PROJECT") or "").strip()


def set_client_factory(factory: Callable[[], Any] | None) -> None:
    """Tests inject a fake Logger here. None restores the real google-cloud-logging client."""
    global _client_factory, _client
    with _lock:
        _client_factory = factory
        _client = None


def reset() -> None:
    global _last_error, _futures
    flush()
    with _lock:
        _by_gate.clear()
        _written_hashes.clear()
        _last_error = None
        _futures = []


def _default_logger() -> Any:
    # Only reached when SHIPGATE_AUDIT_SINK=cloud-logging. Import here so the default path never loads it.
    from google.cloud import logging as cloud_logging  # type: ignore[import-not-found]

    client = cloud_logging.Client(project=project() or None)
    return client.logger(LOG_NAME)


def _logger() -> Any:
    global _client
    with _lock:
        if _client is None:
            factory = _client_factory or _default_logger
            _client = factory()
        return _client


def _row(gate_id: str) -> dict:
    return _by_gate.setdefault(gate_id, {"written": [], "failed": 0, "pending": 0, "last_error": None})


def entry_payload(event: dict, provider_label: str) -> dict:
    payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
    actor = payload.get("speaker") or payload.get("actor") or payload.get("principal") or "system"
    body = {
        "gate_id": event.get("gate_id"),
        "kind": event.get("kind"),
        "hash": event.get("hash"),
        "prev_hash": event.get("prev_hash"),
        "actor": str(actor),
        "provider_label": provider_label,
        "time": event.get("ts"),
        "label": LABEL,
    }
    if payload.get("artefact_sha256"):
        body["artefact_sha256"] = payload.get("artefact_sha256")
    return body


def _write(event: dict, provider_label: str) -> None:
    global _last_error
    gate_id = str(event.get("gate_id") or "")
    insert_id = str(event.get("hash") or "")
    try:
        logger = _logger()
        logger.log_struct(
            entry_payload(event, provider_label),
            insert_id=insert_id,
            severity="NOTICE",
            labels={"gate_id": gate_id, "kind": str(event.get("kind") or "")},
        )
    except Exception as exc:  # never raised into the gate path
        reason = f"write failed ({type(exc).__name__})"
        with _lock:
            row = _row(gate_id)
            row["pending"] = max(0, row["pending"] - 1)
            row["failed"] += 1
            row["last_error"] = reason
            _last_error = reason
        log.warning("audit sink %s for gate %s", reason, gate_id)
        return
    with _lock:
        row = _row(gate_id)
        row["pending"] = max(0, row["pending"] - 1)
        row["written"].append(insert_id)
        _written_hashes[insert_id] = gate_id


def _pool() -> ThreadPoolExecutor:
    global _executor
    with _lock:
        if _executor is None:
            _executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="audit-sink")
        return _executor


def emit_event(event: dict) -> bool:
    """Queue one chain event for Cloud Logging. Returns True when queued. Never raises."""
    global _last_error
    try:
        current = mode()
        if current == "off":
            return False
        if current == "unknown":
            with _lock:
                _last_error = f"{ENV} has an unknown value; nothing written"
            return False
        provider_label = ""
        try:
            from shipgate.store import store

            gate = store.get_gate(str(event.get("gate_id") or ""))
            provider_label = str(getattr(gate, "provider_label", "") or "") if gate is not None else ""
        except Exception:
            provider_label = ""
        with _lock:
            _row(str(event.get("gate_id") or ""))["pending"] += 1
            _futures.append(_pool().submit(_write, dict(event), provider_label))
        return True
    except Exception as exc:
        with _lock:
            _last_error = f"queue failed ({type(exc).__name__})"
        log.warning("audit sink queue failed: %s", type(exc).__name__)
        return False


def flush(timeout: float = 10.0) -> None:
    """Wait for queued writes. Used by tests and by the verify route."""
    with _lock:
        pending = list(_futures)
    for future in pending:
        try:
            future.result(timeout=timeout)
        except Exception:  # noqa: BLE001 - flush is best effort; the write's own status is already recorded
            pass
    with _lock:
        _futures[:] = [item for item in _futures if not item.done()]


def log_name() -> str | None:
    return f"projects/{project()}/logs/{LOG_NAME}" if project() else None


def status() -> dict:
    with _lock:
        written = sum(len(row["written"]) for row in _by_gate.values())
        failed = sum(row["failed"] for row in _by_gate.values())
        return {
            "sink": mode(),
            "label": LABEL,
            "log_name": log_name() if mode() == CLOUD_LOGGING else None,
            "written": written,
            "failed": failed,
            "last_error": _last_error,
            "note": PLATFORM_NOTE,
            "gemini_enterprise_api": False,
        }


def gate_status(gate_id: str, event_hashes: list[str]) -> dict:
    """integrated is true only when every chain event of this gate was written without error."""
    with _lock:
        row = _by_gate.get(gate_id) or {"written": [], "failed": 0, "pending": 0, "last_error": None}
        written = list(row["written"])
    expected = [item for item in event_hashes if item]
    done = set(written)
    integrated = (
        mode() == CLOUD_LOGGING
        and bool(expected)
        and all(item in done for item in expected)
        and row["failed"] == 0
    )
    return {
        "sink": mode(),
        "label": LABEL,
        "integrated": integrated,
        "insert_ids": [item for item in expected if item in done],
        "events": len(expected),
        "written": len(written),
        "failed": row["failed"],
        "pending": row["pending"],
        "last_error": row["last_error"],
        "log_name": log_name() if integrated else None,
        "note": PLATFORM_NOTE,
        "gemini_enterprise_api": False,
    }


def event_status(event: dict) -> dict:
    digest = str(event.get("hash") or "")
    with _lock:
        written = digest in _written_hashes
    return {"label": LABEL, "integrated": written, "insertId": digest if written else None}


def export_note() -> str:
    if mode() == CLOUD_LOGGING:
        return (
            "Local export in Cloud Audit Logs field shape. x_shipgate_sink on each line says whether the "
            "Cloud Logging audit sink wrote it. Not Gemini Enterprise."
        )
    return "Local export in Cloud Audit Logs field shape. Not written to Cloud Logging. Not Gemini Enterprise."


def verify_gate(gate_id: str) -> dict:
    """Re-walk the whole hash chain and report ok or broken for this gate. Read only."""
    from shipgate.chain import verify_events
    from shipgate.store import store

    report = store.chain_report()
    with store._lock:
        events = list(store.events)
    walk = verify_events(events)
    broken_at = walk["index"]
    broken_gate = events[broken_at].get("gate_id") if broken_at is not None else None
    gate_at = [index for index, event in enumerate(events) if event.get("gate_id") == gate_id]
    ok = broken_at is None and report.get("ok") is not False
    since = walk["verified_since"]
    if broken_at is None:
        since_note = None
    elif since >= len(events):
        since_note = f"Broken at event {broken_at}. The last event does not match its hash."
    elif walk["breaks"] and walk["breaks"][-1]["reason"] == "link" and walk["breaks"][-1]["index"] == since:
        since_note = (
            f"Broken at event {broken_at} ({walk['break_count']} break(s)). Event {since} matches its hash but points "
            f"at a predecessor that is not in the chain. Events {since} to {len(events) - 1} each match their hash, "
            "and each one after it links to the one before. The break stays on record."
        )
    else:
        since_note = (
            f"Broken at event {broken_at} ({walk['break_count']} break(s)). Events {since} to {len(events) - 1} "
            "each match their hash and link to the one before. The break stays on record."
        )
    return {
        "gate_id": gate_id,
        "result": "ok" if ok else "broken",
        "ok": ok,
        "chain_count": len(events),
        "gate_events": len(gate_at),
        "broken_at": broken_at,
        "broken_gate_id": broken_gate,
        "note": report.get("note") if not ok else "Hash chain re-walked from genesis.",
        "read_only": True,
        # Added fields. A break is never hidden: result stays "broken" while any break is on record.
        "break_count": walk["break_count"],
        "breaks": walk["breaks"],
        "verified_since": since,
        "verified_since_note": since_note,
        "gate_in_verified_span": bool(gate_at) and gate_at[0] >= since,
    }
