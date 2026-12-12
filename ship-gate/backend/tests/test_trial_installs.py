"""Decision 10: a trial key (or any team key) may sign /api/v1/preinstall and /api/v1/install/check.

A valid signature scopes the install gate to that team, so the judge's own trial phone answers it and their own
Installs view lists it. A bad signature is 401. Unsigned stays allowed with team "" as before. Offline fakes only.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time

import pytest

from shipgate import device_auth, registry_live, trial
from shipgate.store import store
from tests.test_dev_install import BARE
from tests.test_gate import benign
from tests.test_registry_live import READ_AT, _fake


@pytest.fixture()
def live(monkeypatch):
    monkeypatch.setenv("SHIPGATE_REGISTRY", "live")
    monkeypatch.setattr(registry_live, "now", lambda: READ_AT)
    registry_live.set_fetcher(_fake([]))
    yield
    registry_live.set_fetcher(None)


@pytest.fixture()
def on(monkeypatch):
    monkeypatch.setenv("SHIPGATE_DEVICE_KEY", "k" * 48)
    monkeypatch.setenv("SHIPGATE_TRIAL", "1")
    monkeypatch.delenv("SHIPGATE_TRIAL_DENY", raising=False)
    monkeypatch.delenv("SHIPGATE_TEAM_KEYS", raising=False)
    monkeypatch.delenv("SHIPGATE_CI_HMAC_SECRET", raising=False)


@pytest.fixture()
def trial_team(on) -> tuple[str, str]:
    tid = trial.new_team_id("ak9381/chai-shop", time.time())
    return tid, trial.key_for(tid)


@pytest.fixture()
def other_trial(on) -> tuple[str, str]:
    tid = trial.new_team_id("someone/else", time.time())
    return tid, trial.key_for(tid)


def _signed(client, path: str, body: dict, team: str, key: str):
    raw = json.dumps(body).encode()
    sig = "sha256=" + hmac.new(key.encode(), raw, hashlib.sha256).hexdigest()
    headers = {"content-type": "application/json", "x-shipgate-signature": sig, "x-shipgate-team": team}
    return client.post(path, content=raw, headers=headers)


def _ids(client, headers: dict | None = None) -> set[str]:
    return {gate["id"] for gate in client.get("/api/v1/gates", headers=headers or {}).json()["gates"]}


def test_trial_signed_preinstall_sets_the_gate_team(client, live, trial_team):
    tid, key = trial_team
    response = _signed(client, "/api/v1/preinstall", BARE, tid, key)
    assert response.status_code == 200, response.text
    assert store.get_gate(response.json()["gate_id"]).team == tid


def test_trial_signed_install_check_sets_the_gate_team(client, trial_team):
    tid, key = trial_team
    response = _signed(client, "/api/v1/install/check", benign(), tid, key)
    assert response.status_code == 200, response.text
    assert store.get_gate(response.json()["gate_id"]).team == tid


@pytest.mark.parametrize("path", ["/api/v1/preinstall", "/api/v1/install/check"])
def test_bad_trial_signature_is_401(client, trial_team, other_trial, path):
    tid, _ = trial_team
    before = len(store.list_gates())
    response = _signed(client, path, benign(), tid, other_trial[1])
    assert response.status_code == 401
    assert response.json()["detail"] == "fail closed: bad signature for this team"
    assert len(store.list_gates()) == before  # no gate opened


def test_trial_signed_install_gate_is_hidden_from_other_trials(client, live, trial_team, other_trial):
    tid, key = trial_team
    gate_id = _signed(client, "/api/v1/preinstall", BARE, tid, key).json()["gate_id"]
    mine = device_auth.mint("ak9381", days=1, scope=tid)
    theirs = device_auth.mint("someone", days=1, scope=other_trial[0])
    assert gate_id in _ids(client, {"x-shipgate-device": mine})
    assert gate_id not in _ids(client, {"x-shipgate-device": theirs})
    assert gate_id not in _ids(client)


def test_unsigned_install_still_works_with_no_team(client, live):
    response = client.post("/api/v1/preinstall", json=BARE)
    assert response.status_code == 200, response.text
    assert store.get_gate(response.json()["gate_id"]).team == ""
    checked = client.post("/api/v1/install/check", json=benign())
    assert checked.status_code == 200, checked.text
    assert store.get_gate(checked.json()["gate_id"]).team == ""


def test_trial_phone_can_answer_its_own_install_gate(client, live, trial_team, other_trial, monkeypatch):
    monkeypatch.setenv("SHIPGATE_DEVICE_AUTH", "1")
    tid, key = trial_team
    gate_id = _signed(client, "/api/v1/preinstall", BARE, tid, key).json()["gate_id"]
    sid = store.get_gate(gate_id).session_id
    say = {"text": "why: hotfix", "artefact_sha256": "x"}
    theirs = device_auth.mint("someone", days=1, scope=other_trial[0])
    refused = client.post(f"/api/v1/voice/{sid}/utterance", json=say, headers={"x-shipgate-device": theirs})
    assert refused.status_code in (401, 403), refused.text
    mine = device_auth.mint("ak9381", days=1, scope=tid)
    response = client.post(f"/api/v1/voice/{sid}/utterance", json=say, headers={"x-shipgate-device": mine})
    assert response.status_code == 200, response.text
    assert store.get_session(sid).principal == "ak9381"


@pytest.mark.parametrize("path", ["/api/v1/preinstall", "/api/v1/install/check"])
def test_trial_install_gate_is_never_stored_or_published_without_its_team(client, live, trial_team, monkeypatch, path):
    """No gap where an anonymous list could see the judge's gate: the team is on the gate before any save or publish."""
    tid, key = trial_team
    seen: list[str] = []
    add, publish = store.add_gate, store.publish

    def added(gate):
        seen.append(gate.team)
        add(gate)

    def published(channel, key_, message):
        gate = store.get_gate(str(message.get("gate_id") or (message.get("gate") or {}).get("id") or ""))
        if gate is not None:
            seen.append(gate.team)
        publish(channel, key_, message)

    monkeypatch.setattr(store, "add_gate", added)
    monkeypatch.setattr(store, "publish", published)
    body = BARE if path.endswith("preinstall") else benign()
    response = _signed(client, path, body, tid, key)
    assert response.status_code == 200, response.text
    assert seen and set(seen) == {tid}


