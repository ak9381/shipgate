"""Registry proxy routes for npm: packuments point at the gate, tarballs stream only when a person voiced them."""

from __future__ import annotations

import logging

import pytest

from shipgate import limits, registry_proxy
from shipgate.registry_live import RegistryError
from shipgate.registry_proxy import HELD, fetch_verified, parse_npm_path, token_for
from shipgate.store import store
from tests import registry_fakes
from tests.registry_fakes import live  # noqa: F401 (fixture)

clean = registry_fakes.npm_package("demo-clean", "1.0.0")
young = registry_fakes.npm_package("demo-young", "1.0.0", published_at="2026-12-11T00:00:00Z")
scoped = registry_fakes.npm_package("@demo/scoped", "1.0.0")
tamper = registry_fakes.npm_package("demo-tamper", "1.0.0", tamper=True)
mal = registry_fakes.npm_package("demo-mal", "1.0.0")
five = [registry_fakes.npm_package(f"demo-clean-{i}", "1.0.0") for i in range(5)]
TOKEN = token_for("acme", "dev-mac", "acme-key")


@pytest.fixture()
def auth(monkeypatch):
    monkeypatch.setenv("SHIPGATE_TEAM_KEYS", '{"acme": "acme-key"}')
    return {"Authorization": f"Bearer {TOKEN}"}


def _chunks(data: bytes, size: int = 64) -> list[bytes]:
    return [data[i : i + size] for i in range(0, len(data), size)]


def test_packument_tarballs_point_at_the_gate(client, live, auth):
    registry_fakes.install([clean])
    dist = client.get("/registry/npm/demo-clean", headers=auth).json()["versions"]["1.0.0"]["dist"]
    assert dist["tarball"] == "http://testserver/registry/npm/demo-clean/-/demo-clean-1.0.0.tgz"
    assert dist["integrity"] == clean["integrity"]
    assert dist["shasum"] == clean["version_doc"]["dist"]["shasum"]


def test_packument_read_opens_no_burst(client, live, auth):
    # npm's dry run reads packuments through the proxy before the preflight; that must never ring the phone.
    registry_fakes.install([young])
    assert client.get("/registry/npm/demo-young", headers=auth).status_code == 200
    assert store.list_gates() == []


def test_scoped_packument_and_tarball(client, live, auth):
    registry_fakes.install([scoped])
    r = client.get("/registry/npm/@demo%2fscoped", headers=auth)
    assert r.status_code == 200
    assert r.json()["versions"]["1.0.0"]["dist"]["tarball"] == "http://testserver/registry/npm/@demo/scoped/-/scoped-1.0.0.tgz"
    registry_fakes.approve("acme", scoped)
    r = client.get("/registry/npm/@demo/scoped/-/scoped-1.0.0.tgz", headers=auth)
    assert r.status_code == 200 and r.content == scoped["tarball"]


def test_approved_tarball_streams_the_exact_bytes(client, live, auth):
    registry_fakes.install([clean])
    registry_fakes.approve("acme", clean)
    r = client.get("/registry/npm/demo-clean/-/demo-clean-1.0.0.tgz", headers=auth)
    assert r.status_code == 200 and r.content == clean["tarball"]
    assert store.list_gates() == []


def test_held_tarball_is_403_with_the_held_line(client, live, auth):
    log = registry_fakes.install([young])
    r = client.get("/registry/npm/demo-young/-/demo-young-1.0.0.tgz", headers=auth)
    assert r.status_code == 403 and r.json()["error"] == "held: answer on your phone, then run the install again"
    assert log.streamed == []


def test_unapproved_tarball_is_403_held_not_served(client, live, auth):
    log = registry_fakes.install([clean])
    r = client.get("/registry/npm/demo-clean/-/demo-clean-1.0.0.tgz", headers=auth)
    assert r.status_code == 403 and r.json()["error"] == HELD
    assert log.streamed == [] and len(store.list_gates()) == 1


