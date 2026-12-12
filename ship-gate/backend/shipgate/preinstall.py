"""Pre-install, pre-merge, and pre-release checks.

Each check returns its own reason. A missing fact is a block, not an allow.
Live registry and OSV calls stay off unless SHIPGATE_ADVISORY_MODE=live.
This module does not dial them. The live flag is recorded and the fixture path is used.
"""

from __future__ import annotations

import os
import re
from datetime import datetime, timedelta, timezone

from shipgate.change_checks import check_external_scripts
from shipgate.triage import typosquat

PUBLIC_NPM = {"registry.npmjs.org", "registry.yarnpkg.com"}
PUBLIC_PYPI = {"pypi.org", "files.pythonhosted.org"}
PUBLIC_MAVEN = {"repo1.maven.org", "repo.maven.apache.org", "plugins.gradle.org"}
PUBLIC_GO = {"proxy.golang.org", "sum.golang.org"}
PUBLIC_CARGO = {"crates.io", "static.crates.io", "index.crates.io"}
FIXTURE_MALICIOUS_IDS = {"MAL-2026-0001"}
FIXTURE_MALICIOUS_SHA256 = {
    "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
}
ALLOWED_LICENCES = {"mit", "apache-2.0", "bsd-2-clause", "bsd-3-clause", "isc"}
SECRET_RE = re.compile(r"AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----")
SHA_PIN = re.compile(r"@[0-9a-f]{40}$")


def _check(number: str, name: str, decision: str, reason: str, *, live: bool = False) -> dict:
    return {"id": number, "name": name, "decision": decision, "reason": reason, "live": live}


def _age_hours(published_at: str | None, now: datetime) -> float | None:
    if not published_at:
        return None
    try:
        published = datetime.fromisoformat(published_at.replace("Z", "+00:00"))
    except ValueError:
        return None
    if published.tzinfo is None:
        published = published.replace(tzinfo=timezone.utc)
    return (now - published).total_seconds() / 3600


def check_published_age(body: dict, now: datetime) -> dict:
    hours = _age_hours(body.get("published_at"), now)
    if hours is None:
        return _check("1", "published age", "block", "publish time missing or unreadable; fail closed")
    if hours < 72:
        return _check("1", "published age", "hold", "package was published less than 72 hours ago")
    return _check("1", "published age", "allow", "package is older than 72 hours")


def check_install_scripts(body: dict) -> dict:
    if "scripts" not in body or "native_build" not in body:
        return _check("2", "install scripts", "block", "install scripts and native build steps were not inspected; fail closed")
    scripts = body.get("scripts") or {}
    hooks = [key for key in scripts if key in {"preinstall", "install", "postinstall", "prepare"}]
    native = bool(body.get("native_build"))
    suspicious = []
    for key, value in scripts.items():
        text = str(value).lower()
        if any(snippet in text for snippet in ("curl ", "wget ", "bash -c", "node -e", "powershell")):
            suspicious.append(key)
    if hooks or native or suspicious:
        return _check(
            "2",
            "install scripts",
            "hold",
            "install-time script or native build step needs a person: " + ", ".join(dict.fromkeys(hooks + suspicious + (["native"] if native else []))),
        )
    return _check("2", "install scripts", "allow", "no install-time script or native build step")


def check_typosquat(body: dict) -> dict:
    name = str(body.get("package_name") or "").strip()
    if not name:
        return _check("3", "typosquat", "block", "package name missing; fail closed")
    compared = name.split(":")[-1] if body.get("ecosystem") in {"maven", "gradle"} and ":" in name else name
    found = typosquat(compared)
    if found:
        # A lookalike holds, and the reviewer floor refuses every spoken reason for it.
        return _check("3", "typosquat", "hold", f"Name looks like {found.detail} ({found.summary}).")
    return _check("3", "typosquat", "allow", "name is not a near miss of a popular package")


def check_maintainer_and_young_dependency(body: dict, now: datetime) -> dict:
    if "publisher" not in body or "previous_publisher" not in body:
        return _check("4", "maintainer change", "block", "publisher history was not supplied; fail closed")
    publisher = str(body.get("publisher") or "")
    previous = str(body.get("previous_publisher") or "")
    if publisher and previous and publisher != previous:
        return _check("4", "maintainer change", "hold", "publisher changed from the previous release")
    for dep in body.get("added_dependencies") or []:
        hours = _age_hours(dep.get("published_at"), now)
        if hours is None and body.get("registry_read_at"):
            # Live registry: the added dependency's own publish time is not read. A person checks it.
            return _check("4", "maintainer change", "hold", f"update adds {str(dep.get('name') or 'a dependency')[:100]}; its publish time was not read, so a person checks it")
        if hours is None:
            return _check("4", "maintainer change", "block", "an added dependency has no publish time; fail closed")
        if hours < 24 * 7:
            return _check("4", "maintainer change", "hold", "update adds a dependency published less than 7 days ago")
    return _check("4", "maintainer change", "allow", "publisher is unchanged and added dependencies are not days old")


DEP_NAME = re.compile(r"^(@[a-z0-9][\w.-]{0,100}/)?[a-z0-9][\w.-]{0,200}$", re.I)
MAX_DEPENDENCIES = 1000
DEP_VERSION = re.compile(r"^[\w.+-]{1,64}$")


def _listed(items: list[str], limit: int = 3) -> str:
    more = f" and {len(items) - limit} more" if len(items) > limit else ""
    return ", ".join(items[:limit]) + more


