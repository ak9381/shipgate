#!/usr/bin/env python3
"""Local pipeline, not GitHub Actions.

Builds demo-service with npm, posts the pack bytes to the gate, and releases
only when the gate's hash matches. It never calls the ship tool.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from http_json import request_json

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "demo-service"
RELEASE = ROOT / "demo-service-release"


def is_loopback(url: str) -> bool:
    host = urllib.parse.urlparse(url).hostname
    return host in {"127.0.0.1", "::1", "localhost"}


def python_bin() -> str:
    venv = ROOT / "backend" / ".venv" / "bin" / "python"
    return str(venv if venv.exists() else Path(sys.executable))


def signature(secret: str, raw: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()


def build_pack(clean: bool) -> tuple[bytes, int] | None:
    t0 = time.time_ns()
    work = Path(tempfile.mkdtemp(prefix="shipgate-pack-"))
    pkg = work / "pkg"
    shutil.copytree(DEMO, pkg, ignore=shutil.ignore_patterns("node_modules"))
    if clean:
        for rel in ("Dockerfile", "jdk-image-manifest.json", "transactions/route.json"):
            target = pkg / rel
            if target.exists():
                target.unlink()
    tested = subprocess.run(["npm", "test"], cwd=pkg, capture_output=True, text=True)
    if tested.returncode != 0:
        print("fail closed: build failed")
        print(tested.stdout)
        print(tested.stderr)
        return None
    dest = work / "out"
    dest.mkdir()
    packed = subprocess.run(
        ["npm", "pack", "--pack-destination", str(dest)],
        cwd=pkg,
        capture_output=True,
        text=True,
    )
    if packed.returncode != 0:
        print("fail closed: build failed")
        print(packed.stdout)
        print(packed.stderr)
        return None
    name = packed.stdout.strip().splitlines()[-1].strip()
    return (dest / name).read_bytes(), t0


def post_gate(api: str, payload: dict, secret: str | None) -> tuple[int, dict]:
    raw = json.dumps(payload).encode()
    headers = {}
    if secret:
        headers["X-Shipgate-Signature"] = signature(secret, raw)
    import urllib.request
    import urllib.error

    req = urllib.request.Request(
        api.rstrip("/") + "/api/v1/ci/webhook",
        data=raw,
        headers={"content-type": "application/json", **headers},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            return response.status, json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        body = exc.read().decode()
        try:
            parsed = json.loads(body) if body else {}
        except json.JSONDecodeError:
            parsed = {"raw": body}
        return exc.code, parsed


TERMINAL = {"paused", "stopped", "held", "rejected", "blocked", "rolled_back"}


def release_decision(gate: dict, artefact_sha: str) -> str:
    """ready, terminal, mismatch, or wait.

    A model allow is not a release. The spoken go and the ship-tool event
    both have to be on this gate, after it opened. An older go does not count.
    """
    if gate.get("artefact_sha256") != artefact_sha:
        return "mismatch"
    opened = None
    go_at = None
    ship_at = None
    pause_at = None
    stop_at = None
    for event in gate.get("audit_events") or []:
        kind = event.get("kind")
        ts = event.get("ts") or ""
        payload = event.get("payload") or {}
        if kind == "gate.opened" and opened is None:
            opened = ts
            continue
        if opened is None or ts < opened:
            continue
        if kind == "console.pause":
            pause_at = ts
        if kind == "console.stop":
            stop_at = ts
        if (
            kind == "voice.decision"
            and payload.get("intent") == "go"
            and payload.get("accepted") is True
            and payload.get("artefact_sha256") == artefact_sha
        ):
            go_at = ts
        if kind == "tool.go" and payload.get("artefact_sha256") == artefact_sha:
            ship_at = ts
    if pause_at or stop_at:
        if stop_at and (not pause_at or stop_at >= pause_at):
            return "stopped"
        return "paused"
    if gate.get("status") in TERMINAL:
        return "terminal"
    if gate.get("status") == "rolling_out" and opened and go_at and ship_at and opened <= go_at <= ship_at:
        return "ready"
    return "wait"


def _spoken_go(gate: dict, artefact_sha: str) -> bool:
    opened = None
    go_at = None
    for event in gate.get("audit_events") or []:
        ts = event.get("ts") or ""
        payload = event.get("payload") or {}
        if event.get("kind") == "gate.opened" and opened is None:
            opened = ts
            continue
        if opened is None or ts < opened:
            continue
        if (
            event.get("kind") == "voice.decision"
            and payload.get("intent") == "go"
            and payload.get("accepted") is True
            and payload.get("artefact_sha256") == artefact_sha
        ):
            go_at = ts
    return bool(opened and go_at and opened <= go_at)


def wait_for_release(api: str, gate_id: str, artefact_sha: str, seconds: float) -> dict | None:
    deadline = time.time() + seconds
    told = False
    while time.time() < deadline:
        status, gate = request_json("GET", api.rstrip("/") + f"/api/v1/gates/{gate_id}")
        if status != 200:
            print("poll", status)
            time.sleep(0.2)
            continue
        kind = release_decision(gate, artefact_sha)
        if kind == "mismatch":
            print("fail closed: server hash differs")
            return None
        if kind in {"paused", "stopped", "terminal"}:
            print("fail closed:", kind if kind != "terminal" else gate.get("status"))
            return None
        if kind == "ready":
            return gate
        if gate.get("decision") == "allow" and not told:
            print("model allowed this artefact. The local release still waits for a spoken go.")
            told = True
        time.sleep(0.2)
    print("fail closed: timed out waiting for the phone")
    return None


def release(blob: bytes, expected: str, gate: dict, commit_sha: str, tamper: bool, go_source: str | None = None) -> int:
    data = bytearray(blob)
    if tamper:
        data[-1] ^= 0x01
    local = hashlib.sha256(data).hexdigest()
    if local != expected or local != gate.get("artefact_sha256"):
        print("fail closed: artefact hash changed before release")
        print("local pipeline, not GitHub Actions")
        return 1
    RELEASE.mkdir(parents=True, exist_ok=True)
    target = RELEASE / "artefact.tgz"
    target.write_bytes(data)
    (RELEASE / "release.json").write_text(
        json.dumps(
            {
                "commit_sha": commit_sha,
                "artefact_sha256": local,
                "gate_id": gate.get("id"),
                "channel": "local, not GitHub, not npm publish",
                **({"go_source": go_source} if go_source else {}),
            },
            indent=2,
        )
    )
    print("local pipeline, not GitHub Actions")
    print("released", local)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--api", default=os.environ.get("SHIPGATE_API_URL", "http://127.0.0.1:8741"))
    parser.add_argument("--boot", action="store_true")
    parser.add_argument("--clean", action="store_true")
    parser.add_argument("--wait-seconds", type=float, default=120)
    parser.add_argument("--tamper-before-release", action="store_true")
    parser.add_argument("--pause-during-wait", action="store_true")
    parser.add_argument("--stop-during-wait", action="store_true")
    parser.add_argument("--stop-after-go", action="store_true")
    parser.add_argument("--pause-after-go", action="store_true")
    parser.add_argument("--no-harness", action="store_true")
    parser.add_argument("--commit-sha", default="local")
    args = parser.parse_args()
    api = args.api.rstrip("/")
    if not is_loopback(api) and not os.environ.get("SHIPGATE_CI_HMAC_SECRET"):
        print("fail closed: non-loopback gate needs HMAC")
        return 1
    proc = None
    if args.boot:
        parsed = urllib.parse.urlparse(api)
        host = parsed.hostname or "127.0.0.1"
        port = str(parsed.port or 8741)
        if host not in {"127.0.0.1", "::1", "localhost"}:
            print("fail closed: refusing to boot a non-loopback gate")
            return 1
        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT / "backend")
        env["SHIPGATE_LLM"] = "fake"
        env["SHIPGATE_ADVISORY_MODE"] = "fixture"
        proc = subprocess.Popen(
            [python_bin(), "-m", "uvicorn", "shipgate.main:app", "--host", host, "--port", port],
            cwd=str(ROOT / "backend"),
            env=env,
        )
    phone = None
    try:
        for _ in range(50):
            try:
                status, body = request_json("GET", api + "/healthz", timeout=1)
            except Exception:
                status, body = 0, {}
            if status == 200 and body.get("ok"):
                break
            time.sleep(0.1)
        else:
            print("fail closed: gate API unreachable")
            return 1
        built = build_pack(args.clean)
        if built is None:
            return 1
        blob, t0 = built
        local = hashlib.sha256(blob).hexdigest()
        code, gate = post_gate(
            api,
            {
                "event": "pull_request",
                "repo": "demo-payments",
                "commit_sha": args.commit_sha,
                "artefact_b64": base64.b64encode(blob).decode(),
                "t0_ci_trigger_ns": t0,
            },
            os.environ.get("SHIPGATE_CI_HMAC_SECRET"),
        )
        print("local pipeline, not GitHub Actions")
        print("status", code, "decision", gate.get("decision"), "gate", gate.get("artefact_sha256"))
        if code != 200 or gate.get("artefact_sha256") != local:
            print("fail closed: server hash differs")
            return 1
        go_source = None
        if args.pause_after_go or args.stop_after_go:
            desk = "pause" if args.pause_after_go else "stop"
            print("scripted harness, not a phone")
            phone = subprocess.Popen(
                [
                    python_bin(),
                    str(ROOT / "scripts" / "scripted_phone.py"),
                    "--api",
                    api,
                    "--gate",
                    gate["id"],
                    "--session",
                    gate.get("session_id") or "",
                    "--sha",
                    local,
                    "--ship-after-pause" if args.pause_after_go else "--ship-after-stop",
                ]
            )
            spoke = False
            speak_deadline = time.time() + args.wait_seconds
            while time.time() < speak_deadline:
                status, viewed = request_json("GET", api + f"/api/v1/gates/{gate['id']}")
                if status != 200:
                    print("poll", status)
                elif release_decision(viewed, local) == "wait" and _spoken_go(viewed, local):
                    spoke = True
                    break
                time.sleep(0.2)
            if not spoke:
                print("fail closed: timed out waiting for the phone")
                return 1
            desk_status, _desk_body = request_json("POST", api + f"/api/v1/gates/{gate['id']}/{desk}")
            if desk_status != 200:
                print("poll", desk_status)
                return 1
            hole_deadline = time.time() + args.wait_seconds
            while time.time() < hole_deadline:
                status, viewed = request_json("GET", api + f"/api/v1/gates/{gate['id']}")
                if status != 200:
                    print("poll", status)
                    time.sleep(0.2)
                    continue
                kind = release_decision(viewed, local)
                if viewed.get("status") == "rolling_out" and kind == ("paused" if desk == "pause" else "stopped"):
                    print("fail closed:", kind)
                    return 1
                time.sleep(0.2)
            print("fail closed: timed out waiting for the phone")
            return 1
        if args.pause_during_wait:
            pause_status, _pause_body = request_json("POST", api + f"/api/v1/gates/{gate['id']}/pause")
            if pause_status != 200:
                print("poll", pause_status)
        elif args.stop_during_wait:
            stop_status, _stop_body = request_json("POST", api + f"/api/v1/gates/{gate['id']}/stop")
            if stop_status != 200:
                print("poll", stop_status)
        elif args.clean and not args.no_harness:
            print("scripted harness, not a phone")
            go_source = "scripted harness, not a phone"
            phone = subprocess.Popen(
                [
                    python_bin(),
                    str(ROOT / "scripts" / "scripted_phone.py"),
                    "--api",
                    api,
                    "--gate",
                    gate["id"],
                    "--session",
                    gate.get("session_id") or "",
                    "--sha",
                    local,
                ]
            )
        ready = wait_for_release(api, gate["id"], local, args.wait_seconds)
        if phone is not None:
            try:
                phone.wait(timeout=5)
            except subprocess.TimeoutExpired:
                phone.kill()
        if ready is None:
            return 1
        return release(blob, local, ready, args.commit_sha, args.tamper_before_release, go_source)
    finally:
        if phone is not None and phone.poll() is None:
            phone.terminate()
            try:
                phone.wait(timeout=5)
            except subprocess.TimeoutExpired:
                phone.kill()
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    raise SystemExit(main())
