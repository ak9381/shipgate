"""The one-bit test on a real CI gate (B7) and the commit the gate action sends (commit-ref bug).

B7: the pipeline re-hashes the artefact it is about to deploy and sends that digest with the ship
call (X-Shipgate-Artefact-Sha256). The server refuses a digest that is not the one the go is bound
to: 409, the gate is rejected, the job fails closed. The opt-in tamper test changes one bit of the
local artefact (labelled TEST) or pauses so a presenter can use the flip route.

Commit-ref: a manual run checks out the input ref, but GITHUB_SHA is the default-branch head. The
action now sends the commit actually checked out (git rev-parse HEAD).
"""

from __future__ import annotations

import hashlib
import importlib.util
import subprocess
from pathlib import Path

import pytest

from shipgate.live_relay import handle_live_tool

from tests.test_live_relay import GOOD

ROOT = Path(__file__).resolve().parents[2]


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def ci():
    return _load(ROOT / "scripts" / "ci_release_gate.py", "ci_release_gate_tamper")


def _bound(client) -> tuple[str, str, str]:
    opened = client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()
    gid, sid, sha = opened["gate_id"], opened["session_id"], opened["gate"]["artefact_sha256"]
    handle_live_tool("submit_reason", {}, sid, heard=GOOD)
    assert handle_live_tool("say_go", {"digest_prefix": sha[:8]}, sid, heard="go " + sha[:8])["accepted"] is True
    return gid, sid, sha


# Server: the ship call carries the pipeline's own digest


def test_ship_with_the_matching_pipeline_digest_ships(client):
    gid, sid, sha = _bound(client)
    shipped = client.post(
        f"/api/v1/gates/{gid}/tools/ship",
        headers={"X-Shipgate-Voice-Session": sid, "X-Shipgate-Artefact-Sha256": "sha256:" + sha},
    )
    assert shipped.status_code == 200 and shipped.json()["status"] == "rolling_out"


def test_ship_with_a_changed_pipeline_artefact_is_refused(client):
    gid, sid, sha = _bound(client)
    other = hashlib.sha256(b"one bit changed").hexdigest()
    refused = client.post(
        f"/api/v1/gates/{gid}/tools/ship",
        headers={"X-Shipgate-Voice-Session": sid, "X-Shipgate-Artefact-Sha256": other},
    )
    assert refused.status_code == 409
    body = refused.json()
    assert body["accepted"] is False
    assert body["reason"] == "The artefact the pipeline is about to deploy is not the approved build."
    assert body["pipeline_sha256"] == other and body["bound"] == sha
    gate = client.get(f"/api/v1/gates/{gid}").json()
    assert gate["status"] == "rejected" and gate["rollout"]["percent"] == 0
    assert "tool.rejected" in [event["kind"] for event in gate["audit_events"]]


def test_a_malformed_pipeline_digest_fails_closed(client):
    gid, sid, _sha = _bound(client)
    refused = client.post(
        f"/api/v1/gates/{gid}/tools/ship",
        headers={"X-Shipgate-Voice-Session": sid, "X-Shipgate-Artefact-Sha256": "not-a-digest"},
    )
    assert refused.status_code == 409
    assert client.get(f"/api/v1/gates/{gid}").json()["status"] == "rejected"


# The CI script: re-hash before ship, the labelled tamper test, the pause


def _fake_gate(digest: str, ships: list):
    view = {"status": "awaiting", "artefact_sha256": digest, "verdict_pending": False}

    def fake_call(method, url, raw=None, headers=None, timeout=20):
        if method == "POST" and url.endswith("/tools/ship"):
            sent = (headers or {}).get("x-shipgate-artefact-sha256", "")
            ships.append(sent)
            if sent.removeprefix("sha256:") != digest:
                view["status"] = "rejected"
                return 409, {"accepted": False, "reason": "The artefact the pipeline is about to deploy is not the approved build."}
            view["status"] = "rolling_out"
            return 200, {"accepted": True}
        return 200, dict(view)

    return fake_call