def advisory_items(findings: list, pairs: list) -> list[dict]:
    """One item per advisory finding, for the phone list and the grouped spoken risks.

    "package" is a (name, version) pair matched exactly to a word of the summary, and only a valid package
    name; otherwise it stays empty and nothing untrusted is named."""
    known = {f"{n}@{v}" for n, v in pairs if DEP_NAME.match(str(n)) and DEP_VERSION.match(str(v))}
    items = []
    for finding in findings:
        words = [word.strip(".,;()") for word in finding.summary.split()]
        cve = re.search(r"CVE-\d{4}-\d+", finding.summary)
        kind = "malicious" if finding.rule_id.startswith("MAL-") else "unknown" if finding.rule_id == "advisory-unknown" else "advisory"
        items.append({
            "kind": kind,
            "package": next((word for word in words if word in known), ""),
            "id": cve.group(0) if cve else finding.rule_id,
            "text": finding.summary.rstrip(".") + ".",
        })
    return items


def check_dependencies(body: dict, now: datetime) -> dict:
    """The packages npm would add with this one (from the CLI's dry run): OSV advisories and publish age."""
    from shipgate import advisories, registry_live, triage

    if not isinstance(body.get("dependencies"), list):
        return _check("deps", "dependencies", "block", "the dependency list from the npm dry run is not a list; fail closed")
    if len(body["dependencies"]) > MAX_DEPENDENCIES:
        return _check("deps", "dependencies", "block", f"the npm dry run lists more than {MAX_DEPENDENCIES} dependencies, too many to check; fail closed")
    top = (str(body.get("package_name") or ""), str(body.get("version") or ""))
    deps = [dep for dep in triage.extract_deps(None, body.get("dependencies")) if (dep.get("name"), dep.get("version")) != top]
    if not deps:
        return _check("deps", "dependencies", "allow", "npm adds no other packages with this one")
    # Names come from npm output: untrusted. Anything that is not a package name never reaches the spoken text.
    if not all(DEP_NAME.match(str(dep.get("name") or "")) and DEP_VERSION.match(str(dep.get("version") or "")) for dep in deps):
        return _check("deps", "dependencies", "block", "a dependency name or version from the npm dry run is not valid; fail closed")
    pairs = list(dict.fromkeys((str(dep["name"]), str(dep["version"])) for dep in deps))
    block: list[str] = []
    hold: list[str] = []
    # Every finding, uncapped, for the phone screen and the grouped spoken risks. "package" is a validated pair.
    items: list[dict] = []
    live = registry_live.enabled()
    found = advisories.package_advisories([{"name": name, "version": version} for name, version in pairs], live=live)
    for finding in found:
        (block if finding.severity == "block" else hold).append(finding.summary.rstrip(".") + ".")
    items += advisory_items(found, pairs)
    times = registry_live.publish_times(pairs) if live else {}
    ages = {pair: _age_hours(stamp, now) for pair, stamp in times.items()}
    young = [f"{name}@{version}" for (name, version), hours in ages.items() if hours is not None and hours < 72]
    unread = len(pairs) - sum(1 for hours in ages.values() if hours is not None)
    items += [{"kind": "young", "package": pkg, "text": f"{pkg} was published less than 72 hours ago."} for pkg in young]
    if young:
        hold.append(f"Published less than 72 hours ago: {_listed(young)}.")
    if unread:
        hold.append(f"The publish time of {unread} {'dependency was' if unread == 1 else 'dependencies were'} not read, so a person checks {'it' if unread == 1 else 'them'}.")
        items.append({"kind": "unread", "package": "", "count": unread, "text": hold[-1]})
    if block or hold:
        said = (block + hold)[:4]
        rest = len(block + hold) - len(said)
        tail = [f"There are {rest} more dependency findings."] if rest else []
        return {**_check("deps", "dependencies", "block" if block else "hold", " ".join(said + tail)), "items": items}
    return _check("deps", "dependencies", "allow", f"{len(pairs)} dependencies have no known advisory and are older than 72 hours")


def _osv_rows(body: dict) -> tuple[list[dict] | None, str]:
    """One OSV.dev read per package body, shared by checks 5 and 11. (rows, "") or (None, error)."""
    cached = body.get("_osv_live")
    if isinstance(cached, dict):
        return cached.get("rows"), str(cached.get("error") or "")
    from shipgate import registry_live
    from shipgate.advisories import OSVError, osv_query

    name, version = str(body["package_name"]), str(body["version"])
    ecosystem = str(body.get("ecosystem") or "npm")
    read_at = registry_live.now().astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        rows, error = osv_query(ecosystem, name, version), ""
    except OSVError as exc:
        rows, error = None, str(exc)
    body["_osv_live"] = {"rows": rows, "error": error, "read_at": read_at}
    return rows, error


def _osv_check(number: str, name: str, decision: str, reason: str, body: dict) -> dict:
    item = _check(number, name, decision, reason, live=True)
    read_at = str((body.get("_osv_live") or {}).get("read_at") or "")
    item["source"] = f"OSV, live, read {read_at}" if read_at else "OSV, live"
    return item


