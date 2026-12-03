#!/usr/bin/env python3
"""Ship Gate sandbox runner. Stdlib only.

Integrates a new package (or a lockfile change) into a throwaway copy of a project, runs
everything, and writes sandbox_report.json plus a live event stream (events.jsonl).

Where it may run: an ephemeral CI runner (GitHub Actions ubuntu-latest), or a developer's own
machine when the developer runs it on purpose. Never on the Ship Gate server or Cloud Run.
The server only receives the signed report and events.

Package code (lifecycle scripts, build, tests) only runs when both layers are active:
  Linux:  unshare -n (no network) + strace -f + the Node preload hook (hook.cjs)
  macOS:  sandbox-exec (network denied, writes limited) + the Node preload hook
If neither is available it does not run them, and says so.

Usage:
  python3 sandbox.py --project ../demo-release/app --add esbuild@0.28.2 --out ./sandbox-out
  python3 sandbox.py --add ./fixtures/sg-fixture-postinstall-probe
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import parsers as P  # noqa: E402

VERSION = "0.1.0"
SCHEMA = "shipgate.sandbox/v1"
DEFAULT_PROJECT = HERE.parent / "demo-release" / "app"
OSV_BATCH = "https://api.osv.dev/v1/querybatch"
LIFECYCLE = ("preinstall", "install", "postinstall")
SCRIPT_TIMEOUT = 120
STRACE_CALLS = "connect,openat,execve,unlink,unlinkat,rename,renameat,renameat2"
SECTIONS = ("resolve", "vulnerabilities", "install", "build_test", "react")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ------------------------------------------------------------------ live events


class Events:
    """Appends one JSON line per observation, the moment it happens. A separate sender tails the file."""

    def __init__(self, path: Path, run_id: str, echo: bool = True) -> None:
        self.path = path
        self.hide = ""  # the throwaway workspace path, shown as $SANDBOX
        self.run_id = run_id
        self.seq = 0
        self.echo = echo
        path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = path.open("a", encoding="utf-8")

    def emit(self, kind: str, stage: str, text: str, status: str | None = None, **data) -> None:
        self.seq += 1
        if self.hide:
            text = text.replace(self.hide, "$SANDBOX")
            data = json.loads(json.dumps(data).replace(self.hide, "$SANDBOX")) if data else data
        row = {"run_id": self.run_id, "seq": self.seq, "ts": now_iso(), "type": kind, "stage": stage, "text": text[:240]}
        if status:
            row["status"] = status
        if data:
            row["data"] = data
        self.handle.write(json.dumps(row) + "\n")
        self.handle.flush()
        if self.echo:
            print(f"[{stage}] {kind}{' ' + status if status else ''}: {text}", flush=True)

    def close(self) -> None:
        self.handle.close()


# ------------------------------------------------------------------ helpers


def clean_env() -> dict:
    """Environment for the runner's own npm calls: no credential-looking keys."""
    return {k: v for k, v in os.environ.items() if not P.is_secret_key(k) and not k.startswith("SHIPGATE_")}


def run(cmd: list[str], cwd: Path, env: dict | None = None, timeout: int = 600) -> tuple[int, str, str, int]:
    start = time.monotonic()
    try:
        done = subprocess.run(cmd, cwd=cwd, env=env or clean_env(), capture_output=True, text=True, timeout=timeout)
        code, out, err = done.returncode, done.stdout, done.stderr
    except subprocess.TimeoutExpired as exc:
        code, out, err = 124, str(exc.stdout or ""), f"timed out after {timeout}s"
    except FileNotFoundError as exc:
        code, out, err = 127, "", str(exc)
    return code, out, err, int((time.monotonic() - start) * 1000)


def finding(level: str, text: str, observed_by: str = "") -> dict:
    row = {"level": level, "text": text[:300]}
    if observed_by:
        row["observed_by"] = observed_by
    return row


def section(findings: list[dict], evidence: dict, ms: int, status: str | None = None) -> dict:
    levels = [f["level"] for f in findings if f["level"] in ("warn", "fail")]
    return {"status": status or P.worst(levels), "findings": findings[:40], "evidence": evidence, "duration_ms": ms}


def read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def tool_version(cmd: list[str]) -> str:
    code, out, _err, _ms = run(cmd, Path.cwd(), timeout=20)
    return out.strip().splitlines()[0] if code == 0 and out.strip() else ""


# ------------------------------------------------------------------ isolation


def detect_isolation() -> dict:
    system = platform.system().lower()
    if system == "darwin":
        if shutil.which("sandbox-exec"):
            return {"os": "darwin", "mode": "sandbox-exec", "label": "network denied by macOS sandbox-exec, plus Node hook"}
        return {"os": "darwin", "mode": "none", "label": "sandbox-exec not found"}
    if system == "linux":
        if not shutil.which("strace"):
            return {"os": "linux", "mode": "none", "label": "strace not installed; network not isolated"}
        code, _o, _e, _ms = run(["unshare", "-rn", "true"], Path.cwd(), timeout=10)
        if code == 0:
            return {"os": "linux", "mode": "unshare", "label": "unshare -rn (no network) + strace -f, plus Node hook"}
        code, _o, _e, _ms = run(["sudo", "-n", "unshare", "-n", "true"], Path.cwd(), timeout=10)
        if code == 0 and shutil.which("setpriv"):
            return {"os": "linux", "mode": "sudo-unshare", "label": "unshare -n (no network) + strace -f, plus Node hook"}
        return {"os": "linux", "mode": "none", "label": "no network namespace available; network not isolated"}
    return {"os": system, "mode": "none", "label": "install behaviour not observed on this OS (needs Linux sandbox)"}


