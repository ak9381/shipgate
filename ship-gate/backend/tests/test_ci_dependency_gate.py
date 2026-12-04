"""CI release path: the artefact's package.json dependencies get the same checks as 'install <name>@<version>'.

Also the release step script keeps waiting through a reviewer follow-up and fails only on a real stop.
Every test here runs offline. Live registry tests use the fake fetcher from test_registry_live.
"""

from __future__ import annotations

import base64
import gzip
import io
import json
import tarfile

import pytest

from shipgate import registry_live
from shipgate.reviewer import review_answer

NATURAL = "We need esbuild to bundle the console. Its install script only fetches the platform binary, and I accept that risk."
BY_SERVICE = "We need this for demo-payments to bundle the console. Its install script only fetches the platform binary, and I accept that risk."
NEITHER = "We need this to bundle the console. Its install script only fetches the platform binary, and I accept that risk."


def _script():
    from tests.test_judge_asks import _release_script

    return _release_script()


def _tar(files: dict[str, str]) -> bytes:
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        for name, text in sorted(files.items()):
            data = text.encode("utf-8")
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return gzip.compress(raw.getvalue(), mtime=0)


def _open(client, blob: bytes) -> dict:
    response = client.post(
        "/api/v1/ci/webhook",
        json={"repo": "demo-payments", "commit_sha": "dep1", "artefact_b64": base64.b64encode(blob).decode()},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _demo(client) -> dict:
    return _open(client, _script().build_artefact("dep1"))


def _say(client, sid: str, text: str, sha: str | None = None) -> dict:
    return client.post(f"/api/v1/voice/{sid}/utterance", json={"text": text, **({"artefact_sha256": sha} if sha else {})}).json()


# (a) and (c): the dependency checks run, and the gate names the service and the change.


def test_ci_artefact_runs_the_install_checks_on_its_dependency(client, monkeypatch):
    monkeypatch.delenv("SHIPGATE_REGISTRY", raising=False)
    gate = _demo(client)
    assert gate["repo"] == "demo-payments"
    assert gate["package"] == "esbuild@0.28.2"
    assert gate["change_kind"] == "dependency"
    assert gate["status"] == "awaiting"
    rules = {item["rule_id"] for item in gate["findings"]}
    assert "preinstall-2" in rules
    script = [item for item in gate["findings"] if item["rule_id"] == "preinstall-2"][0]
    assert "esbuild@0.28.2" in script["summary"]
    assert script["source"] == "fixture"
    assert gate["package_source"]["kind"] == "fixture"
    assert gate["package_source"]["package"] == "esbuild@0.28.2"
    held = {item["name"] for item in gate["checks"] if item["decision"] != "allow"}
    assert "install scripts" in held
    assert all(item["decision"] != "block" for item in gate["checks"])


def test_natural_reason_passes_then_go_ships(client, monkeypatch):
    monkeypatch.delenv("SHIPGATE_REGISTRY", raising=False)
    gate = _demo(client)
    sid, sha = gate["session_id"], gate["artefact_sha256"]
    said = _say(client, sid, NATURAL)
    assert said["reviewer"]["verdict"] == "pass", said
    went = _say(client, sid, "go", sha)
    assert went["accepted"] is True
    shipped = client.post(f"/api/v1/gates/{gate['id']}/tools/ship", headers={"x-shipgate-voice-session": sid, "x-shipgate-artefact-sha256": sha})
    assert shipped.status_code == 200, shipped.text


def test_reviewer_accepts_the_service_or_the_dependency_but_not_neither(client, monkeypatch):
    monkeypatch.delenv("SHIPGATE_REGISTRY", raising=False)
    for text, verdict in ((BY_SERVICE, "pass"), (NEITHER, "ask_follow_up")):
        gate = _demo(client)
        said = _say(client, gate["session_id"], text)
        assert said["reviewer"]["verdict"] == verdict, (text, said)


def test_package_words_drop_the_version():
    view = {"package": "esbuild@0.28.2", "findings": []}
    assert review_answer("We need esbuild to bundle the console and I accept the risk of it.", view)["verdict"] == "pass"
    assert review_answer("We need 0.28.2 to bundle the console and I accept the risk of it.", view)["verdict"] != "pass"


def test_ci_dependency_checks_use_the_live_registry_when_on(client, monkeypatch):
    from tests.test_registry_live import READ_AT, _fake

    calls: list[str] = []
    monkeypatch.setenv("SHIPGATE_REGISTRY", "live")
    monkeypatch.setattr(registry_live, "now", lambda: READ_AT)
    registry_live.set_fetcher(_fake(calls))
    try:
        gate = _demo(client)
    finally:
        registry_live.set_fetcher(None)
    assert "https://registry.npmjs.org/esbuild" in calls
    assert gate["package"] == "esbuild@0.28.2"
    assert gate["package_source"]["kind"] == "live"
    assert gate["status"] == "awaiting"
    said = _say(client, gate["session_id"], NATURAL)
    assert said["reviewer"]["verdict"] == "pass", said


def test_live_registry_failure_blocks(client, monkeypatch):
    from tests.test_registry_live import _fake

    monkeypatch.setenv("SHIPGATE_REGISTRY", "live")
    registry_live.set_fetcher(_fake([], fail="registry.npmjs.org/esbuild"))
    try:
        gate = _demo(client)
    finally:
        registry_live.set_fetcher(None)
    assert gate["status"] == "blocked"
    assert any(item["rule_id"] == "registry-lookup" for item in gate["findings"])


def test_dependency_without_a_fixture_fails_closed(client, monkeypatch):
    monkeypatch.delenv("SHIPGATE_REGISTRY", raising=False)
    package = {"name": "demo-payments", "version": "0.1.0", "dependencies": {"left-pad-nope": "9.9.9"}}
    gate = _open(client, _tar({"package/package.json": json.dumps(package)}))
    assert gate["package"] == "left-pad-nope@9.9.9"
    assert gate["status"] == "blocked"


def test_unpinned_dependency_without_a_lockfile_fails_closed(client, monkeypatch):
    monkeypatch.delenv("SHIPGATE_REGISTRY", raising=False)
    package = {"name": "demo-payments", "version": "0.1.0", "dependencies": {"esbuild": "^0.28.0"}}
    gate = _open(client, _tar({"package/package.json": json.dumps(package)}))
    assert gate["status"] == "blocked"
    assert any("exact version" in item["summary"] for item in gate["findings"])


def test_lockfile_resolves_a_range(client, monkeypatch):
    monkeypatch.delenv("SHIPGATE_REGISTRY", raising=False)
    package = {"name": "demo-payments", "version": "0.1.0", "dependencies": {"esbuild": "^0.28.0"}}
    lock = {"packages": {"node_modules/esbuild": {"version": "0.28.2"}}}
    gate = _open(client, _tar({"package/package.json": json.dumps(package), "package/package-lock.json": json.dumps(lock)}))
    assert gate["package"] == "esbuild@0.28.2"
    assert gate["status"] == "awaiting"


def test_artefact_without_dependencies_keeps_the_old_shape(client):
    gate = _open(client, _tar({"package/package.json": json.dumps({"name": "demo-payments", "version": "1.0.0"})}))
    assert gate["package"] == "demo-payments"
    assert gate["checks"] == []


# (b): the release step waits through a follow-up and fails only on a real stop.


def _route(client, phone):
    from tests.test_judge_asks import _route as route

    return route(client, phone)


def _run(script, monkeypatch, wait="5"):
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", "test-only-secret")
    monkeypatch.setattr("sys.argv", ["ci_release_gate.py", "--api", "https://gate.test", "--commit-sha", "c9", "--wait-seconds", wait, "--poll-seconds", "0.01"])
    return script.main()


def test_follow_up_then_pass_then_go_binds(client, monkeypatch, capsys):
    monkeypatch.delenv("SHIPGATE_REGISTRY", raising=False)
    script = _script()
    steps = ["because", NATURAL, "go"]
    seen = []

    def phone(gate):
        seen.append(gate["status"])
        if not steps or not gate.get("session_id"):
            return
        # One utterance per poll, so the script sees the held state in between.
        text = steps.pop(0)
        _say(client, gate["session_id"], text, gate["artefact_sha256"] if text == "go" else None)

    monkeypatch.setattr(script, "call", _route(client, phone))
    assert _run(script, monkeypatch) == 0
    assert "held" in seen
    out = capsys.readouterr().out
    assert "state: held" in out
    assert "bound: BOUND" in out


def test_natural_reason_then_go_binds(client, monkeypatch):
    monkeypatch.delenv("SHIPGATE_REGISTRY", raising=False)
    script = _script()
    steps = [NATURAL, "go"]

    def phone(gate):
        if steps and gate.get("session_id"):
            text = steps.pop(0)
            _say(client, gate["session_id"], text, gate["artefact_sha256"] if text == "go" else None)

    monkeypatch.setattr(script, "call", _route(client, phone))
    assert _run(script, monkeypatch) == 0


def test_stop_still_fails(client, monkeypatch, capsys):
    script = _script()
    monkeypatch.setattr(script, "call", _route(client, lambda gate: client.post(f"/api/v1/gates/{gate['id']}/stop")))
    assert _run(script, monkeypatch) == 1
    assert "fail closed: gate stopped" in capsys.readouterr().out


def test_held_with_a_closed_session_fails(client, monkeypatch, capsys):
    script = _script()

    def phone(gate):
        if gate.get("session_id"):
            _say(client, gate["session_id"], "hold")

    monkeypatch.setattr(script, "call", _route(client, phone))
    assert _run(script, monkeypatch) == 1


def test_held_waits_until_the_overall_timeout(client, monkeypatch, capsys):
    script = _script()
    said = []

    def phone(gate):
        if not said and gate.get("session_id"):
            said.append(1)
            _say(client, gate["session_id"], "because")

    monkeypatch.setattr(script, "call", _route(client, phone))
    assert _run(script, monkeypatch, wait="0.4") == 1
    assert "timed out" in capsys.readouterr().out


@pytest.mark.parametrize(
    "status,session,expected",
    [
        ("held", "awaiting_decision", "wait"),
        ("awaiting", "awaiting_decision", "wait"),
        ("held", "closed", "refused"),
        ("held", "bound", "wait"),
        ("stopped", "awaiting_decision", "refused"),
        ("blocked", "awaiting_decision", "refused"),
        ("rolled_back", "awaiting_decision", "refused"),
        ("rejected", "awaiting_decision", "refused"),
        ("paused", "awaiting_decision", "wait"),
    ],
)
def test_release_state_table(status, session, expected):
    assert _script().release_state({"status": status, "session": {"state": session}}) == expected