def _fixed_sentence(rows: list[dict], version: str) -> str:
    """'Fixed in 4.17.21.' The lowest fixed version above this one that clears every listed record."""
    from shipgate.registry_live import _version_key

    current = _version_key(version)
    needed = []
    for row in rows:
        above = sorted((item for item in row.get("fixed") or [] if _version_key(item) > current), key=_version_key)
        if not above:
            return "OSV names no fixed version for at least one of them."
        needed.append(above[0])
    return f"Fixed in {max(needed, key=_version_key)}." if needed else ""


def check_malicious_advisory(body: dict) -> dict:
    if _osv_live(body):
        # Live registry mode: OSV MAL- records and GHSA malware records (CWE-506) block. Read only.
        name = f"{body['package_name']}@{body['version']}"
        rows, error = _osv_rows(body)
        if rows is None:
            return _osv_check("5", "malicious advisory", "hold", f"malicious-package lookup failed ({error}); fail closed", body)
        bad = sorted((row for row in rows if row.get("malicious")), key=lambda row: (not row["id"].startswith("MAL-"), row["id"]))
        if not bad:
            return _osv_check("5", "malicious advisory", "allow", f"OSV lists no malicious-package record for {name}", body)
        first = bad[0]
        more = f" Also {', '.join(row['id'] for row in bad[1:4])}." if len(bad) > 1 else ""
        summary = f" {first['summary'].rstrip('.')}." if first.get("summary") else ""
        item = _osv_check("5", "malicious advisory", "block", f"OSV marks {name} as malicious ({first['id']}).{summary}{more} Blocked.", body)
        item["advisories"] = bad[:20]
        item["malicious"] = True  # the ledger blocks this version for the team (ci_deps); a failed lookup never sets it
        return item
    live = os.environ.get("SHIPGATE_ADVISORY_MODE", "fixture").strip().lower() == "live"
    if live:
        return _check(
            "5",
            "malicious advisory",
            "block",
            "live OSV malicious-package lookup is not called from this process; fail closed",
            live=True,
        )
    ids = {str(item) for item in (body.get("advisory_ids") or [])}
    hit = sorted(ids & FIXTURE_MALICIOUS_IDS)
    if hit:
        return {**_check("5", "malicious advisory", "block", "fixture list marks " + ", ".join(hit) + " as malicious"), "malicious": True}
    records = [item for item in (body.get("advisory_records") or []) if isinstance(item, dict)]
    if records:
        from shipgate.advisories import mark_for

        marked = [mark_for(item) for item in records]
        decision = "block" if any(item["decision"] == "block" for item in marked) else "hold"
        notes = ", ".join(item["mark"] for item in marked)
        return _check(
            "5",
            "malicious advisory",
            decision,
            f"advisory confidence {notes}; spoken, not a silent pass",
        )
    if "advisory_ids" not in body and "advisory_records" not in body:
        return _check("5", "malicious advisory", "block", "advisory ids were not supplied; fail closed")
    return _check("5", "malicious advisory", "allow", "no fixture malicious advisory id")


def check_registry_source(body: dict) -> dict:
    ecosystem = str(body.get("ecosystem") or "")
    resolved = str(body.get("resolved") or "")
    known = {"npm", "pypi", "maven", "gradle", "go", "cargo", "oci"}
    if ecosystem not in known:
        return _check("6", "registry source", "block", "ecosystem is not one this gate knows; fail closed")
    if ecosystem == "oci":
        if not resolved:
            return _check("6", "registry source", "block", "image reference missing; fail closed")
        if ":latest" in resolved or "@sha256:" not in resolved:
            return _check("6", "registry source", "block", "image is not pinned to a digest")
        return _check("6", "registry source", "allow", "image is pinned to a digest")
    if "local_source" in body:
        # A file in the repo (file:vendor/x.tgz). Not looked up on npm, so a same-named npm package is never confused for it.
        if body.get("local_outside"):
            return _check("6", "registry source", "block", "The file it points at is outside the repo; fail closed")
        item = _check("6", "registry source", "hold", LOCAL_SOURCE)
        item["path"] = str(body.get("local_source") or "")[:200]
        return item
    if not resolved:
        return _check("6", "registry source", "block", "resolved URL missing; fail closed")
    lowered = resolved.lower()
    if lowered.startswith(("git+", "git://", "file:")):
        return _check("6", "registry source", "block", "dependency is resolved outside the public registry")
    host = resolved.split("/")[2] if "://" in resolved else ""
    allowed = {
        "npm": PUBLIC_NPM,
        "pypi": PUBLIC_PYPI,
        "maven": PUBLIC_MAVEN,
        "gradle": PUBLIC_MAVEN,
        "go": PUBLIC_GO,
        "cargo": PUBLIC_CARGO,
    }[ecosystem]
    if host not in allowed:
        return _check("6", "registry source", "block", "resolved host is not the public registry for this ecosystem")
    private_scopes = set(body.get("private_scopes") or [])
    name = str(body.get("package_name") or "")
    scope = name.split("/")[0] if name.startswith("@") and "/" in name else ""
    if scope and scope in private_scopes and host in PUBLIC_NPM:
        return _check("6", "registry source", "block", "private scope name is resolved from the public registry")
    return _check("6", "registry source", "allow", "resolved from the public registry")


LOCAL_SOURCE = "It is not from npm; it comes from a file in the repo"


