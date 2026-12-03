#!/usr/bin/env python3
"""Release gate step for GitHub Actions (.github/workflows/ship-gate-release.yml). Stdlib only.

1. Builds a tiny demo artefact for demo-payments from ship-gate/demo-release (package.json with
   esbuild pinned to 0.28.2, its package-lock.json, index.js, and the commit). Same bytes for the
   same commit. Nothing is installed here: npm ci runs in a later job step, only after BOUND.
2. Computes its sha256.
3. Calls the deployed CI webhook, HMAC signed, to open a gate bound to that digest.
4. Polls the gate. When a person's spoken go for this digest is on the gate, calls the ship
   tool, which re-hashes the bytes server side. Exit 0 only when the gate is BOUND
   (rolling_out or clear after a verified ship). While the voice session is open, a gate that
   is held or awaiting a spoken reason keeps waiting: a reviewer follow-up is not a refusal.
   It exits non-zero on stopped, blocked, rejected, rolled back, a closed session, a refused
   ship call (409), a digest mismatch, an unreachable API, or the overall timeout. A paused
   gate also waits and fails at the timeout. The gate itself stays fail-closed: this script
   never speaks and never ships without the person's go.
5. Prints each state change, the gate id, the console URL and the measured latency summary.

It never speaks for the person and never calls Gemini.
"""

from __future__ import annotations

import argparse
import base64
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

REFUSED = {"blocked", "rejected", "stopped", "rolled_back", "swap_recommended"}
# Held or awaiting a spoken reason (or a reviewer follow-up): keep waiting while the session is open.
WAITING = {"held", "awaiting", "paused"}
BOUND = {"rolling_out", "clear"}


def release_state(gate: dict) -> str:
    """'refused' fails the step now. 'wait' keeps polling until the overall timeout."""
    status = gate.get("status")
    session = (gate.get("session") or {}).get("state")
    if status in REFUSED:
        return "refused"
    if session == "closed" and status not in BOUND:
        return "refused"
    if status in WAITING or status in BOUND:
        return "wait"
    # Unknown status: never ship on it. Wait, and fail at the timeout.
    return "wait"


def describe(gate: dict) -> str:
    session = (gate.get("session") or {}).get("state") or "none"
    reviewer = (gate.get("reviewer") or {}).get("verdict") or "none"
    return f"{gate.get('status')} (session {session}, reviewer {reviewer})"


def run_url_from_env() -> str | None:
    """Link to this Actions run, from GitHub's own env vars. github.com only (the gate accepts nothing else)."""
    server = os.environ.get("GITHUB_SERVER_URL", "").rstrip("/")
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    run_id = os.environ.get("GITHUB_RUN_ID", "")
    if server != "https://github.com" or not repo or not run_id.isdigit():
        return None
    return f"{server}/{repo}/actions/runs/{run_id}"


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


TARBALL_SUFFIXES = (".tgz", ".tar.gz", ".tar")


def release_manifest(service: str, artefact_sha256: str, name: str, commit_sha: str) -> bytes:
    """A tiny deterministic .tgz that pins one artefact digest. Same inputs, same bytes.

    Used for an artefact the gate cannot read as a tarball (a binary, a jar, a container image
    digest). The gate binds the go to these bytes, and these bytes name the artefact's sha256.
    Kept identical to ship-gate/cli/shipgate.py (a test checks both give the same bytes).
    """
    text = json.dumps(
        {"service": service, "artefact": name, "artefact_sha256": artefact_sha256, "commit": commit_sha},
        sort_keys=True,
        indent=2,
    ) + "\n"
    data = text.encode("utf-8")
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        info = tarfile.TarInfo("package/RELEASE.json")
        info.size = len(data)
        info.mtime = 0
        info.mode = 0o644
        tar.addfile(info, io.BytesIO(data))
    out = io.BytesIO()
    with gzip.GzipFile(fileobj=out, mode="wb", mtime=0) as handle:
        handle.write(raw.getvalue())
    return out.getvalue()


VENDORED_MAX_FILES = 4
VENDORED_MAX_BYTES = 5 * 1024 * 1024


