#!/usr/bin/env python3
"""Connect a GitHub repo to Ship Gate in one command. Python 3.10+, stdlib only, uses the `gh` CLI.

    shipgate connect https://github.com/owner/name --dry-run       (after the one-line installer)
    shipgate connect owner/name --trial                             (a 24 hour trial key from the gate)
    python ship-gate/scripts/shipgate_connect.py --repo owner/name [--pair <github-handle>]

The repo may be a GitHub link, owner/name or git@github.com:owner/name.git. The gate is --api-url, else
SHIPGATE_API_URL, else the one `shipgate setup` saved. The key is SHIPGATE_CI_HMAC_SECRET (or SHIPGATE_TEAM_KEY
with --team-id) from the environment, or stdin with --secret-stdin, or with --trial (or when the gate offers
trials and no key is set here and none is on the repo) a 24 hour trial key the gate issues for this repo.
Without a checkout of the Ship Gate repo, the workflow and CODEOWNERS templates come from the gate.

What it does, in order. Every check runs before any change, so a failed check changes nothing.
  1. Checks gh is installed and signed in, and that you can reach the repo (admin is needed to set
     Actions secrets and variables; write is enough for the pull request).
  2. Checks the gate answers GET /api/v1/health.
  3. Checks the signing key matches the server: it sends a signed, empty probe to the CI webhook.
     The server checks the signature before it reads the body, so 400 ("bad webhook") means the key
     matched and no gate was opened; 401 means the server holds a different key (or none).
     (A local gate with no secret set accepts any signature, so this check means something only
     against a deployed gate.)
  4. Opens a pull request on a new branch (default shipgate/connect) that adds
     .github/workflows/ship-gate-release.yml from ship-gate/examples/github-actions/, with the gate
     action pinned to a full commit SHA. It never pushes to the default branch.
  5. Sets the Actions variable SHIPGATE_API_URL and the secret SHIPGATE_CI_HMAC_SECRET (or, with
     --team-id or a trial, the variable SHIPGATE_TEAM_ID and the secret SHIPGATE_TEAM_KEY). The secret goes
     to `gh secret set` on stdin. It is never in argv, never printed, never logged.
  4b. In the same pull request, adds a CODEOWNERS line naming the approver (--pair, else your gh login)
     for the workflow file, unless CODEOWNERS already names them.
  6. A trial prints its pairing code. Else with --pair <handle>: mints a 6-digit pairing code the same way
     as mint_device_token.py (needs SHIPGATE_DEVICE_KEY in this shell; never printed). Both print the
     phone URL.
  7. Prints what it did and what is left.

Idempotent: a file, variable or open pull request that is already right is left alone. A different
ship-gate-release.yml already on the default branch is never overwritten. Re-running is safe.

--dry-run runs only the read-only checks (gh, repo, health, key probe, CODEOWNERS) and prints every
change it would make. It changes nothing on GitHub and mints no pairing code.

Exit codes:
  0  done: everything asked for is in place
  1  setup problem: bad arguments, gh missing or signed out, no repo access, no key to set
  2  a Ship Gate check failed: gate unreachable or unhealthy, key does not match, pairing refused
  3  a GitHub change failed part way; what was done is listed, and re-running is safe
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent
SHIP_GATE = HERE.parent
# In a checkout the templates are read from disk; installed (no checkout) they come from the gate.
TEMPLATE = SHIP_GATE / "examples" / "github-actions" / "ship-gate-release.yml"
OWNERS_TEMPLATE = SHIP_GATE / "installer" / "CODEOWNERS"
WORKFLOW_PATH = ".github/workflows/ship-gate-release.yml"
# The gate action commit this script pins by default (Chai Shop pins the same one). Override with --action-sha.
ACTION_SHA = "c4d22e2cbf2b5e459d5ce32d7c233e43d1b52853"
CODEOWNERS_PATHS = (".github/CODEOWNERS", "CODEOWNERS", "docs/CODEOWNERS")

OK, SETUP, CHECK_FAILED, PARTIAL = 0, 1, 2, 3

REPO_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}$")
HANDLE_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
SERVICE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")
TEAM_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")
BRANCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,100}$")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
ARTEFACT_RE = re.compile(r"^[A-Za-z0-9._/-]{1,200}$")


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# The generic CLI: same HTTP client (certifi retry), URL rules and HMAC signing as a release. Installed, it sits
# next to this file in ~/.shipgate/bin; in a checkout it is ship-gate/cli/shipgate.py.
_CLI = HERE / "shipgate.py" if (HERE / "shipgate.py").is_file() else SHIP_GATE / "cli" / "shipgate.py"
cli = _load(_CLI, "shipgate_cli_for_connect")


def parse_repo(text: str) -> str | None:
    """owner/name from a GitHub link, owner/name or git@github.com:owner/name.git. None for anything else."""
    text = (text or "").strip()
    for prefix in ("https://github.com/", "https://www.github.com/", "http://github.com/", "http://www.github.com/",
                   "github.com/", "www.github.com/", "git@github.com:"):
        if text.lower().startswith(prefix):
            text = text[len(prefix):]
            break
    text = text[:-1] if text.endswith("/") else text
    text = text[:-4] if text.endswith(".git") else text
    if not REPO_RE.fullmatch(text) or text.split("/", 1)[1] in {".", ".."}:
        return None
    return text


def template(api: str, local: Path, name: str) -> str | None:
    """A template from the checkout, else from the gate's /install/templates/, checked against the gate's
    /install/manifest.json. None when neither has it or the bytes do not match the manifest (fail closed)."""
    if local.is_file():
        return local.read_text(encoding="utf-8")
    status, body = cli.fetch(f"{api}/install/templates/{name}")
    listed, manifest = cli.fetch(f"{api}/install/manifest.json")
    if status != 200 or not body or listed != 200:
        return None
    try:
        want = str(json.loads(manifest)["files"][f"templates/{name}"])
        text = body.decode("utf-8")
    except (ValueError, KeyError, TypeError, UnicodeDecodeError):
        return None
    return text if hmac.compare_digest(hashlib.sha256(body).hexdigest(), want) else None


USES_RE = re.compile(r"""^\s*(?:-\s*)?uses:\s*['"]?([^\s'"#]+)""", re.M)


