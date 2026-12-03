"""Checks for change types that are not packages: config pushes, content pushes and page scripts.

e12 config shape: a new config or feature file against its last good version.
e13 content fields: the fields a content template defines against the fields its reader reads.
e14 canary ring: a push must name a bounded canary ring before it goes everywhere (reuses triage.fleet_canary_findings).
e15 external scripts: a page diff that adds a script from a new host, or without an integrity hash.

Each check returns the same shape as preinstall checks: {id, name, decision, reason, live}.
The reason is one plain sentence a phone can speak. Anything unreadable fails closed.
File contents are data. Nothing in them is executed.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from urllib.parse import urlparse

POLICY_PATH = Path(__file__).resolve().parents[2] / "config" / "change-policy.json"
DEFAULT_THRESHOLDS = {
    "max_size_ratio": 1.5,
    "max_entry_ratio": 1.5,
    "max_keys_added": 5,
    "max_keys_removed": 0,
    "max_type_changes": 0,
    "max_duplicate_keys": 0,
}
NEW_IDS = ("e12", "e13", "e14", "e15")


def _check(number: str, name: str, decision: str, reason: str, **extra) -> dict:
    return {"id": number, "name": name, "decision": decision, "reason": reason, "live": False, **extra}


def load_policy() -> dict | None:
    """The thresholds file. None when it cannot be read, and callers then fail closed."""
    path = Path(os.environ.get("SHIPGATE_CHANGE_POLICY") or POLICY_PATH)
    try:
        policy = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return policy if isinstance(policy, dict) else None


def auto_allow_config(policy: dict | None) -> bool:
    """The one automatic allow: config only, default on. SHIPGATE_AUTO_ALLOW_CONFIG=0 turns it off."""
    flag = os.environ.get("SHIPGATE_AUTO_ALLOW_CONFIG", "").strip()
    if flag in {"0", "false", "off"}:
        return False
    if policy is None:
        return False
    return bool(policy.get("auto_allow_config", True))


# ---------------------------------------------------------------- e12 config shape


def _json_type(value: object) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "list"
    if isinstance(value, dict):
        return "object"
    return "null"


def _entries(doc: dict) -> list | None:
    key = str(doc.get("entries_key") or "features")
    entries = doc.get(key)
    return entries if isinstance(entries, list) else None


_SAFE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,39}")


def _safe(value: object, fallback: str) -> str:
    """A name from a file goes into a spoken sentence only when it is a short plain identifier."""
    text = str(value)
    return text if _SAFE_NAME.fullmatch(text) else fallback


def _entry_name(entry: object, index: int) -> str:
    if isinstance(entry, dict) and entry.get("name") is not None:
        return _safe(entry["name"], f"#{index}")
    return f"#{index}"


def _shape(entries: list) -> dict[str, dict[str, str]]:
    shape: dict[str, dict[str, str]] = {}
    for index, entry in enumerate(entries):
        fields = (
            {_safe(key, f"field{i}"): _json_type(value) for i, (key, value) in enumerate(entry.items())}
            if isinstance(entry, dict)
            else {"value": _json_type(entry)}
        )
        shape.setdefault(_entry_name(entry, index), fields)
    return shape


def _names(items: list[str], limit: int = 3) -> str:
    shown = ", ".join(items[:limit])
    return shown + (f" and {len(items) - limit} more" if len(items) > limit else "")


def check_config_shape(new_text: str | None, last_text: str | None, name: str, declared_limit: int | None = None, policy: dict | None = None) -> dict:
    """Compare a config file to its last good version. Any threshold trip holds with plain words."""
    if policy is None:
        return _check("e12", "config shape", "block", "The change policy file could not be read; fail closed.")
    thresholds = {**DEFAULT_THRESHOLDS, **(policy.get("config") or {})}
    try:
        new_doc = json.loads(new_text or "")
    except ValueError:
        return _check("e12", "config shape", "block", "The new config file is not readable JSON; fail closed.")
    if last_text is None:
        return _check("e12", "config shape", "hold", "There is no last good version to compare with, so a person must look.")
    try:
        last_doc = json.loads(last_text)
    except ValueError:
        return _check("e12", "config shape", "hold", "The last good config file is not readable JSON, so a person must look.")
    if not isinstance(new_doc, dict) or not isinstance(last_doc, dict):
        return _check("e12", "config shape", "block", "The config file is not a JSON object; fail closed.")
    new_entries, last_entries = _entries(new_doc), _entries(last_doc)
    if new_entries is None or last_entries is None:
        return _check("e12", "config shape", "block", "The config file has no entry list to count; fail closed.")
    label = "Feature file" if new_doc.get("kind") == "feature_config" else "Config file"
    limits = (policy.get("limits") or {}).get(name) or {}
    limit = declared_limit if declared_limit is not None else limits.get("max_entries")
    n, m = len(new_entries), len(last_entries)
    size_ratio = len((new_text or "").encode()) / max(len(last_text.encode()), 1)
    entry_ratio = n / max(m, 1)
    new_names = [_entry_name(entry, i) for i, entry in enumerate(new_entries)]
    last_names = [_entry_name(entry, i) for i, entry in enumerate(last_entries)]
    duplicates = sorted({item for item in new_names if new_names.count(item) > 1})
    added = sorted(set(new_names) - set(last_names))
    removed = sorted(set(last_names) - set(new_names))
    new_shape, last_shape = _shape(new_entries), _shape(last_entries)
    type_changes = []
    for key in sorted(set(new_shape) & set(last_shape)):
        for field_name in sorted(set(new_shape[key]) | set(last_shape[key])):
            before, after = last_shape[key].get(field_name, "missing"), new_shape[key].get(field_name, "missing")
            if before != after:
                type_changes.append(f"{key}.{field_name} from {before} to {after}")
    top_added = sorted({_safe(k, "a key") for k in set(new_doc) - set(last_doc)})
    top_removed = sorted({_safe(k, "a key") for k in set(last_doc) - set(new_doc)})

    sentences: list[str] = []
    over_limit = limit is not None and n > int(limit)
    grew = entry_ratio > float(thresholds["max_entry_ratio"]) or size_ratio > float(thresholds["max_size_ratio"])
    if over_limit or grew:
        if 1.9 <= entry_ratio <= 2.1 or 1.9 <= size_ratio <= 2.1:
            verb = "doubled"
        elif grew:
            verb = f"grew {max(entry_ratio, size_ratio):.1f} times"
        else:
            verb = "is over its limit"
        limit_part = f", limit {limit}" if limit is not None else ""
        sentences.append(f"{label} {verb}: {n} entries{limit_part}. Last good had {m}.")
    if limit is None:
        sentences.append(f"No entry limit is declared for {name}, so the size cannot be checked.")
    if len(duplicates) > int(thresholds["max_duplicate_keys"]):
        sentences.append(f"{len(duplicates)} entry names appear more than once.")
    if len(removed) > int(thresholds["max_keys_removed"]):
        sentences.append(f"It removes {len(removed)} entries: {_names(removed)}.")
    if len(added) > int(thresholds["max_keys_added"]):
        sentences.append(f"It adds {len(added)} new entries: {_names(added)}.")
    if len(type_changes) > int(thresholds["max_type_changes"]):
        sentences.append(f"It changes a type: {_names(type_changes, 2)}.")
    if top_added or top_removed:
        sentences.append("Its top-level keys changed: " + _names([f"+{item}" for item in top_added] + [f"-{item}" for item in top_removed]) + ".")
    shape = {
        "entries": n,
        "last_good_entries": m,
        "limit": limit,
        "size_ratio": round(size_ratio, 2),
        "entry_ratio": round(entry_ratio, 2),
        "added": added,
        "removed": removed,
        "duplicates": len(duplicates),
        "type_changes": type_changes,
        "thresholds": thresholds,
    }
    if sentences:
        # The phone speaks the first finding only. The full reason stays on the check and in the audit.
        return _check("e12", "config shape", "hold", " ".join(sentences), shape=shape, headline=sentences[0])
    return _check(
        "e12",
        "config shape",
        "allow",
        f"{label} shape is within limits: {n} entries, limit {limit}. Last good had {m}.",
        shape=shape,
    )


# ---------------------------------------------------------------- e13 content fields


def check_content_fields(content_text: str | None, consumer_text: str | None) -> dict:
    """The template's declared field count must equal what the reader reads. A mismatch blocks."""
    try:
        content = json.loads(content_text or "")
    except ValueError:
        return _check("e13", "content fields", "block", "The content file is not readable JSON; fail closed.")
    try:
        consumer = json.loads(consumer_text or "")
    except ValueError:
        return _check("e13", "content fields", "block", "The reader manifest is missing or unreadable; fail closed.")
    if not isinstance(content, dict) or not isinstance(consumer, dict):
        return _check("e13", "content fields", "block", "The content file or reader manifest is not a JSON object; fail closed.")
    template = _safe(content.get("template_type") or "", "") if content.get("template_type") else ""
    declared = content.get("fields_per_template")
    reader = str(consumer.get("reader") or "the reader")
    reader = reader if re.fullmatch(r"[A-Za-z0-9 _.-]{1,40}", reader) else "the reader"
    reads = consumer.get("reads") if isinstance(consumer.get("reads"), dict) else {}
    if not template or not isinstance(declared, int):
        return _check("e13", "content fields", "block", "The content file does not declare its template type and field count; fail closed.")
    expected = reads.get(template)
    if not isinstance(expected, int):
        return _check("e13", "content fields", "block", f"{reader.capitalize()} has no reader for template type {template}.")
    for index, instance in enumerate(content.get("instances") or []):
        fields = instance.get("fields") if isinstance(instance, dict) else None
        ident = _safe(instance.get("id"), f"#{index}") if isinstance(instance, dict) else f"#{index}"
        if not isinstance(fields, list):
            return _check("e13", "content fields", "block", f"Instance {ident} has no field list; fail closed.")
        if len(fields) != declared:
            return _check("e13", "content fields", "block", f"Instance {ident} has {len(fields)} fields; the template defines {declared}.")
    counts = {"template_type": template, "defined": declared, "read": expected, "reader": reader}
    if declared != expected:
        return _check("e13", "content fields", "block", f"Template defines {declared} fields; {reader} reads {expected}.", fields=counts)
    return _check("e13", "content fields", "allow", f"Template defines {declared} fields; {reader} reads {expected}.", fields=counts)


