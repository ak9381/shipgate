"""Dependency checks for a CI release artefact.

When the artefact's package.json adds or changes a dependency, each one gets the same checks as
'install <name>@<version>': the live npm registry when SHIPGATE_REGISTRY=live, else a local fixture.
No base package.json is sent with the webhook, so every listed dependency counts as new. That is the
fail-closed reading. Anything that cannot be pinned or looked up becomes a blocking finding.
Package data is data. Nothing in it is executed.
"""

from __future__ import annotations

import json
import posixpath
from dataclasses import dataclass, field
from typing import Callable

from shipgate.models import Finding

MAX_DEPENDENCIES = 10
SECTIONS = ("dependencies", "devDependencies", "optionalDependencies")
# Vendored tarballs (file:vendor/x.tgz) read for one release: each and all together.
VENDORED_MAX_FILES = 4
VENDORED_MAX_BYTES = 5 * 1024 * 1024
VENDORED_SOURCE = "vendored file in the repo, read from the release"

# (relative path) -> (bytes, "") or (None, problem). The engine reads the artefact, then the signed "vendored" field.
LocalReader = Callable[[str], "tuple[bytes | None, str]"]


@dataclass
class DependencyResult:
    changes: list[str] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    checks: list[dict] = field(default_factory=list)
    sources: dict[str, str] = field(default_factory=dict)
    source: dict = field(default_factory=dict)
    fenced: list[dict] = field(default_factory=list)
    # Team ledger: (name, version, file hash) of each registry dependency, the versions a check marks malicious
    # (name, version, file hash, reason, who), and the ledger rows' untrusted text for the evidence fence.
    pairs: list[tuple[str, str, str]] = field(default_factory=list)
    malicious: list[tuple[str, str, str, str, str]] = field(default_factory=list)
    ledger_line: str = ""
    ledger_facts: list[dict] = field(default_factory=list)

    @property
    def label(self) -> str:
        if len(self.changes) <= 2:
            return ", ".join(self.changes)
        return ", ".join(self.changes[:2]) + f" and {len(self.changes) - 2} more"


def _block(rule: str, summary: str, detail: str) -> Finding:
    return Finding(rule, "block", summary, detail)


def _lock_version(lock: dict, name: str) -> str:
    packages = lock.get("packages") if isinstance(lock, dict) else None
    entry = packages.get(f"node_modules/{name}") if isinstance(packages, dict) else None
    if isinstance(entry, dict) and isinstance(entry.get("version"), str):
        return entry["version"]
    deps = lock.get("dependencies") if isinstance(lock, dict) else None
    entry = deps.get(name) if isinstance(deps, dict) else None
    if isinstance(entry, dict) and isinstance(entry.get("version"), str):
        return entry["version"]
    return ""


def _lock_entry(lock: dict, name: str) -> dict:
    packages = lock.get("packages") if isinstance(lock, dict) else None
    entry = packages.get(f"node_modules/{name}") if isinstance(packages, dict) else None
    if isinstance(entry, dict):
        return entry
    deps = lock.get("dependencies") if isinstance(lock, dict) else None
    entry = deps.get(name) if isinstance(deps, dict) else None
    return entry if isinstance(entry, dict) else {}


def local_path(spec: str, entry: dict | None = None) -> str | None:
    """The repo-relative path for a dependency that comes from a file or folder, else None (a registry package).

    The lockfile's "resolved" wins over package.json. "file:" and bare paths count; git and URLs do not.
    """
    entry = entry or {}
    for value in (str(entry.get("resolved") or ""), str(spec or "").strip()):
        if value.startswith("file:"):
            return value[5:]
        if value.startswith(("./", "../", "/", "~/")):
            return value
    if entry.get("link"):
        return str(entry.get("resolved") or "")
    return None


def _inside_repo(rel: str) -> str | None:
    """Normalised relative path, or None when it leaves the repo (absolute, ~, or ..)."""
    if not rel or rel.startswith(("/", "~", "\\")) or "\\" in rel:
        return None
    norm = posixpath.normpath(rel)
    if norm == ".." or norm.startswith("../") or norm == ".":
        return None
    return norm


def local_dependencies(package: dict, lock_text: str | None) -> list[tuple[str, str, dict]]:
    """(name, repo path as written, lock entry) for each dependency that comes from a file in the repo."""
    try:
        lock = json.loads(lock_text) if lock_text else {}
    except json.JSONDecodeError:
        lock = {}
    found = []
    for section in SECTIONS:
        value = package.get(section) if isinstance(package, dict) else None
        if not isinstance(value, dict):
            continue
        for name, spec in value.items():
            entry = _lock_entry(lock, str(name))
            rel = local_path(str(spec), entry)
            if rel is not None and all(item[0] != str(name) for item in found):
                found.append((str(name), rel, entry))
    return sorted(found)