def unpinned(workflow: str, action_sha: str) -> str:
    """'' when the gate action is pinned to action_sha and every uses: is pinned to a full commit SHA, else why not."""
    if f"gate-action@{action_sha}" not in workflow:
        return f"the gate action is not pinned to {action_sha}"
    for ref in USES_RE.findall(workflow):
        if not re.search(r"@[0-9a-f]{40}$", ref):
            return f"{ref} is not pinned to a full commit SHA"
    return ""


def _owners_pattern(pattern: str) -> re.Pattern | None:
    """A CODEOWNERS pattern (gitignore rules) as a regex over paths, or None for one this cannot read."""
    body = pattern.strip("/")
    if not body:
        return None
    anchored = pattern.startswith("/") or "/" in body
    rx, i = "", 0
    while i < len(body):
        if body.startswith("**/", i):
            rx, i = rx + "(?:.*/)?", i + 3
        elif body.startswith("**", i):
            rx, i = rx + ".*", i + 2
        elif body[i] == "*":
            rx, i = rx + "[^/]*", i + 1
        elif body[i] == "?":
            rx, i = rx + "[^/]", i + 1
        else:
            rx, i = rx + re.escape(body[i]), i + 1
    return re.compile(("" if anchored else "(?:.*/)?") + rx)


def owners_rules_for(text: str, path: str) -> list[str]:
    """The CODEOWNERS lines whose pattern covers path (the file itself or a folder above it)."""
    parts = path.split("/")
    found = []
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        pattern = line.split()[0]
        rx = _owners_pattern(pattern)
        if rx is None:
            continue
        folders_only = pattern.endswith("/")
        for n in range(1, len(parts) + 1):
            if folders_only and n == len(parts):
                continue
            if rx.fullmatch("/".join(parts[:n])):
                found.append(line)
                break
    return found


def pair_proof(principal: str, ts: int, key: bytes) -> str:
    """Same as backend shipgate/device_auth.proof (a test keeps them equal), so no checkout is needed."""
    return hmac.new(key, f"pair-code.{principal.strip().lstrip('@').lower()}.{int(ts)}".encode(), hashlib.sha256).hexdigest()


def say(*parts: object) -> None:
    print(*parts, flush=True)


# ---------------------------------------------------------------- gh