# ---------------------------------------------------------------- e14 canary ring


def check_canary_ring(plan_text: str | None, path: str = "rollout.json") -> dict:
    """A push must name a bounded canary ring. Reuses the fleet-canary rule from triage."""
    from shipgate.triage import fleet_canary_findings

    if not plan_text:
        return _check("e14", "canary ring", "hold", "There is no rollout plan, so this would go everywhere at once.")
    try:
        plan = json.loads(plan_text)
    except ValueError:
        return _check("e14", "canary ring", "hold", "The rollout plan is not readable JSON; fail closed.")
    if not isinstance(plan, dict) or plan.get("kind") != "fleet_config" or not plan.get("region"):
        return _check("e14", "canary ring", "hold", "The rollout plan does not name a region and a canary ring; fail closed.")
    found = fleet_canary_findings({path: plan_text})
    if found:
        return _check("e14", "canary ring", "hold", f"It goes to every machine in {plan['region']} at once. There is no canary ring.", plan=plan)
    return _check("e14", "canary ring", "allow", f"A canary ring of {plan.get('canary_percent')} percent goes first.", plan=plan)


# ---------------------------------------------------------------- e15 external scripts

_SCRIPT = re.compile(r"<script\b([^>]*)>", re.I)
_SRC = re.compile(r"""\bsrc\s*=\s*["']?([^"'\s>]+)""", re.I)
_INTEGRITY = re.compile(r"\bintegrity\s*=\s*[\"']?sha(256|384|512)-", re.I)