def pinned_dependencies(package: dict, lock_text: str | None) -> tuple[list[tuple[str, str]], list[Finding]]:
    """(name, exact version) for each listed dependency, plus blocking findings for any that cannot be pinned."""
    from shipgate.registry_live import _VERSION

    lock: dict = {}
    problems: list[Finding] = []
    if lock_text:
        try:
            lock = json.loads(lock_text)
        except json.JSONDecodeError:
            problems.append(_block("ci-dependency", "package-lock.json is not readable; fail closed", "lockfile"))
    wanted: dict[str, str] = {}
    local = {name for name, _rel, _entry in local_dependencies(package, lock_text)}
    for section in SECTIONS:
        value = package.get(section)
        if isinstance(value, dict):
            for name, spec in value.items():
                if str(name) not in local:  # a file in the repo is checked by local_report, never on npm
                    wanted.setdefault(str(name), str(spec))
    pinned: list[tuple[str, str]] = []
    for name in sorted(wanted):
        spec = wanted[name].strip()
        locked = _lock_version(lock, name)
        if _VERSION.match(spec) and locked and locked != spec:
            problems.append(_block("ci-dependency", f"{name}: package.json pins {spec} but the lockfile has {locked}; fail closed", "lockfile drift"))
            continue
        version = locked or (spec if _VERSION.match(spec) else "")
        if not version:
            problems.append(_block("ci-dependency", f"{name}: {spec} is not an exact version and no lockfile pins it; fail closed", "unpinned"))
            continue
        pinned.append((name, version))
    if len(pinned) > MAX_DEPENDENCIES:
        problems.append(
            _block("ci-dependency", f"{len(pinned)} dependencies listed; only {MAX_DEPENDENCIES} are checked per release; fail closed", "too many")
        )
        pinned = pinned[:MAX_DEPENDENCIES]
    return pinned, problems


def _fixture_body(name: str, version: str) -> dict | None:
    from shipgate import services

    for path in sorted(services.FIXTURES.glob("*.json")):
        try:
            body = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(body, dict) and body.get("package_name") == name and body.get("version") == version:
            return body
    return None


def _report(name: str, version: str) -> tuple[dict, dict, dict]:
    """(body, report, source) for one dependency, the same way 'install <name>@<version>' builds them."""
    from shipgate import registry_live, services
    from shipgate.preinstall import evaluate

    spec = f"{name}@{version}"
    if registry_live.enabled():
        body = services.pipeline_state(f"install {spec}")
        if body.get("registry_failed"):
            failed = str(body["registry_failed"])
            report = {
                "decision": "block",
                "checks": [{"id": "registry", "name": "registry lookup", "decision": "block", "reason": failed, "live": True}],
            }
            source = {"kind": "live", "label": "npm registry, live, lookup failed", "chip": "live npm", "read_at": "", "package": spec}
            return body, report, source
        label = str(body.get("registry_source") or "")
        source = {
            "kind": "live",
            "label": label,
            "chip": "live npm",
            "read_at": str(body.get("registry_read_at") or ""),
            "package": spec,
            "file_sha256": str(body.get("file_sha256") or ""),
            "previous_version": str(body.get("previous_version") or ""),
        }
        return body, evaluate(body, registry_live.now()), source
    fixture = _fixture_body(name, version)
    source = {"kind": "fixture", "label": services.FIXTURE_SOURCE, "chip": "fixture", "read_at": "", "package": spec}
    if fixture is None:
        report = {
            "decision": "block",
            "checks": [
                {
                    "id": "registry",
                    "name": "registry lookup",
                    "decision": "block",
                    "reason": f"no fixture for {spec} and the live registry is off; fail closed",
                }
            ],
        }
        return {}, report, source
    base = services._load_fixture()
    body = {key: base[key] for key in services.SERVICE_KEYS if key in base}
    body.update({key: value for key, value in fixture.items() if key not in services.SERVICE_KEYS})
    return body, evaluate(body, services.FIXED_CLOCK), source


