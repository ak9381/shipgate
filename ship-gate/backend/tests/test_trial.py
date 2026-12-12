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


# Gate-scoped signed routes: a trial key acts only on the gate its own team opened.
def _signed(client, path: str, body: dict, team: str | None, key: str):
    import hashlib
    import hmac
    import json

    raw = json.dumps(body).encode()
    headers = {"content-type": "application/json", "x-shipgate-signature": "sha256=" + hmac.new(key.encode(), raw, hashlib.sha256).hexdigest()}
    if team:
        headers["x-shipgate-team"] = team
    return client.post(path, content=raw, headers=headers)


def _trial_gate(client) -> tuple[str, str, str]:
    """Team A (ak9381/chai-shop) opens a gate. Returns (gate id, team A, key A)."""
    import time

    tid = trial.new_team_id("ak9381/chai-shop", time.time())
    key = trial.key_for(tid)
    response = _post(client, _ci_body(), tid, key)
    assert response.status_code == 200, response.text
    return response.json()["id"], tid, key


def _other_team() -> tuple[str, str]:
    import time

    tid = trial.new_team_id("someone/else", time.time())
    return tid, trial.key_for(tid)


def _route_bodies(gate_id: str) -> dict[str, dict]:
    from tests.test_sandbox import clean_report

    return {
        f"/api/v1/gates/{gate_id}/sandbox-events": {"run_id": "sbx_x", "events": [{"seq": 1, "type": "stage.start", "stage": "install", "text": "install"}]},
        f"/api/v1/gates/{gate_id}/sandbox-report": clean_report("sbx_x"),
        f"/api/v1/gates/{gate_id}/rollout/health": {"error_rate": 0.9, "baseline_error_rate": 0.0},
        f"/api/v1/gates/{gate_id}/fleet/report": {"target": "edge-01", "digest": "x"},
    }


@pytest.mark.parametrize("route", ["sandbox-events", "sandbox-report", "rollout/health", "fleet/report"])
def test_another_trial_team_is_refused_on_a_gate_it_did_not_open(client, live, route):
    from shipgate.store import store

    gate_id, _, _ = _trial_gate(client)
    before = len(store.events_for(gate_id))
    path = f"/api/v1/gates/{gate_id}/{route}"
    other, other_key = _other_team()
    response = _signed(client, path, _route_bodies(gate_id)[path], other, other_key)
    assert response.status_code == 401
    assert response.json()["detail"] == "fail closed: this key is for another gate"
    assert len(store.events_for(gate_id)) == before


def test_another_trial_team_cannot_move_a_rollout(client, live):
    from shipgate.store import store

    gate_id, _, _ = _trial_gate(client)
    gate = store.get_gate(gate_id)
    status, rollout, events = gate.status, repr(getattr(gate, "rollout", None)), len(store.events_for(gate_id))
    other, other_key = _other_team()
    response = _signed(client, f"/api/v1/gates/{gate_id}/rollout/health", {"error_rate": 0.9, "baseline_error_rate": 0.0}, other, other_key)
    assert response.status_code == 401
    gate = store.get_gate(gate_id)
    assert (gate.status, repr(getattr(gate, "rollout", None)), len(store.events_for(gate_id))) == (status, rollout, events)


def test_own_trial_team_sandbox_report_still_passes(client, live):
    gate_id, tid, key = _trial_gate(client)
    path = f"/api/v1/gates/{gate_id}/sandbox-report"
    response = _signed(client, path, _route_bodies(gate_id)[path], tid, key)
    assert response.status_code == 200, response.text


def test_trial_key_on_unknown_gate_keeps_the_404(client, live):
    other, other_key = _other_team()
    response = _signed(client, "/api/v1/gates/g_nope/rollout/health", {"error_rate": 0.1, "baseline_error_rate": 0.0}, other, other_key)
    assert response.status_code == 404


def test_legacy_shared_secret_still_signs_gate_routes(client, live, monkeypatch):
    gate_id, _, _ = _trial_gate(client)
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", "legacy-secret")
    path = f"/api/v1/gates/{gate_id}/sandbox-report"
    assert _signed(client, path, _route_bodies(gate_id)[path], None, "legacy-secret").status_code == 200


