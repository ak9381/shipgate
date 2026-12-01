#!/usr/bin/env python3
"""Run the same gate a GitHub Actions workflow would run, against a local API.

Live GitHub Actions are not executed. If the API is down, this exits non-zero
and does not pretend the gate passed.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from demo_files import artefact_bytes, ci_payload
from http_json import request_json

ROOT = Path(__file__).resolve().parents[1]


def python_bin() -> str:
    venv = ROOT / "backend" / ".venv" / "bin" / "python"
    return str(venv if venv.exists() else Path(sys.executable))


def wait_health(url: str) -> bool:
    for _ in range(50):
        try:
            status, body = request_json("GET", url + "/healthz", timeout=1)
        except Exception:
            status, body = 0, {}
        if status == 200 and body.get("ok"):
            return True
        time.sleep(0.1)
    return False


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--event", default="pull_request")
    parser.add_argument("--api", default=os.environ.get("SHIPGATE_API_URL", "http://127.0.0.1:8741"))
    parser.add_argument("--commit-sha", default=os.environ.get("GITHUB_SHA", "local"))
    parser.add_argument("--clean", action="store_true")
    parser.add_argument("--boot", action="store_true")
    args = parser.parse_args()
    api = args.api.rstrip("/")
    proc = None
    parsed = urllib.parse.urlparse(api)
    host = parsed.hostname or "127.0.0.1"
    if host not in {"127.0.0.1", "::1", "localhost"} and not os.environ.get("SHIPGATE_CI_HMAC_SECRET"):
        print("fail closed: non-loopback gate needs HMAC")
        return 1
    if args.boot:
        if host not in {"127.0.0.1", "::1", "localhost"}:
            print("fail closed: refusing to boot a non-loopback gate")
            return 1
        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT / "backend")
        env["SHIPGATE_LLM"] = "fake"
        proc = subprocess.Popen(
            [
                python_bin(),
                "-m",
                "uvicorn",
                "shipgate.main:app",
                "--host",
                host,
                "--port",
                str(parsed.port or 8741),
            ],
            cwd=str(ROOT / "backend"),
            env=env,
        )
    try:
        if not wait_health(api):
            print("fail closed: gate API unreachable")
            return 1
        payload = ci_payload(args.event, args.commit_sha, clean=args.clean)
        local_sha = hashlib.sha256(artefact_bytes(payload["files"], payload.get("commit_sha") or "")).hexdigest()
        status, body = request_json("POST", api + "/api/v1/ci/webhook", payload)
        if status != 200:
            print("fail closed: webhook refused", status)
            return 1
        print("provider_label:", body.get("provider_label"))
        print("live_gemini:", body.get("live_gemini"))
        print("gate_id:", body.get("id"))
        print("commit_sha:", payload.get("commit_sha"))
        print("artefact_sha256:", body.get("artefact_sha256"))
        print("local_artefact_sha256:", local_sha)
        print("status:", body.get("status"))
        print("decision:", body.get("decision"))
        if body.get("decision") == "allow" and body.get("artefact_sha256") == local_sha:
            print("hash-bound allow")
            return 0
        session = body.get("session") or {}
        if session.get("state") == "awaiting_decision" and body.get("artefact_sha256") == local_sha:
            print("phone asked; a spoken go is still required")
            print("fail closed: gate did not return a hash-bound allow")
            return 1
        print("fail closed: gate did not return a hash-bound allow")
        return 1
    finally:
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    raise SystemExit(main())