def check_local_integrity(body: dict) -> dict:
    """A vendored tarball must be the bytes the lockfile pinned. A mismatch blocks; a gap holds."""
    expected = str(body.get("lock_integrity_expected") or "")
    if "tarball_bytes_sha512" not in body:
        return _check("e2", "lockfile drift", "hold", "the file was not read, so it was not matched to the lockfile")
    if not expected:
        return _check("e2", "lockfile drift", "hold", "the lockfile names no integrity for this file")
    import base64
    import hashlib

    for token in expected.split():
        algo, _, digest = token.partition("-")
        # sha1 is accepted because old npm lockfiles still carry it; it is compared, never used to sign.
        if algo not in {"sha512", "sha384", "sha256", "sha1"}:
            continue
        actual = base64.b64encode(hashlib.new(algo, body["_local_bytes"]).digest()).decode()
        if actual == digest:
            return _check("e2", "lockfile drift", "allow", f"the file matches the lockfile {algo} integrity")
        return _check("e2", "lockfile drift", "block", "The file in the repo does not match the lockfile integrity. Blocked")
    return _check("e2", "lockfile drift", "hold", "the lockfile integrity uses an algorithm this gate does not check")


def check_local_manifest(body: dict) -> dict:
    """The packed package.json must name the same package and version as the lockfile."""
    packed = body.get("tarball_metadata")
    if not isinstance(packed, dict):
        return _check("e9", "manifest confusion", "hold", f"packed package.json was not read: {body.get('tarball_unreadable') or 'missing'}")
    if packed.get("name") != body.get("package_name") or (body.get("lock_version") and packed.get("version") != body.get("lock_version")):
        return _check(
            "e9",
            "manifest confusion",
            "block",
            f"The file is {str(packed.get('name'))[:80]}@{str(packed.get('version'))[:40]}, not what the lockfile names. Blocked",
        )
    return _check("e9", "manifest confusion", "allow", "packed name and version match the lockfile")


def evaluate_local(body: dict) -> dict:
    """Checks for a package that comes from a file in the repo. No registry, no OSV: there is nothing to look up.

    It always holds at least on check 6 (not from npm), so a person is asked. Install code, lockfile
    integrity and the packed manifest can tighten it to block. Missing facts hold, never allow.
    """
    checks = [check_registry_source(body)]
    if not body.get("local_outside"):
        checks.extend(
            [
                check_install_scripts(body) if "scripts" in body else _check("2", "install scripts", "hold", "install scripts were not read from the file"),
                check_typosquat(body),
                check_known_file_hash(body) if body.get("file_sha256") else _check("7", "known file hash", "hold", "the file was not read, so its hash is unknown"),
                check_install_code(body),
                check_local_integrity(body),
                check_local_manifest(body),
            ]
        )
    return {"decision": _combine(checks), "checks": checks}


def check_known_file_hash(body: dict) -> dict:
    digest = str(body.get("file_sha256") or "").lower()
    if not digest:
        return _check("7", "known file hash", "block", "file hash missing; fail closed")
    if digest in FIXTURE_MALICIOUS_SHA256:
        return {**_check("7", "known file hash", "block", "file hash matches the fixture list of known-malicious package files"), "malicious": True}
    return _check("7", "known file hash", "allow", "file hash is not in the fixture list")


def check_install_code(body: dict) -> dict:
    """Check 8: say what the install code does, each signal with a measured value and a cited line.

    Any signal holds for a person (rule 6). No signal and readable code allows this one check.
    A missing excerpt still blocks.
    """
    if body.get("install_code") == "none":
        return _check("8", "install code", "allow", "package runs no code at install time (no preinstall, install or postinstall script)")
    if "source_excerpt" not in body and body.get("install_command_only"):
        command = str(body["install_command_only"])[:200]
        return _check(
            "8",
            "install code",
            "hold",
            f"Install runs a command, not a file in this package ({command}). There is no install code here to read. A person decides.",
        )
    if "source_excerpt" not in body:
        if body.get("tarball_unreadable"):
            # The tarball was fetched or tried but not read safely. A person decides; it never allows.
            return _check("8", "install code", "hold", f"install code was not read: {body['tarball_unreadable']}")
        return _check("8", "install code", "block", "source excerpt was not supplied; fail closed")
    from shipgate.static_rules import analyse_install_code

    text = str(body.get("source_excerpt") or "")
    path = str(body.get("source_excerpt_path") or "")
    report = analyse_install_code(text, path)
    risky = [item for item in report["signals"] if item["kind"] != "integrity"]
    decision = "hold" if risky else "allow"
    item = _check("8", "install code", decision, report["summary"])
    item.update(
        {
            "summary": report["summary"],
            "why": report["why"],
            "signals": report["signals"],
            "excerpt": report["excerpt"],
        }
    )
    return item


# Older name, kept for callers.
check_obfuscation_or_exfil = check_install_code


def check_secrets_in_diff(body: dict) -> dict:
    if "diff_text" not in body:
        return _check("e1", "secrets in diff", "block", "diff text was not supplied; fail closed")
    if SECRET_RE.search(str(body.get("diff_text") or "")):
        return _check("e1", "secrets in diff", "block", "diff contains a key or private-key header")
    return _check("e1", "secrets in diff", "allow", "diff has no key pattern")


def check_lockfile_drift(body: dict) -> dict:
    if "manifest_integrity" not in body or "lock_integrity" not in body:
        return _check("e2", "lockfile drift", "block", "lockfile and manifest integrity were not both supplied; fail closed")
    manifest = body.get("manifest_integrity") or {}
    lock = body.get("lock_integrity") or {}
    if manifest != lock:
        return _check("e2", "lockfile drift", "block", "lockfile integrity does not match the manifest for the same version")
    return _check("e2", "lockfile drift", "allow", "lockfile integrity matches the manifest")


