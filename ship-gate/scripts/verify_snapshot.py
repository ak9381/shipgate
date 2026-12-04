#!/usr/bin/env python3
"""Re-verify a recorded evidence snapshot's hash chain offline. Stdlib only, no network.

    python ship-gate/scripts/verify_snapshot.py ship-gate/evidence/snapshot-2026-12-06.json
    python ship-gate/scripts/verify_snapshot.py ship-gate/evidence/snapshot-2026-12-06.chain.jsonl

Each event's hash is sha256 of the canonical JSON of {gate_id, kind, payload, prev, ts}, and each prev_hash
must equal the hash before it, starting from 64 zeros. This is the same rule as backend/shipgate/chain.py.
Exit 0 when the chain re-walks clean, 1 when any event was changed, dropped or reordered.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

GENESIS = "0" * 64


def event_hash(prev: str, gate_id: str, kind: str, payload: dict, ts: str) -> str:
    body = {"gate_id": gate_id, "kind": kind, "payload": payload, "prev": prev, "ts": ts}
    raw = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def verify_chain(events: list[dict]) -> dict:
    prev = GENESIS
    for index, event in enumerate(events):
        try:
            expect = event_hash(prev, event["gate_id"], event["kind"], event["payload"], event["ts"])
        except (KeyError, TypeError):
            return {"ok": False, "index": index, "count": len(events)}
        if event.get("prev_hash") != prev or event.get("hash") != expect:
            return {"ok": False, "index": index, "count": len(events)}
        prev = event["hash"]
    return {"ok": True, "index": None, "count": len(events)}


def chain_file_for(path: Path) -> Path:
    """A snapshot JSON names its chain file; a .jsonl path is the chain itself."""
    if path.suffix == ".jsonl":
        return path
    body = json.loads(path.read_text(encoding="utf-8"))
    name = ((body.get("chain") or {}) if isinstance(body, dict) else {}).get("file")
    if not isinstance(name, str) or not name:
        raise ValueError("snapshot names no chain file")
    return path.parent / Path(name).name


def verify_path(path: Path) -> dict:
    chain = chain_file_for(Path(path))
    events = [json.loads(line) for line in chain.read_text(encoding="utf-8").splitlines() if line.strip()]
    return verify_chain(events)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("usage: verify_snapshot.py <snapshot-YYYY-MM-DD.json | .chain.jsonl>", file=sys.stderr)
        return 2
    try:
        report = verify_path(Path(args[0]))
    except (OSError, ValueError) as exc:
        report = {"ok": False, "index": None, "count": 0, "error": str(exc)}
    print(json.dumps(report, sort_keys=True))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