def _patch(ci, monkeypatch, fake, sleeps=None):
    monkeypatch.setattr(ci, "call", fake)
    monkeypatch.setattr(ci, "spoken_go", lambda gate, d: True)
    monkeypatch.setattr(ci, "verified_ship", lambda gate, d: gate["status"] == "rolling_out")
    monkeypatch.setattr(ci, "latency_summary", lambda api: "")
    monkeypatch.setattr(ci.time, "sleep", lambda s: (sleeps.append(s) if sleeps is not None else None))


def test_ci_sends_its_own_rehash_with_the_ship_call(ci, monkeypatch, tmp_path):
    artefact = tmp_path / "app.tgz"
    artefact.write_bytes(b"release bytes")
    digest = hashlib.sha256(artefact.read_bytes()).hexdigest()
    ships: list = []
    _patch(ci, monkeypatch, _fake_gate(digest, ships))
    rehash = ci.rehasher(str(artefact), "", "svc", "c1")
    assert ci.wait_for_go("http://api", "g_1", "v_1", digest, 5, 0, rehash=rehash) == 0
    assert ships == ["sha256:" + digest]


def test_tamper_test_changes_one_bit_and_the_ship_call_gets_409(ci, monkeypatch, tmp_path, capsys):
    artefact = tmp_path / "app.tgz"
    artefact.write_bytes(b"release bytes")
    original = artefact.read_bytes()
    digest = hashlib.sha256(original).hexdigest()
    ships: list = []
    _patch(ci, monkeypatch, _fake_gate(digest, ships))
    rehash = ci.rehasher(str(artefact), "", "svc", "c1")
    code = ci.wait_for_go("http://api", "g_1", "v_1", digest, 5, 0, rehash=rehash, tamper=ci.tamper_flip(str(artefact)))
    assert code == 1
    out = capsys.readouterr().out
    assert "TEST: changing one bit of the local artefact before the ship call" in out
    assert "fail closed: ship tool refused (HTTP 409)" in out
    changed = artefact.read_bytes()
    assert len(changed) == len(original)
    assert sum(bin(a ^ b).count("1") for a, b in zip(original, changed)) == 1
    assert ships and ships[0] != "sha256:" + digest


def test_tamper_pause_waits_before_the_ship_call(ci, monkeypatch, capsys):
    digest = "b" * 64
    ships: list = []
    sleeps: list = []
    _patch(ci, monkeypatch, _fake_gate(digest, ships), sleeps)
    assert ci.wait_for_go("http://api", "g_1", "v_1", digest, 5, 0, tamper_pause=20) == 0
    assert 20 in sleeps
    assert "TEST: waiting 20 s before ship so a presenter can change one bit" in capsys.readouterr().out


def test_tamper_test_is_off_by_default(ci):
    action = (ROOT / "gate-action" / "action.yml").read_text()
    assert 'default: "0"' in action.split("tamper-test-seconds:")[1].split("tamper-test-flip-bit:")[0]
    assert 'default: "false"' in action.split("tamper-test-flip-bit:")[1].split("outputs:")[0]


# Commit-ref bug


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


def test_commit_is_the_one_checked_out_not_github_sha(ci, tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "-c", "user.email=t@example.test", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "one")
    first = _git(repo, "rev-parse", "HEAD")
    _git(repo, "-c", "user.email=t@example.test", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "two")
    head = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-q", first)
    monkeypatch.setenv("GITHUB_SHA", head)
    assert ci.resolve_commit("", str(repo)) == first
    assert ci.resolve_commit("abc123", str(repo)) == "abc123"
    monkeypatch.setenv("GITHUB_SHA", "f" * 40)
    assert ci.resolve_commit("", str(tmp_path / "not-a-repo")) == "f" * 40


def test_action_no_longer_sends_github_sha():
    action = (ROOT / "gate-action" / "action.yml").read_text()
    assert '--commit-sha "${GITHUB_SHA}"' not in action
    assert "commit-sha:" in action


def test_cli_prefers_the_checked_out_commit(tmp_path, monkeypatch):
    cli = _load(ROOT / "cli" / "shipgate.py", "shipgate_cli_commit")
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "-c", "user.email=t@example.test", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "one")
    first = _git(repo, "rev-parse", "HEAD")
    monkeypatch.chdir(repo)
    assert cli.commit_from_env({"GITHUB_SHA": "f" * 40}) == first
    monkeypatch.chdir(tmp_path)
    assert cli.commit_from_env({"GITHUB_SHA": "f" * 40}) == "f" * 40


