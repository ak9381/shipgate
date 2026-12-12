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


# The webhook: a trial key opens a gate only for the repo its id was made for, bound on run_url.
def _ci_body(run_url: str | None = "https://github.com/ak9381/chai-shop/actions/runs/42") -> bytes:
    """The body shape ci_release_gate.py builds for /api/v1/ci/webhook ("repo" is the service name)."""
    import base64
    import gzip
    import io
    import json
    import tarfile

    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        data = json.dumps({"name": "chai-shop", "version": "1.0.0"}).encode()
        info = tarfile.TarInfo("package/package.json")
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    body = {
        "event": "release",
        "repo": "chai-shop",
        "ref": "refs/heads/main",
        "commit_sha": "c1",
        "artefact_b64": base64.b64encode(gzip.compress(raw.getvalue(), mtime=0)).decode(),
        "t0_ci_trigger_ns": 1,
        "sandbox_expected": False,
        **({"run_url": run_url} if run_url else {}),
    }
    return json.dumps(body).encode()


def _post(client, raw: bytes, team: str, key: str):
    import hashlib
    import hmac

    sig = "sha256=" + hmac.new(key.encode(), raw, hashlib.sha256).hexdigest()
    return client.post(
        "/api/v1/ci/webhook",
        content=raw,
        headers={"content-type": "application/json", "x-shipgate-signature": sig, "x-shipgate-team": team},
    )


@pytest.fixture()
def live(on, monkeypatch):
    monkeypatch.delenv("SHIPGATE_TEAM_KEYS", raising=False)
    monkeypatch.delenv("SHIPGATE_CI_HMAC_SECRET", raising=False)


def test_trial_signed_webhook_opens_a_gate_with_that_team(client, live, caplog):
    import time

    tid = trial.new_team_id("ak9381/chai-shop", time.time())
    key = trial.key_for(tid)
    response = _post(client, _ci_body(), tid, key)
    assert response.status_code == 200, response.text
    assert response.json()["team"] == tid
    assert key not in response.text and key not in caplog.text


def test_trial_key_for_another_repo_is_refused(client, live):
    import time

    tid = trial.new_team_id("someone/else", time.time())
    response = _post(client, _ci_body(), tid, trial.key_for(tid))
    assert response.status_code == 401
    assert "another repo" in response.json()["detail"]


def test_trial_key_without_run_url_is_refused(client, live):
    import time

    tid = trial.new_team_id("ak9381/chai-shop", time.time())
    response = _post(client, _ci_body(run_url=None), tid, trial.key_for(tid))
    assert response.status_code == 401
    assert "another repo" in response.json()["detail"]


def test_expired_trial_team_is_refused(client, live, monkeypatch):
    import time

    start = time.time()
    tid = trial.new_team_id("ak9381/chai-shop", start)
    key = trial.key_for(tid)
    monkeypatch.setattr(trial.time, "time", lambda: start + trial.TRIAL_TTL_S + 1)
    response = _post(client, _ci_body(), tid, key)
    assert response.status_code == 401
    assert "unknown team" in response.json()["detail"]


def test_trial_team_refused_when_trials_off(client, live, monkeypatch):
    import time

    tid = trial.new_team_id("ak9381/chai-shop", time.time())
    key = trial.key_for(tid)
    monkeypatch.delenv("SHIPGATE_TRIAL")
    assert _post(client, _ci_body(), tid, key).status_code == 401


def test_webhook_signed_with_original_key_under_tampered_id_is_refused(client, live):
    import time

    tid = trial.new_team_id("ak9381/chai-shop", time.time())
    key = trial.key_for(tid)
    _, expiry, rest = tid.split("-", 2)
    tampered = f"trial-{int(expiry) + 86400}-{rest}"
    assert _post(client, _ci_body(), tampered, key).status_code == 401
