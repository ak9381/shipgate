"""Metadata triage, static rules, fast router, typosquat, campaign fingerprint."""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from shipgate.high_impact import SCOPED, UNSCOPED
from shipgate.models import Finding

POPULAR = UNSCOPED + SCOPED
SCOPED_POPULAR = tuple(name for name in SCOPED if name.startswith("@") and "/" in name)

HOOK_KEYS = {"preinstall", "install", "postinstall", "prepare"}
SUSPICIOUS = (
    "curl ",
    "wget ",
    "bash -c",
    "node -e",
    "powershell",
    "169.254.169.254",
    "metadata.google.internal",
    "/dev/tcp",
)
BLOCK_RULES = {
    "path-traversal",
    "tarball-oversize",
    "tarball-too-many",
    "tarball-symlink",
    "tarball-malformed",
    "tarball-path-length",
    "phantom-url",
    "resolution-failed",
    "advisory-unknown",
}
REGISTRY_HOSTS = {"registry.npmjs.org", "registry.yarnpkg.com"}


def resolution_failed(reason: str) -> Finding:
    return Finding("resolution-failed", "block", "resolution failed; fail closed", reason[:300])


def levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if abs(len(a) - len(b)) > 2:
        return 3
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def canonicalize(name: str) -> str:
    mapped = {"0": "o", "1": "l", "3": "e", "5": "s"}
    chars = []
    for char in name.lower():
        if char in "-_.":
            continue
        chars.append(mapped.get(char, char))
    return "".join(chars)


def _scope(name: str) -> str:
    if name.startswith("@") and "/" in name:
        return name.split("/", 1)[0]
    return ""


def _bigrams(text: str) -> set[str]:
    if len(text) < 2:
        return {text} if text else set()
    return {text[i : i + 2] for i in range(len(text) - 1)}


def damerau(left: str, right: str) -> int:
    if abs(len(left) - len(right)) > 2:
        return 3
    rows = len(left) + 1
    cols = len(right) + 1
    table = [[0] * cols for _ in range(rows)]
    for i in range(rows):
        table[i][0] = i
    for j in range(cols):
        table[0][j] = j
    for i in range(1, rows):
        for j in range(1, cols):
            cost = 0 if left[i - 1] == right[j - 1] else 1
            table[i][j] = min(table[i - 1][j] + 1, table[i][j - 1] + 1, table[i - 1][j - 1] + cost)
            if i > 1 and j > 1 and left[i - 1] == right[j - 2] and left[i - 2] == right[j - 1]:
                table[i][j] = min(table[i][j], table[i - 2][j - 2] + 1)
    return table[-1][-1]


def typosquat(name: str) -> Finding | None:
    raw = name.strip()
    if not raw or raw in POPULAR:
        return None
    scope = _scope(raw)
    candidate = canonicalize(raw.split("/")[-1] if scope else raw)
    if not candidate:
        return None
    limit = 1 if len(candidate) <= 8 else 2
    candidate_grams = _bigrams(candidate)
    for popular in POPULAR:
        if _scope(popular) != scope:
            continue
        popular_base = popular.split("/")[-1]
        target = canonicalize(popular_base)
        if candidate == target and raw.split("/")[-1].lower() != popular_base.lower():
            return Finding("typosquat", "high", f"{name} canonicalizes to {popular}", popular)
        if not candidate_grams & _bigrams(target):
            continue
        distance = damerau(candidate, target)
        if 0 < distance <= limit:
            return Finding(
                "typosquat",
                "high",
                f"{name} is Damerau-Levenshtein {distance} from {popular}",
                popular,
            )
    return _scope_confusion(raw, scope, candidate)


