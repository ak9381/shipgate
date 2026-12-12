"""Live npm registry read for one pinned package. Off unless SHIPGATE_REGISTRY=live.

It maps registry metadata into the same body shape the fixtures use, so preinstall.evaluate runs unchanged.
Every fetched string is untrusted data. It only reaches a prompt inside the evidence nonce fence.
Any network or parse error fails closed: the caller opens a blocked gate with "registry lookup failed".
Package code is never run. The tarball, when fetched, is read in memory by scan.read_install_files:
only package.json and the files the install scripts name. A tarball that cannot be read safely holds
(checks 8 and e9); it does not stop the OSV lookup.
A removed version, a missing package or an npm security holding package raises Unpublished with one
plain sentence. The caller still asks OSV and the lookalike check before it blocks.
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
# Hooks npm runs when it installs a tarball from the registry. "prepare" runs only for git and local installs.
RUN_HOOKS = ("preinstall", "install", "postinstall")
# Checks whose input comes from the registry read. The rest describe the service and stay fixture data.
LIVE_CHECK_IDS = {"1", "2", "3", "4", "6", "7", "8", "11", "e2", "e4", "e6", "e7", "e8", "e9", "e11"}
# Legacy npm names keep their case (JSONStream); the registry is asked with the exact name.
_NAME = re.compile(r"^(?:@[a-z0-9][a-z0-9._~-]*/)?[A-Za-z0-9][A-Za-z0-9._~-]*$")
_VERSION = re.compile(r"^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$")

Fetcher = Callable[[str, int], bytes]


class RegistryError(Exception):
    """Lookup failed. The gate must not allow."""


class NotFound(RegistryError):
    """The registry answered 404."""


class Unpublished(RegistryError):
    """The package or this version is not on npm, or npm holds the name after removing it. Blocks."""


HOLDER_DESCRIPTION = "security holding package"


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
        if response.status_code == 404:
            raise NotFound("404")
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
    name, version = text[:at], text[at + 1 :]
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


def _script_files(scripts: dict, main: str = "") -> list[str]:
    """Files the install hooks name. main is runtime code, so it is only added when a caller passes it."""
    names: list[str] = []
    for hook in RUN_HOOKS:
        command = str(scripts.get(hook) or "")
        for token in command.split():
            if token.endswith((".js", ".cjs", ".mjs")):
                names.append(token.lstrip("./"))
        # node -e "require('./postinstall')": follow the relative require to its file.
        for target in re.findall(r"""require\(\s*['"](\./[^'"]+)['"]\s*\)""", command):
            path = target[2:]
            names.append(path if path.endswith((".js", ".cjs", ".mjs")) else path + ".js")
    if main:
        names.append(str(main).lstrip("./"))
    return names


def _tarball_facts(data: bytes, scripts: dict, main: str = "") -> dict:
    """Read the tarball in memory. Returns the hash, the install-script excerpt and the packed package.json.

    Only package.json and the files the install hooks name are read. A problem never raises: it lands in
    "tarball_unreadable", and checks 8 and e9 hold on it.
    """
    from shipgate.scan import read_install_files

    facts: dict = {"tarball_sha256": hashlib.sha256(data).hexdigest(), "tarball_bytes": len(data)}
    candidates = _script_files(scripts, main)
    texts, problem = read_install_files(data, {"package.json", *candidates})
    if problem:
        facts["tarball_unreadable"] = problem
        return facts
    for name in candidates:
        if name in texts:
            facts["source_excerpt"] = texts[name]
            facts["source_excerpt_path"] = name
            break
    packed = texts.get("package.json")
    if packed is not None:
        try:
            manifest = json.loads(packed)
        except ValueError:
            facts["tarball_unreadable"] = "packed package.json is not JSON"
            return facts
        if not isinstance(manifest, dict):
            facts["tarball_unreadable"] = "packed package.json is not an object"
            return facts
        facts["tarball_metadata"] = {
            "name": manifest.get("name"),
            "version": manifest.get("version"),
            "scripts": {key: (manifest.get("scripts") or {}).get(key) for key in INSTALL_HOOKS if (manifest.get("scripts") or {}).get(key)},
        }
    return facts


def lookup(spec: str, *, read_at: datetime | None = None, packument: dict | None = None) -> dict:
    """Read one exact npm version and return a preinstall body. Raises RegistryError on any failure.

    packument: the one the proxy route already read for this name. It is used instead of a second read.
    """
    name, version = parse_spec(spec)
    moment = read_at or now()
    path = quote(name, safe="@")
    # The version document is read while the packument is (same requests as before, side by side).
    from concurrent.futures import ThreadPoolExecutor

    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="npm-version-doc")
    doc_future = pool.submit(_fetch, f"{REGISTRY}/{path}/{quote(version)}", DOC_MAX)
    pool.shutdown(wait=False)
    given = packument is not None
    try:
        if packument is None:
            packument = json.loads(_fetch(f"{REGISTRY}/{path}", PACKUMENT_MAX))
    except NotFound as exc:
        raise Unpublished(f"{name} is not on npm (removed or never published). Blocked.") from exc
    except RegistryError:
        raise
    except Exception as exc:
        raise RegistryError(f"{type(exc).__name__}") from exc
    if not isinstance(packument, dict):
        raise RegistryError("registry reply is not an object")
    if given and packument.get("name") != name:
        raise RegistryError("the packument given is for another package")
    versions = packument.get("versions")
    times = packument.get("time")
    if not isinstance(versions, dict) or not isinstance(times, dict):
        raise RegistryError("registry reply has no versions or times")
    holder = str(packument.get("description") or "").strip().lower() == HOLDER_DESCRIPTION or (
        bool(versions) and all(str(item).endswith("-security") for item in versions)
    )
    if holder and not str(version).endswith("-security"):
        raise Unpublished(
            f"npm replaced {name} with a security holding package, which it does after removing malware. "
            f"Version {version} is gone. Blocked."
        )
    doc = versions.get(version)
    if not isinstance(doc, dict):
        if version in times:
            raise Unpublished(f"Version {version} of {name} is no longer on npm (often removed after an incident). Blocked.")
        raise Unpublished(f"Version {version} of {name} was never published on npm. Blocked.")
    try:
        version_doc = json.loads(doc_future.result())
    except RegistryError:
        raise
    except Exception as exc:
        raise RegistryError(f"{type(exc).__name__}") from exc
    if not isinstance(version_doc, dict):
        raise RegistryError("registry reply is not an object")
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
    scripts = {_clip(key, 50): _clip(value) for key, value in scripts_raw.items() if key in RUN_HOOKS}
    not_run = {_clip(key, 50): _clip(value) for key, value in scripts_raw.items() if key in INSTALL_HOOKS and key not in RUN_HOOKS}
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
        # An added dependency's own publish time is not read here, so check 4 holds on it.
        "added_dependencies": [{"name": dep, "spec": current_deps[dep], "published_at": None} for dep in added],
        "removed_dependencies": removed,
        # OSV is not queried by this module. Checks 5 and 11 ask OSV.dev in preinstall (one read, shared).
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
    if not_run:
        # Kept for the record: npm does not run these on a registry install.
        body["scripts_not_run"] = not_run
    if not scripts and not body["native_build"]:
        body["install_code"] = "none"
    if not tarball.startswith(REGISTRY + "/"):
        # Check 6 blocks a tarball outside the public registry. Nothing is fetched from it.
        return body
    try:
        data = _fetch(tarball, TARBALL_MAX)
    except Exception as exc:
        # Too big or unreachable: keep the registry integrity. Checks 8 and e9 hold on it; OSV is still asked.
        body["tarball_note"] = "tarball not read; registry integrity kept"
        body["tarball_unreadable"] = f"tarball was not fetched ({str(exc)[:120] if isinstance(exc, RegistryError) else type(exc).__name__})"
        return body
    facts = _tarball_facts(data, scripts_raw)
    body["file_sha256"] = facts["tarball_sha256"]
    body["tarball_bytes"] = facts["tarball_bytes"]
    for key in ("source_excerpt", "source_excerpt_path", "tarball_metadata", "tarball_unreadable"):
        if key in facts:
            body[key] = facts[key]
    if scripts and "source_excerpt" not in body and "tarball_unreadable" not in body:
        # The hook runs a tool (node-gyp-build, prebuild-install), not a file in this package.
        body["install_command_only"] = "; ".join(f"{key}: {value}" for key, value in scripts.items())
    return body


DEP_TIME_READS = 50
# Dependency packuments only need `time`; a small cap and few workers keep memory low on Cloud Run.
DEP_PACKUMENT_MAX = 5 * 1024 * 1024
DEP_TIME_WORKERS = 3
# One total deadline for all the reads, so an anonymous preinstall cannot hold a server thread for long.
DEP_TIME_DEADLINE_S = 10.0


def publish_times(pairs: list[tuple[str, str]]) -> dict[tuple[str, str], str | None]:
    """Publish time of each (name, version) from its packument, for at most DEP_TIME_READS pairs.

    None when the read or the time failed, the packument is over DEP_PACKUMENT_MAX, or DEP_TIME_DEADLINE_S passed first. Pairs past the cap are left out; the caller says so.
    """
    from concurrent.futures import ThreadPoolExecutor, wait

    def one(pair: tuple[str, str]) -> str | None:
        try:
            times = json.loads(_fetch(f"{REGISTRY}/{quote(pair[0], safe='@')}", DEP_PACKUMENT_MAX)).get("time") or {}
            value = times.get(pair[1])
            return value if isinstance(value, str) else None
        except Exception:
            return None

    capped = pairs[:DEP_TIME_READS]
    pool = ThreadPoolExecutor(max_workers=DEP_TIME_WORKERS, thread_name_prefix="npm-dep-time")
    futures = {pair: pool.submit(one, pair) for pair in capped}
    wait(futures.values(), timeout=DEP_TIME_DEADLINE_S)
    # Past the deadline: drop queued reads and do not wait for running ones. Unread pairs come back None.
    pool.shutdown(wait=False, cancel_futures=True)
    return {pair: future.result() if future.done() and not future.cancelled() else None for pair, future in futures.items()}


def fenced_facts(body: dict) -> dict:
    """Short registry facts for the evidence bundle. build_bundle puts them inside the nonce fence."""
    return {
        "registry_source": body.get("registry_source"),
        "package": f"{body.get('package_name')}@{body.get('version')}",
        "published_at": body.get("published_at"),
        "publisher": body.get("publisher"),
        "previous_publisher": body.get("previous_publisher"),
        "previous_version": body.get("previous_version"),
        "install_scripts": body.get("scripts"),
        "provenance": body.get("provenance"),
        "description": body.get("description"),
    }