def _added_text(diff: str) -> str:
    lines = diff.splitlines()
    looks_like_diff = any(line.startswith(("@@", "+++", "---")) for line in lines)
    if not looks_like_diff:
        return diff
    return "\n".join(line[1:] for line in lines if line.startswith("+") and not line.startswith("+++"))


def script_hosts(text: str) -> list[dict]:
    """External script tags in text: [{host, src, integrity}]. Relative paths are the page's own host and skipped."""
    found = []
    for match in _SCRIPT.finditer(text):
        attrs = match.group(1)
        src = _SRC.search(attrs)
        if not src:
            continue
        url = src.group(1)
        if url.startswith("//"):
            url = "https:" + url
        host = urlparse(url).netloc.lower()
        if not host:
            continue
        found.append({"host": host, "src": url[:200], "integrity": bool(_INTEGRITY.search(attrs))})
    return found


def check_external_scripts(body: dict) -> dict:
    """Hold when a diff adds a script from a host not seen before, or one without an integrity hash."""
    diff = str(body.get("diff_text") or "")
    added = script_hosts(_added_text(diff))
    if not added:
        return _check("e15", "external scripts", "allow", "No external script is added.")
    known = {str(item).lower() for item in (body.get("known_script_hosts") or [])}
    for item in added:
        new = item["host"] not in known
        if new and not item["integrity"]:
            reason = f"Page adds a script from {item['host']}, a host not seen before, with no integrity hash."
        elif new:
            reason = f"Page adds a script from {item['host']}, a host not seen before."
        elif not item["integrity"]:
            reason = f"Page adds a script from {item['host']} with no integrity hash."
        else:
            continue
        return _check("e15", "external scripts", "hold", reason, scripts=added)
    return _check("e15", "external scripts", "allow", "Added scripts come from known hosts and carry an integrity hash.", scripts=added)


