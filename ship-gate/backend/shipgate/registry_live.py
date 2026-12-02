"""Live npm registry read for one pinned package. Off unless SHIPGATE_REGISTRY=live.

It maps registry metadata into the same body shape the fixtures use, so preinstall.evaluate runs unchanged.
Every fetched string is untrusted data. It only reaches a prompt inside the evidence nonce fence.
Any network or parse error fails closed: the caller opens a blocked gate with "registry lookup failed".
Package code is never run. The tarball, when fetched, is read in memory by scan.scan_tarball.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timezone
from typing import Callable
from urllib.parse import quote

REGISTRY = "https://registry.npmjs.org"
PACKUMENT_MAX = 25 * 1024 * 1024
DOC_MAX = 2 * 1024 * 1024
TARBALL_MAX = 5 * 1024 * 1024
TEXT_MAX = 300
INSTALL_HOOKS = ("preinstall", "install", "postinstall", "prepare")
# Checks whose input comes from the registry read. The rest describe the service and stay fixture data.
LIVE_CHECK_IDS = {"1", "2", "3", "4", "6", "7", "8", "11", "e2", "e4", "e6", "e7", "e8", "e9", "e11"}
_NAME = re.compile(r"^(?:@[a-z0-9][a-z0-9._~-]*/)?[a-z0-9][a-z0-9._~-]*$")
_VERSION = re.compile(r"^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$")

Fetcher = Callable[[str, int], bytes]


class RegistryError(Exception):
    """Lookup failed. The gate must not allow."""


def enabled() -> bool:
    return os.environ.get("SHIPGATE_REGISTRY", "").strip().lower() == "live"


def demo_package() -> str:
    return os.environ.get("SHIPGATE_DEMO_PACKAGE", "").strip() or "esbuild@0.28.2"


def timeout_seconds() -> float:
    try:
        ms = int(os.environ.get("SHIPGATE_REGISTRY_TIMEOUT_MS", "5000"))
    except ValueError:
        ms = 5000
    return max(ms, 100) / 1000.0


def now() -> datetime:
    """Release clock for live mode. Tests patch this."""
    return datetime.now(timezone.utc)


def http_fetch(url: str, max_bytes: int) -> bytes:
    """Default fetcher. GET with a short timeout and a byte cap. Raises on any error."""
    import httpx

    if not url.startswith(REGISTRY + "/"):
        raise RegistryError("refusing a URL outside the public npm registry")
    chunks: list[bytes] = []
    size = 0
    with httpx.stream("GET", url, timeout=timeout_seconds(), follow_redirects=False) as response:
        response.raise_for_status()
        for chunk in response.iter_bytes():
            size += len(chunk)
            if size > max_bytes:
                raise RegistryError(f"response is over the {max_bytes} byte cap")
            chunks.append(chunk)
    return b"".join(chunks)


_fetcher: Fetcher | None = None


def set_fetcher(fetcher: Fetcher | None) -> None:
    """Tests install a fake fetcher here. None restores the real one."""
    global _fetcher
    _fetcher = fetcher


def _fetch(url: str, max_bytes: int) -> bytes:
    return (_fetcher or http_fetch)(url, max_bytes)


def parse_spec(spec: str) -> tuple[str, str]:
    text = " ".join(str(spec or "").split()).strip()
    at = text.rfind("@")
    if at <= 0:
        raise RegistryError("name an exact version, like esbuild@0.28.2")
    name, version = text[:at].lower(), text[at + 1 :]
    if not _NAME.match(name) or not _VERSION.match(version):
        raise RegistryError("package name or version is not valid")
    return name, version


def _version_key(version: str) -> tuple:
    core, _, pre = version.partition("-")
    numbers = tuple(int(part) if part.isdigit() else 0 for part in core.split("+")[0].split("."))
    return numbers, 0 if pre else 1


def _clip(value: object, limit: int = TEXT_MAX) -> str:
    return str(value or "")[:limit]


def _publisher(doc: dict) -> str:
    user = doc.get("_npmUser")
    if isinstance(user, dict) and user.get("name"):
        return _clip(user["name"], 100)
    people = doc.get("maintainers")
    if isinstance(people, list) and people and isinstance(people[0], dict):
        return _clip(people[0].get("name"), 100)
    return ""


def _deps(doc: dict) -> dict:
    found: dict[str, str] = {}
    for key in ("dependencies", "optionalDependencies"):
        value = doc.get(key)
        if isinstance(value, dict):
            found.update({_clip(name, 214): _clip(spec, 100) for name, spec in value.items()})
    return found


def _licence(doc: dict) -> str:
    value = doc.get("license")
    if isinstance(value, dict):
        value = value.get("type")
    return _clip(value, 100)


def _script_files(scripts: dict, main: str) -> list[str]:
    names: list[str] = []
    for hook in INSTALL_HOOKS:
        for token in str(scripts.get(hook) or "").split():
            if token.endswith((".js", ".cjs", ".mjs")):
                names.append(token.lstrip("./"))
    if main:
        names.append(str(main).lstrip("./"))
    return names


def _tarball_facts(data: bytes, scripts: dict, main: str) -> dict:
    """Read the tarball in memory. Returns the hash, the install-script excerpt and the packed package.json."""
    from shipgate.scan import scan_tarball

    facts: dict = {"tarball_sha256": hashlib.sha256(data).hexdigest(), "tarball_bytes": len(data)}
    result = scan_tarball(data)
    blocked = [item for item in result.findings if item.severity == "block"]
    if blocked:
        raise RegistryError("tarball could not be read safely: " + blocked[0].summary)
    texts = {path.split("/", 1)[1] if path.startswith("package/") else path: text for path, text in result.texts.items()}
    for name in _script_files(scripts, main):
        if name in texts:
            facts["source_excerpt"] = texts[name]
            facts["source_excerpt_path"] = name
            break
    packed = texts.get("package.json")
    if packed is not None:
        try:
            manifest = json.loads(packed)
        except ValueError as exc:
            raise RegistryError("packed package.json is not JSON") from exc
        facts["tarball_metadata"] = {
            "name": manifest.get("name"),
            "version": manifest.get("version"),
            "scripts": {key: manifest.get("scripts", {}).get(key) for key in INSTALL_HOOKS if (manifest.get("scripts") or {}).get(key)},
        }
    return facts


def lookup(spec: str, *, read_at: datetime | None = None) -> dict:
    """Read one exact npm version and return a preinstall body. Raises RegistryError on any failure."""
    name, version = parse_spec(spec)
    moment = read_at or now()
    path = quote(name, safe="@")
    try:
        packument = json.loads(_fetch(f"{REGISTRY}/{path}", PACKUMENT_MAX))
        version_doc = json.loads(_fetch(f"{REGISTRY}/{path}/{quote(version)}", DOC_MAX))
    except RegistryError:
        raise
    except Exception as exc:
        raise RegistryError(f"{type(exc).__name__}") from exc
    if not isinstance(packument, dict) or not isinstance(version_doc, dict):
        raise RegistryError("registry reply is not an object")
    versions = packument.get("versions")
    times = packument.get("time")
    if not isinstance(versions, dict) or not isinstance(times, dict):
        raise RegistryError("registry reply has no versions or times")
    doc = versions.get(version)
    if not isinstance(doc, dict):
        raise RegistryError(f"{name}@{version} is not on the registry")
    if version_doc.get("name") != name or version_doc.get("version") != version:
        raise RegistryError("version document does not match the request")
    published_at = times.get(version)
    if not isinstance(published_at, str):
        raise RegistryError("publish time missing")
    dist = doc.get("dist") if isinstance(doc.get("dist"), dict) else {}
    tarball = str(dist.get("tarball") or "")
    integrity = str(dist.get("integrity") or "")
    doc_dist = version_doc.get("dist") if isinstance(version_doc.get("dist"), dict) else {}
    earlier = sorted(
        (item for item in versions if isinstance(versions.get(item), dict) and _version_key(item) < _version_key(version)),
        key=_version_key,
    )
    previous = versions[earlier[-1]] if earlier else {}
    scripts_raw = doc.get("scripts") if isinstance(doc.get("scripts"), dict) else {}
    scripts = {_clip(key, 50): _clip(value) for key, value in scripts_raw.items() if key in INSTALL_HOOKS}
    current_deps, previous_deps = _deps(doc), _deps(previous)
    added = sorted(set(current_deps) - set(previous_deps)) if previous else []
    removed = sorted(set(previous_deps) - set(current_deps)) if previous else []
    attestations = dist.get("attestations") if isinstance(dist.get("attestations"), dict) else {}
    provenance = attestations.get("provenance") if isinstance(attestations.get("provenance"), dict) else {}
    has_provenance = bool(provenance.get("predicateType"))
    stamp = moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    body: dict = {
        "ecosystem": "npm",
        "package_name": name,
        "version": version,
        "description": _clip(doc.get("description")),
        "published_at": published_at,
        "scripts": scripts,
        "native_build": bool(doc.get("gypfile")),
        "publisher": _publisher(doc),
        "previous_publisher": _publisher(previous) if previous else "",
        "previous_version": earlier[-1] if earlier else "",
        # An added dependency's own publish time is not read here, so check 4 fails closed on it.
        "added_dependencies": [{"name": dep, "spec": current_deps[dep], "published_at": None} for dep in added],
        "removed_dependencies": removed,
        # OSV is not queried by this module. Check 5 only consults the fixture malicious list.
        "advisory_ids": [],
        "resolved": tarball,
        "file_sha256": integrity,
        "manifest_integrity": {f"{name}@{version}": integrity},
        "lock_integrity": {f"{name}@{version}": str(doc_dist.get("integrity") or "")},
        "provenance": "verified" if has_provenance else "missing",
        "provenance_reason": (
            "npm registry lists a SLSA provenance attestation for this version; the signature bundle was not re-verified here"
            if has_provenance
            else "npm registry lists no provenance attestation for this version"
        ),
        "licence": _licence(doc),
        "deprecated": bool(doc.get("deprecated")),
        "yanked": False,
        "published_metadata": {
            "name": name,
            "version": version,
            "scripts": {key: scripts_raw.get(key) for key in INSTALL_HOOKS if scripts_raw.get(key)},
        },
        "registry_read_at": stamp,
        "registry_source": f"npm registry, live, read {stamp}",
    }
    if not tarball.startswith(REGISTRY + "/"):
        # Check 6 blocks a tarball outside the public registry. Nothing is fetched from it.
        return body
    try:
        data = _fetch(tarball, TARBALL_MAX)
    except Exception:
        # Too big or unreachable: keep the registry integrity. Checks 8 and e9 then fail closed on missing input.
        body["tarball_note"] = "tarball not read; registry integrity kept"
        return body
    facts = _tarball_facts(data, scripts_raw, str(doc.get("main") or ""))
    body["file_sha256"] = facts["tarball_sha256"]
    body["tarball_bytes"] = facts["tarball_bytes"]
    for key in ("source_excerpt", "source_excerpt_path", "tarball_metadata"):
        if key in facts:
            body[key] = facts[key]
    return body


def fenced_facts(body: dict) -> dict:
    """Short registry facts for the evidence bundle. build_bundle puts them inside the nonce fence."""
    return {
        "registry_source": body.get("registry_source"),
        "package": f"{body.get('package_name')}@{body.get('version')}",
        "published_at": body.get("published_at"),
        "publisher": body.get("publisher"),
        "previous_publisher": body.get("previous_publisher"),
        "install_scripts": body.get("scripts"),
        "provenance": body.get("provenance"),
        "description": body.get("description"),
    }
