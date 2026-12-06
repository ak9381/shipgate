"""Signed phone tokens and CODEOWNERS on the live path (SHIPGATE_DEVICE_AUTH=1).

Before: the voice routes took any caller who knew a session id, and the approver policy was never on for a
live call because no route knew who was speaking. Now a paired phone carries a signed token, its principal
is the speaker on every path (HTTP, voice socket, Gemini Live tools), and only a CODEOWNERS approver can
say go or widen. Stop and pause stay open.
"""

from __future__ import annotations

import pytest

from shipgate import device_auth
from shipgate.live_relay import handle_live_tool
from shipgate.store import store

from tests.test_live_relay import GOOD

KEY = "k" * 48


@pytest.fixture()
def paired_mode(monkeypatch):
    monkeypatch.setenv("SHIPGATE_DEVICE_AUTH", "1")
    monkeypatch.setenv("SHIPGATE_DEVICE_KEY", KEY)


def _open(client):
    # A CI gate: the owner rule applies there. A built-in demo gate takes any paired phone and is never
    # claimed by one (review 6 Dec 2026, I1; tests/test_review_fixes.py).
    from tests.test_gate import ci_body

    opened = client.post("/api/v1/ci/webhook", json=ci_body()).json()
    return opened["id"], opened["session_id"]


def test_token_round_trip_and_tamper(monkeypatch):
    monkeypatch.setenv("SHIPGATE_DEVICE_KEY", KEY)
    token = device_auth.mint("@Payments-Reviewers", days=1, now=1000)
    ok = device_auth.verify(token, now=1001)
    assert ok == {"ok": True, "principal": "payments-reviewers", "reason": "paired"}
    body, _, mac = token.partition(".")
    forged = device_auth.mint("mallory", days=1, now=1000).partition(".")[0] + "." + mac
    assert device_auth.verify(forged, now=1001)["ok"] is False
    assert device_auth.verify(token, now=1000 + 2 * 86400)["reason"].startswith("phone token expired")
    assert device_auth.verify("", now=1001)["ok"] is False


def test_no_key_fails_closed(monkeypatch):
    monkeypatch.setenv("SHIPGATE_DEVICE_KEY", "")
    with pytest.raises(ValueError):
        device_auth.mint("someone")
    assert device_auth.verify("a.b")["ok"] is False


def test_flag_off_changes_nothing(client):
    _gid, sid = _open(client)
    assert client.post(f"/api/v1/voice/{sid}/activity", json={"kind": "tap"}).status_code == 200


def test_unpaired_voice_route_is_refused(client, paired_mode):
    # A CI gate. Demo gates from /api/v1/talk take an unpaired laptop answer (test_demo_unpaired_voice.py).
    opened = client.post("/api/v1/ci/webhook", json={"repo": "demo-payments", "files": {"README.md": "x"}}).json()
    sid = opened["session_id"]
    response = client.post(f"/api/v1/voice/{sid}/utterance", json={"text": "go"})
    assert response.status_code == 401
    assert "not paired" in response.json()["reason"]


def test_unpaired_socket_is_refused(client, paired_mode):
    _gid, sid = _open(client)
    with client.websocket_connect(f"/ws/voice/{sid}") as ws:
        message = ws.receive_json()
    assert message["code"] == "unpaired"


def test_paired_owner_can_approve(client, paired_mode):
    gid, sid = _open(client)
    token = device_auth.mint("payments-reviewers")
    response = client.post(f"/api/v1/voice/{sid}/activity", json={"kind": "tap"}, headers={"x-shipgate-device": token})
    assert response.status_code == 200
    assert store.get_session(sid).principal == "payments-reviewers"
    from tests.say import reason_text

    heard = reason_text(client.get(f"/api/v1/voice/{sid}").json().get("gate") or {})
    assert handle_live_tool("submit_reason", {}, sid, heard=heard)["accepted"] is True
    assert handle_live_tool("say_go", {}, sid, heard="okay go")["accepted"] is True
    gate = client.get(f"/api/v1/gates/{gid}").json()
    go = [e["payload"] for e in gate["audit_events"] if e["kind"] == "voice.decision" and e["payload"].get("accepted")]
    assert go[-1]["speaker"] == "payments-reviewers"


