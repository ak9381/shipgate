#!/usr/bin/env python3
"""N local pipeline runs with a scripted phone.

Cohort: local-scripted-fake. Not live Gemini. Not GitHub Actions. Loopback only.
human_turn_ms includes a fixed scripted delay, not a person.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from http_json import request_json
from scripted_phone import SCRIPTED_DELAY_S, drive

ROOT = Path(__file__).resolve().parents[1]
N = 10


def python_bin() -> str:
    venv = ROOT / "backend" / ".venv" / "bin" / "python"
    return str(venv if venv.exists() else Path(sys.executable))


def scripted_phone(api: str, before: set[str]) -> None:
    deadline = time.time() + 20
    gate = None
    while time.time() < deadline:
        _, body = request_json("GET", api + "/api/v1/gates")
        for item in body.get("gates") or []:
            if item["id"] not in before and item.get("status") == "awaiting":
                gate = item
                break
        if gate:
            break
        time.sleep(0.1)
    if gate is None:
        return
    drive(api, gate["id"], gate["session_id"], gate["artefact_sha256"], SCRIPTED_DELAY_S)


def one_run(api: str) -> int:
    _, listing = request_json("GET", api + "/api/v1/gates")
    before = {item["id"] for item in listing.get("gates") or []}
    proc = subprocess.Popen(
        [sys.executable, str(ROOT / "scripts" / "ci_pipeline.py"), "--api", api, "--wait-seconds", "25", "--commit-sha", "bench"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    scripted_phone(api, before)
    out, _ = proc.communicate(timeout=40)
    print(out.strip())
    return proc.returncode


def main() -> int:
    api = os.environ.get("SHIPGATE_API_URL", "").rstrip("/")
    proc = None
    if not api:
        api = "http://127.0.0.1:8771"
        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT / "backend")
        env["SHIPGATE_LLM"] = "fake"
        env["SHIPGATE_ADVISORY_MODE"] = "fixture"
        proc = subprocess.Popen(
            [python_bin(), "-m", "uvicorn", "shipgate.main:app", "--host", "127.0.0.1", "--port", "8771"],
            cwd=str(ROOT / "backend"),
            env=env,
        )
        for _ in range(50):
            try:
                status, _body = request_json("GET", api + "/healthz", timeout=1)
            except Exception:
                status = 0
            if status == 200:
                break
            time.sleep(0.1)
    print("Cohort: local-scripted-fake. Not live Gemini. Not GitHub Actions. Loopback only.")
    print(f"scripted delay, not a person: {SCRIPTED_DELAY_S} s")
    try:
        codes = [one_run(api) for _ in range(N)]
        _, report = request_json("GET", api + "/api/v1/metrics/latency")
        local = (report.get("cohorts") or {}).get("local-scripted-fake") or {}
        stages = local.get("stages") or {}
        release = (stages.get("release_commit_ms") or {}).get("p50")
        complete = int(local.get("complete_runs") or 0)
        passed = all(code == 0 for code in codes) and complete >= N and isinstance(release, (int, float)) and release > 0
        print(json_dumps(report))
        print("label:", local.get("provider_label"))
        print("live_gemini:", report.get("live_gemini"))
        print("note: not live Gemini Live latency")
        print("n:", local.get("n"))
        print("complete:", complete)
        print("result:", "pass" if passed else "fail")
        text = "\n".join(
            [
                "# Latency benchmark",
                "",
                "Cohort: local-scripted-fake. Not live Gemini. Not GitHub Actions. Loopback only.",
                "",
                f"Scripted delay, not a person: {SCRIPTED_DELAY_S} seconds. human_turn_ms in this cohort includes that delay.",
                "",
                "scan_ms includes npm test and npm pack, because t0 is the start of the build.",
                "",
                "This cohort has no Gemini Live session in it. Gemini Live turn latency is in /api/v1/latency/decisions.",
                "",
                "```",
                json_dumps(report),
                "```",
                "",
            ]
        )
        target = Path(os.environ["SHIPGATE_LATENCY_DOC"]) if os.environ.get("SHIPGATE_LATENCY_DOC") else ROOT / "docs" / "latency-benchmark.md"
        target.write_text(text, encoding="utf-8")
        return 0 if passed else 1
    finally:
        if proc is not None:
            proc.terminate()


def json_dumps(payload: dict) -> str:
    import json

    return json.dumps(payload, indent=2)


if __name__ == "__main__":
    raise SystemExit(main())
