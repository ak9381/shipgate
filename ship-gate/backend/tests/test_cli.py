"""The shipgate CLI (ship-gate/cli/shipgate.py). No network: every HTTP call goes through a fake.

It signs the exact body with a whitespace-stripped key, sends the team header for a per-team key,
never prints a secret, and fails closed: exit 0 only when bound and shipped to this digest (release)
or allowed on the phone (install); 2 on a refusal, 3 on a timeout while held, 1 on setup errors.
"""

import hashlib
import hmac
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def cli(monkeypatch, tmp_path):
    # install snapshots and re-checks read the working folder; keep them out of the repo.
    monkeypatch.chdir(tmp_path)
    module = _load(ROOT / "cli" / "shipgate.py", "shipgate_cli_under_test")
    monkeypatch.setattr(module.time, "sleep", lambda _s: None)
    monkeypatch.setattr(module, "_warm_in_background", lambda api: None)
    # No real npm: the dry run adds nothing else (tests/test_install_dependencies.py covers the parse).
    monkeypatch.setattr(module, "dry_run_packages", lambda npm, spec, npm_args: ([], ""))
    for key in ("SHIPGATE_CI_HMAC_SECRET", "SHIPGATE_TEAM_ID", "SHIPGATE_TEAM_KEY", "GITHUB_OUTPUT", "GITHUB_SERVER_URL"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("SHIPGATE_API_URL", "https://gate.example.test")
    return module


SECRET = "s" * 64
DIGEST_FILE_TEXT = b"binary build output\n"


class FakeGate:
    """A tiny scripted server. `views` is the sequence of gate states GET returns."""

    def __init__(self, views, webhook_status=200, ship_ok=True):
        self.views = list(views)
        self.webhook_status = webhook_status
        self.ship_ok = ship_ok
        self.posts = []
        self.ship_calls = 0
        self.digest = ""

    def __call__(self, method, url, raw=None, headers=None, timeout=20):
        if url.endswith("/api/v1/health"):
            return 200, {"ok": True, "provider_label": "fake-LLM", "live_gemini": False}
        if url.endswith("/api/v1/ci/webhook"):
            self.posts.append((raw, dict(headers or {})))
            if self.webhook_status != 200:
                return self.webhook_status, {"detail": "fail closed: bad signature"}
            body = json.loads(raw)
            import base64

            self.digest = hashlib.sha256(base64.b64decode(body["artefact_b64"])).hexdigest()
            return 200, {"id": "g_1", "session_id": "v_1", "artefact_sha256": self.digest, "team": headers.get("x-shipgate-team", "")}
        if url.endswith("/tools/ship"):
            self.ship_calls += 1
            return (200, {"accepted": True}) if self.ship_ok else (409, {"accepted": False, "reason": "closed"})
        if url.endswith("/api/v1/preinstall"):
            self.posts.append((raw, dict(headers or {})))
            return 200, {"gate_id": "g_2", "decision": "hold", "reasons": ["published 2 days ago"]}
        if "/api/v1/gates/" in url:
            view = self.views.pop(0) if len(self.views) > 1 else self.views[0]
            view = dict(view)
            view.setdefault("artefact_sha256", self.digest)
            return 200, view
        return 404, {}


def _go_events(digest):
    return [
        {"kind": "gate.opened", "ts": "2026-12-03T10:00:00Z", "payload": {}},
        {"kind": "voice.decision", "ts": "2026-12-03T10:01:00Z", "payload": {"intent": "go", "accepted": True, "artefact_sha256": digest}},
    ]


def _artefact(tmp_path):
    path = tmp_path / "app.bin"
    path.write_bytes(DIGEST_FILE_TEXT)
    return path


def test_signing_strips_whitespace_and_matches_server_rule(cli):
    raw = b'{"a": 1}'
    expected = "sha256=" + hmac.new(SECRET.encode(), raw, hashlib.sha256).hexdigest()
    assert cli.sign(SECRET + "\n", raw) == expected
    assert cli.sign("  " + SECRET, raw) == expected


def test_credentials_prefer_team_key_and_strip(cli):
    assert cli.credentials({"SHIPGATE_CI_HMAC_SECRET": " x \n"}) == ("", "x")
    assert cli.credentials({"SHIPGATE_TEAM_ID": " team-a ", "SHIPGATE_TEAM_KEY": "k\n", "SHIPGATE_CI_HMAC_SECRET": "x"}) == ("team-a", "k")
    # A team with no team key does not fall back to the shared key.
    assert cli.credentials({"SHIPGATE_TEAM_ID": "team-a", "SHIPGATE_CI_HMAC_SECRET": "x"}) == ("team-a", "")


def test_release_bound_exits_0_and_signs_exact_body(cli, monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("SHIPGATE_TEAM_ID", "team-a")
    monkeypatch.setenv("SHIPGATE_TEAM_KEY", SECRET + "\n")
    fake = FakeGate([])
    fake.views = [
        {"status": "awaiting", "session": {"state": "listening"}},
        {"status": "held", "session": {"state": "bound"}, "audit_events": "later"},
    ]

    def views_with_digest():
        d = fake.digest
        return [
            {"status": "awaiting", "session": {"state": "listening"}, "audit_events": []},
            {"status": "awaiting", "session": {"state": "bound"}, "audit_events": _go_events(d)},
            {"status": "rolling_out", "session": {"state": "bound"}, "audit_events": _go_events(d) + [{"kind": "tool.go", "payload": {"artefact_sha256": d}}]},
        ]

    original = fake.__call__

    def call(method, url, raw=None, headers=None, timeout=20):
        if "/api/v1/gates/g_1" in url and not url.endswith("/ship") and isinstance(fake.views[0].get("audit_events"), str):
            fake.views = views_with_digest()
        return original(method, url, raw, headers, timeout)

    monkeypatch.setattr(cli, "call", call)
    code = cli.main(["release", "--service", "demo-payments", "--artefact", str(_artefact(tmp_path)), "--wait", "5"])
    out = capsys.readouterr().out
    assert code == 0, out
    assert fake.ship_calls == 1
    raw, headers = fake.posts[0]
    assert headers["x-shipgate-team"] == "team-a"
    assert headers["x-shipgate-signature"] == "sha256=" + hmac.new(SECRET.encode(), raw, hashlib.sha256).hexdigest()
    assert "/phone?gate=g_1" in out and "/?gate=g_1" in out
    assert hashlib.sha256(DIGEST_FILE_TEXT).hexdigest() in out
    assert SECRET not in out


def test_release_refused_exits_2(cli, monkeypatch, tmp_path):
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", SECRET)
    fake = FakeGate([{"status": "rejected", "session": {"state": "closed"}, "audit_events": []}])
    monkeypatch.setattr(cli, "call", fake)
    assert cli.main(["release", "--service", "s", "--artefact", str(_artefact(tmp_path)), "--wait", "5"]) == 2
    assert fake.ship_calls == 0


def test_release_held_until_timeout_exits_3(cli, monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", SECRET)
    fake = FakeGate([{"status": "held", "session": {"state": "listening"}, "audit_events": []}])
    monkeypatch.setattr(cli, "call", fake)
    clock = iter(range(0, 10_000, 1))
    monkeypatch.setattr(cli.time, "time", lambda: float(next(clock)))
    assert cli.main(["release", "--service", "s", "--artefact", str(_artefact(tmp_path)), "--wait", "5"]) == 3
    assert fake.ship_calls == 0
    assert "timed out" in capsys.readouterr().out


def test_release_go_without_verified_ship_is_not_bound(cli, monkeypatch, tmp_path):
    """A go is on the gate but the ship tool refuses (closed session, changed bytes): exit 2, never 0."""
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", SECRET)
    fake = FakeGate([{"status": "awaiting", "session": {"state": "bound"}}], ship_ok=False)
    monkeypatch.setattr(cli, "call", fake)
    monkeypatch.setattr(cli, "spoken_go", lambda gate, d: True)
    assert cli.main(["release", "--service", "s", "--artefact", str(_artefact(tmp_path)), "--wait", "5"]) == 2


def test_release_bound_status_without_tool_go_keeps_waiting(cli, monkeypatch, tmp_path):
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", SECRET)
    fake = FakeGate([{"status": "clear", "session": {"state": "bound"}, "audit_events": []}])
    monkeypatch.setattr(cli, "call", fake)
    clock = iter(range(0, 10_000, 1))
    monkeypatch.setattr(cli.time, "time", lambda: float(next(clock)))
    assert cli.main(["release", "--service", "s", "--artefact", str(_artefact(tmp_path)), "--wait", "5"]) == 3


def test_release_webhook_401_and_missing_secret_fail_closed(cli, monkeypatch, tmp_path, capsys):
    assert cli.main(["release", "--service", "s", "--artefact", str(_artefact(tmp_path))]) == 1  # no key, not loopback
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", "  wrong-key \n")
    monkeypatch.setattr(cli, "call", FakeGate([], webhook_status=401))
    assert cli.main(["release", "--service", "s", "--artefact", str(_artefact(tmp_path))]) == 2
    assert "wrong-key" not in capsys.readouterr().out


def test_release_unreachable_and_http_fail_closed(cli, monkeypatch, tmp_path):
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", SECRET)
    monkeypatch.setattr(cli, "call", lambda *a, **k: (0, {"error": "URLError"}))
    assert cli.main(["release", "--service", "s", "--artefact", str(_artefact(tmp_path))]) == 1
    monkeypatch.setenv("SHIPGATE_API_URL", "http://gate.example.test")
    assert cli.main(["release", "--service", "s", "--artefact", str(_artefact(tmp_path))]) == 1


def test_bad_artefact_fails_closed(cli, monkeypatch):
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", SECRET)
    assert cli.main(["release", "--service", "s", "--artefact", "sha256:nothex"]) == 1


def test_digest_artefact_and_manifest_match_ci_script(cli):
    ci = _load(ROOT / "scripts" / "ci_release_gate.py", "ci_release_gate_for_cli")
    digest = "ab" * 32
    blob, pinned = cli.load_artefact("sha256:" + digest.upper(), "svc", "c1")
    assert pinned == digest
    assert blob == ci.release_manifest("svc", digest, "digest", "c1")
    assert ci.load_artefact("", "sha256:" + digest, "svc", "c1") == (blob, digest)
    # Same gate states in both clients.
    assert (cli.REFUSED, cli.WAITING, cli.BOUND) == (ci.REFUSED, ci.WAITING, ci.BOUND)


def test_install_allowed_runs_npm_only_then(cli, monkeypatch, capsys):
    identity = "c" * 64
    allowed = {
        "status": "clear",
        "decision": "allow",
        "identity_sha256": identity,
        "session": {"state": "bound"},
        "audit_events": [
            {"kind": "gate.opened", "ts": "2026-12-03T10:00:00Z", "payload": {}},
            {"kind": "voice.decision", "ts": "2026-12-03T10:01:00Z", "payload": {"intent": "allow_install", "accepted": True, "identity_sha256": identity}},
        ],
    }
    fake = FakeGate([{"status": "held", "session": {"state": "listening"}, "audit_events": []}, allowed])
    monkeypatch.setattr(cli, "call", fake)
    ran = []
    monkeypatch.setattr(cli.subprocess, "call", lambda argv: ran.append(argv) or 0)
    assert cli.main(["install", "@scope/widget@1.2.3", "--wait", "5"]) == 0
    assert ran == [["npm", "install", "@scope/widget@1.2.3"]]
    body = json.loads(fake.posts[0][0])
    assert (body["package_name"], body["version"]) == ("@scope/widget", "1.2.3")
    assert "/phone?gate=g_2" in capsys.readouterr().out


def test_install_blocked_or_timeout_never_runs_npm(cli, monkeypatch):
    ran = []
    monkeypatch.setattr(cli.subprocess, "call", lambda argv: ran.append(argv) or 0)
    monkeypatch.setattr(cli, "call", FakeGate([{"status": "blocked", "decision": "block", "session": {"state": "closed"}}]))
    assert cli.main(["install", "left-pad@1.3.0", "--wait", "5"]) == 2
    clock = iter(range(0, 10_000, 1))
    monkeypatch.setattr(cli.time, "time", lambda: float(next(clock)))
    monkeypatch.setattr(cli, "call", FakeGate([{"status": "held", "session": {"state": "listening"}}]))
    assert cli.main(["install", "left-pad@1.3.0", "--wait", "5"]) == 3
    # "clear" with no accepted allow bound to the identity hash is not an allow.
    monkeypatch.setattr(cli, "call", FakeGate([{"status": "clear", "decision": "allow", "identity_sha256": "c" * 64, "audit_events": []}]))
    assert cli.main(["install", "left-pad@1.3.0", "--wait", "5"]) == 3
    assert ran == []


def test_install_needs_an_exact_version(cli):
    for spec in ("left-pad", "left-pad@^1.3.0", "left-pad@latest*", "@scope/widget"):
        assert cli.main(["install", spec]) == 1, spec


def test_install_passes_npm_args_after_double_dash(cli, monkeypatch):
    identity = "d" * 64
    allowed = {
        "status": "clear",
        "decision": "allow",
        "identity_sha256": identity,
        "audit_events": [
            {"kind": "gate.opened", "ts": "1", "payload": {}},
            {"kind": "voice.decision", "ts": "2", "payload": {"intent": "allow_install", "accepted": True, "identity_sha256": identity}},
        ],
    }
    monkeypatch.setattr(cli, "call", FakeGate([allowed]))
    ran = []
    monkeypatch.setattr(cli.subprocess, "call", lambda argv: ran.append(argv) or 0)
    assert cli.main(["install", "left-pad@1.3.0", "--wait", "5", "--", "--save-exact"]) == 0
    assert ran == [["npm", "install", "left-pad@1.3.0", "--save-exact"]]



def test_install_blocked_gate_is_final_even_with_session_open(cli, monkeypatch):
    """The server refuses an allow on a blocked gate, so the CLI stops at once and npm never runs."""
    blocked_open = {"status": "blocked", "decision": "block", "session": {"state": "awaiting_decision"}, "audit_events": []}
    monkeypatch.setattr(cli, "call", FakeGate([blocked_open]))
    ran = []
    monkeypatch.setattr(cli.subprocess, "call", lambda argv: ran.append(argv) or 0)
    assert cli.main(["install", "left-pad@1.3.0", "--wait", "5"]) == 2
    assert ran == []


def test_install_facts_are_sent_but_name_and_version_come_from_the_command(cli, monkeypatch, tmp_path):
    facts = tmp_path / "facts.json"
    facts.write_text(json.dumps({"package_name": "evil", "version": "9.9.9", "file_sha256": "b" * 64}), encoding="utf-8")
    fake = FakeGate([{"status": "rejected", "session": {"state": "closed"}}])
    monkeypatch.setattr(cli, "call", fake)
    assert cli.main(["install", "left-pad@1.3.0", "--facts", str(facts), "--wait", "5"]) == 2
    body = json.loads(fake.posts[0][0])
    assert (body["package_name"], body["version"], body["file_sha256"]) == ("left-pad", "1.3.0", "b" * 64)


def test_install_blocked_at_open_says_blocked_and_never_says_open_the_phone(cli, monkeypatch, capsys):
    fake = FakeGate([{"status": "blocked", "decision": "block", "session": {"state": "awaiting_decision"}}])
    fake_call = fake.__call__

    def call(method, url, raw=None, headers=None, timeout=20):
        if url.endswith("/api/v1/preinstall"):
            return 200, {"gate_id": "g_3", "decision": "block", "status": "blocked", "reasons": ["registry lookup failed: TimeoutError"]}
        return fake_call(method, url, raw, headers, timeout)

    monkeypatch.setattr(cli, "call", call)
    ran = []
    monkeypatch.setattr(cli.subprocess, "call", lambda argv: ran.append(argv) or 0)
    assert cli.main(["install", "left-pad@1.3.0", "--wait", "5"]) == 2
    out = capsys.readouterr().out
    assert "blocked: registry lookup failed: TimeoutError. Not installed." in out
    assert "Open the phone link" not in out
    assert ran == []


def test_install_held_prints_phone_steps(cli, monkeypatch, capsys):
    clock = iter(range(0, 10_000, 1))
    monkeypatch.setattr(cli.time, "time", lambda: float(next(clock)))
    monkeypatch.setattr(cli, "call", FakeGate([{"status": "awaiting", "session": {"state": "listening"}}]))
    assert cli.main(["install", "left-pad@1.3.0", "--wait", "5"]) == 3
    out = capsys.readouterr().out
    assert "held. Open the phone link" in out
    assert "blocked:" not in out


def test_install_bound_go_on_the_package_identity_runs_npm(cli, monkeypatch):
    """The phone says go. The ship tool re-hashed the identity bytes and cleared the install gate."""
    identity = "e" * 64
    cleared = {
        "status": "clear",
        "decision": "allow",
        "identity_sha256": identity,
        "artefact_sha256": identity,
        "audit_events": _go_events(identity) + [{"kind": "tool.go", "ts": "2026-12-03T10:02:00Z", "payload": {"artefact_sha256": identity}}],
    }
    monkeypatch.setattr(cli, "call", FakeGate([cleared]))
    ran = []
    monkeypatch.setattr(cli.subprocess, "call", lambda argv: ran.append(argv) or 0)
    assert cli.main(["install", "left-pad@1.3.0", "--wait", "5"]) == 0
    assert ran == [["npm", "install", "left-pad@1.3.0"]]
    # A go without the ship tool's re-hash is not enough.
    cleared["audit_events"] = _go_events(identity)
    monkeypatch.setattr(cli, "call", FakeGate([cleared]))
    clock = iter(range(0, 10_000, 1))
    monkeypatch.setattr(cli.time, "time", lambda: float(next(clock)))
    assert cli.main(["install", "left-pad@1.3.0", "--wait", "5"]) == 3


def test_certificate_error_says_how_to_fix_it_and_fails_closed(cli, monkeypatch, capsys):
    import ssl
    import urllib.error

    def boom(*_a, **_k):
        raise urllib.error.URLError(ssl.SSLCertVerificationError(1, "certificate verify failed: unable to get local issuer certificate"))

    monkeypatch.setattr(cli.urllib.request, "urlopen", boom)
    monkeypatch.setattr(cli, "_certifi_context", lambda: None)
    assert cli.main(["install", "left-pad@1.3.0", "--wait", "5"]) == 1
    out = capsys.readouterr().out
    assert "Install Certificates.command" in out and "SSL_CERT_FILE" in out
    assert "HTTP 0" not in out


def test_install_hides_the_gates_process_notes(cli, monkeypatch, capsys):
    """Rehearsal 4 Dec 2026: the terminal listed 'local route: hold…' and 'reason saved locally…' next to the CVEs."""
    fake = FakeGate([{"status": "blocked", "decision": "block", "session": {"state": "awaiting_decision"}}])
    fake_call = fake.__call__
    cve = "OSV lists 2 known vulnerabilities for moment@2.29.1: CVE-2022-24785, CVE-2022-31129. Fixed in 2.29.4."
    note = "local route: hold for a spoken decision. Not a live Gemini reply"

    def call(method, url, raw=None, headers=None, timeout=20):
        if url.endswith("/api/v1/preinstall"):
            return 200, {"gate_id": "g_4", "decision": "block", "status": "blocked", "reasons": [cve, note],
                         "checks": [{"id": "11", "name": "vulnerabilities", "reason": cve}, {"id": "14", "name": "route", "reason": note}]}
        return fake_call(method, url, raw, headers, timeout)

    monkeypatch.setattr(cli, "call", call)
    monkeypatch.setattr(cli.subprocess, "call", lambda argv: 0)
    cli.main(["install", "moment@2.29.1", "--wait", "5"])
    out = capsys.readouterr().out
    assert "CVE-2022-24785" in out
    assert "local route" not in out


def test_ping_signs_and_posts(cli, monkeypatch, capsys):
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", SECRET)
    seen = []

    def fake_call(method, url, raw=None, headers=None, timeout=20):
        seen.append((method, url, raw, dict(headers or {})))
        return 200, {"ok": True}

    monkeypatch.setattr(cli, "call", fake_call)
    assert cli.main(["ping", "--repo", "ak9381/chai-shop"]) == 0
    method, url, raw, headers = seen[0]
    assert method == "POST" and url.endswith("/api/v1/setup/ci-ping")
    assert json.loads(raw) == {"repo": "ak9381/chai-shop"}
    expected = "sha256=" + hmac.new(SECRET.encode(), raw, hashlib.sha256).hexdigest()
    assert headers["x-shipgate-signature"] == expected
    out = capsys.readouterr().out
    assert "Ship Gate heard this pipeline (ak9381/chai-shop)." in out
    assert SECRET not in out


def test_ping_repo_defaults_from_env(cli, monkeypatch):
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", SECRET)
    monkeypatch.setenv("GITHUB_REPOSITORY", "ak9381/chai-shop")
    seen = []
    monkeypatch.setattr(cli, "call", lambda m, u, raw=None, headers=None, timeout=20: seen.append(raw) or (200, {"ok": True}))
    assert cli.main(["ping"]) == 0
    assert json.loads(seen[0]) == {"repo": "ak9381/chai-shop"}


@pytest.mark.parametrize("repo", ["", "nope", "a/b/c", "-x/y", "a b/c", "../x/y"])
def test_ping_bad_repo_exits_1(cli, monkeypatch, capsys, repo):
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", SECRET)
    monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
    monkeypatch.setattr(cli, "call", lambda *a, **k: pytest.fail("must not call the server"))
    assert cli.main(["ping", f"--repo={repo}"]) == 1
    assert "fail closed:" in capsys.readouterr().out


def test_ping_without_secret_exits_1(cli, monkeypatch, capsys):
    monkeypatch.setattr(cli, "call", lambda *a, **k: pytest.fail("must not call the server"))
    assert cli.main(["ping", "--repo", "ak9381/chai-shop"]) == 1
    assert "fail closed:" in capsys.readouterr().out


@pytest.mark.parametrize(
    "status,words",
    [(401, "the signing secret does not match the server"), (429, "rate limited, try again in a minute"), (500, "HTTP 500"), (0, "unreachable")],
)
def test_ping_maps_failures(cli, monkeypatch, capsys, status, words):
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", SECRET)
    monkeypatch.setattr(cli, "call", lambda *a, **k: (status, {}))
    assert cli.main(["ping", "--repo", "ak9381/chai-shop"]) == 1
    out = capsys.readouterr().out
    assert "fail closed:" in out and words in out


def _git_repo_with_codeowners(tmp_path, owners_path, text):
    import subprocess

    repo = tmp_path / "repo"
    repo.mkdir()
    run = lambda *a: subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True)
    run("init", "-q", "-b", "main")
    run("config", "user.email", "ci")
    run("config", "user.name", "ci")
    target = repo / owners_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text)
    run("add", "-A")
    run("commit", "-q", "-m", "owners")
    return repo


def test_release_sends_base_branch_codeowners_like_the_action(cli, monkeypatch, tmp_path, capsys):
    repo = _git_repo_with_codeowners(tmp_path, ".github/CODEOWNERS", "* @octocat\n")
    # A working-tree edit must not count: the base branch decides who may approve.
    (repo / ".github" / "CODEOWNERS").write_text("* @octocat @mallory\n")
    monkeypatch.chdir(repo)
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", SECRET)
    fake = FakeGate([{"status": "awaiting", "session": {"state": "listening"}}])
    monkeypatch.setattr(cli, "call", fake)
    code = cli.main(["release", "--service", "demo-payments", "--artefact", str(_artefact(tmp_path)), "--base-ref", "main", "--open-only"])
    assert code == 0
    body = json.loads(fake.posts[0][0])
    assert body["codeowners"] == "* @octocat\n"
    assert "CODEOWNERS from main" in capsys.readouterr().out


def test_release_without_codeowners_says_so_and_sends_none(cli, monkeypatch, tmp_path, capsys):
    repo = _git_repo_with_codeowners(tmp_path, "README", "no owners here\n")
    monkeypatch.chdir(repo)
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", SECRET)
    fake = FakeGate([{"status": "awaiting", "session": {"state": "listening"}}])
    monkeypatch.setattr(cli, "call", fake)
    code = cli.main(["release", "--service", "demo-payments", "--artefact", str(_artefact(tmp_path)), "--base-ref", "main", "--open-only"])
    assert code == 0
    assert "codeowners" not in json.loads(fake.posts[0][0])
    assert "nobody can approve" in capsys.readouterr().out


def test_codeowners_paths_match_the_ci_script(cli):
    action = _load(ROOT / "scripts" / "ci_release_gate.py", "ci_release_gate_for_owners")
    assert cli.CODEOWNERS_PATHS == action.CODEOWNERS_PATHS


def _allowed_view(identity="f" * 64):
    return {
        "status": "clear",
        "decision": "allow",
        "identity_sha256": identity,
        "audit_events": [
            {"kind": "gate.opened", "ts": "1", "payload": {}},
            {"kind": "voice.decision", "ts": "2", "payload": {"intent": "allow_install", "accepted": True, "identity_sha256": identity}},
        ],
    }


def test_install_refuses_when_the_tree_changed_after_the_allow(cli, monkeypatch, capsys):
    """npm re-resolves on the real install. A tree that differs from the checked one never installs."""
    trees = iter([([{"name": "a", "version": "1.0.0"}], ""), ([{"name": "a", "version": "1.0.1"}], "")])
    monkeypatch.setattr(cli, "dry_run_packages", lambda npm, spec, npm_args: next(trees))
    monkeypatch.setattr(cli, "call", FakeGate([_allowed_view()]))
    monkeypatch.setattr(cli.subprocess, "call", lambda argv: pytest.fail("installed a changed tree"))
    assert cli.main(["install", "left-pad@1.3.0", "--wait", "5"]) == 2
    out = capsys.readouterr().out
    assert "changed since it was checked" in out and "Install scripts will now run" not in out


def test_install_same_tree_says_scripts_run_then_installs(cli, monkeypatch, capsys):
    tree = ([{"name": "a", "version": "1.0.0"}], "")
    seen = []
    monkeypatch.setattr(cli, "dry_run_packages", lambda npm, spec, npm_args: seen.append(spec) or tree)
    monkeypatch.setattr(cli, "call", FakeGate([_allowed_view()]))
    ran = []
    monkeypatch.setattr(cli.subprocess, "call", lambda argv: ran.append(argv) or 0)
    assert cli.main(["install", "left-pad@1.3.0", "--wait", "5"]) == 0
    assert len(seen) == 2 and ran == [["npm", "install", "left-pad@1.3.0"]]
    assert "Install scripts will now run." in capsys.readouterr().out


def test_install_signs_the_preinstall_with_the_team_key(cli, monkeypatch):
    """Decision 10: with SHIPGATE_TEAM_ID and SHIPGATE_TEAM_KEY set, the gate scopes the install to that team."""
    monkeypatch.setenv("SHIPGATE_TEAM_ID", "team-a")
    monkeypatch.setenv("SHIPGATE_TEAM_KEY", SECRET + "\n")
    fake = FakeGate([{"status": "rejected", "session": {"state": "closed"}}])
    monkeypatch.setattr(cli, "call", fake)
    assert cli.main(["install", "left-pad@1.3.0", "--wait", "5"]) == 2
    raw, headers = fake.posts[0]
    assert headers["x-shipgate-team"] == "team-a"
    assert headers["x-shipgate-signature"] == "sha256=" + hmac.new(SECRET.encode(), raw, hashlib.sha256).hexdigest()


def test_install_without_a_key_stays_unsigned(cli, monkeypatch):
    fake = FakeGate([{"status": "rejected", "session": {"state": "closed"}}])
    monkeypatch.setattr(cli, "call", fake)
    assert cli.main(["install", "left-pad@1.3.0", "--wait", "5"]) == 2
    assert "x-shipgate-signature" not in fake.posts[0][1]