def vendored_files(blob: bytes, root: Path) -> dict[str, str]:
    """{repo path: base64} for file: tarball dependencies the artefact names but does not carry.

    Read from the project folder (root) only; a path that leaves it is skipped. The gate checks each
    file against the lockfile integrity inside the artefact, so these bytes cannot swap the package.
    Capped at 4 files and 5 MB. Anything unreadable is left out, and the gate holds on it.
    """
    import posixpath

    try:
        with tarfile.open(fileobj=io.BytesIO(blob), mode="r:*") as tar:
            members = {m.name.lstrip("./"): m for m in tar.getmembers() if m.isfile()}
            texts = {}
            for name in members:
                if name.split("/")[-1] in {"package.json", "package-lock.json"} and name.count("/") <= 1:
                    handle = tar.extractfile(members[name])
                    texts[name] = handle.read(2 * 1024 * 1024).decode("utf-8", "replace") if handle else ""
    except (tarfile.TarError, OSError, EOFError):
        return {}
    pkg_path = next((n for n in sorted(texts, key=lambda n: n.count("/")) if n.endswith("package.json") and not n.endswith("-lock.json")), "")
    if not pkg_path:
        return {}
    prefix = posixpath.dirname(pkg_path)
    try:
        package = json.loads(texts[pkg_path])
        lock = json.loads(texts.get(posixpath.join(prefix, "package-lock.json") if prefix else "package-lock.json") or "{}")
    except ValueError:
        return {}
    wanted = []
    for section in ("dependencies", "devDependencies", "optionalDependencies"):
        for name, spec in (package.get(section) or {}).items() if isinstance(package.get(section), dict) else []:
            entry = ((lock.get("packages") or {}).get(f"node_modules/{name}") or {}) if isinstance(lock, dict) else {}
            for value in (str(entry.get("resolved") or ""), str(spec)):
                if value.startswith("file:"):
                    wanted.append(value[5:])
                    break
    out: dict[str, str] = {}
    used = 0
    base = Path(root).resolve()
    for rel in sorted(set(wanted)):
        norm = posixpath.normpath(rel)
        if not norm.endswith((".tgz", ".tar.gz", ".tar")) or norm.startswith(("../", "/")) or norm == "..":
            continue
        if (posixpath.join(prefix, norm) if prefix else norm) in members:
            continue
        path = (base / norm).resolve()
        if base not in path.parents or not path.is_file() or len(out) >= VENDORED_MAX_FILES:
            continue
        data = path.read_bytes()
        if used + len(data) > VENDORED_MAX_BYTES:
            continue
        used += len(data)
        out[norm] = base64.b64encode(data).decode()
    return out


def normal_digest(value: str) -> str:
    """'sha256:<hex>' or '<hex>' to 64 lower-case hex characters, or '' when it is not one."""
    text = value.strip().lower().removeprefix("sha256:")
    return text if len(text) == 64 and all(c in "0123456789abcdef" for c in text) else ""


def load_artefact(path: str, digest: str, service: str, commit_sha: str) -> tuple[bytes, str]:
    """The bytes the gate binds to, and the artefact digest they stand for.

    A .tgz/.tar.gz/.tar file goes as is (the gate reads its files). Any other file, or a bare
    digest, goes as a release manifest that pins its sha256. Raises ValueError to fail closed.
    """
    if path:
        if path.endswith(TARBALL_SUFFIXES):
            blob = Path(path).read_bytes()
            return blob, hashlib.sha256(blob).hexdigest()
        pinned = hashlib.sha256(Path(path).read_bytes()).hexdigest()
        return release_manifest(service, pinned, Path(path).name, commit_sha), pinned
    pinned = normal_digest(digest)
    if not pinned:
        raise ValueError("artefact digest is not sha256:<64 hex>")
    return release_manifest(service, pinned, "digest", commit_sha), pinned


def team_headers() -> dict:
    """X-Shipgate-Team when SHIPGATE_TEAM_ID names a per-team key. The key itself is never sent."""
    team = os.environ.get("SHIPGATE_TEAM_ID", "").strip()
    return {"x-shipgate-team": team} if team else {}


