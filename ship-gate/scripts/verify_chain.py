#!/usr/bin/env python3
"""Check the local hash chain. This does not call a Gemini Enterprise API."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from shipgate.chain import verify_events
from shipgate.store import audit_path


def verify_file(path: Path) -> dict:
    if not path.exists():
        return {"ok": True, "count": 0, "note": "no audit file"}
    events = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    report = verify_events(events)
    report["note"] = "Local hash chain. Not a Gemini Enterprise API call."
    return report


def main() -> int:
    report = verify_file(audit_path())
    print(json.dumps(report, sort_keys=True))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
