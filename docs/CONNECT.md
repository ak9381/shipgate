# Connect your pipeline

Ship Gate holds a release or an install until a person answers on the phone page. They say why
they need it. A reviewer checks that reason. Then they say "go" (or "allow" for an install). The go
counts only for the sha256 of the bytes your pipeline sent. Your job passes only after that.

This page shows how to plug it into GitHub Actions, GitLab CI, Jenkins, CircleCI, a laptop terminal
and Google Cloud Deploy. Every snippet is copy and paste.

## Before you start

You need three things:

1. **The gate URL.** Your Ship Gate service, for example `https://<your-service>.run.app`. Put it in
   `SHIPGATE_API_URL`. It must be https. Plain http is allowed only for `localhost`.
2. **A signing key.** Either the shared key (`SHIPGATE_CI_HMAC_SECRET` on the server), or a key for
   your team (see "Per-team keys" below). Store it as a CI secret. Never commit it.
3. **Someone with the phone page open.** Open `/phone` on the gate URL, or the `phone` link the job
   prints. There is no push notification yet: the phone rings only while the page or app is open.

## The CLI

One Python file, no third-party packages, Python 3.10 or newer.

```bash
pipx install "git+https://github.com/ak9381/shipgate#subdirectory=ship-gate/cli"
# or, without installing:
curl -fsSLO https://raw.githubusercontent.com/ak9381/shipgate/main/ship-gate/cli/shipgate.py
python3 shipgate.py --help
```

| Command | What it does |
| --- | --- |
| `shipgate release --service <name> --artefact <file or sha256:digest> [--wait 600]` | Opens a gate through the signed webhook, prints the phone and console links, waits. |
| `shipgate install <name>@<exact version>` | Asks the gate, prints the phone link, waits, runs `npm install` only after an allow. |
| `shipgate status <gate-id>` | Shows one gate: state, digest, team, bound or not. |
| `shipgate warm` | Wakes the gate before a release. Needs no key. |
| `shipgate ping --repo owner/name` | The CI connection test: one signed hello. Exit 0 heard, 1 fail closed. |
| `shipgate connect --repo owner/name [--dry-run]` | Connects a GitHub repo (workflow pull request, variable, secret). Not in a pipx install: run `python3 ship-gate/scripts/shipgate_connect.py --repo owner/name` from the root of a clone of github.com/ak9381/shipgate with `gh` signed in (`--dry-run` checks only). |

Exit codes: `0` bound (release) or allowed (install). `1` setup, network or server error. `2`
refused. `3` timed out while still held. Anything but `0` means nothing shipped and nothing
installed.

Environment: `SHIPGATE_API_URL`, and either `SHIPGATE_CI_HMAC_SECRET` or `SHIPGATE_TEAM_ID` plus
`SHIPGATE_TEAM_KEY`. Keys are stripped of surrounding spaces and newlines. They are never printed.

### What `release` sends

- A `.tgz`, `.tar.gz` or `.tar` file goes as is. The gate reads its `package.json` and lockfile and
  checks each dependency.
- Any other file (a binary, a jar, a zip) goes as a small release manifest that holds the file's
  sha256. The same for `--artefact sha256:<digest>`, which is how you bind a container image.
- The go binds to the sha256 of what was sent. The job log prints both that and the pinned digest.
- The commit sent is the one checked out (`git rev-parse HEAD`), then CI env vars. On a manual
  GitHub run `GITHUB_SHA` is the default-branch head, not the ref you released.
- Right before the ship call, the client re-hashes the artefact it is about to deploy and sends that
  digest in `X-Shipgate-Artefact-Sha256`. The gate refuses a different digest with 409 and marks the
  gate rejected. Your deploy step should still deploy only that digest.

### Changed config and content files

`--config-files config/fees.json` (action input `config-files`) sends each file with its last good
version, read with `git show <base-ref>:<path>` (default `origin/main`; check out with
`fetch-depth: 0`). The webhook body carries:

```json
"changes": [
  {"path": "config/fees.json", "kind": "config", "new": "<file text>", "last_good": "<file text or null>"},
  {"path": "content/specials.json", "kind": "content", "new": "<text>", "reader": "<reader manifest>", "rollout": "<plan or null>"}
]
```

- Config runs the shape check (e12) against `last_good` with the limits in
  `ship-gate/config/change-policy.json`: entry count, size, added and removed entries, duplicate
  names and type changes. A fee typed as `"2%"` where it was `2.0` holds, and the phone says
  "It changes a type: visa.percent from number to string." A steady file passes the check, and the
  phone still asks: a release from CI never takes the automatic path.