# ---------------------------------------------------------------- CI payload


def ci_findings(body: dict) -> list:
    """Findings for a CI payload: workflow files (e3) and page templates that add a script (e15)."""
    from shipgate.change_kinds import is_workflow_path
    from shipgate.models import Finding
    from shipgate.preinstall import _workflow_files, workflow_file_reasons

    files = body.get("files") if isinstance(body.get("files"), dict) else {}
    found = []
    decision, reasons = workflow_file_reasons(_workflow_files(body))
    if decision != "allow":
        found.append(Finding("preinstall-e3", "block" if decision == "block" else "high", " ".join(reasons), "workflow pins"))
    pages = "\n".join(str(text or "") for path, text in files.items() if not is_workflow_path(path) and "<script" in str(text or "").lower())
    if pages:
        page = check_external_scripts({"diff_text": pages, "known_script_hosts": body.get("known_script_hosts") or []})
        if page["decision"] != "allow":
            found.append(Finding("preinstall-e15", "high", page["reason"], "external scripts"))
    return found


# ---------------------------------------------------------------- changed files sent from CI (B6, B13)

MAX_CHANGES = 8
MAX_SURFACE_CHANGES = 24  # page and workflow baselines, counted apart from config and content
MAX_CHANGE_BYTES = 256 * 1024
_CHANGE_PATH = re.compile(r"[A-Za-z0-9_.-][A-Za-z0-9_./-]{0,199}")
_CHANGE_TEXT_FIELDS = ("new", "last_good", "reader", "rollout")


class InvalidChanges(ValueError):
    pass