def test_blocked_tarball_is_403_with_the_reason(client, live, auth):
    log = registry_fakes.install([mal], osv={"demo-mal": [{"id": "MAL-2026-9", "summary": "bad"}]})
    r = client.get("/registry/npm/demo-mal/-/demo-mal-1.0.0.tgz", headers=auth)
    assert r.status_code == 403 and r.json()["error"] == "OSV marks demo-mal@1.0.0 as malicious (MAL-2026-9). Blocked."
    assert log.streamed == []


def test_busy_is_503_and_never_serves(client, live, auth, monkeypatch):
    monkeypatch.setenv("SHIPGATE_PROXY_DECIDE_MAX", "1")
    log = registry_fakes.install([clean])
    registry_fakes.approve("acme", clean)
    slots = registry_proxy._semaphore()
    assert slots.acquire(blocking=False)
    try:
        r = client.get("/registry/npm/demo-clean/-/demo-clean-1.0.0.tgz", headers=auth)
    finally:
        slots.release()
    assert r.status_code == 503 and r.json()["error"] == registry_proxy.BUSY
    assert log.streamed == []


def test_tampered_tarball_is_502_with_no_body_bytes(client, live, auth):
    # Verify then send: npm on Windows left a cut tampered stream half extracted (ENOTEMPTY), so nothing goes out.
    log = registry_fakes.install([tamper])
    registry_fakes.approve("acme", tamper)
    r = client.get("/registry/npm/demo-tamper/-/demo-tamper-1.0.0.tgz", headers=auth)
    assert r.status_code == 502 and r.json() == {"error": "the file failed its check; fail closed"}
    assert tamper["served_bytes"][:64] not in r.content
    assert log.streamed == [tamper["version_doc"]["dist"]["tarball"]]


def test_good_tarball_has_content_length_equal_to_its_size(client, live, auth):
    registry_fakes.install([clean])
    registry_fakes.approve("acme", clean)
    r = client.get("/registry/npm/demo-clean/-/demo-clean-1.0.0.tgz", headers=auth)
    assert r.status_code == 200 and r.content == clean["tarball"]
    assert r.headers["content-length"] == str(len(clean["tarball"]))
    assert r.headers["content-type"] == "application/octet-stream"


def test_tampered_file_returns_nothing(live):
    registry_proxy.set_streamer(lambda url, cap: iter(_chunks(tamper["served_bytes"])))
    with pytest.raises(RegistryError):
        fetch_verified(tamper["version_doc"]["dist"]["tarball"], tamper["integrity"], 10_000_000)


def test_good_file_is_returned_whole(live):
    registry_proxy.set_streamer(lambda url, cap: iter(_chunks(clean["tarball"])))
    assert bytes(fetch_verified(clean["version_doc"]["dist"]["tarball"], clean["integrity"], 10_000_000)) == clean["tarball"]


def test_sha256_hex_expected_works(live):
    import hashlib

    registry_proxy.set_streamer(lambda url, cap: iter(_chunks(clean["tarball"])))
    want = "sha256=" + hashlib.sha256(clean["tarball"]).hexdigest()
    assert bytes(fetch_verified("https://files.pythonhosted.org/packages/x.tar.gz", want, 10_000_000)) == clean["tarball"]


def test_file_over_cap_is_refused_while_reading(live):
    read: list[int] = []

    def counted(url, cap):
        for chunk in _chunks(clean["tarball"]):
            read.append(len(chunk))
            yield chunk

    registry_proxy.set_streamer(counted)
    with pytest.raises(RegistryError):
        fetch_verified(clean["version_doc"]["dist"]["tarball"], clean["integrity"], 100)
    assert sum(read) <= 100 + 64  # it stopped at the first chunk past the cap


def test_stream_refuses_a_host_outside_the_fixed_list():
    called: list[str] = []
    registry_proxy.set_streamer(lambda url, cap: called.append(url) or iter([b"x"]))
    try:
        for url in ("https://evil.example/x.tgz", "https://registry.npmjs.org.evil.example/x.tgz", "http://registry.npmjs.org/x.tgz"):
            with pytest.raises(RegistryError):
                fetch_verified(url, clean["integrity"], 1000)
    finally:
        registry_proxy.set_streamer(None)
    assert called == []


