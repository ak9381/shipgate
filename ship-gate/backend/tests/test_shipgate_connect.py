"""ship-gate/scripts/shipgate_connect.py. No network and no real gh: both go through fakes.

It checks before it changes, never pushes to the default branch, sends the key to gh on stdin only
(never argv, never printed), is idempotent, fails closed, and --dry-run changes nothing.
"""

import base64
import hashlib
import importlib.util
import io
import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SECRET = "k" * 48 + "-not-a-real-key"
DEVICE_KEY = "d" * 40
API = "https://gate.example.test"
REPO = "example-org/demo-payments"
TRIAL_TEAM = "trial-1999999999-0123abcd-a1b2c3"
TRIAL_KEY = "t" * 64


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeGh:
    """Answers gh calls like a repo with no Ship Gate setup yet. Records every call."""

    def __init__(self, permission="ADMIN", workflow_on_default=None, secret_on_repo=False, open_pr="", fail=None, auth_ok=True, codeowners=None):
        self.codeowners = codeowners
        self.calls: list[tuple[list[str], str | None]] = []
        self.permission = permission
        self.workflow_on_default = workflow_on_default
        self.secret_on_repo = secret_on_repo
        self.open_pr = open_pr
        self.fail = fail or set()
        self.auth_ok = auth_ok
        self.variables: dict[str, str] = {}

    def __call__(self, args, input_text=None):
        self.calls.append((list(args), input_text))
        a = args

        def done(out="", rc=0, err=""):
            return subprocess.CompletedProcess(["gh", *a], rc, out, err)

        if a[0] == "--version":
            return done("gh version 2.0.0\n")
        if a[:2] == ["auth", "status"]:
            return done("", 0, "Token scopes: 'gist', 'read:org', 'repo', 'workflow'\n") if self.auth_ok else done("", 1, "not logged in")
        if a[:2] == ["repo", "view"]:
            return done(json.dumps({"nameWithOwner": REPO, "defaultBranchRef": {"name": "main"}, "viewerPermission": self.permission}))
        if a[:2] == ["secret", "list"]:
            return done(json.dumps([{"name": "SHIPGATE_CI_HMAC_SECRET"}] if self.secret_on_repo else []))
        if a[:2] == ["secret", "set"]:
            return done("", 1, "HTTP 403") if "secret" in self.fail else done()
        if a[:2] == ["variable", "list"]:
            return done(json.dumps([{"name": k, "value": v} for k, v in self.variables.items()]))
        if a[:2] == ["variable", "set"]:
            if "variable" in self.fail:
                return done("", 1, "HTTP 403")
            self.variables[a[2]] = a[a.index("--body") + 1]
            return done()
        if a[:2] == ["pr", "list"]:
            return done(json.dumps([{"url": self.open_pr}] if self.open_pr else []))
        if a[:2] == ["pr", "create"]:
            return done("", 1, "pr refused") if "pr" in self.fail else done("https://github.com/example-org/demo-payments/pull/7\n")
        if a[:2] == ["api", "user"]:
            return done("alice\n")
        if a[0] == "api":
            path = next(x for x in a[1:] if x.startswith("repos/"))
            if "-X" in a:
                if "PUT" in a and "put" in self.fail:
                    return done("", 1, "HTTP 422")
                return done("{}")
            if "/git/ref/heads/main" in path:
                return done("a" * 40 + "\n")
            if "/git/ref/heads/" in path:
                return done("", 1, "HTTP 404")
            if "/contents/.github/CODEOWNERS?ref=" in path and self.codeowners is not None:
                return done(json.dumps({"type": "file", "content": base64.b64encode(self.codeowners.encode()).decode(), "sha": "c" * 40}))
            if "/contents/.github/workflows/ship-gate-release.yml?ref=main" in path and self.workflow_on_default is not None:
                content = base64.b64encode(self.workflow_on_default.encode()).decode()
                return done(json.dumps({"type": "file", "content": content, "sha": "b" * 40}))
            return done("", 1, "HTTP 404")
        raise AssertionError(f"unexpected gh call {a}")

    def argv_text(self) -> str:
        return "\n".join(" ".join(args) for args, _ in self.calls)

    def changed(self) -> list[list[str]]:
        writes = []
        for args, _ in self.calls:
            if args[:2] in (["secret", "set"], ["variable", "set"], ["pr", "create"]) or (args[0] == "api" and "-X" in args):
                writes.append(args)
        return writes


