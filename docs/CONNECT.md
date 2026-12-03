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
- Your deploy step should deploy only that digest. Check it again right before you deploy.

## GitHub Actions

One step. It prewarms the gate, opens it, can sandbox a new npm package first, waits, and fails
closed.

```yaml
- uses: ak9381/shipgate/ship-gate/gate-action@b774747001a6baab69954c91a1a0f496a0bf6237
  with:
    api-url: ${{ vars.SHIPGATE_API_URL }}
    hmac-secret: ${{ secrets.SHIPGATE_CI_HMAC_SECRET }}
    service: demo-payments
    artefact: dist/demo-payments.tgz
```

Pin `@main` to a commit SHA in a real pipeline. Set the job's `timeout-minutes` above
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
- A go on the gate but the ship tool refuses (bytes changed, session closed): exit 2.
- Still held, paused or waiting for a reason at the timeout: exit 3.
- The gate vanished (server restart): exit 2.

## Honest limits

- **No push notification yet.** The phone rings only while the Ship Gate page or app is open.
  Someone has to have it open, or open the printed link.
- **One Cloud Run instance, state in memory.** A restart or a second instance loses open gates.
  Entries already sent to Cloud Logging stay. A waiting job fails closed and must be re-run.
- **Per-team keys are set by env var.** There is no admin UI, no rotation tool, and no per-team
  view in the console. Adding a team means redeploying with a new `SHIPGATE_TEAM_KEYS`.
- **Sandbox reports are signed, not tied to a team.** Any valid key can report to any gate. A report
  can only tighten a gate, never loosen it.
- **`install` covers npm only**, and binds to name, version and the registry's integrity hash. The
  later `npm install` fetches from the registry again.
- **Cloud Deploy is a stub**, as above.
- **Artefact size.** Files sent as is are capped at 5 MB compressed. Bind larger artefacts by digest.
