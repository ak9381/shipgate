"""Gate-open lookups run side by side instead of one after another.

Measured on Cloud Run (3 Dec 2026, logs of one release): npm packument, npm
version document, tarball, then OSV, in series, about 0.85 s, OSV alone about
0.55 s. OSV needs only name and version, so it is prefetched as soon as the
release line is known. The version document is fetched while the packument
is read. Same requests, same checks, same fail-closed handling. Offline.
"""

from __future__ import annotations

import json
import time

import pytest

from shipgate import advisories, registry_live
from tests.test_registry_live import READ_AT, SNAPSHOT, TARBALL


def _slow_registry(calls, delay=0.3):
    def fetch(url, max_bytes):
        calls.append(url)
        time.sleep(delay if not url.endswith(".tgz") else 0.01)
        if url == "https://registry.npmjs.org/esbuild":
            return json.dumps(SNAPSHOT).encode()
        if url == "https://registry.npmjs.org/esbuild/0.28.2":
            return json.dumps(SNAPSHOT["versions"]["0.28.2"]).encode()
        if url.endswith(".tgz"):
            return TARBALL
        raise OSError("404 " + url)

    return fetch


@pytest.fixture()
def slow(monkeypatch):
    calls = []
    monkeypatch.setattr(registry_live, "now", lambda: READ_AT)
    registry_live.set_fetcher(_slow_registry(calls))
    yield calls
    registry_live.set_fetcher(None)


def test_packument_and_version_doc_are_fetched_together(slow):
    started = time.perf_counter()
    body = registry_live.lookup("esbuild@0.28.2", read_at=READ_AT)
    took = time.perf_counter() - started
    assert body["package_name"] == "esbuild" and body["version"] == "0.28.2"
    assert took < 0.5, f"two 0.3 s fetches ran in series ({took:.2f}s)"
    assert slow.count("https://registry.npmjs.org/esbuild/0.28.2") == 1


def test_version_doc_failure_still_fails_closed(monkeypatch):
    def fetch(url, max_bytes):
        if url == "https://registry.npmjs.org/esbuild":
            return json.dumps(SNAPSHOT).encode()
        raise TimeoutError("fake timeout")

    registry_live.set_fetcher(fetch)
    try:
        with pytest.raises(registry_live.RegistryError):
            registry_live.lookup("esbuild@0.28.2", read_at=READ_AT)
    finally:
        registry_live.set_fetcher(None)


def test_osv_prefetch_is_used_once_and_saves_the_wait():
    calls = []

    def osv(payload):
        calls.append(payload)
        time.sleep(0.3)
        return {"vulns": []}

    advisories.set_osv_fetcher(osv)
    advisories.clear_prefetch()
    try:
        advisories.prefetch_osv("npm", "esbuild", "0.28.2")
        time.sleep(0.35)  # the registry work happens meanwhile
        started = time.perf_counter()
        assert advisories.osv_query("npm", "esbuild", "0.28.2") == []
        assert time.perf_counter() - started < 0.1
        assert len(calls) == 1
        advisories.osv_query("npm", "esbuild", "0.28.2")
        assert len(calls) == 2, "a prefetch is used once; the next query reads OSV again"
    finally:
        advisories.set_osv_fetcher(None)
        advisories.clear_prefetch()


def test_osv_prefetch_error_fails_closed_like_a_direct_call():
    def osv(payload):
        raise TimeoutError("fake")

    advisories.set_osv_fetcher(osv)
    advisories.clear_prefetch()
    try:
        advisories.prefetch_osv("npm", "esbuild", "0.28.2")
        with pytest.raises(advisories.OSVError):
            advisories.osv_query("npm", "esbuild", "0.28.2")
    finally:
        advisories.set_osv_fetcher(None)
        advisories.clear_prefetch()


def test_stale_prefetch_is_ignored(monkeypatch):
    calls = []
    advisories.set_osv_fetcher(lambda p: calls.append(p) or {"vulns": []})
    advisories.clear_prefetch()
    clock = [100.0]
    monkeypatch.setattr(advisories, "_clock", lambda: clock[0])
    try:
        advisories.prefetch_osv("npm", "esbuild", "0.28.2")
        time.sleep(0.05)
        clock[0] += 60
        advisories.osv_query("npm", "esbuild", "0.28.2")
        assert len(calls) == 2
    finally:
        advisories.set_osv_fetcher(None)
        advisories.clear_prefetch()