def test_default_streamer_is_refused_in_tests():
    with pytest.raises(RegistryError):
        fetch_verified(clean["version_doc"]["dist"]["tarball"], clean["integrity"], 1000)


def test_parse_npm_path():
    assert parse_npm_path("demo-clean") == ("packument", "demo-clean", "")
    assert parse_npm_path("@demo/scoped") == ("packument", "@demo/scoped", "")
    assert parse_npm_path("demo-clean/-/demo-clean-1.0.0.tgz") == ("tarball", "demo-clean", "1.0.0")
    assert parse_npm_path("@demo/scoped/-/scoped-1.0.0.tgz") == ("tarball", "@demo/scoped", "1.0.0")
    for bad in ("", "..", "demo/../x", "demo-clean/-/other-1.0.0.tgz", "demo-clean/-/demo-clean-1.0.tgz",
                "demo-clean/-/demo-clean-1.0.0.zip", "@demo//scoped", "-/v1/search", "demo-clean/-/../demo-clean-1.0.0.tgz",
                "@demo/scoped/-/@demo/scoped-1.0.0.tgz", "a/b/c"):
        with pytest.raises(ValueError):
            parse_npm_path(bad)


def test_path_traversal_is_refused(client, live, auth):
    log = registry_fakes.install([clean])
    for path in ("/registry/npm/%2e%2e/api/v1/health", "/registry/npm/demo-clean/-/%2e%2e%2fdemo-clean-1.0.0.tgz",
                 "/registry/npm/demo-clean/-/other-1.0.0.tgz", "/registry/npm/https:%2f%2fevil.example",
                 "/registry/npm/-/v1/search"):
        assert client.get(path, headers=auth).status_code in (400, 404), path
    assert log == [] and log.streamed == []


def test_rewrite_never_leaves_an_upstream_tarball():
    doc = {"name": "demo-clean", "versions": {"1.0.0": {"dist": {"tarball": "https://registry.npmjs.org/demo-clean/-/demo-clean-1.0.0.tgz", "integrity": "sha512-x"}},
                                              "weird/1": {"dist": {"tarball": "https://evil.example/x.tgz"}}}}
    out = registry_proxy.rewrite_packument(doc, "demo-clean", "http://gate")
    assert all(v["dist"]["tarball"].startswith("http://gate/registry/npm/demo-clean/-/") for v in out["versions"].values())


def test_npm_dist_refuses_a_tarball_outside_the_registry(live):
    pkg = registry_fakes.npm_package("demo-clean", "2.0.0")
    pkg["packument"]["versions"]["2.0.0"]["dist"]["tarball"] = "https://evil.example/x.tgz"
    registry_fakes.install([pkg])
    with pytest.raises(RegistryError):
        registry_proxy.npm_dist("demo-clean", "2.0.0")


def test_upstream_404_is_404(client, live, auth):
    registry_fakes.install([])
    assert client.get("/registry/npm/demo-missing", headers=auth).status_code == 404
    assert client.get("/registry/npm/demo-missing/-/demo-missing-1.0.0.tgz", headers=auth).status_code == 404


def test_no_token_is_401_and_nothing_is_fetched(client, live):
    log = registry_fakes.install([clean])
    for path in ("/registry/npm/demo-clean", "/registry/npm/demo-clean/-/demo-clean-1.0.0.tgz"):
        r = client.get(path)
        assert r.status_code == 401 and r.json() == {"error": registry_proxy.REFUSED}
        r = client.get(path, headers={"Authorization": "Bearer sgr1.acme.dev-mac.00"})
        assert r.status_code == 401
    assert client.post("/registry/npm/-/shipgate/burst", json={"packages": []}).status_code == 401
    assert log == [] and log.streamed == []


