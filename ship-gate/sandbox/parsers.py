"""Pure parsers for the sandbox runner. No I/O, no network, stdlib only.

Each function takes the raw text or JSON a tool printed and returns plain dicts and lists.
The backend tests feed them recorded outputs from ship-gate/sandbox/testdata/.
"""

from __future__ import annotations

import json
import os
import re

STATUS_RANK = {"pass": 0, "warn": 1, "fail": 2}

# Environment key names that look like credentials. Key names only; values are never read or logged.
SECRET_KEY = re.compile(
    r"^(?:AWS_|AZURE_|GCP_|GOOGLE_APPLICATION_CREDENTIALS|ACTIONS_ID_TOKEN|ACTIONS_RUNTIME_TOKEN|NPM_TOKEN|NODE_AUTH_TOKEN|GITHUB_TOKEN|GH_TOKEN)"
    r"|(?:TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIALS?|PRIVATE_KEY|API_KEY|APIKEY|ACCESS_KEY)(?:_|$)",
    re.I,
)

REACT_NAMES = re.compile(r"^(?:react|react-dom|next|react-server-dom-[a-z0-9-]+)$")


def worst(statuses) -> str:
    out = "pass"
    for status in statuses:
        if STATUS_RANK.get(status, 2) > STATUS_RANK[out]:
            out = status if status in STATUS_RANK else "fail"
    return out


def is_secret_key(key: str) -> bool:
    return bool(SECRET_KEY.search(key or ""))


# ------------------------------------------------------------------ lockfiles


def lock_packages(lock: dict) -> dict[str, dict]:
    """{"node_modules/x": {...}} entries of a v2/v3 lockfile, root excluded."""
    packages = lock.get("packages") if isinstance(lock, dict) else None
    if not isinstance(packages, dict):
        return {}
    return {path: entry for path, entry in packages.items() if path and isinstance(entry, dict)}


def package_name(path: str, entry: dict | None = None) -> str:
    if entry and isinstance(entry.get("name"), str) and entry.get("name"):
        return entry["name"]
    tail = path.rsplit("node_modules/", 1)[-1]
    return tail


def lock_versions(lock: dict) -> dict[str, str]:
    """{"node_modules/a/node_modules/b": version} for every installed package."""
    return {path: str(entry.get("version") or "") for path, entry in lock_packages(lock).items() if not entry.get("link")}


def lock_diff(before: dict, after: dict) -> dict:
    """Added, removed and changed packages between two lockfiles, by install path."""
    old, new = lock_versions(before), lock_versions(after)
    added = sorted(f"{package_name(p)}@{new[p]}" for p in new if p not in old)
    removed = sorted(f"{package_name(p)}@{old[p]}" for p in old if p not in new)
    changed = sorted(f"{package_name(p)}@{old[p]} -> {new[p]}" for p in new if p in old and old[p] != new[p])
    paths = sorted(p for p in new if p not in old or old[p] != new[p])
    return {"added": added, "removed": removed, "changed": changed, "paths": paths}


def deprecated_packages(lock: dict) -> list[dict]:
    rows = []
    for path, entry in lock_packages(lock).items():
        note = entry.get("deprecated")
        if note:
            rows.append({"package": f"{package_name(path, entry)}@{entry.get('version')}", "note": str(note)[:200]})
    return sorted(rows, key=lambda row: row["package"])


def install_script_paths(lock: dict, only: list[str] | None = None) -> list[str]:
    """Install paths whose lock entry says hasInstallScript, optionally limited to `only`."""
    wanted = set(only) if only is not None else None
    return sorted(
        path
        for path, entry in lock_packages(lock).items()
        if entry.get("hasInstallScript") and (wanted is None or path in wanted)
    )


def is_local(entry: dict) -> bool:
    """A package from a file or folder in the repo (file:vendor/x.tgz, a link), not from a registry."""
    resolved = str(entry.get("resolved") or "")
    return bool(entry.get("link")) or resolved.startswith("file:") or (bool(resolved) and "://" not in resolved)


def install_targets(lock: dict, change_paths: list[str], names: list[str]) -> list[str]:
    """Install paths whose scripts the sandbox runs: new or changed packages, packages named with --add,
    and every package from a file in the repo (never from npm, so never trusted by name)."""
    wanted = set(change_paths)
    named = set(names)
    out = []
    for path, entry in lock_packages(lock).items():
        if not entry.get("hasInstallScript") or not path.startswith("node_modules/"):
            continue
        top = path.count("node_modules/") == 1
        if path in wanted or is_local(entry) or (top and package_name(path) in named):
            out.append(path)
    return sorted(out)