def validate_changes(raw: object) -> list[dict]:
    """The webhook's `changes` list. Raises InvalidChanges, and the route refuses the webhook (fail closed).

    Each item: {path, kind: "config"|"content"|"page"|"workflow", new, last_good?, reader?, rollout?}.
    Texts are capped. A page or workflow item is only a baseline: its last good copy from the base branch.
    """
    if raw is None or raw == []:
        return []
    if not isinstance(raw, list):
        raise InvalidChanges("changes is not a list")
    if len(raw) > MAX_CHANGES + MAX_SURFACE_CHANGES:
        raise InvalidChanges(f"more than {MAX_CHANGES + MAX_SURFACE_CHANGES} changed files")
    out = []
    for item in raw:
        if not isinstance(item, dict):
            raise InvalidChanges("a changed file is not an object")
        path = item.get("path")
        if not isinstance(path, str) or not _CHANGE_PATH.fullmatch(path) or ".." in path.split("/") or path.startswith("/"):
            raise InvalidChanges("a changed file path is not a plain repo path")
        kind = item.get("kind")
        if kind not in {"config", "content", "page", "workflow"}:
            raise InvalidChanges(f"{path}: kind must be config, content, page or workflow")
        texts = {}
        for key in _CHANGE_TEXT_FIELDS:
            value = item.get(key)
            if value is None:
                texts[key] = None
                continue
            if not isinstance(value, str):
                raise InvalidChanges(f"{path}: {key} is not text")
            if len(value.encode("utf-8")) > MAX_CHANGE_BYTES:
                raise InvalidChanges(f"{path}: {key} is over {MAX_CHANGE_BYTES} bytes")
            texts[key] = value
        if texts["new"] is None:
            raise InvalidChanges(f"{path}: the new file text is missing")
        out.append({"path": path, "kind": kind, **texts})
    if sum(1 for item in out if item["kind"] in {"config", "content"}) > MAX_CHANGES:
        raise InvalidChanges(f"more than {MAX_CHANGES} changed config or content files")
    if sum(1 for item in out if item["kind"] in SURFACE_KINDS) > MAX_SURFACE_CHANGES:
        raise InvalidChanges(f"more than {MAX_SURFACE_CHANGES} page or workflow files")
    return out


def _artefact_copy(texts: dict[str, str] | None, path: str) -> str | None:
    if not texts:
        return None
    for name, text in texts.items():
        if name == path or name.endswith("/" + path):
            return text
    return None


def _limit_key(change: dict) -> str:
    """The policy limits key: the last good file's own name (from the base branch), else the file stem."""
    try:
        last = json.loads(change.get("last_good") or "")
    except ValueError:
        last = None
    name = last.get("name") if isinstance(last, dict) else None
    if isinstance(name, str) and _SAFE_NAME.fullmatch(name):
        return name
    return _safe(Path(change["path"]).stem, "config")


def ci_change_checks(changes: list[dict], artefact_texts: dict[str, str] | None = None, policy: dict | None = None) -> dict:
    """Run e12, or e13 and e14, on each changed file. Returns {checks, findings, headline, kind}.

    When the artefact carries the file, the text sent must be the same bytes, or the check blocks.
    """
    from shipgate.models import Finding

    if policy is None:
        policy = load_policy()
    checks: list[dict] = []
    changes = [change for change in changes if change.get("kind") in {"config", "content"}]
    for change in changes:
        path, kind = change["path"], change["kind"]
        inside = _artefact_copy(artefact_texts, path)
        number, name = ("e12", "config shape") if kind == "config" else ("e13", "content fields")
        if inside is not None and inside != change["new"]:
            found = [_check(number, name, "block", f"The {kind} file sent for checking is not the one inside the artefact; fail closed.")]
        elif kind == "config":
            found = [check_config_shape(change["new"], change.get("last_good"), _limit_key(change), None, policy)]
        else:
            found = [check_content_fields(change["new"], change.get("reader")), check_canary_ring(change.get("rollout"))]
        for item in found:
            item["file"] = path
            item["source"] = "ci"
        checks.extend(found)
    findings = [
        Finding(f"preinstall-{item['id']}", "block" if item["decision"] == "block" else "high", item["reason"], item["name"], file_path=item["file"])
        for item in checks
        if item["decision"] != "allow"
    ]
    headline = ""
    for wanted in ("block", "hold"):
        for item in checks:
            if item["decision"] == wanted and not headline:
                headline = str(item.get("headline") or item.get("reason") or "")
    kinds = {change["kind"] for change in changes}
    kind = "content" if "content" in kinds else "config" if kinds else ""
    return {"checks": checks, "findings": findings, "headline": headline, "kind": kind}


