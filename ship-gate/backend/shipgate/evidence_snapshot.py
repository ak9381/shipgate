"""The dated evidence snapshot bundled with the image.

State lives in memory, so a restart resets the live numbers. ship-gate/scripts/export_evidence.py writes
ship-gate/evidence/snapshot-<YYYY-MM-DD>.json from a recorded run. This module loads the newest one at startup
and re-walks its hash chain file. A missing or unreadable newest file means no snapshot: the console then says
"not measured", never a guessed number.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from shipgate.chain import verify_events

SCHEMA = "shipgate.evidence.snapshot/1"
NAME_RE = re.compile(r"^snapshot-(\d{4}-\d{2}-\d{2})\.json$")
_UNSET = object()
_cache: object = _UNSET


def evidence_dir() -> Path:
    override = os.environ.get("SHIPGATE_EVIDENCE_DIR")
    return Path(override) if override else Path(__file__).resolve().parents[2] / "evidence"


def _newest(directory: Path) -> Path | None:
    try:
        names = [entry.name for entry in directory.iterdir() if entry.is_file() and NAME_RE.match(entry.name)]
    except OSError:
        return None
    return directory / max(names) if names else None


def _chain_report(directory: Path, name: str) -> dict:
    if not NAME_RE.match(name.replace(".chain.jsonl", ".json")) or "/" in name or "\\" in name:
        return {"ok": False, "index": None, "count": 0, "file": name, "note": "chain file name not accepted"}
    try:
        lines = (directory / name).read_text(encoding="utf-8").splitlines()
        events = [json.loads(line) for line in lines if line.strip()]
        report = verify_events(events)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {"ok": False, "index": None, "count": 0, "file": name, "note": "chain file missing or unreadable"}
    report["file"] = name
    return report


def load_snapshot(directory: Path | None = None) -> dict | None:
    """The newest snapshot-<date>.json as a dict, or None. Fails closed: a bad newest file is not skipped."""
    directory = evidence_dir() if directory is None else Path(directory)
    path = _newest(directory)
    if path is None:
        return None
    try:
        body = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(body, dict) or body.get("schema") != SCHEMA or not isinstance(body.get("captured_at"), str):
        return None
    body["served_from"] = path.name
    body["label"] = "Recorded snapshot"
    chain = body.get("chain") if isinstance(body.get("chain"), dict) else None
    if chain and isinstance(chain.get("file"), str):
        body["chain_offline"] = _chain_report(directory, chain["file"])
    else:
        body["chain_offline"] = {"ok": False, "index": None, "count": 0, "file": None, "note": "no chain file in this snapshot"}
    return body


def reload() -> dict | None:
    global _cache
    _cache = load_snapshot()
    return _cache  # type: ignore[return-value]


def current() -> dict | None:
    if _cache is _UNSET:
        return reload()
    return _cache  # type: ignore[return-value]