def test_cli_sends_changes_and_its_rehash(tmp_path, monkeypatch):
    import json

    cli = _load(ROOT / "cli" / "shipgate.py", "shipgate_cli_tamper")
    monkeypatch.setattr(cli.time, "sleep", lambda _s: None)
    monkeypatch.setattr(cli, "_warm_in_background", lambda api: None)
    monkeypatch.setenv("SHIPGATE_API_URL", "https://gate.example.test")
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", "s" * 64)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "fees.json").write_text('{"entries_key": "fees", "fees": []}')
    artefact = tmp_path / "app.tgz"
    artefact.write_bytes(b"release bytes")
    digest = hashlib.sha256(b"release bytes").hexdigest()
    sent = {}

    def fake(method, url, raw=None, headers=None, timeout=20):
        if url.endswith("/health"):
            return 200, {"ok": True}
        if url.endswith("/ci/webhook"):
            sent["body"] = json.loads(raw)
            return 200, {"id": "g_1", "session_id": "v_1", "artefact_sha256": digest}
        if url.endswith("/tools/ship"):
            sent["ship"] = headers.get("x-shipgate-artefact-sha256")
            return 409, {"accepted": False, "reason": "The artefact the pipeline is about to deploy is not the approved build."}
        return 200, {"status": "awaiting", "artefact_sha256": digest, "audit_events": []}

    monkeypatch.setattr(cli, "call", fake)
    monkeypatch.setattr(cli, "spoken_go", lambda gate, d: True)
    code = cli.main(["release", "--service", "chai-shop", "--artefact", str(artefact), "--config-files", "config/fees.json", "--base-ref", "", "--tamper-test-flip-bit", "--wait", "5"])
    assert code == 2
    change = sent["body"]["changes"][0]
    assert (change["path"], change["kind"], change["last_good"]) == ("config/fees.json", "config", None)
    assert sent["ship"] != "sha256:" + digest and sent["ship"].startswith("sha256:")
    # A file outside the checkout fails closed before anything is sent.
    sent.clear()
    assert cli.main(["release", "--service", "chai-shop", "--artefact", str(artefact), "--config-files", "../x.json", "--wait", "1"]) == 1
    assert "body" not in sent


def test_ci_reads_last_good_from_the_base_ref(ci, tmp_path):
    repo = tmp_path / "repo"
    (repo / "config").mkdir(parents=True)
    _git(repo, "init", "-q")
    (repo / "config" / "fees.json").write_text('{"fees": [{"name": "visa", "percent": 2.0}]}')
    _git(repo, "add", ".")
    _git(repo, "-c", "user.email=t@example.test", "-c", "user.name=t", "commit", "-q", "-m", "base")
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "config" / "fees.json").write_text('{"fees": [{"name": "visa", "percent": "2%"}]}')
    changes = ci.collect_changes("config/fees.json", "", "", "", base, str(repo))
    assert changes[0]["last_good"] == '{"fees": [{"name": "visa", "percent": 2.0}]}'
    assert '"2%"' in changes[0]["new"]
    (repo / "config" / "big.json").write_text("x" * (ci.CHANGE_MAX_BYTES + 1))
    with pytest.raises(ValueError):
        ci.collect_changes("config/big.json", "", "", "", base, str(repo))
    with pytest.raises(ValueError):
        ci.collect_changes("config/missing.json", "", "", "", base, str(repo))


def test_ship_call_waits_long_enough_for_a_slow_server(ci, monkeypatch):
    """A slow ship (23 s on 13 Dec) is not a refusal: the call waits SHIP_TIMEOUT_S before failing closed."""
    digest = "ab" * 32
    ships: list = []
    inner = _fake_gate(digest, ships)
    timeouts: list = []

    def fake(method, url, raw=None, headers=None, timeout=20):
        if method == "POST" and url.endswith("/tools/ship"):
            timeouts.append(timeout)
        return inner(method, url, raw, headers, timeout)

    _patch(ci, monkeypatch, fake)
    assert ci.wait_for_go("http://api", "g_1", "v_1", digest, 5, 0) == 0
    assert timeouts == [ci.SHIP_TIMEOUT_S] and ci.SHIP_TIMEOUT_S >= 120