def test_paired_non_owner_cannot_say_go(client, paired_mode):
    gid, sid = _open(client)
    token = device_auth.mint("mallory")
    with client.websocket_connect(f"/ws/voice/{sid}?t={token}") as ws:
        assert ws.receive_json()["type"] == "session"
    assert store.get_session(sid).principal == "mallory"
    handle_live_tool("submit_reason", {}, sid, heard=GOOD)
    result = handle_live_tool("say_go", {}, sid, heard="go")
    assert result["accepted"] is False
    assert store.get_session(sid).state != "bound"
    assert client.get(f"/api/v1/gates/{gid}").json()["status"] != "rolling_out"


def test_stop_stays_open(client, paired_mode):
    gid, _sid = _open(client)
    assert client.post(f"/api/v1/gates/{gid}/stop").status_code == 200


def _ci_script():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "scripts" / "ci_release_gate.py"
    spec = importlib.util.spec_from_file_location("ci_release_gate_owners", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_ci_reads_codeowners_from_the_base_branch_not_the_release(tmp_path):
    import subprocess

    def git(*args):
        subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True)

    git("init", "-q", "-b", "main")
    git("config", "user.email", "ci@example.test")
    git("config", "user.name", "ci")
    (tmp_path / ".github").mkdir()
    (tmp_path / ".github" / "CODEOWNERS").write_text("* @release-owner\n")
    git("add", ".")
    git("commit", "-q", "-m", "owners")
    (tmp_path / ".github" / "CODEOWNERS").write_text("* @mallory\n")
    ci = _ci_script()
    assert ci.base_codeowners("main", str(tmp_path)) == "* @release-owner\n"
    assert ci.base_codeowners("no-such-ref", str(tmp_path)) == ""


def test_ci_gate_uses_the_sent_codeowners(client, paired_mode):
    body = {"repo": "chai-shop", "files": {"app/config.json": "{}"}, "codeowners": "* @release-owner\n"}
    gate = client.post("/api/v1/ci/webhook", json=body).json()
    from shipgate.policy import allow_list

    assert "release-owner" in allow_list(store.get_gate(gate["id"]))
    assert "mallory" not in allow_list(store.get_gate(gate["id"]))


def test_pairing_code_flow(client, paired_mode):
    import time as _t

    device_auth.reset_codes()
    ts = int(_t.time())
    bad = client.post("/api/v1/devices/code", json={"principal": "ak", "ts": ts, "proof": "0" * 64})
    assert bad.status_code == 403
    good = client.post("/api/v1/devices/code", json={"principal": "@AK", "ts": ts, "proof": device_auth.proof("ak", ts)})
    assert good.status_code == 200
    code = good.json()["code"]
    assert len(code) == 6 and code.isdigit()
    paired = client.post("/api/v1/devices/pair", json={"code": code}).json()
    assert paired["ok"] is True and paired["principal"] == "ak"
    assert device_auth.verify(paired["token"])["principal"] == "ak"
    again = client.post("/api/v1/devices/pair", json={"code": code})
    assert again.status_code == 403  # one use


def test_stale_proof_and_lockout(client, paired_mode):
    device_auth.reset_codes()
    old = 1000
    assert client.post("/api/v1/devices/code", json={"principal": "ak", "ts": old, "proof": device_auth.proof("ak", old)}).status_code == 403
    for _ in range(device_auth.MAX_FAILURES):
        client.post("/api/v1/devices/pair", json={"code": "000000"})
    import time as _t

    ts = int(_t.time())
    code = client.post("/api/v1/devices/code", json={"principal": "ak", "ts": ts, "proof": device_auth.proof("ak", ts)}).json()["code"]
    locked = client.post("/api/v1/devices/pair", json={"code": code}).json()
    assert locked["ok"] is False and "too many" in locked["reason"]
    device_auth.reset_codes()


def test_pairing_routes_off_by_default(client):
    assert client.post("/api/v1/devices/pair", json={"code": "123456"}).status_code == 404


def test_ci_tarball_release_keeps_codeowners(client, paired_mode):
    """Live 4 Dec 2026 (gate g_49e7da9b1bf5): Chai Shop sends a built artefact, that path dropped CODEOWNERS,
    and the paired owner's correct go was refused as 'not an approver'."""
    import base64
    import json

    from tests.test_ci_artefact_surfaces import _shop

    body = {
        "repo": "chai-shop",
        "commit_sha": "c1",
        "artefact_b64": base64.b64encode(_shop({})).decode(),
        "codeowners": "* @ak9381\n",
    }
    gate = client.post("/api/v1/ci/webhook", content=json.dumps(body).encode(), headers={"content-type": "application/json"}).json()
    from shipgate.policy import allow_list

    assert "ak9381" in allow_list(store.get_gate(gate["id"]))
