"""Digest readback (flag SHIPGATE_READBACK=1) and the CI run link on the gate.

The readback is extra proof for people. It never loosens anything: a match does not ship, the ship tool
still re-hashes the bytes, and a second wrong readback closes the session to held.
"""

from __future__ import annotations

import base64

from tests.say import reason_text


def _open(client):
    opened = client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()
    assert opened["accepted"] is True
    return client.get(f"/api/v1/gates/{opened['gate']['id']}").json()


def _bound(client):
    gate = _open(client)
    sid, sha = gate["session_id"], gate["artefact_sha256"]
    voice = client.get(f"/api/v1/voice/{sid}").json()
    said = client.post(f"/api/v1/voice/{sid}/utterance", json={"text": reason_text(voice["gate"]), "artefact_sha256": sha}).json()
    assert said["accepted"] is True
    go = client.post(f"/api/v1/voice/{sid}/utterance", json={"text": "go", "artefact_sha256": sha}).json()
    assert go["accepted"] is True
    return gate


def _last_four(sha: str) -> str:
    return sha[4:8]


def _wrong(four: str) -> str:
    return "".join("1" if c != "1" else "2" for c in four)


def _readbacks(client, gate_id):
    gate = client.get(f"/api/v1/gates/{gate_id}").json()
    return gate, [e for e in gate["audit_events"] if e["kind"] == "voice.readback"]


def test_readback_is_off_by_default(client, monkeypatch):
    monkeypatch.delenv("SHIPGATE_READBACK", raising=False)
    assert client.get("/api/v1/health").json()["readback_enabled"] is False
    gate = _bound(client)
    response = client.post(f"/api/v1/voice/{gate['session_id']}/readback", json={"digits": _last_four(gate["artefact_sha256"])})
    assert response.status_code == 404
    _, rows = _readbacks(client, gate["id"])
    assert rows == []