def test_preflight_opens_one_burst_with_the_whole_list(client, live, auth):
    registry_fakes.install(five)
    pairs = [{"name": p["version_doc"]["name"], "version": "1.0.0"} for p in five]
    r = client.post("/registry/npm/-/shipgate/burst", json={"packages": pairs}, headers=auth)
    assert r.status_code == 200
    body = r.json()
    gates = store.list_gates()
    assert len(gates) == 1 and len(gates[0].burst["members"]) == 5
    assert body == {"gate_id": gates[0].id, "session_id": gates[0].session_id, "held": 5, "blocked": [], "approved": 0}


def test_preflight_skips_approved_pairs(client, live, auth):
    registry_fakes.install([clean, young])
    registry_fakes.approve("acme", clean)
    pairs = [{"name": "demo-clean", "version": "1.0.0"}, {"name": "demo-young", "version": "1.0.0"}]
    body = client.post("/registry/npm/-/shipgate/burst", json={"packages": pairs}, headers=auth).json()
    assert body["approved"] == 1 and body["held"] == 1
    assert [m["name"] for m in store.list_gates()[0].burst["members"]] == ["demo-young"]


def test_preflight_all_approved_opens_nothing(client, live, auth):
    registry_fakes.install([clean])
    registry_fakes.approve("acme", clean)
    body = client.post("/registry/npm/-/shipgate/burst", json={"packages": [{"name": "demo-clean", "version": "1.0.0"}]}, headers=auth).json()
    assert body == {"gate_id": "", "session_id": "", "held": 0, "blocked": [], "approved": 1}
    assert store.list_gates() == []


def test_preflight_lists_blocked_pairs_and_keeps_them_out(client, live, auth):
    registry_fakes.install([clean, mal], osv={"demo-mal": [{"id": "MAL-2026-9", "summary": "bad"}]})
    pairs = [{"name": "demo-clean", "version": "1.0.0"}, {"name": "demo-mal", "version": "1.0.0"}, {"name": "demo-missing", "version": "1.0.0"}]
    body = client.post("/registry/npm/-/shipgate/burst", json={"packages": pairs}, headers=auth).json()
    assert body["held"] == 1 and body["approved"] == 0
    assert [(b["name"], b["version"]) for b in body["blocked"]] == [("demo-mal", "1.0.0"), ("demo-missing", "1.0.0")]
    assert "MAL-2026-9" in body["blocked"][0]["reason"]
    assert [m["name"] for m in store.list_gates()[0].burst["members"]] == ["demo-clean"]


def test_preflight_refuses_bad_bodies(client, live, auth):
    registry_fakes.install([clean])
    url = "/registry/npm/-/shipgate/burst"
    too_many = [{"name": "demo-clean", "version": "1.0.0"}] * 1001
    for body in ({}, {"packages": "x"}, {"packages": [{"name": "../x", "version": "1.0.0"}]},
                 {"packages": [{"name": "demo-clean", "version": "latest"}]}, {"packages": too_many}):
        assert client.post(url, json=body, headers=auth).status_code == 400
    assert store.list_gates() == []


def test_preflight_busy_is_503(client, live, auth, monkeypatch):
    monkeypatch.setenv("SHIPGATE_PROXY_DECIDE_MAX", "1")
    registry_fakes.install([clean])
    slots = registry_proxy._semaphore()
    assert slots.acquire(blocking=False)
    try:
        r = client.post("/registry/npm/-/shipgate/burst", json={"packages": [{"name": "demo-clean", "version": "1.0.0"}]}, headers=auth)
    finally:
        slots.release()
    assert r.status_code == 503 and r.json()["error"] == registry_proxy.BUSY


def test_registry_post_counts_against_the_registry_bucket():
    assert limits.bucket_for("POST", "/registry/npm/-/shipgate/burst") == "registry"


def test_token_never_reaches_the_log(client, live, auth, caplog):
    registry_fakes.install([clean, young])
    registry_fakes.approve("acme", clean)
    caplog.set_level(logging.DEBUG)
    client.get("/registry/npm/demo-clean", headers=auth)
    client.get("/registry/npm/demo-clean/-/demo-clean-1.0.0.tgz", headers=auth)
    client.get("/registry/npm/demo-young/-/demo-young-1.0.0.tgz", headers=auth)
    client.post("/registry/npm/-/shipgate/burst", json={"packages": [{"name": "demo-young", "version": "1.0.0"}]}, headers=auth)
    client.get("/registry/npm/demo-clean", headers={"Authorization": "Bearer " + TOKEN[:-1] + "0"})
    secret = TOKEN.rsplit(".", 1)[1]
    assert secret not in caplog.text
    assert all(secret not in str(e) for g in store.list_gates() for e in store.events_for(g.id))


