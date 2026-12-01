#!/usr/bin/env python3
"""Cloud Deploy verify container. stop or silence fails the canary. Fake decision by default."""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from shipgate.cloud_deploy import verify_canary


def main() -> int:
    decision = os.environ.get("SHIPGATE_CANARY_DECISION", "silence")
    code = verify_canary(decision)
    if code == 0:
        print("canary go")
    else:
        print("fail closed: canary stops so the rollout can roll back")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
