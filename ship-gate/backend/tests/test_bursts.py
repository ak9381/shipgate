"""Install bursts: one gate and one call per laptop install through the registry proxy. Fake npm, fake OSV, fixed clock."""

from __future__ import annotations

import threading

from shipgate import bursts, ledger, registry_proxy
from shipgate.registry_proxy import decide
from shipgate.store import store
from tests import registry_fakes
from tests.registry_fakes import live  # noqa: F401 (fixture)
from tests.test_registry_live import NATURAL

five = [registry_fakes.npm_package(f"demo-clean-{i}", "1.0.0") for i in range(5)]
clean, other = five[0], five[1]
mal = registry_fakes.npm_package("demo-mal", "1.0.0")
MAL_RECORD = {"id": "MAL-2026-9", "summary": "Steals tokens from the install machine"}


def _decide(pkg, team="acme", laptop="dev-mac"):
    doc = pkg["version_doc"]
    return decide(team, laptop, "npm", doc["name"], doc["version"], pkg["integrity"])


def _say(client, sid, text, sha=None):
    body = {"text": text, **({"artefact_sha256": sha} if sha else {})}
    return client.post(f"/api/v1/voice/{sid}/utterance", json=body).json()


def _only_gate():
    gates = store.list_gates()
    assert len(gates) == 1, [g.id for g in gates]
    return gates[0]


def _prompt(gate):
    return store.get_session(gate.session_id).prompt


def test_first_unapproved_version_opens_one_install_gate_and_pages(client, live):
    registry_fakes.install([clean])
    d = _decide(clean)
    assert (d.action, d.reason) == ("held", "held: answer on your phone, then run the install again")
    gate = _only_gate()
    assert d.gate_id == gate.id and gate.kind == "preinstall" and gate.team == "acme" and gate.session_id
    assert gate.status == "awaiting"
    assert gate.burst["members"] == [{"ecosystem": "npm", "name": "demo-clean-0", "version": "1.0.0", "file_hash": clean["integrity"]}]
    assert gate.identity_sha256 == gate.announced_sha256 == bursts.identity(gate.burst["members"])
    assert _prompt(gate).startswith("npm wants 1 new package; ")


def test_later_versions_join_the_same_burst_and_update_the_words(client, live):
    registry_fakes.install(five)
    ids = {_decide(pkg).gate_id for pkg in five}
    gate = _only_gate()
    assert ids == {gate.id}
    assert len(gate.burst["members"]) == 5 and "npm wants 5 new packages" in _prompt(gate)
    assert gate.identity_sha256 == gate.announced_sha256 == bursts.identity(gate.burst["members"])
    from shipgate.chain import sha256_hex

    assert sha256_hex(gate.artefact) == gate.identity_sha256  # the ship tool re-hashes these bytes


def test_a_version_already_in_the_burst_is_held_on_the_same_gate(client, live):
    registry_fakes.install([clean])
    first = _decide(clean)
    again = _decide(clean)
    assert again.action == "held" and again.gate_id == first.gate_id
    assert len(_only_gate().burst["members"]) == 1


def test_identity_is_the_sorted_member_set(client, live):
    members = [{"ecosystem": "npm", "name": p["version_doc"]["name"], "version": "1.0.0", "file_hash": p["integrity"]} for p in five]
    assert bursts.identity(members) == bursts.identity(list(reversed(members)))
    registry_fakes.install(five)
    for pkg in reversed(five):
        _decide(pkg)
    assert _only_gate().identity_sha256 == bursts.identity(members)


def test_blocked_version_leaves_the_burst_and_does_not_block_it(client, live):
    registry_fakes.install([clean, mal], osv={"demo-mal": [MAL_RECORD]})
    _decide(clean)
    d = _decide(mal)
    assert d.action == "block"
    gate = _only_gate()
    assert gate.status == "awaiting"
    assert [m["name"] for m in gate.burst["members"]] == ["demo-clean-0"]
    assert gate.burst["blocked"][0]["name"] == "demo-mal"
    assert " 1 was blocked and will not install (demo-mal@1.0.0)." in _prompt(gate)  # then the investigator's reason


def test_burst_freezes_when_the_reason_step_starts(client, live):
    registry_fakes.install([clean, other])
    first = _decide(clean)
    gate = store.get_gate(first.gate_id)
    before = gate.identity_sha256
    assert _say(client, gate.session_id, NATURAL)["reviewer"]["verdict"] == "pass"
    assert bursts.frozen(gate)
    second = _decide(other)
    assert second.action == "held" and second.gate_id != first.gate_id
    assert gate.identity_sha256 == before and len(gate.burst["members"]) == 1
    # A frozen member asked for again stays on its own gate: no second call for it.
    assert _decide(clean).gate_id == first.gate_id


