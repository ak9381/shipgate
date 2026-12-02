"""Detection fixes found by the package eval (ship-gate/eval). Every test here runs offline.

The OSV rows below are trimmed copies of real OSV.dev replies read on 2026-12-02 (ids, summaries,
severity and affected ranges only). The registry replies are small hand-made stand-ins.
"""

from __future__ import annotations

import json

import pytest

from shipgate import advisories, registry_live
from shipgate.preinstall import check_known_vulns, check_malicious_advisory, check_typosquat

CHALK_MAL = {
    "id": "MAL-2025-46969",
    "summary": "Malicious code in chalk (npm)",
    "affected": [{"package": {"name": "chalk", "ecosystem": "npm"}, "versions": ["5.6.1"]}],
}
DEBUG_GHSA_MALWARE = {
    "id": "GHSA-4x49-vf9v-38px",
    "summary": "debug@4.4.2 contains malware after npm account takeover",
    "database_specific": {"severity": "HIGH", "cwe_ids": ["CWE-506"]},
    "affected": [
        {"package": {"name": "debug", "ecosystem": "npm"}, "ranges": [{"type": "SEMVER", "events": [{"introduced": "4.4.2"}, {"fixed": "4.4.3"}]}]}
    ],
}
LODASH_HIGH = {
    "id": "GHSA-35jh-r3h4-6jhm",
    "aliases": ["CVE-2021-23337"],
    "summary": "Command Injection in lodash",
    "database_specific": {"severity": "HIGH", "cwe_ids": ["CWE-77"]},
    "affected": [
        {"package": {"name": "lodash", "ecosystem": "npm"}, "ranges": [{"type": "SEMVER", "events": [{"introduced": "0"}, {"fixed": "4.17.21"}]}]}
    ],
}
LODASH_MODERATE = {
    "id": "GHSA-29mw-wpgm-hmr9",
    "aliases": ["CVE-2020-28500"],
    "summary": "Regular Expression Denial of Service (ReDoS) in lodash",
    "database_specific": {"severity": "MODERATE"},
    "affected": [
        {"package": {"name": "lodash", "ecosystem": "npm"}, "ranges": [{"type": "SEMVER", "events": [{"introduced": "4.0.0"}, {"fixed": "4.17.21"}]}]}
    ],
}
MINIMIST_CRITICAL = {
    "id": "GHSA-xvch-5gv4-984h",
    "aliases": ["CVE-2021-44906"],
    "summary": "Prototype Pollution in minimist",
    "database_specific": {"severity": "CRITICAL"},
    "affected": [
        {
            "package": {"name": "minimist", "ecosystem": "npm"},
            "ranges": [{"type": "SEMVER", "events": [{"introduced": "0"}, {"fixed": "0.2.4"}, {"introduced": "1.0.0"}, {"fixed": "1.2.6"}]}],
        }
    ],
}
CVSS_ONLY = {
    "id": "GHSA-cvss-only-0001",
    "summary": "Remote code execution",
    "severity": [{"type": "CVSS_V3", "score": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:C/C:H/I:H/A:H"}],
    "affected": [{"package": {"name": "pkg", "ecosystem": "npm"}, "ranges": [{"type": "SEMVER", "events": [{"introduced": "0"}]}]}],
}


@pytest.fixture()
def live(monkeypatch):
    monkeypatch.setenv("SHIPGATE_REGISTRY", "live")


def _osv(*vulns):
    return lambda payload: {"vulns": list(vulns)}


def _body(name, version):
    return {"ecosystem": "npm", "package_name": name, "version": version, "advisory_ids": []}


# OSV parsing


def test_cvss3_base_score_matches_the_spec_examples():
    assert advisories.cvss3_base_score("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:C/C:H/I:H/A:H") == 10.0
    assert advisories.cvss3_base_score("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H") == 9.8
    assert advisories.cvss3_base_score("CVSS:3.1/AV:N/AC:H/PR:N/UI:N/S:U/C:H/I:N/A:N") == 5.9
    assert advisories.cvss3_base_score("CVSS:4.0/AV:N/AC:L/AT:N/PR:N/UI:N/VC:H/VI:H/VA:H/SC:N/SI:N/SA:N") is None
    assert advisories.cvss3_base_score("garbage") is None


def test_osv_query_marks_malicious_records_and_fixed_versions():
    advisories.set_osv_fetcher(_osv(CHALK_MAL, DEBUG_GHSA_MALWARE, LODASH_HIGH, CVSS_ONLY))
    rows = {row["id"]: row for row in advisories.osv_query("npm", "debug", "4.4.2")}
    assert rows["MAL-2025-46969"]["malicious"] is True
    assert rows["GHSA-4x49-vf9v-38px"]["malicious"] is True, "CWE-506 is embedded malicious code"
    assert rows["GHSA-4x49-vf9v-38px"]["fixed"] == ["4.4.3"]
    assert rows["GHSA-35jh-r3h4-6jhm"]["malicious"] is False
    assert rows["GHSA-35jh-r3h4-6jhm"]["severity"] == "high"
    assert rows["GHSA-cvss-only-0001"]["cvss"] == 10.0
    assert rows["GHSA-cvss-only-0001"]["severity"] == "critical"


# Check 5: malicious records block in live registry mode


def test_mal_advisory_blocks_with_id_and_summary(live):
    advisories.set_osv_fetcher(_osv(CHALK_MAL))
    found = check_malicious_advisory(_body("chalk", "5.6.1"))
    assert found["decision"] == "block" and found["live"] is True
    assert "MAL-2025-46969" in found["reason"]
    assert "Malicious code in chalk" in found["reason"]
    assert found["reason"].startswith("OSV marks chalk@5.6.1 as malicious")


def test_ghsa_malware_record_blocks_too(live):
    advisories.set_osv_fetcher(_osv(DEBUG_GHSA_MALWARE))
    found = check_malicious_advisory(_body("debug", "4.4.2"))
    assert found["decision"] == "block"
    assert "GHSA-4x49-vf9v-38px" in found["reason"]


def test_no_malicious_record_allows_check_5(live):
    advisories.set_osv_fetcher(_osv(LODASH_HIGH))
    assert check_malicious_advisory(_body("lodash", "4.17.20"))["decision"] == "allow"


def test_osv_failure_on_check_5_never_allows(live):
    def broken(payload):
        raise TimeoutError("slow")

    advisories.set_osv_fetcher(broken)
    assert check_malicious_advisory(_body("lodash", "4.17.20"))["decision"] in {"hold", "block"}


def test_osv_is_asked_once_for_checks_5_and_11(live):
    seen = []

    def fetch(payload):
        seen.append(payload)
        return {"vulns": [LODASH_HIGH]}

    advisories.set_osv_fetcher(fetch)
    body = _body("lodash", "4.17.20")
    check_malicious_advisory(body)
    check_known_vulns(body)
    assert len(seen) == 1


# Check 11: plain sentence with the fixed version; critical blocks


def test_known_vuln_holds_and_names_the_fixed_version(live):
    advisories.set_osv_fetcher(_osv(LODASH_HIGH, LODASH_MODERATE))
    found = check_known_vulns(_body("lodash", "4.17.20"))
    assert found["decision"] == "hold"
    assert found["reason"].startswith("OSV lists 2 known vulnerabilities for lodash@4.17.20: CVE-2020-28500, CVE-2021-23337")
    assert "Fixed in 4.17.21." in found["reason"]


def test_critical_known_vuln_blocks(live):
    advisories.set_osv_fetcher(_osv(MINIMIST_CRITICAL))
    found = check_known_vulns(_body("minimist", "1.2.5"))
    assert found["decision"] == "block"
    assert "critical" in found["reason"].lower()
    assert "Fixed in 1.2.6." in found["reason"]


def test_cvss_nine_or_more_blocks_without_a_severity_label(live):
    advisories.set_osv_fetcher(_osv(CVSS_ONLY))
    assert check_known_vulns(_body("pkg", "1.0.0"))["decision"] == "block"


def test_malicious_rows_are_left_to_check_5(live):
    advisories.set_osv_fetcher(_osv(CHALK_MAL))
    found = check_known_vulns(_body("chalk", "5.6.1"))
    assert found["decision"] == "allow"
    assert "check 5" in found["reason"]


# Lookalike names


@pytest.mark.parametrize(
    ("name", "like"),
    [("crossenv", "cross-env"), ("lodahs", "lodash"), ("axois", "axios"), ("@typess/node", "@types/node"), ("types-node", "@types/node")],
)
def test_lookalike_names_say_what_they_look_like(name, like):
    found = check_typosquat({"package_name": name, "ecosystem": "npm"})
    assert found["decision"] == "hold"
    assert found["reason"].startswith(f"Name looks like {like}")


@pytest.mark.parametrize("name", ["react", "zod", "date-fns", "typescript", "esbuild", "@swc/core", "sharp", "bcrypt", "sqlite3", "lodash", "@types/node", "mysql2", "bcryptjs"])
def test_genuine_names_are_not_lookalikes(name):
    assert check_typosquat({"package_name": name, "ecosystem": "npm"})["decision"] == "allow"


# Registry: removed versions and holding packages


def _packument(name, versions, description="x"):
    return {
        "name": name,
        "description": description,
        "versions": {v: {"name": name, "version": v, "dist": {}} for v in versions},
        "time": {v: "2020-01-01T00:00:00.000Z" for v in versions},
    }


def _fetcher(docs: dict):
    def fetch(url, cap):
        if url in docs:
            return json.dumps(docs[url]).encode()
        raise registry_live.NotFound("404 " + url)

    return fetch


def test_removed_version_is_a_plain_blocked_sentence():
    doc = _packument("event-stream", ["3.3.5", "4.0.0"])
    doc["time"]["3.3.6"] = "2018-09-09T00:00:00.000Z"  # npm keeps the time of a removed version
    registry_live.set_fetcher(_fetcher({"https://registry.npmjs.org/event-stream": doc}))
    try:
        with pytest.raises(registry_live.Unpublished) as err:
            registry_live.lookup("event-stream@3.3.6")
    finally:
        registry_live.set_fetcher(None)
    assert str(err.value) == "Version 3.3.6 of event-stream is no longer on npm (often removed after an incident). Blocked."


def test_security_holding_package_is_named():
    holder = _packument("flatmap-stream", ["0.0.1-security"], "security holding package")
    registry_live.set_fetcher(_fetcher({"https://registry.npmjs.org/flatmap-stream": holder}))
    try:
        with pytest.raises(registry_live.Unpublished) as err:
            registry_live.lookup("flatmap-stream@0.1.1")
    finally:
        registry_live.set_fetcher(None)
    assert "security holding package" in str(err.value)
    assert str(err.value).endswith("Blocked.")


def test_version_that_never_existed_says_so():
    registry_live.set_fetcher(_fetcher({"https://registry.npmjs.org/react": _packument("react", ["19.2.0"])}))
    try:
        with pytest.raises(registry_live.Unpublished) as err:
            registry_live.lookup("react@99.0.0")
    finally:
        registry_live.set_fetcher(None)
    assert str(err.value) == "Version 99.0.0 of react was never published on npm. Blocked."


def test_package_missing_from_npm_is_a_plain_blocked_sentence():
    registry_live.set_fetcher(_fetcher({}))
    try:
        with pytest.raises(registry_live.Unpublished) as err:
            registry_live.lookup("nope-not-here@1.0.0")
    finally:
        registry_live.set_fetcher(None)
    assert str(err.value) == "nope-not-here is not on npm (removed or never published). Blocked."


# The whole install line: a removed malicious version still names the OSV record and the lookalike


def test_removed_malicious_version_blocks_and_names_the_mal_record_first(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_REGISTRY", "live")
    chalk = _packument("chalk", ["5.6.0", "5.6.2"])
    chalk["time"]["5.6.1"] = "2025-09-08T13:00:00.000Z"
    registry_live.set_fetcher(_fetcher({"https://registry.npmjs.org/chalk": chalk}))
    advisories.set_osv_fetcher(_osv(CHALK_MAL))
    try:
        opened = client.post("/api/v1/talk", json={"text": "install chalk@5.6.1"}).json()
    finally:
        registry_live.set_fetcher(None)
    gate = opened["gate"]
    assert opened["decision"] == "block" and gate["status"] == "blocked"
    blocked = [item for item in gate["checks"] if item["decision"] == "block"]
    assert blocked[0]["id"] == "5" and "MAL-2025-46969" in blocked[0]["reason"]
    assert any(item["id"] == "registry" and "no longer on npm" in item["reason"] for item in blocked)
    assert "MAL-2025-46969" in gate["headline"]


def test_removed_lookalike_names_the_real_package(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_REGISTRY", "live")
    registry_live.set_fetcher(_fetcher({}))
    try:
        opened = client.post("/api/v1/talk", json={"text": "install crossenv@6.1.1"}).json()
    finally:
        registry_live.set_fetcher(None)
    gate = opened["gate"]
    assert opened["decision"] == "block"
    reasons = " ".join(item["reason"] for item in gate["checks"] if item["decision"] != "allow")
    assert "Name looks like cross-env" in reasons
    assert "not on npm" in reasons


# Big tarballs: read only what install-code analysis needs. OSV is always asked.


def _tgz(files: dict[str, str], extra_members: int = 0) -> bytes:
    import io
    import tarfile

    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as tar:
        for name, text in files.items():
            data = text.encode("utf-8")
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        for index in range(extra_members):
            info = tarfile.TarInfo(f"package/fp/f{index}.js")
            info.size = 0
            tar.addfile(info, io.BytesIO(b""))
    return out.getvalue()


def test_selective_read_skips_the_member_cap_and_reads_only_wanted_files():
    from shipgate.scan import MAX_MEMBERS, read_install_files

    data = _tgz({"package/package.json": '{"name": "big"}', "package/lodash.js": "module.exports = 1\n"}, extra_members=MAX_MEMBERS + 50)
    texts, problem = read_install_files(data, {"package.json", "lodash.js"})
    assert problem == ""
    assert set(texts) == {"package.json", "lodash.js"}


def test_selective_read_reports_a_link_without_raising():
    import io
    import tarfile

    from shipgate.scan import read_install_files

    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as tar:
        info = tarfile.TarInfo("package/install.js")
        info.type = tarfile.SYMTYPE
        info.linkname = "/etc/passwd"
        tar.addfile(info)
    texts, problem = read_install_files(out.getvalue(), {"install.js"})
    assert "link" in problem


def _big_lodash_docs():
    doc = _packument("lodash", ["4.17.19", "4.17.20"])
    for version, entry in doc["versions"].items():
        entry["main"] = "lodash.js"
        entry["license"] = "MIT"
        entry["dist"] = {"tarball": f"https://registry.npmjs.org/lodash/-/lodash-{version}.tgz", "integrity": "sha512-x"}
    tgz = _tgz({"package/package.json": json.dumps({"name": "lodash", "version": "4.17.20"}), "package/lodash.js": "module.exports = {}\n"}, extra_members=1049)
    return doc, tgz


def test_big_tarball_still_reads_install_code_and_osv(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_REGISTRY", "live")
    doc, tgz = _big_lodash_docs()

    def fetch(url, cap):
        if url == "https://registry.npmjs.org/lodash":
            return json.dumps(doc).encode()
        if url == "https://registry.npmjs.org/lodash/4.17.20":
            return json.dumps(doc["versions"]["4.17.20"]).encode()
        if url.endswith(".tgz"):
            return tgz
        raise registry_live.NotFound(url)

    registry_live.set_fetcher(fetch)
    advisories.set_osv_fetcher(_osv(LODASH_HIGH, LODASH_MODERATE))
    try:
        opened = client.post("/api/v1/talk", json={"text": "install lodash@4.17.20"}).json()
    finally:
        registry_live.set_fetcher(None)
    gate = opened["gate"]
    checks = {item["id"]: item for item in gate["checks"]}
    assert "registry" not in checks, "a big tarball is not a registry failure"
    assert checks["11"]["decision"] == "hold" and "CVE-2021-23337" in checks["11"]["reason"]
    assert checks["11"]["source"].startswith("OSV, live, read ")
    assert checks["5"]["source"].startswith("OSV, live, read ")
    assert checks["8"]["decision"] in {"allow", "hold"}


def test_unreadable_tarball_holds_and_still_reports_osv(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_REGISTRY", "live")
    doc, _tgz_bytes = _big_lodash_docs()
    for entry in doc["versions"].values():
        entry["scripts"] = {"postinstall": "node postinstall.js"}  # a hook, so check 8 must read code

    def fetch(url, cap):
        if url == "https://registry.npmjs.org/lodash":
            return json.dumps(doc).encode()
        if url == "https://registry.npmjs.org/lodash/4.17.20":
            return json.dumps(doc["versions"]["4.17.20"]).encode()
        if url.endswith(".tgz"):
            return b"not a tarball"
        raise registry_live.NotFound(url)

    registry_live.set_fetcher(fetch)
    advisories.set_osv_fetcher(_osv(LODASH_HIGH))
    try:
        opened = client.post("/api/v1/talk", json={"text": "install lodash@4.17.20"}).json()
    finally:
        registry_live.set_fetcher(None)
    checks = {item["id"]: item for item in opened["gate"]["checks"]}
    assert checks["8"]["decision"] == "hold" and "not read" in checks["8"]["reason"]
    assert checks["e9"]["decision"] == "hold"
    assert checks["11"]["decision"] == "hold" and "CVE-2021-23337" in checks["11"]["reason"]
    assert opened["decision"] != "allow"


def test_malicious_record_is_named_first_in_check_5_and_not_counted_in_11(live):
    lodahs_mal = {"id": "MAL-2025-25502", "summary": "Malicious code in lodahs (npm)", "affected": []}
    other = {"id": "GHSA-hm6q-r2jc-cpqh", "aliases": ["CVE-2019-19771"], "summary": "x", "database_specific": {"severity": "HIGH"}}
    advisories.set_osv_fetcher(_osv(other, lodahs_mal))
    body = _body("lodahs", "9.9.9")
    five, eleven = check_malicious_advisory(body), check_known_vulns(body)
    assert five["decision"] == "block" and "MAL-2025-25502" in five["reason"]
    assert eleven["reason"].startswith("OSV lists 1 known vulnerability for lodahs@9.9.9: CVE-2019-19771.")


# Install code: only real install hooks are read. main is runtime code, not install code.


def _live_body(scripts: dict, files: dict, *, deps_added: bool = False, main: str = "index.js"):
    doc = _packument("pkg", ["1.0.0", "1.0.1"])
    for version, entry in doc["versions"].items():
        entry.update({"main": main, "license": "MIT", "scripts": scripts})
        entry["dist"] = {"tarball": f"https://registry.npmjs.org/pkg/-/pkg-{version}.tgz", "integrity": "sha512-x"}
    if deps_added:
        doc["versions"]["1.0.1"]["dependencies"] = {"node-addon-api": "^8.0.0"}
    packed = {"package/package.json": json.dumps({"name": "pkg", "version": "1.0.1", "scripts": scripts}), **files}
    tgz = _tgz(packed)

    def fetch(url, cap):
        if url == "https://registry.npmjs.org/pkg":
            return json.dumps(doc).encode()
        if url == "https://registry.npmjs.org/pkg/1.0.1":
            return json.dumps(doc["versions"]["1.0.1"]).encode()
        if url.endswith(".tgz"):
            return tgz
        raise registry_live.NotFound(url)

    registry_live.set_fetcher(fetch)
    try:
        return registry_live.lookup("pkg@1.0.1")
    finally:
        registry_live.set_fetcher(None)


MINIFIED = "var a=" + "1+" * 7000 + "1;\n"


def test_no_install_hook_means_no_install_code_and_no_obfuscation_claim(live):
    from shipgate.preinstall import check_install_code, check_install_scripts

    body = _live_body({}, {"package/index.js": MINIFIED})
    found = check_install_code(body)
    assert found["decision"] == "allow"
    assert "obfusc" not in found["reason"].lower()
    assert "no code at install time" in found["reason"]
    assert check_install_scripts(body)["decision"] == "allow"


def test_missing_main_file_does_not_block_a_package_with_no_hooks(live):
    from shipgate.preinstall import check_install_code

    body = _live_body({}, {}, main="")
    assert check_install_code(body)["decision"] == "allow"


def test_prepare_is_not_run_on_a_registry_install(live):
    from shipgate.preinstall import check_install_scripts

    body = _live_body({"prepare": "husky install"}, {})
    assert check_install_scripts(body)["decision"] == "allow"
    assert body["scripts_not_run"] == {"prepare": "husky install"}


def test_hook_that_runs_a_tool_holds_with_the_command_named(live):
    from shipgate.preinstall import check_install_code

    body = _live_body({"install": "node-gyp-build"}, {"package/bcrypt.js": MINIFIED})
    found = check_install_code(body)
    assert found["decision"] == "hold"
    assert "node-gyp-build" in found["reason"]
    assert "obfusc" not in found["reason"].lower()


def test_added_dependency_without_a_publish_time_holds_in_live_mode(live):
    from datetime import datetime, timezone

    from shipgate.preinstall import check_maintainer_and_young_dependency

    body = _live_body({}, {}, deps_added=True)
    found = check_maintainer_and_young_dependency(body, datetime(2026, 12, 2, tzinfo=timezone.utc))
    assert found["decision"] == "hold"
    assert "node-addon-api" in found["reason"]


def test_node_e_require_is_followed_to_the_file():
    files = registry_live._script_files({"postinstall": "node -e \"try{require('./postinstall')}catch(e){}\""})
    assert files == ["postinstall.js"]


def test_fixture_line_keeps_the_osv_label_on_osv_checks(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_REGISTRY", "live")
    advisories.set_osv_fetcher(_osv({"id": "MAL-2025-25502", "summary": "Malicious code in lodahs (npm)"}))
    gate = client.post("/api/v1/talk", json={"text": "install lodahs"}).json()["gate"]
    five = [item for item in gate["checks"] if item["id"] == "5"][0]
    assert five["decision"] == "block"
    assert five["source"].startswith("OSV, live")


def test_prose_banner_with_colour_codes_is_not_called_obfuscated():
    """core-js 3.39.0 postinstall prints a thank-you banner. High entropy from colour codes and URLs, but it is prose."""
    from shipgate.static_rules import analyse_install_code

    banner = (
        "var BANNER = '\\u001B[96mThank you for using core-js (\\u001B[94m https://github.com/zloirock/core-js \\u001B[96m) "
        "for polyfilling JavaScript standard library!\\u001B[0m\\n\\n';\nconsole.log(BANNER);\n"
    )
    report = analyse_install_code(banner, "postinstall.js")
    assert not [item for item in report["signals"] if item["kind"] == "obfuscation"]


def test_random_payload_string_is_still_called_obfuscated():
    import base64
    import hashlib

    from shipgate.static_rules import analyse_install_code

    blob = base64.b64encode(b"".join(hashlib.sha256(bytes([i])).digest() for i in range(8))).decode()
    report = analyse_install_code(f"var p = '{blob}';\n", "install.js")
    assert [item for item in report["signals"] if item.get("measure") == "entropy"]
