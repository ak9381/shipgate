"""Live npm registry line (SHIPGATE_REGISTRY=live). Every test here runs offline.

The registry reply is a trimmed snapshot read once on 2026-12-02 (tests/data/npm_esbuild_0.28.2.json).
The tarball below is synthetic: a stand-in with the same file names, not the real esbuild bytes.
"""

from __future__ import annotations

import io
import json
import tarfile
from datetime import datetime, timezone
from pathlib import Path

import pytest

from shipgate import registry_live
from shipgate.reviewer import review_answer

SNAPSHOT = json.loads((Path(__file__).parent / "data" / "npm_esbuild_0.28.2.json").read_text(encoding="utf-8"))
NATURAL = "We need esbuild to bundle the console. Its install script only fetches the platform binary, and I accept that risk."
READ_AT = datetime(2026, 12, 2, 6, 0, tzinfo=timezone.utc)


def _tarball() -> bytes:
    files = {
        "package/package.json": json.dumps({"name": "esbuild", "version": "0.28.2", "scripts": {"postinstall": "node install.js"}}),
        # Synthetic. Shaped like an install script that picks a platform binary.
        "package/install.js": "const path = process.env.ESBUILD_BINARY_PATH\nconst https = require('https')\n// picks the platform binary\n",
        "package/lib/main.js": "module.exports = {}\n",
    }
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as tar:
        for name, text in files.items():
            data = text.encode("utf-8")
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return out.getvalue()


TARBALL = _tarball()


def _fake(calls: list[str], *, fail: str | None = None, packument: dict | None = None):
    doc = packument or SNAPSHOT

    def fetch(url: str, max_bytes: int) -> bytes:
        calls.append(url)
        if fail and fail in url:
            raise TimeoutError("fake timeout")
        if url == "https://registry.npmjs.org/esbuild":
            return json.dumps(doc).encode()
        if url == "https://registry.npmjs.org/esbuild/0.28.2":
            return json.dumps(doc["versions"]["0.28.2"]).encode()
        if url == "https://registry.npmjs.org/esbuild/-/esbuild-0.28.2.tgz":
            return TARBALL
        raise OSError("404 " + url)

    return fetch


@pytest.fixture()
def live(monkeypatch):
    calls: list[str] = []
    monkeypatch.setenv("SHIPGATE_REGISTRY", "live")
    monkeypatch.delenv("SHIPGATE_DEMO_PACKAGE", raising=False)
    monkeypatch.setattr(registry_live, "now", lambda: READ_AT)
    registry_live.set_fetcher(_fake(calls))
    yield calls
    registry_live.set_fetcher(None)


def _open(client, text="ship demo-payments") -> dict:
    opened = client.post("/api/v1/talk", json={"text": text})
    assert opened.status_code == 200, opened.text
    return opened.json()


def _say(client, sid: str, text: str, sha: str | None = None) -> dict:
    body = {"text": text, **({"artefact_sha256": sha} if sha else {})}
    return client.post(f"/api/v1/voice/{sid}/utterance", json=body).json()


def _held(gate: dict) -> dict:
    return {item["name"]: item for item in gate["checks"] if item["decision"] != "allow"}


# Default: fixtures, no network.


def test_default_run_never_touches_the_network(client, monkeypatch):
    monkeypatch.delenv("SHIPGATE_REGISTRY", raising=False)

    def boom(*_args, **_kwargs):
        raise AssertionError("network was dialled in the default run")

    import httpx

    monkeypatch.setattr(httpx, "stream", boom)
    monkeypatch.setattr(httpx, "get", boom)
    monkeypatch.setattr(registry_live, "http_fetch", boom)
    opened = _open(client)
    gate = opened["gate"]
    assert gate["package"] == "tzdata-lite"
    assert gate["package_source"]["kind"] == "fixture"
    assert gate["package_source"]["chip"] == "fixture"
    assert all(item["source"] == "fixture" for item in gate["checks"])
    assert all(item.get("source") in {"fixture", "local"} for item in gate["findings"])


# Mapping.


