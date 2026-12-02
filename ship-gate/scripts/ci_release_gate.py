#!/usr/bin/env python3
"""Release gate step for GitHub Actions (.github/workflows/ship-gate-release.yml). Stdlib only.

1. Builds a tiny demo artefact for demo-payments from ship-gate/demo-release (package.json with
   esbuild pinned to 0.28.2, its package-lock.json, index.js, and the commit). Same bytes for the
   same commit. Nothing is installed here: npm ci runs in a later job step, only after BOUND.
2. Computes its sha256.
3. Calls the deployed CI webhook, HMAC signed, to open a gate bound to that digest.
4. Polls the gate. When a person's spoken go for this digest is on the gate, calls the ship
   tool, which re-hashes the bytes server side. Exit 0 only when the gate is BOUND
   (rolling_out or clear after a verified ship). Anything else exits non-zero: refused,
   held, paused, stopped, rolled back, a digest mismatch, an unreachable API, or a timeout.
5. Prints the gate id, the console URL and the measured latency summary.

It never speaks for the person and never calls Gemini.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import hmac
import io
import json
import os
import sys
import tarfile
import time
import urllib.error
import urllib.parse
import urllib.request

from pathlib import Path

DEMO_RELEASE = Path(__file__).resolve().parents[1] / "demo-release"
DEMO_FILES = ("package.json", "package-lock.json", "index.js")
DEMO_PACKAGE = os.environ.get("SHIPGATE_DEMO_PACKAGE", "esbuild@0.28.2")

REFUSED = {"blocked", "rejected", "stopped", "paused", "rolled_back", "held", "swap_recommended"}
BOUND = {"rolling_out", "clear"}


def build_artefact(commit_sha: str, root: Path = DEMO_RELEASE) -> bytes:
    files = {f"package/{name}": (root / name).read_text(encoding="utf-8") for name in DEMO_FILES}
    files["package/BUILD"] = f"commit {commit_sha}\n"
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        for name, text in sorted(files.items()):
            data = text.encode("utf-8")
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mtime = 0
            info.mode = 0o644
            tar.addfile(info, io.BytesIO(data))
    out = io.BytesIO()
    with gzip.GzipFile(fileobj=out, mode="wb", mtime=0) as handle:
        handle.write(raw.getvalue())
    return out.getvalue()


def sign(secret: str, raw: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()


def call(method: str, url: str, raw: bytes | None = None, headers: dict | None = None, timeout: float = 20) -> tuple[int, dict]:
    head = {"content-type": "application/json", "user-agent": "shipgate-ci"}
    head.update(headers or {})
    req = urllib.request.Request(url, data=raw, headers=head, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            text = response.read().decode()
            return response.status, json.loads(text) if text else {}
    except urllib.error.HTTPError as exc:
        text = exc.read().decode()
        try:
            return exc.code, json.loads(text) if text else {}
        except json.JSONDecodeError:
            return exc.code, {"raw": text[:200]}
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return 0, {"error": type(exc).__name__}


def spoken_go(gate: dict, digest: str) -> bool:
    """A person's accepted go for this digest, after the gate opened."""
    opened = None
    for event in gate.get("audit_events") or []:
        payload = event.get("payload") or {}
        if event.get("kind") == "gate.opened" and opened is None:
            opened = event.get("ts") or ""
            continue
        if opened is None or (event.get("ts") or "") < opened:
            continue
        if (
            event.get("kind") == "voice.decision"
            and payload.get("intent") == "go"
            and payload.get("accepted") is True
            and payload.get("artefact_sha256") == digest
        ):
            return True
    return False


def verified_ship(gate: dict, digest: str) -> bool:
    return any(
        event.get("kind") == "tool.go" and (event.get("payload") or {}).get("artefact_sha256") == digest
        for event in gate.get("audit_events") or []
    )


