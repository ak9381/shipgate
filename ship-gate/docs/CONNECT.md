# Connect a repo to Ship Gate

Step by step. The full reference (every CLI flag, CircleCI, Cloud Build, the canary contract,
per-team keys and the honest limits) is in [`docs/CONNECT.md`](../../docs/CONNECT.md) at the repo root.

## What has to match

A release is signed with an HMAC key. The same key must be in two places:

| Where | Name |
| --- | --- |
| The Ship Gate server (Cloud Run service env, for example from Secret Manager) | `SHIPGATE_CI_HMAC_SECRET`, or one entry in `SHIPGATE_TEAM_KEYS` (`{"team-id": "key"}`) for a per-team key |
| Your CI (a secret) | `SHIPGATE_CI_HMAC_SECRET`, or `SHIPGATE_TEAM_KEY` plus `SHIPGATE_TEAM_ID` |

Nothing on this page changes the server. If you run the server, set its key first. If someone else
runs it, ask them for the key (or a team key) and the URL. Make a new key with `openssl rand -hex 32`.

## GitHub Actions with the connect script

You need `gh` signed in (`gh auth login`, with the `workflow` scope) and admin on the repo (GitHub
lets only admins set Actions secrets and variables). Python 3.10 or newer, no packages.

```bash
cd shipgate                                    # a checkout of this repo
export SHIPGATE_API_URL=https://<your-gate>
export SHIPGATE_CI_HMAC_SECRET=...             # or pipe it: ... | python ... --secret-stdin

# 1. See what it would do. Runs the read-only checks; changes nothing.
python ship-gate/scripts/shipgate_connect.py --repo owner/name --dry-run

# 2. Do it.
python ship-gate/scripts/shipgate_connect.py --repo owner/name --service my-service
```

`shipgate connect` is the same script; it works only from a clone of this repo, not from a pipx install.

It checks first and changes nothing if a check fails:

1. `gh` is installed and signed in, and you can see the repo.
2. `GET /api/v1/health` on the gate answers.
3. The key matches the server. It sends a signed probe to the CI webhook. The server checks the
   signature before it reads the body, so a 400 means the key matched and no gate opened. A 401 means
   the server holds a different key, or none. (A local gate with no secret set accepts any signature, so this
   check means something only against a deployed gate.)

Then it:

4. Opens a pull request from a new branch (`shipgate/connect`) that adds
   `.github/workflows/ship-gate-release.yml`, from
   [`examples/github-actions/ship-gate-release.yml`](../examples/github-actions/ship-gate-release.yml),
   with the gate action pinned to a full commit SHA. It never pushes to the default branch.
5. Sets the variable `SHIPGATE_API_URL` and the secret `SHIPGATE_CI_HMAC_SECRET`. With
   `--team-id payments` it sets `SHIPGATE_TEAM_ID` and the secret `SHIPGATE_TEAM_KEY` instead. The key
   goes to `gh secret set` on stdin. It is never on the command line, never printed, never logged.
6. Prints a checklist of what it did and what is left.

Run it again any time. A file, variable or open pull request that is already right is left alone.
A different `ship-gate-release.yml` already on the default branch is never overwritten.

| Option | Meaning |
| --- | --- |
| `--repo owner/name` | the repo (required) |
| `--api-url URL` | the gate (default `SHIPGATE_API_URL`) |
| `--service NAME` | name shown on the phone (default: the repo name) |
| `--artefact PATH` / `--build CMD` | what the workflow builds and binds (default: packs the commit into `dist/<service>.tgz`) |
| `--team-id ID` | use a per-team key |
| `--secret-stdin` | read the key from stdin instead of the environment |
| `--pair HANDLE` | also mint a pairing code (below) |
| `--branch NAME` | pull request branch (default `shipgate/connect`) |
| `--action-sha SHA` | the gate action commit to pin |
| `--skip-workflow`, `--skip-secrets`, `--skip-key-check` | leave that part out |
| `--dry-run` | checks only; prints every change; mints no code |

Exit codes: `0` done. `1` setup problem (arguments, `gh` missing or signed out, no access, no key).
`2` a Ship Gate check failed (gate unreachable, key mismatch, pairing refused). `3` a GitHub change
failed part way; what was done is listed and re-running is safe.

