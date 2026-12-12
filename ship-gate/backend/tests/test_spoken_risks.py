"""The call says the install's issues grouped into at most five spoken risks, malicious first.

The phone screen lists every finding: the dependency check keeps each one in its items.
"""

from __future__ import annotations

from types import SimpleNamespace

from shipgate import advisories, registry_live
from shipgate.live_relay import _hold_reasons
from shipgate.models import Finding
from shipgate.preinstall import check_dependencies
from tests.test_registry_live import READ_AT

MAL = ["mal-a", "mal-b", "mal-c"]
CVE = {"cve-c": "CVE-2022-24785", "cve-d": "CVE-2023-0001", "cve-e": "CVE-2023-0002"}
YOUNG = ["young-g", "young-h", "young-i", "young-j"]
UNREAD = ["unread-k", "unread-l"]


def _deps_check(monkeypatch) -> dict:
    names = MAL + list(CVE) + ["unknown-f"] + YOUNG + UNREAD + ["clean-m"]

    def fake_advisories(deps, *args, live=False):
        found = [Finding(f"MAL-2026-{i}", "block", f"{n}@1.0.0 is listed as malicious (MAL-2026-{i})", "osv.dev") for i, n in enumerate(MAL)]
        found += [Finding(f"GHSA-x-{n}", "high", f"OSV lists GHSA-x-{n}, {cve} for {n}@1.0.0", "osv.dev") for n, cve in CVE.items()]
        found.append(Finding("advisory-unknown", "block", "advisory state for unknown-f@1.0.0 is unknown; fail closed", "timeout"))
        return found

    young = (READ_AT.replace(hour=0)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    times = {(n, "1.0.0"): (young if n in YOUNG else None if n in UNREAD else "2024-01-01T00:00:00.000Z") for n in names}
    monkeypatch.setattr(advisories, "package_advisories", fake_advisories)
    monkeypatch.setattr(registry_live, "enabled", lambda: True)
    monkeypatch.setattr(registry_live, "publish_times", lambda pairs: times)
    deps = [{"name": n, "version": "1.0.0"} for n in names]
    return check_dependencies({"package_name": "top", "version": "1.0.0", "dependencies": deps}, READ_AT)


def _gate(check: dict) -> SimpleNamespace:
    scripts = {"id": "2", "name": "install scripts", "decision": "block", "reason": "install scripts were not inspected"}
    findings = [
        {"rule_id": f"preinstall-{c['id']}", "severity": c["decision"] if c["decision"] == "block" else "high", "summary": c["reason"], "detail": c["name"]}
        for c in (scripts, check)
    ]
    return SimpleNamespace(package="top", repo="top", status="held", tier={}, findings=findings, checks=[scripts, check], announced_sha256="ab" * 32)


def test_twelve_dependency_findings_become_at_most_five_spoken_risks_malicious_first(monkeypatch):
    check = _deps_check(monkeypatch)
    # The screen gets all twelve: 3 malicious, 3 CVE, 1 unknown, 4 young, 1 unread line.
    assert check["decision"] == "block" and len(check["items"]) == 12
    assert {item["kind"] for item in check["items"]} == {"malicious", "advisory", "unknown", "young", "unread"}

    reasons = _hold_reasons(_gate(check), SimpleNamespace(review={}))
    spoken = [risk["summary"] for risk in reasons["risks"]]
    assert len(spoken) == 5 and reasons["more_risks"] == 1
    assert spoken[0] == "Three dependencies are listed as malicious, including mal-a at 1.0.0."
    assert "The advisory state of one dependency is unknown, unknown-f at 1.0.0." in spoken
    assert "Three dependencies have known CVEs, including CVE-2022-24785." in spoken
    assert "Four dependencies were published less than 72 hours ago, including young-g at 1.0.0." in spoken
    # Plain spoken English: no @, no dashes between words, no semicolons or colons.
    for line in spoken:
        assert "@" not in line and ";" not in line and ":" not in line and " - " not in line, line


def test_one_malicious_and_one_cve_are_said_by_name(monkeypatch):
    monkeypatch.setattr(advisories, "package_advisories", lambda deps, *a, live=False: [
        Finding("MAL-2026-9", "block", "x@1.2.0 is listed as malicious (MAL-2026-9)", "osv.dev"),
        Finding("GHSA-y", "high", "OSV lists GHSA-y for y@2.0.0", "osv.dev"),
    ])
    monkeypatch.setattr(registry_live, "enabled", lambda: True)
    monkeypatch.setattr(registry_live, "publish_times", lambda pairs: {p: "2024-01-01T00:00:00.000Z" for p in pairs})
    deps = [{"name": "x", "version": "1.2.0"}, {"name": "y", "version": "2.0.0"}]
    check = check_dependencies({"package_name": "top", "version": "1.0.0", "dependencies": deps}, READ_AT)
    gate = SimpleNamespace(package="top", repo="top", status="held", tier={}, checks=[check], announced_sha256="",
                           findings=[{"rule_id": "preinstall-deps", "severity": "block", "summary": check["reason"], "detail": "dependencies"}])
    spoken = [risk["summary"] for risk in _hold_reasons(gate, SimpleNamespace(review={}))["risks"]]
    assert spoken == ["One dependency is listed as malicious, x at 1.2.0.", "One dependency has a known advisory, GHSA-y."]