def latency_summary(api: str) -> str:
    status, body = call("GET", api + "/api/v1/latency/decisions")
    if status != 200:
        return f"latency: unavailable (HTTP {status})"
    parts = []
    for name, row in (body.get("sources") or {}).items():
        if row.get("n"):
            parts.append(f"{name}: median {row.get('median_ms')} ms, p95 {row.get('p95_ms')} ms, n={row.get('n')}")
        else:
            parts.append(f"{name}: not measured, n=0")
    return "latency by source: " + ("; ".join(parts) if parts else "not measured")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--api", default=os.environ.get("SHIPGATE_API_URL", ""))
    parser.add_argument("--commit-sha", default=os.environ.get("GITHUB_SHA", "local"))
    parser.add_argument("--wait-seconds", type=float, default=float(os.environ.get("SHIPGATE_WAIT_SECONDS", "600")))
    parser.add_argument("--poll-seconds", type=float, default=2.0)
    parser.add_argument("--digest-only", action="store_true", help="print the artefact digest and exit")
    args = parser.parse_args()
    if args.digest_only:
        print(hashlib.sha256(build_artefact(args.commit_sha)).hexdigest())
        return 0
    api = args.api.strip().rstrip("/")
    secret = os.environ.get("SHIPGATE_CI_HMAC_SECRET", "")
    if not api:
        print("fail closed: SHIPGATE_API_URL is unset")
        return 1
    if urllib.parse.urlparse(api).scheme != "https" and urllib.parse.urlparse(api).hostname not in {"127.0.0.1", "localhost", "::1"}:
        print("fail closed: a deployed gate must be https")
        return 1
    if not secret and urllib.parse.urlparse(api).hostname not in {"127.0.0.1", "localhost", "::1"}:
        print("fail closed: SHIPGATE_CI_HMAC_SECRET is unset")
        return 1

    status, health = call("GET", api + "/api/v1/health")
    if status != 200 or not health.get("ok"):
        print(f"fail closed: gate API unhealthy (HTTP {status})")
        return 1
    print("gate API:", health.get("provider_label"), "live_gemini", health.get("live_gemini"))

    t0 = time.time_ns()
    blob = build_artefact(args.commit_sha)
    digest = hashlib.sha256(blob).hexdigest()
    print("artefact sha256", digest)
    import base64

    raw = json.dumps(
        {
            "event": "release",
            "repo": "demo-payments",
            "ref": os.environ.get("GITHUB_REF", "refs/heads/main"),
            "commit_sha": args.commit_sha,
            "artefact_b64": base64.b64encode(blob).decode(),
            # The package the release brings in. The tarball path reads names from package.json;
            # these two fields say the same thing for a server that reads them.
            "package_name": DEMO_PACKAGE.rpartition("@")[0] or DEMO_PACKAGE,
            "package_version": DEMO_PACKAGE.rpartition("@")[2] if "@" in DEMO_PACKAGE.lstrip("@") else None,
            "dependencies": [{"name": DEMO_PACKAGE.rpartition("@")[0], "version": DEMO_PACKAGE.rpartition("@")[2]}]
            if "@" in DEMO_PACKAGE.lstrip("@")
            else [],
            "t0_ci_trigger_ns": t0,
        }
    ).encode()
    headers = {"x-shipgate-signature": sign(secret, raw)} if secret else {}
    status, gate = call("POST", api + "/api/v1/ci/webhook", raw, headers)
    if status != 200:
        print(f"fail closed: webhook refused (HTTP {status}) {gate.get('detail', '')}")
        return 1
    gate_id = gate.get("id") or ""
    session_id = gate.get("session_id") or ""
    print("gate id", gate_id)
    print("console", api + "/?gate=" + gate_id)
    if gate.get("artefact_sha256") != digest:
        print("fail closed: server digest differs from the built artefact")
        return 1
    print("held. Waiting for a spoken go on the phone. Nothing ships without it.")

    result = 1
    reason = "timed out waiting for the phone"
    deadline = time.time() + args.wait_seconds
    shipped = False
    while time.time() < deadline:
        status, viewed = call("GET", api + f"/api/v1/gates/{gate_id}")
        if status != 200:
            time.sleep(args.poll_seconds)
            continue
        current = viewed.get("status")
        if viewed.get("artefact_sha256") != digest:
            reason = "server digest changed"
            break
        if current in BOUND and verified_ship(viewed, digest):
            result, reason = 0, f"BOUND ({current}) to {digest[:12]}"
            break
        if current in REFUSED:
            reason = f"gate {current}"
            break
        if not shipped and spoken_go(viewed, digest):
            shipped = True
            code, body = call(
                "POST",
                api + f"/api/v1/gates/{gate_id}/tools/ship",
                b"",
                {"x-shipgate-voice-session": session_id},
            )
            if code != 200 or not body.get("accepted"):
                reason = f"ship tool refused (HTTP {code}) {body.get('reason', '')}"
                break
            continue
        time.sleep(args.poll_seconds)

    out = os.environ.get("GITHUB_OUTPUT")
    if out and result == 0:
        with open(out, "a", encoding="utf-8") as handle:
            handle.write(f"digest={digest}\ngate_id={gate_id}\n")
    print(("bound: " if result == 0 else "fail closed: ") + reason)
    print("gate id", gate_id)
    print("console", api + "/?gate=" + gate_id)
    print(latency_summary(api))
    return result


if __name__ == "__main__":
    sys.exit(main())
