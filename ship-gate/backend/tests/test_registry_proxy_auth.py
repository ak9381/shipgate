"""Registry proxy foundation: the laptop token, the approvals ledger and the registry rate bucket."""

import base64
import time

import pytest

from shipgate import limits, main, registry_live, registry_proxy, state_store, trial
from shipgate.store import Store, store

KEYS = '{"acme": "acme-team-key-that-is-long-enough"}'


@pytest.fixture()
def acme(monkeypatch):
    monkeypatch.setenv("SHIPGATE_TEAM_KEYS", KEYS)
    monkeypatch.delenv("SHIPGATE_REGISTRY_DENY", raising=False)


def _refused(headers):
    with pytest.raises(registry_proxy.Unauthorized) as caught:
        registry_proxy.caller(headers, main._team_key)
    return str(caught.value)


def test_bearer_token_names_team_and_laptop(acme):
    token = registry_proxy.token_for("acme", "dev-mac", main._team_key("acme"))
    assert token.startswith("sgr1.acme.dev-mac.")
    assert registry_proxy.caller({"authorization": f"Bearer {token}"}, main._team_key) == ("acme", "dev-mac")


def test_basic_auth_password_is_the_token(acme):
    token = registry_proxy.token_for("acme", "dev-mac", main._team_key("acme"))
    basic = base64.b64encode(f"laptop:{token}".encode()).decode()
    assert registry_proxy.caller({"Authorization": f"Basic {basic}"}, main._team_key) == ("acme", "dev-mac")


def test_missing_or_bad_token_is_refused_without_echo(acme):
    token = registry_proxy.token_for("acme", "dev-mac", main._team_key("acme"))
    wrong = token[:-4] + ("0000" if not token.endswith("0000") else "1111")
    sent_hex = wrong.rsplit(".", 1)[1]
    for headers in (
        {},
        {"authorization": f"Bearer {wrong}"},
        {"authorization": "Bearer junk"},
        {"authorization": "Basic !!!not-base64"},
        {"authorization": f"Bearer {token.replace('dev-mac', 'other-mac')}"},
        {"authorization": f"Bearer {token.replace('acme', 'nobody')}"},
        {"authorization": f"Bearer {token.replace('dev-mac', 'bad_laptop')}"},
    ):
        message = _refused(headers)
        assert message == "fail closed: registry token missing or not valid"
        assert "sgr1" not in message and sent_hex not in message


def test_expired_trial_token_is_refused(monkeypatch):
    monkeypatch.setenv("SHIPGATE_DEVICE_KEY", "k" * 48)
    monkeypatch.setenv("SHIPGATE_TRIAL", "1")
    monkeypatch.delenv("SHIPGATE_TRIAL_DENY", raising=False)
    now = time.time()
    team = trial.new_team_id("acme/shop", now)
    token = registry_proxy.token_for(team, "dev-mac", main._team_key(team))
    assert registry_proxy.caller({"authorization": f"Bearer {token}"}, main._team_key) == (team, "dev-mac")
    monkeypatch.setattr(trial.time, "time", lambda: now + trial.TRIAL_TTL_S + 10)
    _refused({"authorization": f"Bearer {token}"})


def test_shared_team_uses_the_ci_secret_and_gate_team_is_empty(monkeypatch):
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", "ci-secret-for-the-runners")
    monkeypatch.delenv("SHIPGATE_REGISTRY_DENY", raising=False)
    token = registry_proxy.token_for("shared", "ci-runner", "ci-secret-for-the-runners")
    assert registry_proxy.caller({"authorization": f"Bearer {token}"}, main._team_key) == ("", "ci-runner")
    monkeypatch.delenv("SHIPGATE_CI_HMAC_SECRET")
    _refused({"authorization": f"Bearer {token}"})


def test_revoked_laptop_token_is_refused(acme, monkeypatch):
    token = registry_proxy.token_for("acme", "dev-mac", main._team_key("acme"))
    other = registry_proxy.token_for("acme", "build-box", main._team_key("acme"))
    monkeypatch.setenv("SHIPGATE_REGISTRY_DENY", " acme.dev-mac ,acme.old-mac")
    _refused({"authorization": f"Bearer {token}"})
    assert registry_proxy.caller({"authorization": f"Bearer {other}"}, main._team_key) == ("acme", "build-box")


def test_ledger_key_is_sha256_of_the_five_parts():
    import hashlib

    from shipgate import ledger

    k = ledger.key("acme", "npm", "left-pad", "1.3.0", "sha512-abc")
    assert k == hashlib.sha256(b"acme|npm|left-pad|1.3.0|sha512-abc").hexdigest()
    assert k != ledger.key("", "npm", "left-pad", "1.3.0", "sha512-abc")


