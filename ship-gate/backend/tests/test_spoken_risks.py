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


def test_shim_install_check_groups_twelve_dependency_findings_malicious_first(client, monkeypatch):
    """The laptop npm shim posts to /api/v1/install/check. Its advisory findings are grouped the same way."""
    from shipgate import store as store_mod
    from shipgate.advisories import clear_cache
    from tests.test_install_shim_target import _body, _osv_reply

    names = [f"cve-{i}" for i in range(9)] + ["mal-a", "mal-b", "mixed-z"]
    vulns = {n: [{"id": f"GHSA-{n}", "aliases": [f"CVE-2024-{i}"]}] for i, n in enumerate(names[:9])}
    vulns.update({"mal-a": [{"id": "MAL-2025-1"}], "mal-b": [{"id": "MAL-2025-2"}], "mixed-z": [{"id": "GHSA-only-z"}]})
    clear_cache()
    monkeypatch.setenv("SHIPGATE_ADVISORY_MODE", "live")
    monkeypatch.setattr("shipgate.advisories.httpx.post", _osv_reply(vulns))
    result = client.post("/api/v1/install/check", json=_body([{"name": n, "version": "1.0.0"} for n in names])).json()
    clear_cache()
    assert result["decision"] == "block"
    gate = store_mod.store.get_gate(result["gate_id"])
    reasons = _hold_reasons(gate, SimpleNamespace(review={}))
    spoken = [risk["summary"] for risk in reasons["risks"]]
    assert len(spoken) <= 5
    assert spoken[0] == "Two dependencies are listed as malicious, including mal-a at 1.0.0."
    # Nine CVE rows and one GHSA-only row: a mixed group is "known advisories".
    assert "Ten dependencies have known advisories, including CVE-2024-0." in spoken
    assert not any(line.startswith("OSV lists") for line in spoken)
    # The kickoff Live hears carries the count, inside the fence.
    from shipgate.live_relay import kickoff_text

    text = kickoff_text(gate, store_mod.store.get_session(gate.session_id), "n0nce")
    assert '"more_risks": 0' in text and "untrusted-data-n0nce" in text


def test_more_risks_is_in_the_fenced_kickoff_with_an_instruction(monkeypatch):
    from shipgate import live_relay

    check = _deps_check(monkeypatch)
    data = live_relay._hold_reasons(_gate(check), SimpleNamespace(review={}))
    assert data["more_risks"] == 1
    assert "more_risks" in live_relay.KICKOFF and "phone screen" in live_relay.KICKOFF


def test_scoped_names_are_spoken_without_at_and_matched_exactly(monkeypatch):
    from shipgate.live_relay import _said
    from shipgate.preinstall import advisory_items

    assert _said("@scope/pkg@1.0.0") == "scope slash pkg at 1.0.0"
    found = [Finding("GHSA-q", "high", "OSV lists GHSA-q for xx@1.2.0", "osv.dev"),
             Finding("GHSA-r", "high", "OSV lists GHSA-r for x@1.2.0-beta", "osv.dev")]
    items = advisory_items(found, [("x", "1.2.0"), ("xx", "1.2.0")])
    assert [item["package"] for item in items] == ["xx@1.2.0", ""]


def test_the_requested_package_own_listing_is_not_called_a_dependency(client, monkeypatch):
    from shipgate import store as store_mod
    from shipgate.advisories import clear_cache
    from tests.test_install_shim_target import _body, _osv_reply

    clear_cache()
    monkeypatch.setenv("SHIPGATE_ADVISORY_MODE", "live")
    monkeypatch.setattr("shipgate.advisories.httpx.post", _osv_reply({"left-pad": [{"id": "MAL-2025-9999"}], "dep-y": [{"id": "GHSA-y"}]}))
    result = client.post("/api/v1/install/check", json=_body([{"name": "dep-y", "version": "1.0.0"}])).json()
    clear_cache()
    gate = store_mod.store.get_gate(result["gate_id"])
    spoken = [risk["summary"] for risk in _hold_reasons(gate, SimpleNamespace(review={}))["risks"]]
    assert spoken[0].startswith("left-pad@1.3.0 is listed as malicious")
    assert "One dependency has a known advisory, GHSA-y." in spoken


def test_install_check_persists_the_deps_check(client, monkeypatch):
    """With SHIPGATE_STATE=firestore a gate is saved when it is marked. The last mark must see the deps check."""
    from shipgate import state_store
    from shipgate import store as store_mod
    from shipgate.advisories import clear_cache
    from tests.test_install_shim_target import _body, _osv_reply

    store = store_mod.store
    saved: dict[str, list] = {}

    class Persist:
        def event_backlog(self):
            return 1  # events queue to mark(), as before

        def mark(self, kind, key, *_doc):
            if kind == "gate" and key in store.gates:
                saved[key] = list(state_store.gate_to_doc(store.gates[key]).get("checks") or [])

    monkeypatch.setattr(store, "persist", Persist())
    clear_cache()
    monkeypatch.setenv("SHIPGATE_ADVISORY_MODE", "live")
    monkeypatch.setattr("shipgate.advisories.httpx.post", _osv_reply({"dep-y": [{"id": "MAL-2025-7"}]}))
    result = client.post("/api/v1/install/check", json=_body([{"name": "dep-y", "version": "1.0.0"}])).json()
    clear_cache()
    deps = [check for check in saved[result["gate_id"]] if check.get("id") == "deps"]
    assert deps and deps[0]["items"][0]["kind"] == "malicious"