def gh(args: list[str], input_text: str | None = None) -> subprocess.CompletedProcess:
    """Run gh. A secret only ever travels in input_text (stdin), never in args."""
    return subprocess.run(["gh", *args], input=input_text, capture_output=True, text=True, timeout=120)


def gh_json(args: list[str]):
    out = gh(args)
    if out.returncode != 0:
        return None
    try:
        return json.loads(out.stdout or "null")
    except ValueError:
        return None


def first_line(text: str) -> str:
    for line in (text or "").splitlines():
        if line.strip():
            return line.strip()[:200]
    return ""


def read_file(repo: str, path: str, ref: str) -> tuple[str | None, str]:
    """(text, blob sha) of a file on a ref, or (None, '') when it is not there."""
    body = gh_json(["api", f"repos/{repo}/contents/{path}?ref={urllib.parse.quote(ref, safe='')}"])
    if not isinstance(body, dict) or body.get("type") != "file":
        return None, ""
    try:
        text = base64.b64decode(body.get("content") or "").decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return None, ""
    return text, str(body.get("sha") or "")


# ---------------------------------------------------------------- pieces


def render_workflow(service: str, artefact: str, build: str, action_sha: str, text: str | None = None) -> str:
    text = TEMPLATE.read_text(encoding="utf-8") if text is None else text
    for key, value in (
        (f"gate-action@{ACTION_SHA}", f"gate-action@{action_sha}"),
        ("__SHIPGATE_SERVICE__", service),
        ("__SHIPGATE_ARTEFACT__", artefact),
        ("__SHIPGATE_BUILD__", build),
    ):
        text = text.replace(key, value)
    return text


def probe_key(api: str, secret: str, team: str) -> tuple[bool, str]:
    """Signed probe that opens no gate. (matched, plain-English detail)."""
    raw = json.dumps({"probe": "shipgate-connect"}).encode()
    headers = {"x-shipgate-signature": cli.sign(secret, raw)}
    if team:
        headers["x-shipgate-team"] = team
    status, body = cli.call("POST", f"{api}/api/v1/ci/webhook", raw, headers, timeout=60)
    if status == 400:
        return True, "the server accepted the signature (probe body refused on purpose; no gate opened)"
    detail = body.get("detail") if isinstance(body, dict) and isinstance(body.get("detail"), str) else ""
    if status == 401:
        return False, f"the server refused the signature: {detail or 'HTTP 401'}"
    return False, f"could not check the key (HTTP {status}) {detail}".rstrip()


def mint_code(api: str, handle: str, device_key: str) -> tuple[bool, dict | str]:
    """Same request as mint_device_token.py: an HMAC proof over the handle and time buys a code."""
    ts = int(time.time())
    signed = pair_proof(handle, ts, device_key.encode())
    raw = json.dumps({"principal": handle, "ts": ts, "proof": signed}).encode()
    status, body = cli.call("POST", f"{api}/api/v1/devices/code", raw, timeout=30)
    if status == 200 and body.get("ok") and body.get("code"):
        return True, body
    if status == 404:
        return False, "pairing is off on the server (it needs SHIPGATE_DEVICE_AUTH=1 and SHIPGATE_DEVICE_KEY)"
    return False, f"the server refused the pairing code (HTTP {status}): {body.get('reason') or 'no reason given'}"


