#!/usr/bin/env python3
"""Write p50/p95 only from a file of real device marks. Missing file means not measured."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from shipgate.device_latency import percentiles


def write_report(source: Path, target: Path) -> dict:
    rows = []
    if source.exists():
        for line in source.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
    report = percentiles(rows)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> int:
    source = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "docs" / "device-latency.jsonl"
    target = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / "docs" / "device-latency-results.json"
    report = write_report(source, target)
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