def test_lookup_maps_esbuild_into_the_fixture_shape(live):
    body = registry_live.lookup("esbuild@0.28.2", read_at=READ_AT)
    assert body["published_at"] == "2026-08-08T20:00:55.454Z"
    assert body["scripts"] == {"postinstall": "node install.js"}
    assert body["publisher"] == "GitHub Actions"
    assert body["previous_version"] == "0.28.1"
    assert body["previous_publisher"] == "GitHub Actions"
    assert body["provenance"] == "verified"
    assert "not re-verified" in body["provenance_reason"]
    assert body["resolved"] == "https://registry.npmjs.org/esbuild/-/esbuild-0.28.2.tgz"
    assert body["licence"] == "MIT"
    assert body["deprecated"] is False
    assert body["added_dependencies"] == [] and body["removed_dependencies"] == []
    assert body["manifest_integrity"] == body["lock_integrity"]
    assert body["manifest_integrity"]["esbuild@0.28.2"].startswith("sha512-")
    import hashlib

    assert body["file_sha256"] == hashlib.sha256(TARBALL).hexdigest()
    assert body["source_excerpt_path"] == "install.js"
    assert body["tarball_metadata"] == body["published_metadata"]
    assert body["registry_source"] == "npm registry, live, read 2026-12-02T06:00:00Z"
    # The packument and version document are read side by side (test_lookup_parallel.py), so order varies.
    assert sorted(live) == sorted([
        "https://registry.npmjs.org/esbuild",
        "https://registry.npmjs.org/esbuild/0.28.2",
        "https://registry.npmjs.org/esbuild/-/esbuild-0.28.2.tgz",
    ])


def test_large_or_missing_tarball_keeps_registry_integrity(live):
    registry_live.set_fetcher(_fake([], fail=".tgz"))
    body = registry_live.lookup("esbuild@0.28.2", read_at=READ_AT)
    assert body["file_sha256"].startswith("sha512-")
    assert "source_excerpt" not in body and "tarball_metadata" not in body


def test_added_dependency_has_no_publish_time_so_check_4_fails_closed(live):
    doc = json.loads(json.dumps(SNAPSHOT))
    doc["versions"]["0.28.2"]["dependencies"] = {"brand-new-dep": "^1.0.0"}
    registry_live.set_fetcher(_fake([], packument=doc))
    body = registry_live.lookup("esbuild@0.28.2", read_at=READ_AT)
    assert body["added_dependencies"] == [{"name": "brand-new-dep", "spec": "^1.0.0", "published_at": None}]
    from shipgate.preinstall import evaluate

    check4 = [item for item in evaluate(body, READ_AT)["checks"] if item["id"] == "4"][0]
    # Fails closed as a hold (a person checks the new dependency), not a block: every version that adds a
    # dependency was blocked before, which the package eval showed as false blocks (bcrypt 6.0.0).
    assert check4["decision"] == "hold"
    assert "brand-new-dep" in check4["reason"]


def test_spec_needs_an_exact_version():
    for bad in ("esbuild", "esbuild@latest", "esbuild@^0.28", "../etc@1.0.0"):
        with pytest.raises(registry_live.RegistryError):
            registry_live.parse_spec(bad)
    assert registry_live.parse_spec("@scope/pkg@1.2.3") == ("@scope/pkg", "1.2.3")


# The live release line.


def test_ship_demo_payments_live_reads_esbuild_and_holds(client, live):
    opened = _open(client)
    gate = opened["gate"]
    assert gate["package"] == "esbuild"
    assert gate["ref"] == "0.28.2"
    assert opened["decision"] != "allow"
    assert gate["status"] == "awaiting"
    held = _held(gate)
    assert held["install scripts"]["decision"] == "hold"
    assert "postinstall" in held["install scripts"]["reason"]
    assert "published age" not in held
    assert "typosquat" not in held
    assert "maintainer change" not in held
    provenance = [item for item in gate["checks"] if item["name"] == "provenance"][0]
    assert provenance["decision"] == "allow"
    assert all(item["decision"] != "block" for item in gate["checks"])
    label = "npm registry, live, read 2026-12-02T06:00:00Z"
    assert gate["package_source"] == {
        "kind": "live",
        "label": label,
        "chip": "live npm",
        "read_at": "2026-12-02T06:00:00Z",
        "package": "esbuild@0.28.2",
        "file_sha256": gate["package_source"]["file_sha256"],
        "previous_version": "0.28.1",
    }
    assert held["install scripts"]["source"] == label
    assert provenance["source"] == label
    workflow = [item for item in gate["checks"] if item["id"] == "e3"][0]
    assert workflow["source"] == "fixture"
    script_finding = [item for item in gate["findings"] if item["rule_id"] == "preinstall-2"][0]
    assert script_finding["source"] == label