def test_allow_once_grant_is_scoped_to_the_team_that_granted_it(client, trial_team, other_trial):
    """A's allow once is not usable by trial B or by an unsigned caller; A's own retry consumes it."""
    tid, key = trial_team
    first = _signed(client, "/api/v1/install/check", benign(), tid, key).json()
    store.grant_one_shot(first["artefact_sha256"], first["gate_id"], tid)
    other = _signed(client, "/api/v1/install/check", benign(), other_trial[0], other_trial[1]).json()
    assert other["status"] != "allowed_once"
    unsigned = client.post("/api/v1/install/check", json=benign()).json()
    assert unsigned["status"] != "allowed_once"
    again = _signed(client, "/api/v1/install/check", benign(), tid, key).json()
    assert again["artefact_sha256"] == first["artefact_sha256"]
    assert again["status"] == "allowed_once"


def test_trial_ci_gate_is_never_stored_or_published_without_its_team(client, trial_team, monkeypatch):
    """Same rule for a judge's trial release through the signed CI webhook."""
    from tests.test_trial import _ci_body

    tid, key = trial_team  # bound to ak9381/chai-shop, the repo in _ci_body's run URL
    seen: list[str] = []
    add, publish = store.add_gate, store.publish

    def added(gate):
        seen.append(gate.team)
        add(gate)

    def published(channel, key_, message):
        gate = store.get_gate(str(message.get("gate_id") or (message.get("gate") or {}).get("id") or ""))
        if gate is not None:
            seen.append(gate.team)
        publish(channel, key_, message)

    monkeypatch.setattr(store, "add_gate", added)
    monkeypatch.setattr(store, "publish", published)
    raw = _ci_body()
    sig = "sha256=" + hmac.new(key.encode(), raw, hashlib.sha256).hexdigest()
    response = client.post("/api/v1/ci/webhook", content=raw,
                           headers={"content-type": "application/json", "x-shipgate-signature": sig, "x-shipgate-team": tid})
    assert response.status_code == 200, response.text
    assert seen and set(seen) == {tid}