def all_pairs(lock: dict) -> list[tuple[str, str]]:
    """Unique (name, version) for every package in the lockfile, links and local files excluded."""
    pairs = set()
    for path, entry in lock_packages(lock).items():
        version = entry.get("version")
        resolved = str(entry.get("resolved") or "")
        if entry.get("link") or not version or resolved.startswith("file:"):
            continue
        pairs.add((package_name(path, entry), str(version)))
    return sorted(pairs)


# ------------------------------------------------------------------ npm ls / npm install output


def parse_npm_ls(text: str) -> dict:
    """npm ls --all --json: problems, invalid and missing deps, peer problems, react duplicates."""
    try:
        data = json.loads(text or "{}")
    except json.JSONDecodeError:
        return {"readable": False, "problems": ["npm ls output is not JSON"], "invalid": [], "missing": [], "peer": [], "react_versions": {}}
    problems = [str(p) for p in data.get("problems") or []] if isinstance(data, dict) else []
    invalid, missing, peer = [], [], []
    versions: dict[str, set] = {}

    def walk(node: dict, depth: int) -> None:
        if depth > 60:
            return
        for name, child in (node.get("dependencies") or {}).items():
            if not isinstance(child, dict):
                continue
            version = str(child.get("version") or "")
            if REACT_NAMES.match(name) and version:
                versions.setdefault(name, set()).add(version)
            if child.get("missing"):
                (peer if child.get("peerMissing") else missing).append(f"{name}@{child.get('required') or version or '?'}")
            elif child.get("invalid"):
                invalid.append(f"{name}@{version}: {str(child.get('invalid'))[:160]}")
            walk(child, depth + 1)

    if isinstance(data, dict):
        walk(data, 0)
    for problem in problems:
        if problem.startswith("peer dep missing") or "peer" in problem.split(":", 1)[0]:
            if problem not in peer:
                peer.append(problem[:200])
    return {
        "readable": True,
        "problems": problems[:50],
        "invalid": sorted(set(invalid))[:50],
        "missing": sorted(set(missing))[:50],
        "peer": peer[:50],
        "react_versions": {name: sorted(found) for name, found in sorted(versions.items())},
    }


_EBADENGINE = re.compile(r"EBADENGINE\s+(?:Unsupported engine\s+)?(.*)")
_ENGINE_PKG = re.compile(r"package:\s*'([^']+)'")
_ENGINE_REQ = re.compile(r"required:\s*\{([^}]*)\}")
_ENGINE_CUR = re.compile(r"current:\s*\{([^}]*)\}")
_DEPRECATED = re.compile(r"npm (?:warn|WARN) deprecated ([^:]+): (.*)")


def parse_npm_stderr(text: str) -> dict:
    """npm install stderr: ERESOLVE peer conflicts, EBADENGINE, deprecations, error codes."""
    text = text or ""
    engines = []
    for match in _EBADENGINE.finditer(text):
        window = text[match.start() : match.start() + 600]
        pkg = _ENGINE_PKG.search(window)
        req = _ENGINE_REQ.search(window)
        cur = _ENGINE_CUR.search(window)
        engines.append(
            {
                "package": pkg.group(1) if pkg else match.group(1).strip()[:80],
                "required": " ".join(req.group(1).split()) if req else "",
                "current": " ".join(cur.group(1).split()) if cur else "",
            }
        )
    deprecated = [{"package": m.group(1).strip(), "note": m.group(2).strip()[:200]} for m in _DEPRECATED.finditer(text)]
    codes = sorted(set(re.findall(r"npm (?:error|ERR!) code (E[A-Z0-9]+)", text)))
    conflict = []
    if "ERESOLVE" in text:
        for line in text.splitlines():
            line = re.sub(r"^npm (?:error|ERR!)\s*", "", line).strip()
            if line.startswith(("While resolving", "Found:", "Could not resolve dependency", "peer ", "Conflicting peer dependency")):
                conflict.append(line[:200])
    return {"engines": engines, "deprecated": deprecated, "codes": codes, "peer_conflict": conflict[:12]}


# ------------------------------------------------------------------ npm audit and OSV