def local_body(name: str, rel: str, entry: dict, read: LocalReader | None) -> dict:
    """A preinstall body for a package from a file in the repo. Read in memory; nothing is run.

    Missing or unreadable bytes leave "tarball_unreadable", so checks 8, e2 and e9 hold.
    """
    import hashlib

    from shipgate.registry_live import INSTALL_HOOKS, RUN_HOOKS, _clip, _tarball_facts
    from shipgate.scan import read_install_files

    version = str(entry.get("version") or "")
    body: dict = {
        "ecosystem": "npm",
        "package_name": name,
        "version": version or "unknown",
        "lock_version": version,
        "local_source": rel,
        "resolved": f"file:{rel}",
        "native_build": False,
        "lock_integrity_expected": str(entry.get("integrity") or ""),
    }
    norm = _inside_repo(rel)
    if norm is None:
        body["local_outside"] = True
        return body
    body["local_source"] = norm
    if not norm.endswith((".tgz", ".tar.gz", ".tar")):
        body["tarball_unreadable"] = "it is a folder, not a packed tarball, so its install code was not read"
        return body
    data, problem = read(norm) if read else (None, "no reader for vendored files")
    if data is None:
        body["tarball_unreadable"] = f"the file was not in the release ({problem[:160]})"
        return body
    body["_local_bytes"] = data
    body["tarball_bytes_sha512"] = hashlib.sha512(data).hexdigest()
    body["file_sha256"] = hashlib.sha256(data).hexdigest()
    texts, problem = read_install_files(data, {"package.json", "binding.gyp"})
    if problem or "package.json" not in texts:
        body["tarball_unreadable"] = problem or "the file has no package.json"
        return body
    try:
        manifest = json.loads(texts["package.json"])
    except ValueError:
        body["tarball_unreadable"] = "packed package.json is not JSON"
        return body
    if not isinstance(manifest, dict):
        body["tarball_unreadable"] = "packed package.json is not an object"
        return body
    scripts_raw = manifest.get("scripts") if isinstance(manifest.get("scripts"), dict) else {}
    body["scripts"] = {_clip(key, 50): _clip(value) for key, value in scripts_raw.items() if key in RUN_HOOKS}
    body["native_build"] = "binding.gyp" in texts or bool(manifest.get("gypfile"))
    body["licence"] = _clip(manifest.get("license") if isinstance(manifest.get("license"), str) else "", 100)
    facts = _tarball_facts(data, scripts_raw)
    for key in ("source_excerpt", "source_excerpt_path", "tarball_metadata", "tarball_unreadable"):
        if key in facts:
            body[key] = facts[key]
    if not body["scripts"] and not body["native_build"]:
        body["install_code"] = "none"
    elif "source_excerpt" not in body and "tarball_unreadable" not in body:
        body["install_command_only"] = "; ".join(f"{key}: {value}" for key, value in body["scripts"].items())
    body.setdefault(
        "tarball_metadata",
        {"name": manifest.get("name"), "version": manifest.get("version"), "scripts": {k: scripts_raw.get(k) for k in INSTALL_HOOKS if scripts_raw.get(k)}},
    )
    return body


def _bounded_reader(read: LocalReader | None) -> LocalReader | None:
    """Caps on vendored reads for one release: number of files and total bytes. Over a cap reads as not read."""
    if read is None:
        return None
    used = {"files": 0, "bytes": 0}

    def capped(rel: str) -> tuple[bytes | None, str]:
        if used["files"] >= VENDORED_MAX_FILES:
            return None, f"over {VENDORED_MAX_FILES} vendored files in one release"
        used["files"] += 1
        data, problem = read(rel)
        if data is not None and used["bytes"] + len(data) > VENDORED_MAX_BYTES:
            return None, f"vendored files are over the {VENDORED_MAX_BYTES} byte cap"
        if data is not None:
            used["bytes"] += len(data)
        return data, problem

    return capped


def check_artefact(package: dict, lock_text: str | None, read_local: LocalReader | None = None, team: str = "") -> DependencyResult:
    """Run the install checks on every dependency the artefact's package.json lists.

    A dependency from a file in the repo is never looked up on npm. It gets the local checks instead,
    on the vendored tarball's own bytes (read_local), and always holds for a person.
    team "" is the shared CI team: a shared registry token's laptops use the same "" (registry_proxy.caller).
    """
    from shipgate import registry_live, services
    from shipgate.preinstall import evaluate_local

    result = DependencyResult()
    if not isinstance(package, dict):
        return result
    reader = _bounded_reader(read_local)
    for name, rel, entry in local_dependencies(package, lock_text):
        body = local_body(name, rel, entry, reader)
        spec = f"{name}@{body['version']}"
        result.changes.append(spec)
        report = evaluate_local(body)
        source = {
            "kind": "vendored",
            "label": VENDORED_SOURCE,
            "chip": "vendored",
            "read_at": "",
            "package": spec,
            "path": str(body.get("local_source") or "")[:200],
            "file_sha256": str(body.get("file_sha256") or ""),
        }
        if not result.source:
            result.source = source
        _add_checks(result, spec, report, lambda _item: VENDORED_SOURCE)
        # Untrusted text from the file. build_bundle puts meta inside the nonce fence.
        result.fenced.append({"package": spec, "source": f"vendored file {source['path']}", "install_scripts": body.get("scripts")})
    pinned, problems = pinned_dependencies(package, lock_text)
    result.findings.extend(problems)
    for name, version in pinned:
        spec = f"{name}@{version}"
        result.changes.append(spec)
        body, report, source = _report(name, version)
        if not result.source:
            result.source = source
        live = source.get("kind") == "live"

        def label(item: dict, live: bool = live, source: dict = source) -> str:
            live_check = live and (item.get("id") in registry_live.LIVE_CHECK_IDS or item.get("id") == "registry")
            return source["label"] if live_check else services.FIXTURE_SOURCE

        _add_checks(result, spec, report, label)
        if live and body and not body.get("registry_failed"):
            result.fenced.append(registry_live.fenced_facts(body))
        _note_pair(result, name, version, lock_text, body, report)
    _add_ledger(result, team)
    return result