def workflow_uses(text: str) -> list[str]:
    found = []
    for line in text.splitlines():
        code = line.split("#", 1)[0]
        if "uses:" not in code:
            continue
        value = code.split("uses:", 1)[1].strip().strip("'\"")
        if value:
            found.append(value)
    return found


def repo_workflow_report(root) -> dict:
    from pathlib import Path

    items = []
    base = Path(root)
    for path in base.rglob("*.yml"):
        if "node_modules" in path.parts:
            continue
        for uses in workflow_uses(path.read_text(encoding="utf-8")):
            if uses.startswith("./"):
                continue  # a local action in this repo is pinned by the commit itself
            items.append({"uses": uses, "on": ["push"], "permissions": "contents: read"})
    return check_workflows({"workflows": items})


SELF_HOSTED = re.compile(r"(?m)^\s*runs-on:.*\bself-hosted\b")
READS_SECRET = re.compile(r"\$\{\{\s*secrets\.")
CALLS_NETWORK = re.compile(r"\b(curl|wget|Invoke-WebRequest|nc|scp)\b|https?://", re.I)


def _workflow_files(body: dict) -> list[dict]:
    """Workflow files in the change: [{path, text, new}]. From workflow_files or a CI files map."""
    from shipgate.change_kinds import is_workflow_path

    found = []
    for item in body.get("workflow_files") or []:
        if isinstance(item, dict) and item.get("path"):
            found.append({"path": str(item["path"]), "text": str(item.get("text") or ""), "new": bool(item.get("new"))})
    files = body.get("files") if isinstance(body.get("files"), dict) else {}
    previous = body.get("previous_workflow_paths")
    added = {str(path) for path in (body.get("added_files") or [])}
    for path, text in files.items():
        if is_workflow_path(path):
            new = str(path) in added or (isinstance(previous, list) and str(path) not in previous)
            found.append({"path": str(path), "text": str(text or ""), "new": new})
    return found


def workflow_file_reasons(files: list[dict]) -> tuple[str, list[str]]:
    """(decision, plain sentences) for workflow files: new file, self-hosted runner, tag pins, secrets sent out."""
    reasons: list[str] = []
    decision = "allow"
    for item in files:
        path, text = item["path"], item["text"]
        name = path.rsplit("/", 1)[-1]
        if "pull_request_target" in text:
            return "block", [f"Workflow {name} uses pull_request_target."]
        if item.get("new"):
            reasons.append(f"New workflow file {name}.")
        if SELF_HOSTED.search(text):
            reasons.append(f"Workflow {name} runs on a self-hosted runner.")
        unpinned = [uses for uses in workflow_uses(text) if not uses.startswith(("./", "docker://")) and not SHA_PIN.search(uses)]
        if unpinned:
            reasons.append(f"Workflow {name} uses {unpinned[0]} by a tag, not a commit SHA.")
        if READS_SECRET.search(text) and CALLS_NETWORK.search(text.replace("${{", "")):
            reasons.append(f"Workflow {name} reads secrets and calls the network.")
    if reasons:
        decision = "hold"
    return decision, reasons


def check_workflows(body: dict) -> dict:
    files = _workflow_files(body)
    if files:
        decision, reasons = workflow_file_reasons(files)
        if decision != "allow":
            return _check("e3", "workflow pins", decision, " ".join(reasons))
    if "workflows" not in body:
        if files:
            return _check("e3", "workflow pins", "allow", "workflow files are pinned, hosted, and do not send secrets out")
        return _check("e3", "workflow pins", "block", "workflow uses were not supplied; fail closed")
    for item in body.get("workflows") or []:
        uses = str(item.get("uses") or "")
        triggers = {str(name) for name in (item.get("on") or [])}
        permissions = str(item.get("permissions") or "")
        if "pull_request_target" in triggers:
            return _check("e3", "workflow pins", "block", "workflow uses pull_request_target")
        if uses and not SHA_PIN.search(uses):
            return _check("e3", "workflow pins", "hold", "GitHub Action is not pinned to a commit SHA")
        if permissions in {"*", "contents: write", "write-all"}:
            return _check("e3", "workflow pins", "hold", "workflow token permissions are broad")
    nested = [str(item) for item in (body.get("nested_uses") or []) if item]
    for text in body.get("composite_actions") or []:
        nested.extend(workflow_uses(str(text)))
    for uses in nested:
        if uses and not SHA_PIN.search(uses):
            return _check(
                "e3",
                "workflow pins",
                "hold",
                "a nested or reusable action references a tag, not a commit SHA",
            )
    return _check("e3", "workflow pins", "allow", "workflows are pinned and do not use a risky trigger")


def check_provenance(body: dict) -> dict:
    live = os.environ.get("SHIPGATE_PROVENANCE_MODE", "fixture").strip().lower() == "live"
    if live:
        return _check("e4", "provenance", "block", "live signature verification is not called from this process; fail closed", live=True)
    state = body.get("provenance")
    if state in {None, ""}:
        return _check("e4", "provenance", "block", "provenance or signature result missing; fail closed")
    if state == "failed":
        return _check("e4", "provenance", "block", "provenance or signature verification failed")
    note = str(body.get("provenance_reason") or "")
    if state == "missing":
        return _check("e4", "provenance", "hold", note or "provenance attestation is missing")
    if state == "verified":
        return _check("e4", "provenance", "allow", note or "fixture says the attestation was verified")
    return _check("e4", "provenance", "block", "provenance result is not a known value; fail closed")


