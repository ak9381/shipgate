#!/usr/bin/env python3
"""Ask the pre-install gate before an install. Exit 0 only on allow.

Reads a JSON object from a path or stdin. Does not install anything.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from shipgate.preinstall import evaluate


def main() -> int:
    raw = Path(sys.argv[1]).read_text(encoding="utf-8") if len(sys.argv) > 1 else sys.stdin.read()
    if not raw.strip():
        print("fail closed: no package facts were supplied")
        return 1
    report = evaluate(json.loads(raw))
    print(json.dumps({"decision": report["decision"], "install": report["install"], "reasons": report["reasons"]}, indent=2))
    for item in report["checks"]:
        if item["decision"] != "allow":
            print(f"{item['id']} {item['decision']}: {item['reason']}")
    if report["decision"] != "allow":
        print("fail closed: install stays blocked until a spoken decision")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