Then: review the pull request, replace its build and deploy steps with yours, merge it, and run the
workflow from the Actions tab.

## GitHub Actions by hand

1. Copy [`examples/github-actions/ship-gate-release.yml`](../examples/github-actions/ship-gate-release.yml)
   to `.github/workflows/` and replace the `__SHIPGATE_...__` placeholders (service,
   artefact path, build command).
2. `gh variable set SHIPGATE_API_URL --body https://<your-gate>`
3. `gh secret set SHIPGATE_CI_HMAC_SECRET` (it prompts; the value is not echoed)

Inputs and outputs of the action: [`gate-action/README.md`](../gate-action/README.md).

## Other CI

Each example calls the same CLI (`ship-gate/cli/shipgate.py`, or `shipgate` after
`pip install "git+https://github.com/ak9381/shipgate@<sha>#subdirectory=ship-gate/cli"`) with
`SHIPGATE_API_URL` and the key in the environment:

```bash
shipgate release --service my-service --artefact dist/my-service.tgz --wait 600
```

It exits `0` only when a person's spoken go is bound to that artefact's sha256 and the ship call
re-hashed the same bytes; `1` setup or network error, `2` refused, `3` timed out while held. Any
non-zero exit fails the job, so deploy never runs. Each example also deploys only the file whose
sha256 it recorded before the gate.

| CI | File | Tested |
| --- | --- | --- |
| Any CI or a terminal | [`examples/shell/release-with-ship-gate.sh`](../examples/shell/release-with-ship-gate.sh) | Run against a local gate (fake LLM): bound go exit 0 and deploy ran; wrong key exit 2; timeout exit 3 |
| GitLab CI | [`examples/gitlab-ci/.gitlab-ci.yml`](../examples/gitlab-ci/.gitlab-ci.yml) | Untested on a real GitLab runner |
| Jenkins | [`examples/jenkins/Jenkinsfile`](../examples/jenkins/Jenkinsfile) | Untested on a real Jenkins agent |

The shell example:

```bash
export SHIPGATE_API_URL=https://<your-gate>
export SHIPGATE_CI_HMAC_SECRET=...
ship-gate/examples/shell/release-with-ship-gate.sh my-service dist/my-service.tgz 600 -- ./deploy.sh dist/my-service.tgz
```

The deploy command after `--` runs only after exit 0, and only if the file still has the sha256 it
had before the gate opened (exit `4` otherwise).

The run link on the gate is GitHub-only: other CIs send none.

## Pair a phone

Pairing is on when the server has `SHIPGATE_DEVICE_AUTH=1` and `SHIPGATE_DEVICE_KEY` (at least 32
random bytes). With it on, only a paired phone can answer a release from your pipeline, and only an approver listed in the repo's
CODEOWNERS (`.github/CODEOWNERS`, `CODEOWNERS` or `docs/CODEOWNERS` on the base branch) can say go. (The console's
built-in demo release is the one gate that can be answered unpaired.)

Three ways to get a 6-digit code (one use, 10 minutes):

- **The console.** The owner opens **Pair a phone**, enters the approver's GitHub handle and the
  owner key, and gets the code and a QR code for the phone page.
- **The connect script.** With `SHIPGATE_DEVICE_KEY` in your shell (never printed):
  `python ship-gate/scripts/shipgate_connect.py --repo owner/name --pair <github-handle>`.
  It prints the code and the phone URL (`<gate>/phone`).
- **The mint script.** `python ship-gate/scripts/mint_device_token.py <github-handle> --base <gate URL>`.

The approver opens `<gate>/phone` and types the code into **Pair this phone**. Treat the code like a
password: whoever holds it speaks as that handle. Codes live in the server's memory, so a restart
drops unused ones; mint a new one.

## Limits

- The phone rings only while the phone page or app is open. There is no push notification yet.
- The connect script covers GitHub only. For other CI, set the variable and secret in that CI's own
  settings.
- It cannot read a GitHub secret back, so when you keep an existing secret it cannot check that
  secret matches the server; it says so.
- The default build in the workflow packs the commit. Files sent as is are capped at 5 MB
  compressed; bind a larger build by digest (`artefact-digest: sha256:<hex>`).