def sb_profile(write_roots: list[Path]) -> str:
    def q(p: Path) -> str:
        return '"' + str(p).replace("\\", "\\\\").replace('"', '\\"') + '"'

    allows = " ".join(f"(subpath {q(p)})" for p in write_roots)
    return (
        "(version 1)(allow default)"
        "(deny network*)"
        "(deny file-write*)"
        f"(allow file-write* {allows} (literal \"/dev/null\") (literal \"/dev/tty\") (literal \"/dev/dtracehelper\") (regex #\"^/dev/fd/\"))"
    )


class Box:
    """Runs one shell command with package code inside the OS sandbox and the Node hook."""

    def __init__(self, ws: Path, iso: dict, events: Events) -> None:
        self.ws = ws
        self.iso = iso
        self.events = events
        self.hook = ws / "tool" / "hook.cjs"
        self.hook.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(HERE / "hook.cjs", self.hook)
        os.chmod(self.hook, 0o444)
        self.logs = ws / "logs"
        self.logs.mkdir(exist_ok=True)
        self.count = 0
        self.node = shutil.which("node") or "node"

    def env(self, cwd: Path, event: str, pkg: dict, hook_log: Path, allow: list[Path]) -> dict:
        app = self.ws / "app"
        path = ":".join([str(app / "node_modules" / ".bin"), str(cwd / "node_modules" / ".bin"), str(Path(self.node).parent), "/usr/bin", "/bin", "/usr/sbin", "/sbin"])
        return {
            "PATH": path,
            "HOME": str(self.ws / "home"),
            "TMPDIR": str(self.ws / "tmp"),
            "LANG": "C",
            "INIT_CWD": str(app),
            "npm_lifecycle_event": event,
            "npm_package_name": str(pkg.get("name") or ""),
            "npm_package_version": str(pkg.get("version") or ""),
            "npm_node_execpath": self.node,
            "npm_config_user_agent": "shipgate-sandbox",
            "NODE_OPTIONS": f"--require={self.hook}",
            "SHIPGATE_HOOK_LOG": str(hook_log),
            "SHIPGATE_HOOK_BLOCK": "1",
            "SHIPGATE_HOOK_CANARY": "1",
            "SHIPGATE_HOOK_ALLOW": json.dumps([str(p) for p in allow]),
        }

    def command(self, script: str, env: dict, write_roots: list[Path], trace: Path) -> list[str]:
        pairs = ["/usr/bin/env", "-i"] + [f"{k}={v}" for k, v in env.items()] + ["/bin/sh", "-c", script]
        mode = self.iso["mode"]
        if mode == "sandbox-exec":
            return ["sandbox-exec", "-p", sb_profile(write_roots + [self.logs])] + pairs
        strace = ["strace", "-f", "-e", f"trace={STRACE_CALLS}", "-s", "200", "-o", str(trace)]
        if mode == "unshare":
            return ["unshare", "-rn"] + strace + pairs
        if mode == "sudo-unshare":
            return ["sudo", "-n", "unshare", "-n", "--", "setpriv", f"--reuid={os.getuid()}", f"--regid={os.getgid()}", "--init-groups", "--"] + strace + pairs
        raise RuntimeError("no isolation")

    def run(self, label: str, stage: str, script: str, cwd: Path, pkg: dict, event: str, allow: list[Path]) -> dict:
        """Run `script` in `cwd`, tailing the hook and strace logs so each observation streams out live."""
        self.count += 1
        hook_log = self.logs / f"hook-{self.count}.jsonl"
        trace = self.logs / f"strace-{self.count}.log"
        hook_log.touch()
        env = self.env(cwd, event, pkg, hook_log, allow)
        cmd = self.command(script, env, allow + [self.ws / "tmp"], trace)
        self.events.emit("script.start", stage, f"{label}: {script[:120]}", data={"cwd": str(cwd.relative_to(self.ws)), "mechanism": self.iso["mode"]})
        out_path = self.logs / f"out-{self.count}.txt"
        start = time.monotonic()
        offsets = {"hook": 0, "trace": 0}
        seen_env: set[str] = set()  # also holds hosts already streamed for this script
        with out_path.open("w", encoding="utf-8") as out:
            proc = subprocess.Popen(cmd, cwd=cwd, stdout=out, stderr=subprocess.STDOUT, env={"PATH": "/usr/bin:/bin:/usr/sbin:/sbin"})
            while True:
                try:
                    code = proc.wait(timeout=0.25)
                    break
                except subprocess.TimeoutExpired:
                    pass
                self._tail(stage, label, hook_log, trace, offsets, seen_env)
                if time.monotonic() - start > SCRIPT_TIMEOUT:
                    proc.kill()
                    code = 124
                    break
        self._tail(stage, label, hook_log, trace, offsets, seen_env)
        ms = int((time.monotonic() - start) * 1000)
        output = out_path.read_text(encoding="utf-8", errors="replace")
        status = "pass" if code == 0 else "fail"
        self.events.emit("script.exit", stage, f"{label} exited {code} in {ms} ms", status=status, data={"exit": code})
        return {
            "label": label,
            "exit": code,
            "duration_ms": ms,
            "output_tail": output[-1500:],
            "hook": P.parse_hook_log(hook_log.read_text(encoding="utf-8", errors="replace")),
            "strace": P.parse_strace(trace.read_text(encoding="utf-8", errors="replace")) if trace.exists() else None,
            "trace_file": trace.name if trace.exists() else "",
            "hook_file": hook_log.name,
        }

    def _tail(self, stage: str, label: str, hook_log: Path, trace: Path, offsets: dict, seen_env: set) -> None:
        for name, path in (("hook", hook_log), ("trace", trace)):
            try:
                with path.open("r", encoding="utf-8", errors="replace") as handle:
                    handle.seek(offsets[name])
                    chunk = handle.read()
            except OSError:
                continue
            if not chunk or not chunk.endswith("\n"):
                chunk = chunk[: chunk.rfind("\n") + 1] if "\n" in chunk else ""
            offsets[name] += len(chunk.encode("utf-8"))
            if not chunk:
                continue
            if name == "hook":
                parsed = P.parse_hook_log(chunk)
                for row in parsed["net"]:
                    target = f"{row.get('host') or row.get('url')}:{row.get('port')}" if row.get("port") else str(row.get("host") or row.get("url"))
                    if "net:" + target in seen_env:
                        continue
                    seen_env.add("net:" + target)
                    self.events.emit("net", stage, f"{label}: network attempt {target} " + ("denied" if row.get("blocked") else "seen"), status="fail", data={"host": target, "denied": bool(row.get("blocked")), "observed_by": "Node hook", "api": row.get("api")})
                for row in parsed["fs"]:
                    if not row.get("allowed"):
                        self.events.emit("fs", stage, f"{label}: write outside the project {row.get('path')} " + ("denied" if row.get("blocked") else "seen"), status="fail", data={"path": row.get("path"), "op": row.get("op"), "denied": bool(row.get("blocked")), "observed_by": "Node hook"})
                for row in parsed["proc"]:
                    self.events.emit("proc", stage, f"{label}: process {row.get('cmd')}", status="warn", data={"cmd": row.get("cmd"), "observed_by": "Node hook"})
                for key in parsed["env"]:
                    if key in seen_env:
                        continue
                    seen_env.add(key)
                    if P.is_secret_key(key):
                        self.events.emit("env", stage, f"{label}: read env key {key}", status="fail", data={"key": key, "secret": True, "observed_by": "Node hook"})
            else:
                parsed = P.parse_strace(chunk)
                for row in parsed["connect"]:
                    if str(row["addr"]).startswith("unix:") and not row.get("dns"):
                        continue
                    if f"strace:{row['addr']}:{row['port']}" in seen_env:
                        continue
                    seen_env.add(f"strace:{row['addr']}:{row['port']}")
                    self.events.emit("net", stage, f"{label}: connect {row['addr']}:{row['port']} -> {row['result']}", status="fail", data={"host": f"{row['addr']}:{row['port']}", "denied": True, "observed_by": "strace+unshare"})