def test_ledger_refuses_a_held_state():
    from shipgate import ledger

    store.reset()
    k = ledger.key("acme", "npm", "left-pad", "1.3.0", "sha512-abc")
    for state in ("held", "", None, "allowed"):
        with pytest.raises(ValueError):
            ledger.put(k, {"state": state})
    assert ledger.get(k) is None


def _row(**changes):
    row = {"team": "acme", "ecosystem": "npm", "name": "left-pad", "version": "1.3.0", "file_hash": "sha512-a",
           "state": "approved", "gate_id": "g1", "who": "akash", "reason": "needed", "at": "2026-12-12T00:00:00Z",
           "releases": []}
    return row | changes


def test_ledger_refuses_an_approved_row_without_gate_who_or_hash():
    from shipgate import ledger

    store.reset()
    for field in ("gate_id", "who", "file_hash"):
        row = _row(**{field: ""})
        with pytest.raises(ValueError):
            ledger.put(ledger.key("acme", "npm", "left-pad", "1.3.0", row["file_hash"]), row)
    assert store.approvals_for("acme", "npm", "left-pad", "1.3.0") == []


def test_ledger_refuses_a_row_that_does_not_rebuild_its_key():
    from shipgate import ledger

    store.reset()
    k = ledger.key("acme", "npm", "left-pad", "1.3.0", "sha512-a")
    for field, value in (("team", "beta"), ("ecosystem", "pypi"), ("name", "right-pad"), ("version", "1.3.1"),
                         ("file_hash", "sha512-b")):
        with pytest.raises(ValueError):
            ledger.put(k, _row(**{field: value}))
    with pytest.raises(ValueError):
        ledger.put(k, _row(state="blocked", team="beta"))
    assert ledger.get(k) is None
    ledger.put(k, _row())
    assert ledger.get(k)["state"] == "approved"
    store.reset()


def test_ledger_by_version_lists_rows_for_that_team_only():
    from shipgate import ledger

    store.reset()
    row = {"team": "acme", "ecosystem": "npm", "name": "left-pad", "version": "1.3.0", "file_hash": "sha512-a",
           "state": "approved", "gate_id": "g1", "who": "akash", "reason": "needed", "at": "2026-12-12T00:00:00Z",
           "releases": []}
    ledger.put(ledger.key("acme", "npm", "left-pad", "1.3.0", "sha512-a"), row)
    ledger.put(ledger.key("other", "npm", "left-pad", "1.3.0", "sha512-a"), row | {"team": "other"})
    rows = ledger.by_version("acme", "npm", "left-pad", "1.3.0")
    assert [r["team"] for r in rows] == ["acme"]
    rows[0]["state"] = "blocked"  # a copy: editing it does not change the ledger
    assert ledger.by_version("acme", "npm", "left-pad", "1.3.0")[0]["state"] == "approved"
    store.reset()


def test_ledger_rows_persist_through_firestore(monkeypatch):
    from shipgate import ledger

    fake = state_store.FakeFirestore()
    monkeypatch.setenv("SHIPGATE_STATE", "firestore")
    monkeypatch.setenv("SHIPGATE_STATE_PREFIX", "test")
    state_store.set_client_factory(lambda: fake)
    store.reset()
    try:
        store.load_state()
        k = ledger.key("acme", "npm", "left-pad", "1.3.0", "sha512-abc")
        ledger.put(k, {"team": "acme", "ecosystem": "npm", "name": "left-pad", "version": "1.3.0",
                       "file_hash": "sha512-abc", "state": "approved", "gate_id": "g1", "who": "akash", "releases": []})
        assert store.persist.flush(timeout=5.0)
        assert "test_approvals" in fake.data
        reloaded = Store()
        reloaded.load_state()
        try:
            assert reloaded.get_approval(k)["state"] == "approved"
            assert reloaded.approvals_for("acme", "npm", "left-pad", "1.3.0")[0]["gate_id"] == "g1"
        finally:
            reloaded.persist.stop()
    finally:
        store.reset()
        state_store.set_client_factory(None)


def test_real_registry_fetch_is_refused_in_tests():
    with pytest.raises(registry_live.RegistryError):
        registry_live.http_fetch(registry_live.REGISTRY + "/left-pad", 1000)


def test_registry_get_requests_have_their_own_bucket(monkeypatch):
    assert limits.bucket_for("GET", "/registry/npm/left-pad") == "registry"
    assert limits.bucket_for("HEAD", "/registry/npm/left-pad") == "registry"
    assert limits.bucket_for("GET", "/api/v1/gates") is None
    monkeypatch.delenv("SHIPGATE_RL_REGISTRY_PER_MIN", raising=False)
    monkeypatch.delenv("SHIPGATE_RL_REGISTRY_PER_DAY", raising=False)
    rule = limits.rules()["registry"]
    assert (rule.per_window, rule.window_s, rule.per_day) == (600, 60.0, 20000)