def test_allow_after_reviewer_approves_every_member_and_retry_is_served(client, live):
    registry_fakes.install(five[:3])
    for pkg in five[:3]:
        _decide(pkg)
    gate = _only_gate()
    assert _say(client, gate.session_id, NATURAL)["reviewer"]["verdict"] == "pass"
    assert _say(client, gate.session_id, "allow", gate.identity_sha256)["accepted"] is True
    assert registry_proxy.gate_allowed(gate)
    for pkg in five[:3]:
        row = ledger.get(ledger.key("acme", "npm", pkg["version_doc"]["name"], "1.0.0", pkg["integrity"]))
        assert row["state"] == "approved" and row["gate_id"] == gate.id and row["who"] and row["reason"] == NATURAL[:200]
        assert _decide(pkg).action == "serve"
    assert len(store.list_gates()) == 1  # served without a new call


def test_allow_before_reviewer_approves_nothing(client, live):
    registry_fakes.install([clean])
    _decide(clean)
    gate = _only_gate()
    assert _say(client, gate.session_id, "allow", gate.identity_sha256)["accepted"] is False
    assert not registry_proxy.gate_allowed(gate)
    assert ledger.by_version("acme", "npm", "demo-clean-0", "1.0.0") == []
    assert _decide(clean).action == "held"


def test_allow_on_a_stale_hash_approves_nothing(client, live):
    registry_fakes.install([clean])
    _decide(clean)
    gate = _only_gate()
    assert _say(client, gate.session_id, NATURAL)["reviewer"]["verdict"] == "pass"
    assert _say(client, gate.session_id, "allow", "0" * 64)["accepted"] is False
    assert ledger.by_version("acme", "npm", "demo-clean-0", "1.0.0") == []


def test_spoken_block_writes_blocked_rows(client, live):
    registry_fakes.install([clean, other])
    _decide(clean)
    _decide(other)
    gate = _only_gate()
    assert _say(client, gate.session_id, "block")["accepted"] is True
    for pkg in (clean, other):
        rows = ledger.by_version("acme", "npm", pkg["version_doc"]["name"], "1.0.0")
        assert [r["state"] for r in rows] == ["blocked"]
        assert _decide(pkg).action == "block"


def test_parallel_requests_for_one_laptop_open_one_burst(client, live, monkeypatch):
    monkeypatch.setenv("SHIPGATE_PROXY_DECIDE_MAX", "8")
    pkgs = [registry_fakes.npm_package(f"demo-par-{i}", "1.0.0") for i in range(8)]
    registry_fakes.install(pkgs)
    out: list = []
    threads = [threading.Thread(target=lambda p=p: out.append(_decide(p))) for p in pkgs]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    gate = _only_gate()
    assert {d.gate_id for d in out} == {gate.id} and len(gate.burst["members"]) == 8


def test_two_laptops_get_two_bursts(client, live):
    registry_fakes.install([clean])
    a = _decide(clean, laptop="dev-mac")
    b = _decide(clean, laptop="dev-linux")
    assert a.gate_id != b.gate_id and len(store.list_gates()) == 2


def test_open_burst_cap_per_team(client, live, monkeypatch):
    monkeypatch.setenv("SHIPGATE_PROXY_BURSTS_MAX", "2")
    registry_fakes.install([clean])
    assert _decide(clean, laptop="dev-a").action == "held"
    assert _decide(clean, laptop="dev-b").action == "held"
    d = _decide(clean, laptop="dev-c")
    assert (d.action, d.reason) == ("block", "too many open installs for this team; answer or stop one first")
    assert _decide(clean, team="beta", laptop="dev-c").action == "held"  # the cap is per team


def test_burst_words_singular():
    assert bursts.prompt(1, 1, "why.", 0) == "npm wants 1 new package; 1 is held: why."
    assert bursts.prompt(2, 0, "", 0) == "npm wants 2 new packages; none are held: every check passed, and each new version still needs your voice."
    assert bursts.prompt(3, 2, "why.", 2) == "npm wants 3 new packages; 2 are held: why. 2 were blocked and will not install."


def test_burst_words_name_the_held_and_blocked_versions_up_to_the_cap():
    held = [f"demo-{i}@1.0.0" for i in range(7)]
    text = bursts.prompt(9, 7, "why.", 2, held_names=held, blocked_names=["demo-mal@1.0.0", "demo-old@1.0.0"])
    assert text == ("npm wants 9 new packages; 7 are held (demo-0@1.0.0, demo-1@1.0.0, demo-2@1.0.0, demo-3@1.0.0, demo-4@1.0.0"
                    " and 2 more): why. 2 were blocked and will not install (demo-mal@1.0.0, demo-old@1.0.0).")


scripted = registry_fakes.npm_package("demo-hooks", "1.0.0", scripts={"postinstall": "node setup.js"})