# ------------------------------------------------------------------ stages


def stage_resolve(ws: Path, app: Path, adds: list[str], events: Events, committed: dict) -> tuple[dict, dict]:
    events.emit("stage.start", "resolve", "resolving the dependency tree (no scripts)")
    t0 = time.monotonic()
    findings: list[dict] = []
    evidence: dict = {}

    if committed:
        drift_dir = ws / "drift"
        drift_dir.mkdir()
        for name in ("package.json", "package-lock.json"):
            shutil.copy(app / name, drift_dir / name)
        code, _out, err, _ms = run(["npm", "install", "--package-lock-only", "--ignore-scripts", "--no-audit", "--no-fund"], drift_dir)
        regenerated = read_json(drift_dir / "package-lock.json")
        drift = P.lock_diff(committed, regenerated) if code == 0 else {"added": [], "removed": [], "changed": [], "paths": []}
        moved = len(drift["added"]) + len(drift["removed"]) + len(drift["changed"])
        evidence["lockfile_drift"] = {k: v[:20] for k, v in drift.items() if k != "paths"}
        if code != 0:
            findings.append(finding("warn", "could not re-resolve the committed lockfile to check drift"))
        elif moved:
            findings.append(finding("warn", f"committed lockfile is out of sync with package.json: {moved} package changes"))
    else:
        findings.append(finding("warn", "no committed package-lock.json; drift not checked"))

    cmd = ["npm", "install", "--package-lock-only", "--ignore-scripts", "--no-audit", "--no-fund", "--save-exact", *adds]
    code, out, err, ms = run(cmd, app)
    npm_err = P.parse_npm_stderr(err)
    evidence["npm_install"] = {"cmd": " ".join(cmd[:7]) + (" " + " ".join(Path(a).name for a in adds) if adds else ""), "exit": code, "codes": npm_err["codes"], "stderr_tail": err[-1200:]}
    if code != 0:
        if npm_err["peer_conflict"] or "ERESOLVE" in npm_err["codes"]:
            findings.append(finding("fail", "peer dependency conflict: " + "; ".join(npm_err["peer_conflict"][:3])))
        else:
            findings.append(finding("fail", f"npm could not resolve the tree ({', '.join(npm_err['codes']) or 'exit ' + str(code)})"))
        for row in findings:
            events.emit("finding", "resolve", row["text"], status=row["level"])
        result = section(findings, evidence, int((time.monotonic() - t0) * 1000))
        events.emit("stage.end", "resolve", "resolve failed; later stages skipped", status="fail")
        return result, {}

    lock = read_json(app / "package-lock.json")
    change = P.lock_diff(committed, lock)
    evidence["change"] = {k: v[:40] for k, v in change.items() if k != "paths"}
    if change["added"] or change["changed"]:
        events.emit("finding", "resolve", f"{len(change['added'])} packages added, {len(change['changed'])} changed", status="pass")

    code, out, err, _ms = run(["npm", "ls", "--all", "--json", "--package-lock-only"], app)
    tree = P.parse_npm_ls(out)
    evidence["npm_ls"] = {k: tree[k] for k in ("problems", "invalid", "missing", "peer", "react_versions")}
    for item in tree["peer"][:5]:
        findings.append(finding("fail", f"peer dependency problem: {item}"))
    for item in tree["invalid"][:5]:
        findings.append(finding("fail", f"invalid dependency: {item}"))
    for item in tree["missing"][:5]:
        findings.append(finding("fail", f"missing dependency: {item}"))
    if not tree["readable"]:
        findings.append(finding("warn", "npm ls output was not readable"))
    for row in npm_err["engines"][:5]:
        findings.append(finding("warn", f"engine mismatch: {row['package']} needs {row['required']} (here {row['current']})"))
    deprecated = P.deprecated_packages(lock)
    for row in (deprecated or npm_err["deprecated"])[:5]:
        findings.append(finding("warn", f"deprecated: {row['package']}: {row['note'][:120]}"))
    for name, versions in tree["react_versions"].items():
        if name in ("react", "react-dom") and len(versions) > 1:
            findings.append(finding("fail", f"{len(versions)} copies of {name} ({', '.join(versions)}); hooks break with two Reacts"))
    evidence["engines"] = npm_err["engines"][:10]
    evidence["deprecated"] = (deprecated or npm_err["deprecated"])[:10]
    for row in findings:
        events.emit("finding", "resolve", row["text"], status=row["level"])
    result = section(findings, evidence, int((time.monotonic() - t0) * 1000))
    if not findings:
        result["findings"] = [finding("pass", f"tree resolves: {len(P.lock_versions(lock))} packages, no peer, engine or duplicate problems")]
    events.emit("stage.end", "resolve", result["findings"][0]["text"] if result["status"] == "pass" else f"{len([f for f in findings if f['level'] != 'pass'])} problems", status=result["status"])
    return result, {"lock": lock, "change": change}


