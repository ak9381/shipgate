#!/usr/bin/env python3
"""Release gate step for GitHub Actions (.github/workflows/ship-gate-release.yml). Stdlib only.

1. Builds a tiny demo artefact for demo-payments from ship-gate/demo-release (package.json with
   esbuild pinned to 0.28.2, its package-lock.json, index.js, and the commit). Same bytes for the
   same commit. With --artefact (or --artefact-digest) it binds that file or digest instead.
   Nothing is installed here: npm ci runs in a later job step, only after BOUND.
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
import subprocess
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


def resolve_commit(explicit: str, cwd: str = ".") -> str:
    """The commit actually checked out. A manual run checks out its input ref, but GITHUB_SHA is the
    default-branch head, so git comes first. Then GITHUB_SHA, then 'local'."""
    if explicit.strip():
        return explicit.strip()
    try:
        out = subprocess.run(["git", "-C", cwd, "rev-parse", "HEAD"], capture_output=True, text=True, timeout=10)
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return os.environ.get("GITHUB_SHA", "").strip() or "local"


def rehasher(path: str, digest: str, service: str, commit_sha: str):
    """A callable that re-reads the artefact the pipeline is about to deploy and returns the bound digest.

    The ship call sends it (X-Shipgate-Artefact-Sha256). The server refuses a different one with 409.
    """

    def rehash() -> str:
        if path or digest:
            blob, _ = load_artefact(path, digest, service, commit_sha)
        else:
            blob = build_artefact(commit_sha)
        return hashlib.sha256(blob).hexdigest()

    return rehash


def tamper_flip(path: str):
    """TEST ONLY (tamper-test-flip-bit). Change one bit of the local artefact after the go and before
    the ship call. The re-hash then differs and the server must refuse the ship call."""

    def flip() -> None:
        data = bytearray(Path(path).read_bytes())
        if not data:
            raise ValueError("artefact is empty")
        data[len(data) // 2] ^= 0x01
        Path(path).write_bytes(bytes(data))
        print(f"TEST: changing one bit of the local artefact before the ship call ({path}, byte {len(data) // 2})", flush=True)

    return flip


CHANGE_MAX_FILES = 8
CHANGE_MAX_BYTES = 256 * 1024


def git_show(base_ref: str, path: str, cwd: str = ".") -> str | None:
    """The file at the base ref (its last good version), or None when it is new there."""
    try:
        out = subprocess.run(["git", "-C", cwd, "show", f"{base_ref}:{path}"], capture_output=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0 or len(out.stdout) > CHANGE_MAX_BYTES:
        return None
    return out.stdout.decode("utf-8", "replace")


def collect_changes(config_files: str, content_files: str, reader: str, rollout: str, base_ref: str, cwd: str = ".") -> list[dict]:
    """Changed config and content files for the webhook. Raises ValueError to fail closed.

    new comes from the checkout. last_good comes from `git show <base_ref>:<path>`. A file that is
    missing, over the size cap or outside the repo fails the step; the gate never sees half a list.
    """
    root = Path(cwd).resolve()

    def read(rel: str) -> str:
        path = (root / rel).resolve()
        if root not in path.parents or not path.is_file():
            raise ValueError(f"{rel} is not a file in this checkout")
        data = path.read_bytes()
        if len(data) > CHANGE_MAX_BYTES:
            raise ValueError(f"{rel} is over {CHANGE_MAX_BYTES} bytes")
        return data.decode("utf-8", "replace")

    out = []
    for kind, names in (("config", config_files), ("content", content_files)):
        for rel in names.split():
            item = {"path": rel, "kind": kind, "new": read(rel), "last_good": git_show(base_ref, rel, cwd) if base_ref else None}
            if kind == "content":
                item["reader"] = read(reader) if reader else None
                item["rollout"] = read(rollout) if rollout else None
            out.append(item)
    if len(out) > CHANGE_MAX_FILES:
        raise ValueError(f"more than {CHANGE_MAX_FILES} changed files")
    return out


SURFACE_MAX_FILES = 24  # the gate's MAX_SURFACE_CHANGES
PAGE_SUFFIXES = (".html", ".htm", ".tsx", ".jsx")


CODEOWNERS_PATHS = (".github/CODEOWNERS", "CODEOWNERS", "docs/CODEOWNERS")


def base_codeowners(base_ref: str, cwd: str = ".") -> str:
    """CODEOWNERS from the base branch, the same file GitHub reads. A release cannot add its own author."""
    for path in CODEOWNERS_PATHS:
        text = git_show(base_ref, path, cwd)
        if text:
            return text
    return ""


def surface_baselines(blob: bytes, base_ref: str, cwd: str = ".") -> list[dict]:
    """Base-branch copies of the page and workflow files inside a tarball artefact, as `changes` items.

    The gate reads these files from the artefact itself (e15 page scripts, e3 workflows). With a base copy
    it counts only what the release adds; without one it counts every risky pattern (fail closed), so
    anything unsure here is simply left out. A member maps to a repo path only when the checkout holds
    the same bytes there (with or without the artefact's top folder, e.g. package/). last_good is None when
    the file is new at base_ref. Over the cap, nothing is sent.
    """
    if not base_ref:
        return []
    root = Path(cwd).resolve()
    out = []
    try:
        with tarfile.open(fileobj=io.BytesIO(blob), mode="r:*") as tar:
            for member in tar.getmembers():
                name = member.name.replace("\\", "/")
                while name.startswith("./"):
                    name = name[2:]
                lower = name.lower()
                page = lower.endswith(PAGE_SUFFIXES) and "node_modules/" not in lower
                head = name.rpartition("/")[0]
                flow = lower.endswith((".yml", ".yaml")) and (head == ".github/workflows" or head.endswith("/.github/workflows"))
                if not member.isfile() or not (page or flow) or member.size > CHANGE_MAX_BYTES:
                    continue
                handle = tar.extractfile(member)
                data = handle.read(CHANGE_MAX_BYTES + 1) if handle else b""
                for rel in (name, name.partition("/")[2]):
                    if not rel or rel.startswith("/") or ".." in rel.split("/"):
                        continue
                    path = (root / rel).resolve()
                    if root in path.parents and path.is_file() and path.read_bytes() == data:
                        out.append(
                            {
                                "path": rel,
                                "kind": "workflow" if flow else "page",
                                "new": data.decode("utf-8", "replace"),
                                "last_good": git_show(base_ref, rel, cwd),
                            }
                        )
                        break
    except (tarfile.TarError, OSError, EOFError):
        return []
    return out if len(out) <= SURFACE_MAX_FILES else []


def team_headers() -> dict:
    """X-Shipgate-Team when SHIPGATE_TEAM_ID names a per-team key. The key itself is never sent."""
    team = os.environ.get("SHIPGATE_TEAM_ID", "").strip()
    return {"x-shipgate-team": team} if team else {}


def sign(secret: str, raw: bytes) -> str:
    # Strip surrounding whitespace, the same way the server does.
    return "sha256=" + hmac.new(secret.strip().encode(), raw, hashlib.sha256).hexdigest()


# A ship call re-checks the bytes and writes the audit chain; on a busy instance it took 23 s (13 Dec). No answer
# within this time still fails closed.
SHIP_TIMEOUT_S = 120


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
    parser.add_argument("--commit-sha", default="", help="commit to send (default: git rev-parse HEAD, then GITHUB_SHA)")
    parser.add_argument("--ref", default="", help="release ref to send (default: GITHUB_REF)")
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
    parser.add_argument("--config-files", default="", help="space-separated changed config files to shape-check (e12)")
    parser.add_argument("--content-files", default="", help="space-separated changed content files to field-check (e13, e14)")
    parser.add_argument("--content-reader", default="", help="reader manifest for the content files")
    parser.add_argument("--content-rollout", default="", help="rollout plan for the content files")
    parser.add_argument("--base-ref", default="origin/main", help="git ref holding the last good version of each changed file")
    parser.add_argument("--tamper-test-seconds", type=float, default=0, help="TEST: pause this long after the go, before the ship call")
    parser.add_argument("--tamper-test-flip-bit", action="store_true", help="TEST: change one bit of the local artefact before the ship call")
    args = parser.parse_args()
    args.commit_sha = resolve_commit(args.commit_sha)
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

    status, health = call("GET", api + "/api/v1/health", timeout=60)
    if status != 200 or not health.get("ok"):
        print(f"fail closed: gate API unhealthy (HTTP {status})")
        return 1
    print("gate API:", health.get("provider_label"), "live_gemini", health.get("live_gemini"))

    if args.wait_gate:
        tamper = None
        if args.tamper_test_flip_bit:
            if not args.artefact:
                print("fail closed: the tamper test needs an artefact file")
                return 1
            tamper = tamper_flip(args.artefact)
        return wait_for_go(
            api,
            args.wait_gate,
            args.session,
            args.digest,
            args.wait_seconds,
            args.poll_seconds,
            rehash=rehasher(args.artefact, args.artefact_digest, args.service, args.commit_sha),
            tamper=tamper,
            tamper_pause=args.tamper_test_seconds,
        )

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

    try:
        changes = collect_changes(args.config_files, args.content_files, args.content_reader, args.content_rollout, args.base_ref)
    except ValueError as exc:
        print(f"fail closed: {exc}")
        return 1
    if custom:
        # Pages and workflows inside the artefact: send their base-branch copies so the gate counts only what is added.
        changes += surface_baselines(blob, args.base_ref)
    for change in changes:
        print(f"{change['kind']} file {change['path']}: last good from {args.base_ref}" if change["last_good"] is not None else f"{change['kind']} file {change['path']}: no last good version at {args.base_ref}")
    raw = json.dumps(
        {
            "event": "release",
            "repo": args.service,
            "ref": args.ref or os.environ.get("GITHUB_REF", "refs/heads/main"),
            **({"changes": changes} if changes else {}),
            # Who may approve: only an owner listed here can say go or widen when the gate runs with paired phones.
            **({"codeowners": owners} if (owners := base_codeowners(args.base_ref)) else {}),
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
                    f"gate_id={gate_id}\nsession_id={session_id}\ndigest={digest}\ncommit_sha={args.commit_sha}\n"
                    f"console_url={api}/?gate={gate_id}\nphone_url={api}/phone?gate={gate_id}\n"
                )
        print("opened; held" + (" until the sandbox reports" if args.sandbox else ""))
        return 0
    print("held. Waiting for a spoken go on the phone. Nothing ships without it.")
    return wait_for_go(api, gate_id, session_id, digest, args.wait_seconds, args.poll_seconds)


def wait_for_go(
    api: str,
    gate_id: str,
    session_id: str,
    digest: str,
    wait_seconds: float,
    poll_seconds: float,
    rehash=None,
    tamper=None,
    tamper_pause: float = 0,
) -> int:
    """Poll until BOUND to this digest (exit 0) or a refusal, closed session or timeout (exit 1).

    Before the ship call the pipeline re-hashes the artefact it is about to deploy (rehash) and sends
    that digest; the server refuses a different one. tamper and tamper_pause are opt-in TEST hooks.
    """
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
        if shipped and current in BOUND and verified_ship(viewed, digest):
            # Exit 0 only after this pipeline re-hashed its own bytes and its ship call was accepted. A gate
            # someone else already moved still goes through the re-hash (and the tamper test) below.
            result, reason = 0, f"BOUND ({current}) to {digest[:12]}"
            break
        if release_state(viewed) == "refused":
            reason = f"gate {current}" if current in REFUSED else f"gate {current}, session closed"
            break
        if viewed.get("verdict_pending"):
            # Gemini is still checking in the background; the ship tool would refuse. Wait for it.
            time.sleep(poll_seconds)
            continue
        if not shipped and (spoken_go(viewed, digest) or (current in BOUND and verified_ship(viewed, digest))):
            shipped = True
            if tamper_pause > 0:
                print(f"TEST: waiting {tamper_pause:g} s before ship so a presenter can change one bit", flush=True)
                time.sleep(tamper_pause)
            headers = {"x-shipgate-voice-session": session_id}
            try:
                if tamper is not None:
                    tamper()
                local = rehash() if rehash is not None else digest
            except (OSError, ValueError) as exc:
                reason = f"could not re-hash the artefact before ship ({exc})"
                break
            headers["x-shipgate-artefact-sha256"] = "sha256:" + local
            if local != digest:
                print(f"local artefact sha256 {local} differs from the bound {digest}; the gate must refuse", flush=True)
            code, body = call("POST", api + f"/api/v1/gates/{gate_id}/tools/ship", b"", headers, timeout=SHIP_TIMEOUT_S)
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