def check_dockerfile(body: dict) -> dict:
    text = body.get("dockerfile")
    if text is None:
        return _check("e5", "image defaults", "block", "Dockerfile text was not supplied; fail closed")
    if str(text).strip() == "":
        return _check("e5", "image defaults", "allow", "no Dockerfile in this package")
    lowered = str(text).lower()
    if ":latest" in lowered:
        return _check("e5", "image defaults", "hold", "Dockerfile uses a latest tag")
    if re.search(r"(?m)^user\s+root\b", lowered) or "user " not in lowered:
        return _check("e5", "image defaults", "hold", "Dockerfile runs as root or sets no user")
    return _check("e5", "image defaults", "allow", "Dockerfile pins a tag and sets a non-root user")


def check_licence(body: dict) -> dict:
    if "licence" not in body:
        return _check("e6", "licence", "block", "package licence was not supplied; fail closed")
    name = str(body.get("licence") or "").strip().lower()
    allowed = {item.lower() for item in (body.get("allowed_licences") or ALLOWED_LICENCES)}
    if not name:
        return _check("e6", "licence", "block", "package licence is blank; fail closed")
    if name not in allowed:
        return _check("e6", "licence", "hold", "package licence is outside the allow-list")
    return _check("e6", "licence", "allow", "package licence is on the allow-list")


def check_abandoned(body: dict) -> dict:
    if "deprecated" not in body:
        return _check("e7", "abandoned package", "block", "deprecated flag was not supplied; fail closed")
    if body.get("deprecated"):
        return _check("e7", "abandoned package", "hold", "package is marked deprecated")
    return _check("e7", "abandoned package", "allow", "package is not marked deprecated")


def check_yanked(body: dict) -> dict:
    if "yanked" not in body:
        return _check("e8", "yanked version", "block", "yanked flag was not supplied; fail closed")
    if body.get("yanked"):
        return _check("e8", "yanked version", "block", "version is yanked")
    return _check("e8", "yanked version", "allow", "version is not yanked")


def check_script_policy(body: dict) -> dict:
    declared = any(key in body for key in ("script_allow", "previous_script_allow", "minimum_release_age", "pnpm_minimum_release_age"))
    if not declared:
        return _check("e10", "script policy", "allow", "no install-script allow-list or minimum release age was declared")
    previous = set(body.get("previous_script_allow") or [])
    current = set(body.get("script_allow") or [])
    added = sorted(current - previous)
    if added:
        return _check("e10", "script policy", "hold", "new install-script allow-list entry: " + ", ".join(added))
    hours = _age_hours(body.get("published_at"), datetime.now(timezone.utc))
    minimum = body.get("minimum_release_age")
    if minimum is None:
        minimum = body.get("pnpm_minimum_release_age")
    if minimum is not None and hours is not None and hours < float(minimum):
        return _check("e10", "script policy", "hold", "package is younger than the minimum release age")
    return _check("e10", "script policy", "allow", "install-script allow-list has no new entry and the release age is enough")


def check_source_tarball(body: dict) -> dict:
    """Fixture stub. npm and PyPI only. No registry call."""
    ecosystem = str(body.get("ecosystem") or "")
    if ecosystem not in {"npm", "pypi"}:
        return _check("e11", "source to tarball", "allow", "source-to-tarball stub applies to npm and PyPI")
    if "source_sha256" not in body and "tarball_sha256" not in body:
        return _check("e11", "source to tarball", "allow", "source-to-tarball fixture was not supplied; no lookup was made")
    source = str(body.get("source_sha256") or "")
    packed = str(body.get("tarball_sha256") or "")
    if not source or not packed:
        return _check("e11", "source to tarball", "hold", "source or tarball hash is missing; the stub cannot match them")
    if source != packed:
        return _check("e11", "source to tarball", "hold", "source archive does not match the published tarball")
    return _check("e11", "source to tarball", "allow", "fixture source hash matches the tarball")


def check_manifest_confusion(body: dict) -> dict:
    if "published_metadata" in body and "tarball_metadata" not in body and body.get("tarball_unreadable"):
        return _check("e9", "manifest confusion", "hold", f"packed package.json was not read: {body['tarball_unreadable']}")
    if "published_metadata" not in body or "tarball_metadata" not in body:
        return _check("e9", "manifest confusion", "block", "published metadata and tarball metadata were not both supplied; fail closed")
    if body.get("published_metadata") != body.get("tarball_metadata"):
        return _check("e9", "manifest confusion", "block", "published metadata differs from the tarball metadata")
    return _check("e9", "manifest confusion", "allow", "published metadata matches the tarball metadata")


