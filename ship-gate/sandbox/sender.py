#!/usr/bin/env python3
"""Posts sandbox events and the final report to Ship Gate, HMAC signed. Stdlib only.

This is the only process that holds the HMAC key. It runs outside the sandbox, next to it:
the sandbox runner writes events.jsonl, this process tails it, batches (every second or 20
events), and POSTs each batch to /api/v1/gates/{id}/sandbox-events with the run id and seq.
When the runner writes its last event (run.end) it posts sandbox_report.json to
/api/v1/gates/{id}/sandbox-report.

The key comes on stdin (--key-stdin), never in argv. Start it with the key variable removed from
its environment so /proc/<pid>/environ does not hold it. On Linux it also marks itself
non-dumpable so other processes of the same user cannot read its memory or environ.
A failed post is retried with backoff. Nothing here waits on the sandbox or slows it down.

  printf '%s' "$KEY" | env -u KEY python3 sender.py --key-stdin --api URL --gate-id g_x \
      --events out/events.jsonl --report out/sandbox_report.json
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import platform
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BATCH = 20
EVERY = 1.0
MAX_TRIES = 5


def harden() -> None:
    if platform.system() != "Linux":
        return
    try:
        import ctypes

        libc = ctypes.CDLL(None, use_errno=True)
        libc.prctl(4, 0, 0, 0, 0)  # PR_SET_DUMPABLE = 4
    except Exception:  # noqa: BLE001 - non-dumpable is extra hardening; the sender still works without it
        pass


def sign(key: bytes, raw: bytes) -> str:
    return "sha256=" + hmac.new(key, raw, hashlib.sha256).hexdigest()


# The team id for a per-team key (SHIPGATE_TEAM_KEYS on the server). Empty for the single shared key.
TEAM = ""


def post(url: str, body: dict, key: bytes, timeout: float = 15) -> tuple[int, dict]:
    raw = json.dumps(body, separators=(",", ":")).encode()
    headers = {"content-type": "application/json", "user-agent": "shipgate-sandbox-sender"}
    if key:
        headers["x-shipgate-signature"] = sign(key, raw)
    if TEAM:
        headers["x-shipgate-team"] = TEAM
    req = urllib.request.Request(url, data=raw, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            text = response.read(65536).decode()
            return response.status, json.loads(text) if text else {}
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read(4096).decode() or "{}")
        except ValueError:
            return exc.code, {}
    except (urllib.error.URLError, OSError, ValueError):
        return 0, {}


def post_retry(url: str, body: dict, key: bytes, sleep=time.sleep) -> tuple[int, dict]:
    """Retry network errors, 429 and 5xx with backoff. A 4xx other than 429 is final."""
    delay = 0.5
    status, reply = 0, {}
    for _ in range(MAX_TRIES):
        status, reply = post(url, body, key)
        if status and status < 500 and status != 429:
            return status, reply
        sleep(delay)
        delay = min(delay * 2, 8)
    return status, reply


def read_new(path: Path, offset: int) -> tuple[list[dict], int]:
    try:
        with path.open("rb") as handle:
            handle.seek(offset)
            chunk = handle.read()
    except OSError:
        return [], offset
    end = chunk.rfind(b"\n")
    if end < 0:
        return [], offset
    rows = []
    for line in chunk[: end + 1].splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows, offset + end + 1


def run(args: argparse.Namespace, key: bytes) -> int:
    api = args.api.rstrip("/")
    events_url = f"{api}/api/v1/gates/{urllib.parse.quote(args.gate_id)}/sandbox-events"
    report_url = f"{api}/api/v1/gates/{urllib.parse.quote(args.gate_id)}/sandbox-report"
    path = Path(args.events)
    offset = 0
    pending: list[dict] = []
    last_send = time.monotonic()
    deadline = time.monotonic() + args.max_seconds
    ended = False
    posted = 0
    while time.monotonic() < deadline:
        rows, offset = read_new(path, offset)
        pending.extend(rows)
        ended = ended or any(row.get("type") == "run.end" for row in rows)
        due = pending and (len(pending) >= BATCH or time.monotonic() - last_send >= EVERY or ended)
        if due:
            batch, pending = pending[:BATCH], pending[BATCH:]
            status, reply = post_retry(events_url, {"run_id": batch[0].get("run_id", ""), "events": batch}, key)
            last_send = time.monotonic()
            if status == 200:
                posted += len(batch)
            else:
                print(f"sender: events batch refused (HTTP {status}) {reply.get('detail', '')}", flush=True)
            continue
        if ended and not pending:
            break
        time.sleep(0.2)
    print(f"sender: posted {posted} events", flush=True)
    if not ended:
        print("sender: the sandbox did not finish in time; the gate stays held", flush=True)
        return 1
    if not args.report:
        return 0
    try:
        report = json.loads(Path(args.report).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        print("sender: no readable sandbox_report.json; the gate stays held", flush=True)
        return 1
    status, reply = post_retry(report_url, report, key)
    print(f"sender: report HTTP {status} {json.dumps(reply)[:300]}", flush=True)
    return 0 if status == 200 else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--api", required=True)
    parser.add_argument("--gate-id", required=True)
    parser.add_argument("--events", required=True)
    parser.add_argument("--report", default="")
    parser.add_argument("--key-stdin", action="store_true")
    parser.add_argument("--max-seconds", type=float, default=1200)
    parser.add_argument("--team", default="", help="team id when the key is a per-team key")
    args = parser.parse_args(argv)
    harden()
    global TEAM
    TEAM = args.team.strip()
    key = sys.stdin.readline().strip().encode() if args.key_stdin else os.environ.pop("SHIPGATE_CI_HMAC_SECRET", "").encode()
    host = urllib.parse.urlparse(args.api).hostname
    if not key and host not in {"127.0.0.1", "localhost", "::1"}:
        print("sender: fail closed: no HMAC key for a non-loopback gate", flush=True)
        return 1
    if urllib.parse.urlparse(args.api).scheme != "https" and host not in {"127.0.0.1", "localhost", "::1"}:
        print("sender: fail closed: a deployed gate must be https", flush=True)
        return 1
    return run(args, key)


if __name__ == "__main__":
    sys.exit(main())