def test_readback_match_is_recorded_and_does_not_ship(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_READBACK", "1")
    assert client.get("/api/v1/health").json()["readback_enabled"] is True
    gate = _bound(client)
    four = _last_four(gate["artefact_sha256"]).upper()  # case-insensitive
    response = client.post(f"/api/v1/voice/{gate['session_id']}/readback", json={"digits": four, "mode": "typed"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True
    assert body["result"] == "matched"
    after, rows = _readbacks(client, gate["id"])
    assert len(rows) == 1
    assert rows[0]["payload"]["ok"] is True
    assert rows[0]["payload"]["mode"] == "typed"
    # A match is not a release: nothing shipped until the ship tool re-hashes the bytes.
    assert after["status"] not in {"rolling_out", "clear"}
    assert "tool.go" not in [e["kind"] for e in after["audit_events"]]
    shipped = client.post(f"/api/v1/gates/{gate['id']}/tools/ship", headers={"X-Shipgate-Voice-Session": gate["session_id"]})
    assert shipped.status_code == 200
    assert shipped.json()["accepted"] is True


def test_one_wrong_readback_is_recorded_and_keeps_the_session(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_READBACK", "1")
    gate = _bound(client)
    wrong = _wrong(_last_four(gate["artefact_sha256"]))
    body = client.post(f"/api/v1/voice/{gate['session_id']}/readback", json={"digits": wrong}).json()
    assert body["ok"] is False
    assert body["result"] == "mismatch"
    assert body["held"] is False
    _, rows = _readbacks(client, gate["id"])
    assert rows[-1]["payload"]["ok"] is False
    assert rows[-1]["payload"]["attempt"] == 1


def test_two_wrong_readbacks_hold_and_the_ship_tool_refuses(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_READBACK", "1")
    gate = _bound(client)
    wrong = _wrong(_last_four(gate["artefact_sha256"]))
    client.post(f"/api/v1/voice/{gate['session_id']}/readback", json={"digits": wrong})
    body = client.post(f"/api/v1/voice/{gate['session_id']}/readback", json={"digits": wrong}).json()
    assert body["ok"] is False
    assert body["held"] is True
    after, rows = _readbacks(client, gate["id"])
    assert len(rows) == 2
    assert after["status"] == "held"
    assert after["session"]["state"] == "closed"
    shipped = client.post(f"/api/v1/gates/{gate['id']}/tools/ship", headers={"X-Shipgate-Voice-Session": gate["session_id"]})
    assert shipped.status_code == 409
    assert shipped.json()["accepted"] is False


def test_bad_digits_count_as_wrong_and_skip_is_not_given(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_READBACK", "1")
    gate = _bound(client)
    bad = client.post(f"/api/v1/voice/{gate['session_id']}/readback", json={"digits": "zz!!"}).json()
    assert bad["ok"] is False and bad["result"] == "mismatch"
    skipped = client.post(f"/api/v1/voice/{gate['session_id']}/readback", json={"digits": ""}).json()
    assert skipped["ok"] is False and skipped["result"] == "not_given" and skipped["held"] is False
    after, rows = _readbacks(client, gate["id"])
    assert [r["payload"]["result"] for r in rows] == ["mismatch", "not_given"]
    assert after["session"]["state"] == "bound"


def test_readback_needs_a_bound_go(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_READBACK", "1")
    gate = _open(client)
    response = client.post(f"/api/v1/voice/{gate['session_id']}/readback", json={"digits": _last_four(gate["artefact_sha256"])})
    assert response.status_code == 409
    assert client.post("/api/v1/voice/v_nope/readback", json={"digits": "abcd"}).status_code == 404


# CI run link


def _tar_blob():
    from tests.test_judge_asks import _release_script

    return _release_script().build_artefact("run1")


def _ci(client, **extra):
    return client.post(
        "/api/v1/ci/webhook",
        json={"repo": "demo-payments", "commit_sha": "run1", "artefact_b64": base64.b64encode(_tar_blob()).decode(), **extra},
    )


def test_ci_run_url_is_stored_on_the_gate(client):
    url = "https://github.com/example-org/shipgate/actions/runs/1234567890"
    response = _ci(client, run_url=url)
    assert response.status_code == 200, response.text
    assert response.json()["ci"]["run_url"] == url
    gate = client.get(f"/api/v1/gates/{response.json()['id']}").json()
    assert gate["ci"]["run_url"] == url


def test_ci_run_url_is_optional(client):
    response = _ci(client)
    assert response.status_code == 200
    assert response.json()["ci"] == {}


def test_ci_files_path_keeps_the_run_url(client):
    url = "https://github.com/example-org/shipgate/actions/runs/42"
    response = client.post("/api/v1/ci/webhook", json={"repo": "demo-payments", "files": {"README.md": "x"}, "run_url": url})
    assert response.status_code == 200, response.text
    assert response.json()["ci"]["run_url"] == url


def test_ci_run_url_must_be_a_github_actions_run(client):
    for bad in [
        "http://github.com/a/b/actions/runs/1",
        "https://github.com.evil.test/a/b/actions/runs/1",
        "https://github.com/a/b/actions/runs/1?x=javascript:alert(1)",
        "https://github.com/a/b/pull/1",
        "javascript:alert(1)",
        "https://github.com/a/b/actions/runs/abc",
    ]:
        response = _ci(client, run_url=bad)
        assert response.status_code == 400, bad


def test_release_script_sends_the_run_url_from_env(monkeypatch):
    from tests.test_judge_asks import _release_script

    script = _release_script()
    monkeypatch.setenv("GITHUB_SERVER_URL", "https://github.com")
    monkeypatch.setenv("GITHUB_REPOSITORY", "example-org/shipgate")
    monkeypatch.setenv("GITHUB_RUN_ID", "987")
    assert script.run_url_from_env() == "https://github.com/example-org/shipgate/actions/runs/987"
    monkeypatch.delenv("GITHUB_RUN_ID")
    assert script.run_url_from_env() is None
    monkeypatch.setenv("GITHUB_RUN_ID", "987")
    monkeypatch.setenv("GITHUB_SERVER_URL", "https://ghe.example.test")
    assert script.run_url_from_env() is None


def test_release_script_payload_carries_run_url(client, monkeypatch):
    from tests.test_judge_asks import _release_script, _route

    script = _release_script()
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", "test-only-secret")
    monkeypatch.setenv("GITHUB_SERVER_URL", "https://github.com")
    monkeypatch.setenv("GITHUB_REPOSITORY", "example-org/shipgate")
    monkeypatch.setenv("GITHUB_RUN_ID", "555")
    monkeypatch.setattr(script, "call", _route(client, lambda gate: None))
    monkeypatch.setattr("sys.argv", ["ci_release_gate.py", "--api", "https://gate.test", "--commit-sha", "r1", "--open-only"])
    assert script.main() == 0
    gates = client.get("/api/v1/gates").json()["gates"]
    assert gates[0]["ci"]["run_url"] == "https://github.com/example-org/shipgate/actions/runs/555"