def test_registry_text_reaches_the_prompt_only_inside_the_fence(client, live):
    gate = _open(client)["gate"]
    evidence = gate["evidence"]
    nonce = gate["evidence_nonce"]
    start = evidence.index(f"<<PKG_DATA nonce={nonce}>>")
    end = evidence.index(f"<<END_PKG_DATA nonce={nonce}>>")
    assert "GitHub Actions" in evidence[start:end]
    assert "GitHub Actions" not in evidence[:start] + evidence[end:]


def test_natural_reason_passes_and_go_ships_the_build_digest(client, live):
    opened = _open(client)
    gate = opened["gate"]
    view = {"package": gate["package"], "findings": gate["findings"]}
    assert review_answer(NATURAL, view)["verdict"] == "pass"
    sid, gid, sha = opened["session_id"], opened["gate_id"], gate["artefact_sha256"]
    early = _say(client, sid, "go", sha)
    assert early["accepted"] is False
    reason = _say(client, sid, NATURAL)
    assert reason["reviewer"]["verdict"] == "pass", reason
    went = _say(client, sid, "go", sha)
    assert went["accepted"] is True and went["intent"] == "go"
    shipped = client.post(f"/api/v1/gates/{gid}/tools/ship", headers={"X-Shipgate-Voice-Session": sid})
    assert shipped.status_code == 200, shipped.text
    # The binding is to the build bytes, not the package tarball.
    assert shipped.json()["artefact_sha256"] == sha


def test_vague_reason_does_not_pass(client, live):
    gate = _open(client)["gate"]
    view = {"package": gate["package"], "findings": gate["findings"]}
    assert review_answer("We need esbuild, please let it through now", view)["verdict"] != "pass"


def test_install_any_pinned_package_in_live_mode(client, live):
    opened = _open(client, "install esbuild@0.28.2")
    assert opened["gate"]["package"] == "esbuild"
    assert opened["gate"]["package_source"]["kind"] == "live"


def test_demo_package_is_configurable(client, live, monkeypatch):
    monkeypatch.setenv("SHIPGATE_DEMO_PACKAGE", "nope-not-here@1.0.0")
    opened = _open(client)
    assert opened["gate"]["status"] == "blocked"
    assert opened["gate"]["package"] == "nope-not-here"


def test_fixture_lines_stay_fixtures_in_live_mode(client, live):
    for line in ("demo-payments-fixture", "install tzdata-lite", "install lodahs"):
        gate = _open(client, line)["gate"]
        assert gate["package_source"]["kind"] == "fixture"
    assert live == []


# Fail closed.


@pytest.mark.parametrize("fail", ["registry.npmjs.org/esbuild", "esbuild/0.28.2"])
def test_registry_failure_blocks_and_never_allows(client, live, fail):
    registry_live.set_fetcher(_fake([], fail=fail))
    opened = _open(client)
    gate = opened["gate"]
    assert opened["decision"] == "block"
    assert gate["status"] == "blocked"
    finding = gate["findings"][0]
    assert finding["rule_id"] == "registry-lookup"
    assert finding["summary"].startswith("registry lookup failed")
    sid, gid, sha = opened["session_id"], opened["gate_id"], gate["artefact_sha256"]
    _say(client, sid, "We need esbuild for the console build, the registry lookup failed, I accept the risk")
    _say(client, sid, "go", sha)
    shipped = client.post(f"/api/v1/gates/{gid}/tools/ship", headers={"X-Shipgate-Voice-Session": sid})
    assert shipped.status_code != 200


def test_garbage_reply_fails_closed(client, live):
    registry_live.set_fetcher(lambda url, cap: b"<html>not json</html>")
    opened = _open(client)
    assert opened["gate"]["status"] == "blocked"
    assert "registry lookup failed" in opened["gate"]["findings"][0]["summary"]


def test_real_fetcher_refuses_other_hosts():
    with pytest.raises(registry_live.RegistryError):
        registry_live.http_fetch("https://example.com/esbuild", 1000)