def _scope_confusion(raw: str, scope: str, candidate: str) -> Finding | None:
    """@typess/node or types-node for @types/node: a near-miss scope, or the scope folded into the name."""
    for popular in SCOPED_POPULAR:
        if raw.lower() == popular:
            return None
        popular_scope, popular_base = popular.split("/", 1)
        if scope:
            base = raw.split("/", 1)[1].lower()
            if base != popular_base or scope.lower() == popular_scope:
                continue
            distance = damerau(canonicalize(scope[1:]), canonicalize(popular_scope[1:]))
            if 0 < distance <= 1:
                return Finding("typosquat", "high", f"{raw} has a scope one edit from {popular_scope}", popular)
        elif candidate == canonicalize(popular_scope[1:] + popular_base):
            return Finding("typosquat", "high", f"{raw} folds the scope of {popular} into the name", popular)
    return None


def age_finding(published_at: str | None, now: datetime | None = None) -> Finding | None:
    if not published_at:
        return None
    try:
        published = datetime.fromisoformat(published_at.replace("Z", "+00:00"))
    except ValueError:
        return Finding("age-unparsed", "medium", "publish time could not be parsed", published_at[:80])
    if published.tzinfo is None:
        published = published.replace(tzinfo=timezone.utc)
    moment = now or datetime.now(timezone.utc)
    if moment - published < timedelta(hours=72):
        return Finding("age-under-72h", "medium", "package was published less than 72 hours ago", published_at)
    return None


def script_findings(scripts: dict) -> list[Finding]:
    found: list[Finding] = []
    for key, value in (scripts or {}).items():
        text = str(value)
        lowered = text.lower()
        if key in HOOK_KEYS:
            found.append(Finding("install-hook", "high", f"lifecycle script {key}", text[:240]))
        for snippet in SUSPICIOUS:
            if snippet in lowered:
                found.append(
                    Finding("suspicious-script", "high", f"script {key} contains {snippet.strip()}", text[:240])
                )
                break
    return found


def binding_finding(file_names: list[str]) -> Finding | None:
    for name in file_names or []:
        if name.replace("\\", "/").split("/")[-1] == "binding.gyp":
            return Finding("binding-gyp", "high", "package lists binding.gyp", name[:180])
    return None


def publisher_finding(publisher: str | None, previous: str | None) -> Finding | None:
    if previous and publisher and previous != publisher:
        return Finding(
            "publisher-change",
            "high",
            f"publisher changed from {previous} to {publisher}",
        )
    return None


def hijack_new_dependencies(current: list[dict], previous: list[dict] | None) -> list[Finding]:
    """A hijack shape is a dependency present now that the previous version did not have, published under 72 hours ago."""
    if previous is None:
        return []
    previous_names = {str(item.get("name") or "") for item in previous}
    found: list[Finding] = []
    for dep in current or []:
        dep_name = str(dep.get("name") or "")
        if not dep_name or dep_name in previous_names:
            continue
        if age_finding(dep.get("published_at")):
            found.append(
                Finding(
                    "hijacked-release-shape",
                    "high",
                    f"newly added dependency {dep_name} was published under 72 hours ago",
                    str(dep.get("published_at") or ""),
                )
            )
    return found


def unsafe_dependency_url(spec: str) -> str | None:
    """Classify a dependency specifier. Does not resolve DNS and does not connect."""
    if not spec or "://" not in spec and not spec.startswith("git+") and not spec.startswith("file:"):
        return None
    raw = spec[4:] if spec.startswith("git+") else spec
    parsed = urlparse(raw)
    scheme = (parsed.scheme or "").lower()
    if scheme in {"", "file", "ftp", "gopher", "data"} or scheme not in {"https", "http"}:
        return f"scheme {scheme or 'unknown'} is not an allowlisted registry URL"
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host:
        return "dependency URL has no host"
    if host in REGISTRY_HOSTS and scheme == "https":
        return None
    return f"host {host} is not an allowlisted registry; not fetched"


def phantom_findings(dependencies: list[dict]) -> list[Finding]:
    found: list[Finding] = []
    for dep in (dependencies or [])[:500]:
        spec = str(dep.get("spec") or dep.get("resolved") or "")
        reason = unsafe_dependency_url(spec)
        if reason:
            found.append(
                Finding(
                    "phantom-url",
                    "block",
                    f"{dep.get('name') or 'dependency'} points at a URL",
                    reason,
                )
            )
    return found