- Content runs the field check (e13) against the reader manifest and the canary ring check (e14).
- The text is data. It is never run. Names from the file are spoken only when they are short plain
  identifiers. If the artefact carries the same path, the text sent must be the same bytes, or the
  gate blocks.
- Fail closed: at most 8 files, 256 KB per text, plain repo paths only, `kind` config or content.
  Anything else and the webhook returns 400. A file that is not JSON blocks the gate. A missing
  last good version holds with "There is no last good version to compare with".

### One-bit test (TEST only)

Two opt-in inputs, both off by default and both printing a `TEST:` line in the log:

- `tamper-test-flip-bit: "true"` (CLI `--tamper-test-flip-bit`): after the go is bound and before
  the ship call, the step changes one bit of the local artefact file. Its re-hash no longer matches,
  the gate answers 409 ("The artefact the pipeline is about to deploy is not the approved build."),
  the gate is rejected and the job fails closed. This is the real check, not a fixture.
- `tamper-test-seconds: "20"` (CLI `--tamper-test-seconds 20`): the step waits that long before the
  ship call. A presenter can call `POST /api/v1/gates/{id}/fixture/flip-artefact-bit` meanwhile
  (only when the server runs with `SHIPGATE_ALLOW_FIXTURE_MUTATION=1`, and with the demo key when one
  is set). The server's re-hash of its own copy then fails and the ship call gets 409.

## GitHub Actions

One step. It prewarms the gate, opens it, can sandbox a new npm package first, waits, and fails
closed.

```yaml
- uses: ak9381/shipgate/ship-gate/gate-action@c4d22e2cbf2b5e459d5ce32d7c233e43d1b52853
  with:
    api-url: ${{ vars.SHIPGATE_API_URL }}
    hmac-secret: ${{ secrets.SHIPGATE_CI_HMAC_SECRET }}
    service: demo-payments
    artefact: dist/demo-payments.tgz
```

Keep the action pinned to a full commit SHA, as above. Set the job's `timeout-minutes` above
`wait-seconds`. Outputs: `gate-id`, `digest` (only when
bound), `console-url`, `phone-url`. Full example and all inputs: `ship-gate/gate-action/README.md`.

## GitLab CI

```yaml
release:
  stage: deploy
  image: python:3.12-slim
  timeout: 20m
  variables:
    SHIPGATE_API_URL: https://<your-gate>
  script:
    - pip install --quiet "git+https://github.com/ak9381/shipgate#subdirectory=ship-gate/cli"
    - shipgate release --service demo-payments --artefact dist/app.tgz --wait 600
    - ./deploy.sh dist/app.tgz
```

Put `SHIPGATE_CI_HMAC_SECRET` (or `SHIPGATE_TEAM_ID` and `SHIPGATE_TEAM_KEY`) in Settings, CI/CD,
Variables, masked. The deploy line runs only if `shipgate` exits 0.

## Jenkins

```groovy
pipeline {
  agent any
  environment { SHIPGATE_API_URL = 'https://<your-gate>' }
  stages {
    stage('Ship Gate') {
      options { timeout(time: 20, unit: 'MINUTES') }
      steps {
        withCredentials([string(credentialsId: 'shipgate-hmac', variable: 'SHIPGATE_CI_HMAC_SECRET')]) {
          sh 'python3 ship-gate-cli/shipgate.py release --service demo-payments --artefact build/app.jar --wait 600'
        }
      }
    }
    stage('Deploy') { steps { sh './deploy.sh build/app.jar' } }
  }
}
```

Vendor `shipgate.py` into the repo (`ship-gate-cli/` above) or `pipx install` it on the agent.
`shipgate release` reads CODEOWNERS from `--base-ref` (default `origin/main`), so the CI job needs git and the base branch fetched.
A non-zero exit fails the stage, so Deploy never runs.

## CircleCI

```yaml
jobs:
  release:
    docker:
      - image: cimg/python:3.12
    steps:
      - checkout
      - run: pip install "git+https://github.com/ak9381/shipgate#subdirectory=ship-gate/cli"
      - run:
          name: Ship Gate
          no_output_timeout: 20m
          command: shipgate release --service demo-payments --artefact dist/app.tgz --wait 600
      - run: ./deploy.sh dist/app.tgz
```

Put `SHIPGATE_API_URL` and the key in a CircleCI context or project environment variables.

## A laptop terminal

Ask before you install:

```bash
export SHIPGATE_API_URL=https://<your-gate>
shipgate install left-pad@1.3.0
shipgate install left-pad@1.3.0 -- --save-exact     # extra npm args after --
```

What happens: the gate runs its pre-install checks on that name and version. The terminal prints
the phone link and waits. On the phone you give a reason, then say "allow" or "block". `npm
install` runs only after an allow bound to that package's identity hash. Block, a closed session or
the timeout means npm never runs. Use an exact version: ranges and tags are refused.

The `install-guard` npm shim (`ship-gate/packages/install-guard`) is the other route. Put its `bin`
folder first on `PATH` and every `npm install`, `npm ci` and `npx` resolves with `--dry-run` and
asks `/api/v1/install/check` first. It refuses unless that check says allow. It does not wait for
the phone; use `shipgate install` when you want the phone in the loop. Do not stack both: the shim
would check the install that `shipgate install` already cleared.

## Google Cloud Deploy

`POST /api/v1/cloud-deploy/notification` takes a Cloud Deploy approval notification (the Pub/Sub
message with `Action: Required` and a `Rollout`). It opens a gate bound to the release's image
digest. A spoken go then approves the rollout. Today this adapter is a stub: the release read and
the approve call use a fake client unless `SHIPGATE_CLOUD_DEPLOY=1` and a project are set, and
the live client does not read the release yet, so a live notification fails closed. The route is
not signed either. Treat it as a preview.

The working route today: run the CLI in Cloud Build before you create the release.

```yaml
steps:
  - name: python:3.12-slim
    entrypoint: bash
    secretEnv: [SHIPGATE_CI_HMAC_SECRET]
    env: [SHIPGATE_API_URL=https://<your-gate>]
    args:
      - -c
      - |
        pip install --quiet "git+https://github.com/ak9381/shipgate#subdirectory=ship-gate/cli"
        shipgate release --service demo-payments --artefact "sha256:${_IMAGE_DIGEST}" --wait 600
  - name: gcr.io/google.com/cloudsdktool/cloud-sdk
    args: [deploy, releases, create, "rel-${SHORT_SHA}", --delivery-pipeline=demo-payments,
           --region=us-central1, "--images=app=${_IMAGE}@sha256:${_IMAGE_DIGEST}"]
availableSecrets:
  secretManager:
    - versionName: projects/$PROJECT_ID/secrets/shipgate-hmac/versions/latest
      env: SHIPGATE_CI_HMAC_SECRET
timeout: 1200s
```

## Canary on Cloud Run

Ship Gate does not hold Cloud Run permissions. Your deploy job moves traffic; the gate decides. Two
calls connect them.

**1. Follow the gate.** After the action passes (bound), deploy the new revision with no traffic,
then poll:

```
GET /api/v1/gates/{gate_id}/rollout
{"gate_id": "g_...", "status": "rolling_out", "action": "serve", "percent": 10, "paused": false,
 "rolled_back": false, "shipped": true, "approved_digest": "sha256:<hex>", "ring": 0,
 "widen_refusal": null, "fleet": {...}}
```

| `action` | What the job does |
| --- | --- |
| `wait` | Nothing is shipped yet. Keep the new revision at 0 percent. |
| `serve` | Send `percent` of traffic to the revision serving `approved_digest`. |
| `freeze` | Paused. Leave traffic as it is. Do not widen. |
| `roll_back` | Send all traffic back to the previous revision. |

Any status the job does not know means `roll_back`. A spoken "widen" moves `percent` from 10 to
50 and then 90 and 100; a spoken "roll back", a stop, or silence during a health alert gives
`roll_back`.

**2. Report what each revision serves.** After each traffic change, post a snapshot, signed like
the webhook (`X-Shipgate-Signature: sha256=<hmac of the exact body>`, plus `X-Shipgate-Team` with a
team key):

```
POST /api/v1/gates/{gate_id}/fleet/report
{"source": "cloud-run",
 "targets": [{"name": "chai-shop-00007-abc", "digest": "sha256:<hex>", "percent": 10}]}
```

- `targets` are the revisions that carry this release. `name` is the revision name, `digest` is
  the digest that revision serves (read it from its label or a `/version` route, not from the gate),
  `percent` is its traffic share. Leave the previous, known-good revision out.