# ---------------------------------------------------------------- main


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="shipgate connect",
        description="Connect a GitHub repo to Ship Gate: workflow pull request, Actions variable and secret, optional phone pairing.",
        epilog="Exit codes: 0 done, 1 setup problem, 2 a Ship Gate check failed, 3 a GitHub change failed part way.",
    )
    p.add_argument("link", nargs="?", default="", help="the GitHub repo: a link, owner/name or git@github.com:owner/name.git")
    p.add_argument("--repo", default="", help="the GitHub repo, same forms as the link")
    p.add_argument("--trial", action="store_true", help="ask the gate for a 24 hour trial key for this repo instead of using one from the environment")
    p.add_argument("--api-url", default="", help="Ship Gate URL (default: SHIPGATE_API_URL)")
    p.add_argument("--service", default="", help="service name shown on the phone (default: the repo name)")
    p.add_argument("--artefact", default="", help="artefact path the workflow builds and binds (default: dist/<service>.tgz)")
    p.add_argument("--build", default="", help="build command for the workflow (default: pack the checked-out commit into the artefact)")
    p.add_argument("--team-id", default="", help="use a per-team key: sets SHIPGATE_TEAM_ID and the secret SHIPGATE_TEAM_KEY")
    p.add_argument("--secret-stdin", action="store_true", help="read the signing key from stdin instead of the environment")
    p.add_argument("--pair", default="", metavar="HANDLE", help="mint a 6-digit pairing code for this GitHub handle (needs SHIPGATE_DEVICE_KEY)")
    p.add_argument("--branch", default="shipgate/connect", help="branch for the pull request (default shipgate/connect)")
    p.add_argument("--action-sha", default=ACTION_SHA, help="full commit SHA of ak9381/shipgate to pin the gate action to")
    p.add_argument("--skip-workflow", action="store_true", help="do not open the workflow pull request")
    p.add_argument("--skip-secrets", action="store_true", help="do not set the Actions variable and secret")
    p.add_argument("--skip-key-check", action="store_true", help="do not probe the server with the key")
    p.add_argument("--dry-run", action="store_true", help="run the read-only checks and print every change; change nothing")
    return p


