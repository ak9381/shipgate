#!/usr/bin/env python3
"""shipgate: put a Ship Gate voice check in front of any release or install. Python 3.10+, stdlib only.

  shipgate release --service <name> --artefact <file|sha256:digest> [--wait 600]
  shipgate install <package@version> [--wait 300]
  shipgate install                    (with registry on: the whole package-lock.json in one call)
  shipgate recheck [--wait 300]       (ask OSV again about earlier installs; also runs at each install)
  shipgate status <gate-id>
  shipgate warm
  shipgate ping --repo owner/name    (the CI connection test: one signed hello; 0 heard, 1 fail closed)
  shipgate connect https://github.com/owner/name [--dry-run] [--trial] [--pair <handle>]
  shipgate setup --api-url <gate> [--path]   (saves the gate address in ~/.shipgate/config.json, never a key)
  shipgate guard on|off|status              (npm and npx ask the gate before an install)
  shipgate registry on|off|status|token     (npm downloads every package through the gate)
  shipgate uninstall                        (removes ~/.shipgate and the PATH lines it added)

Environment:
  SHIPGATE_API_URL          the gate, https (http only for localhost); else the one saved by setup
  SHIPGATE_CI_HMAC_SECRET   the shared signing key, or
  SHIPGATE_TEAM_ID          your team id, with
  SHIPGATE_TEAM_KEY         your team's signing key (SHIPGATE_TEAM_KEYS on the server)

Fail closed. `release` exits 0 only when a person's spoken go for this exact digest is on the gate
and the ship tool re-hashed the bytes and bound them. `install` runs npm only after the phone allowed
that package name and version. Anything else (refused, still held, timed out, unreachable, a bad
answer) exits non-zero and nothing ships or installs. This tool never speaks for the person.

Exit codes: 0 bound or allowed; 1 setup, network or server error; 2 refused; 3 timed out while held.
Secrets are stripped of surrounding whitespace and are never printed.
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
import re
import shlex
import shutil
import socket
import ssl
import subprocess
import sys
import tarfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

__version__ = "0.1.0"

OK, ERROR, REFUSED_EXIT, TIMEOUT_EXIT = 0, 1, 2, 3

# Same gate states as ship-gate/scripts/ci_release_gate.py (a test keeps them in step).
REFUSED = {"blocked", "rejected", "stopped", "rolled_back", "swap_recommended"}
WAITING = {"held", "awaiting", "paused"}
BOUND = {"rolling_out", "clear"}
LOOPBACK = {"127.0.0.1", "localhost", "::1"}
TARBALL_SUFFIXES = (".tgz", ".tar.gz", ".tar")


# ---------------------------------------------------------------- HTTP and signing


CERT_HELP = (
    "this Python has no trusted certificates, so the gate's https certificate could not be checked. "
    'On macOS run "Install Certificates.command" in your Python folder, or set SSL_CERT_FILE to a CA bundle'
)


def _certifi_context():
    """An SSL context from certifi's CA bundle when certifi is installed, else None."""
    try:
        import certifi  # type: ignore
    except ImportError:
        return None
    return ssl.create_default_context(cafile=certifi.where())


def _is_cert_error(exc: BaseException) -> bool:
    return isinstance(exc, ssl.SSLCertVerificationError) or isinstance(getattr(exc, "reason", None), ssl.SSLCertVerificationError)


def _open(req: urllib.request.Request, timeout: float):
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.URLError as exc:
        context = _certifi_context() if _is_cert_error(exc) else None
        if context is None:
            raise
        return urllib.request.urlopen(req, timeout=timeout, context=context)


def fetch(url: str, timeout: float = 30) -> tuple[int, bytes]:
    """GET a file as bytes. (status, body); status 0 means it never reached the server, and the body is then empty."""
    req = urllib.request.Request(url, headers={"user-agent": f"shipgate-cli/{__version__}"})
    try:
        with _open(req, timeout) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, b""
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return 0, b""


def call(method: str, url: str, raw: bytes | None = None, headers: dict | None = None, timeout: float = 20) -> tuple[int, dict]:
    """One HTTP call. Returns (status, json). Status 0 means it never reached the server.

    A certificate error is retried once with certifi's CA bundle when certifi is installed. Still
    verified: nothing here turns certificate checks off.
    """
    head = {"content-type": "application/json", "user-agent": f"shipgate-cli/{__version__}"}
    head.update(headers or {})
    req = urllib.request.Request(url, data=raw, headers=head, method=method)
    try:
        with _open(req, timeout) as response:
            text = response.read().decode()
            return response.status, json.loads(text) if text else {}
    except urllib.error.HTTPError as exc:
        text = exc.read().decode(errors="replace")
        try:
            return exc.code, json.loads(text) if text else {}
        except json.JSONDecodeError:
            return exc.code, {"raw": text[:200]}
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        if _is_cert_error(exc):
            return 0, {"error": "SSLCertVerificationError"}
        return 0, {"error": type(exc).__name__}


def sign(secret: str, raw: bytes) -> str:
    """HMAC-SHA256 of the exact body, key stripped of surrounding whitespace (the server strips too)."""
    return "sha256=" + hmac.new(secret.strip().encode(), raw, hashlib.sha256).hexdigest()


def credentials(env: dict | None = None) -> tuple[str, str]:
    """(team, secret). A team id uses SHIPGATE_TEAM_KEY; no team uses SHIPGATE_CI_HMAC_SECRET."""
    env = os.environ if env is None else env
    team = (env.get("SHIPGATE_TEAM_ID") or "").strip()
    if team:
        return team, (env.get("SHIPGATE_TEAM_KEY") or "").strip()
    return "", (env.get("SHIPGATE_CI_HMAC_SECRET") or "").strip()


def check_api(api: str) -> str:
    """'' when the URL is usable, else why not. A deployed gate must be https."""
    if not api:
        return "SHIPGATE_API_URL is unset"
    parsed = urllib.parse.urlparse(api)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return "SHIPGATE_API_URL is not an http(s) URL"
    if parsed.scheme != "https" and parsed.hostname not in LOOPBACK:
        return "a deployed gate must be https"
    return ""


def is_loopback(api: str) -> bool:
    return urllib.parse.urlparse(api).hostname in LOOPBACK


def links(api: str, gate_id: str) -> tuple[str, str]:
    quoted = urllib.parse.quote(gate_id)
    return f"{api}/phone?gate={quoted}", f"{api}/?gate={quoted}"


def say(*parts: object) -> None:
    print(*parts, flush=True)


def say_line(tag: str, text: str) -> None:
    """One output style: the tag (ok, held, block, warn, FAIL) padded to 5, then the text."""
    print(f"{tag:<5} {text}", flush=True)


# ---------------------------------------------------------------- artefacts


def release_manifest(service: str, artefact_sha256: str, name: str, commit_sha: str) -> bytes:
    """A tiny deterministic .tgz that pins one artefact digest. Same as ci_release_gate.release_manifest."""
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


def normal_digest(value: str) -> str:
    text = value.strip().lower().removeprefix("sha256:")
    return text if len(text) == 64 and all(c in "0123456789abcdef" for c in text) else ""


def load_artefact(artefact: str, service: str, commit_sha: str) -> tuple[bytes, str]:
    """(bytes the gate binds to, the artefact digest they stand for). ValueError fails closed.

    A .tgz/.tar.gz/.tar goes as is, so the gate reads its package.json and lockfile. Any other file,
    or a bare sha256 digest (a container image, say), goes as a release manifest pinning its digest.
    """
    path = Path(artefact)
    if path.is_file():
        data = path.read_bytes()
        if artefact.endswith(TARBALL_SUFFIXES):
            return data, hashlib.sha256(data).hexdigest()
        pinned = hashlib.sha256(data).hexdigest()
        return release_manifest(service, pinned, path.name, commit_sha), pinned
    pinned = normal_digest(artefact)
    if not pinned:
        raise ValueError(f"--artefact is neither a file nor sha256:<64 hex>: {artefact[:80]}")
    return release_manifest(service, pinned, "digest", commit_sha), pinned


def commit_from_env(env: dict | None = None) -> str:
    """The commit checked out here (git rev-parse HEAD), then CI env vars, then 'local'.

    git comes first: a manual GitHub run checks out its input ref while GITHUB_SHA is the default branch head.
    """
    env = os.environ if env is None else env
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, timeout=10)
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    for key in ("GITHUB_SHA", "CI_COMMIT_SHA", "CIRCLE_SHA1", "GIT_COMMIT", "BUILD_SOURCEVERSION"):
        if env.get(key):
            return env[key]
    return "local"


def run_url_from_env(env: dict | None = None) -> str | None:
    """A GitHub Actions run link. The gate accepts github.com run URLs only, so other CIs send none."""
    env = os.environ if env is None else env
    server = env.get("GITHUB_SERVER_URL", "").rstrip("/")
    repo = env.get("GITHUB_REPOSITORY", "")
    run_id = env.get("GITHUB_RUN_ID", "")
    if server != "https://github.com" or not repo or not run_id.isdigit():
        return None
    return f"{server}/{repo}/actions/runs/{run_id}"


# ---------------------------------------------------------------- gate reading


