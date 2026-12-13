# Setup and runbook

How to run Ship Gate on a laptop, test it, deploy it to Cloud Run, and run the demo from scratch. Commands were taken from the repo and from what worked in Cloud Shell. Anything I could not confirm is marked.

## 1. What you need

- Python 3.11 or newer and [uv](https://docs.astral.sh/uv/) (the box used uv 0.13.10).
- Node.js 24 (the box used v24.22.1) and npm.
- For the phone: the Expo CLI comes with `npx expo`. For an Android build you need an Expo account.
- For deploys: the `gcloud` CLI, signed in to the personal Google account that owns the `ship-gate` project.
- Optional: `gitleaks`, `ffmpeg`.

## 2. Run it locally

### Backend (port 8741)

```bash
cd ship-gate/backend
uv sync
uv run uvicorn shipgate.main:app --host 127.0.0.1 --port 8741 --timeout-graceful-shutdown 5
```

You should see a log line `SHIPGATE_LLM=fake provider=fake-LLM live_gemini=false. This is not live Gemini.` Check it:

```bash
curl -s http://127.0.0.1:8741/api/v1/health
```

Expected: `"ok": true`, `"llm": "fake"`, `"provider_label": "fake-LLM"`, `"live_gemini": false`. Interactive API docs are at `http://127.0.0.1:8741/docs`.

To reach it from a phone on the same Wi-Fi, bind to `0.0.0.0` instead of `127.0.0.1`. Do that only on a network you trust: the API has no auth by default (pairing and the signing key are both off until set).

### Web console (port 8742)

```bash
cd ship-gate/packages/web-console
npm install
npm run dev
```

Open `http://127.0.0.1:8742`. `npm ci` and `npm run build` were run on 2 Dec and passed. Vite proxies `/api`, `/healthz`, `/ws`, `/phone` and `/static` to `http://127.0.0.1:8741`, so start the backend first. The proxy target is fixed in `vite.config.ts`. To point the console at another backend, change `target` there. Nothing reads an env var for it.

Build and lint: `npm run build` (runs `tsc -b`, then Vite) and `npm run lint`.

### Phone app (Expo)

```bash
cd ship-gate/packages/mobile-expo
npm install
npm run typecheck
```

The app is a native Android shell around the phone page at `<base>/phone`. `EXPO_PUBLIC_SHIPGATE_URL` sets the service origin at build time (default: the Cloud Run URL). Build, install and limits: `ship-gate/packages/mobile-expo/README.md`. The older scripted prototype is kept in `legacy/` and is not the app.

### Install-gate shims

`ship-gate/packages/install-guard/bin/` holds `npm` and `npx` shims. Put that folder first on `PATH`, or set `SHIPGATE_REAL_NPM` to the real npm. `SHIPGATE_API_URL` tells the shim where the gate is (default the local API). If the API is down, resolution fails, or the answer is anything but an exact `allow`, nothing is installed.

### Point npm at the gate

The gate's registry proxy (`SHIPGATE_REGISTRY=live` on the server) serves a package version only after a person voiced it. The first install of a new version answers 403 `held: answer on your phone, then run the install again`; after the reviewer accepts the spoken reason and you say allow, the retry is served. A malicious version is blocked and never allowable.

- **Laptop:** `shipgate registry on` (with `SHIPGATE_TEAM_ID` and `SHIPGATE_TEAM_KEY` set). It asks first, then adds two lines to `~/.npmrc`: `registry=<gate>/registry/npm/` and `//<host>/registry/npm/:_authToken=<token>`. The token is a signature for this laptop's name, never the team key. `shipgate registry status` shows where npm points; `shipgate registry off` puts the file back byte for byte.
- **CI runner:** make a runner token once with `shipgate registry token | gh secret set SHIPGATE_REGISTRY_TOKEN` (stdin, so it is never shown), then add this step before the install:

```yaml
      - name: Point npm at the gate
        shell: bash
        env:
          SHIPGATE_API_URL: ${{ vars.SHIPGATE_API_URL }}
          SHIPGATE_REGISTRY_TOKEN: ${{ secrets.SHIPGATE_REGISTRY_TOKEN }}
        run: |
          api="${SHIPGATE_API_URL%/}"
          npm config set registry "$api/registry/npm/"
          npm config set "//${api#*://}/registry/npm/:_authToken" "$SHIPGATE_REGISTRY_TOKEN"
```

- **Company:** push the same two settings to each laptop's `~/.npmrc` through your device management tool, or have it run `shipgate registry on --yes`. Each laptop's token comes from its own name.
- **What skips the gate:** a project `.npmrc` that sets `registry`, `npm --registry <url>`, or an `npm_config_registry` variable. The gate cannot see installs that never reach it.

The CI check `ship-gate/scripts/registry_e2e.py` runs real npm through a local gate on all three systems, with a fake upstream: a clean install is held, a voiced allow lets the retry through, a malicious and a tampered package never install.

## 3. Tests

```bash
cd ship-gate/backend
uv run pytest          # the backend test suite, offline, stub model
```

Other scripts (from `ship-gate/`, with the backend not already on port 8766):

```bash
python3 scripts/run_e2e.py                # 29 of 31 passed on 2 Dec.
python3 scripts/run_latency_bench.py      # scripted, in-process. Not human voice latency.
python3 scripts/run_ci_locally.py --boot  # local pipeline, not GitHub Actions
python3 scripts/verify_chain.py           # verify the audit file's hash chain
```

## 4. Environment variables (names only)

Defaults are read on each call, so tests can change them. Source: `backend/shipgate/*.py`, `scripts/`, `packages/`.

**Model and spend**

| Name | Default | What it does |
| --- | --- | --- |
| `SHIPGATE_LLM` | `fake` | `fake` or `gemini`. Anything else fails closed. |
| `SHIPGATE_DEVICE_AUTH` | off | `1` makes voice routes and sockets need a paired phone and turns on the CODEOWNERS approver check. One exception: a built-in demo release (`ship <demo line>` from the console) can be answered unpaired, over HTTP or on the Gemini Live socket (`/ws/live`), with no approver, audited as `voice.unpaired_demo`; `/ws/voice` still refuses it. Pairing failures lock out per client address (the one Cloud Run sees), with a global cap. See docs/CONNECT.md. |
| `SHIPGATE_DEVICE_KEY` | unset | HMAC key for phone tokens, at least 32 bytes. Secret. With pairing on and no key, every call is refused. |
| `SHIPGATE_ALLOW_PAID_CALLS` | unset | Must be `1` for any Gemini call. With `SHIPGATE_LLM=gemini` and this unset, the gate fails closed and says `gemini-disabled`. |
| `SHIPGATE_REVIEWER` | unset (fake reviewer) | `gemini` switches the reviewer to Vertex. Needs paid calls, a project and a region, else it asks a follow-up and calls nothing. |
| `SHIPGATE_GCP_PROJECT`, `SHIPGATE_GCP_REGION` | unset | Vertex project and region. The reviewer also accepts `GOOGLE_CLOUD_PROJECT` and `GOOGLE_CLOUD_LOCATION`. Cloud Run does not set these for you. |
| `GEMINI_API_KEY` | unset | Developer API key, used if no project is set. Prefer Vertex. |
| `SHIPGATE_GEMINI_MODEL` | `gemini-3.8-flash` | Model id for `generate_content`. Verified on Cloud Run through Vertex AI on 3 Dec 2026, location `global` (see Model locations at the end). |
| `SHIPGATE_MAX_CALLS` | `8` | Paid text calls per process per UTC day, shared by the investigator and the Gemini reviewer. Over the cap the gate holds. The deployed service sets 200. |
| `SHIPGATE_MAX_TOKENS` | `50000` | Text tokens per process per UTC day, same coverage. |
| `SHIPGATE_LIVE` | unset (off) | `gemini` turns on the Gemini Live relay at `/ws/live/{session_id}`. Also needs `SHIPGATE_ALLOW_PAID_CALLS=1`. Independent of `SHIPGATE_LLM`. Uses Vertex with `SHIPGATE_GCP_PROJECT` and `SHIPGATE_GCP_REGION` and Application Default Credentials (falls back to `GEMINI_API_KEY` only if no project is set). |
| `SHIPGATE_LIVE_MODEL` | `gemini-3.8-live` | Live model id. In use on the deployed service since 4 Dec 2026. |
| `SHIPGATE_LIVE_VOICE` | `Despina` | Prebuilt voice name. `none` leaves it to the model. |
| `SHIPGATE_LIVE_LANGUAGE` | `en-IN` | Speech language code. `none` leaves it to the model. |
| `SHIPGATE_LIVE_MAX_SECONDS` | `180` | Each Live session closes after this many seconds. The gate stays as it was. |
| `SHIPGATE_LIVE_MAX_SESSIONS` | `20` | Live sessions allowed per process (counted from process start, not concurrent). Then the socket refuses. |
| `SHIPGATE_LIVE_MAX_SECONDS_DAY` | `1800` | Gemini Live seconds allowed per UTC day across all sessions. When spent, the relay refuses with code cap and the phone falls back to browser speech. |
| `SHIPGATE_DEMO_KEY` | unset | Owner key for recordings. Requests with header `X-Shipgate-Demo-Key` skip the per address limits (global caps still apply) and may flip the demo fixture. Never logged. Set it from Secret Manager. |
| `SHIPGATE_RL_*` | see `shipgate/limits.py` | Per address limits: mutate 6 a minute and 60 a day, gate 20 and 300, voice 30 and 600, sandbox 120 and 3,000, setup 30 and 1,000, live 3 per 10 minutes and 20 a day. GET routes are not limited, except `GET /api/v1/setup/status` (setup bucket). |
| `SHIPGATE_RL_LIVE_PER_10MIN`, `SHIPGATE_RL_LIVE_PER_DAY` | `3`, `20` | Live sessions per address. A browser websocket cannot send the demo key, so raise these for a recording day, with `SHIPGATE_LIVE_MAX_SESSIONS` (per process) and `SHIPGATE_LIVE_MAX_SECONDS` (per call). Estimate the spend first and put them back afterwards. |

**Behaviour**

| Name | Default | What it does |
| --- | --- | --- |
| `SHIPGATE_SPOKEN_BUILD` | unset (off) | Stricter mode. By default approving is just "go": the go binds server-side to the gate's announced build digest, and the ship tool re-hashes the bytes before anything moves. `1` also makes the person say the first build characters on a Gemini Live call (at least 3 of the first 4, in order, from their own transcript); the pass line then says "To approve, say: Go, five, B, eight, four." |
| `SHIPGATE_SILENCE_SECONDS` | `8` | Silence deadline before the safe route. |
| `SHIPGATE_HEALTH_MIN_FAILED` | `2` | A rollout health report that carries counts (`samples.new.failed`) pages the phone only when at least this many probe requests on the new build failed in the window. One flaky request (1 of 15 is 6.7 percent against a zero baseline) no longer pages. Reports without counts keep the rate rule. Once paged, silence still rolls back. |
| `SHIPGATE_SILENCE_START` | `spoken` | `spoken`: the countdown for a new gate starts when the phone sends `prompt_spoken` (or its first `alert_ack`). `open`: at gate open (old behaviour). A health-spike alert always starts at once. |
| `SHIPGATE_APPROVER_POLICY` | off | `1` means a spoken go or load-it must come from a CODEOWNERS approver. |
| `SHIPGATE_IDENTITY`, `SHIPGATE_IDENTITY_LIVE` | `off` | `off`, `fake` (tests) or `iap` (header shape only). |
| `SHIPGATE_ADVISORY_MODE` | `live` (API), `fixture` (tests and preinstall) | `live` queries OSV.dev for `/api/v1/install/check`. |
| `SHIPGATE_PROVENANCE_MODE` | `fixture` | Provenance check source. |
| `SHIPGATE_PIPELINE` | unset (fixture) | `live` raises. Only fixtures work: `ship demo-payments` adds the genuine new package `tzdata-lite` (fictional); `install lodahs` (or `ship demo-payments-lodahs`) opens the held lookalike line. Change-type replays (fictional fixtures): `push config bot-features` (shape trip, held), `push config bot-features-steady` (under thresholds, automatic path), `push content sensor-rules` (field count block plus no canary ring), `ship web-checkout` (new outside script host, held). |
| `SHIPGATE_REGISTRY` | unset (fixture) | `live` reads the package from `https://registry.npmjs.org` (packument, version doc, and the tarball if it is 5 MB or less). `ship demo-payments` then adds `SHIPGATE_DEMO_PACKAGE`, and `install <name>@<version>` works for any exact version. The release clock is the real time. Checks fed by the registry carry the source `npm registry, live, read <time>`; the rest say `fixture`. Any network or parse error opens a blocked gate with `registry lookup failed`. `ship demo-payments-fixture`, `install tzdata-lite` and `install lodahs` stay on fixtures as offline fallbacks. Unset: no network call. |
| `SHIPGATE_DEMO_PACKAGE` | `esbuild@0.28.2` | Exact `name@version` that `ship demo-payments` adds in live registry mode. |
| `SHIPGATE_REGISTRY_TIMEOUT_MS` | `5000` | Timeout for each registry request. |
| `SHIPGATE_REGISTRY=live` and check 11 | | In live registry mode, check 11 (known vulns) also asks OSV.dev (`POST https://api.osv.dev/v1/query`, free, read only) for the exact package and version. Any error, timeout or odd reply holds with `advisory lookup failed (...); fail closed`. Fixture mode never calls OSV. |
| `SHIPGATE_OSV_TIMEOUT_MS` | `5000` | Timeout for the check 11 OSV call. |
| `SHIPGATE_CHANGE_POLICY` | `ship-gate/config/change-policy.json` | Thresholds for the config shape check (e12): size ratio, entry ratio, keys added or removed, type changes, duplicate names, and per-file entry limits. If the file cannot be read, e12 blocks and the automatic path is off. |
| `SHIPGATE_AUTO_ALLOW_CONFIG` | on (from the policy file) | The one automatic allow. A `push config` that passes the shape check and has a canary ring of under 100 percent enters the canary ring (10 percent) with no page, and is audited as `change.auto_allowed`. A health spike still pages the phone and silence still rolls it back. Widening still needs a spoken widen. `0` turns it off, so every config push pages. Content and code never take this path. |
| `SHIPGATE_AUDIT_PATH` | `backend/.shipgate-audit/audit.jsonl` | Where the chain is written. |
| `SHIPGATE_CI_HMAC_SECRET` | unset | HMAC secret for `POST /api/v1/ci/webhook`. Unset plus non-loopback caller means 401. |
| `SHIPGATE_AUDIT_SINK` | unset (off) | `cloud-logging` writes every audit chain event to Cloud Logging, log name `shipgate-audit`. Needs the `audit` extra (in the Docker image) and the Logging Log Writer role. Sink failures never block or allow a gate. Any other value writes nothing. |
| `SHIPGATE_STATE` | `memory` | `firestore` writes gates, sessions, audit events and replays to Firestore in the background and reads them back at startup, so open gates survive a restart or redeploy. Needs the `state` extra (in the Docker image), the Firestore API, a Native mode database and the Cloud Datastore User role. Still one instance. Write failures are logged and shown in `/api/v1/health` (`state_failed`); they never block a request. Any other value, or a Firestore that cannot be read at startup, runs memory-only and health shows `state_backend: memory` with `state_error`. |
| `SHIPGATE_STATE_PREFIX` | `shipgate` | Prefix for the Firestore collection names (`<prefix>_gates`, `<prefix>_events` and so on), so test and staging data do not mix. `SHIPGATE_STATE_DATABASE` picks the database (default `(default)`); the project comes from `GOOGLE_CLOUD_PROJECT` or the client default. |
| `SHIPGATE_ALLOW_FIXTURE_MUTATION` | unset | `1` enables the one-bit-flip demo route. Leave off in any shared deploy. |
| `SHIPGATE_SETUP_GITHUB` | unset (off) | `1` lets the Setup page's repo check read public workflow files from `api.github.com` and `raw.githubusercontent.com`. Off: the check says "repo check is off on this server". |
| `SHIPGATE_TEAM_KEYS` | unset | JSON `{"team-id": "key"}` of per-team signing keys. Secret. See docs/CONNECT.md. |
| `SHIPGATE_WIDEN_NEEDS_FLEET` | unset (off) | `1` refuses widen on a CI gate until a deploy job has reported what the revisions serve. |
| `SHIPGATE_READBACK` | unset (off) | `1` turns on the last-four read-back route after a go. Extra proof only. |

**Google integrations (all off, all stubbed)**

`SHIPGATE_CLOUD_DEPLOY`, `SHIPGATE_BINAUTHZ`, `SHIPGATE_BINAUTHZ_NOTE`, `SHIPGATE_BREAK_GLASS`, `SHIPGATE_PUSH`, `SHIPGATE_REVIEW_COMMENT`, `SHIPGATE_TICKETS`, `SHIPGATE_GEMINI_ENTERPRISE`, `SHIPGATE_GOVERNANCE_SINK` (`local` or `google`; `google` makes release fail closed), `SHIPGATE_CLOUD_LOGGING`, `SHIPGATE_BIGQUERY`, `SHIPGATE_BIGQUERY_TABLE`. The register script also reads `SHIPGATE_GEMINI_ENTERPRISE_APP` and `SHIPGATE_REASONING_ENGINE`.

**Scripts and apps**

`SHIPGATE_API_URL`, `SHIPGATE_REAL_NPM`, `SHIPGATE_E2E_PORT` (default 8766), `SHIPGATE_CANARY_DECISION`, `SHIPGATE_LATENCY_DOC`, `GITHUB_SHA`, `EXPO_PUBLIC_SHIPGATE_API`, `EXPO_PUBLIC_SHIPGATE_HARNESS`.

## 5. Google Cloud

- Project id: `ship-gate` (a new project on the personal Google account, funded by the hackathon credit).
- Region used: `us-central1`.
- Spend rule: credit only, capped at Rs 2,000. Do not add a card-funded service or turn paid features on without the owner.
- **Budget alert.** The command is below. I could not confirm whether the alert was created. Check Billing in the console. The billing account id is not stored in this repo. Never commit it.

```bash
gcloud billing budgets create \
  --billing-account=BILLING_ACCOUNT_ID \
  --display-name="ship-gate Rs 2000" \
  --budget-amount=2000INR \
  --threshold-rule=percent=50 \
  --threshold-rule=percent=90 \
  --threshold-rule=percent=100
```

### Enable services (run in Cloud Shell)

```bash
gcloud config set project ship-gate
gcloud services enable \
  aiplatform.googleapis.com \
  clouddeploy.googleapis.com \
  binaryauthorization.googleapis.com \
  artifactregistry.googleapis.com \
  logging.googleapis.com \
  pubsub.googleapis.com \
  run.googleapis.com
```

A `--source` deploy also uses Cloud Build and Artifact Registry. `gcloud run deploy` offers to enable what is missing. I could not confirm which extra APIs it enabled the first time.

### Deploy the backend to Cloud Run

From the repo root (the Dockerfile is in `ship-gate/`):

```bash
gcloud run deploy ship-gate \
  --project=ship-gate \
  --region=us-central1 \
  --source=ship-gate \
  --allow-unauthenticated \
  --set-env-vars=SHIPGATE_LLM=fake \
  --min-instances=0 \
  --max-instances=2
```

This is the command that made the first revision (`ship-gate-00001-7rp`, 2 Dec). It starts the service on the stub model. The service has been redeployed since: as of 3 Dec 2026 it runs at https://ship-gate-387831123481.us-central1.run.app with Gemini switched on (next sections), and serves the console at `/` and the phone page at `/phone`. To redeploy without losing the Gemini, Live and audit sink settings, leave out `--set-env-vars`. Notes:

- For a demo, use `--max-instances=1`. State is in memory unless `SHIPGATE_STATE=firestore`, which keeps it across restarts. Either way it is one instance.
- `--set-env-vars` replaces the whole set. To add one variable later, use `--update-env-vars`.
- The Dockerfile builds the web console, copies `backend`, `config`, `fixtures` and `eval/results`, installs the backend with the `gemini`, `audit` and `state` extras, and runs uvicorn on `${PORT:-8080}`. One URL serves the API, the console at `/` and the phone page at `/phone`. The demo fixture and price file must stay in the image.
- Find the URL: `gcloud run services describe ship-gate --region=us-central1 --format='value(status.url)'`. Call it `<SERVICE_URL>` below.
- Cloud Run reserves `/healthz` on `run.app` URLs. Use `/api/v1/health`. It is deployed and answered 200 on 3 Dec 2026.
- Live OpenAPI: `<SERVICE_URL>/openapi.json`. Docs: `<SERVICE_URL>/docs`.

Smoke test after a deploy:

```bash
curl -s <SERVICE_URL>/api/v1/health
curl -s <SERVICE_URL>/api/v1/cost
curl -s <SERVICE_URL>/api/v1/governance/enterprise
```

### Switching on real Gemini (needs the owner's okay, inside the cap)

Done on 3 Dec 2026: a Gemini investigation on the live `esbuild@0.28.2` release line returned from `gemini-3.8-flash` on Vertex AI. The switch is:

```bash
gcloud run services update ship-gate --region=us-central1 --max-instances=1 \
  --update-env-vars=SHIPGATE_LLM=gemini,SHIPGATE_ALLOW_PAID_CALLS=1,SHIPGATE_REVIEWER=gemini,SHIPGATE_GCP_PROJECT=ship-gate,SHIPGATE_GCP_REGION=us-central1
```

The Cloud Run service account also needs permission to call Vertex AI (the usual role is `roles/aiplatform.user`; check this). The text model is not served in `us-central1`; the code calls it at `SHIPGATE_GEMINI_LOCATION` (default `global`, see Model locations at the end). Roll back with `SHIPGATE_LLM=fake`.

### Switching on Gemini Live (owner approved, hard cap Rs 500 from the credit)

The Live relay is separate from the investigator switch above. The phone page opens `/ws/live/{session_id}`; the server holds the credential.

```bash
gcloud run services update ship-gate --region=us-central1 --max-instances=1 \
  --update-env-vars=SHIPGATE_LIVE=gemini,SHIPGATE_ALLOW_PAID_CALLS=1,SHIPGATE_GCP_PROJECT=ship-gate,SHIPGATE_GCP_REGION=us-central1,SHIPGATE_LIVE_MAX_SESSIONS=20,SHIPGATE_LIVE_MAX_SECONDS=180
```

- The Cloud Run service account needs the **Vertex AI User** role (`roles/aiplatform.user`) on the project. Names only; no key files.
- Locally: `gcloud auth application-default login`, then set the same variables.
- Check `GET /api/v1/health`: `live_enabled` is true; `live_gemini` and `live_provider_label: gemini-live` turn on only after a session got real audio or a transcript back.
- Spend: the caps limit sessions and seconds, not rupees. Watch Billing. `GET /api/v1/cost` shows Live tokens by modality from `usage_metadata`.
- Roll back: `--update-env-vars=SHIPGATE_LIVE=off`.
- How a spoken go is checked in Live. By default the person says "go" after the reviewer passes, and the server binds it to the announced digest. With `SHIPGATE_SPOKEN_BUILD=1` (stricter mode, off by default) the model's `say_go` call must also name the first 4 build characters, and the person's own transcript must hold them too. The transcript is lowercased, number words (zero to nine) become digits, letter names (`ay`/`a`, `bee`, `see`, `dee`, `ee`/`e`, `eff`) become letters, and everything else is dropped. The go counts when at least 3 of the first 4 characters appear in that order. One may be missing because real transcripts drop characters: "Go 5.84" was heard for "five B eight four", and "Go eees." for "E E E F". Otherwise the gate answers "say go and the first four characters of the build again". This is a loose check. It stops a model that fills in the prefix on a bare "go" or "haan". It does not prove the person read all four characters. "ship", "karo" and "kar do" are no longer go words, so "just ship it" is not a go. In browser speech and typed mode the page sends the full digest with the go, so there the go is bound to the build the phone shows, not to characters the person said.

### Cloud Logging audit sink (judge ask 2)

```bash
gcloud run services update ship-gate --region=us-central1 \
  --update-env-vars=SHIPGATE_AUDIT_SINK=cloud-logging,SHIPGATE_GCP_PROJECT=ship-gate
```

- The Cloud Run service account needs **Logs Writer** (`roles/logging.logWriter`).
- Each chain event becomes one entry in log `shipgate-audit`. Its `insertId` is the event hash. `jsonPayload` has `gate_id`, `kind`, `hash`, `prev_hash`, `actor`, `provider_label`, `time`.
- `GET /api/v1/gates/{id}/audit-export` says `integrated: true` only after every event of that gate was written without error, and lists the `insertIds`. `GET /api/v1/gates/{id}/audit-verify` re-walks the hash chain (read only).
- Writes run on a background thread. With request-only CPU, a write can wait for the next request; the console polls, so it drains.
- This is a Cloud Logging audit sink, not a Gemini Enterprise governance integration. The Live API sits under Gemini Enterprise Agent Platform.
- Check in Logs Explorer: `logName="projects/ship-gate/logs/shipgate-audit"`.

### Live release workflow on GitHub Actions (judge ask 1)

`.github/workflows/ship-gate-release.yml` builds `ship-gate/demo-release` (the fictional `demo-payments`, with `esbuild` pinned to `0.28.2` and its lockfile), hashes it, opens a gate through the signed CI webhook (held until the sandbox reports), runs the sandbox (next section), and waits for a spoken go on the phone. When the go is bound to that digest the pipeline re-hashes its own copy of the artefact (and runs the opt-in one-bit tamper test) and calls the ship tool with that digest in `X-Shipgate-Artefact-Sha256`; the server re-hashes its copy too. A gate opened by the CI webhook is shipped by its pipeline only: a ship call without that header is refused with 409, so the phone shows "Bound. The pipeline re-checks the bytes, then deploys." and waits. Only then does the next step re-check the digest and run `npm ci --ignore-scripts=false`. Refused, held, paused, stopped, rolled back, unreachable or timed out all fail the job. At the end it prints the gate id, the console link (`<SERVICE_URL>/?gate=<id>`) and latency by source from `/api/v1/latency/decisions`.

One-time setup (names only; never paste a value into a file):

1. Make a random secret locally, for example `openssl rand -hex 32`. Do not commit it.
2. GitHub repo settings, Secrets and variables, Actions:
   - secret `SHIPGATE_CI_HMAC_SECRET` = that value;
   - variable `SHIPGATE_API_URL` = `<SERVICE_URL>` (https, no trailing slash).
   Or with the CLI: `gh secret set SHIPGATE_CI_HMAC_SECRET` (it prompts) and `gh variable set SHIPGATE_API_URL --body <SERVICE_URL>`.
3. Cloud Run, same value: `gcloud run services update ship-gate --region=us-central1 --max-instances=1 --update-env-vars=SHIPGATE_CI_HMAC_SECRET=<value>`. Better: put it in Secret Manager and use `--update-secrets=SHIPGATE_CI_HMAC_SECRET=<secret-name>:latest` (the service account then needs Secret Manager Secret Accessor).
4. Keep `--max-instances=1`. Gates live in memory (with an optional Firestore copy), so a second instance would not know the gate.
5. The live npm registry flag must be on for this run, so the gate reads `esbuild@0.28.2` from the real registry: `SHIPGATE_REGISTRY=live` (and `SHIPGATE_DEMO_PACKAGE=esbuild@0.28.2`, the default).

Run it: Actions tab, "ship-gate release", Run workflow (optional `wait_seconds`, default 600). Or push to branch `demo/release`. Or `gh workflow run ship-gate-release.yml`. Then answer the phone: say why, then go.

Local dry run against a local API: `SHIPGATE_API_URL=http://127.0.0.1:8741 python3 ship-gate/scripts/ci_release_gate.py`.

### Google Cloud Build

`ship-gate/examples/cloud-build/cloudbuild.yaml` builds an artefact, runs the shell example as a gate step, and deploys only after the gate step exits 0 (a spoken go bound to that digest). Any other exit fails the build. The signing key comes from the Secret Manager secret `shipgate-ci-hmac` through `availableSecrets` and `secretEnv`; the Cloud Build service account needs `roles/secretmanager.secretAccessor` on that secret. Run it with `gcloud builds submit --config ship-gate/examples/cloud-build/cloudbuild.yaml --substitutions=_SHIPGATE_API_URL=<SERVICE_URL>,_SERVICE=demo-payments`. Setup and trigger: `ship-gate/examples/cloud-build/README.md`. The full Chai Shop release (sandbox, spoken go, 10 percent canary on Cloud Run, health follow with widen and roll back) is `ship-gate/examples/cloud-build/chai-shop-release.yaml`. Real runs of 12 and 13 Dec 2026 (held and failed closed on silence; a bound go refused with 409 on a changed digest; a canary rehearsal rolled back) are listed in that folder's README.

### Sandbox integration before the phone rings

`ship-gate/sandbox/` adds the new package to a tiny React app (`ship-gate/demo-release/app`) on the throwaway Actions runner and runs resolve, npm audit plus OSV, the install scripts with the network cut, build and tests, and React checks. Details and limits: `ship-gate/sandbox/README.md`.

- Package code never runs on the server or Cloud Run. The server only takes HMAC-signed events (`POST /api/v1/gates/{id}/sandbox-events`) and one signed report (`POST /api/v1/gates/{id}/sandbox-report`), and a report can only tighten the gate.
- In the workflow it is the local composite action `./ship-gate/sandbox`. The sandbox step gets no secret. A separate sender process holds `SHIPGATE_CI_HMAC_SECRET`, from stdin.
- The gate pages the phone only after the report, or after 900 s with no report, which holds.
- No new setup: it uses the same `SHIPGATE_API_URL` variable and `SHIPGATE_CI_HMAC_SECRET` secret. Linux needs `strace` (the action installs it) and a network namespace (`unshare -rn`, or `sudo -n unshare -n` on runners that block unprivileged user namespaces).
- Local run on a Mac (uses `sandbox-exec` plus a Node hook): `cd ship-gate/sandbox && python3 sandbox.py --add esbuild@0.28.2`. Run it from a normal terminal.
- Demo replay without a runner: release line `ship demo-sandbox`, labelled `REPLAY · recorded sandbox run` (a recorded macOS run against a fictional bad package).
- The Linux path runs in the Chai Shop pipeline (public runs, 4 to 6 Dec 2026).

## 6. Run the demo from scratch

On Cloud Run nothing needs to be started: open https://ship-gate-387831123481.us-central1.run.app for the console and `/phone` on the same URL for the phone page. There `ship demo-payments` reads the live npm package `esbuild@0.28.2`, and the bit flip route is off.

Local, about two minutes:

```bash
# terminal 1
cd ship-gate/backend && SHIPGATE_ALLOW_FIXTURE_MUTATION=1 uv run uvicorn shipgate.main:app --host 127.0.0.1 --port 8741 --timeout-graceful-shutdown 5
# terminal 2
cd ship-gate/packages/web-console && npm install && npm run dev      # then open http://127.0.0.1:8742
# phone: no third terminal. Open http://127.0.0.1:8741/phone in Chrome (the backend serves the phone page).
```

1. In the console, type `ship demo-payments` and press **Ask the phone**. Or `curl -s -X POST http://127.0.0.1:8741/api/v1/talk -H 'content-type: application/json' -d '{"text":"ship demo-payments"}'`.
2. The fixture is the fictional package `tzdata-lite` 1.0.0 (published under 72 hours ago, runs a postinstall script) on service `demo-payments`. `install lodahs` opens the lookalike line instead, which no spoken reason can clear. The gate opens as `awaiting` with decision `hold`. The phone prompt says why and reads the artefact hash.
3. Say "go". It is refused: `reviewer has not passed`.
4. Say a vague reason ("just needed it"). The fake reviewer asks a follow-up.
5. Say a reason that names the package, accepts the risk, and lists every risky rule id the prompt read out. Verdict `pass`.
6. Say "go" with the artefact hash. It is accepted and bound. Then call the ship tool, which the phone app does for you: `POST /api/v1/gates/{gate_id}/tools/ship` with header `X-Shipgate-Voice-Session: {session_id}`. Status becomes `rolling_out` at 10 percent.
7. For the bit-flip proof, call `POST /api/v1/gates/{gate_id}/fixture/flip-artefact-bit` after the go and before ship (needs `SHIPGATE_ALLOW_FIXTURE_MUTATION=1`). The ship call returns 409 `artefact hash changed` and the gate becomes `rejected`.
8. Look at the console: latency panel (n goes from 0 to 1 after a completed run), the Proof view (audit chain, and Cloud Logging entry ids when the sink is on), and the Judges’ asks view (cost model labelled ASSUMPTION until a measured run exists).

A scripted run of steps 1 to 7 against the in-process app (FastAPI test client, fake model) was checked on 2 Dec: go before review refused, vague answer refused, the full-id answer passed, go bound, ship accepted (200, `rolling_out`), and with a flipped bit the ship call returned 409. On Cloud Run, the Gemini text investigation, the Cloud Logging sink and the live npm and OSV lookups were verified by 3 Dec. Both were run later: spoken Gemini Live sessions on 4 Dec 2026, and GitHub Actions releases from Chai Shop on 4 to 6 Dec 2026 (public runs).

### Model locations (checked 2 Dec 2026 in the Gemini Enterprise Agent Platform model docs)

- `SHIPGATE_GEMINI_LOCATION` (default `global`): location for the text model `gemini-3.8-flash`, which is served in `global`, `us` and `eu`, not in `us-central1`.
- `SHIPGATE_LIVE_REGION` (default: `SHIPGATE_GCP_REGION`): location for `gemini-3.8-live`, served in `us-central1`, `asia-south1`, `us` and `eu`. `asia-south1` (Mumbai) is closer to India.

### Speed settings (measured on Cloud Run, 3 Dec 2026)

The live service runs with `SHIPGATE_GEMINI_LOCATION=us`. Same model, same code, measured from a laptop against the service (fake data path off, live npm on). These are the owner's timings from 3 Dec 2026, taken by hand; the raw logs are not in the repo. The recorded numbers with their n are in `ship-gate/evidence/`.

| | `global` | `us` |
| --- | --- | --- |
| Reviewer turn (one spoken reason, low thinking) | 1.8 to 17.9 s over 5 runs, one timed out | 1.4 to 2.3 s over 6 runs, all passed |

Other settings, all with code defaults:

- `SHIPGATE_ASYNC_VERDICT` (default `auto`: on with real Gemini and paid calls): the gate opens and the phone rings before the Gemini investigator finishes. Measured ring time 0.84 to 0.96 s warm (was 4.2 to 7.9 s). The ship tool refuses while the verdict is pending; the verdict can only tighten. `0` restores the old synchronous path.
- `SHIPGATE_VERDICT_TIMEOUT_MS` (default 45000): deadline for that background call. The first call on a fresh instance took 18 to 19 s and hit the 20 s deadline.
- `SHIPGATE_GEMINI_TIMEOUT_MS` (default 20000): deadline for calls someone waits on (the reviewer).
- `SHIPGATE_GEMINI_THINKING` (default `low`) and `SHIPGATE_REVIEW_THINKING` (default `low`): `minimal` was refused by `gemini-3.8-flash`; the default (high) thinking ran past the deadline.
- `SHIPGATE_WARMUP` (default on): one small Gemini call at startup. It counts against the daily cap.
- Gemini Live (first sessions, 3 Dec 2026, typed reason over the phone's text channel, no microphone): connect to ready 0.51 s, ready to first spoken audio 0.47 to 0.50 s, typed reason to reviewer result 2.65 s, to the gate's first audio 3.15 s. Two sessions used 4,719 tokens, $0.0102 at list price. The voice-turn latency panel stays at n = 0 until a person speaks; typed turns are not counted.
- Live tuning: `SHIPGATE_LIVE_SILENCE_MS` (1000) and `SHIPGATE_LIVE_PREFIX_MS` (300) set end of speech; `SHIPGATE_LIVE_VAD=default` keeps the server's (~800 ms). It was 500 ms until 4 Dec 2026. In the first real spoken session that day, 500 ms split one spoken reason at a short pause before its last clause; the reviewer saw only the first half and the gate escalated. So the default is now 1000 ms: a slower reply, but a whole answer.
- Split answers: `SHIPGATE_LIVE_REASON_SETTLE_MS` (700) is how long submit_reason waits after the person's last transcript before the reviewer scores it, so a trailing clause is included. If a second submit_reason comes within `SHIPGATE_LIVE_CONTINUE_S` (6 s) and the gate has not spoken since the first result, it is the rest of the same answer: both parts are reviewed together and count as one answer for the two-failed-answers rule (audit event `live.reason_continued`).
- Reviewer: the Gemini reviewer gets a short rubric (pass needs the purpose and the flagged risk; follow-up when vague or missing either; escalate only for evasive answers) and the flagged risks as fenced data, at temperature 0. A model "escalate" is honoured at once and names a second approver. Any reply other than one of the three words is a follow-up.
- Voice-turn latency is end of speech to the first gate audio after it. That audio usually comes in a later turn, after the submit_reason result, so the number includes the reviewer's time: the wait the person hears. Typed answers are not counted. `SHIPGATE_LIVE_ASYNC_REASON` (on) makes submit_reason NON_BLOCKING. The kickoff carries the hold reasons, and tools run off the event loop.
- `POST /api/v1/warm` prewarms the instance and the Gemini text path (at most once per `SHIPGATE_WARM_EVERY_S`, 600 s). The release workflow, the console and the phone page call it when they start.
- More speed settings (all on by default): `SHIPGATE_VERDICT_HEDGE_S` (8 s; a second identical verdict request if the first is slow, first good answer wins; 0 turns it off), `SHIPGATE_REVIEW_PREFETCH` (the reviewer starts on the person's final transcript or typed answer, reused only for the same words and package), the OSV read starts with the npm reads, and the npm version document is read alongside the packument.
- Call lifecycle: `SHIPGATE_RING_TIMEOUT_S` (300 s) closes a call to held after that long with no sign of life and no silence countdown running (twice that once a reason was given). `POST /api/v1/voice/<sid>/activity` (typing) pushes a running silence countdown out; silence also waits while the Gemini verdict is pending, and no go counts until it lands.
- Measured on revision ship-gate-00025 (3 Dec 2026, warm, from a laptop): ring 0.69 to 0.91 s; background verdict 1.9 to 8.1 s after the ring; reviewer turn over HTTP 2.1 to 2.8 s; Gemini Live with a typed reason: setup 0.50 s, first audio 0.46 s after ready, reviewer result 2.17 s after the reason, gate audio 2.65 s.
- The service scales to zero. The first release after idle rings in about 3.3 s and its verdict can take 10 to 14 s, because Cloud Run throttles CPU between requests. Open the site once before a demo. Keeping one instance warm (`--min-instances=1`, optionally `--no-cpu-throttling`) removes this at a cost; see the Cloud Run pricing page.