def extract_deps(dry_run: dict | None, declared: list[dict] | None) -> list[dict]:
    deps: list[dict] = []
    for item in declared or []:
        if isinstance(item, dict):
            deps.append(
                {
                    "name": item.get("name"),
                    "version": item.get("version"),
                    "spec": item.get("spec") or item.get("resolved") or "",
                }
            )
    if isinstance(dry_run, dict):
        _walk_deps(dry_run, deps, 0)
    trimmed = []
    seen = set()
    for dep in deps:
        key = (dep.get("name"), dep.get("version"), dep.get("spec"))
        if key in seen:
            continue
        seen.add(key)
        trimmed.append(dep)
        if len(trimmed) >= 500:
            break
    return trimmed


def _walk_deps(node: object, out: list[dict], depth: int) -> None:
    if depth > 8 or len(out) >= 500:
        return
    if isinstance(node, dict):
        if "name" in node and ("version" in node or "spec" in node or "resolved" in node):
            out.append(
                {
                    "name": node.get("name"),
                    "version": node.get("version"),
                    "spec": node.get("spec") or node.get("resolved") or "",
                }
            )
        for value in node.values():
            _walk_deps(value, out, depth + 1)
    elif isinstance(node, list):
        for value in node:
            _walk_deps(value, out, depth + 1)


def triage_metadata(body: dict, dependencies: list[dict]) -> list[Finding]:
    findings: list[Finding] = []
    name = str(body.get("package_name") or "")
    squat = typosquat(name) if name else None
    if squat:
        findings.append(squat)
    age = age_finding(body.get("published_at"))
    if age:
        findings.append(age)
    pub = publisher_finding(body.get("publisher"), body.get("previous_publisher"))
    if pub:
        findings.append(pub)
    scripts = script_findings(body.get("scripts") or {})
    findings.extend(scripts)
    if body.get("scripts_inspected") is False:
        findings.append(Finding("scripts-not-inspected", "medium", "install scripts were not inspected"))
    binding = binding_finding(body.get("file_names") or [])
    if binding:
        findings.append(binding)
    findings.extend(phantom_findings(dependencies))
    raw_dependencies = body.get("dependencies") if isinstance(body.get("dependencies"), list) else dependencies
    previous = body.get("previous_dependencies") if "previous_dependencies" in body else None
    findings.extend(hijack_new_dependencies(raw_dependencies, previous))
    return findings


def fleet_canary_findings(files: dict[str, str] | None) -> list[Finding]:
    """A fleet config that sends a region at full weight is a voice hold.

    The region string is the file's own field. It is not a live city feed.
    """
    found: list[Finding] = []
    for path, text in (files or {}).items():
        if not str(path).endswith(".json"):
            continue
        try:
            import json

            body = json.loads(text)
        except (TypeError, ValueError):
            continue
        if not isinstance(body, dict) or body.get("kind") != "fleet_config":
            continue
        region = str(body.get("region") or "")
        percent = body.get("canary_percent")
        try:
            weight = float(percent) if percent is not None else 100.0
        except (TypeError, ValueError):
            weight = 100.0
        if region and weight >= 100:
            found.append(
                Finding(
                    "fleet-canary",
                    "high",
                    "fleet config pushes a region without a bounded canary",
                    f"{path} region {region} canary_percent {weight}",
                )
            )
    return found


def route_for(findings: list[Finding]) -> str:
    ids = {item.rule_id for item in findings}
    severities = {item.severity.lower() for item in findings}
    if ids & BLOCK_RULES or "block" in severities:
        return "block"
    if severities & {"high", "medium"}:
        return "voice"
    return "clear"


def fingerprint(package: str, rule_ids: list[str]) -> str:
    raw = (package or "") + "|" + ",".join(sorted(set(rule_ids)))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