def test_ci_ping_trial_key_only_for_its_own_repo(client, live):
    import time

    tid = trial.new_team_id("ak9381/chai-shop", time.time())
    key = trial.key_for(tid)
    other = _signed(client, "/api/v1/setup/ci-ping", {"repo": "someone/else"}, tid, key)
    assert other.status_code == 401
    assert _signed(client, "/api/v1/setup/ci-ping", {"repo": "ak9381/chai-shop"}, tid, key).status_code == 200


# Scoped phone tokens: a phone paired through a trial answers only that trial team's gates.
def _claims(token: str) -> dict:
    import json

    return json.loads(device_auth._unb64(token.partition(".")[0]))


@pytest.fixture()
def paired(live, monkeypatch):
    monkeypatch.setenv("SHIPGATE_DEVICE_AUTH", "1")
    device_auth.reset_codes()
    yield
    device_auth.reset_codes()


def _scoped(scope: str) -> str:
    return device_auth.mint("ak9381", days=1, scope=scope)


def _answer(client, sid: str, token: str):
    return client.post(f"/api/v1/voice/{sid}/utterance", json={"text": "why: hotfix", "artefact_sha256": "x"}, headers={"x-shipgate-device": token})


def test_old_tokens_still_verify_without_scope(on):
    token = device_auth.mint("ak9381", now=NOW)
    assert "s" not in _claims(token)
    result = device_auth.verify(token, now=NOW)
    assert result["ok"] and result["principal"] == "ak9381" and result.get("scope", "") == ""


def test_trial_code_mints_a_scoped_one_day_token(on):
    device_auth.reset_codes()
    tid = trial.new_team_id("ak9381/chai-shop", NOW)
    issued = device_auth.issue_code_for("@AK9381", tid, exp_cap=NOW + 3600, now=NOW)
    assert issued["ok"] and issued["principal"] == "ak9381"
    redeemed = device_auth.redeem_code(issued["code"], now=NOW)
    assert redeemed["ok"] and redeemed["scope"] == tid
    claims = _claims(redeemed["token"])
    assert claims["s"] == tid and claims["exp"] == int(NOW + 3600)
    assert device_auth.verify(redeemed["token"], now=NOW)["scope"] == tid
    later = device_auth.issue_code_for("ak9381", tid, exp_cap=NOW + 10 * 86400, now=NOW)
    assert _claims(device_auth.redeem_code(later["code"], now=NOW)["token"])["exp"] == int(NOW + 86400)
    owner = device_auth.issue_code("ak9381", int(NOW), device_auth.proof("ak9381", int(NOW)), now=NOW)
    assert device_auth.redeem_code(owner["code"], now=NOW)["scope"] == ""


def test_pair_route_returns_the_scope(client, paired):
    import time

    tid = trial.new_team_id("ak9381/chai-shop", time.time())
    code = device_auth.issue_code_for("ak9381", tid, exp_cap=time.time() + 3600)["code"]
    response = client.post("/api/v1/devices/pair", json={"code": code})
    assert response.status_code == 200 and response.json()["scope"] == tid


def test_scoped_token_answers_its_own_trial_gate(client, paired):
    from shipgate.store import store

    gate_id, tid, _ = _trial_gate(client)
    sid = store.get_gate(gate_id).session_id
    response = _answer(client, sid, _scoped(tid))
    assert response.status_code == 200, response.text
    assert store.get_session(sid).principal == "ak9381"


def test_scoped_token_is_refused_on_a_non_trial_ci_gate(client, paired, monkeypatch):
    from shipgate.store import store

    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", "legacy-secret")
    import hashlib
    import hmac

    raw = _ci_body()
    sig = "sha256=" + hmac.new(b"legacy-secret", raw, hashlib.sha256).hexdigest()
    opened = client.post("/api/v1/ci/webhook", content=raw, headers={"content-type": "application/json", "x-shipgate-signature": sig})
    assert opened.status_code == 200, opened.text
    gate_id, sid = opened.json()["id"], opened.json()["session_id"]
    status, events = store.get_gate(gate_id).status, len(store.events_for(gate_id))
    response = _answer(client, sid, _scoped(trial.new_team_id("ak9381/chai-shop", __import__("time").time())))
    assert response.status_code == 401
    assert "trial repo only" in response.json()["reason"]
    assert store.get_gate(gate_id).status == status and len(store.events_for(gate_id)) == events
    assert not store.get_session(sid).principal


