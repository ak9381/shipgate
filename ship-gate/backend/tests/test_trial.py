import re

import pytest

from shipgate import device_auth, trial

NOW = 1_800_000_000.0


@pytest.fixture()
def on(monkeypatch):
    monkeypatch.setenv("SHIPGATE_DEVICE_KEY", "k" * 48)
    monkeypatch.setenv("SHIPGATE_TRIAL", "1")
    monkeypatch.delenv("SHIPGATE_TRIAL_DENY", raising=False)


def test_key_is_empty_when_trials_off(monkeypatch):
    monkeypatch.setenv("SHIPGATE_DEVICE_KEY", "k" * 48)
    monkeypatch.delenv("SHIPGATE_TRIAL", raising=False)
    tid = trial.new_team_id("a/b", NOW)
    assert trial.enabled() is False
    assert trial.key_for(tid, NOW) == ""


def test_id_format(on):
    tid = trial.new_team_id("Ak9381/Chai-Shop", NOW)
    assert re.fullmatch(r"trial-\d{10}-[0-9a-f]{8}-[0-9a-f]{6}", tid)
    assert tid.split("-")[1] == str(int(NOW + trial.TRIAL_TTL_S))


def test_key_is_stable_for_the_same_id_and_differs_per_id(on):
    a = trial.new_team_id("a/b", NOW)
    b = trial.new_team_id("a/b", NOW)
    assert a != b
    assert re.fullmatch(r"[0-9a-f]{64}", trial.key_for(a, NOW))
    assert trial.key_for(a, NOW) == trial.key_for(a, NOW)
    assert trial.key_for(a, NOW) != trial.key_for(b, NOW)


def test_expired_id_has_no_key(on):
    tid = trial.new_team_id("a/b", NOW)
    exp = int(tid.split("-")[1])
    assert trial.key_for(tid, exp + 1) == ""
    assert trial.key_for(tid, exp - 1) != ""


def test_key_for_a_tampered_expiry_differs(on):
    tid = trial.new_team_id("a/b", NOW)
    _, exp, rest = tid.split("-", 2)
    forged = f"trial-{int(exp) + 100000}-{rest}"
    assert trial.key_for(forged, NOW) != trial.key_for(tid, NOW)


@pytest.mark.parametrize("bad", ["trial-", "trial-x-y-z", "other-1-2-3", ""])
def test_malformed_ids_have_no_key(on, bad):
    assert trial.key_for(bad, NOW) == ""


def test_short_device_key_has_no_key(on, monkeypatch):
    tid = trial.new_team_id("a/b", NOW)
    monkeypatch.setenv("SHIPGATE_DEVICE_KEY", "short")
    assert trial.key_for(tid, NOW) == ""


def test_denied_trial_id_has_no_key(on, monkeypatch):
    tid = trial.new_team_id("a/b", NOW)
    other = trial.new_team_id("a/b", NOW)
    monkeypatch.setenv("SHIPGATE_TRIAL_DENY", f" {tid} ,trial-0000000000-00000000-000000")
    assert trial.key_for(tid, NOW) == ""
    assert trial.key_for(other, NOW) != ""


def test_repo_binding_is_case_insensitive(on):
    tid = trial.new_team_id("Ak9381/Chai-Shop", NOW)
    assert trial.repo_matches(tid, "ak9381/chai-shop")
    assert not trial.repo_matches(tid, "ak9381/other")
    assert not trial.repo_matches("bad", "ak9381/chai-shop")


def test_key_is_domain_separated(on):
    tid = trial.new_team_id("a/b", NOW)
    k = trial.key_for(tid, NOW)
    assert k != device_auth.mint(tid, now=NOW).partition(".")[2]
    assert k != device_auth.proof(tid, int(NOW))


def test_trailing_newline_is_malformed(on, monkeypatch):
    tid = trial.new_team_id("a/b", NOW)
    assert trial.key_for(tid + "\n", NOW) == ""
    assert not trial.repo_matches(tid + "\n", "a/b")
    monkeypatch.setenv("SHIPGATE_TRIAL_DENY", tid)
    assert trial.key_for(tid + "\n", NOW) == ""


def test_expiry_boundary(on):
    tid = trial.new_team_id("a/b", NOW)
    exp = int(tid.split("-")[1])
    assert trial.key_for(tid, exp) != ""
    assert trial.key_for(tid, exp + 1) == ""


def test_repo_matches_is_false_when_trials_off(on, monkeypatch):
    tid = trial.new_team_id("a/b", NOW)
    monkeypatch.delenv("SHIPGATE_TRIAL")
    assert not trial.repo_matches(tid, "a/b")