# ---- review fixes: bounded packument reads (M1) and a thread-safe dist cache (M2) ----

def _hold_packument_slot(monkeypatch):
    monkeypatch.setenv("SHIPGATE_PROXY_PACKUMENTS_MAX", "1")
    monkeypatch.setenv("SHIPGATE_PROXY_PACKUMENT_WAIT_S", "0.05")
    slots = registry_proxy._packument_semaphore()
    assert slots.acquire(blocking=False)
    return slots


def test_packument_read_is_503_when_its_slots_are_full(client, live, auth, monkeypatch):
    log = registry_fakes.install([clean])
    slots = _hold_packument_slot(monkeypatch)
    try:
        r = client.get("/registry/npm/demo-clean", headers=auth)
        t = client.get("/registry/npm/demo-clean/-/demo-clean-1.0.0.tgz", headers=auth)
        p = client.post("/registry/npm/-/shipgate/burst", json={"packages": [{"name": "demo-clean", "version": "1.0.0"}]}, headers=auth)
    finally:
        slots.release()
    for resp in (r, t, p):
        assert resp.status_code == 503 and resp.json()["error"] == "gate busy; try again"
    assert log == [] and log.streamed == [] and store.list_gates() == []


def test_preflight_uses_the_dist_cache_for_names_it_has(client, live, auth, monkeypatch):
    log = registry_fakes.install([clean])
    assert client.get("/registry/npm/demo-clean", headers=auth).status_code == 200
    reads = log.count(f"{registry_fakes.REGISTRY}/demo-clean")
    # A cached name works even with every packument slot taken: the preflight does not read it again.
    slots = _hold_packument_slot(monkeypatch)
    try:
        body = client.post("/registry/npm/-/shipgate/burst", json={"packages": [{"name": "demo-clean", "version": "1.0.0"}]}, headers=auth).json()
    finally:
        slots.release()
    assert body["held"] == 1
    # decide's own read, then the investigator's registry_facts tool (its own read, bound to this package)
    assert log.count(f"{registry_fakes.REGISTRY}/demo-clean") == reads + 2


def test_npm_dist_survives_a_clear_right_after_its_read(live, monkeypatch):
    registry_fakes.install([clean])
    real = registry_proxy._remember

    def remember_then_cleared(name, doc):
        found = real(name, doc)
        registry_proxy._dist.clear()  # another thread filled the cache to its cap
        return found

    monkeypatch.setattr(registry_proxy, "_remember", remember_then_cleared)
    assert registry_proxy.npm_dist("demo-clean", "1.0.0") == (clean["version_doc"]["dist"]["tarball"], clean["integrity"])