def osv_batch(pairs: list[tuple[str, str]], timeout: float = 20.0) -> list[dict]:
    rows: list[dict] = []
    for start in range(0, len(pairs), 500):
        chunk = pairs[start : start + 500]
        payload = json.dumps({"queries": [{"package": {"name": n, "ecosystem": "npm"}, "version": v} for n, v in chunk]}).encode()
        rows.extend(P.parse_osv_batch(chunk, post_json(OSV_BATCH, payload, timeout)))
    return rows


def post_json(url: str, payload: bytes, timeout: float) -> dict:
    """POST JSON. Falls back to curl when this Python has no CA bundle (python.org builds on macOS)."""
    req = urllib.request.Request(url, data=payload, headers={"content-type": "application/json", "user-agent": "shipgate-sandbox"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return json.loads(response.read(8 * 1024 * 1024).decode())
    except urllib.error.URLError as exc:
        if "CERTIFICATE_VERIFY_FAILED" not in str(exc) or not shutil.which("curl"):
            raise
    done = subprocess.run(
        ["curl", "-sS", "--fail", "--max-time", str(int(timeout)), "-H", "content-type: application/json", "--data-binary", "@-", url],
        input=payload, capture_output=True, timeout=timeout + 5,
    )
    if done.returncode != 0:
        raise OSError(f"curl exit {done.returncode}")
    return json.loads(done.stdout[: 8 * 1024 * 1024].decode())


def stage_vulns(app: Path, state: dict, events: Events) -> tuple[dict, list[dict]]:
    events.emit("stage.start", "vulnerabilities", "npm audit and OSV for every package@version")
    t0 = time.monotonic()
    findings: list[dict] = []
    evidence: dict = {}
    code, out, err, _ms = run(["npm", "audit", "--json", "--package-lock-only"], app)
    audit = P.parse_npm_audit(out)
    evidence["npm_audit"] = audit
    if not audit["readable"]:
        findings.append(finding("warn", f"npm audit not available: {audit.get('error')}"))
    else:
        counts = audit["counts"]
        serious = int(counts.get("high", 0)) + int(counts.get("critical", 0))
        total = int(counts.get("total", sum(v for k, v in counts.items() if k != "total")))
        if serious:
            findings.append(finding("fail", f"npm audit: {counts.get('critical', 0)} critical, {counts.get('high', 0)} high, {counts.get('moderate', 0)} moderate"))
        elif total:
            findings.append(finding("warn", f"npm audit: {total} advisories ({counts.get('moderate', 0)} moderate, {counts.get('low', 0)} low)"))
        for row in audit["advisories"][:4]:
            findings.append(finding("info", f"{row['package']} {row['severity']}: {row['title']} {row['url']}"))
    pairs = P.all_pairs(state["lock"])
    osv: list[dict] = []
    try:
        osv = osv_batch(pairs)
        evidence["osv"] = {"queried": len(pairs), "hits": osv[:60], "source": "api.osv.dev querybatch", "read_at": now_iso()}
    except (urllib.error.URLError, OSError, ValueError, TimeoutError) as exc:
        evidence["osv"] = {"queried": 0, "error": type(exc).__name__}
        findings.append(finding("warn", "OSV.dev not reachable; OSV not checked"))
    malicious = sorted({i for row in osv for i in row["malicious"]})
    for row in osv:
        if row["malicious"]:
            findings.append(finding("fail", f"malicious package record {', '.join(row['malicious'])} for {row['package']}@{row['version']}", "OSV.dev"))
        else:
            findings.append(finding("warn", f"OSV lists {', '.join(row['ids'][:4])} for {row['package']}@{row['version']}", "OSV.dev"))
    evidence["malicious"] = malicious
    for row in findings:
        if row["level"] != "info":
            events.emit("finding", "vulnerabilities", row["text"], status=row["level"])
    result = section(findings, evidence, int((time.monotonic() - t0) * 1000))
    if result["status"] == "pass":
        result["findings"].insert(0, finding("pass", f"no advisories for {len(pairs)} packages (npm audit and OSV)"))
    events.emit("stage.end", "vulnerabilities", result["findings"][0]["text"], status=result["status"])
    return result, osv


SECRET_SEND = "It reads a secret and tries to send data while it installs."


def secret_send_text(keys: list[str], hosts: list[str]) -> str:
    """The plain finding, with the key names and hosts after it for the record."""
    return f"{SECRET_SEND} Read {', '.join(keys[:3])}; tried {', '.join(hosts[:3])} with the network cut."


def lifecycle_targets(app: Path, state: dict) -> list[dict]:
    targets = []
    for path in P.install_targets(state["lock"], state["change"]["paths"], state.get("adds_top") or []):
        pkg = read_json(app / path / "package.json")
        scripts = {k: str(v) for k, v in (pkg.get("scripts") or {}).items() if k in LIFECYCLE and v}
        if not scripts and (app / path / "binding.gyp").exists():
            scripts = {"install": "node-gyp rebuild"}
        if scripts:
            targets.append({"path": path, "pkg": pkg, "scripts": scripts})
    return targets


def sandbox_denials(since: str) -> tuple[list[dict], str]:
    code, out, err, _ms = run(["/usr/bin/log", "show", "--style", "compact", "--start", since, "--predicate", 'sender=="Sandbox"'], Path.cwd(), env=dict(os.environ), timeout=60)
    if code != 0:
        return [], f"unified log not readable without sudo ({err.strip()[:80]}); sandbox denials not listed"
    return P.parse_sandbox_log(out), ""


def stage_install(ws: Path, app: Path, state: dict, box: Box, iso: dict, events: Events, no_scripts: bool) -> dict:
    events.emit("stage.start", "install", "installing (scripts off), then running new install scripts in the sandbox")
    t0 = time.monotonic()
    findings: list[dict] = []
    evidence: dict = {"mechanism": iso["mode"], "mechanism_label": iso["label"]}
    code, _out, err, _ms = run(["npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund"], app)
    if code != 0:
        findings.append(finding("fail", "npm ci --ignore-scripts failed: " + "; ".join(P.first_error_lines(err, 2))))
        result = section(findings, evidence, int((time.monotonic() - t0) * 1000))
        events.emit("stage.end", "install", findings[0]["text"], status="fail")
        state["installed"] = False
        return result
    state["installed"] = True
    targets = lifecycle_targets(app, state)
    evidence["targets"] = [{"package": f"{P.package_name(t['path'], t['pkg'])}@{t['pkg'].get('version')}", "scripts": t["scripts"]} for t in targets]
    if not targets:
        findings.append(finding("pass", "no new or changed package has an install script"))
        events.emit("stage.end", "install", findings[0]["text"], status="pass")
        return section(findings, evidence, int((time.monotonic() - t0) * 1000), status="pass")
    names = ", ".join(e["package"] for e in evidence["targets"][:3])
    if no_scripts:
        findings.append(finding("warn", f"install scripts not run (--no-scripts): {names}"))
    elif iso["mode"] == "none":
        if iso["os"] == "linux":
            findings.append(finding("fail", f"network not isolated; install scripts not run (fail closed): {names}"))
        else:
            findings.append(finding("warn", f"install behaviour not observed on this OS (needs Linux sandbox): {names}"))
    if findings:
        for row in findings:
            events.emit("finding", "install", row["text"], status=row["level"])
        events.emit("stage.end", "install", findings[0]["text"], status=findings[0]["level"])
        return section(findings, evidence, int((time.monotonic() - t0) * 1000))

    since = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    runs = []
    node_modules = app / "node_modules"
    for target in targets:
        cwd = app / target["path"]
        label_pkg = f"{P.package_name(target['path'], target['pkg'])}@{target['pkg'].get('version')}"
        for event in LIFECYCLE:
            script = target["scripts"].get(event)
            if script:
                runs.append(box.run(f"{label_pkg} {event}", "install", script, cwd, target["pkg"], event, [node_modules]))
    hook = {"net": [], "fs": [], "proc": [], "env": [], "native": []}
    trace = {"connect": [], "write": [], "execve": [], "unlink": [], "rename": []}
    for row in runs:
        for key in hook:
            hook[key].extend(row["hook"][key])
        for key in trace:
            trace[key].extend((row["strace"] or {}).get(key) or [])
    denials, log_note = ([], "")
    if iso["mode"] == "sandbox-exec":
        denials, log_note = sandbox_denials(since)
        for row in denials:
            events.emit("deny", "install", f"sandbox-exec denied {row['op']} {row['target']} ({row['proc']})", status="fail", data=dict(row, observed_by="sandbox-exec"))
    summary = P.install_summary(hook, trace if iso["mode"] != "sandbox-exec" else None, denials, [str(node_modules)], [str(ws / "tmp"), str(ws / "logs"), str(ws / "tool")])
    evidence.update(summary)
    evidence["scripts"] = [{k: r[k] for k in ("label", "exit", "duration_ms", "output_tail", "trace_file", "hook_file")} for r in runs]
    evidence["sandbox_log"] = log_note or ("read" if iso["mode"] == "sandbox-exec" else "n/a")
    observers = "strace+unshare and Node hook" if iso["mode"] != "sandbox-exec" else "Node hook and sandbox-exec"
    if summary["secret_send"]:
        findings.append(finding("fail", secret_send_text(summary["secret_keys"], [h["host"] for h in summary["hosts"]]), observers))
    if summary["hosts"]:
        hosts = ", ".join(h["host"] for h in summary["hosts"][:4])
        findings.append(finding("fail", f"install script tried to reach {len(summary['hosts'])} host(s) with the network cut: {hosts}", observers))
    if summary["secret_keys"]:
        findings.append(finding("fail", f"install script read secret-like env keys: {', '.join(summary['secret_keys'])}", "Node hook"))
    if summary["files_outside"]:
        paths = ", ".join(row["path"] for row in summary["files_outside"][:3])
        findings.append(finding("fail", f"wrote {len(summary['files_outside'])} file(s) outside the package and node_modules: {paths}", observers))
    bad_exit = [r for r in runs if r["exit"] != 0]
    if bad_exit:
        findings.append(finding("fail", "script exited non-zero: " + ", ".join(f"{r['label']} ({r['exit']})" for r in bad_exit[:3])))
    if summary["processes"]:
        findings.append(finding("warn", f"spawned {len(summary['processes'])} process(es): " + ", ".join(p["cmd"] for p in summary["processes"][:3]), observers))
    if summary["env_keys"]:
        findings.append(finding("info", f"read {len(summary['env_keys'])} env key names (names only)", "Node hook"))
    if log_note:
        findings.append(finding("info", log_note))
    findings.append(finding("info", f"observed by {iso['label']}; JS-level hook does not see native binaries"))
    result = section(findings, evidence, int((time.monotonic() - t0) * 1000))
    if result["status"] == "pass":
        result["findings"].insert(0, finding("pass", f"{len(runs)} install script(s) ran offline with nothing outside the package"))
    events.emit("stage.end", "install", next(f["text"] for f in result["findings"] if f["level"] in (result["status"], "pass")), status=result["status"])
    return result


def stage_build_test(ws: Path, app: Path, state: dict, box: Box, iso: dict, events: Events) -> dict:
    events.emit("stage.start", "build_test", "build and tests, network cut")
    t0 = time.monotonic()
    findings: list[dict] = []
    evidence: dict = {}
    if not state.get("installed"):
        findings.append(finding("fail", "not run: install failed"))
        events.emit("stage.end", "build_test", findings[0]["text"], status="fail")
        return section(findings, evidence, 0)
    if iso["mode"] == "none":
        findings.append(finding("warn", "build and tests not run: no sandbox on this machine"))
        events.emit("stage.end", "build_test", findings[0]["text"], status="warn")
        return section(findings, evidence, 0)
    pkg = read_json(app / "package.json")
    scripts = pkg.get("scripts") or {}
    ran = []
    for name in ("build", "test"):
        script = scripts.get(name)
        if not script:
            findings.append(finding("warn", f"no {name} script in package.json"))
            continue
        result = box.run(f"app {name}", "build_test", str(script), app, pkg, name, [app])
        ran.append(result)
        evidence[name] = {"exit": result["exit"], "duration_ms": result["duration_ms"], "output_tail": result["output_tail"][-800:]}
        if result["exit"] != 0:
            findings.append(finding("fail", f"{name} failed: " + " | ".join(P.first_error_lines(result["output_tail"], 3))))
        net = result["hook"]["net"]
        if net:
            findings.append(finding("warn", f"{name} tried the network: " + ", ".join(sorted({str(n.get('host')) for n in net}))[:120], "Node hook"))
    out = section(findings, evidence, int((time.monotonic() - t0) * 1000))
    if out["status"] == "pass":
        out["findings"].insert(0, finding("pass", "build and tests passed" if len(ran) == 2 else "ran " + ", ".join(r["label"] for r in ran)))
    events.emit("stage.end", "build_test", out["findings"][0]["text"], status=out["status"])
    return out


def _code_files(root: Path, limit_files: int = 3000, limit_bytes: int = 6_000_000) -> dict[str, str]:
    files: dict[str, str] = {}
    total = 0
    if not root.exists():
        return files
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if "node_modules" in rel.parts or "dist" in rel.parts[:1] or not path.is_file() or path.suffix not in P.CODE_SUFFIXES:
            continue
        try:
            size = path.stat().st_size
            if size > 1_000_000 or total + size > limit_bytes or len(files) >= limit_files:
                continue
            files[str(rel)] = path.read_text(encoding="utf-8", errors="replace")
            total += size
        except OSError:
            continue
    return files


def stage_react(app: Path, state: dict, osv: list[dict], adds_top: list[str], events: Events) -> dict:
    events.emit("stage.start", "react", "React versions on OSV, risky patterns in the app and the new package")
    t0 = time.monotonic()
    findings: list[dict] = []
    versions = sorted({(P.package_name(p, e), str(e.get("version"))) for p, e in P.lock_packages(state["lock"]).items() if P.REACT_NAMES.match(P.package_name(p, e))})
    react_hits = [row for row in osv if P.REACT_NAMES.match(row["package"])]
    for row in react_hits:
        findings.append(finding("fail", f"{row['package']}@{row['version']}: OSV lists {', '.join(row['ids'][:6])}", "OSV.dev"))
    app_scan = P.scan_risky({k: v for k, v in _code_files(app).items() if not k.startswith(("node_modules", "dist"))})
    pkg_scans = {}
    for name in adds_top:
        files = _code_files(app / "node_modules" / name)
        pkg_scans[name] = P.scan_risky({f"node_modules/{name}/{k}": v for k, v in files.items()})
    for scope, scan in [("app", app_scan)] + [(f"{n}", s) for n, s in pkg_scans.items()]:
        for pattern, count in scan["counts"].items():
            if count:
                where = ", ".join(scan["hits"][pattern][:3])
                findings.append(finding("warn", f"{scope}: {count} x {pattern} ({where})"))
    evidence = {
        "versions": [f"{n}@{v}" for n, v in versions],
        "osv": react_hits,
        "osv_checked": [f"{n}@{v}" for n, v in versions],
        "app": app_scan,
        "packages": pkg_scans,
    }
    for row in findings:
        events.emit("finding", "react", row["text"], status=row["level"])
    out = section(findings, evidence, int((time.monotonic() - t0) * 1000))
    if out["status"] == "pass":
        out["findings"].insert(0, finding("pass", f"{', '.join(evidence['versions']) or 'no React packages'}: no OSV advisories, no risky patterns"))
    events.emit("stage.end", "react", out["findings"][0]["text"], status=out["status"])
    return out


def headline(sections: dict) -> str:
    parts = []
    install = sections["install"]
    ev = install.get("evidence") or {}
    vulns = sections["vulnerabilities"]
    if ev.get("hosts") and ev.get("secret_keys"):
        parts.append(SECRET_SEND)
    elif ev.get("hosts"):
        n = len(ev["hosts"])
        parts.append(f"install script tried to reach {n} host{'s' if n != 1 else ''} with the network cut.")
    elif ev.get("secret_keys"):
        parts.append("install script read " + ", ".join(ev["secret_keys"][:2]) + ".")
    elif ev.get("files_outside"):
        parts.append("install script wrote outside the project.")
    elif install["status"] == "warn" and ev.get("processes") and ev.get("scripts"):
        parts.append("install script ran offline and started a process.")
    elif install["status"] != "pass":
        parts.append(install["findings"][0]["text"].split(":")[0] + "." if install["findings"] else "install behaviour not clear.")
    mal = (vulns.get("evidence") or {}).get("malicious") or []
    if mal:
        parts.append(f"malicious package record {mal[0]}.")
    elif vulns["status"] == "fail":
        parts.append("high or critical advisories found.")
    elif vulns["status"] == "warn":
        first = next((f["text"] for f in vulns["findings"] if f["level"] == "warn"), "advisories found")
        parts.append("OSV not checked." if "not reachable" in first else "known advisories found.")
    if sections["resolve"]["status"] == "fail":
        parts.append("dependency tree does not resolve.")
    if not parts:
        parts.append("all checks passed.")
    build = sections["build_test"]
    if build["status"] == "pass":
        parts.append("Tests passed.")
    elif build["status"] == "fail":
        parts.append("Build or tests failed.")
    if not parts:
        parts.append("all checks passed.")
    parts = parts[:3]
    parts[1:] = [part[0].upper() + part[1:] for part in parts[1:]]
    return "Sandbox: " + " ".join(parts)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--project", default=str(DEFAULT_PROJECT))
    parser.add_argument("--add", action="append", default=[], help="package@version, or a local package folder or .tgz (repeatable)")
    parser.add_argument("--lockfile", help="a changed package-lock.json to test instead of --add")
    parser.add_argument("--package-json", help="the package.json that goes with --lockfile")
    parser.add_argument("--out", default="sandbox-out")
    parser.add_argument("--events", help="events file (default <out>/events.jsonl)")
    parser.add_argument("--run-id", default="")
    parser.add_argument("--no-scripts", action="store_true", help="never run package code; report install behaviour as not observed")
    parser.add_argument("--keep", action="store_true", help="keep the throwaway workspace")
    parser.add_argument("--runner", default="github-actions" if os.environ.get("GITHUB_ACTIONS") == "true" else "local")
    args = parser.parse_args(argv)

    started = time.monotonic()
    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    run_id = args.run_id or "sbx_" + uuid.uuid4().hex[:12]
    events = Events(Path(args.events).resolve() if args.events else out_dir / "events.jsonl", run_id)
    project = Path(args.project).resolve()
    ws = Path(os.path.realpath(tempfile.mkdtemp(prefix="shipgate-sandbox-")))
    for name in ("home", "tmp", "logs", "packs"):
        (ws / name).mkdir()
    app = ws / "app"
    shutil.copytree(project, app, ignore=shutil.ignore_patterns("node_modules", "dist", ".git"))
    events.hide = str(ws)
    iso = detect_isolation()
    started_at = now_iso()
    events.emit("run.start", "summary", f"sandbox run {run_id} on {iso['os']}: {iso['label']}", data={"isolation": iso["mode"], "project": project.name})

    adds: list[str] = []
    adds_top: list[str] = []
    for spec in args.add:
        local = Path(spec)
        if local.exists():
            local = local.resolve()
            if local.is_dir():
                code, out, err, _ms = run(["npm", "pack", "--ignore-scripts", "--pack-destination", str(ws / "packs"), str(local)], ws)
                if code != 0:
                    print("fail: npm pack of", local, err[-400:], file=sys.stderr)
                    return 2
                tgz = ws / "packs" / out.strip().splitlines()[-1]
                adds_top.append(str(read_json(local / "package.json").get("name") or local.name))
            else:
                tgz = ws / "packs" / local.name
                shutil.copy(local, tgz)
                adds_top.append(local.name.rsplit("-", 1)[0])
            adds.append(str(tgz))
        else:
            adds.append(spec)
            adds_top.append(spec.rsplit("@", 1)[0] if spec.rfind("@") > 0 else spec)
    committed = read_json(app / "package-lock.json")
    if args.lockfile:
        shutil.copy(args.lockfile, app / "package-lock.json")
        if args.package_json:
            shutil.copy(args.package_json, app / "package.json")

    box = Box(ws, iso, events)
    sections: dict = {}
    sections["resolve"], state = stage_resolve(ws, app, adds, events, committed)
    if not state:
        skipped = {"status": "fail", "findings": [finding("fail", "not run: resolve failed")], "evidence": {}, "duration_ms": 0}
        for name in ("vulnerabilities", "install", "build_test", "react"):
            sections[name] = json.loads(json.dumps(skipped))
    else:
        if args.lockfile:
            adds_top = sorted({P.package_name(p) for p in state["change"]["paths"] if p.count("node_modules/") == 1})[:10]
        state["adds_top"] = adds_top
        sections["vulnerabilities"], osv = stage_vulns(app, state, events)
        sections["install"] = stage_install(ws, app, state, box, iso, events, args.no_scripts)
        sections["build_test"] = stage_build_test(ws, app, state, box, iso, events)
        sections["react"] = stage_react(app, state, osv, adds_top, events)

    overall = P.worst(sections[name]["status"] for name in SECTIONS)
    line = headline(sections)
    ms = int((time.monotonic() - started) * 1000)
    report = {
        "schema": SCHEMA,
        "tool": {"name": "shipgate-sandbox", "version": VERSION},
        "run_id": run_id,
        "subject": {"project": project.name, "add": [Path(a).name if os.sep in a else a for a in args.add], "lockfile_change": bool(args.lockfile)},
        "environment": {
            "os": iso["os"],
            "isolation": iso["mode"],
            "isolation_label": iso["label"],
            "runner": args.runner,
            "node": tool_version(["node", "--version"]),
            "npm": tool_version(["npm", "--version"]),
        },
        "started_at": started_at,
        "finished_at": now_iso(),
        "duration_ms": ms,
        "sections": sections,
        "summary": {"status": overall, "headline": line, "duration_ms": ms, "statuses": {name: sections[name]["status"] for name in SECTIONS}},
    }
    text = json.dumps(report, indent=2).replace(str(ws), "$SANDBOX")
    (out_dir / "sandbox_report.json").write_text(text + "\n", encoding="utf-8")
    report = json.loads(text)
    logs_out = out_dir / "logs"
    if logs_out.exists():
        shutil.rmtree(logs_out)
    shutil.copytree(ws / "logs", logs_out)
    events.emit("overall", "summary", line, status=overall, data={"statuses": report["summary"]["statuses"], "duration_ms": ms})
    events.emit("run.end", "summary", f"report written ({ms} ms)", status=overall)
    events.close()
    if not args.keep:
        shutil.rmtree(ws, ignore_errors=True)
    else:
        print("workspace kept:", ws)
    print(json.dumps(report["summary"], indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
