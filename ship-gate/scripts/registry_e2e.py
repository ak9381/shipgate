#!/usr/bin/env python3
"""Real npm through a local gate's registry proxy, against a fake upstream. Run from ship-gate/backend:

    uv run python ../scripts/registry_e2e.py

The gate runs in this process (uvicorn in a thread) with the fake npm registry, the fake streamer and a fake OSV
from tests/registry_fakes.py, so no decision needs the internet. npm, the shipgate CLI and the phone (driven over
HTTP with the fake model) are real. Prints `ok    <check>` per check, or `FAIL  <check>` and exits 1.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "backend"
CLI = BACKEND.parent / "cli" / "shipgate.py"
PORT = int(os.environ.get("SHIPGATE_REGISTRY_E2E_PORT", "8743"))
API = f"http://127.0.0.1:{PORT}"
TEAM, KEY = "e2e", secrets.token_hex(24)  # a throwaway key for this run only; never printed
TMP = Path(tempfile.mkdtemp(prefix="shipgate-registry-e2e-"))

os.environ.update({
    "SHIPGATE_REGISTRY": "live",
    "SHIPGATE_TEAM_KEYS": json.dumps({TEAM: KEY}),
    "SHIPGATE_LLM": "fake",
    "SHIPGATE_ADVISORY_MODE": "fixture",
    "SHIPGATE_AUDIT_PATH": str(TMP / "audit.jsonl"),
})
sys.path.insert(0, str(BACKEND))

import httpx  # noqa: E402
import uvicorn  # noqa: E402

from shipgate.main import app  # noqa: E402
from shipgate.store import store  # noqa: E402
from tests import registry_fakes  # noqa: E402
from tests.test_registry_live import NATURAL  # noqa: E402

young_at = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
clean = registry_fakes.npm_package("demo-clean", "1.0.0")
young = registry_fakes.npm_package("demo-young", "1.0.0", published_at=young_at)
mal = registry_fakes.npm_package("demo-mal", "1.0.0")
tamper = registry_fakes.npm_package("demo-tamper", "1.0.0", tamper=True)
LOG = registry_fakes.install([clean, young, mal, tamper], osv={"demo-mal": [{"id": "MAL-2026-9", "summary": "Steals tokens"}]})

HOME, PROJECT = TMP / "home", TMP / "project"
NPM = shutil.which("npm") or ""
# A clean environment: the temp home, the local gate, the throwaway key, and no npm settings from the runner.
ENV = {k: v for k, v in os.environ.items() if not k.lower().startswith("npm_config_")}
ENV.update({"HOME": str(HOME), "USERPROFILE": str(HOME), "SHIPGATE_API_URL": API, "SHIPGATE_TEAM_ID": TEAM, "SHIPGATE_TEAM_KEY": KEY})
NPM_FLAGS = ["--cache", str(TMP / "cache"), "--prefer-online", "--no-audit", "--no-fund"]
# The fake reviewer wants the young version's own finding named, so this reason names it.
YOUNG_REASON = "We need demo-young for the build. It is a new package from an hour ago with no install script, and I accept that risk."
failed = False


def check(name: str, ok: bool, detail: str = "") -> None:
    global failed
    print(f"{'ok' if ok else 'FAIL':<5} {name}", flush=True)
    if not ok:
        failed = True
        if detail:
            print(re.sub(r"sgr1\.\S+", "<token>", detail[-3000:].replace(KEY, "<key>")), flush=True)


def npm_install(spec: str) -> tuple[int, str]:
    done = subprocess.run([NPM, "install", spec, *NPM_FLAGS], cwd=PROJECT, env=ENV, capture_output=True, text=True, timeout=300)
    return done.returncode, f"{done.stdout}\n{done.stderr}"


def cli(*argv: str, **kw) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, str(CLI), *argv], cwd=PROJECT, env=ENV, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, **kw)


def burst_gate(name: str, known: set[str], wait_s: float = 120):
    """The first new gate whose burst holds this package, or None."""
    deadline = time.time() + wait_s
    while time.time() < deadline:
        for gate in store.list_gates():
            members = (getattr(gate, "burst", None) or {}).get("members") or []
            if gate.id not in known and any(name in json.dumps(m) for m in members):
                return gate
        time.sleep(0.5)
    return None


def voice_allow(http: httpx.Client, gate, reason_text: str = NATURAL) -> tuple[bool, str]:
    """The phone: a spoken reason (the fake reviewer passes it), then allow bound to the burst identity."""
    say = lambda body: http.post(f"/api/v1/voice/{gate.session_id}/utterance", json=body).json()  # noqa: E731
    reason = say({"text": reason_text})
    if (reason.get("reviewer") or {}).get("verdict") != "pass":
        return False, json.dumps(reason)[:800]
    deadline = time.time() + 60
    while getattr(gate, "verdict_pending", False) and time.time() < deadline:
        time.sleep(0.2)  # an allow before the refreshed verdict lands is refused
    allow = say({"text": "allow", "artefact_sha256": gate.identity_sha256})
    return allow.get("accepted") is True, json.dumps(allow)[:800]


def main() -> int:
    if not NPM:
        check("npm is on PATH", False)
        return 1
    HOME.mkdir()
    PROJECT.mkdir()
    (HOME / ".npmrc").write_bytes(b"fund=false\n")
    (PROJECT / "package.json").write_text(json.dumps({"name": "registry-e2e", "version": "1.0.0", "private": True}))
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.1)
        if not server.started:
            check(f"gate started on 127.0.0.1:{PORT} (port in use?)", False)
            return 1
        with httpx.Client(base_url=API, timeout=120) as http:
            run_checks(http)
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        shutil.rmtree(TMP, ignore_errors=True)
    return 1 if failed else 0


def run_checks(http: httpx.Client) -> None:
    on = cli("registry", "on", "--yes")
    out = on.communicate(timeout=60)[0]
    if on.returncode != 0:
        check("registry on", False, out)
        return

    code, out = npm_install("demo-clean@1.0.0")
    check("1 bare install held", code != 0 and "held: answer on your phone" in out and LOG.streamed == [], out)
    gates = store.list_gates()
    gate = burst_gate("demo-clean", set(), wait_s=1)
    ok, detail = voice_allow(http, gate) if gate else (False, f"no burst gate; gates: {[g.id for g in gates]}")
    check("2 voiced allow accepted", ok, detail)

    before = len(store.list_gates())
    code, out = npm_install("demo-clean@1.0.0")
    served = (PROJECT / "node_modules" / "demo-clean" / "package.json").is_file()
    check("3 retry served from the ledger, no new gate", code == 0 and served and len(store.list_gates()) == before, out)

    known = {g.id for g in store.list_gates()}
    proc = cli("install", "demo-young@1.0.0", "--no-warm", "--wait", "120", "--npm", NPM, "--", *NPM_FLAGS)
    gate = burst_gate("demo-young", known)
    ok, detail = voice_allow(http, gate, YOUNG_REASON) if gate else (False, "the preflight opened no burst gate")
    try:
        out = proc.communicate(timeout=300)[0]
    except subprocess.TimeoutExpired:
        proc.kill()
        out = proc.communicate()[0]
    young_in = (PROJECT / "node_modules" / "demo-young" / "package.json").is_file()
    check("4 shipgate install preflight, one call, then npm", ok and proc.returncode == 0 and young_in, f"{detail}\n{out}")

    code, out = npm_install("demo-mal@1.0.0")
    mal_streamed = any("demo-mal" in url for url in LOG.streamed)
    mal_in = (PROJECT / "node_modules" / "demo-mal").exists()
    check("5 malicious package blocked", code != 0 and "malicious" in out and not mal_streamed and not mal_in, out)

    registry_fakes.approve(TEAM, tamper)
    code, out = npm_install("demo-tamper@1.0.0")
    check("6 tampered bytes not installed", code != 0 and not (PROJECT / "node_modules" / "demo-tamper").exists(), out)

    off = cli("registry", "off")
    out = off.communicate(timeout=60)[0]
    check("7 registry off restores .npmrc", off.returncode == 0 and (HOME / ".npmrc").read_bytes() == b"fund=false\n", out)


if __name__ == "__main__":
    sys.exit(main())