def release_state(gate: dict) -> str:
    """'refused' ends the wait now. 'wait' keeps polling until the timeout. Unknown states wait."""
    status = gate.get("status")
    session = (gate.get("session") or {}).get("state")
    if status in REFUSED:
        return "refused"
    if session == "closed" and status not in BOUND:
        return "refused"
    return "wait"


def describe(gate: dict) -> str:
    session = (gate.get("session") or {}).get("state") or "none"
    reviewer = (gate.get("reviewer") or {}).get("verdict") or "none"
    return f"{gate.get('status')} (session {session}, reviewer {reviewer})"


def _events_after_open(gate: dict):
    opened = None
    for event in gate.get("audit_events") or []:
        if event.get("kind") == "gate.opened" and opened is None:
            opened = event.get("ts") or ""
            continue
        if opened is None or (event.get("ts") or "") < opened:
            continue
        yield event


def spoken_go(gate: dict, digest: str) -> bool:
    """A person's go for this digest, accepted after the reviewer passed the spoken reason."""
    for event in _events_after_open(gate):
        payload = event.get("payload") or {}
        if (
            event.get("kind") == "voice.decision"
            and payload.get("intent") == "go"
            and payload.get("accepted") is True
            and payload.get("artefact_sha256") == digest
        ):
            return True
    return False


def verified_ship(gate: dict, digest: str) -> bool:
    """The ship tool re-hashed the bytes server side and they matched."""
    return any(
        event.get("kind") == "tool.go" and (event.get("payload") or {}).get("artefact_sha256") == digest
        for event in gate.get("audit_events") or []
    )


def install_allowed(gate: dict) -> bool:
    """The phone's allow, bound to this package's identity hash, after the gate opened.

    Either a spoken allow on that hash, or a spoken go on it that the ship tool re-hashed and bound
    (an install gate binds its go to the package identity: name, version and integrity).
    """
    if gate.get("status") != "clear" or gate.get("decision") != "allow":
        return False
    identity = gate.get("identity_sha256") or ""
    if not identity:
        return False
    if gate.get("artefact_sha256") == identity and spoken_go(gate, identity) and verified_ship(gate, identity):
        return True
    for event in _events_after_open(gate):
        payload = event.get("payload") or {}
        if (
            event.get("kind") == "voice.decision"
            and payload.get("intent") == "allow_install"
            and payload.get("accepted") is True
            and payload.get("identity_sha256", payload.get("artefact_sha256")) == identity
        ):
            return True
    return False


def install_refused(gate: dict) -> bool:
    """Blocked is final: the server refuses an allow on a blocked gate. A spoken block closes the session."""
    return release_state(gate) == "refused" and not install_allowed(gate)


# ---------------------------------------------------------------- changed files and the pre-ship re-hash

CHANGE_MAX_FILES = 8
CHANGE_MAX_BYTES = 256 * 1024