def parse_npm_audit(text: str) -> dict:
    """npm audit --json (npm 7+): severity counts and one row per advisory."""
    try:
        data = json.loads(text or "{}")
    except json.JSONDecodeError:
        return {"readable": False, "counts": {}, "advisories": [], "error": "npm audit output is not JSON"}
    if not isinstance(data, dict):
        return {"readable": False, "counts": {}, "advisories": [], "error": "npm audit output is not an object"}
    if data.get("error"):
        err = data["error"]
        return {"readable": False, "counts": {}, "advisories": [], "error": str(err.get("summary") if isinstance(err, dict) else err)[:200]}
    counts = dict(((data.get("metadata") or {}).get("vulnerabilities") or {}))
    rows = []
    for name, vuln in (data.get("vulnerabilities") or {}).items():
        if not isinstance(vuln, dict):
            continue
        for via in vuln.get("via") or []:
            if isinstance(via, dict):
                rows.append(
                    {
                        "package": name,
                        "severity": str(via.get("severity") or vuln.get("severity") or ""),
                        "title": str(via.get("title") or "")[:160],
                        "url": str(via.get("url") or ""),
                        "range": str(via.get("range") or ""),
                    }
                )
    rows.sort(key=lambda row: (-["info", "low", "moderate", "high", "critical"].index(row["severity"]) if row["severity"] in ["info", "low", "moderate", "high", "critical"] else 0, row["package"]))
    return {"readable": True, "counts": {k: int(v) for k, v in counts.items() if isinstance(v, int)}, "advisories": rows[:60]}


def parse_osv_batch(pairs: list[tuple[str, str]], body: dict) -> list[dict]:
    """OSV /v1/querybatch reply, matched back to the (name, version) pairs asked."""
    results = body.get("results") if isinstance(body, dict) else None
    if not isinstance(results, list) or len(results) != len(pairs):
        raise ValueError("OSV batch reply does not match the query")
    rows = []
    for (name, version), result in zip(pairs, results):
        ids = sorted(str(v.get("id")) for v in (result or {}).get("vulns") or [] if isinstance(v, dict) and v.get("id"))
        if ids:
            rows.append({"package": name, "version": version, "ids": ids, "malicious": [i for i in ids if i.startswith("MAL-")]})
    return rows


# ------------------------------------------------------------------ install behaviour


_STRACE_LINE = re.compile(r"^(?:\[pid\s+(\d+)\]\s+|(\d+)\s+)?(\w+)\((.*)$")
_INET = re.compile(r'sin_port=htons\((\d+)\).*?sin_addr=inet_addr\("([^"]+)"\)')
_INET6 = re.compile(r'sin6_port=htons\((\d+)\).*?inet_pton\(AF_INET6,\s*"([^"]+)"')
_UNIX = re.compile(r'sun_path="([^"]*)"')
_STR = re.compile(r'"((?:[^"\\]|\\.)*)"')
_RESULT = re.compile(r"\)\s*=\s*(-?\d+|\?)\s*(\w+)?")
WRITE_FLAGS = ("O_WRONLY", "O_RDWR", "O_CREAT", "O_TRUNC", "O_APPEND")


def parse_strace(text: str) -> dict:
    """strace -f -e trace=connect,openat,execve,unlink,rename(...) output."""
    connects, writes, execs, removes, renames = [], [], [], [], []
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or "resumed>" in line.split("(", 1)[0] or line.startswith(("+++", "---")):
            continue
        match = _STRACE_LINE.match(line)
        if not match:
            continue
        pid = match.group(1) or match.group(2) or ""
        call, rest = match.group(3), match.group(4)
        result = _RESULT.search(rest)
        outcome = (result.group(2) or result.group(1)) if result else "unfinished"
        if call == "connect":
            inet = _INET.search(rest) or _INET6.search(rest)
            if inet:
                port, addr = inet.group(1), inet.group(2)
                connects.append({"pid": pid, "addr": addr, "port": int(port), "result": outcome, "dns": port == "53"})
            else:
                unix = _UNIX.search(rest)
                if unix:
                    connects.append({"pid": pid, "addr": "unix:" + unix.group(1), "port": 0, "result": outcome, "dns": "nscd" in unix.group(1)})
        elif call in {"openat", "open"}:
            if any(flag in rest for flag in WRITE_FLAGS):
                found = _STR.search(rest)
                if found:
                    writes.append({"pid": pid, "path": found.group(1), "result": outcome})
        elif call == "execve":
            found = _STR.findall(rest)
            if found:
                argv = re.search(r"\[(.*?)\]", rest)
                execs.append({"pid": pid, "path": found[0], "argv": argv.group(1)[:200] if argv else "", "result": outcome})
        elif call in {"unlink", "unlinkat"}:
            found = _STR.search(rest)
            if found:
                removes.append({"pid": pid, "path": found.group(1), "result": outcome})
        elif call in {"rename", "renameat", "renameat2"}:
            found = _STR.findall(rest)
            if len(found) >= 2:
                renames.append({"pid": pid, "from": found[0], "to": found[1], "result": outcome})
    return {"connect": connects, "write": writes, "execve": execs, "unlink": removes, "rename": renames}


