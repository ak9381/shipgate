#!/usr/bin/env python3
"""CI hook. Runs the same pre-install checks. Exit 0 only on allow. No network."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from shipgate.preinstall import evaluate


def main() -> int:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    raw = path.read_text(encoding="utf-8") if path else sys.stdin.read()
    if not raw.strip():
        print("fail closed: CI sent no package facts")
        return 1
    report = evaluate(json.loads(raw))
    print("decision", report["decision"])
    for reason in report["reasons"]:
        print("reason", reason)
    if report["decision"] != "allow":
        print("fail closed: CI did not get an allow")
        return 1
    print("allow")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