def git_show(base_ref: str, path: str) -> str | None:
    """The file at the base ref (its last good version), or None when it is new there."""
    try:
        out = subprocess.run(["git", "show", f"{base_ref}:{path}"], capture_output=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0 or len(out.stdout) > CHANGE_MAX_BYTES:
        return None
    return out.stdout.decode("utf-8", "replace")


def collect_changes(config_files: str, content_files: str, reader: str, rollout: str, base_ref: str) -> list[dict]:
    """Same as ci_release_gate.collect_changes. ValueError fails closed."""
    root = Path(".").resolve()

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
            item = {"path": rel, "kind": kind, "new": read(rel), "last_good": git_show(base_ref, rel) if base_ref else None}
            if kind == "content":
                item["reader"] = read(reader) if reader else None
                item["rollout"] = read(rollout) if rollout else None
            out.append(item)
    if len(out) > CHANGE_MAX_FILES:
        raise ValueError(f"more than {CHANGE_MAX_FILES} changed files")
    return out


CODEOWNERS_PATHS = (".github/CODEOWNERS", "CODEOWNERS", "docs/CODEOWNERS")


def base_codeowners(base_ref: str) -> str:
    """CODEOWNERS from the base branch, the same file GitHub reads. Same as ci_release_gate.base_codeowners.

    Read from base_ref, never from the working tree, so a release cannot add its own author as an approver.
    """
    if not base_ref:
        return ""
    for path in CODEOWNERS_PATHS:
        text = git_show(base_ref, path)
        if text:
            return text
    return ""


def flip_one_bit(path: str) -> None:
    """TEST ONLY (--tamper-test-flip-bit): change one bit of the local artefact before the ship call."""
    data = bytearray(Path(path).read_bytes())
    if not data:
        raise ValueError("artefact is empty")
    data[len(data) // 2] ^= 0x01
    Path(path).write_bytes(bytes(data))
    say(f"TEST: changing one bit of the local artefact before the ship call ({path}, byte {len(data) // 2})")


# ---------------------------------------------------------------- waiting


def wait_release(
    api: str,
    gate_id: str,
    session_id: str,
    digest: str,
    wait_s: float,
    poll_s: float,
    rehash=None,
    tamper=None,
    tamper_pause: float = 0,
) -> int:
    """Poll until BOUND to this digest (0), a refusal (2), or the timeout (3). Calls ship once after the go.

    Before the ship call it re-hashes the artefact (rehash) and sends that digest; the gate refuses a
    different one. tamper and tamper_pause are opt-in TEST hooks for the one-bit test.
    """
    deadline = time.time() + wait_s
    shipped = False
    last = ""
    while time.time() < deadline:
        status, gate = call("GET", f"{api}/api/v1/gates/{urllib.parse.quote(gate_id)}")
        if status != 200:
            if status == 404:
                say("fail closed: the gate is gone (the server may have restarted; state is in memory)")
                return REFUSED_EXIT
            time.sleep(poll_s)
            continue
        state = describe(gate)
        if state != last:
            say("state:", state)
            last = state
        current = gate.get("status")
        if gate.get("artefact_sha256") != digest:
            say("fail closed: the gate's digest changed")
            return REFUSED_EXIT
        if shipped and current in BOUND and verified_ship(gate, digest):
            # OK only after this client re-hashed its own bytes and its ship call was accepted.
            say(f"bound: {current} to {digest}")
            return OK
        if release_state(gate) == "refused":
            say(f"fail closed: gate {current}" + ("" if current in REFUSED else ", session closed"))
            return REFUSED_EXIT
        if gate.get("verdict_pending"):
            time.sleep(poll_s)
            continue
        if not shipped and (spoken_go(gate, digest) or (current in BOUND and verified_ship(gate, digest))):
            shipped = True
            if tamper_pause > 0:
                say(f"TEST: waiting {tamper_pause:g} s before ship so a presenter can change one bit")
                time.sleep(tamper_pause)
            try:
                if tamper is not None:
                    tamper()
                local = rehash() if rehash is not None else digest
            except (OSError, ValueError) as exc:
                say(f"fail closed: could not re-hash the artefact before ship ({exc})")
                return REFUSED_EXIT
            code, body = call(
                "POST",
                f"{api}/api/v1/gates/{urllib.parse.quote(gate_id)}/tools/ship",
                b"",
                {"x-shipgate-voice-session": session_id, "x-shipgate-artefact-sha256": "sha256:" + local},
            )
            if code != 200 or not body.get("accepted"):
                say(f"fail closed: ship tool refused (HTTP {code}) {body.get('reason', '')}".rstrip())
                return REFUSED_EXIT
            continue
        time.sleep(poll_s)
    say(f"fail closed: timed out after {wait_s:g} s waiting for the phone; last state {last or 'unknown'}")
    return TIMEOUT_EXIT


def wait_install(api: str, gate_id: str, wait_s: float, poll_s: float) -> int:
    """Poll until the phone allows (0), blocks or closes (2), or the timeout (3)."""
    deadline = time.time() + wait_s
    last = ""
    while time.time() < deadline:
        status, gate = call("GET", f"{api}/api/v1/gates/{urllib.parse.quote(gate_id)}")
        if status == 404:
            say("fail closed: the gate is gone (the server may have restarted; state is in memory)")
            return REFUSED_EXIT
        if status != 200:
            time.sleep(poll_s)
            continue
        state = describe(gate)
        if state != last:
            say("state:", state)
            last = state
        if install_allowed(gate):
            return OK
        if install_refused(gate):
            if gate.get("status") == "blocked":
                say("blocked on the phone or by the gate. Not installed.")
            else:
                say(f"fail closed: gate {gate.get('status')}, session {(gate.get('session') or {}).get('state') or 'none'}")
            return REFUSED_EXIT
        time.sleep(poll_s)
    say(f"fail closed: timed out after {wait_s:g} s waiting for the phone; last state {last or 'unknown'}")
    return TIMEOUT_EXIT


# ---------------------------------------------------------------- commands


def configured_api() -> str:
    """The gate saved by `shipgate setup`, or ''."""
    try:
        value = json.loads((ship_home() / "config.json").read_text(encoding="utf-8")).get("api_url")
    except (OSError, ValueError, AttributeError):
        return ""
    return value.strip().rstrip("/") if isinstance(value, str) else ""


def _api(args) -> tuple[str, str]:
    api = (args.api or os.environ.get("SHIPGATE_API_URL") or configured_api()).strip().rstrip("/")
    return api, check_api(api)


def _warm_in_background(api: str) -> None:
    """Wake the instance while we build and sign. Needs no secret; failures are ignored."""
    threading.Thread(target=call, args=("POST", f"{api}/api/v1/warm", b""), kwargs={"timeout": 60}, daemon=True).start()


def _healthy(api: str) -> bool:
    status, health = call("GET", f"{api}/api/v1/health")
    if status == 0 and health.get("error") == "SSLCertVerificationError":
        say(f"fail closed: {CERT_HELP}.")
        return False
    if status != 200 or not health.get("ok"):
        say(f"fail closed: gate API unhealthy or unreachable (HTTP {status})")
        return False
    say("gate API:", health.get("provider_label"), "| live_gemini", health.get("live_gemini"))
    return True


def cmd_release(args) -> int:
    api, problem = _api(args)
    if problem:
        say(f"fail closed: {problem}")
        return ERROR
    team, secret = credentials()
    if not secret and not is_loopback(api):
        say("fail closed: no signing key (set SHIPGATE_CI_HMAC_SECRET, or SHIPGATE_TEAM_ID and SHIPGATE_TEAM_KEY)")
        return ERROR
    commit = args.commit or commit_from_env()
    try:
        blob, pinned = load_artefact(args.artefact, args.service, commit)
    except (OSError, ValueError) as exc:
        say(f"fail closed: {exc}")
        return ERROR
    digest = hashlib.sha256(blob).hexdigest()
    if not args.no_warm:
        _warm_in_background(api)
    if not _healthy(api):
        return ERROR
    say("artefact sha256", pinned)
    if pinned != digest:
        say("release manifest sha256", digest, "(the gate binds to this; it pins the artefact above)")
    try:
        changes = collect_changes(args.config_files, args.content_files, args.content_reader, args.content_rollout, args.base_ref)
    except ValueError as exc:
        say(f"fail closed: {exc}")
        return ERROR
    if args.tamper_test_flip_bit and not Path(args.artefact).is_file():
        say("fail closed: the tamper test needs an artefact file")
        return ERROR
    body = {
        "event": "release",
        "repo": args.service,
        "ref": args.ref or os.environ.get("GITHUB_REF") or os.environ.get("CI_COMMIT_REF_NAME") or "",
        "commit_sha": commit,
        "artefact_b64": base64.b64encode(blob).decode(),
        "t0_ci_trigger_ns": time.time_ns(),
    }
    if changes:
        body["changes"] = changes
    # Who may approve: only an owner listed here can say go or widen when the gate runs with paired phones.
    owners = base_codeowners(args.base_ref)
    if owners:
        body["codeowners"] = owners
        say(f"approvers: CODEOWNERS from {args.base_ref}")
    else:
        say(
            f"note: no CODEOWNERS at {args.base_ref} ({', '.join(CODEOWNERS_PATHS)}). If the gate needs a paired "
            "phone, nobody can approve this release: commit a CODEOWNERS to the base branch, or point --base-ref at it."
        )
    if args.sandbox:
        body["sandbox_expected"] = True
    run_url = run_url_from_env()
    if run_url:
        body["run_url"] = run_url
    raw = json.dumps(body).encode()
    headers = {"x-shipgate-signature": sign(secret, raw)} if secret else {}
    if team:
        headers["x-shipgate-team"] = team
    # Opening runs registry and advisory reads and may cold start the instance: allow 120 s.
    status, gate = call("POST", f"{api}/api/v1/ci/webhook", raw, headers, timeout=120)
    if status != 200:
        detail = gate.get("detail") if isinstance(gate.get("detail"), str) else ""
        say(f"fail closed: webhook refused (HTTP {status}) {detail}".rstrip())
        return REFUSED_EXIT if status in {400, 401, 403, 409} else ERROR
    gate_id = gate.get("id") or ""
    session_id = gate.get("session_id") or ""
    if not gate_id or gate.get("artefact_sha256") != digest:
        say("fail closed: the gate's digest differs from the artefact sent")
        return REFUSED_EXIT
    phone, console = links(api, gate_id)
    say("gate id", gate_id + (f" (team {gate.get('team')})" if gate.get("team") else ""))
    say("phone  ", phone)
    say("console", console)
    _write_outputs({"gate_id": gate_id, "session_id": session_id, "digest": digest, "phone_url": phone, "console_url": console})
    if args.open_only:
        say("opened; held. Nothing ships without a spoken go.")
        return OK
    say("held. Open the phone link, give a reason, then say go. Nothing ships without it.")
    def rehash() -> str:
        blob_now, _ = load_artefact(args.artefact, args.service, commit)
        return hashlib.sha256(blob_now).hexdigest()

    return wait_release(
        api,
        gate_id,
        session_id,
        digest,
        args.wait,
        args.poll,
        rehash=rehash,
        tamper=(lambda: flip_one_bit(args.artefact)) if args.tamper_test_flip_bit else None,
        tamper_pause=args.tamper_test_seconds,
    )


def _write_outputs(values: dict) -> None:
    """GitHub Actions step outputs, when running there. Never includes a secret."""
    out = os.environ.get("GITHUB_OUTPUT")
    if not out:
        return
    with open(out, "a", encoding="utf-8") as handle:
        for key, value in values.items():
            handle.write(f"{key}={value}\n")


def split_spec(spec: str) -> tuple[str, str]:
    """'name@1.2.3' or '@scope/name@1.2.3' to (name, version). Version '' when not pinned."""
    spec = spec.strip()
    head, sep, version = spec.rpartition("@")
    if not sep or not head or head == "@" * len(head):
        return spec, ""
    return head, version


# npm 10 prints the dry-run tree as text lines ("add <name> <version>", "change <name> <old> => <new>")
# before a JSON summary that only holds counts. Same parse as the install-guard shim.
NPM_ADD_LINE = re.compile(r"^\s*(?:add|change) (\S+) (?:\S+ => )?(\S+)\s*$", re.M)
DRY_RUN_FLAGS = ("--dry-run", "--json", "--ignore-scripts")


def dry_run_packages(npm: str, spec: str, npm_args: list[str]) -> tuple[list[dict], str]:
    """([{name, version}], "") for what npm would add, or ([], problem). Runs no install scripts."""
    argv = [npm, "install", spec, *[arg for arg in npm_args if arg not in DRY_RUN_FLAGS], *DRY_RUN_FLAGS]
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [], f"could not run the npm dry run ({type(exc).__name__})"
    text = f"{done.stdout or ''}\n{done.stderr or ''}"
    cut = min((i for i in (text.find("{"), text.find("[")) if i != -1), default=-1)
    try:
        summary = json.loads(text[cut:]) if cut != -1 else None
    except ValueError:
        summary = None
    if done.returncode != 0 or summary is None:
        return [], "npm dry run did not resolve a package tree"
    lines = list(NPM_ADD_LINE.finditer(done.stdout or ""))
    added = [{"name": m[1], "version": m[2]} for m in lines]
    try:
        count = int(summary.get("added") or 0) if isinstance(summary, dict) else 0
    except (TypeError, ValueError):
        return [], "npm dry run gave an unreadable added count"
    adds = sum(1 for m in lines if m[0].strip().startswith("add "))
    if adds < count:
        # Every package npm adds must be checked; a partial parse is not enough.
        return [], f"npm dry run listed only {adds} of {count} added packages"
    return added, ""


# ---------------------------------------------------------------- install snapshot, re-check and restore

SNAP_ROOT = ".shipgate"
GATE_ID = re.compile(r"g_[0-9a-f]{12}")  # engine._gid("g_"): ids name snapshot folders, so nothing else is used
RESOLVED_MARK = ".resolved"
UNTRACKED_MARK = ".untracked"
SNAP_FILES = ("package.json", "package-lock.json")
RESTORED_MARK = ".restored"


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def lock_pairs(raw: bytes) -> list[dict]:
    """[{name, version}] from an npm 7+ package-lock.json ("packages" map). Links and the root are skipped."""
    packages = json.loads(raw).get("packages") or {}
    out = []
    for key, entry in packages.items():
        if "node_modules/" not in key or not isinstance(entry, dict) or entry.get("link") or not entry.get("version"):
            continue
        out.append({"name": key.rsplit("node_modules/", 1)[1], "version": str(entry["version"])})
    return out


def signed_post(api: str, path: str, body: dict, timeout: float = 60) -> tuple[int, dict]:
    """POST a body signed like the CI webhook (team key or shared key). Unsigned only when no key is set:
    the server accepts that on loopback alone."""
    raw = json.dumps(body).encode()
    team, secret = credentials()
    headers = {}
    if secret:
        headers["x-shipgate-signature"] = sign(secret, raw)
        if team:
            headers["x-shipgate-team"] = team
    return call("POST", f"{api}{path}", raw, headers, timeout=timeout)


def take_snapshot(gate_id: str, api: str = "") -> tuple[Path | None, dict]:
    """Copy package.json and package-lock.json to .shipgate/pre-<gate_id>/ before npm runs. (dir, {file: sha256})."""
    here = Path.cwd()
    if not GATE_ID.fullmatch(gate_id or ""):
        say("the gate id is not a Ship Gate id: no snapshot, so Ship Gate cannot roll this install back.")
        return None, {}
    if api and not is_loopback(api) and not credentials()[1]:
        say("no signing key: no snapshot, so Ship Gate cannot re-check or roll this install back. "
            "Set SHIPGATE_CI_HMAC_SECRET, or SHIPGATE_TEAM_ID and SHIPGATE_TEAM_KEY.")
        return None, {}
    if not all((here / name).is_file() for name in SNAP_FILES):
        say("no package.json and package-lock.json here: no snapshot, so Ship Gate cannot roll this install back.")
        return None, {}
    snap = here / SNAP_ROOT / f"pre-{gate_id}"
    try:
        snap.mkdir(parents=True, exist_ok=False)
        hashes = {}
        for name in SNAP_FILES:
            data = (here / name).read_bytes()
            (snap / name).write_bytes(data)
            hashes[name] = hashlib.sha256(data).hexdigest()
    except OSError as exc:
        say(f"could not snapshot the project ({type(exc).__name__}): Ship Gate cannot roll this install back.")
        return None, {}
    return snap, hashes


def report_installed(api: str, gate_id: str, hashes: dict, snap: Path) -> None:
    """Tell the gate what npm installed, so a later re-check can call the phone and a rollback can check the snapshot.

    When the gate does not record it, the install already ran but is not tracked: mark the snapshot untracked (kept,
    never deleted) so later re-checks skip it instead of refusing every install after it."""
    try:
        raw = (Path.cwd() / "package-lock.json").read_bytes()
        pairs = lock_pairs(raw)
    except (OSError, ValueError, AttributeError) as exc:
        why = f"package-lock.json unreadable, {type(exc).__name__}"
    else:
        body = {"lockfile_sha256": hashlib.sha256(raw).hexdigest(), "packages": pairs, "snapshot": hashes}
        status, _reply = signed_post(api, f"/api/v1/gates/{gate_id}/install/installed", body)
        if status == 200:
            return
        why = str(status)
    try:
        (snap / UNTRACKED_MARK).write_text(why + "\n", encoding="utf-8")
    except OSError:
        pass  # without the mark the next re-check asks the gate, which refuses: held, with the --resolved hint
    say(f"This install is not re-checked: the server did not record it ({why}).")


def resolve_hint(gate_id: str) -> str:
    return f"When you have dealt with it by hand, run: shipgate recheck --resolved {gate_id}"


def restore_snapshot(snap: Path, gate: dict, npm: str) -> int:
    """Put back the snapshot the gate recorded, then npm ci. Holds and restores nothing unless every hash matches."""
    installed = gate.get("installed") or {}
    want = installed.get("snapshot") or {}
    here = Path.cwd()
    gate_id = snap.name[len("pre-") :]
    problem = ""
    saved: dict[str, bytes] = {}
    for name in SNAP_FILES:
        # Read each file once: the bytes hashed are the bytes written back.
        try:
            saved[name] = (snap / name).read_bytes()
        except OSError:
            problem = f"the snapshot of {name} is missing"
            break
        if not want.get(name) or hashlib.sha256(saved[name]).hexdigest() != want.get(name):
            problem = f"the snapshot of {name} does not match the hash the gate recorded"
            break
    if not problem:
        lock = here / "package-lock.json"
        if not lock.is_file() or sha256_file(lock) != installed.get("lockfile_sha256"):
            problem = "package-lock.json changed since the install, and restoring would lose that change"
    if problem:
        say(f"held: gate {gate_id}: {problem}. Nothing was restored. Snapshot folder: {snap}")
        say(resolve_hint(gate_id))
        return REFUSED_EXIT
    try:
        # Keep what is replaced, next to the snapshot. Exclusive create: never overwrite an earlier copy.
        for name in SNAP_FILES:
            if (here / name).is_file():
                with open(snap / f"replaced-{name}", "xb") as handle:
                    handle.write((here / name).read_bytes())
        for name in SNAP_FILES:
            (here / name).write_bytes(saved[name])
        (snap / RESTORED_MARK).write_text(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()) + "\n", encoding="utf-8")
    except OSError as exc:
        say(f"held: gate {gate_id}: could not restore ({type(exc).__name__}). Check {snap} by hand.")
        say(resolve_hint(gate_id))
        return ERROR
    say("restored package.json and package-lock.json from before the install. Running npm ci.")
    try:
        code = subprocess.call([npm, "ci"])
    except OSError as exc:
        say(f"could not run {npm} ci ({type(exc).__name__}). Run it by hand.")
        return ERROR
    if code != 0:
        say(f"npm ci failed (exit {code}). The files are restored; run npm ci again.")
    return code


def wait_rollback(api: str, gate_id: str, snap: Path, wait_s: float, poll_s: float, npm: str) -> int:
    """After a re-check call: restore on rolled back. Anything else keeps the install and says so."""
    deadline = time.time() + wait_s
    while time.time() < deadline:
        status, gate = call("GET", f"{api}/api/v1/gates/{urllib.parse.quote(gate_id)}")
        if status == 200 and gate.get("status") == "rolled_back":
            return restore_snapshot(snap, gate, npm)
        if status == 200 and gate.get("status") != "installed":
            say(f"gate {gate.get('status')}: nothing restored.")
            return REFUSED_EXIT
        time.sleep(poll_s)
    say(f"still waiting on the phone after {wait_s:g} s. Run shipgate recheck again.")
    return TIMEOUT_EXIT


def recheck_installs(api: str, wait_s: float, poll_s: float, npm: str) -> int:
    """Ask the gate to re-check each install snapshotted here. 0 when nothing needs attention."""
    root = Path.cwd() / SNAP_ROOT
    code = OK
    if root.is_symlink():
        say(f"{root} is a symlink: not re-checked.")
        return ERROR
    for snap in sorted(root.glob("pre-*")) if root.is_dir() else []:
        gate_id = snap.name[len("pre-") :]
        if snap.is_symlink() or not snap.is_dir() or not GATE_ID.fullmatch(gate_id):
            continue
        if any((snap / mark).exists() for mark in (RESTORED_MARK, RESOLVED_MARK, UNTRACKED_MARK)):
            continue
        status, result = signed_post(api, f"/api/v1/gates/{gate_id}/install/recheck", {})
        if status == 404:
            say(f"re-check {gate_id}: the gate is gone (state is in memory); not re-checked.")
            continue
        if status != 200:
            say(f"re-check {gate_id}: {result.get('detail') or f'HTTP {status}'}. Not re-checked.")
            say(resolve_hint(gate_id))
            code = code or ERROR
            continue
        if result.get("alerted"):
            phone, _console = links(api, gate_id)
            say(f"re-check {gate_id}: OSV lists a new problem. The phone is asking to roll it back; silence rolls it back.")
            say("phone  ", phone)
            done = wait_rollback(api, gate_id, snap, wait_s, poll_s, npm)
            code = code or done
        elif result.get("status") == "rolled_back":
            _status, gate = call("GET", f"{api}/api/v1/gates/{urllib.parse.quote(gate_id)}")
            done = restore_snapshot(snap, gate, npm)
            code = code or done
    return code


def mark_resolved(gate_id: str) -> int:
    """The person dealt with a held install by hand. Mark its snapshot handled here and log it. Deletes nothing."""
    snap = Path.cwd() / SNAP_ROOT / f"pre-{gate_id}"
    if not GATE_ID.fullmatch(gate_id) or snap.is_symlink() or not snap.is_dir():
        say(f"no snapshot for gate {gate_id!r} here. Nothing changed.")
        return ERROR
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    (snap / RESOLVED_MARK).write_text(f"{stamp} resolved by hand\n", encoding="utf-8")
    with open(Path.cwd() / SNAP_ROOT / "resolved.log", "a", encoding="utf-8") as log:
        log.write(f"{stamp} {gate_id} resolved by hand; snapshot kept at {snap}\n")
    say(f"marked {gate_id} resolved by hand. Its snapshot stays at {snap}. Re-check no longer covers it.")
    return OK


def cmd_recheck(args) -> int:
    if args.resolved:
        return mark_resolved(args.resolved)
    api, problem = _api(args)
    if problem:
        say(f"fail closed: {problem}")
        return ERROR
    if not _healthy(api):
        return ERROR
    return recheck_installs(api, args.wait, args.poll, args.npm)


def cmd_install(args) -> int:
    api, problem = _api(args)
    if problem:
        say(f"fail closed: {problem}")
        return ERROR
    if any("npm:" in item for item in [args.package, *args.npm_args]):
        # x@npm:y installs y under the name x; the gate would check the wrong package.
        say("fail closed: npm alias specs (name@npm:other) are not checked here. Install the real package name. Not installed.")
        return ERROR
    name, version = split_spec(args.package)
    proxy = registry_mode(api)
    if (args.package or not proxy) and (not name or not version or any(ch in version for ch in "^~*<> |")):
        say("fail closed: pin an exact version, for example: shipgate install left-pad@1.3.0")
        return ERROR
    if not args.no_warm:
        _warm_in_background(api)
    if not _healthy(api):
        return ERROR
    if recheck_installs(api, args.wait, args.poll, args.npm) != OK:
        say(f"an earlier install needs attention first. Not installed: {name}@{version}")
        return REFUSED_EXIT
    if proxy:
        return proxy_install(api, args, f"{name}@{version}" if args.package else "")
    dependencies, problem = dry_run_packages(args.npm, f"{name}@{version}", args.npm_args)
    if problem:
        say(f"fail closed: {problem}. Not installed.")
        return ERROR
    body: dict = {}
    if args.facts:
        # Package facts you already resolved (publish time, integrity, scripts...). Untrusted data to the
        # gate; missing facts fail closed there. Name and version always come from the command line.
        try:
            facts = json.loads(Path(args.facts).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            say(f"fail closed: --facts is not a readable JSON file ({type(exc).__name__})")
            return ERROR
        if not isinstance(facts, dict):
            say("fail closed: --facts must hold a JSON object")
            return ERROR
        body.update(facts)
    body.update(
        {
            "ecosystem": "npm",
            "phase": "install",
            "package_name": name,
            "version": version,
            "requested_by": "shipgate-cli",
            "laptop": laptop_label(),
            "command": f"npm install {name}@{version}",
            "dependencies": dependencies,
        }
    )
    # The gate reads npm, OSV.dev and the tarball when no facts are sent, and may cold start: allow 120 s.
    # Signed when a key is set, so a team (or trial) key scopes the gate to that team's phone.
    status, report = signed_post(api, "/api/v1/preinstall", body, timeout=120)
    gate_id = report.get("gate_id") if status == 200 else ""
    if not gate_id:
        say(f"fail closed: the gate did not open (HTTP {status})")
        return ERROR
    phone, console = links(api, gate_id)
    # The gate's own process notes (route, saved reason, "a check held") are not package risks; keep them off the
    # terminal so the person reads only what is wrong with the package. The console shows them all.
    process = {
        str(check.get("reason") or "")
        for check in (report.get("checks") or [])
        if isinstance(check, dict) and str(check.get("name") or "").lower() in {"route", "saved reason", "undecided"}
    }
    reasons = [str(reason) for reason in (report.get("reasons") or []) if str(reason).strip() and str(reason) not in process]
    say(f"checks for {name}@{version}: {report.get('decision')}")
    for reason in reasons[:8]:
        say("  -", reason[:200])
    say("gate id", gate_id)
    if report.get("status") == "blocked" or report.get("decision") == "block":
        # A blocked gate is final: the server refuses any allow on it, so there is nothing to answer.
        first = (reasons[0] if reasons else "a check blocked it").rstrip(". ")
        first = first[: -len("Blocked")].rstrip(". ") if first.endswith("Blocked") else first
        say("console", console)
        say(f"blocked: {first}. Not installed.")
        return REFUSED_EXIT
    say("phone  ", phone)
    say("console", console)
    say("held. Open the phone link, give a reason, then say go (or block). Nothing installs without it.")
    code = wait_install(api, gate_id, args.wait, args.poll)
    if code != OK:
        say(f"not installed: {name}@{version}")
        return code
    # npm resolves the tree again on the real install. Install only the tree the gate checked.
    again, problem = dry_run_packages(args.npm, f"{name}@{version}", args.npm_args)
    pairs = lambda tree: {(item["name"], item["version"]) for item in tree}  # noqa: E731
    if problem or pairs(again) != pairs(dependencies):
        say(f"refused: the package tree changed since it was checked{f' ({problem})' if problem else ''}. Not installed. Run shipgate install again.")
        return REFUSED_EXIT
    say(f"allowed on the phone: {name}@{version}. Running npm install.")
    say("Install scripts will now run.")
    snap, hashes = take_snapshot(gate_id, api)
    try:
        code = subprocess.call([args.npm, "install", f"{name}@{version}", *args.npm_args])
    except OSError as exc:
        say(f"fail closed: could not run {args.npm} ({type(exc).__name__})")
        return ERROR
    if code == 0 and snap is not None:
        report_installed(api, gate_id, hashes, snap)
    return code


def cmd_status(args) -> int:
    api, problem = _api(args)
    if problem:
        say(f"fail closed: {problem}")
        return ERROR
    status, gate = call("GET", f"{api}/api/v1/gates/{urllib.parse.quote(args.gate_id)}")
    if status != 200:
        say(f"gate not found or unreachable (HTTP {status})")
        return ERROR
    if args.json:
        print(json.dumps({k: gate.get(k) for k in ("id", "kind", "repo", "status", "decision", "artefact_sha256", "team")}, indent=2))
        return OK
    phone, console = links(api, gate.get("id") or args.gate_id)
    say("gate   ", gate.get("id"), f"({gate.get('kind')}, {gate.get('repo')})")
    say("state  ", describe(gate))
    say("digest ", gate.get("artefact_sha256"))
    if gate.get("team"):
        say("team   ", gate.get("team"))
    digest = gate.get("artefact_sha256") or ""
    say("bound  ", "yes" if gate.get("status") in BOUND and verified_ship(gate, digest) else "no")
    say("phone  ", phone)
    say("console", console)
    return OK


def cmd_warm(args) -> int:
    api, problem = _api(args)
    if problem:
        say(f"fail closed: {problem}")
        return ERROR
    status, body = call("POST", f"{api}/api/v1/warm", b"", timeout=60)
    say(f"warm: HTTP {status}")
    return OK if status == 200 else ERROR


REPO_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}")


def cmd_ping(args) -> int:
    """The CI connection test: send one signed hello so setup can see the pipeline reach the gate."""
    api, problem = _api(args)
    if problem:
        say(f"fail closed: {problem}")
        return ERROR
    repo = (args.repo or os.environ.get("GITHUB_REPOSITORY") or "").strip()
    if not REPO_RE.fullmatch(repo) or repo.split("/", 1)[1] in {".", ".."}:
        say("fail closed: --repo must look like owner/name")
        return ERROR
    team, secret = credentials()
    if not secret:
        say("fail closed: no signing secret (set SHIPGATE_CI_HMAC_SECRET, or SHIPGATE_TEAM_ID and SHIPGATE_TEAM_KEY)")
        return ERROR
    raw = json.dumps({"repo": repo}).encode()
    headers = {"x-shipgate-signature": sign(secret, raw)}
    if team:
        headers["x-shipgate-team"] = team
    status, _body = call("POST", f"{api}/api/v1/setup/ci-ping", raw, headers, timeout=60)
    if status == 200:
        say(f"Ship Gate heard this pipeline ({repo}).")
        return OK
    reasons = {
        401: "the signing secret does not match the server",
        429: "rate limited, try again in a minute",
        400: "the server did not accept the repo name",
        0: "the gate is unreachable",
    }
    say(f"fail closed: {reasons.get(status, f'ping refused (HTTP {status})')}")
    return ERROR


# ---------------------------------------------------------------- laptop install: setup, guard, uninstall

BIN_LINE = 'export PATH="$HOME/.shipgate/bin:$PATH"  # added by shipgate'
GUARD_LINE = 'export PATH="$HOME/.shipgate/guard/bin:$PATH"  # added by shipgate guard on'
# Windows puts the machine PATH (where Node's installer puts npm) before the user PATH, so the user PATH entry
# alone never wins. New PowerShell windows get the guard first from this profile line.
PS_LINE = '$env:Path = "$HOME\\.shipgate\\guard\\bin;" + $env:Path  # added by shipgate guard on'
IS_WINDOWS = os.name == "nt"


def ship_home() -> Path:
    return Path.home() / ".shipgate"


def confirm(question: str, yes: bool) -> bool:
    """True with --yes, or when a person at a terminal says yes. Never True without a terminal to ask in."""
    if yes:
        return True
    try:
        if not sys.stdin.isatty():
            return False
        return input(f"{question} [y/N] ").strip().lower() in {"y", "yes"}
    except (EOFError, OSError, ValueError):
        return False


def profile_path() -> Path:
    shell = Path(os.environ.get("SHELL") or "").name
    if shell == "zsh":
        return Path.home() / ".zshrc"
    if shell == "bash":
        return Path.home() / (".bash_profile" if sys.platform == "darwin" else ".bashrc")
    return Path.home() / ".profile"


def path_where() -> str:
    return "your user PATH" if IS_WINDOWS else str(profile_path())


def _profile_text(path: Path) -> str:
    # surrogateescape keeps any byte as it was, so taking the line out restores the file exactly.
    return path.read_bytes().decode("utf-8", "surrogateescape") if path.exists() else ""


def _win_user_path(folder: str, add: bool | None) -> bool:
    """add None: is folder on the user PATH. Else add it first or take it out; True when that changed it."""
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
        try:
            value, kind = winreg.QueryValueEx(key, "Path")
        except FileNotFoundError:
            value, kind = "", winreg.REG_EXPAND_SZ
        parts = value.split(";") if value else []
        if add is None or add == (folder in parts):
            return folder in parts if add is None else False
        new = ";".join([folder, *parts]) if add else ";".join(p for p in parts if p != folder)
        winreg.SetValueEx(key, "Path", 0, kind, new)
    import ctypes

    # Tell open programs the environment changed (WM_SETTINGCHANGE), so a new terminal sees the PATH.
    ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Environment", 0x0002, 5000, None)
    return True


def path_has(line: str, folder: Path) -> bool:
    if IS_WINDOWS:
        return _win_user_path(str(folder), None)
    return line in _profile_text(profile_path()).splitlines()


def path_edit(line: str, folder: Path, add: bool) -> bool:
    """Add the line at the end of the profile (or folder first on the user PATH), or take exactly that out again."""
    if IS_WINDOWS:
        return _win_user_path(str(folder), add)
    return line_edit(profile_path(), line, add)


def line_edit(path: Path, line: str, add: bool) -> bool:
    """Append "\\n<line>\\n", or take exactly that out again, so the file comes back byte for byte."""
    text = _profile_text(path)
    block = "\n" + line + "\n"
    if add:
        if line in text.splitlines():
            return False
        new = text + block
    elif block in text:
        new = text.replace(block, "", 1)
    elif text.startswith(line + "\n"):
        new = text[len(line) + 1 :]
    else:
        return False
    created = ship_home() / "created-files"
    made = created.read_text(encoding="utf-8").splitlines() if created.is_file() else []
    if add and not path.exists():
        # Remember the file was ours, so taking the line out deletes it instead of leaving it empty.
        created.parent.mkdir(parents=True, exist_ok=True)
        created.write_text("\n".join([*made, str(path)]) + "\n", encoding="utf-8")
    if not add and not new and str(path) in made:
        path.unlink()
        created.write_text("".join(f"{m}\n" for m in made if m != str(path)), encoding="utf-8")
        return True
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(new.encode("utf-8", "surrogateescape"))
    return True


def documents_dir() -> Path:
    """The Documents folder PowerShell keeps its profiles in (it may be redirected, for example to OneDrive)."""
    if IS_WINDOWS:
        try:
            import ctypes

            buf = ctypes.create_unicode_buffer(1024)
            if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0 and buf.value:  # CSIDL_PERSONAL
                return Path(buf.value)
        except (AttributeError, OSError):
            pass
    return Path.home() / "Documents"


def ps_profiles() -> list[tuple[str, Path]]:
    """$PROFILE.CurrentUserAllHosts for PowerShell 7 (pwsh) and Windows PowerShell 5.1."""
    docs = documents_dir()
    return [("pwsh", docs / "PowerShell" / "profile.ps1"), ("powershell", docs / "WindowsPowerShell" / "profile.ps1")]


def _run_ps(exe: str, command: str, profile: bool = True) -> str:
    """Run one command in a new PowerShell. Its output, or '' when it did not run (fail closed: '' is never the guard)."""
    try:
        out = subprocess.run([exe, "-NoLogo", *([] if profile else ["-NoProfile"]), "-Command", command],
                             capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return ""
    return (out.stdout or "").strip() if out.returncode == 0 else ""


def windows_npm_check(guard_bin: Path) -> tuple[bool, list[tuple[str, str]], list[str]]:
    """Ask a new PowerShell window which npm it runs. (any shell uses the guard, [(shell, npm)], plain lines)."""
    found, lines = [], []
    for exe, _profile in ps_profiles():
        if not shutil.which(exe):
            continue
        npm = _run_ps(exe, "(Get-Command npm -ErrorAction SilentlyContinue).Source").splitlines()
        npm = npm[-1].strip() if npm else ""
        found.append((exe, npm))
        if npm and _same_folder(Path(npm).parent, guard_bin):
            lines.append(f"ok   npm now asks the gate first in new {exe} windows")
        elif npm:
            lines.append(f"not on in {exe}: a new window still runs {npm}, because {os.path.dirname(npm)} comes first on the PATH there")
        else:
            lines.append(f"not on in {exe}: a new window did not report an npm")
    lines.append("cmd.exe windows: Windows puts the machine PATH before your user PATH, so cmd.exe may still run the real npm")
    return any(npm and _same_folder(Path(npm).parent, guard_bin) for _exe, npm in found), found, lines


SHELL_NAMES = {"pwsh": "PowerShell 7", "powershell": "Windows PowerShell"}


def _and(names: list[str]) -> str:
    return " and ".join(names) if len(names) < 3 else ", ".join(names[:-1]) + " and " + names[-1]


def windows_headline(found: list[tuple[str, str]], guard_bin: Path) -> str:
    """'guard on for X. Y and cmd.exe still run the real npm.' naming every shell, or '' when none is guarded."""
    guarded = [SHELL_NAMES[e] for e, npm in found if npm and _same_folder(Path(npm).parent, guard_bin)]
    if not guarded:
        return ""
    rest = [SHELL_NAMES[e] for e, npm in found if SHELL_NAMES[e] not in guarded] + ["cmd.exe"]
    return f"guard on for {_and(guarded)}. {_and(rest)} still {'runs' if len(rest) == 1 else 'run'} the real npm."


def ps_profile_lines(add: bool) -> list[str]:
    """Add or remove PS_LINE in each PowerShell profile. A shell whose policy stops profiles is left alone."""
    notes = []
    for exe, profile in ps_profiles():
        if add and shutil.which(exe):
            policy = _run_ps(exe, "Get-ExecutionPolicy", profile=False)
            if policy in {"Restricted", "AllSigned"}:
                notes.append(f"note {exe}: the execution policy is {policy}, so its profile does not run; {profile} not changed")
                continue
        if line_edit(profile, PS_LINE, add):
            notes.append(f"ok   {'added the guard line to' if add else 'removed the guard line from'} {profile}")
    return notes


def path_manual(line: str, folder: Path) -> str:
    if IS_WINDOWS:
        return (
            "run this in PowerShell: [Environment]::SetEnvironmentVariable(\"Path\", "
            f"\"{folder};\" + [Environment]::GetEnvironmentVariable(\"Path\", \"User\"), \"User\")"
        )
    return f"add this line to {profile_path()}:\n  {line}"


def path_step(line: str, folder: Path, question: str, yes: bool) -> bool:
    if path_has(line, folder):
        say(f"ok   {folder} is already on your PATH ({path_where()})")
        return True
    if confirm(f"{question}? This changes {path_where()}.", yes):
        path_edit(line, folder, True)
        say(f"ok   added {folder} to {path_where()}. Open a new terminal to use it.")
        return True
    say(f"Not changed. To do it yourself, {path_manual(line, folder)}")
    return False


def write_launchers(home: Path) -> None:
    """bin/shipgate (sh) or bin/shipgate.cmd, and the guard's npm and npx next to npm.js and npx.js."""
    me, py = Path(__file__).resolve(), sys.executable
    guard_bin = home / "guard" / "bin"
    tools = [tool for tool in ("npm", "npx") if (guard_bin / f"{tool}.js").is_file()]
    if IS_WINDOWS:
        (home / "bin" / "shipgate.cmd").write_text(f'@"{py}" "{me}" %*\r\n', encoding="utf-8")
        for tool in tools:
            (guard_bin / f"{tool}.cmd").write_text(f'@node "%~dp0{tool}.js" %*\r\n', encoding="utf-8")
        return
    files = [(home / "bin" / "shipgate", f"exec {shlex.quote(py)} {shlex.quote(str(me))} \"$@\"")]
    files += [(guard_bin / tool, f"exec node {shlex.quote(str(guard_bin / (tool + '.js')))} \"$@\"") for tool in tools]
    for path, command in files:
        path.write_text(f"#!/bin/sh\n{command}\n", encoding="utf-8")
        path.chmod(0o755)


def cmd_setup(args) -> int:
    api = args.api_url.strip().rstrip("/")
    problem = check_api(api)
    if problem:
        say(f"fail closed: {problem.replace('SHIPGATE_API_URL', '--api-url')}")
        return ERROR
    home = ship_home()
    (home / "bin").mkdir(parents=True, exist_ok=True)
    # Only the address. Keys come from your environment (SHIPGATE_CI_HMAC_SECRET or SHIPGATE_TEAM_KEY), never a file.
    (home / "config.json").write_text(json.dumps({"api_url": api}, indent=2) + "\n", encoding="utf-8")
    write_launchers(home)
    say(f"ok   gate {api} saved in {home / 'config.json'} (no key is saved)")
    if args.path:
        path_step(BIN_LINE, home / "bin", "Add the shipgate command to your PATH", args.yes)
    return OK


def _same_folder(a: Path, b: Path) -> bool:
    return os.path.normcase(str(a.resolve())) == os.path.normcase(str(b.resolve()))


def cmd_guard(args) -> int:
    home = ship_home()
    guard_bin = home / "guard" / "bin"
    installed = (guard_bin / "npm.js").is_file()
    if args.action == "status" and IS_WINDOWS:
        # Asks a new PowerShell window, which loads the profile: what a person will actually get.
        on, found, lines = windows_npm_check(guard_bin)
        if on:
            say(windows_headline(found, guard_bin))
        else:
            say(f"guard off: npm is {(found[0][1] if found else '') or 'not found'} in a new PowerShell window")
        for line in lines:
            say(line)
        if not installed:
            say("guard files are not installed; run the installer from your gate")
        send_heartbeat(_api(args)[0], "on" if on else "off")
        return OK
    if args.action == "status":
        npm = shutil.which("npm") or ""
        on = bool(npm) and _same_folder(Path(npm).parent, guard_bin)
        send_heartbeat(_api(args)[0], "on" if on else "off")
        say(f"guard {'on' if on else 'off'}: npm is {npm or 'not found'}")
        say(f"PATH line {'present' if path_has(GUARD_LINE, guard_bin) else 'not set'} ({path_where()})")
        if not installed:
            say("guard files are not installed; run the installer from your gate")
        return OK
    if args.action == "off":
        changed = path_edit(GUARD_LINE, guard_bin, False)
        say(f"guard off: {'removed the PATH line from' if changed else 'no PATH line was in'} {path_where()}. Open a new terminal.")
        for note in ps_profile_lines(False) if IS_WINDOWS else []:
            say(note)
        return OK
    if not installed:
        say("fail closed: the guard is not installed. Run the installer from your gate first (curl -fsSL <gate>/install.sh | sh)")
        return ERROR
    write_launchers(home)
    question = "Put the Ship Gate npm guard first on your PATH" + (" and in your PowerShell profiles" if IS_WINDOWS else "")
    if not path_step(GUARD_LINE, guard_bin, question, args.yes):
        return ERROR
    if not IS_WINDOWS:
        say("guard on: in a new terminal, npm install and npx ask the gate first.")
        send_heartbeat(_api(args)[0], "on")
        return OK
    for note in ps_profile_lines(True):
        say(note)
    on, _found, lines = windows_npm_check(guard_bin)
    for line in lines:
        say(line)
    if on:
        say(windows_headline(_found, guard_bin))
        send_heartbeat(_api(args)[0], "on")
        return OK
    say("fail closed: a new PowerShell window does not run the guard yet (see above). shipgate guard off undoes this.")
    return ERROR


# ---------------------------------------------------------------- registry proxy (npm)

NPMRC_MARK = "# added by shipgate registry on"
NPMRC_KEYS = ("registry=", "//", "cache=", "audit=")  # the lines after the mark, in order
LAPTOP_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,39}")  # the server's registry_proxy.LAPTOP


def laptop_label() -> str:
    """The hostname's first label, other characters made '-', at most 40. Only a label, never auth."""
    return re.sub(r"[^A-Za-z0-9-]", "-", socket.gethostname().split(".")[0])[:40]


def send_heartbeat(api: str, guard: str) -> None:
    """Tell the gate this laptop's guard state for its Laptops panel. Best effort and silent: it never changes an
    install. Registry mode wins: npm then downloads through the gate whatever the guard says."""
    if not api or check_api(api):
        return
    try:
        signed_post(api, "/api/v1/laptops/heartbeat", {"laptop": laptop_label(), "guard": "proxy" if registry_mode(api) else guard}, timeout=5)
    except Exception:
        pass


def registry_token(team: str, key: str, laptop: str) -> str:
    """The same bytes as the server's registry_proxy.token_for. It holds a signature, never the key."""
    team = team or "shared"
    return f"sgr1.{team}.{laptop}." + hmac.new(key.encode(), f"registry|{team}|{laptop}".encode(), hashlib.sha256).hexdigest()


def npmrc_path() -> Path:
    return Path.home() / ".npmrc"


def npmrc_lines(api: str, token: str) -> list[str]:
    nerf = api.split("://", 1)[1]  # host:port (and any path), how npm scopes a token to one registry
    return [f"registry={api}/registry/npm/", f"//{nerf}/registry/npm/:_authToken={token}"]


def _npmrc_value(prefix: str) -> str:
    """The last value in ~/.npmrc of the line that starts with prefix, else ''."""
    values = [line[len(prefix) :].strip() for line in _profile_text(npmrc_path()).splitlines() if line.startswith(prefix)]
    return values[-1] if values else ""


def registry_mode(api: str) -> bool:
    """True when ~/.npmrc points npm at this gate's registry."""
    return bool(api) and _npmrc_value("registry=") == f"{api}/registry/npm/"


def _npmrc_block(text: str) -> str:
    """The block registry on wrote (mark plus its lines), exactly as it is in the file; '' when absent or edited."""
    start = text.find(NPMRC_MARK + "\n")
    if start == -1 or (start and text[start - 1] != "\n"):
        return ""
    lines = text[start:].split("\n")[: 1 + len(NPMRC_KEYS)]
    if len(lines) <= len(NPMRC_KEYS) or not all(line.startswith(key) for line, key in zip(lines[1:], NPMRC_KEYS)):
        return ""
    return "\n".join(lines)


def cmd_registry(args) -> int:
    path = npmrc_path()
    api, problem = _api(args)
    if args.action == "status":
        npm = shutil.which("npm")
        url = ""
        if npm:
            try:
                url = subprocess.run([npm, "config", "get", "registry"], capture_output=True, text=True, timeout=30).stdout.strip()
            except (OSError, subprocess.TimeoutExpired):
                url = ""
        url = url or _npmrc_value("registry=")
        if api and url.rstrip("/") == f"{api}/registry/npm":
            say_line("ok", f"registry on: npm uses {api}/registry/npm/")
            send_heartbeat(api, "proxy")
        elif not api and _npmrc_block(_profile_text(path)):
            ours = _npmrc_block(_profile_text(path)).split("\n")[1][len("registry=") :]
            say_line("warn", f"registry on: npm uses {ours}, but the gate address is not set (SHIPGATE_API_URL or shipgate setup)")
        else:
            say_line("warn", "registry off")
        return OK
    text = _profile_text(path)
    if args.action == "off":
        block = _npmrc_block(text)
        if not block:
            if NPMRC_MARK in text:
                say_line("FAIL", f"the Ship Gate lines in {path} were changed by hand. Remove them by hand. Nothing changed.")
                return ERROR
            say_line("ok", f"registry off: no Ship Gate lines were in {path}")
            return OK
        line_edit(path, block, False)
        say_line("ok", f"registry off: npm uses its own registry again ({path} is back as it was)")
        return OK
    team, key = credentials()
    if not key:
        say_line("FAIL", "fail closed: set SHIPGATE_TEAM_ID and SHIPGATE_TEAM_KEY, or SHIPGATE_CI_HMAC_SECRET")
        return ERROR
    if args.action == "token":
        if sys.stdout.isatty():
            say_line("FAIL", "not printed to a terminal. Pipe it into a secret store: shipgate registry token | gh secret set SHIPGATE_REGISTRY_TOKEN")
            return ERROR
        print(registry_token(team, key, "ci"))  # for a CI secret: npm on a runner sends it as laptop "ci"
        return OK
    if problem:
        say_line("FAIL", f"fail closed: {problem}")
        return ERROR
    laptop = laptop_label()
    if "." in team or not LAPTOP_RE.fullmatch(laptop):
        say_line("FAIL", f"fail closed: the team id or this computer's name ({laptop!r}) cannot make a registry token")
        return ERROR
    if NPMRC_MARK in text:
        say_line("warn", f"registry is already on in {path}. Run shipgate registry off first to change it.")
        return OK
    if not confirm(f"Point npm at {api}/registry/npm/ in {path}", args.yes):
        say_line("warn", "registry off: nothing changed. Run shipgate registry on --yes to skip the question.")
        return ERROR
    cache = (ship_home() / "npm-cache").as_posix()
    # A gate-only cache: packages npm cached before would otherwise install without a gate read.
    block = "\n".join([NPMRC_MARK, *npmrc_lines(api, registry_token(team, key, laptop)), f"cache={cache}", "audit=false"])
    if path.exists():
        path.chmod(0o600)  # tighten before the token lands
    old = os.umask(0o077)
    try:
        line_edit(path, block, True)
    finally:
        os.umask(old)
    say_line("ok", f"registry on: npm uses {api}/registry/npm/ (laptop {laptop})")
    send_heartbeat(api, "proxy")
    say_line("warn", "a project .npmrc or npm --registry skips the gate. shipgate registry off undoes this.")
    return OK


def preflight(api: str, token: str, pairs: list[dict]) -> dict:
    """Open one install burst with the whole list. The reply, or {"error": why} when it is not a 200."""
    raw = json.dumps({"packages": pairs}).encode()
    status, reply = call("POST", f"{api}/registry/npm/-/shipgate/burst", raw, {"authorization": f"Bearer {token}"}, timeout=120)
    if status != 200:
        return {"error": str(reply.get("error") or reply.get("detail") or f"HTTP {status}")}
    return reply


def proxy_install(api: str, args, spec: str) -> int:
    """Registry on: send every package npm will download in one call, wait for the phone, then run npm."""
    nerf = api.split("://", 1)[1]
    token = _npmrc_value(f"//{nerf}/registry/npm/:_authToken=")
    if not token:
        say_line("FAIL", f"fail closed: {npmrc_path()} has no Ship Gate token. Run shipgate registry off, then on.")
        return ERROR
    if spec:
        pairs, problem = dry_run_packages(args.npm, spec, args.npm_args)
    else:
        try:
            pairs, problem = lock_pairs((Path.cwd() / "package-lock.json").read_bytes()), ""
        except (OSError, ValueError, AttributeError) as exc:
            pairs, problem = [], f"no readable package-lock.json here ({type(exc).__name__}). Name a package: shipgate install name@version"
    if problem:
        say_line("FAIL", f"fail closed: {problem}. Not installed.")
        return ERROR
    if not pairs:
        say_line("ok", "nothing new to download. Running npm install.")
        return _run_npm(args, spec)
    reply = preflight(api, token, pairs)
    if reply.get("error"):
        say_line("FAIL", f"fail closed: the gate did not take the list ({reply['error']}). Not installed.")
        return ERROR
    blocked = [b for b in (reply.get("blocked") or []) if isinstance(b, dict)]
    if blocked:
        say_line("block", f"not installed: {len(blocked)} of {len(pairs)} packages are blocked")
        for item in blocked:
            say_line("block", f"{item.get('name')}@{item.get('version')}: {str(item.get('reason') or 'blocked')[:200]}")
        return REFUSED_EXIT
    gate_id = str(reply.get("gate_id") or "")
    held = reply.get("held") or 0
    if held and not gate_id:
        say_line("FAIL", "fail closed: the gate held packages but gave no gate id. Not installed.")
        return ERROR
    if gate_id:
        phone, console = links(api, gate_id)
        say_line("held", f"{held} packages wait for your phone. Give a reason, then say allow (or block).")
        say_line("held", f"phone   {phone}")
        say_line("held", f"console {console}")
        code = wait_install(api, gate_id, args.wait, args.poll)
        if code != OK:
            say_line("block" if code == REFUSED_EXIT else "held", f"not installed: {spec or 'package-lock.json'}")
            return code
        say_line("ok", "allowed on the phone. Running npm install; the gate serves the allowed files.")
    elif held == 0 and reply.get("approved") == len(pairs):
        say_line("ok", f"all {len(pairs)} packages were allowed before. Running npm install.")
    else:
        say_line("FAIL", f"fail closed: the gate did not account for all {len(pairs)} packages. Not installed.")
        return ERROR
    return _run_npm(args, spec)


def _run_npm(args, spec: str) -> int:
    try:
        return subprocess.call([args.npm, "install", *([spec] if spec else []), *args.npm_args])
    except OSError as exc:
        say_line("FAIL", f"fail closed: could not run {args.npm} ({type(exc).__name__})")
        return ERROR


def cmd_uninstall(args) -> int:
    home = ship_home()
    if not confirm(f"Remove {home} and the PATH lines shipgate added?", args.yes):
        say(f"Not removed. Run shipgate uninstall --yes to remove {home} and the PATH lines.")
        return ERROR
    for line, folder in ((GUARD_LINE, home / "guard" / "bin"), (BIN_LINE, home / "bin")):
        if path_edit(line, folder, False):
            say(f"ok   removed {folder} from {path_where()}")
    for note in ps_profile_lines(False) if IS_WINDOWS else []:
        say(note)
    if home.is_dir() and not home.is_symlink():
        shutil.rmtree(home)
    say(f"ok   removed {home}. Open a new terminal.")
    return OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="shipgate", description="Ship Gate: a spoken, digest-bound go for releases and installs.")
    parser.add_argument("--version", action="version", version=f"shipgate {__version__}")
    parser.add_argument("--api", default="", help="gate URL (default: SHIPGATE_API_URL)")
    sub = parser.add_subparsers(dest="command", required=True)

    release = sub.add_parser("release", help="open a release gate and wait for a spoken go")
    release.add_argument("--service", required=True, help="service name shown on the phone and console")
    release.add_argument("--artefact", required=True, help="artefact file, or sha256:<digest> (a container image)")
    release.add_argument("--wait", type=float, default=600, help="seconds to wait for the phone (default 600)")
    release.add_argument("--poll", type=float, default=2.0, help=argparse.SUPPRESS)
    release.add_argument("--commit", default="", help="commit sha (default: from CI env, else 'local')")
    release.add_argument("--ref", default="", help="branch or tag (default: from CI env)")
    release.add_argument("--sandbox", action="store_true", help="tell the gate a sandbox run will report first")
    release.add_argument("--open-only", action="store_true", help="open the gate, print links, exit 0")
    release.add_argument("--no-warm", action="store_true", help="skip the prewarm ping")
    release.add_argument("--config-files", default="", help="space-separated changed config files to shape-check against --base-ref")
    release.add_argument("--content-files", default="", help="space-separated changed content files to field-check")
    release.add_argument("--content-reader", default="", help="reader manifest for the content files")
    release.add_argument("--content-rollout", default="", help="rollout plan for the content files")
    release.add_argument("--base-ref", default="origin/main", help="git ref with the last good version and the CODEOWNERS that names approvers (default origin/main)")
    release.add_argument("--tamper-test-seconds", type=float, default=0, help="TEST: pause this long after the go, before ship")
    release.add_argument("--tamper-test-flip-bit", action="store_true", help="TEST: change one bit of the local artefact before ship")
    release.set_defaults(func=cmd_release)

    install = sub.add_parser("install", help="ask the gate before npm install (extra npm args go after --)")
    install.add_argument("package", nargs="?", default="", help="name@exact-version, for example left-pad@1.3.0 (none: the package-lock.json here, with registry on)")
    install.add_argument("--wait", type=float, default=300, help="seconds to wait for the phone (default 300)")
    install.add_argument("--poll", type=float, default=1.0, help=argparse.SUPPRESS)
    install.add_argument("--npm", default="npm", help="npm binary to run after an allow (default npm)")
    install.add_argument("--facts", default="", help="JSON file of package facts to send (optional)")
    install.add_argument("--no-warm", action="store_true", help="skip the prewarm ping")
    install.set_defaults(func=cmd_install)

    recheck = sub.add_parser("recheck", help="ask OSV again about installs made here; roll back on the phone's word or silence")
    recheck.add_argument("--wait", type=float, default=300, help="seconds to wait for the phone (default 300)")
    recheck.add_argument("--poll", type=float, default=1.0, help=argparse.SUPPRESS)
    recheck.add_argument("--npm", default="npm", help="npm binary for npm ci after a rollback (default npm)")
    recheck.add_argument("--resolved", default="", metavar="GATE_ID", help="you dealt with this held install by hand: stop re-checking it (keeps the snapshot)")
    recheck.set_defaults(func=cmd_recheck)

    status = sub.add_parser("status", help="show one gate")
    status.add_argument("gate_id")
    status.add_argument("--json", action="store_true")
    status.set_defaults(func=cmd_status)

    warm = sub.add_parser("warm", help="wake the gate before a release")
    warm.set_defaults(func=cmd_warm)

    ping = sub.add_parser("ping", help="CI connection test: send one signed hello to the gate")
    ping.add_argument("--repo", default="", help="owner/name (default: GITHUB_REPOSITORY)")
    ping.set_defaults(func=cmd_ping)

    setup = sub.add_parser("setup", help="save the gate address in ~/.shipgate/config.json (never a key)")
    setup.add_argument("--api-url", required=True, help="your gate, https (http only for localhost)")
    setup.add_argument("--path", action="store_true", help="also add ~/.shipgate/bin to your PATH (asks first)")
    setup.add_argument("--yes", action="store_true", help="do not ask")
    setup.set_defaults(func=cmd_setup)

    guard = sub.add_parser("guard", help="on, off or status: npm and npx ask the gate before an install")
    guard.add_argument("action", choices=("on", "off", "status"))
    guard.add_argument("--yes", action="store_true", help="do not ask before changing your PATH")
    guard.set_defaults(func=cmd_guard)

    registry = sub.add_parser("registry", help="on, off or status: npm downloads every package through the gate; token prints a CI runner token")
    registry.add_argument("action", choices=("on", "off", "status", "token"))
    registry.add_argument("--yes", action="store_true", help="do not ask before changing ~/.npmrc")
    registry.set_defaults(func=cmd_registry)

    uninstall = sub.add_parser("uninstall", help="remove ~/.shipgate and the PATH lines it added")
    uninstall.add_argument("--yes", action="store_true", help="do not ask")
    uninstall.set_defaults(func=cmd_uninstall)

    # Listed for --help only; main() hands `connect ...` to shipgate_connect.py.
    sub.add_parser("connect", help="connect a GitHub repo from its link: workflow PR, Actions variable and secret, phone pairing")
    return parser


def cmd_connect(argv: list[str]) -> int:
    """Run shipgate_connect.py: next to this file when installed, else ship-gate/scripts/ in a checkout."""
    here = Path(__file__).resolve()
    script = here.parent / "shipgate_connect.py"
    if not script.is_file():
        script = here.parents[1] / "scripts" / "shipgate_connect.py"
    if not script.is_file():
        say("connect is not installed here. Run the installer from your gate (curl -fsSL <gate>/install.sh | sh)")
        return ERROR
    import importlib.util

    spec = importlib.util.spec_from_file_location("shipgate_connect", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.main(argv)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["connect"]:
        return cmd_connect(argv[1:])
    extra: list[str] = []
    if "--" in argv:
        cut = argv.index("--")
        argv, extra = argv[:cut], argv[cut + 1 :]
    args = build_parser().parse_args(argv)
    args.npm_args = extra
    try:
        return args.func(args)
    except KeyboardInterrupt:
        say("\nstopped; nothing shipped or installed")
        return ERROR


if __name__ == "__main__":
    sys.exit(main())