# ---------------------------------------------------------------- pages and workflows inside a CI tarball

SURFACE_KINDS = {"page", "workflow"}
PAGE_SUFFIXES = (".html", ".htm", ".tsx", ".jsx")
MAX_PAGE_FILES = 40
MAX_WORKFLOW_FILES = 16
_PINNED_VERSION = re.compile(r"[@/]v?\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?(?:/|$)")
_WRITE_ALL = re.compile(r"(?m)^\s*permissions:\s*['\"]?(write-all|\*)['\"]?\s*$")
_PR_TARGET = re.compile(r"\bpull_request_target\b")


def _key(path: str) -> str:
    # The tar reader strips leading dots and slashes (".github" reads as "github"), so match on that form.
    return str(path).lstrip("./")


def is_artefact_workflow(path: str) -> bool:
    key = _key(path)
    if not key.endswith((".yml", ".yaml")):
        return False
    head, _, name = key.rpartition("/")
    return bool(name) and (head == "github/workflows" or head.endswith("/.github/workflows"))


def is_artefact_page(path: str) -> bool:
    key = _key(path).lower()
    return key.endswith(PAGE_SUFFIXES) and "node_modules/" not in key


def _baseline_for(path: str, changes: list[dict]) -> dict | None:
    key = _key(path)
    for change in changes:
        wanted = _key(change.get("path") or "")
        if wanted and (key == wanted or key.endswith("/" + wanted) or key.endswith("/." + wanted)):
            return change
    return None


def _code(text: str) -> str:
    """Workflow text without YAML comments, so a comment that names a trigger is not the trigger."""
    return "\n".join(line.split("#", 1)[0] for line in text.splitlines())


def workflow_issues(text: str) -> dict[str, str]:
    """{issue key: plain phrase} for one workflow file. The keys let a base copy cancel what it already had."""
    from shipgate.preinstall import CALLS_NETWORK, READS_SECRET, SELF_HOSTED, SHA_PIN, workflow_uses

    code = _code(text)
    found: dict[str, str] = {}
    if _PR_TARGET.search(code):
        found["pull_request_target"] = "to run on pull_request_target"
    unpinned = [uses for uses in workflow_uses(code) if not uses.startswith(("./", "docker://")) and not SHA_PIN.search(uses)]
    # Action names come from the file, so they are keys only and never spoken.
    for uses in unpinned:
        found[f"tag:{uses}"] = "with actions not pinned to a commit"
    if _WRITE_ALL.search(code):
        found["write-all"] = "with a write-all token"
    if SELF_HOSTED.search(code):
        found["self-hosted"] = "on a self-hosted runner"
    if READS_SECRET.search(code) and CALLS_NETWORK.search(code.replace("${{", "")):
        found["secrets-out"] = "so it reads secrets and calls the network"
    return found


def _workflow_check(path: str, text: str, baseline: dict | None) -> dict:
    name = _safe(path.rsplit("/", 1)[-1], "workflow")
    issues = workflow_issues(text)
    new_file = baseline is not None and baseline.get("last_good") is None
    if baseline is not None and baseline.get("last_good") is not None:
        before = workflow_issues(baseline["last_good"])
        issues = {key: phrase for key, phrase in issues.items() if key not in before}
    if not issues:
        if new_file:
            return _check("e3", "workflow pins", "hold", f"It adds a new workflow file, {name}.")
        return _check("e3", "workflow pins", "allow", f"Workflow {name} adds no unpinned action, broad token or pull_request_target.")
    phrases = list(dict.fromkeys(issues.values()))
    if len(phrases) > 1:
        sentence = ", ".join(phrases[:-1]) + " and " + phrases[-1]
    else:
        sentence = phrases[0]
    verb = "adds" if new_file else "changes"
    decision = "block" if "pull_request_target" in issues else "hold"
    return _check("e3", "workflow pins", decision, f"It {verb} workflow {name} {sentence}.")