class FakeHttp:
    def __init__(self, health=200, probe=400, pair=(200, {"ok": True, "code": "123456", "principal": "alice", "expires_in_s": 600}), trial_enabled=False):
        self.calls = []
        self.health, self.probe, self.pair, self.trial_enabled = health, probe, pair, trial_enabled

    def __call__(self, method, url, raw=None, headers=None, timeout=20):
        self.calls.append((method, url, raw, headers or {}))
        if url.endswith("/api/v1/health"):
            return (self.health, {"ok": self.health == 200, "provider_label": "fake-LLM", "trial_enabled": self.trial_enabled})
        if url.endswith("/api/v1/trial"):
            asked = json.loads(raw)
            return (200, {"ok": True, "team_id": TRIAL_TEAM, "key": TRIAL_KEY, "code": "654321", "principal": asked["handle"],
                          "repo": asked["repo"], "code_expires_in_s": 600, "api_url": API})
        if url.endswith("/api/v1/ci/webhook"):
            return (self.probe, {"detail": "fail closed: bad webhook" if self.probe == 400 else "fail closed: bad signature"})
        if url.endswith("/api/v1/devices/code"):
            return self.pair
        raise AssertionError(url)


@pytest.fixture()
def connect(monkeypatch):
    module = _load(ROOT / "scripts" / "shipgate_connect.py", "shipgate_connect_under_test")
    for key in ("SHIPGATE_CI_HMAC_SECRET", "SHIPGATE_TEAM_KEY", "SHIPGATE_DEVICE_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("SHIPGATE_API_URL", API)
    return module


def run(module, monkeypatch, capsys, argv, gh=None, http=None, stdin=""):
    gh = gh or FakeGh()
    http = http or FakeHttp()
    monkeypatch.setattr(module, "gh", gh)
    monkeypatch.setattr(module.cli, "call", http)
    code = module.main(argv, stdin=io.StringIO(stdin))
    return code, capsys.readouterr().out, gh, http


def test_dry_run_checks_but_changes_nothing(connect, monkeypatch, capsys):
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", SECRET)
    code, out, gh, http = run(connect, monkeypatch, capsys, ["--repo", REPO, "--dry-run"])
    assert code == 0
    assert gh.changed() == []
    assert "would create branch shipgate/connect from main" in out
    assert "would set variable SHIPGATE_API_URL" in out
    assert "would set secret SHIPGATE_CI_HMAC_SECRET" in out
    assert "nothing changed" in out
    assert SECRET not in out
    # The read-only checks did run: health and the signed probe.
    assert [c[1] for c in http.calls] == [f"{API}/api/v1/health", f"{API}/api/v1/ci/webhook"]


def test_pr_path_opens_a_pull_request_and_never_touches_the_default_branch(connect, monkeypatch, capsys):
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", SECRET)
    code, out, gh, _ = run(connect, monkeypatch, capsys, ["--repo", REPO, "--service", "demo-payments"])
    assert code == 0, out
    puts = [args for args in gh.changed() if args[0] == "api" and "PUT" in args]
    assert len(puts) == 2 and all("branch=shipgate/connect" in put for put in puts)
    content = next(x for x in puts[0] if x.startswith("content="))[len("content="):]
    owners = base64.b64decode(next(x for x in puts[1] if x.startswith("content="))[len("content="):]).decode()
    assert "repos/example-org/demo-payments/contents/.github/CODEOWNERS" in puts[1]
    assert ".github/workflows/ship-gate-release.yml @alice" in owners and "__SHIPGATE_" not in owners
    workflow = base64.b64decode(content).decode()
    assert f"gate-action@{connect.ACTION_SHA}" in workflow
    assert "service: demo-payments" in workflow and "__SHIPGATE_" not in workflow
    assert not any("branch=main" in x for args in gh.changed() for x in args)
    pr = next(args for args in gh.changed() if args[:2] == ["pr", "create"])
    assert pr[pr.index("--base") + 1] == "main" and pr[pr.index("--head") + 1] == "shipgate/connect"
    assert "pull/7" in out
    assert gh.variables == {"SHIPGATE_API_URL": API}


def test_secret_goes_on_stdin_only_and_is_never_printed(connect, monkeypatch, capsys):
    code, out, gh, http = run(connect, monkeypatch, capsys, ["--repo", REPO, "--secret-stdin", "--skip-workflow"], stdin=SECRET + "\n")
    assert code == 0, out
    assert SECRET not in gh.argv_text()
    assert SECRET not in out
    sets = [(args, given) for args, given in gh.calls if args[:2] == ["secret", "set"]]
    assert sets == [(["secret", "set", "SHIPGATE_CI_HMAC_SECRET", "--repo", REPO], SECRET)]
    # The probe was signed with that key, and the key itself never went over HTTP.
    _m, _u, raw, headers = http.calls[1]
    assert headers["x-shipgate-signature"] == connect.cli.sign(SECRET, raw)
    assert SECRET.encode() not in raw


def test_team_key_sets_team_variable_and_team_secret(connect, monkeypatch, capsys):
    monkeypatch.setenv("SHIPGATE_TEAM_KEY", SECRET)
    code, out, gh, http = run(connect, monkeypatch, capsys, ["--repo", REPO, "--team-id", "payments", "--skip-workflow"])
    assert code == 0, out
    assert gh.variables == {"SHIPGATE_API_URL": API, "SHIPGATE_TEAM_ID": "payments"}
    assert any(args[:3] == ["secret", "set", "SHIPGATE_TEAM_KEY"] for args, _ in gh.calls)
    assert http.calls[1][3]["x-shipgate-team"] == "payments"


def test_idempotent_second_run_changes_nothing(connect, monkeypatch, capsys):
    wanted = connect.render_workflow("demo-payments", "dist/demo-payments.tgz",
                                     'git archive --format=tar.gz --prefix=package/ -o "dist/demo-payments.tgz" HEAD', connect.ACTION_SHA)
    gh = FakeGh(workflow_on_default=wanted, secret_on_repo=True)
    gh.variables = {"SHIPGATE_API_URL": API}
    code, out, gh, http = run(connect, monkeypatch, capsys, ["--repo", REPO], gh=gh)
    assert code == 0, out
    assert gh.changed() == []
    assert "already on main" in out and "variable SHIPGATE_API_URL already set" in out
    assert "keeping it (not checked against the server)" in out
    assert len(http.calls) == 1  # health only: no key to probe with


def test_a_different_workflow_on_default_is_not_overwritten(connect, monkeypatch, capsys):
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", SECRET)
    gh = FakeGh(workflow_on_default="name: mine\n")
    code, out, gh, _ = run(connect, monkeypatch, capsys, ["--repo", REPO], gh=gh)
    assert code == 0
    assert not any(args[0] == "api" and "-X" in args for args in gh.changed())
    assert not any(args[:2] == ["pr", "create"] for args in gh.changed())
    assert "left as is" in out


def test_open_pull_request_is_reused(connect, monkeypatch, capsys):
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", SECRET)
    gh = FakeGh(open_pr="https://github.com/example-org/demo-payments/pull/3")
    code, out, gh, _ = run(connect, monkeypatch, capsys, ["--repo", REPO], gh=gh)
    assert code == 0
    assert not any(args[:2] == ["pr", "create"] for args in gh.changed())
    assert "pull request already open" in out


def test_pairing_prints_code_and_phone_url_never_the_device_key(connect, monkeypatch, capsys):
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", SECRET)
    monkeypatch.setenv("SHIPGATE_DEVICE_KEY", DEVICE_KEY)
    code, out, gh, http = run(connect, monkeypatch, capsys, ["--repo", REPO, "--skip-workflow", "--pair", "@Alice"])
    assert code == 0, out
    assert "pairing code for alice: 123456" in out
    assert f"{API}/phone" in out
    assert DEVICE_KEY not in out and DEVICE_KEY not in gh.argv_text()
    _m, url, raw, _h = http.calls[-1]
    body = json.loads(raw)
    auth = _load(ROOT / "backend" / "shipgate" / "device_auth.py", "device_auth_for_connect_test")
    assert body["principal"] == "Alice" and body["proof"] == auth.proof("Alice", body["ts"], key=DEVICE_KEY.encode())
    assert DEVICE_KEY.encode() not in raw
    assert "Add @Alice to .github/CODEOWNERS on main" in out


def test_pairing_dry_run_mints_nothing(connect, monkeypatch, capsys):
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", SECRET)
    monkeypatch.setenv("SHIPGATE_DEVICE_KEY", DEVICE_KEY)
    code, out, _gh, http = run(connect, monkeypatch, capsys, ["--repo", REPO, "--dry-run", "--pair", "alice"])
    assert code == 0
    assert not any(c[1].endswith("/devices/code") for c in http.calls)
    assert "would mint a 6-digit pairing code for alice" in out


def test_pairing_off_on_server_fails_closed(connect, monkeypatch, capsys):
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", SECRET)
    monkeypatch.setenv("SHIPGATE_DEVICE_KEY", DEVICE_KEY)
    http = FakeHttp(pair=(404, {"ok": False, "reason": "pairing is off"}))
    code, out, _gh, _ = run(connect, monkeypatch, capsys, ["--repo", REPO, "--skip-workflow", "--pair", "alice"], http=http)
    assert code == connect.CHECK_FAILED
    assert "pairing is off on the server" in out


def test_pair_without_device_key_stops_before_any_call(connect, monkeypatch, capsys):
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", SECRET)
    code, out, gh, http = run(connect, monkeypatch, capsys, ["--repo", REPO, "--pair", "alice"])
    assert code == connect.SETUP
    assert gh.calls == [] and http.calls == []


@pytest.mark.parametrize(
    "argv, expected",
    [
        (["--repo", "not a repo"], 1),
        (["--repo", REPO, "--action-sha", "main"], 1),
        (["--repo", REPO, "--branch", "main"], 1),
        (["--repo", REPO, "--api-url", "http://gate.example.test"], 1),
        (["--repo", REPO, "--artefact", "../x.tgz"], 1),
    ],
)
def test_bad_arguments_fail_closed(connect, monkeypatch, capsys, argv, expected):
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", SECRET)
    code, _out, gh, _ = run(connect, monkeypatch, capsys, argv)
    assert code == expected
    assert gh.changed() == []


def test_signed_out_gh_stops(connect, monkeypatch, capsys):
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", SECRET)
    code, out, gh, _ = run(connect, monkeypatch, capsys, ["--repo", REPO], gh=FakeGh(auth_ok=False))
    assert code == connect.SETUP and "gh auth login" in out
    assert gh.changed() == []


def test_missing_gh_stops(connect, monkeypatch, capsys):
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", SECRET)

    def missing(args, input_text=None):
        raise FileNotFoundError("gh")

    monkeypatch.setattr(connect, "gh", missing)
    monkeypatch.setattr(connect.cli, "call", FakeHttp())
    assert connect.main(["--repo", REPO], stdin=io.StringIO("")) == connect.SETUP
    assert "not installed" in capsys.readouterr().out


def test_write_access_cannot_set_secrets(connect, monkeypatch, capsys):
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", SECRET)
    code, out, gh, _ = run(connect, monkeypatch, capsys, ["--repo", REPO], gh=FakeGh(permission="WRITE"))
    assert code == connect.SETUP and "needs admin" in out
    assert gh.changed() == []


def test_unhealthy_gate_changes_nothing(connect, monkeypatch, capsys):
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", SECRET)
    code, out, gh, _ = run(connect, monkeypatch, capsys, ["--repo", REPO], http=FakeHttp(health=503))
    assert code == connect.CHECK_FAILED and "/api/v1/health" in out
    assert gh.changed() == []


def test_key_mismatch_changes_nothing(connect, monkeypatch, capsys):
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", SECRET)
    code, out, gh, _ = run(connect, monkeypatch, capsys, ["--repo", REPO], http=FakeHttp(probe=401))
    assert code == connect.CHECK_FAILED
    assert "server must hold the same key" in out and SECRET not in out
    assert gh.changed() == []


def test_no_key_anywhere_stops(connect, monkeypatch, capsys):
    code, out, gh, _ = run(connect, monkeypatch, capsys, ["--repo", REPO])
    assert code == connect.SETUP and "no signing key" in out
    assert gh.changed() == []


def test_failed_change_exits_3_and_rerun_is_safe(connect, monkeypatch, capsys):
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", SECRET)
    code, out, gh, _ = run(connect, monkeypatch, capsys, ["--repo", REPO], gh=FakeGh(fail={"put"}))
    assert code == connect.PARTIAL
    assert "re-running is safe" in out
    # Stops before the variable and secret once a change failed.
    assert not any(args[:2] in (["variable", "set"], ["secret", "set"]) for args in gh.changed())


def test_secret_set_failure_is_partial_and_quiet(connect, monkeypatch, capsys):
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", SECRET)
    code, out, _gh, _ = run(connect, monkeypatch, capsys, ["--repo", REPO, "--skip-workflow"], gh=FakeGh(fail={"secret"}))
    assert code == connect.PARTIAL and SECRET not in out


def test_template_and_examples_carry_no_secret_and_use_real_cli_flags():
    cli = _load(ROOT / "cli" / "shipgate.py", "shipgate_cli_for_examples")
    flags = set()
    for action in cli.build_parser()._subparsers._group_actions[0].choices["release"]._actions:
        flags.update(action.option_strings)
    for path in (ROOT / "examples").rglob("*"):
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        assert "BEGIN PRIVATE KEY" not in text and "ghp_" not in text
        for line in text.splitlines():
            if "shipgate.py release" in line or "shipgate release" in line:
                for word in line.split():
                    if word.startswith("--"):
                        assert word.rstrip("'\"\\;") in flags, (path.name, word)


def test_cli_hands_connect_to_the_script(monkeypatch, capsys):
    cli = _load(ROOT / "cli" / "shipgate.py", "shipgate_cli_connect_hook")
    with pytest.raises(SystemExit) as stop:
        cli.main(["connect", "--help"])
    assert stop.value.code == 0
    assert "--repo" in capsys.readouterr().out


def test_action_sha_override_is_pinned_in_the_rendered_workflow(connect):
    other = "f" * 40
    text = connect.render_workflow("svc", "dist/svc.tgz", "make", other)
    assert f"gate-action@{other}" in text and connect.ACTION_SHA not in text
    assert "__SHIPGATE_" not in text


# ---------------------------------------------------------------- connect from a link, with no checkout


@pytest.mark.parametrize("given", [
    "https://github.com/example-org/demo-payments", "https://github.com/example-org/demo-payments/",
    "https://github.com/example-org/demo-payments.git", "http://www.github.com/example-org/demo-payments",
    "github.com/example-org/demo-payments", "example-org/demo-payments", "git@github.com:example-org/demo-payments.git",
])
def test_repo_links_parse_to_owner_and_name(connect, given):
    assert connect.parse_repo(given) == REPO


@pytest.mark.parametrize("given", [
    "", "owner/repo;rm -rf ~", "owner/repo rm", "owner/../x", "owner/..", "-owner/repo", "owner/repo/extra",
    "https://gitlab.com/owner/repo", "https://github.com.evil.test/owner/repo", "https://github.com/owner",
    "git@evil.test:owner/repo.git", "owner/re$po", "owner/repo\nx", "a" * 40 + "/repo", "$(id)/repo",
])
def test_bad_repo_links_are_refused(connect, given):
    assert connect.parse_repo(given) is None


def test_link_with_injection_stops_before_any_call(connect, monkeypatch, capsys):
    gh = FakeGh()
    code, out, gh, http = run(connect, monkeypatch, capsys, ["https://github.com/owner/repo;rm", "--dry-run"], gh=gh)
    assert code == 1 and gh.calls == [] and http.calls == []


def test_dry_run_trial_mints_nothing_and_changes_nothing(connect, monkeypatch, capsys):
    http = FakeHttp(trial_enabled=True)
    code, out, gh, http = run(connect, monkeypatch, capsys, [f"https://github.com/{REPO}", "--dry-run"], http=http)
    assert code == 0, out
    assert gh.changed() == []
    assert not any(c[1].endswith("/api/v1/trial") for c in http.calls)
    assert "would ask the gate for a 24 hour trial key" in out
    assert "would set secret SHIPGATE_TEAM_KEY" in out


def test_trial_key_goes_to_gh_on_stdin_and_the_code_is_printed(connect, monkeypatch, capsys):
    code, out, gh, http = run(connect, monkeypatch, capsys, [REPO, "--trial"], http=FakeHttp(trial_enabled=True))
    assert code == 0, out
    assert TRIAL_KEY not in gh.argv_text() and TRIAL_KEY not in out
    assert [(a, given) for a, given in gh.calls if a[:2] == ["secret", "set"]] == [
        (["secret", "set", "SHIPGATE_TEAM_KEY", "--repo", REPO], TRIAL_KEY)
    ]
    assert gh.variables == {"SHIPGATE_API_URL": API, "SHIPGATE_TEAM_ID": TRIAL_TEAM}
    asked = next(json.loads(c[2]) for c in http.calls if c[1].endswith("/api/v1/trial"))
    assert asked == {"handle": "alice", "repo": REPO}
    assert "654321" in out and f"{API}/phone" in out
    # A trial key was just issued by this gate: no signed probe.
    assert not any(c[1].endswith("/api/v1/ci/webhook") for c in http.calls)


def test_without_a_checkout_the_templates_come_from_the_gate(connect, monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(connect, "TEMPLATE", tmp_path / "missing.yml")
    monkeypatch.setattr(connect, "OWNERS_TEMPLATE", tmp_path / "missing")
    served = {
        "/install/templates/ship-gate-release.yml": (ROOT / "examples" / "github-actions" / "ship-gate-release.yml").read_bytes(),
        "/install/templates/CODEOWNERS": (ROOT / "installer" / "CODEOWNERS").read_bytes(),
    }
    manifest = {"files": {k[len("/install/"):]: hashlib.sha256(v).hexdigest() for k, v in served.items()}}
    served["/install/manifest.json"] = json.dumps(manifest).encode()
    fetched = []

    def fetch(url, timeout=30):
        fetched.append(url)
        return (200, served[url[len(API):]]) if url[len(API):] in served else (404, b"")

    monkeypatch.setattr(connect.cli, "fetch", fetch)
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", SECRET)
    code, out, gh, _ = run(connect, monkeypatch, capsys, [REPO])
    assert code == 0, out
    assert set(fetched) == {API + p for p in served}


def _serve_templates(connect, monkeypatch, tmp_path, workflow: bytes, manifest_bytes: bytes | None = None):
    monkeypatch.setattr(connect, "TEMPLATE", tmp_path / "missing.yml")
    monkeypatch.setattr(connect, "OWNERS_TEMPLATE", tmp_path / "missing")
    owners = (ROOT / "installer" / "CODEOWNERS").read_bytes()
    files = {"templates/ship-gate-release.yml": manifest_bytes or workflow, "templates/CODEOWNERS": owners}
    served = {
        "/install/templates/ship-gate-release.yml": workflow,
        "/install/templates/CODEOWNERS": owners,
        "/install/manifest.json": json.dumps({"files": {k: hashlib.sha256(v).hexdigest() for k, v in files.items()}}).encode(),
    }
    monkeypatch.setattr(connect.cli, "fetch", lambda url, timeout=30: (200, served[url[len(API):]]))


@pytest.mark.parametrize("change", [
    lambda t: t.replace("actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683", "actions/checkout@v4"),
    lambda t: t.replace("gate-action@c4d22e2cbf2b5e459d5ce32d7c233e43d1b52853", "gate-action@main"),
    lambda t: t + "\n      - uses: evil/action@main\n",
])
def test_an_unpinned_gate_template_changes_nothing(connect, monkeypatch, capsys, tmp_path, change):
    good = (ROOT / "examples" / "github-actions" / "ship-gate-release.yml").read_text()
    _serve_templates(connect, monkeypatch, tmp_path, change(good).encode())
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", SECRET)
    code, out, gh, _ = run(connect, monkeypatch, capsys, [REPO])
    assert code == 2 and gh.changed() == [], out
    assert "pinned" in out


def test_a_template_that_does_not_match_the_manifest_changes_nothing(connect, monkeypatch, capsys, tmp_path):
    good = (ROOT / "examples" / "github-actions" / "ship-gate-release.yml").read_bytes()
    _serve_templates(connect, monkeypatch, tmp_path, good, manifest_bytes=good + b"#")
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", SECRET)
    code, out, gh, _ = run(connect, monkeypatch, capsys, [REPO])
    assert code == 2 and gh.changed() == [] and "manifest" in out


def test_dry_run_prints_the_workflow_and_codeowners_it_would_commit(connect, monkeypatch, capsys):
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", SECRET)
    code, out, gh, _ = run(connect, monkeypatch, capsys, [REPO, "--dry-run", "--service", "demo-payments"])
    assert code == 0 and gh.changed() == []
    assert "service: demo-payments" in out and f"gate-action@{connect.ACTION_SHA}" in out
    assert ".github/workflows/ship-gate-release.yml @alice" in out


@pytest.mark.parametrize("pattern", [
    "*", "/.github/", ".github/", ".github/workflows/", "*.yml", "/.github/workflows/*", "**/ship-gate-release.yml",
    "ship-gate-release.yml", "workflows/", ".github/**",
])
def test_a_rule_that_already_covers_the_workflow_is_left_alone(connect, monkeypatch, capsys, pattern):
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", SECRET)
    gh = FakeGh(codeowners=f"# owners\n{pattern} @strict-team\n")
    code, out, gh, _ = run(connect, monkeypatch, capsys, [REPO], gh=gh)
    assert code == 0, out
    assert not any("CODEOWNERS" in " ".join(args) for args in gh.changed() if args[0] == "api")
    pr = next(args for args in gh.changed() if args[:2] == ["pr", "create"])
    assert "CODEOWNERS names" not in pr[pr.index("--body") + 1]
    assert f"{pattern} @strict-team" in out and "@alice" in out


@pytest.mark.parametrize("pattern", ["/docs/", "*.md", "/src/**", "github/", "/workflows/"])
def test_a_rule_for_other_files_still_gets_the_line(connect, pattern):
    assert connect.owners_rules_for(f"{pattern} @x\n", connect.WORKFLOW_PATH) == []


def test_a_missing_template_on_the_gate_changes_nothing(connect, monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(connect, "TEMPLATE", tmp_path / "missing.yml")
    monkeypatch.setattr(connect.cli, "fetch", lambda url, timeout=30: (404, b""))
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", SECRET)
    code, out, gh, _ = run(connect, monkeypatch, capsys, [REPO])
    assert code == 2 and gh.changed() == []


def test_inline_pairing_proof_matches_the_server():
    import sys

    sys.path.insert(0, str(ROOT / "backend"))
    from shipgate import device_auth

    module = _load(ROOT / "scripts" / "shipgate_connect.py", "shipgate_connect_proof")
    assert module.pair_proof("@Alice", 1700000000, b"d" * 40) == device_auth.proof("@Alice", 1700000000, key=b"d" * 40)