def test_scoped_token_is_refused_on_another_trial_team(client, paired):
    from shipgate.store import store

    gate_id, _, _ = _trial_gate(client)
    sid = store.get_gate(gate_id).session_id
    other, _ = _other_team()
    response = _answer(client, sid, _scoped(other))
    assert response.status_code == 401 and "trial repo only" in response.json()["reason"]
    assert not store.get_session(sid).principal


def test_scoped_token_on_unknown_session_is_refused(client, paired):
    other, _ = _other_team()
    response = _answer(client, "no-such-session", _scoped(other))
    assert response.status_code == 401 and "trial repo only" in response.json()["reason"]


def test_scoped_token_on_a_demo_gate_sets_no_principal(client, paired):
    from shipgate.store import store

    opened = client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()
    sid = opened["gate"]["session_id"]
    response = _answer(client, sid, _scoped(_other_team()[0]))
    assert response.status_code == 200, response.text
    assert not store.get_session(sid).principal


def test_scoped_token_cannot_widen_another_gate(client, paired):
    from shipgate.store import store

    gate_id, tid, _ = _trial_gate(client)
    other_gate, _, _ = _trial_gate(client)
    sid = store.get_gate(gate_id).session_id
    response = client.post(f"/api/v1/gates/{other_gate}/tools/widen", json={}, headers={"x-shipgate-device": _scoped(tid), "x-shipgate-voice-session": sid})
    assert response.status_code == 401 and "trial repo only" in response.json()["reason"]


def test_live_socket_refuses_a_scoped_token_on_a_non_trial_gate(client, paired):
    from shipgate import live_relay

    live_relay.reset_live_state()
    opened = client.post("/api/v1/ci/webhook", json={"repo": "demo-payments", "files": {"README.md": "x"}})
    assert opened.status_code == 200, opened.text
    sid = opened.json()["session_id"]
    token = _scoped(_other_team()[0])
    for path in (f"/ws/live/{sid}", f"/ws/voice/{sid}"):
        with client.websocket_connect(path, subprotocols=["shipgate", "sgt." + token]) as ws:
            message = ws.receive_json()
        assert message["type"] == "error" and message["code"] == "unpaired", message
    assert not __import__("shipgate.store", fromlist=["store"]).store.get_session(sid).principal


def test_trial_token_hello_does_not_mark_the_owner_online(client, paired):
    from shipgate import setup_checks

    response = client.post("/api/v1/setup/phone-hello", headers={"x-shipgate-device": _scoped(_other_team()[0])})
    assert response.json()["ok"] is False
    assert setup_checks.phone_status("ak9381")["state"] != "ok"


def _demo_marks(client, gate_id: str) -> list[dict]:
    events = client.get(f"/api/v1/gates/{gate_id}").json()["audit_events"]
    return [e["payload"] for e in events if e["kind"] == "voice.unpaired_demo"]


def test_scoped_token_demo_answer_is_audited_as_unpaired(client, paired):
    opened = client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()
    response = _answer(client, opened["gate"]["session_id"], _scoped(_other_team()[0]))
    assert response.status_code == 200, response.text
    marks = _demo_marks(client, opened["gate_id"])
    assert marks and marks[-1]["route"] == "utterance" and marks[-1]["principal"] == ""


def test_scoped_token_demo_live_socket_is_audited_as_unpaired(client, paired, monkeypatch):
    from shipgate import live_relay

    live_relay.reset_live_state()
    monkeypatch.delenv("SHIPGATE_LIVE", raising=False)
    opened = client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()
    token = _scoped(_other_team()[0])
    with client.websocket_connect(f"/ws/live/{opened['gate']['session_id']}", subprotocols=["shipgate", "sgt." + token]) as ws:
        assert ws.receive_json()["type"] == "relay_off"
    marks = _demo_marks(client, opened["gate_id"])
    assert marks and marks[-1]["route"] == "live" and marks[-1]["principal"] == ""


# POST /api/v1/trial: a 24 h key and a pairing code for one repo, rate limited and capped.
XFF = {"x-forwarded-for": "203.0.113.7"}


