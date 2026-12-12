"""shipgate registry on|off|status (npm) and the proxy-mode preflight of shipgate install.

No network and no real npm: HTTP goes through a fake `call`, npm through a stubbed subprocess.
The registry token is never printed and never put on argv.
"""

import importlib.util
import json
import os
from pathlib import Path

import pytest

from shipgate import registry_proxy

ROOT = Path(__file__).resolve().parents[2]
API = "https://gate.example.test"
KEY = "k" * 41


@pytest.fixture()
def tmp_home(monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    return home


@pytest.fixture()
def cli(monkeypatch, tmp_path, tmp_home):
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    spec = importlib.util.spec_from_file_location("shipgate_cli_registry", ROOT / "cli" / "shipgate.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module.time, "sleep", lambda _s: None)
    monkeypatch.setattr(module, "_warm_in_background", lambda api: None)
    monkeypatch.setattr(module, "laptop_label", lambda: "dev-mac")
    monkeypatch.setattr(module.shutil, "which", lambda name: None)
    for key in ("SHIPGATE_CI_HMAC_SECRET", "SHIPGATE_TEAM_ID", "SHIPGATE_TEAM_KEY", "GITHUB_OUTPUT"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("SHIPGATE_API_URL", API)
    return module


def _team(monkeypatch):
    monkeypatch.setenv("SHIPGATE_TEAM_ID", "acme")
    monkeypatch.setenv("SHIPGATE_TEAM_KEY", KEY)


def test_say_line_pads_the_tag(cli, capsys):
    cli.say_line("held", "x")
    assert capsys.readouterr().out == "held  x\n"


def test_cli_token_matches_the_server_token(cli):
    assert cli.registry_token("acme", KEY, "dev-mac") == registry_proxy.token_for("acme", "dev-mac", KEY)
    assert cli.registry_token("", KEY, "dev-mac") == registry_proxy.token_for("shared", "dev-mac", KEY)


def test_laptop_label_follows_decision_8(cli, monkeypatch):
    spec = importlib.util.spec_from_file_location("shipgate_cli_label", ROOT / "cli" / "shipgate.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module.socket, "gethostname", lambda: "Dev Mac_2.local")
    assert module.laptop_label() == "Dev-Mac-2"
    monkeypatch.setattr(module.socket, "gethostname", lambda: "x" * 60)
    assert module.laptop_label() == "x" * 40


def test_npmrc_lines(cli):
    assert cli.npmrc_lines("http://127.0.0.1:8741", "T") == [
        "registry=http://127.0.0.1:8741/registry/npm/",
        "//127.0.0.1:8741/registry/npm/:_authToken=T",
    ]


def test_registry_on_then_off_restores_npmrc_byte_for_byte(cli, tmp_home, monkeypatch):
    _team(monkeypatch)
    original = b"fund=false\r\nsave-exact=true"  # CRLF, no final newline
    (tmp_home / ".npmrc").write_bytes(original)
    assert cli.main(["registry", "on", "--yes"]) == 0
    text = (tmp_home / ".npmrc").read_text()
    assert f"registry={API}/registry/npm/" in text.splitlines()
    assert cli.registry_mode(API)
    assert cli.main(["registry", "off"]) == 0
    assert (tmp_home / ".npmrc").read_bytes() == original
    assert not cli.registry_mode(API)


def test_registry_on_creates_and_off_deletes_a_new_npmrc(cli, tmp_home, monkeypatch):
    _team(monkeypatch)
    assert cli.main(["registry", "on", "--yes"]) == 0
    npmrc = tmp_home / ".npmrc"
    assert npmrc.is_file()
    if os.name != "nt":
        assert npmrc.stat().st_mode & 0o777 == 0o600
    assert cli.main(["registry", "off"]) == 0
    assert not npmrc.exists()


def test_registry_on_asks_first_and_changes_nothing_without_a_yes(cli, tmp_home, monkeypatch):
    _team(monkeypatch)
    assert cli.main(["registry", "on"]) == 1  # no terminal in tests: confirm says no
    assert not (tmp_home / ".npmrc").exists()


def test_registry_on_without_a_key_fails_closed_and_writes_nothing(cli, tmp_home, capsys):
    assert cli.main(["registry", "on", "--yes"]) == 1
    assert "fail closed: set SHIPGATE_TEAM_ID and SHIPGATE_TEAM_KEY, or SHIPGATE_CI_HMAC_SECRET" in capsys.readouterr().out
    assert not (tmp_home / ".npmrc").exists()
    assert not (tmp_home / ".shipgate").exists()


def test_registry_token_prints_the_ci_token_and_nothing_else(cli, tmp_home, monkeypatch, capsys):
    _team(monkeypatch)
    assert cli.main(["registry", "token"]) == 0
    assert capsys.readouterr().out == registry_proxy.token_for("acme", "ci", KEY) + "\n"
    assert not (tmp_home / ".npmrc").exists()


def test_registry_token_refuses_to_print_to_a_terminal(cli, monkeypatch, capsys):
    _team(monkeypatch)
    monkeypatch.setattr(cli.sys.stdout, "isatty", lambda: True)
    assert cli.main(["registry", "token"]) == 1
    out = capsys.readouterr().out
    assert "gh secret set" in out and "sgr1." not in out


def test_registry_token_without_a_key_fails_closed(cli, capsys):
    assert cli.main(["registry", "token"]) == 1
    assert "fail closed" in capsys.readouterr().out


def test_registry_on_refuses_plain_http_to_a_remote_gate(cli, tmp_home, monkeypatch, capsys):
    _team(monkeypatch)
    monkeypatch.setenv("SHIPGATE_API_URL", "http://gate.example.test")
    assert cli.main(["registry", "on", "--yes"]) == 1
    assert "https" in capsys.readouterr().out
    assert not (tmp_home / ".npmrc").exists()


def test_registry_on_sets_a_gate_cache_and_audit_off(cli, tmp_home, monkeypatch):
    _team(monkeypatch)
    assert cli.main(["registry", "on", "--yes"]) == 0
    lines = (tmp_home / ".npmrc").read_text().splitlines()
    assert f"cache={(tmp_home / '.shipgate' / 'npm-cache').as_posix()}" in lines
    assert "audit=false" in lines
    token = registry_proxy.token_for("acme", "dev-mac", KEY)
    assert f"//gate.example.test/registry/npm/:_authToken={token}" in lines


def test_status_never_prints_the_token(cli, tmp_home, monkeypatch, capsys):
    _team(monkeypatch)
    assert cli.main(["registry", "status"]) == 0
    assert capsys.readouterr().out.startswith("warn  registry off")
    cli.main(["registry", "on", "--yes"])
    capsys.readouterr()
    assert cli.main(["registry", "status"]) == 0
    out = capsys.readouterr().out
    assert out.startswith(f"ok    registry on: npm uses {API}/registry/npm/")
    assert registry_proxy.token_for("acme", "dev-mac", KEY) not in out
    assert "sgr1." not in out


def test_status_asks_npm_when_npm_is_on_path(cli, tmp_home, monkeypatch, capsys):
    monkeypatch.setattr(cli.shutil, "which", lambda name: "/usr/bin/npm")
    seen = []

    def run(argv, **kw):
        seen.append(argv)
        return cli.subprocess.CompletedProcess(argv, 0, f"{API}/registry/npm/\n", "")

    monkeypatch.setattr(cli.subprocess, "run", run)
    assert cli.main(["registry", "status"]) == 0
    assert seen == [["/usr/bin/npm", "config", "get", "registry"]]
    assert capsys.readouterr().out.startswith("ok    registry on")


class FakeApi:
    def __init__(self, reply, views):
        self.reply = reply
        self.views = list(views)
        self.posts = []

    def __call__(self, method, url, raw=None, headers=None, timeout=20):
        if url.endswith("/api/v1/health"):
            return 200, {"ok": True, "provider_label": "fake-LLM", "live_gemini": False}
        if url.endswith("/registry/npm/-/shipgate/burst"):
            self.posts.append((json.loads(raw), dict(headers or {})))
            return 200, self.reply
        if "/api/v1/gates/" in url:
            return 200, self.views.pop(0) if len(self.views) > 1 else self.views[0]
        return 404, {}


def _allowed():
    identity = "c" * 64
    return {
        "status": "clear",
        "decision": "allow",
        "identity_sha256": identity,
        "session": {"state": "bound"},
        "audit_events": [
            {"kind": "gate.opened", "payload": {}},
            {"kind": "voice.decision", "payload": {"intent": "allow_install", "accepted": True, "identity_sha256": identity}},
        ],
    }


PAIRS = [{"name": "demo-clean", "version": "1.0.0"}, {"name": "demo-young", "version": "1.0.0"}, {"name": "@demo/scoped", "version": "1.0.0"}]


@pytest.fixture()
def fake_api(cli, tmp_home, monkeypatch):
    _team(monkeypatch)
    assert cli.main(["registry", "on", "--yes"]) == 0
    monkeypatch.setattr(cli, "dry_run_packages", lambda npm, spec, npm_args: (list(PAIRS), ""))
    ran = []
    monkeypatch.setattr(cli.subprocess, "call", lambda argv: ran.append(argv) or 0)

    def use(reply, views=({"status": "held", "session": {"state": "listening"}},)):
        fake = FakeApi(reply, views)
        monkeypatch.setattr(cli, "call", fake)
        return fake, ran

    return use


def test_install_in_proxy_mode_preflights_the_whole_list_then_waits(cli, tmp_home, fake_api, capsys):
    reply = {"gate_id": "g_0123456789ab", "session_id": "v_1", "held": 3, "blocked": [], "approved": 0}
    fake, ran = fake_api(reply, [{"status": "held", "session": {"state": "listening"}}, _allowed()])
    assert cli.main(["install", "demo-clean@1.0.0", "--wait", "5"]) == 0
    assert len(fake.posts) == 1
    body, headers = fake.posts[0]
    assert body == {"packages": PAIRS}
    token = registry_proxy.token_for("acme", "dev-mac", KEY)
    assert headers["authorization"] == f"Bearer {token}"
    assert ran == [["npm", "install", "demo-clean@1.0.0"]]
    out = capsys.readouterr().out
    assert "held  3 packages wait for your phone" in out
    assert "/phone?gate=g_0123456789ab" in out
    assert token not in out
    assert all(token not in arg for arg in ran[0])


def test_proxy_mode_never_runs_npm_while_held(cli, tmp_home, fake_api, monkeypatch):
    reply = {"gate_id": "g_0123456789ab", "session_id": "v_1", "held": 1, "blocked": [], "approved": 2}
    clock = iter(range(0, 10_000))
    monkeypatch.setattr(cli.time, "time", lambda: float(next(clock)))
    _fake, ran = fake_api(reply)
    assert cli.main(["install", "demo-clean@1.0.0", "--wait", "5"]) == 3
    assert ran == []


def test_preflight_block_stops_before_npm_runs(cli, tmp_home, fake_api, capsys):
    reply = {"gate_id": "g_0123456789ab", "held": 1, "approved": 0, "blocked": [{"name": "demo-mal", "version": "1.0.0", "reason": "OSV lists MAL-2026-1"}]}
    _fake, ran = fake_api(reply, [_allowed()])
    assert cli.main(["install", "demo-clean@1.0.0", "--wait", "5"]) == 2
    assert ran == []
    out = capsys.readouterr().out
    assert "block demo-mal@1.0.0: OSV lists MAL-2026-1" in out


def test_bare_install_in_proxy_mode_sends_the_lockfile_pairs(cli, tmp_home, fake_api):
    lock = {"packages": {"": {}, "node_modules/demo-clean": {"version": "1.0.0"}, "node_modules/@demo/scoped": {"version": "1.0.0"}}}
    Path("package-lock.json").write_text(json.dumps(lock))
    fake, ran = fake_api({"gate_id": "", "held": 0, "blocked": [], "approved": 2})
    assert cli.main(["install", "--wait", "5"]) == 0
    assert fake.posts[0][0] == {"packages": [{"name": "demo-clean", "version": "1.0.0"}, {"name": "@demo/scoped", "version": "1.0.0"}]}
    assert ran == [["npm", "install"]]


def test_preflight_error_fails_closed(cli, tmp_home, fake_api, monkeypatch):
    _fake, ran = fake_api({})
    monkeypatch.setattr(cli, "call", lambda *a, **k: (200, {"ok": True}) if a[1].endswith("/health") else (401, {"error": "fail closed: registry token missing or not valid"}))
    assert cli.main(["install", "demo-clean@1.0.0", "--wait", "5"]) == 1
    assert ran == []


def test_bare_install_without_registry_still_needs_a_pinned_version(cli, tmp_home, capsys):
    assert cli.main(["install"]) == 1
    assert "pin an exact version" in capsys.readouterr().out


@pytest.mark.parametrize("reply", [{}, {"gate_id": "", "held": 0, "blocked": [], "approved": 2}, {"held": 1, "approved": 3}])
def test_no_gate_reply_must_cover_every_pair_or_fail_closed(cli, tmp_home, fake_api, reply, capsys):
    _fake, ran = fake_api(reply)
    assert cli.main(["install", "demo-clean@1.0.0", "--wait", "5"]) == 1
    assert ran == []
    assert "fail closed" in capsys.readouterr().out


def test_every_pair_approved_runs_npm_without_a_gate(cli, tmp_home, fake_api):
    _fake, ran = fake_api({"gate_id": "", "held": 0, "blocked": [], "approved": 3})
    assert cli.main(["install", "demo-clean@1.0.0", "--wait", "5"]) == 0
    assert ran == [["npm", "install", "demo-clean@1.0.0"]]


def test_nothing_to_add_skips_the_preflight(cli, tmp_home, fake_api, monkeypatch):
    fake, ran = fake_api({})
    monkeypatch.setattr(cli, "dry_run_packages", lambda npm, spec, npm_args: ([], ""))
    assert cli.main(["install", "demo-clean@1.0.0", "--wait", "5"]) == 0
    assert fake.posts == []
    assert ran == [["npm", "install", "demo-clean@1.0.0"]]


def test_status_with_the_block_but_no_gate_address_says_so(cli, tmp_home, monkeypatch, capsys):
    _team(monkeypatch)
    cli.main(["registry", "on", "--yes"])
    capsys.readouterr()
    monkeypatch.delenv("SHIPGATE_API_URL")
    assert cli.main(["registry", "status"]) == 0
    out = capsys.readouterr().out
    assert out.startswith(f"warn  registry on: npm uses {API}/registry/npm/")
    assert "gate address is not set" in out
    assert "sgr1." not in out
