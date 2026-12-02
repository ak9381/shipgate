"""Dependency checks for a CI release artefact.

When the artefact's package.json adds or changes a dependency, each one gets the same checks as
'install <name>@<version>': the live npm registry when SHIPGATE_REGISTRY=live, else a local fixture.
No base package.json is sent with the webhook, so every listed dependency counts as new. That is the
fail-closed reading. Anything that cannot be pinned or looked up becomes a blocking finding.
Package data is data. Nothing in it is executed.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from shipgate.models import Finding

MAX_DEPENDENCIES = 10
SECTIONS = ("dependencies", "devDependencies", "optionalDependencies")


@dataclass
class DependencyResult:
    changes: list[str] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    checks: list[dict] = field(default_factory=list)
    sources: dict[str, str] = field(default_factory=dict)
    source: dict = field(default_factory=dict)
    fenced: list[dict] = field(default_factory=list)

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
    for section in SECTIONS:
        value = package.get(section)
        if isinstance(value, dict):
            for name, spec in value.items():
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


def check_artefact(package: dict, lock_text: str | None) -> DependencyResult:
    """Run the install checks on every dependency the artefact's package.json lists."""
    from shipgate import registry_live, services

    result = DependencyResult()
    if not isinstance(package, dict):
        return result
    pinned, problems = pinned_dependencies(package, lock_text)
    result.findings.extend(problems)
    for name, version in pinned:
        spec = f"{name}@{version}"
        result.changes.append(spec)
        body, report, source = _report(name, version)
        if not result.source:
            result.source = source
        live = source.get("kind") == "live"
        for item in report["checks"]:
            item = dict(item)
            item["package"] = spec
            live_check = live and (item.get("id") in registry_live.LIVE_CHECK_IDS or item.get("id") == "registry")
            item["source"] = source["label"] if live_check else services.FIXTURE_SOURCE
            result.checks.append(item)
            if item["decision"] == "allow":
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
        if live and body and not body.get("registry_failed"):
            result.fenced.append(registry_live.fenced_facts(body))
    return result
