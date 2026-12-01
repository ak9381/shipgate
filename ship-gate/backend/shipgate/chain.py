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


def verify_events(events: list[dict]) -> dict:
    prev = GENESIS
    for index, event in enumerate(events):
        expect = event_hash(prev, event["gate_id"], event["kind"], event["payload"], event["ts"])
        if event.get("prev_hash") != prev or event.get("hash") != expect:
            return {"ok": False, "index": index, "count": len(events)}
        prev = event["hash"]
    return {"ok": True, "index": None, "count": len(events)}


def flip_one_bit(data: bytes) -> bytes:
    if not data:
        return b"\x01"
    buf = bytearray(data)
    buf[0] ^= 0x01
    return bytes(buf)
