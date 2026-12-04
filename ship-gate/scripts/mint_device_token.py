#!/usr/bin/env python3
"""Pair a phone with one approver. Run by the owner where SHIPGATE_DEVICE_KEY is set (never commit the key).

    SHIPGATE_DEVICE_KEY=... python ship-gate/scripts/mint_device_token.py <github-handle> --base https://<service>.run.app

Prints a 6-digit pairing code (10 minutes, one use). Type it into "Pair this phone" on the Ship Gate phone
page or app. With --link it prints a pairing link instead, for a phone browser. The token stays in that
phone's storage and is sent on every voice call. The handle must match a CODEOWNERS entry of the repo being released, or the
gate refuses that person's go and widen. Treat the link like a password: anyone holding it speaks as that handle.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from shipgate.device_auth import mint, proof  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("handle", help="GitHub handle as it appears in CODEOWNERS, without the @")
    parser.add_argument("--base", required=True, help="the Ship Gate URL")
    parser.add_argument("--days", type=float, default=30)
    parser.add_argument("--link", action="store_true", help="print a pairing link instead of asking the server for a code")
    args = parser.parse_args()
    base = args.base.rstrip("/")
    if not args.link:
        ts = int(time.time())
        try:
            signed = proof(args.handle, ts)
        except ValueError as exc:
            print(f"fail closed: {exc}", file=sys.stderr)
            return 1
        req = urllib.request.Request(
            base + "/api/v1/devices/code",
            data=json.dumps({"principal": args.handle, "ts": ts, "proof": signed}).encode(),
            headers={"content-type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                body = json.loads(resp.read())
        except Exception as exc:  # noqa: BLE001 - print the reason and stop
            print(f"fail closed: {exc}", file=sys.stderr)
            return 1
        print(f"pairing code for {body['principal']}: {body['code']} (works once, {body['expires_in_s'] // 60} minutes)")
        return 0
    try:
        token = mint(args.handle, days=args.days)
    except ValueError as exc:
        print(f"fail closed: {exc}", file=sys.stderr)
        return 1
    print(f"{base}/phone#pair={token}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