def parse_hook_log(text: str) -> dict:
    """JSON lines written by hook.cjs. Unreadable lines are counted, not trusted."""
    net, fs_ops, procs, env, native = [], [], [], [], []
    bad = 0
    for raw in (text or "").splitlines():
        if not raw.strip():
            continue
        try:
            row = json.loads(raw)
        except json.JSONDecodeError:
            bad += 1
            continue
        if not isinstance(row, dict):
            bad += 1
            continue
        kind = row.get("t")
        if kind == "net":
            net.append({k: row.get(k) for k in ("api", "host", "port", "url", "blocked", "pid")})
        elif kind == "fs":
            fs_ops.append({k: row.get(k) for k in ("op", "path", "allowed", "blocked", "pid")})
        elif kind == "proc":
            procs.append({k: row.get(k) for k in ("api", "cmd", "args", "pid")})
        elif kind == "env":
            env.append(str(row.get("key") or ""))
        elif kind == "native":
            native.append(str(row.get("path") or ""))
        else:
            bad += 1
    return {"net": net, "fs": fs_ops, "proc": procs, "env": sorted(set(k for k in env if k)), "native": sorted(set(native)), "unreadable": bad}


_SANDBOX_DENY = re.compile(r"Sandbox:\s+(.+?)\((\d+)\)\s+deny\(\d+\)\s+(\S+)\s*(.*)$")


def parse_sandbox_log(text: str, names: set[str] | None = None) -> list[dict]:
    """macOS unified log lines from `log show --predicate 'sender=="Sandbox"'`.

    Only lines for process names we started (sh, node, and children we saw) are kept,
    because the unified log also carries other apps' sandbox reports.
    """
    keep = names or {"sh", "bash", "dash", "zsh", "node", "curl", "wget", "python3", "python", "perl", "nc"}
    rows = []
    for line in (text or "").splitlines():
        if "System Policy" in line:
            continue
        match = _SANDBOX_DENY.search(line)
        if not match:
            continue
        proc = match.group(1).strip()
        if proc not in keep:
            continue
        rows.append({"proc": proc, "pid": int(match.group(2)), "op": match.group(3), "target": match.group(4).strip()[:200]})
    return rows


def _inside(path: str, roots: list[str]) -> bool:
    if not path:
        return True
    norm = os.path.normpath(path)
    for root in roots:
        root = os.path.normpath(root)
        if norm == root or norm.startswith(root + os.sep):
            return True
    return False


IGNORED_WRITE_PREFIXES = ("/dev/", "/proc/", "/sys/")


