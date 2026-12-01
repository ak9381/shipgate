#!/usr/bin/env python3
"""Hold an install until the phone allows it. A timeout blocks. Nothing is installed here."""

from __future__ import annotations

import time


def decide(gate: dict) -> str:
    reviewer = ((gate.get("review_record") or {}).get("reviewer") or {}).get("verdict")
    if gate.get("decision") == "allow" and reviewer == "pass":
        return "allow"
    if gate.get("decision") == "block" or gate.get("status") in {"blocked", "rejected"}:
        return "block"
    return "wait"


def wait_for_decision(fetch, timeout_s: float) -> int:
    deadline = time.time() + timeout_s
    while True:
        outcome = decide(fetch())
        if outcome == "allow":
            return 0
        if outcome == "block":
            return 3
        if time.time() >= deadline:
            return 3
        time.sleep(0.05)


def main(argv: list[str] | None = None) -> int:
    """Post a fixture package and wait. The package scripts are not executed."""
    import argparse
    import json
    import os
    import urllib.request

    parser = argparse.ArgumentParser()
    parser.add_argument("--fixture", required=True)
    parser.add_argument("--timeout", type=float, default=30)
    args = parser.parse_args(argv)
    api = os.environ.get("SHIPGATE_API_URL", "").rstrip("/")
    if not api:
        print("fail closed: SHIPGATE_API_URL is unset")
        return 1
    body = json.loads(open(args.fixture, encoding="utf-8").read())
    request = urllib.request.Request(
        api + "/api/v1/preinstall",
        data=json.dumps(body).encode(),
        headers={"content-type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        opened = json.loads(response.read().decode())
    gate_id = opened.get("gate_id")
    if not gate_id:
        print("fail closed: no gate")
        return 1

    def fetch() -> dict:
        with urllib.request.urlopen(api + f"/api/v1/gates/{gate_id}", timeout=10) as response:
            return json.loads(response.read().decode())

    code = wait_for_decision(fetch, args.timeout)
    if code != 0:
        print("fail closed: phone did not allow")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