def sign(secret: str, raw: bytes) -> str:
    # Strip surrounding whitespace, the same way the server does.
    return "sha256=" + hmac.new(secret.strip().encode(), raw, hashlib.sha256).hexdigest()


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
    parser.add_argument("--sandbox", action="store_true", help="tell the gate a sandbox run will report; it pages after the report")
    parser.add_argument("--open-only", action="store_true", help="open the gate, write gate_id, session_id and digest to GITHUB_OUTPUT, exit")
    parser.add_argument("--wait-gate", default="", help="skip opening; wait on this gate id (with --session and --digest)")
    parser.add_argument("--session", default="")
    parser.add_argument("--digest", default="")
    parser.add_argument("--service", default="demo-payments", help="service name shown on the gate (repo field)")
    parser.add_argument("--artefact", default="", help="artefact file to bind instead of the demo build")
    parser.add_argument("--artefact-digest", default="", help="sha256:<hex> to bind (a container image, say)")
    parser.add_argument("--vendor-root", default=".", help="project folder for file: tarball dependencies the artefact does not carry")
    args = parser.parse_args()
    custom = bool(args.artefact or args.artefact_digest)
    if args.digest_only:
        if custom:
            try:
                blob, _ = load_artefact(args.artefact, args.artefact_digest, args.service, args.commit_sha)
            except (OSError, ValueError) as exc:
                print(f"fail closed: {exc}")
                return 1
            print(hashlib.sha256(blob).hexdigest())
            return 0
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

    if args.wait_gate:
        return wait_for_go(api, args.wait_gate, args.session, args.digest, args.wait_seconds, args.poll_seconds)

    t0 = time.time_ns()
    if custom:
        try:
            blob, pinned = load_artefact(args.artefact, args.artefact_digest, args.service, args.commit_sha)
        except (OSError, ValueError) as exc:
            print(f"fail closed: {exc}")
            return 1
        if pinned != hashlib.sha256(blob).hexdigest():
            print("pinned artefact sha256", pinned, "(inside the release manifest)")
    else:
        blob = build_artefact(args.commit_sha)
    digest = hashlib.sha256(blob).hexdigest()
    print("artefact sha256", digest)
    demo = {}
    if not custom:
        # The package the release brings in. The tarball path reads names from package.json;
        # these fields say the same thing for a server that reads them.
        demo = {
            "package_name": DEMO_PACKAGE.rpartition("@")[0] or DEMO_PACKAGE,
            "package_version": DEMO_PACKAGE.rpartition("@")[2] if "@" in DEMO_PACKAGE.lstrip("@") else None,
            "dependencies": [{"name": DEMO_PACKAGE.rpartition("@")[0], "version": DEMO_PACKAGE.rpartition("@")[2]}]
            if "@" in DEMO_PACKAGE.lstrip("@")
            else [],
        }

    raw = json.dumps(
        {
            "event": "release",
            "repo": args.service,
            "ref": os.environ.get("GITHUB_REF", "refs/heads/main"),
            "commit_sha": args.commit_sha,
            "artefact_b64": base64.b64encode(blob).decode(),
            **demo,
            "t0_ci_trigger_ns": t0,
            "sandbox_expected": bool(args.sandbox),
            # file: tarball dependencies the artefact does not carry. The gate matches each to the lockfile.
            **({"vendored": vendored} if custom and (vendored := vendored_files(blob, Path(args.vendor_root))) else {}),
            # "${GITHUB_SERVER_URL}/${GITHUB_REPOSITORY}/actions/runs/${GITHUB_RUN_ID}", so the console can link the run.
            **({"run_url": url} if (url := run_url_from_env()) else {}),
        }
    ).encode()
    headers = {"x-shipgate-signature": sign(secret, raw)} if secret else {}
    headers.update(team_headers())
    # Opening a gate runs live registry and OSV reads and a Gemini investigation, and Cloud Run
    # may cold start: the first real run took about 34 s. Allow 120 s before failing closed.
    status, gate = call("POST", api + "/api/v1/ci/webhook", raw, headers, timeout=120)
    if status != 200:
        print(f"fail closed: webhook refused (HTTP {status}) {gate.get('detail', '')}")
        return 1
    gate_id = gate.get("id") or ""
    session_id = gate.get("session_id") or ""
    print("gate id", gate_id)
    print("console", api + "/?gate=" + gate_id)
    print("phone", api + "/phone?gate=" + gate_id)
    if gate.get("artefact_sha256") != digest:
        print("fail closed: server digest differs from the built artefact")
        return 1
    if args.open_only:
        out = os.environ.get("GITHUB_OUTPUT")
        if out:
            with open(out, "a", encoding="utf-8") as handle:
                handle.write(
                    f"gate_id={gate_id}\nsession_id={session_id}\ndigest={digest}\n"
                    f"console_url={api}/?gate={gate_id}\nphone_url={api}/phone?gate={gate_id}\n"
                )
        print("opened; held" + (" until the sandbox reports" if args.sandbox else ""))
        return 0
    print("held. Waiting for a spoken go on the phone. Nothing ships without it.")
    return wait_for_go(api, gate_id, session_id, digest, args.wait_seconds, args.poll_seconds)


def wait_for_go(api: str, gate_id: str, session_id: str, digest: str, wait_seconds: float, poll_seconds: float) -> int:
    """Poll until BOUND to this digest (exit 0) or a refusal, closed session or timeout (exit 1)."""
    if not gate_id or not digest:
        print("fail closed: no gate id or digest to wait on")
        return 1
    result = 1
    reason = "timed out waiting for the phone"
    deadline = time.time() + wait_seconds
    shipped = False
    last = ""
    while time.time() < deadline:
        status, viewed = call("GET", api + f"/api/v1/gates/{gate_id}")
        if status != 200:
            time.sleep(poll_seconds)
            continue
        current = viewed.get("status")
        state = describe(viewed)
        if state != last:
            print("state:", state, flush=True)
            last = state
        if viewed.get("artefact_sha256") != digest:
            reason = "server digest changed"
            break
        if current in BOUND and verified_ship(viewed, digest):
            result, reason = 0, f"BOUND ({current}) to {digest[:12]}"
            break
        if release_state(viewed) == "refused":
            reason = f"gate {current}" if current in REFUSED else f"gate {current}, session closed"
            break
        if viewed.get("verdict_pending"):
            # Gemini is still checking in the background; the ship tool would refuse. Wait for it.
            time.sleep(poll_seconds)
            continue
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
        time.sleep(poll_seconds)

    if result != 0 and reason.startswith("timed out") and last:
        reason += f"; last state {last}"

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