def install_summary(hook: dict, strace: dict | None, sandbox_denials: list[dict], ok_roots: list[str], tmp_roots: list[str]) -> dict:
    """Merge what each mechanism saw. Each row names the mechanism that observed it."""
    hosts: dict[str, set] = {}
    for row in hook.get("net") or []:
        host = str(row.get("host") or row.get("url") or "?")
        port = row.get("port")
        key = f"{host}:{port}" if port not in (None, "", 0) else host
        hosts.setdefault(key, set()).add("Node hook")
    for row in (strace or {}).get("connect") or []:
        addr = str(row.get("addr"))
        if addr.startswith("unix:") and not row.get("dns"):
            continue
        key = f"{addr}:{row.get('port')}" if row.get("port") else addr
        if row.get("dns"):
            key += " (DNS)"
        hosts.setdefault(key, set()).add("strace+unshare")
    for row in sandbox_denials:
        if row["op"].startswith("network"):
            target = row["target"] or "network"
            if "mDNSResponder" in target:
                target = f"DNS lookup by {row['proc']} (mDNSResponder)"
            hosts.setdefault(target, set()).add("sandbox-exec")

    files: dict[str, dict] = {}
    allowed = ok_roots + tmp_roots

    def note(path: str, op: str, mechanism: str, blocked: bool = False) -> None:
        if not path or path.startswith(IGNORED_WRITE_PREFIXES) or _inside(path, allowed):
            return
        row = files.setdefault(path, {"path": path, "ops": set(), "observed_by": set(), "blocked": False})
        row["ops"].add(op)
        row["observed_by"].add(mechanism)
        row["blocked"] = row["blocked"] or blocked

    for row in hook.get("fs") or []:
        if row.get("op") in {"read"}:
            continue
        note(str(row.get("path") or ""), str(row.get("op") or "write"), "Node hook", bool(row.get("blocked")))
    for row in (strace or {}).get("write") or []:
        if str(row.get("result")) == "-1" or str(row.get("result", "")).startswith("E"):
            note(row["path"], "open-write", "strace+unshare", True)
        else:
            note(row["path"], "open-write", "strace+unshare")
    for row in (strace or {}).get("unlink") or []:
        note(row["path"], "unlink", "strace+unshare")
    for row in (strace or {}).get("rename") or []:
        note(row["to"], "rename", "strace+unshare")
    for row in sandbox_denials:
        if row["op"].startswith("file-write"):
            note(row["target"], row["op"], "sandbox-exec", True)

    procs: list[dict] = []
    seen = set()
    for row in hook.get("proc") or []:
        key = ("hook", str(row.get("cmd")))
        if key not in seen:
            seen.add(key)
            procs.append({"cmd": str(row.get("cmd"))[:160], "observed_by": "Node hook"})
    for row in (strace or {}).get("execve") or []:
        key = ("strace", row["path"])
        if key not in seen:
            seen.add(key)
            procs.append({"cmd": row["path"][:160], "observed_by": "strace+unshare"})

    env_keys = list(hook.get("env") or [])
    secrets = [key for key in env_keys if is_secret_key(key)]
    return {
        "hosts": [{"host": host, "observed_by": sorted(by)} for host, by in sorted(hosts.items())],
        "files_outside": [
            {"path": row["path"], "ops": sorted(row["ops"]), "observed_by": sorted(row["observed_by"]), "blocked": row["blocked"]}
            for row in sorted(files.values(), key=lambda r: r["path"])
        ][:40],
        "processes": procs[:40],
        "env_keys": env_keys[:80],
        "secret_keys": secrets,
        # A secret-like key read and a network attempt in the same run. The gate blocks on it.
        "secret_send": bool(secrets) and bool(hosts),
        "native_addons": list(hook.get("native") or [])[:20],
    }


# ------------------------------------------------------------------ React and risky code


RISKY = (
    ("dangerouslySetInnerHTML (non-literal)", re.compile(r"dangerouslySetInnerHTML\s*[:=]\s*\{?\s*\{\s*__html\s*:\s*(?![\s'\"`])")),
    ("eval or new Function", re.compile(r"(?<![\w.$])eval\s*\(|\bnew\s+Function\s*\(")),
    ("innerHTML assignment", re.compile(r"\.(?:inner|outer)HTML\s*(?:\+)?=(?!=)")),
    ("javascript: URL", re.compile(r"[\"'`]\s*javascript:", re.I)),
)
CODE_SUFFIXES = (".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx")


def scan_risky(files: dict[str, str]) -> dict:
    """{relative path: text} -> counts per pattern and file:line hits (first 20 per pattern)."""
    counts = {name: 0 for name, _ in RISKY}
    hits: dict[str, list[str]] = {name: [] for name, _ in RISKY}
    for path, text in sorted(files.items()):
        for number, line in enumerate(text.splitlines(), 1):
            if len(line) > 4000:
                line = line[:4000]
            for name, pattern in RISKY:
                if pattern.search(line):
                    counts[name] += 1
                    if len(hits[name]) < 20:
                        hits[name].append(f"{path}:{number}")
    return {"counts": counts, "hits": hits}


def first_error_lines(text: str, limit: int = 6) -> list[str]:
    lines = [line.rstrip() for line in (text or "").splitlines() if line.strip()]
    marked = [line for line in lines if re.search(r"\b(?:Error|ERR!|error|not ok|failed|FAIL)\b", line)]
    picked = marked[:limit] or lines[-limit:]
    return [line[:240] for line in picked]
