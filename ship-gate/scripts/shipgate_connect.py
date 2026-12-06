#!/usr/bin/env python3
"""Connect a GitHub repo to Ship Gate in one command. Python 3.10+, stdlib only, uses the `gh` CLI.

    export SHIPGATE_API_URL=https://<your-gate>
    export SHIPGATE_CI_HMAC_SECRET=...          # or pipe it in with --secret-stdin
    python ship-gate/scripts/shipgate_connect.py --repo owner/name --dry-run
    python ship-gate/scripts/shipgate_connect.py --repo owner/name [--pair <github-handle>]

Also runs as `shipgate connect ...` from a checkout of this repo.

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
     --team-id, the variable SHIPGATE_TEAM_ID and the secret SHIPGATE_TEAM_KEY). The secret goes to
     `gh secret set` on stdin. It is never in argv, never printed, never logged.
  6. With --pair <handle>: mints a 6-digit pairing code the same way as mint_device_token.py (needs
     SHIPGATE_DEVICE_KEY in this shell; never printed) and prints the code and the phone URL.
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
TEMPLATE = SHIP_GATE / "examples" / "github-actions" / "ship-gate-release.yml"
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


# The generic CLI: same HTTP client (certifi retry), URL rules and HMAC signing as a release.
cli = _load(SHIP_GATE / "cli" / "shipgate.py", "shipgate_cli_for_connect")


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


def render_workflow(service: str, artefact: str, build: str, action_sha: str) -> str:
    text = TEMPLATE.read_text(encoding="utf-8")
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
    auth = _load(SHIP_GATE / "backend" / "shipgate" / "device_auth.py", "shipgate_device_auth_for_connect")
    ts = int(time.time())
    signed = auth.proof(handle, ts, key=device_key.encode())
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
    p.add_argument("--repo", required=True, help="the GitHub repo, owner/name")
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
    repo = args.repo.strip()
    if not REPO_RE.fullmatch(repo):
        say("stop: --repo must look like owner/name")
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
    api = (args.api_url or env.get("SHIPGATE_API_URL") or "").strip().rstrip("/")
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
    if handle and len(device_key) < 32:
        say("stop: --pair needs SHIPGATE_DEVICE_KEY (at least 32 bytes, the same value the server holds) in this shell")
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

    # ---- 3. the key
    secret_on_repo = False
    if not args.skip_secrets:
        names = gh_json(["secret", "list", "--repo", repo, "--json", "name"]) or []
        secret_on_repo = any(isinstance(item, dict) and item.get("name") == secret_name for item in names)
        if not secret and not secret_on_repo:
            how = f"set {secret_name} in this shell or pipe it with --secret-stdin"
            say(f"stop: no signing key to save, and the repo has no secret {secret_name} yet ({how})")
            return SETUP
    if secret and not args.skip_key_check:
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

    # ---- plan the workflow
    changes_ok = True
    workflow_note = ""
    if not args.skip_workflow:
        wanted = render_workflow(service, artefact, build, args.action_sha)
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
                                f"bound to the sha256 of `{artefact}`. The gate action is pinned to `{args.action_sha}`.\n\n"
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
        if changes_ok and secret:
            verb = "replace" if secret_on_repo else "set"
            would(f"{verb} secret {secret_name} (value read from {'stdin' if args.secret_stdin else 'the environment'}; not shown)")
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
    if handle:
        if dry:
            would(f"mint a 6-digit pairing code for {handle} (POST /api/v1/devices/code)")
        elif changes_ok:
            minted, result = mint_code(api, handle, device_key)
            if minted:
                minutes = int(result.get("expires_in_s") or 600) // 60
                say(f"ok   pairing code for {result.get('principal') or handle}: {result['code']} (one use, {minutes} minutes)")
                say(f"     On the approver's phone open {api}/phone and type it into Pair this phone.")
                done.append(f"Mint a pairing code for {handle}.")
            else:
                say(f"fail closed: {result}")
                pair_ok = False
        if owners_text is None:
            left.append(f"Add a CODEOWNERS file on {default} that lists @{handle}; with pairing on, only a listed owner can say go.")
        elif f"@{handle.lower()}" not in owners_text.lower():
            left.append(f"Add @{handle} to {owners_path} on {default}; with pairing on, only a listed owner can say go.")
    else:
        left.append("Pair the approver's phone: the console's Pair a phone button, or run this again with --pair <handle>.")
        if owners_text is None:
            left.append(f"Add a CODEOWNERS file on {default} that lists the approvers (only a listed owner can say go when pairing is on).")

    # ---- 7. checklist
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