def _note_pair(result: DependencyResult, name: str, version: str, lock_text: str | None, body: dict, report: dict) -> None:
    """The lockfile's file hash, kept only when the live registry names the same file. Else "" (no exact match)."""
    try:
        lock = json.loads(lock_text) if lock_text else {}
    except json.JSONDecodeError:
        lock = {}
    integrity = str(_lock_entry(lock, name).get("integrity") or "")
    served = str((body.get("lock_integrity") or {}).get(f"{name}@{version}") or "")
    file_hash = integrity if integrity and integrity == served else ""
    result.pairs.append((name, version, file_hash))
    # preinstall marks a malicious hit explicitly; a failed lookup never carries the mark. Check 7 is a file hash.
    hit = next((item for item in report["checks"] if item.get("malicious") is True and item["decision"] == "block"), None)
    if hit is not None:
        result.malicious.append((name, version, file_hash, str(hit.get("reason") or ""), "OSV" if hit.get("id") == "5" else "release check"))


def _add_ledger(result: DependencyResult, team: str) -> None:
    """The team ledger changes the words only. An approval adds an info line and never clears the route: the release
    still makes its call. A blocked row adds a blocking finding. The person's reason goes only into the fence (and
    the console row); finding summaries are spoken, so they never carry it."""
    from shipgate import ledger

    approved = []
    for (name, version), words in ledger.release_words(team, "npm", result.pairs).items():
        spec = f"{name}@{version}"
        blocked = words["kind"] == "blocked"
        result.findings.append(Finding("ledger-blocked" if blocked else "ledger-approved", "block" if blocked else "info",
                                       f"{spec}: {words['spoken']}", "team ledger"))
        result.sources["ledger-blocked" if blocked else "ledger-approved"] = LEDGER_SOURCE
        result.checks.append({"id": "ledger", "name": "team ledger", "decision": "block" if blocked else "allow",
                              "reason": words["line"], "package": spec, "source": LEDGER_SOURCE})
        result.ledger_facts.append({"package": spec, "ledger": words["kind"], "reason_spoken_by_a_person": words["reason"]})
        if not blocked:
            approved.append(words)
    if approved:
        # The phone's line, from fixed words and validated handles only (never the reason).
        first = approved[0]
        if len(approved) == 1:
            result.ledger_line = f"One dependency was approved on a laptop by {first['who']} on {first['day']}."
        else:
            result.ledger_line = f"{len(approved)} dependencies were approved on a laptop, the first by {first['who']} on {first['day']}."


LEDGER_SOURCE = "team approvals ledger"


PROCESS_NOTES = {"route", "saved reason", "undecided"}


def _add_checks(result: DependencyResult, spec: str, report: dict, label: Callable[[dict], str]) -> None:
    for item in report["checks"]:
        item = dict(item)
        item["package"] = spec
        item["source"] = label(item)
        result.checks.append(item)
        if item["decision"] == "allow":
            continue
        if item.get("name") in PROCESS_NOTES and item["decision"] != "block":
            # The gate's own process notes (route, saved reason, "a check held") restate holds already listed; they
            # are not package risks (payments-day release, 4 Dec 2026). A blocking one is never dropped.
            continue
        rule = "registry-lookup" if item["id"] == "registry" else f"preinstall-{item['id']}"
        result.sources[rule] = item["source"]
        result.findings.append(
            Finding(
                rule,
                "block" if item["decision"] == "block" else "high",
                f"{spec}: {item['reason']}",
                item["name"],
                excerpt_text=str((item.get("excerpt") or {}).get("text") or "") if isinstance(item.get("excerpt"), dict) else "",
            )
        )