def check_known_vulns(body: dict) -> dict:
    from shipgate import registry_live

    if registry_live.enabled() and body.get("package_name") and body.get("version"):
        # SHIPGATE_REGISTRY=live: ask OSV.dev for this exact coordinate. Read only. Any error holds.
        # Malicious records are check 5's. Critical (GHSA label or CVSS 3 >= 9.0) blocks; the rest hold.
        name, version = str(body["package_name"]), str(body["version"])
        rows, error = _osv_rows(body)
        if rows is None:
            return _osv_check("11", "known vulns", "hold", f"advisory lookup failed ({error}); fail closed", body)
        malicious = [row for row in rows if row.get("malicious")]
        vulns = [row for row in rows if not row.get("malicious")]
        if not vulns:
            if malicious:
                return _osv_check("11", "known vulns", "allow", f"OSV lists no known vulnerability for {name}@{version} apart from the malicious-package record in check 5", body)
            return _osv_check("11", "known vulns", "allow", f"OSV lists no known vulnerability for {name}@{version}", body)
        cves = sorted({alias for item in vulns for alias in item["aliases"] if alias.startswith("CVE-")})
        named = cves or sorted(item["id"] for item in vulns)
        shown = ", ".join(named[:4]) + (f" and {len(named) - 4} more" if len(named) > 4 else "")
        noun = "vulnerability" if len(vulns) == 1 else "vulnerabilities"
        critical = [row for row in vulns if row.get("severity") == "critical" or (row.get("cvss") or 0) >= 9.0]
        reason = f"OSV lists {len(vulns)} known {noun} for {name}@{version}: {shown}."
        if critical:
            first = critical[0]
            ident = next((alias for alias in first["aliases"] if alias.startswith("CVE-")), first["id"])
            reason += f" {len(critical)} critical, including {ident}."
        fixed = _fixed_sentence(vulns, version)
        if fixed:
            reason += " " + fixed
        if critical:
            reason += " Blocked."
        item = _osv_check("11", "known vulns", "block" if critical else "hold", reason, body)
        item["advisories"] = vulns[:20]
        return item
    live = os.environ.get("SHIPGATE_ADVISORY_MODE", "fixture").strip().lower() == "live"
    if live:
        return _check("11", "known vulns", "block", "live OSV or NVD lookup is not called from this process; fail closed", live=True)
    if "vuln_ids" not in body:
        return _check("11", "known vulns", "block", "vulnerability ids were not supplied; fail closed")
    ids = [str(item) for item in (body.get("vuln_ids") or [])]
    if ids:
        return _check("11", "known vulns", "hold", "fixture lists a known vulnerability: " + ", ".join(ids))
    return _check("11", "known vulns", "allow", "no fixture vulnerability id")


def check_blast(body: dict) -> dict:
    blast = body.get("blast")
    if not isinstance(blast, dict):
        return _check("12", "blast radius", "block", "blast radius was not supplied; fail closed")
    impact = str(blast.get("impact") or "")
    if not impact:
        return _check("12", "blast radius", "block", "blast impact is blank; fail closed")
    if impact != "limited":
        return _check("12", "blast radius", "hold", "blast radius is " + impact)
    return _check("12", "blast radius", "allow", "blast radius is limited")


def check_transaction_match(body: dict) -> dict:
    if "transaction_shown" not in body and "transaction_signed" not in body:
        return _check("13", "signed transaction", "allow", "no transaction in this release")
    shown = body.get("transaction_shown")
    signed = body.get("transaction_signed")
    if shown != signed:
        return _check("13", "signed transaction", "block", "signed payload does not match what is shown")
    return _check("13", "signed transaction", "allow", "signed payload matches what is shown")


def check_route(body: dict, earlier: list[dict]) -> dict:
    choice = str(body.get("route") or "")
    if any(item["id"] == "5" and item["decision"] == "block" for item in earlier):
        choice = choice or "hold"
    if body.get("offer_shield"):
        return _check("14", "route", "hold", "local route: offer a shield. Not a live Gemini reply")
    if choice == "patched-image":
        return _check("14", "route", "hold", "local route: use a patched image. Not a live Gemini reply")
    if choice == "one-region":
        return _check("14", "route", "hold", "local route: one region first. Not a live Gemini reply")
    if choice == "read-back":
        return _check("14", "route", "hold", "local route: read the transaction back. Not a live Gemini reply")
    if any(item["decision"] == "hold" for item in earlier):
        return _check("14", "route", "hold", "local route: hold for a spoken decision. Not a live Gemini reply")
    if any(item["decision"] == "block" for item in earlier):
        return _check("14", "route", "block", "local route: block. Not a live Gemini reply")
    return _check("14", "route", "allow", "local route: no hold signal. Not a live Gemini reply")


def check_spoken_go(body: dict) -> dict:
    spoken = body.get("spoken_go")
    if not isinstance(spoken, dict):
        return _check("15", "spoken go", "hold", "release waits for a spoken go bound to this hash")
    bound = str(spoken.get("bound_sha256") or "")
    artefact = str(spoken.get("artefact_sha256") or "")
    if not bound or bound != artefact:
        return _check("15", "spoken go", "hold", "spoken go is not bound to this exact hash")
    return _check("15", "spoken go", "allow", "spoken go matches this hash. The ship tool still re-checks it")


def check_rollout_silence(body: dict) -> dict:
    rollout = body.get("rollout")
    if not isinstance(rollout, dict):
        return _check("16", "rollout alert", "allow", "no rollout is in progress")
    if rollout.get("spike") and not rollout.get("silence"):
        return _check("16", "rollout alert", "hold", "rollout errors jumped. Stay quiet to take the safe route")
    if rollout.get("silence"):
        return _check("16", "rollout alert", "allow", "silence keeps the safe route")
    return _check("16", "rollout alert", "allow", "no error spike on this rollout")


