#!/usr/bin/env python3
"""Pair a phone with one approver. Run by the owner where SHIPGATE_DEVICE_KEY is set (never commit the key).

    SHIPGATE_DEVICE_KEY=... python ship-gate/scripts/mint_device_token.py <github-handle> --base https://<service>.run.app

Prints a pairing link. Open it once on the approver's phone. The token stays in that phone's browser storage
and is sent on every voice call. The handle must match a CODEOWNERS entry of the repo being released, or the
gate refuses that person's go and widen. Treat the link like a password: anyone holding it speaks as that handle.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from shipgate.device_auth import mint  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("handle", help="GitHub handle as it appears in CODEOWNERS, without the @")
    parser.add_argument("--base", required=True, help="the Ship Gate URL")
    parser.add_argument("--days", type=float, default=30)
    args = parser.parse_args()
    try:
        token = mint(args.handle, days=args.days)
    except ValueError as exc:
        print(f"fail closed: {exc}", file=sys.stderr)
        return 1
    print(f"{args.base.rstrip('/')}/phone#pair={token}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
