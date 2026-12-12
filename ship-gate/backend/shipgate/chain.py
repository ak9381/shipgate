"""Hash-chained audit log and artefact digests."""

from __future__ import annotations

import hashlib
import json
from typing import Any


GENESIS = "0" * 64


def canonical(payload: Any) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def event_hash(prev: str, gate_id: str, kind: str, payload: dict, ts: str) -> str:
    body = canonical(
        {"gate_id": gate_id, "kind": kind, "payload": payload, "prev": prev, "ts": ts}
    )
    return sha256_hex(body)


def verify_events(events: list[dict], start: str = GENESIS) -> dict:
    """Walk the chain. index is the first break. The walk goes on past a break (from the recorded hash)
    so it can say where every break is and that the events since the last one still verify. A break
    is never hidden: ok stays False."""
    prev = start
    breaks: list[dict] = []
    for index, event in enumerate(events):
        try:
            sealed = event_hash(event["prev_hash"], event["gate_id"], event["kind"], event["payload"], event["ts"]) == event["hash"]
        except Exception:
            sealed = False
        if not sealed or event.get("prev_hash") != prev:
            # "link": the event is intact but points at a different predecessor (a fork or a lost write).
            # "hash": the event's own body does not match its hash (edited or damaged).
            breaks.append({"index": index, "gate_id": event.get("gate_id"), "reason": "link" if sealed else "hash"})
        prev = event.get("hash")
    return {
        "ok": not breaks,
        "index": breaks[0]["index"] if breaks else None,
        "count": len(events),
        "break_count": len(breaks),
        "breaks": breaks[:20],
        # Every event from here to the end matches its own hash and links to the one before it.
        "verified_since": (breaks[-1]["index"] + (breaks[-1]["reason"] == "hash")) if breaks else 0,
    }


def flip_one_bit(data: bytes) -> bytes:
    if not data:
        return b"\x01"
    buf = bytearray(data)
    buf[0] ^= 0x01
    return bytes(buf)
