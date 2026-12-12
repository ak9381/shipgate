"""Install source, laptop name and the Laptops panel (Task 5).

The laptop name is a short plain label, never trusted for auth. Rows are created only by a signed heartbeat or a valid
registry token; an unsigned install only updates a row that exists. Anonymous callers never see a laptop name.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time

import pytest

from shipgate import device_auth, engine, trial
from shipgate.registry_proxy import token_for
from shipgate.store import clean_laptop, store
from tests import registry_fakes
from tests.registry_fakes import live  # noqa: F401 (fixture)

young = registry_fakes.npm_package("demo-young", "1.0.0", published_at="2026-12-11T00:00:00Z")
TARBALL = "/registry/npm/demo-young/-/demo-young-1.0.0.tgz"
DEMO_KEY = "demo-key-for-tests"


@pytest.fixture()
def auth(monkeypatch):
    monkeypatch.setenv("SHIPGATE_TEAM_KEYS", '{"acme": "acme-key"}')
    return {"Authorization": f"Bearer {token_for('acme', 'dev-mac', 'acme-key')}"}


@pytest.fixture(autouse=True)
def _owner_on_loopback(monkeypatch):
    # No demo key and no shared secret: the test client is loopback, so it is the owner and may post unsigned.
    monkeypatch.delenv("SHIPGATE_DEMO_KEY", raising=False)
    monkeypatch.delenv("SHIPGATE_CI_HMAC_SECRET", raising=False)


def _guard_install(client, laptop="dev-mac", name="demo-payments") -> dict:
    body = {"package_name": name, "version": "0.1.0", "published_at": "2020-01-01T00:00:00Z", "publisher": "demo",
            "scripts": {}, "dependencies": [], "requested_by": "install-guard", "laptop": laptop}
    response = client.post("/api/v1/install/check", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def _signed(team: str, key: str, body: dict) -> dict:
    raw = json.dumps(body).encode()
    sig = "sha256=" + hmac.new(key.encode(), raw, hashlib.sha256).hexdigest()
    return {"content": raw, "headers": {"content-type": "application/json", "x-shipgate-team": team, "x-shipgate-signature": sig}}


def _heartbeat(client, laptop="dev-mac", guard="on", team="", key=""):
    body = {"laptop": laptop, "guard": guard}
    if team:
        return client.post("/api/v1/laptops/heartbeat", **_signed(team, key, body))
    return client.post("/api/v1/laptops/heartbeat", json=body)


def test_install_source_names_each_door():
    assert engine.install_source("install-guard") == "laptop npm guard"
    assert engine.install_source("shipgate-cli") == "shipgate install"
    assert engine.install_source("registry-proxy") == "registry proxy"
    assert engine.install_source("api") == ""
    assert engine.install_source(None) == ""


def test_guard_install_records_its_source_and_laptop(client):
    gate = client.get(f"/api/v1/gates/{_guard_install(client)['gate_id']}").json()
    assert (gate["source"], gate["laptop"]) == ("laptop npm guard", "dev-mac")


def test_cli_install_source_is_shipgate_install(client, live):
    registry_fakes.install([young])
    body = {"ecosystem": "npm", "phase": "install", "package_name": "demo-young", "version": "1.0.0",
            "requested_by": "shipgate-cli", "laptop": "dev-mac"}
    report = client.post("/api/v1/preinstall", json=body).json()
    gate = client.get(f"/api/v1/gates/{report['gate_id']}").json()
    assert (gate["source"], gate["laptop"]) == ("shipgate install", "dev-mac")


def test_proxy_hold_source_is_registry_proxy(client, live, auth):
    registry_fakes.install([young])
    assert client.get(TARBALL, headers=auth).status_code == 403
    (gate,) = [g for g in store.list_gates() if g.burst]
    shown = client.get(f"/api/v1/gates/{gate.id}").json()
    assert (shown["source"], shown["laptop"]) == ("registry proxy", "dev-mac")


def test_bad_laptop_label_is_dropped(client):
    for bad in ("<img src=x>", "a" * 80, "-dash-first", "dev-mac\n", ""):
        gate = client.get(f"/api/v1/gates/{_guard_install(client, laptop=bad)['gate_id']}").json()
        assert gate["laptop"] == "", bad
    assert clean_laptop(None) == "" and clean_laptop(42) == "" and clean_laptop("dev-mac") == "dev-mac"
    assert _heartbeat(client, laptop="<img src=x>").status_code == 400
    assert _heartbeat(client, guard="maybe").status_code == 400
    assert client.get("/api/v1/laptops").json() == {"laptops": [], "scoped": True}


def test_heartbeat_creates_a_laptop_and_owner_sees_it(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_TEAM_KEYS", '{"acme": "acme-key"}')
    assert _heartbeat(client, guard="on", team="acme", key="acme-key").json() == {"ok": True}
    # A wrong signature is refused and creates nothing.
    assert _heartbeat(client, laptop="other-mac", team="acme", key="wrong").status_code == 401
    monkeypatch.setenv("SHIPGATE_DEMO_KEY", DEMO_KEY)
    body = client.get("/api/v1/laptops", headers={"x-shipgate-demo-key": DEMO_KEY}).json()
    assert body["scoped"] is True
    (row,) = body["laptops"]
    assert (row["team"], row["laptop"], row["guard"]) == ("acme", "dev-mac", "on")
    assert row["last_seen"]


def test_anonymous_view_lists_no_laptops_and_no_laptop_names(client, monkeypatch, live, auth):
    registry_fakes.install([young])
    assert _heartbeat(client, guard="on", team="acme", key="acme-key").status_code == 200
    gate_id = _guard_install(client)["gate_id"]
    assert client.get(TARBALL, headers=auth).status_code == 403
    monkeypatch.setenv("SHIPGATE_DEMO_KEY", DEMO_KEY)
    assert client.get("/api/v1/laptops").json() == {"laptops": [], "scoped": False}
    assert "dev-mac" not in client.get("/api/v1/gates").text
    assert "dev-mac" not in client.get(f"/api/v1/gates/{gate_id}").text
    for gate in store.list_gates():
        assert "dev-mac" not in client.get(f"/api/v1/gates/{gate.id}").text
    with client.websocket_connect(f"/ws/console/{gate_id}") as socket:
        assert "dev-mac" not in json.dumps(socket.receive_json())
    # The owner (demo key) sees them.
    owner = {"x-shipgate-demo-key": DEMO_KEY}
    assert client.get(f"/api/v1/gates/{gate_id}", headers=owner).json()["laptop"] == "dev-mac"
    assert client.get("/api/v1/laptops", headers=owner).json()["laptops"]


def test_trial_phone_sees_only_its_own_trial_laptops(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_DEVICE_KEY", "k" * 48)
    monkeypatch.setenv("SHIPGATE_TRIAL", "1")
    monkeypatch.setenv("SHIPGATE_DEMO_KEY", DEMO_KEY)
    mine = trial.new_team_id("ak9381/chai-shop", time.time())
    other = trial.new_team_id("someone/else", time.time())
    assert _heartbeat(client, laptop="judge-mac", team=mine, key=trial.key_for(mine)).status_code == 200
    assert _heartbeat(client, laptop="other-mac", team=other, key=trial.key_for(other)).status_code == 200
    store.note_laptop("", "owner-mac", guard="on", create=True)
    phone = {"x-shipgate-device": device_auth.mint("ak9381", days=1, scope=mine)}
    body = client.get("/api/v1/laptops", headers=phone).json()
    assert body["scoped"] is True
    assert [row["laptop"] for row in body["laptops"]] == ["judge-mac"]
    # The owner sees no trial rows, only the team's own laptops.
    owner = client.get("/api/v1/laptops", headers={"x-shipgate-device": device_auth.mint("ak9381", days=1)}).json()
    assert [row["laptop"] for row in owner["laptops"]] == ["owner-mac"]


def test_unsigned_install_updates_but_never_creates_a_laptop(client):
    _guard_install(client)
    assert client.get("/api/v1/laptops").json()["laptops"] == []
    assert _heartbeat(client, guard="off").status_code == 200
    gate_id = _guard_install(client)["gate_id"]
    (row,) = client.get("/api/v1/laptops").json()["laptops"]
    assert row["last_decision"]["gate_id"] == gate_id
    assert row["last_decision"]["package"] == "demo-payments@0.1.0"
    assert row["last_decision"]["decision"] in {"held", "blocked", "allowed"}
    # An unsigned install never sets guard state: only a signed heartbeat or a registry token does.
    assert row["guard"] == "off"


def test_proxy_token_creates_a_proxy_laptop_with_its_last_decision(client, live, auth):
    registry_fakes.install([young])
    assert client.get(TARBALL, headers=auth).status_code == 403
    (gate,) = [g for g in store.list_gates() if g.burst]
    (row,) = client.get("/api/v1/laptops").json()["laptops"]
    assert (row["team"], row["laptop"], row["guard"]) == ("acme", "dev-mac", "proxy")
    assert row["last_decision"]["package"] == "demo-young@1.0.0"
    assert row["last_decision"]["decision"] == "held"
    assert row["last_decision"]["gate_id"] == gate.id


def test_anonymous_guard_install_cannot_flip_an_owner_laptop_on(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_TEAM_KEYS", '{"acme": "acme-key"}')
    assert _heartbeat(client, guard="off", team="acme", key="acme-key").status_code == 200
    store.note_laptop("", "dev-mac", guard="off", create=True)
    _guard_install(client)
    assert {(r["team"], r["guard"]) for r in store.laptops_for(None)} == {("acme", "off"), ("", "off")}
    acme = next(r for r in store.laptops_for(None) if r["team"] == "acme")
    assert acme["last_decision"] == {}


def test_trial_signed_heartbeat_lands_only_in_that_trials_rows(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_DEVICE_KEY", "k" * 48)
    monkeypatch.setenv("SHIPGATE_TRIAL", "1")
    tid = trial.new_team_id("ak9381/chai-shop", time.time())
    assert _heartbeat(client, laptop="judge-mac", team=tid, key=trial.key_for(tid)).status_code == 200
    assert store.laptops_for(None) == []
    assert [(r["team"], r["laptop"]) for r in store.laptops_for({tid})] == [(tid, "judge-mac")]
    assert store.laptops_for({"trial-other"}) == []


def test_a_trial_filling_its_cap_never_evicts_owner_rows(client):
    from shipgate.store import TRIAL_LAPTOPS_MAX

    for i in range(5):
        store.note_laptop("", f"owner-{i}", guard="on", create=True)
        store.note_laptop("acme", f"acme-{i}", guard="proxy", create=True)
    for i in range(TRIAL_LAPTOPS_MAX + 20):
        store.note_laptop("trial-x", f"junk-{i}", guard="proxy", create=True)
    assert len(store.laptops_for(None)) == 10
    rows = store.laptops_for({"trial-x"})
    assert len(rows) == TRIAL_LAPTOPS_MAX
    assert f"junk-{TRIAL_LAPTOPS_MAX + 19}" in {r["laptop"] for r in rows}  # its own oldest row left, not anyone else's


def test_burst_gate_names_its_packages_not_the_laptop(client, live, auth):
    from shipgate import bursts

    registry_fakes.install([young])
    assert client.get(TARBALL, headers=auth).status_code == 403
    (gate,) = [g for g in store.list_gates() if g.burst]
    assert gate.package == "npm install of demo-young@1.0.0"
    assert gate.package_source["package"] == "npm install of demo-young@1.0.0"
    members = [{"name": f"demo-{i}", "version": "1.0.0"} for i in range(5)]
    assert bursts.label(members) == "npm install of demo-0@1.0.0, demo-1@1.0.0, demo-2@1.0.0 +2 more"


def test_laptop_table_holds_at_most_500_rows(client):
    for i in range(505):
        store.note_laptop("", f"mac-{i}", guard="on", create=True)
    rows = store.laptops_for(None)
    assert len(rows) == 500
    assert "mac-504" in {row["laptop"] for row in rows}


def test_laptops_survive_a_firestore_restart(client, monkeypatch):
    from shipgate import state_store
    from shipgate.store import Store

    fake = state_store.FakeFirestore()
    monkeypatch.setenv("SHIPGATE_STATE", "firestore")
    monkeypatch.setenv("SHIPGATE_STATE_PREFIX", "test")
    state_store.set_client_factory(lambda: fake)
    try:
        store.load_state()
        store.note_laptop("acme", "dev-mac", guard="proxy", create=True)
        assert store.persist.flush(timeout=5.0)
        assert "test_laptops" in fake.data
        fresh = Store()
        fresh.load_state()
        try:
            assert [(r["team"], r["laptop"], r["guard"]) for r in fresh.laptops_for(None)] == [("acme", "dev-mac", "proxy")]
        finally:
            fresh.persist.stop()
    finally:
        state_store.set_client_factory(None)


# ---------------------------------------------------------------- CLI: the laptop label and the heartbeat


@pytest.fixture()
def cli(monkeypatch, tmp_path):
    import importlib.util
    from pathlib import Path

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("SHIPGATE_API_URL", "https://gate.example.test")
    monkeypatch.setenv("SHIPGATE_TEAM_ID", "acme")
    monkeypatch.setenv("SHIPGATE_TEAM_KEY", "k" * 41)
    spec = importlib.util.spec_from_file_location("shipgate_cli_laptops", Path(__file__).resolve().parents[2] / "cli" / "shipgate.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "laptop_label", lambda: "dev-mac")
    monkeypatch.setattr(module.shutil, "which", lambda name: None)
    calls: list[tuple[str, dict, dict]] = []

    def call(method, url, raw=None, headers=None, timeout=20):
        calls.append((url, json.loads(raw) if raw else {}, dict(headers or {})))
        return 200, {"ok": True}

    monkeypatch.setattr(module, "call", call)
    module.calls = calls
    return module


def test_heartbeat_is_signed_and_names_the_laptop(cli):
    cli.send_heartbeat("https://gate.example.test", "on")
    ((url, body, headers),) = cli.calls
    assert url == "https://gate.example.test/api/v1/laptops/heartbeat"
    assert body == {"laptop": "dev-mac", "guard": "on"}
    assert headers["x-shipgate-team"] == "acme" and headers["x-shipgate-signature"].startswith("sha256=")


def test_heartbeat_is_silent_when_the_gate_is_down(cli, monkeypatch, capsys):
    def down(*_a, **_k):
        raise OSError("down")

    monkeypatch.setattr(cli, "call", down)
    cli.send_heartbeat("https://gate.example.test", "on")
    cli.send_heartbeat("", "on")  # no gate address: nothing is sent
    assert capsys.readouterr().out == ""


def test_registry_on_and_status_send_a_proxy_heartbeat(cli):
    assert cli.main(["registry", "on", "--yes"]) == 0
    assert cli.main(["registry", "status"]) == 0
    beats = [body for url, body, _h in cli.calls if url.endswith("/api/v1/laptops/heartbeat")]
    assert beats == [{"laptop": "dev-mac", "guard": "proxy"}] * 2


def test_guard_status_sends_its_state(cli):
    assert cli.main(["guard", "status"]) == 0
    beats = [body for url, body, _h in cli.calls if url.endswith("/api/v1/laptops/heartbeat")]
    assert beats == [{"laptop": "dev-mac", "guard": "off"}]


def test_cli_install_body_carries_the_laptop(cli, monkeypatch):
    monkeypatch.setattr(cli, "_warm_in_background", lambda api: None)
    monkeypatch.setattr(cli, "_healthy", lambda api: True)
    monkeypatch.setattr(cli, "recheck_installs", lambda *a: cli.OK)
    monkeypatch.setattr(cli, "dry_run_packages", lambda *a: ([], ""))
    cli.main(["install", "demo-young@1.0.0"])
    (body,) = [body for url, body, _h in cli.calls if url.endswith("/api/v1/preinstall")]
    assert (body["requested_by"], body["laptop"]) == ("shipgate-cli", "dev-mac")