def _page_check(text: str, baseline: dict | None) -> dict:
    scripts = script_hosts(text)
    if baseline is not None and baseline.get("last_good") is not None:
        before = {(item["src"], item["integrity"]) for item in script_hosts(baseline["last_good"])}
        scripts = [item for item in scripts if (item["src"], item["integrity"]) not in before]
    for item in scripts:
        if item["integrity"]:
            continue
        host = _safe(item["host"], "a third-party host")
        if _PINNED_VERSION.search(urlparse(item["src"]).path or ""):
            reason = f"It adds a script from {host} with no integrity hash."
        else:
            reason = f"It adds a script from a third-party host that is not pinned: {host}."
        return _check("e15", "external scripts", "hold", reason, scripts=scripts)
    if scripts:
        return _check("e15", "external scripts", "allow", "Added third-party scripts carry an integrity hash.", scripts=scripts)
    return _check("e15", "external scripts", "allow", "No third-party script is added.")


def artefact_surface_checks(paths: list[str], texts: dict[str, str], read, changes: list[dict]) -> dict:
    """e15 on page files and e3 on workflow files inside a CI tarball. Returns {checks, findings, headline, kind}.

    paths: every file in the artefact. texts: the ones the scan already decoded. read(path) -> (bytes|None, problem)
    for the rest. changes: page/workflow baselines ({path, kind, new, last_good}). Without a baseline, every
    risky pattern present counts (fail closed). With one, only what the change adds counts. A baseline whose
    `new` text is not the copy inside the artefact blocks. Unreadable or too many files hold. Nothing runs.
    """
    from shipgate.models import Finding

    baselines = [change for change in changes or [] if change.get("kind") in SURFACE_KINDS]
    pages = [path for path in paths if is_artefact_page(path)]
    flows = [path for path in paths if is_artefact_workflow(path)]
    checks: list[dict] = []

    def text_of(path: str) -> str | None:
        if path in texts:
            return texts[path]
        data, _problem = read(path)
        if data is None or len(data) > MAX_CHANGE_BYTES:
            return None
        return data.decode("utf-8", "replace").replace("\r\n", "\n")

    for number, name, kind, group, cap, run in (
        ("e15", "external scripts", "page", pages, MAX_PAGE_FILES, lambda path, text, base: _page_check(text, base)),
        ("e3", "workflow pins", "workflow", flows, MAX_WORKFLOW_FILES, _workflow_check),
    ):
        if len(group) > cap:
            item = _check(number, name, "hold", f"The artefact has {len(group)} {kind} files, over the {cap} the gate reads; fail closed.")
            item.update(file="", source="ci", kind=kind)
            checks.append(item)
            continue
        for path in group:
            base = _baseline_for(path, [change for change in baselines if change["kind"] == kind])
            text = text_of(path)
            if text is None:
                item = _check(number, name, "hold", f"The {kind} file {_safe(path.rsplit('/', 1)[-1], kind)} could not be read; fail closed.")
            elif base is not None and base.get("new") is not None and base["new"].replace("\r\n", "\n") != text:
                item = _check(number, name, "block", f"The {kind} file sent for checking is not the one inside the artefact; fail closed.")
            else:
                item = run(path, text, base)
            item.update(file=path, source="ci", kind=kind)
            checks.append(item)
    findings = [
        Finding(f"preinstall-{item['id']}", "block" if item["decision"] == "block" else "high", item["reason"], item["name"], file_path=item["file"])
        for item in checks
        if item["decision"] != "allow"
    ]
    headline = ""
    for wanted in ("block", "hold"):
        for item in checks:
            if item["decision"] == wanted and not headline:
                headline = item["reason"]
    risky = {item["kind"] for item in checks if item["decision"] != "allow"}
    kind = "workflow" if "workflow" in risky else "web-script" if "page" in risky else ""
    for item in checks:
        item.pop("kind", None)
    return {"checks": checks, "findings": findings, "headline": headline, "kind": kind}