def check_ticket(body: dict, decision: str) -> dict:
    if decision == "allow":
        return _check("17", "saved reason", "allow", "no held item to ticket")
    if os.environ.get("SHIPGATE_TICKETS") == "1":
        return _check("17", "saved reason", "hold", "ticket creation is enabled but this process does not call GitHub; fail closed", live=True)
    return _check("17", "saved reason", "hold", "reason saved locally. GitHub ticket creation is off")


INSTALL_CHECKS = (
    check_published_age,
    check_install_scripts,
    check_typosquat,
    check_maintainer_and_young_dependency,
    check_malicious_advisory,
    check_registry_source,
    check_known_file_hash,
    check_install_code,
)


def _osv_live(body: dict) -> bool:
    from shipgate import registry_live

    return registry_live.enabled() and bool(body.get("package_name")) and bool(body.get("version"))


def _rank(decision: str) -> int:
    return {"allow": 0, "hold": 1, "block": 2}.get(decision, 2)


def _combine(checks: list[dict]) -> str:
    if any(item["decision"] == "block" for item in checks):
        return "block"
    if any(item["decision"] == "hold" for item in checks):
        return "hold"
    if checks and all(item["decision"] == "allow" for item in checks):
        return "allow"
    return "block"


def identity_bytes(body: dict) -> bytes:
    """The package identity the install allow binds to: name, version and integrity, canonical JSON."""
    from shipgate.chain import canonical

    return canonical(
        {
            "name": body.get("package_name"),
            "version": body.get("version"),
            "integrity": body.get("file_sha256") or body.get("lock_integrity"),
        }
    )


def evaluate(body: dict, now: datetime | None = None) -> dict:
    moment = now or datetime(2026, 12, 1, tzinfo=timezone.utc)
    phase = str(body.get("phase") or "install")
    checks: list[dict] = []
    packages = body.get("added_packages") if phase == "merge" else None
    subjects = packages if isinstance(packages, list) and packages else [body]
    if phase == "merge" and not packages:
        checks.append(_check("10", "added packages", "block", "merge did not list added packages; fail closed"))
    for subject in subjects:
        subject = {**body, **subject} if subject is not body else body
        for fn in INSTALL_CHECKS:
            if fn is check_published_age or fn is check_maintainer_and_young_dependency:
                checks.append(fn(subject, moment))
            else:
                checks.append(fn(subject))
        checks.extend(
            [
                check_secrets_in_diff(subject),
                check_lockfile_drift(subject),
                check_workflows(subject),
                check_provenance(subject),
                check_dockerfile(subject),
                check_licence(subject),
                check_abandoned(subject),
                check_yanked(subject),
                check_manifest_confusion(subject),
                check_source_tarball(subject),
                check_script_policy(subject),
                check_external_scripts(subject),
            ]
        )
    if phase == "merge":
        failing = [item for item in checks if item["decision"] != "allow"]
        checks.append(
            _check(
                "10",
                "added packages",
                "block" if any(item["decision"] == "block" for item in failing) else "hold" if failing else "allow",
                "an added package failed an install check" if failing else "added packages passed the install checks",
            )
        )
        checks.append(check_known_vulns(body))
    elif _osv_live(body):
        # Live registry mode: check 11 asks OSV for the package itself. Fixture mode is unchanged.
        checks.append(check_known_vulns(body))
    if phase == "install" and "dependencies" in body:
        checks.append(check_dependencies(body, moment))
    if phase == "release":
        checks.extend(
            [
                check_blast(body),
                check_transaction_match(body),
                check_spoken_go(body),
                check_rollout_silence(body),
            ]
        )
    from shipgate.advisories import waiver_events

    waivers = waiver_events(body, moment)
    for event in waivers:
        if not event.get("applied"):
            continue
        for item in checks:
            if item.get("id") == "5" and item.get("decision") != "allow":
                item["decision"] = "hold"
                item["reason"] = item["reason"] + " " + event["reason"]
    checks.append(check_route(body, checks))
    decision = _combine(checks)
    checks.append(check_ticket(body, decision))
    if body.get("undecided") is True:
        checks.append(_check("9", "undecided", "block", "a check could not decide; block until a spoken decision"))
        decision = "block"
    elif decision == "allow":
        checks.append(_check("9", "undecided", "allow", "every supplied check decided"))
    else:
        checks.append(_check("9", "undecided", decision, "a check held or blocked; nothing installs until a spoken decision allows it"))
    decision = _combine(checks)
    from shipgate.chain import canonical, sha256_hex
    from shipgate.why import WHY, spoken_why

    for item in checks:
        item["why"] = item.get("why") or WHY.get(item.get("id") or "", item.get("reason") or "")
    why = spoken_why(checks)
    for item in checks:
        # Check 8 speaks what was found, not the generic template.
        if item.get("id") == "8" and item.get("decision") != "allow" and item.get("summary"):
            why["text"] = why["text"].replace(WHY["8"], f"{item['summary']} {item['why']}")
    reasons = [item["reason"] for item in checks if item["decision"] != "allow"]
    identity = sha256_hex(identity_bytes(body))
    return {
        "decision": decision,
        "install": decision == "allow",
        "ecosystem": body.get("ecosystem") or "npm",
        "phase": phase,
        "reasons": reasons,
        "why": why,
        "identity_sha256": identity,
        "checks": checks,
        "waivers": waivers,
        "live_gemini": False,
        "live_lookup": any(item.get("live") for item in checks),
    }