@pytest.fixture()
def trials(live, monkeypatch):
    from shipgate import limits

    monkeypatch.delenv("SHIPGATE_DEMO_KEY", raising=False)
    monkeypatch.delenv("SHIPGATE_TRIAL_MAX_PER_DAY", raising=False)
    limits.limiter.reset()
    trial.reset_counts()
    yield
    limits.limiter.reset()
    trial.reset_counts()


def _ask(client, handle="ak9381", repo="ak9381/chai-shop", headers=XFF):
    return client.post("/api/v1/trial", json={"handle": handle, "repo": repo}, headers=headers)


def test_trial_route_is_404_when_off(client, trials, monkeypatch):
    monkeypatch.delenv("SHIPGATE_TRIAL", raising=False)
    response = _ask(client)
    assert response.status_code == 404
    assert response.json() == {"ok": False, "reason": "trials are off"}


def test_trial_route_issues_key_code_and_team(client, trials):
    response = _ask(client, handle="Judge-1")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["repo"] == "ak9381/chai-shop" and body["principal"] == "judge-1"
    assert re.fullmatch(r"\d{6}", body["code"]) and body["code_expires_in_s"] == 600
    assert body["key"] == trial.key_for(body["team_id"]) != ""
    assert trial.repo_matches(body["team_id"], "ak9381/chai-shop")
    assert body["expires_at"].endswith("Z") and body["api_url"].startswith("http")
    signed = _post(client, _ci_body(), body["team_id"], body["key"])
    assert signed.status_code == 200, signed.text
    assert signed.json()["team"] == body["team_id"]


@pytest.mark.parametrize(
    "handle,repo",
    [("../x", "ak9381/chai-shop"), ("a" * 40, "ak9381/chai-shop"), ("ak9381", "no-slash"), ("ak9381", "../x/y")],
)
def test_trial_route_rejects_bad_handle_and_repo(client, trials, handle, repo):
    response = _ask(client, handle=handle, repo=repo)
    assert response.status_code == 400
    assert "key" not in response.json()


def test_trial_route_rate_limits_one_address(client, trials):
    for _ in range(3):
        assert _ask(client).status_code == 200
    response = _ask(client)
    assert response.status_code == 429
    assert response.json()["limit"] == "trial" and response.json()["retry_after_seconds"] > 0


def test_trial_global_cap(client, trials, monkeypatch):
    monkeypatch.setenv("SHIPGATE_TRIAL_MAX_PER_DAY", "2")
    assert _ask(client, headers={"x-forwarded-for": "203.0.113.1"}).status_code == 200
    assert _ask(client, headers={"x-forwarded-for": "203.0.113.2"}).status_code == 200
    response = _ask(client, headers={"x-forwarded-for": "203.0.113.3"})
    assert response.status_code == 429
    assert "cap" in response.json()["reason"] and response.json()["retry_after_seconds"] > 0


def test_owner_demo_key_bypasses_trial_cap(client, trials, monkeypatch):
    monkeypatch.setenv("SHIPGATE_TRIAL_MAX_PER_DAY", "1")
    monkeypatch.setenv("SHIPGATE_DEMO_KEY", "owner-demo-key")
    assert _ask(client).status_code == 200
    assert _ask(client, headers={"x-forwarded-for": "203.0.113.9"}).status_code == 429
    owner = {**XFF, "x-shipgate-demo-key": "owner-demo-key"}
    for _ in range(4):
        assert _ask(client, headers=owner).status_code == 200
    wrong = {**XFF, "x-shipgate-demo-key": "nope"}
    assert _ask(client, headers=wrong).status_code == 429


def test_trial_key_never_in_audit_or_logs(client, trials, caplog):
    import json
    import logging

    from shipgate.store import store

    caplog.set_level(logging.DEBUG)
    body = _ask(client).json()
    issued = [e for e in store.events if e["kind"] == "trial.issued"]
    assert len(issued) == 1
    assert issued[0]["payload"] == {
        "team_id": body["team_id"],
        "repo": "ak9381/chai-shop",
        "principal": "ak9381",
        "principal_claimed": True,
    }
    assert body["key"] not in json.dumps(store.events) and body["key"] not in caplog.text


def test_health_reports_trial_enabled(client, trials, monkeypatch):
    assert client.get("/api/v1/health").json()["trial_enabled"] is True
    monkeypatch.delenv("SHIPGATE_TRIAL")
    assert client.get("/api/v1/health").json()["trial_enabled"] is False