def main(argv: list[str] | None = None, stdin=None) -> int:
    args = build_parser().parse_args(argv)
    env = os.environ
    stdin = sys.stdin if stdin is None else stdin
    dry = args.dry_run
    done: list[str] = []
    left: list[str] = []

    def would(text: str) -> None:
        say(("would " if dry else "") + text)

    # ---- arguments (no network yet)
    repo = parse_repo(args.link or args.repo)
    if not repo or (args.link and args.repo):
        say("stop: give one GitHub repo, as https://github.com/owner/name or owner/name")
        return SETUP
    service = (args.service or repo.split("/", 1)[1]).strip()
    if not SERVICE_RE.fullmatch(service):
        say("stop: --service may hold letters, digits, dot, dash and underscore only")
        return SETUP
    artefact = (args.artefact or f"dist/{service}.tgz").strip()
    if not ARTEFACT_RE.fullmatch(artefact) or ".." in artefact.split("/"):
        say("stop: --artefact must be a plain relative path (letters, digits, . _ - /)")
        return SETUP
    build = args.build.strip() or f'git archive --format=tar.gz --prefix=package/ -o "{artefact}" HEAD'
    if "\n" in build:
        say("stop: --build must be one line")
        return SETUP
    team = args.team_id.strip()
    if team and not TEAM_RE.fullmatch(team):
        say("stop: --team-id may hold letters, digits, dot, dash and underscore only")
        return SETUP
    if args.trial and (team or args.secret_stdin or args.skip_secrets):
        say("stop: --trial brings its own team and key; leave out --team-id, --secret-stdin and --skip-secrets")
        return SETUP
    if not BRANCH_RE.fullmatch(args.branch) or ".." in args.branch:
        say("stop: --branch is not a plain branch name")
        return SETUP
    if not SHA_RE.fullmatch(args.action_sha):
        say("stop: --action-sha must be a full 40-character commit SHA")
        return SETUP
    handle = args.pair.strip().lstrip("@")
    if args.pair and not HANDLE_RE.fullmatch(handle):
        say("stop: --pair must be a GitHub handle")
        return SETUP
    api = (args.api_url or env.get("SHIPGATE_API_URL") or cli.configured_api()).strip().rstrip("/")
    problem = cli.check_api(api)
    if problem:
        say(f"stop: {problem} (pass --api-url or set SHIPGATE_API_URL)")
        return SETUP

    secret_name = "SHIPGATE_TEAM_KEY" if team else "SHIPGATE_CI_HMAC_SECRET"
    secret = ""
    if args.secret_stdin:
        secret = (stdin.read() or "").strip()
        if not secret:
            say("stop: --secret-stdin was set but stdin was empty")
            return SETUP
    else:
        secret = (env.get(secret_name) or "").strip()
    if secret and len(secret) < 32:
        say("note: the key is shorter than 32 characters. Consider a new one (openssl rand -hex 32) on the server and here.")
    device_key = (env.get("SHIPGATE_DEVICE_KEY") or "").strip()
    if handle and not args.trial and len(device_key) < 32:
        say("stop: --pair needs SHIPGATE_DEVICE_KEY (at least 32 bytes, the same value the server holds) in this shell, or --trial")
        return SETUP

    say(f"Connecting {repo} to Ship Gate at {api}" + (" (dry run: nothing will change)" if dry else ""))

    # ---- 1. gh and the repo
    try:
        version = gh(["--version"])
    except (OSError, subprocess.SubprocessError):
        say("stop: the gh CLI is not installed. Get it from https://cli.github.com and run gh auth login.")
        return SETUP
    if version.returncode != 0:
        say("stop: the gh CLI did not run")
        return SETUP
    status = gh(["auth", "status"])
    if status.returncode != 0:
        say("stop: gh is not signed in. Run: gh auth login")
        return SETUP
    scopes = (status.stdout or "") + (status.stderr or "")
    if not args.skip_workflow and "Token scopes" in scopes and "workflow" not in scopes:
        say("stop: the gh token cannot write workflow files. Run: gh auth refresh -s workflow")
        return SETUP
    info = gh_json(["repo", "view", repo, "--json", "nameWithOwner,defaultBranchRef,viewerPermission"])
    if not isinstance(info, dict) or not info.get("nameWithOwner"):
        say(f"stop: cannot see {repo} with this gh login. Check the name and your access.")
        return SETUP
    default = ((info.get("defaultBranchRef") or {}).get("name") or "").strip()
    permission = str(info.get("viewerPermission") or "")
    if not default:
        say(f"stop: {repo} has no default branch yet. Push a first commit, then run this again.")
        return SETUP
    if args.branch == default:
        say("stop: --branch must not be the default branch; this script never pushes there")
        return SETUP
    say(f"ok   gh signed in; {repo} default branch {default}, your access {permission or 'unknown'}")
    if not args.skip_secrets and permission != "ADMIN":
        say("stop: setting Actions secrets and variables needs admin on the repo. Ask an admin, or pass --skip-secrets.")
        return SETUP
    if not args.skip_workflow and permission not in {"ADMIN", "MAINTAIN", "WRITE"}:
        say("stop: opening the pull request needs write access to the repo")
        return SETUP

    # ---- 2. the gate
    code, health = cli.call("GET", f"{api}/api/v1/health", timeout=60)
    if code != 200 or not isinstance(health, dict) or not health.get("ok"):
        why = cli.CERT_HELP if health.get("error") == "SSLCertVerificationError" else f"HTTP {code}"
        say(f"fail closed: the gate did not answer /api/v1/health ({why})")
        return CHECK_FAILED
    say(f"ok   gate healthy ({health.get('provider_label') or 'provider not stated'})")

    # ---- 2b. the approver, and a trial key when asked for (or offered, with no key here and none on the repo)
    approver = handle
    if not approver:
        login = first_line(gh(["api", "user", "--jq", ".login"]).stdout)
        if not HANDLE_RE.fullmatch(login):
            say("stop: could not read your GitHub login from gh. Pass --pair <handle> for the approver.")
            return SETUP
        approver = login
    names: list[str] = []
    if not args.skip_secrets:
        listed = gh_json(["secret", "list", "--repo", repo, "--json", "name"]) or []
        names = [str(item.get("name")) for item in listed if isinstance(item, dict)]
    use_trial = args.trial or (
        bool(health.get("trial_enabled")) and not secret and not team and not args.skip_secrets
        and not {"SHIPGATE_CI_HMAC_SECRET", "SHIPGATE_TEAM_KEY"} & set(names)
    )
    issued: dict = {}
    trial_planned = False
    if use_trial:
        if not health.get("trial_enabled"):
            say("fail closed: this gate does not offer trials. Set SHIPGATE_CI_HMAC_SECRET in this shell instead.")
            return CHECK_FAILED
        secret_name = "SHIPGATE_TEAM_KEY"
        if dry:
            would(f"ask the gate for a 24 hour trial key for {repo}, with {approver} as the approver (POST /api/v1/trial)")
            team, trial_planned = "<trial team id from the gate>", True
        else:
            raw = json.dumps({"handle": approver, "repo": repo}).encode()
            code, issued = cli.call("POST", f"{api}/api/v1/trial", raw, timeout=60)
            team, secret = str(issued.get("team_id") or ""), str(issued.get("key") or "").strip()
            if code != 200 or not issued.get("ok") or not TEAM_RE.fullmatch(team) or not secret:
                say(f"fail closed: the gate gave no trial (HTTP {code}): {issued.get('reason') or 'no reason given'}")
                return CHECK_FAILED
            say(f"ok   trial key issued for {repo}, good until {issued.get('expires_at') or 'its end'} (not shown)")

    # ---- 3. the key
    secret_on_repo = secret_name in names
    if not args.skip_secrets and not secret and not secret_on_repo and not trial_planned:
        how = f"set {secret_name} in this shell, pipe it with --secret-stdin, or pass --trial"
        say(f"stop: no signing key to save, and the repo has no secret {secret_name} yet ({how})")
        return SETUP
    if use_trial:
        pass  # this gate issued the key a moment ago, so there is nothing to probe
    elif secret and not args.skip_key_check:
        matched, detail = probe_key(api, secret, team)
        if not matched:
            say(f"fail closed: key check: {detail}")
            say(
                "     The server must hold the same key: "
                + (f'SHIPGATE_TEAM_KEYS with "{team}": <key>' if team else "SHIPGATE_CI_HMAC_SECRET")
                + " in the service env (for example from Secret Manager)."
            )
            return CHECK_FAILED
        say(f"ok   key check: {detail}")
    elif secret:
        left.append("The key was not checked against the server (--skip-key-check).")
    elif not args.skip_secrets:
        say(f"ok   the repo already has the secret {secret_name}; keeping it (not checked against the server)")
        left.append(f"Confirm the repo secret {secret_name} matches the server's key; this run could not check it.")

    # ---- CODEOWNERS (read-only)
    owners_text = None
    owners_path = ""
    for path in CODEOWNERS_PATHS:
        text, _sha = read_file(repo, path, default)
        if text is not None:
            owners_text, owners_path = text, path
            break

    owners_target = owners_path or ".github/CODEOWNERS"
    owners_named = owners_text is not None and re.search(rf"(?<![\w-])@{re.escape(approver)}(?![\w-])", owners_text, re.I)
    # An existing rule for the workflow may be stricter; a line at the end would override it, so leave it alone.
    owners_covering = [] if owners_named else owners_rules_for(owners_text or "", WORKFLOW_PATH)
    if owners_covering:
        say(f"note {owners_target} already has a rule for the workflow: {' | '.join(owners_covering)}")
        say(f"     Add @{approver} to that rule if they should say go; this run does not change {owners_target}.")

    # ---- plan the workflow
    changes_ok = True
    workflow_note = ""
    owners_in_pr = False
    if not args.skip_workflow:
        workflow_text = template(api, TEMPLATE, "ship-gate-release.yml")
        snippet = template(api, OWNERS_TEMPLATE, "CODEOWNERS")
        if workflow_text is None or snippet is None:
            say(f"fail closed: could not read the workflow and CODEOWNERS templates from {api}/install/templates/, or they did not match its manifest")
            return CHECK_FAILED
        snippet = snippet.replace("__SHIPGATE_HANDLE__", approver)
        wanted = render_workflow(service, artefact, build, args.action_sha, workflow_text)
        problem = unpinned(wanted, args.action_sha)
        if problem:
            say(f"fail closed: the workflow template is not safe to commit: {problem}")
            return CHECK_FAILED
        on_default, _ = read_file(repo, WORKFLOW_PATH, default)
        if on_default == wanted:
            workflow_note = f"{WORKFLOW_PATH} is already on {default}; left as is"
            say(f"ok   {workflow_note}")
        elif on_default is not None:
            workflow_note = f"a different {WORKFLOW_PATH} is already on {default}; left as is (compare it with ship-gate/examples/github-actions/)"
            say(f"note {workflow_note}")
            left.append(f"Compare {WORKFLOW_PATH} on {default} with the template; this run did not overwrite it.")
        else:
            prs = gh_json(["pr", "list", "--repo", repo, "--head", args.branch, "--state", "open", "--json", "url"]) or []
            pr_url = prs[0].get("url") if prs and isinstance(prs[0], dict) else ""
            branch_sha = gh(["api", f"repos/{repo}/git/ref/heads/{args.branch}", "--jq", ".object.sha"])
            branch_exists = branch_sha.returncode == 0 and bool(branch_sha.stdout.strip())
            on_branch, blob_sha = read_file(repo, WORKFLOW_PATH, args.branch) if branch_exists else (None, "")
            try:
                if not branch_exists:
                    would(f"create branch {args.branch} from {default}")
                    if not dry:
                        head = gh(["api", f"repos/{repo}/git/ref/heads/{default}", "--jq", ".object.sha"])
                        if head.returncode != 0 or not SHA_RE.fullmatch(head.stdout.strip()):
                            raise RuntimeError(f"could not read the head of {default}")
                        made = gh(["api", "-X", "POST", f"repos/{repo}/git/refs", "-f", f"ref=refs/heads/{args.branch}", "-f", f"sha={head.stdout.strip()}"])
                        if made.returncode != 0:
                            raise RuntimeError(f"could not create branch {args.branch}: {first_line(made.stderr)}")
                    done.append(f"Create branch {args.branch} from {default}.")
                if on_branch != wanted:
                    would(f"write {WORKFLOW_PATH} on {args.branch} (gate action pinned to {args.action_sha})")
                    if dry:
                        say("\n".join("     | " + line for line in wanted.splitlines()))
                    if not dry:
                        put = [
                            "api", "-X", "PUT", f"repos/{repo}/contents/{WORKFLOW_PATH}",
                            "-f", "message=Add Ship Gate release workflow",
                            "-f", "content=" + base64.b64encode(wanted.encode()).decode(),
                            "-f", f"branch={args.branch}",
                        ]
                        if blob_sha:
                            put += ["-f", f"sha={blob_sha}"]
                        wrote = gh(put)
                        if wrote.returncode != 0:
                            raise RuntimeError(f"could not write the workflow: {first_line(wrote.stderr)}")
                    done.append(f"Write {WORKFLOW_PATH} on {args.branch}.")
                if not owners_named and not owners_covering:
                    owners_in_pr = True
                    current, owners_blob = read_file(repo, owners_target, args.branch) if not dry else (owners_text, "")
                    if current is None or not re.search(rf"(?<![\w-])@{re.escape(approver)}(?![\w-])", current, re.I):
                        would(f"add @{approver} for the workflow to {owners_target} on {args.branch}")
                        body = (current or "") + ("\n" if current and not current.endswith("\n") else "") + snippet
                        if dry:
                            say("\n".join("     + " + line for line in snippet.splitlines()))
                        else:
                            put = [
                                "api", "-X", "PUT", f"repos/{repo}/contents/{owners_target}",
                                "-f", f"message=Name @{approver} as a Ship Gate approver",
                                "-f", "content=" + base64.b64encode(body.encode()).decode(),
                                "-f", f"branch={args.branch}",
                            ]
                            if owners_blob:
                                put += ["-f", f"sha={owners_blob}"]
                            wrote = gh(put)
                            if wrote.returncode != 0:
                                raise RuntimeError(f"could not write {owners_target}: {first_line(wrote.stderr)}")
                        done.append(f"Add @{approver} to {owners_target} on {args.branch}.")
                if pr_url:
                    say(f"ok   pull request already open: {pr_url}")
                    workflow_note = f"pull request {pr_url}"
                else:
                    would(f"open a pull request {args.branch} -> {default}")
                    if not dry:
                        pr = gh([
                            "pr", "create", "--repo", repo, "--base", default, "--head", args.branch,
                            "--title", "Add Ship Gate release workflow",
                            "--body", (
                                "Adds a release workflow that waits for a spoken go on the Ship Gate phone page, "
                                f"bound to the sha256 of `{artefact}`. The gate action is pinned to `{args.action_sha}`. "
                                + (f"CODEOWNERS names @{approver}: with phone pairing on, only a listed owner can say go." if owners_in_pr else "")
                                + "\n\n"
                                "Before merging: edit the build and deploy steps, and make sure the repo has the variable "
                                "`SHIPGATE_API_URL` and the signing key secret."
                            ),
                        ])
                        if pr.returncode != 0:
                            raise RuntimeError(f"could not open the pull request: {first_line(pr.stderr)}")
                        pr_url = first_line(pr.stdout)
                        say(f"ok   pull request opened: {pr_url}")
                    done.append(f"Open pull request {pr_url or args.branch + ' -> ' + default} adding {WORKFLOW_PATH}.")
                    workflow_note = f"pull request {pr_url}" if pr_url else ""
                left.append("Review the pull request: replace the build and deploy steps with yours, then merge it.")
            except RuntimeError as exc:
                say(f"error {exc}")
                changes_ok = False

    # ---- 5. variable and secret
    if changes_ok and not args.skip_secrets:
        current = gh_json(["variable", "list", "--repo", repo, "--json", "name,value"]) or []
        values = {item.get("name"): item.get("value") for item in current if isinstance(item, dict)}
        wanted_vars = [("SHIPGATE_API_URL", api)] + ([("SHIPGATE_TEAM_ID", team)] if team else [])
        for name, value in wanted_vars:
            if values.get(name) == value:
                say(f"ok   variable {name} already set")
                continue
            would(f"set variable {name} = {value}")
            if not dry:
                out = gh(["variable", "set", name, "--repo", repo, "--body", value])
                if out.returncode != 0:
                    say(f"error could not set variable {name}: {first_line(out.stderr)}")
                    changes_ok = False
                    break
            done.append(f"Set variable {name}.")
        if changes_ok and (secret or trial_planned):
            verb = "replace" if secret_on_repo else "set"
            source = "the trial" if use_trial else "stdin" if args.secret_stdin else "the environment"
            would(f"{verb} secret {secret_name} (value from {source}; not shown)")
            if not dry:
                out = gh(["secret", "set", secret_name, "--repo", repo], input_text=secret)
                if out.returncode != 0:
                    # gh's stderr never holds the value, but print only its first line all the same.
                    say(f"error could not set secret {secret_name}: {first_line(out.stderr).replace(secret, '***')}")
                    changes_ok = False
            if changes_ok:
                done.append(f"{'Replace' if secret_on_repo else 'Set'} secret {secret_name}.")

    # ---- 6. pairing
    pair_ok = True
    phone = f"     On the approver's phone open {api}/phone and type it into Pair this phone."
    if use_trial:
        if dry:
            would(f"print the trial's 6-digit pairing code for {approver}")
        elif changes_ok:
            minutes = int(issued.get("code_expires_in_s") or 600) // 60
            say(f"ok   pairing code for {issued.get('principal') or approver}: {issued.get('code')} (one use, {minutes} minutes)")
            say(phone)
    elif handle:
        if dry:
            would(f"mint a 6-digit pairing code for {handle} (POST /api/v1/devices/code)")
        elif changes_ok:
            minted, result = mint_code(api, handle, device_key)
            if minted:
                minutes = int(result.get("expires_in_s") or 600) // 60
                say(f"ok   pairing code for {result.get('principal') or handle}: {result['code']} (one use, {minutes} minutes)")
                say(phone)
                done.append(f"Mint a pairing code for {handle}.")
            else:
                say(f"fail closed: {result}")
                pair_ok = False
    else:
        left.append("Pair the approver's phone: the console's Pair a phone button, or run this again with --pair <handle>.")
    if not owners_named and not owners_in_pr:
        # The pull request adds the line only when it is the one adding the workflow.
        left.append(f"Add @{approver} to {owners_target} on {default}; with pairing on, only a listed owner can say go.")

    # ---- 7. checklist
    if use_trial:
        left.append("The trial key and team work for 24 hours. For a lasting setup, run your own gate with its own key.")
    else:
        left.append(
            "The Ship Gate server must hold the same key: "
            + (f'SHIPGATE_TEAM_KEYS containing "{team}"' if team else "SHIPGATE_CI_HMAC_SECRET")
            + " in its service env. This script never changes the server."
        )
    left.append("Keep the phone page open when a release runs: there is no push notification yet.")
    say("")
    say("Done" + (" (dry run, nothing changed):" if dry else ":"))
    for line in done or ["Nothing to change."]:
        say(f"  [{'planned' if dry else 'x'}] {line}")
    say("Still to do:")
    for line in left:
        say(f"  [ ] {line}")
    if not changes_ok:
        say("A GitHub change failed. What was done is listed above; re-running is safe.")
        return PARTIAL
    if not pair_ok:
        return CHECK_FAILED
    return OK


if __name__ == "__main__":
    sys.exit(main())
