"""Registry proxy: the decision for one version. Only versions a person allowed are served."""

from __future__ import annotations

import threading

import pytest

from shipgate import ledger, registry_live, registry_proxy
from shipgate.registry_proxy import decide
from shipgate.store import store
from tests import registry_fakes
from tests.registry_fakes import live  # noqa: F401 (fixture)

clean = registry_fakes.npm_package("demo-clean", "1.0.0")
mal = registry_fakes.npm_package("demo-mal", "1.0.0")
MAL_RECORD = {"id": "MAL-2026-9", "summary": "Steals tokens from the install machine"}


def _decide(pkg, team="acme", file_hash=None, packument=None):
    doc = pkg["version_doc"]
    return decide(team, "dev-mac", "npm", doc["name"], doc["version"], pkg["integrity"] if file_hash is None else file_hash, packument)


def test_unapproved_clean_package_is_not_served(client, live):
    registry_fakes.install([clean])
    d = _decide(clean)
    assert d.action == "held"  # nothing is served that no person voiced
    assert d.reason == "held: answer on your phone, then run the install again"


def test_approved_version_is_served_without_a_new_call(client, live):
    registry_fakes.install([clean])
    registry_fakes.approve("acme", clean)
    assert _decide(clean).action == "serve"
    assert store.list_gates() == []


def test_approval_does_not_serve_another_team(client, live):
    registry_fakes.install([clean])
    registry_fakes.approve("acme", clean)
    assert _decide(clean, team="beta").action == "held"


def test_malicious_listing_blocks_even_when_approved(client, live):
    registry_fakes.install([mal], osv={"demo-mal": [MAL_RECORD]})
    registry_fakes.approve("acme", mal)
    d = _decide(mal)
    assert d.action == "block"
    assert d.reason == "OSV marks demo-mal@1.0.0 as malicious (MAL-2026-9). Blocked."


def test_malicious_block_is_written_to_the_ledger(client, live):
    registry_fakes.install([mal], osv={"demo-mal": [MAL_RECORD]})
    _decide(mal)
    row = ledger.get(ledger.key("acme", "npm", "demo-mal", "1.0.0", mal["integrity"]))
    assert row["state"] == "blocked" and row["who"] == "OSV"
    # The block holds for the team even after OSV forgets the record.
    registry_fakes.install([mal])
    assert _decide(mal).action == "block"


def test_osv_down_blocks(client, live):
    registry_fakes.install([clean], osv=TimeoutError("fake OSV timeout"))
    registry_fakes.approve("acme", clean)
    d = _decide(clean)
    assert d.action == "block"
    assert d.reason == "advisory state for demo-clean@1.0.0 is unknown; fail closed"
    # An outage is not a finding: no permanent row, and the version is served again once OSV answers.
    assert ledger.by_version("acme", "npm", "demo-clean", "1.0.0")[0]["state"] == "approved"
    assert [r for r in ledger.by_version("acme", "npm", "demo-clean", "1.0.0") if r["state"] == "blocked"] == []
    registry_fakes.install([clean])
    assert _decide(clean).action == "serve"


def test_osv_down_writes_no_ledger_row(client, live):
    registry_fakes.install([clean], osv=TimeoutError("fake OSV timeout"))
    assert _decide(clean).action == "block"
    assert ledger.by_version("acme", "npm", "demo-clean", "1.0.0") == []
    registry_fakes.install([clean])
    assert _decide(clean).action == "held"


def test_mal_block_is_flagged_for_the_ledger_not_matched_by_words(client, live):
    registry_fakes.install([mal], osv={"demo-mal": [MAL_RECORD]})
    facts = registry_proxy.version_facts("npm", "demo-mal", "1.0.0", mal["integrity"])
    assert facts.action == "block" and facts.ledger_block is True
    registry_fakes.install([clean], osv=TimeoutError("fake OSV timeout"))
    facts = registry_proxy.version_facts("npm", "demo-clean", "1.0.0", clean["integrity"])
    assert facts.action == "block" and facts.ledger_block is False


def test_route_packument_for_another_name_is_refused(client, live):
    registry_fakes.install([clean])
    other = registry_fakes.npm_package("demo-other", "1.0.0")
    with pytest.raises(registry_live.RegistryError):
        registry_live.lookup("demo-clean@1.0.0", packument=other["packument"])


def test_registry_down_blocks(client, live):
    registry_fakes.install([clean])
    registry_fakes.approve("acme", clean)

    def down(url, max_bytes):
        raise registry_live.RegistryError("fake registry outage")

    registry_live.set_fetcher(down)
    d = _decide(clean)
    assert d.action == "block"
    assert d.reason == "the registry changed while it was checked; fail closed"


def test_integrity_mismatch_between_request_and_lookup_blocks(client, live):
    registry_fakes.install([clean])
    other = "sha512-" + "A" * 86 + "=="
    registry_fakes.approve("acme", {**clean, "integrity": other})
    d = _decide(clean, file_hash=other)
    assert d.action == "block"
    assert d.reason == "the registry changed while it was checked; fail closed"


def test_empty_file_hash_never_matches_a_row(client, live):
    registry_fakes.install([clean])
    store.put_approval(ledger.key("acme", "npm", "demo-clean", "1.0.0", ""), {
        "team": "acme", "ecosystem": "npm", "name": "demo-clean", "version": "1.0.0", "file_hash": "",
        "state": "approved", "gate_id": "g", "who": "someone"})
    d = _decide(clean, file_hash="")
    assert d.action == "block"
    assert d.reason == "the registry changed while it was checked; fail closed"


def test_route_packument_is_reused_not_read_again(client, live):
    log = registry_fakes.install([clean])
    registry_fakes.approve("acme", clean)
    assert _decide(clean, packument=clean["packument"]).action == "serve"
    assert "https://registry.npmjs.org/demo-clean" not in log
    assert "https://registry.npmjs.org/demo-clean/1.0.0" in log


def test_legacy_uppercase_name_keeps_its_case(client, live):
    legacy = registry_fakes.npm_package("JSONStream", "1.3.5")
    log = registry_fakes.install([legacy])
    assert _decide(legacy).action == "held"
    assert "https://registry.npmjs.org/JSONStream" in log
    assert registry_live.parse_spec("JSONStream@1.3.5") == ("JSONStream", "1.3.5")


def test_decide_cap_answers_busy(client, live, monkeypatch):
    monkeypatch.setenv("SHIPGATE_PROXY_DECIDE_MAX", "1")
    registry_fakes.install([clean])
    entered, release = threading.Event(), threading.Event()

    def slow_osv(payload):
        entered.set()
        release.wait(5)
        return {"vulns": []}

    from shipgate import advisories

    advisories.set_osv_fetcher(slow_osv)
    first: list = []
    worker = threading.Thread(target=lambda: first.append(_decide(clean)))
    worker.start()
    try:
        assert entered.wait(5)
        busy = _decide(clean)
        assert busy.action == "busy" and busy.reason == "gate busy; try again"
    finally:
        release.set()
        worker.join(5)
    assert first[0].action == "held"
    assert _decide(clean).action == "held"  # the slot is given back


def test_other_ecosystem_blocks_until_it_is_served(client, live):
    d = decide("acme", "dev-mac", "pypi", "demo-clean", "1.0.0", "sha256=abc")
    assert d.action == "block"
