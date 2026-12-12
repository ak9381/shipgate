"""Fake npm packages for the registry proxy tests (Tasks 2a, 2b, 3 and 8). Fictional names only.

Nothing here touches the network: install() swaps in a fake registry fetcher and a fake OSV fetcher.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import tarfile
from datetime import datetime, timezone
from urllib.parse import quote

import pytest

from shipgate import advisories, ledger, registry_live, registry_proxy

READ_AT = datetime(2026, 12, 12, 6, 0, tzinfo=timezone.utc)
REGISTRY = registry_live.REGISTRY


def _tarball(name: str, version: str, scripts: dict, extra: dict | None = None) -> bytes:
    files = {"package/package.json": json.dumps({"name": name, "version": version, "scripts": scripts}), **(extra or {})}
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz", format=tarfile.PAX_FORMAT) as tar:
        for path, text in files.items():
            data = text.encode("utf-8")
            info = tarfile.TarInfo(path)
            info.size = len(data)
            info.mtime = 0  # fixed, so the bytes and the integrity never change between calls
            tar.addfile(info, io.BytesIO(data))
    return out.getvalue()


def npm_package(name, version, *, published_at="2026-01-05T00:00:00Z", scripts=None, provenance=True, tamper=False, deps=None, files=None) -> dict:
    """{packument, version_doc, tarball, served_bytes, integrity}. tamper=True serves other bytes than the integrity names.
    files: more tarball members, {"package/<path>": text}."""
    tarball = _tarball(name, version, scripts or {}, files)
    integrity = "sha512-" + base64.b64encode(hashlib.sha512(tarball).digest()).decode()
    base = name.rsplit("/", 1)[-1]
    dist = {
        "tarball": f"{REGISTRY}/{name}/-/{base}-{version}.tgz",
        "integrity": integrity,
        "shasum": hashlib.sha1(tarball).hexdigest(),
    }
    if provenance:
        dist["attestations"] = {"provenance": {"predicateType": "https://slsa.dev/provenance/v1"}}
    version_doc = {
        "name": name,
        "version": version,
        "description": f"{name} test package",
        "license": "MIT",
        "_npmUser": {"name": "demo-publisher"},
        "scripts": scripts or {},
        "dependencies": deps or {},
        "dist": dist,
    }
    packument = {
        "name": name,
        "description": f"{name} test package",
        "dist-tags": {"latest": version},
        "versions": {version: version_doc},
        "time": {"created": published_at, "modified": published_at, version: published_at},
    }
    served = tarball + b"tampered" if tamper else tarball
    return {"packument": packument, "version_doc": version_doc, "tarball": tarball, "served_bytes": served, "integrity": integrity}


class FetchLog(list):
    """Every URL read, in order. .streamed lists the URLs the proxy streamed to a client."""

    def __init__(self) -> None:
        super().__init__()
        self.streamed: list[str] = []


def install(packages, osv=None) -> FetchLog:
    """Serve these packages from the fake registry and the fake streamer. Returns the fetch log.

    osv: None (no records), {name: [OSV records]}, or an Exception to raise (OSV down).
    """
    routes: dict[str, bytes] = {}
    for pkg in packages:
        doc = pkg["version_doc"]
        path = quote(doc["name"], safe="@")
        routes[f"{REGISTRY}/{path}"] = json.dumps(pkg["packument"]).encode()
        routes[f"{REGISTRY}/{path}/{quote(doc['version'])}"] = json.dumps(doc).encode()
        routes[doc["dist"]["tarball"]] = pkg["served_bytes"]
    log = FetchLog()

    def fetch(url: str, max_bytes: int) -> bytes:
        log.append(url)
        if url not in routes:
            raise registry_live.NotFound("404")
        return routes[url]

    def osv_fetch(payload: dict) -> dict:
        if isinstance(osv, Exception):
            raise osv
        return {"vulns": (osv or {}).get(payload["package"]["name"], [])}

    def stream(url: str, max_bytes: int):
        log.streamed.append(url)
        if url not in routes:
            raise registry_live.NotFound("404")
        data = routes[url]
        return iter([data[i : i + 64] for i in range(0, len(data), 64)])

    registry_live.set_fetcher(fetch)
    registry_proxy.set_streamer(stream)
    advisories.set_osv_fetcher(osv_fetch)
    return log


def approve(team: str, pkg: dict) -> None:
    """The approved ledger row Task 2b writes after a voiced allow the reviewer accepted. Unit tests only."""
    doc = pkg["version_doc"]
    row = {"team": team, "ecosystem": "npm", "name": doc["name"], "version": doc["version"], "file_hash": pkg["integrity"],
           "state": "approved", "gate_id": "test-gate", "who": "test approver", "reason": "needed for the test",
           "at": "2026-12-12T06:00:00Z", "releases": []}
    ledger.put(ledger.key(team, "npm", doc["name"], doc["version"], pkg["integrity"]), row)


@pytest.fixture()
def live(monkeypatch):
    """Live registry mode on fakes, a fixed clock and empty proxy caches."""
    monkeypatch.setenv("SHIPGATE_REGISTRY", "live")
    monkeypatch.setattr(registry_live, "now", lambda: READ_AT)
    registry_proxy.clear_caches()
    advisories.clear_prefetch()
    yield
    registry_live.set_fetcher(None)
    registry_proxy.set_streamer(None)
    registry_proxy.clear_caches()
    advisories.clear_prefetch()