def test_dist_cache_under_threads(live, monkeypatch):
    import threading

    monkeypatch.setattr(registry_proxy, "NAMES_MAX", 3)
    registry_fakes.install([clean])
    errors: list[BaseException] = []
    docs = [{"versions": {"1.0.0": {"dist": {"tarball": f"https://registry.npmjs.org/n{i}/-/n{i}-1.0.0.tgz", "integrity": "sha512-x"}}}} for i in range(50)]

    def churn():
        try:
            for i in range(300):
                registry_proxy._remember(f"n{i % 50}", docs[i % 50])
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    def ask():
        try:
            for _ in range(100):
                assert registry_proxy.npm_dist("demo-clean", "1.0.0")[1] == clean["integrity"]
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=churn) for _ in range(4)] + [threading.Thread(target=ask) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []


TGZ = "/registry/npm/demo-clean-{i}/-/demo-clean-{i}-1.0.0.tgz"


def _held_gate(client, auth, i=0):
    r = client.get(TGZ.format(i=i), headers=auth)
    assert r.status_code == 403 and r.json()["error"] == HELD
    return store.list_gates()[-1]


def _say(client, gate, text, sha=None):
    body = {"text": text, **({"artefact_sha256": sha} if sha else {})}
    return client.post(f"/api/v1/voice/{gate.session_id}/utterance", json=body).json()


def _go_and_ship(client, gate):
    _say(client, gate, "go", gate.announced_sha256)
    return client.post(f"/api/v1/gates/{gate.id}/tools/ship", headers={"X-Shipgate-Voice-Session": gate.session_id})


def test_spoken_go_after_reviewer_pass_serves_the_retry(client, live, auth):
    from tests.test_registry_live import NATURAL

    registry_fakes.install(five[:2])
    gate = _held_gate(client, auth)
    assert _say(client, gate, NATURAL)["reviewer"]["verdict"] == "pass"
    assert _go_and_ship(client, gate).status_code == 200
    assert store.get_gate(gate.id).status == "clear"
    r = client.get(TGZ.format(i=0), headers=auth)
    assert r.status_code == 200 and r.content == five[0]["tarball"]
    assert len(store.list_gates()) == 1  # served without a new call
    # Another version was never voiced: still held.
    assert client.get(TGZ.format(i=1), headers=auth).status_code == 403


def test_no_go_keeps_the_retry_held(client, live, auth):
    from tests.test_registry_live import NATURAL

    registry_fakes.install(five[:1])
    gate = _held_gate(client, auth)
    assert _say(client, gate, NATURAL)["reviewer"]["verdict"] == "pass"
    assert client.get(TGZ.format(i=0), headers=auth).status_code == 403


def test_go_without_reviewer_pass_keeps_the_retry_held(client, live, auth):
    registry_fakes.install(five[:1])
    gate = _held_gate(client, auth)
    assert _go_and_ship(client, gate).status_code != 200
    assert client.get(TGZ.format(i=0), headers=auth).status_code == 403


def test_shared_token_go_serves_the_shared_team_only(client, live, auth, monkeypatch):
    from shipgate import ledger
    from tests.test_registry_live import NATURAL

    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", "ci-secret-for-the-runners")
    shared = {"Authorization": f"Bearer {token_for('shared', 'dev-mac', 'ci-secret-for-the-runners')}"}
    registry_fakes.install(five[:1])
    gate = _held_gate(client, shared)
    assert gate.team == ""
    assert _say(client, gate, NATURAL)["reviewer"]["verdict"] == "pass"
    assert _go_and_ship(client, gate).status_code == 200
    r = client.get(TGZ.format(i=0), headers=shared)
    assert r.status_code == 200 and r.content == five[0]["tarball"]
    row = ledger.get(ledger.key("", "npm", "demo-clean-0", "1.0.0", five[0]["integrity"]))
    assert row["state"] == "approved" and row["team"] == ""
    # Another team's ledger has no row for it: still held.
    assert client.get(TGZ.format(i=0), headers=auth).status_code == 403


def test_go_whose_ledger_write_is_refused_says_so(client, live, auth):
    from tests.test_registry_live import NATURAL

    registry_fakes.install(five[:1])
    gate = _held_gate(client, auth)
    assert _say(client, gate, NATURAL)["reviewer"]["verdict"] == "pass"
    _say(client, gate, "go", gate.announced_sha256)
    live_gate = store.get_gate(gate.id)
    # The member set no longer matches the hash the person bound: approve must refuse the ledger write.
    live_gate.burst = {**live_gate.burst, "members": [{**live_gate.burst["members"][0], "version": "9.9.9"}]}
    r = client.post(f"/api/v1/gates/{gate.id}/tools/ship", headers={"X-Shipgate-Voice-Session": gate.session_id})
    assert r.json().get("ledger_refused") is True
    assert any(e.get("kind") == "burst.ledger_refused" for e in store.events_for(gate.id))
    assert client.get(TGZ.format(i=0), headers=auth).status_code == 403