def test_words_name_held_members_and_malicious_blocks_first(client, live):
    old = registry_fakes.npm_package("demo-old", "1.0.0")
    registry_fakes.install([clean, scripted, mal], osv={"demo-mal": [MAL_RECORD]})
    _decide(clean)
    _decide(scripted)
    gate = _only_gate()
    gate.burst["blocked"].append({"name": "demo-old", "version": "1.0.0", "reason": "blocked for this team", "malicious": False})
    _decide(mal)
    words = _prompt(gate)
    assert "demo-hooks@1.0.0" in words
    assert "(demo-mal@1.0.0, demo-old@1.0.0)" in words
    assert old  # a fixture name only


def test_member_added_after_open_is_in_the_evidence_and_findings_the_reviewer_sees(client, live):
    from shipgate import engine

    registry_fakes.install([clean, scripted])
    _decide(clean)
    gate = _only_gate()
    nonce = gate.evidence_nonce
    assert "demo-hooks" not in gate.evidence_text
    _decide(scripted)
    assert gate.evidence_nonce != nonce
    assert "demo-hooks@1.0.0" in gate.evidence_text  # fenced registry facts of every member
    summaries = [f["summary"] for f in engine._gate_view(gate)["findings"]]
    assert any("postinstall" in text for text in summaries), summaries
    assert gate.status == "awaiting" and not gate.verdict_pending  # the fake verdict re-ran over the full set


def test_allow_before_the_refreshed_verdict_lands_is_refused(client, live, monkeypatch):
    from shipgate import engine

    jobs: list = []
    monkeypatch.setenv("SHIPGATE_ASYNC_VERDICT", "1")
    monkeypatch.setattr(engine, "_spawn", lambda fn, *args: jobs.append((fn, args)))
    registry_fakes.install([clean, scripted])
    _decide(clean)
    gate = _only_gate()
    fn, args = jobs.pop(0)
    fn(*args)  # the opening verdict lands
    assert not gate.verdict_pending
    _decide(scripted)
    assert gate.verdict_pending  # the evidence changed, so the verdict must be asked again
    assert _say(client, gate.session_id, NATURAL)["reviewer"]["verdict"] == "pass"
    refused = _say(client, gate.session_id, "allow", gate.identity_sha256)
    assert refused["accepted"] is False and "still checking" in refused["reason"]
    assert ledger.by_version("acme", "npm", "demo-clean-0", "1.0.0") == []
    fn, args = jobs.pop(0)
    fn(*args)
    assert not gate.verdict_pending and gate.status == "awaiting"
    assert _say(client, gate.session_id, "allow", gate.identity_sha256)["accepted"] is True


def test_a_stale_verdict_does_not_land_over_new_evidence(client, live, monkeypatch):
    from shipgate import engine

    jobs: list = []
    monkeypatch.setenv("SHIPGATE_ASYNC_VERDICT", "1")
    monkeypatch.setattr(engine, "_spawn", lambda fn, *args: jobs.append((fn, args)))
    registry_fakes.install([clean, scripted])
    _decide(clean)
    _decide(scripted)
    gate = _only_gate()
    assert len(jobs) == 1  # one investigator call in flight per gate; the join waits for it
    fn, args = jobs.pop(0)
    fn(*args)  # the verdict over member 1 is dropped, then one re-run covers both members
    kinds = [e["kind"] for e in store.events_for(gate.id)]
    assert kinds.count("verdict.stale") == 1 and kinds[-1] == "verdict.ready"
    assert not gate.verdict_pending and gate.status == "awaiting" and "demo-hooks@1.0.0" in gate.evidence_text


def test_a_version_in_a_finished_burst_opens_a_new_burst(client, live):
    registry_fakes.install([clean])
    first = _decide(clean)
    gate = store.get_gate(first.gate_id)
    gate.status = "installed"  # finished without a ledger row (for example go and ship, then npm ran)
    again = _decide(clean)
    assert again.action == "held" and again.gate_id != first.gate_id


def test_approve_writes_nothing_when_the_bound_hash_differs(client, live):
    registry_fakes.install([clean])
    _decide(clean)
    gate = _only_gate()
    assert _say(client, gate.session_id, NATURAL)["reviewer"]["verdict"] == "pass"
    gate.review_record["exact_hash"] = "0" * 64
    assert _say(client, gate.session_id, "allow", gate.identity_sha256)["accepted"] is True
    assert ledger.by_version("acme", "npm", "demo-clean-0", "1.0.0") == []
    assert any(e["kind"] == "burst.ledger_refused" for e in store.events_for(gate.id))


def test_ledger_rows_name_the_allow_speaker(client, live):
    registry_fakes.install([clean])
    _decide(clean)
    gate = _only_gate()
    assert _say(client, gate.session_id, NATURAL)["reviewer"]["verdict"] == "pass"
    from shipgate import engine

    with engine.gate_lock(gate.id):
        engine._speak(gate.session_id, "allow", gate.identity_sha256, speaker="phone:alice")
    row = ledger.by_version("acme", "npm", "demo-clean-0", "1.0.0")[0]
    assert row["state"] == "approved" and row["allowed_by"] == "phone:alice" and row["who"]