- Each snapshot replaces the last one. Up to 32 targets; body up to 32 KB.
- Widen is refused while any reported target serves a different digest ("1 of 2 targets runs an
  old build."), and while the new build serves less than the gate's percent ("The new build serves
  0 percent. The gate is at 10 percent."). The refusal is spoken on the phone.
- Fail closed: an unsigned or badly signed report gets 401, an unknown gate 404, and a malformed
  report (no targets, a bad name, a digest that is not sha256, a percent outside 0 to 100) 400.

Before any report the gate has no fleet, and widen is not held by the fleet check. Set
`SHIPGATE_WIDEN_NEEDS_FLEET=1` on the server to refuse widen on a CI gate until a report arrives
("No deploy job has reported what the revisions serve yet.").

## Per-team keys

The server can hold one key per team, next to the shared key:

```bash
SHIPGATE_TEAM_KEYS='{"payments": "<key>", "search": "<key>"}'
```

A client sends `X-Shipgate-Team: payments` and signs with that team's key. The CLI does this when
`SHIPGATE_TEAM_ID` and `SHIPGATE_TEAM_KEY` are set; the action does it with `team-id`. The server
checks the signature with that team's key only. Another team's key, an unknown team, or an
unreadable key list gets 401. The gate records the team (`team` on the gate, and a `ci.signed`
audit event). With no team header, the shared `SHIPGATE_CI_HMAC_SECRET` works as before.

Make a key with `openssl rand -hex 32`. Put the JSON in Secret Manager, not in a file in the repo.

## What fails closed

- No gate URL, a non-https gate, no key, or a bad key: the job fails before anything opens.
- Gate unreachable or unhealthy: fail.
- Refused, blocked, rejected, stopped, rolled back, or the voice session closed: exit 2.
- A go without an accepted reason is refused by the server. A go for a different digest is refused.
- A go on the gate but the ship tool refuses (bytes changed on the server or in the pipeline,
  session closed): exit 2.
- A changed config or content file over the caps, outside the checkout, or not readable: the job
  fails before the gate opens.
- Still held, paused or waiting for a reason at the timeout: exit 3.
- The gate vanished (server restart): exit 2.

## Pair approver phones (optional, recommended for a real pipeline)

1. Set two env vars on the service: `SHIPGATE_DEVICE_AUTH=1` and `SHIPGATE_DEVICE_KEY` (at least 32 random
   bytes, for example from Secret Manager). Never commit the key.
2. Commit a CODEOWNERS file to the base branch (`.github/CODEOWNERS`, `CODEOWNERS` or `docs/CODEOWNERS`).
   The release script reads it from `--base-ref`, not from the release, and sends it with the gate.
3. For each approver, run `python ship-gate/scripts/mint_device_token.py <github-handle> --base <service URL>`
   where the key is set. It prints a 6-digit code (one use, 10 minutes); type it into "Pair this phone" on that
   person's phone. Treat the code like a password. `--link` prints a pairing link instead, for a phone browser.

With pairing on, `/ws/voice` and `/ws/live` refuse a caller with no valid token, and so do every `POST /api/v1/voice/*`
route and `tools/widen` for a gate from the CI webhook, an install or Cloud Deploy (401, gate stays held). The one
exception is a built-in demo release opened from the console (`POST /api/v1/talk`): it can be answered unpaired over
HTTP, with no approver name, and the audit records `voice.unpaired_demo`. A paired phone does not attach itself to a
demo release. Wrong pairing codes lock out per client address (the address Cloud Run sees, not one the caller writes),
with a global cap across all addresses. The token's name is the speaker in the audit, and only a CODEOWNERS entry can
say go or widen (403 or a refused decision otherwise). An empty CODEOWNERS refuses everyone. Stop and pause stay open.

## Honest limits

- **No push notification yet.** The phone rings only while the Ship Gate page or app is open.
  Someone has to have it open, or open the printed link.
- **One Cloud Run instance, state in memory.** By default a restart loses open gates. With `SHIPGATE_STATE=firestore` state is saved to Firestore and survives a restart. A second instance is still not supported.
  Entries already sent to Cloud Logging stay. A waiting job fails closed and must be re-run.
- **Per-team keys are set by env var.** There is no admin UI, no rotation tool, and no per-team
  view in the console. Adding a team means redeploying with a new `SHIPGATE_TEAM_KEYS`.
- **Sandbox reports are signed, not tied to a team.** Any valid key can report to any gate. A report
  can only tighten a gate, never loosen it.
- **`install` covers npm only**, and binds to name, version and the registry's integrity hash. The
  later `npm install` fetches from the registry again.
- **Cloud Deploy is a stub**, as above.
- **Artefact size.** Files sent as is are capped at 5 MB compressed. Bind larger artefacts by digest.
