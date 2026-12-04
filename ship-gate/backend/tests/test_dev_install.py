"""`shipgate install <name>@<version>` from a developer machine (bug seen 4 Dec 2026 on Cloud Run).

The CLI sends only the name and version. The server must read the package itself, the same way as the
spoken "install <name>@<version>" line, then hold and page the phone. Offline: fake npm and OSV.
"""

from __future__ import annotations

import pytest

from shipgate import advisories, registry_live
from tests.test_registry_live import NATURAL, READ_AT, _fake

BARE = {"ecosystem": "npm", "phase": "install", "package_name": "esbuild", "version": "0.28.2", "requested_by": "shipgate-cli"}
MISSING_FACTS = ("publish time missing", "was not supplied", "not both supplied", "resolved URL missing", "file hash missing")


@pytest.fixture()
def live(monkeypatch):
    monkeypatch.setenv("SHIPGATE_REGISTRY", "live")
    monkeypatch.setattr(registry_live, "now", lambda: READ_AT)
    calls: list[str] = []
    registry_live.set_fetcher(_fake(calls))
    yield calls
    registry_live.set_fetcher(None)


def _say(client, sid, text, sha=None):
    body = {"text": text, **({"artefact_sha256": sha} if sha else {})}
    return client.post(f"/api/v1/voice/{sid}/utterance", json=body).json()


def test_bare_install_reads_the_registry_and_holds_for_voice(client, live):
    report = client.post("/api/v1/preinstall", json=BARE).json()
    assert any("registry.npmjs.org/esbuild" in url for url in live)
    assert report["decision"] == "hold", report["reasons"]
    for reason in report["reasons"]:
        assert not any(bit in reason for bit in MISSING_FACTS), reason
    gate = client.get(f"/api/v1/gates/{report['gate_id']}").json()
    assert gate["kind"] == "preinstall"
    assert gate["status"] == "awaiting"
    assert report["session_id"] and gate["session"]["state"] != "closed"
    assert gate["package_source"]["kind"] == "live"
    # The go binds to this exact package: name, version and integrity.
    assert gate["identity_sha256"] and gate["artefact_sha256"] == gate["identity_sha256"]
    # Not the demo service around it.
    assert gate["repo"] == "developer install"


def test_go_after_a_passed_reason_clears_the_install(client, live):
    report = client.post("/api/v1/preinstall", json=BARE).json()
    sid, gid = report["session_id"], report["gate_id"]
    sha = client.get(f"/api/v1/gates/{gid}").json()["artefact_sha256"]
    assert _say(client, sid, "go", sha)["accepted"] is False  # reviewer first
    assert _say(client, sid, NATURAL)["reviewer"]["verdict"] == "pass"
    assert _say(client, sid, "go", sha)["accepted"] is True
    shipped = client.post(f"/api/v1/gates/{gid}/tools/ship", headers={"X-Shipgate-Voice-Session": sid})
    assert shipped.status_code == 200, shipped.text
    gate = client.get(f"/api/v1/gates/{gid}").json()
    assert (gate["status"], gate["decision"]) == ("clear", "allow")
    assert any(e["kind"] == "tool.go" and e["payload"]["artefact_sha256"] == gate["identity_sha256"] for e in gate["audit_events"])


def test_typed_allow_after_a_passed_reason_clears_the_install(client, live):
    report = client.post("/api/v1/preinstall", json=BARE).json()
    sid, gid = report["session_id"], report["gate_id"]
    sha = client.get(f"/api/v1/gates/{gid}").json()["artefact_sha256"]
    assert _say(client, sid, "allow", sha)["accepted"] is False
    assert _say(client, sid, NATURAL)["reviewer"]["verdict"] == "pass"
    assert _say(client, sid, "allow", sha)["accepted"] is True
    gate = client.get(f"/api/v1/gates/{gid}").json()
    assert (gate["status"], gate["decision"]) == ("clear", "allow")


def test_osv_advisories_reach_the_reasons(client, live):
    advisories.set_osv_fetcher(
        lambda payload: {"vulns": [{"id": "GHSA-test-0001", "aliases": ["CVE-2000-0001"], "summary": "test only", "affected": []}]}
    )
    report = client.post("/api/v1/preinstall", json=BARE).json()
    assert any("CVE-2000-0001" in reason for reason in report["reasons"]), report["reasons"]


def test_registry_failure_blocks(client, live):
    registry_live.set_fetcher(_fake([], fail="registry.npmjs.org/esbuild"))
    report = client.post("/api/v1/preinstall", json=BARE).json()
    assert report["decision"] == "block"
    assert report["status"] == "blocked"
    assert any("registry lookup failed" in reason for reason in report["reasons"])


def test_bare_install_without_live_registry_fails_closed_and_says_why(client, monkeypatch):
    monkeypatch.delenv("SHIPGATE_REGISTRY", raising=False)
    report = client.post("/api/v1/preinstall", json=BARE).json()
    assert report["decision"] == "block"
    assert "SHIPGATE_REGISTRY is not live" in report["reasons"][0]


def test_facts_sent_by_the_caller_skip_the_lookup(client, live):
    client.post("/api/v1/preinstall", json={**BARE, "published_at": "2026-11-01T00:00:00Z"})
    assert live == []


def test_phone_copy_matches_the_change():
    """A blocked release says nothing ships; only installs say installs. No call was placed: not "Not answered"."""
    from pathlib import Path

    static = Path(__file__).resolve().parents[1] / "shipgate" / "static"
    js = (static / "phone.js").read_text(encoding="utf-8")
    css = (static / "phone.css").read_text(encoding="utf-8")
    assert 'installGate() ? "Blocked. Nothing installs." : "Blocked. Nothing ships."' in js
    assert '"No call needed"' in js
    feed = css[css.index(".strip.feed li {") : css.index("@keyframes row-in")]
    assert "white-space: nowrap;\n  animation" not in feed and "-webkit-line-clamp: 2" in feed