def test_trial_api_url_is_https_behind_a_tls_front_end(client, trials, monkeypatch):
    monkeypatch.delenv("SHIPGATE_PUBLIC_URL", raising=False)
    body = _ask(client, headers={**XFF, "x-forwarded-proto": "https"}).json()
    assert body["api_url"] == "https://testserver"


def test_trial_api_url_uses_the_public_url_when_set(client, trials, monkeypatch):
    monkeypatch.setenv("SHIPGATE_PUBLIC_URL", " https://ship-gate.example.run.app/ ")
    assert _ask(client).json()["api_url"] == "https://ship-gate.example.run.app"


# Trial gates stay out of the public list and can be stopped or paused only by their own trial.
def _empty_signed(team: str, key: str) -> dict:
    import hashlib
    import hmac

    return {"x-shipgate-team": team, "x-shipgate-signature": "sha256=" + hmac.new(key.encode(), b"", hashlib.sha256).hexdigest()}


def test_trial_gates_are_hidden_from_the_anonymous_list(client, paired):
    gate_id, tid, key = _trial_gate(client)
    ids = lambda response: {gate["id"] for gate in response.json()["gates"]}  # noqa: E731
    assert gate_id not in ids(client.get("/api/v1/gates"))
    # An owner phone (no scope) and another trial do not see it either.
    assert gate_id not in ids(client.get("/api/v1/gates", headers={"x-shipgate-device": device_auth.mint("ak9381", days=1)}))
    other, other_key = _other_team()
    assert gate_id not in ids(client.get("/api/v1/gates", headers={"x-shipgate-device": _scoped(other)}))
    assert gate_id not in ids(client.get("/api/v1/gates", headers=_empty_signed(other, other_key)))
    # Its own scoped phone or its own key: shown.
    assert gate_id in ids(client.get("/api/v1/gates", headers={"x-shipgate-device": _scoped(tid)}))
    assert gate_id in ids(client.get("/api/v1/gates", headers=_empty_signed(tid, key)))


@pytest.mark.parametrize("action", ["stop", "pause"])
def test_trial_gate_stop_and_pause_need_its_own_trial(client, paired, action):
    from shipgate.store import store

    gate_id, tid, key = _trial_gate(client)
    path = f"/api/v1/gates/{gate_id}/{action}"
    other, other_key = _other_team()
    for headers in ({}, {"x-shipgate-device": _scoped(other)}, _empty_signed(other, other_key), {"x-shipgate-device": device_auth.mint("ak9381", days=1)}):
        response = client.post(path, headers=headers)
        assert response.status_code == 403, (headers, response.text)
        assert "pair" not in response.text and "token" not in response.text  # the phone drops its pairing on those words
    assert store.get_gate(gate_id).status not in {"stopped", "paused"}
    assert client.post(path, headers={"x-shipgate-device": _scoped(tid)}).status_code == 200


def test_trial_gate_stop_with_its_key(client, live):
    gate_id, tid, key = _trial_gate(client)
    assert client.post(f"/api/v1/gates/{gate_id}/stop", headers=_empty_signed(tid, key)).status_code == 200


def test_non_trial_gate_stop_is_open_as_before(client, live):
    opened = client.post("/api/v1/preinstall", json={"package_name": "left-pad", "version": "1.3.0", "ecosystem": "npm", "phase": "install"}).json()
    assert client.post(f"/api/v1/gates/{opened['gate_id']}/stop").status_code == 200
    assert opened["gate_id"] in {gate["id"] for gate in client.get("/api/v1/gates").json()["gates"]}


def test_unscoped_phone_does_not_pick_a_trial_gate():
    from pathlib import Path

    phone = (Path(__file__).resolve().parents[1] / "shipgate" / "static" / "phone.js").read_text(encoding="utf-8")
    assert '(deviceScope ? g.team === deviceScope : !String(g.team || "").startsWith("trial-"))' in phone


def test_pairing_drops_a_gate_picked_under_the_old_scope():
    from pathlib import Path

    phone = (Path(__file__).resolve().parents[1] / "shipgate" / "static" / "phone.js").read_text(encoding="utf-8")
    after = phone.split("localStorage.setItem(SCOPE_KEY, deviceScope)", 1)[1].split("sendHello();", 1)[0]
    assert "goIdle()" in after and "PINNED_GATE" in after
