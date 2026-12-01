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
uv run uvicorn shipgate.main:app --host 127.0.0.1 --port 8741
```

You should see a log line `SHIPGATE_LLM=fake provider=fake-LLM live_gemini=false. This is not live Gemini.` Check it:

```bash
curl -s http://127.0.0.1:8741/api/v1/health
```

Expected: `"ok": true`, `"llm": "fake"`, `"provider_label": "fake-LLM"`, `"live_gemini": false`. Interactive API docs are at `http://127.0.0.1:8741/docs`.

To reach it from a phone on the same Wi-Fi, bind to `0.0.0.0` instead of `127.0.0.1`. Do that only on a network you trust: the API has no auth.

### Web console (port 8742)

```bash
cd ship-gate/packages/web-console
npm install
npm run dev
```

Open `http://127.0.0.1:8742`. `npm ci` and `npm run build` were run on 2 Dec and passed. Vite proxies `/api`, `/healthz` and `/ws` to `http://127.0.0.1:8741`, so start the backend first. The proxy target is fixed in `vite.config.ts`. To point the console at another backend, change `target` there. Nothing reads an env var for it.

Build and lint: `npm run build` (runs `tsc -b`, then Vite) and `npm run lint`.

### Phone app (Expo)

```bash
cd ship-gate/packages/mobile-expo
npm install
npm run typecheck
npx expo install react-dom react-native-web    # the web target needs these. They are NOT in package.json today
EXPO_PUBLIC_SHIPGATE_API=http://127.0.0.1:8741 npx expo start --web
```

`npm ci` and `npm run typecheck` were run on 2 Dec and passed. `expo start --web` was **not** run. It will fail until `react-dom` and `react-native-web` are installed (they are not in `package.json`). Those two installs would change `package.json` and the lockfile, so commit them if you keep the web target.

- The default API is `http://127.0.0.1:8741`. On a real phone use your laptop's LAN address. On the Android emulator the laptop is `10.0.2.2`.
- `EXPO_PUBLIC_SHIPGATE_HARNESS=1` adds a "Test harness line" button that plays scripted lines (Hinglish go, hold, swap, allow once, barge-in, a why).
- **Voice caveat.** The app calls browser `SpeechRecognition` and `speechSynthesis`. Chrome has them, so the web target should work once the two packages above are added (untested). They do not exist in React Native on Android. The Android build cannot listen or speak until native speech modules are added. See `HANDOVER.md` and doc 08.
- Android preview APK (needs an Expo login, not run yet): `npx eas-cli build --profile preview --platform android`. The `preview` profile in `eas.json` builds an APK with internal distribution.

### Install-gate shims

`ship-gate/packages/install-guard/bin/` holds `npm` and `npx` shims. Put that folder first on `PATH`, or set `SHIPGATE_REAL_NPM` to the real npm. `SHIPGATE_API_URL` tells the shim where the gate is (default the local API). If the API is down, resolution fails, or the answer is anything but an exact `allow`, nothing is installed.

## 3. Tests

```bash
cd ship-gate/backend
uv run pytest          # 122 passed, about 6 seconds
```

Other scripts (from `ship-gate/`, with the backend not already on port 8766):

```bash
python3 scripts/run_e2e.py                # 29 of 31 passed on 2 Dec. See HANDOVER.md, known bug 12.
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
| `SHIPGATE_ALLOW_PAID_CALLS` | unset | Must be `1` for any Gemini call. With `SHIPGATE_LLM=gemini` and this unset, the gate fails closed and says `gemini-disabled`. |
| `SHIPGATE_REVIEWER` | unset (fake reviewer) | `gemini` switches the reviewer to Vertex. Needs paid calls, a project and a region, else it asks a follow-up and calls nothing. |
| `SHIPGATE_GCP_PROJECT`, `SHIPGATE_GCP_REGION` | unset | Vertex project and region. The reviewer also accepts `GOOGLE_CLOUD_PROJECT` and `GOOGLE_CLOUD_LOCATION`. Cloud Run does not set these for you. |
| `GEMINI_API_KEY` | unset | Developer API key, used if no project is set. Prefer Vertex. |
| `SHIPGATE_GEMINI_MODEL` | `gemini-3.8-flash` | Model id for `generate_content`. Not confirmed on Vertex. |
| `SHIPGATE_MAX_CALLS` | `8` | Per-process cap on investigation calls. Does not cover the reviewer. |
| `SHIPGATE_MAX_TOKENS` | `50000` | Per-process token cap, same coverage. |
| `SHIPGATE_LIVE`, `SHIPGATE_LIVE_MODEL` | unset, `gemini-3.1-flash-live-preview` | Live relay switch and model. Needs `SHIPGATE_LLM=gemini`, paid calls and a credential. |

**Behaviour**

| Name | Default | What it does |
| --- | --- | --- |
| `SHIPGATE_SILENCE_SECONDS` | `8` | Silence deadline before the safe route. |
| `SHIPGATE_APPROVER_POLICY` | off | `1` means a spoken go or load-it must come from a CODEOWNERS approver. |
| `SHIPGATE_IDENTITY`, `SHIPGATE_IDENTITY_LIVE` | `off` | `off`, `fake` (tests) or `iap` (header shape only). |
| `SHIPGATE_ADVISORY_MODE` | `live` (API), `fixture` (tests and preinstall) | `live` queries OSV.dev for `/api/v1/install/check`. |
| `SHIPGATE_PROVENANCE_MODE` | `fixture` | Provenance check source. |
| `SHIPGATE_PIPELINE` | unset (fixture) | `live` raises. Only the `demo-payments` fixture works. |
| `SHIPGATE_AUDIT_PATH` | `backend/.shipgate-audit/audit.jsonl` | Where the chain is written. |
| `SHIPGATE_CI_HMAC_SECRET` | unset | HMAC secret for `POST /api/v1/ci/webhook`. Unset plus non-loopback caller means 401. |
| `SHIPGATE_ALLOW_FIXTURE_MUTATION` | unset | `1` enables the one-bit-flip demo route. Leave off in any shared deploy. |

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

This is the command that worked in Cloud Shell for revision `ship-gate-00001-7rp`. Notes:

- For a demo, use `--max-instances=1`. State is in memory (HANDOVER.md, known bug 3).
- `--set-env-vars` replaces the whole set. To add one variable later, use `--update-env-vars`.
- The Dockerfile copies `backend`, `config` and `fixtures`, installs the backend, and runs uvicorn on `${PORT:-8080}`. The demo fixture and price file must stay in the image.
- Find the URL: `gcloud run services describe ship-gate --region=us-central1 --format='value(status.url)'`. Call it `<SERVICE_URL>` below.
- Cloud Run reserves `/healthz` on `run.app` URLs. Use `/api/v1/health`. It exists from commit `de46ddf`, which is not deployed yet. Redeploy to get it.
- Live OpenAPI: `<SERVICE_URL>/openapi.json`. Docs: `<SERVICE_URL>/docs`.

Smoke test after a deploy:

```bash
curl -s <SERVICE_URL>/api/v1/health
curl -s <SERVICE_URL>/api/v1/cost
curl -s <SERVICE_URL>/api/v1/governance/enterprise
```

### Switching on real Gemini (needs the owner's okay, inside the cap)

Not done yet. Before you do it, fix HANDOVER.md bugs 6 and 7. Then:

```bash
gcloud run services update ship-gate --region=us-central1 --max-instances=1 \
  --update-env-vars=SHIPGATE_LLM=gemini,SHIPGATE_ALLOW_PAID_CALLS=1,SHIPGATE_REVIEWER=gemini,SHIPGATE_GCP_PROJECT=ship-gate,SHIPGATE_GCP_REGION=us-central1
```

The Cloud Run service account also needs permission to call Vertex AI (the usual role is `roles/aiplatform.user`; check this). Confirm the model id exists in the region first. Roll back with `SHIPGATE_LLM=fake`.

## 6. Run the demo from scratch

Local, about two minutes:

```bash
# terminal 1
cd ship-gate/backend && SHIPGATE_ALLOW_FIXTURE_MUTATION=1 uv run uvicorn shipgate.main:app --host 127.0.0.1 --port 8741
# terminal 2
cd ship-gate/packages/web-console && npm install && npm run dev      # then open http://127.0.0.1:8742
# terminal 3 (phone, in Chrome)
cd ship-gate/packages/mobile-expo && npm install && npx expo start --web
```

1. In the console, type `ship demo-payments` and press **Ask the phone**. Or `curl -s -X POST http://127.0.0.1:8741/api/v1/talk -H 'content-type: application/json' -d '{"text":"ship demo-payments"}'`.
2. The fixture is package `lodahs` 9.9.9 (new publish, install script, new publisher, a near miss of `lodash`) on service `demo-payments`, image digest `sha256:` followed by 64 `c`. The gate opens as `awaiting` with decision `hold`. The phone prompt says why and reads the artefact hash.
3. Say "go". It is refused: `reviewer has not passed`.
4. Say a vague reason ("just needed it"). The fake reviewer asks a follow-up.
5. Say a reason that names the package, accepts the risk, and lists every risky rule id the prompt read out. Verdict `pass`.
6. Say "go" with the artefact hash. It is accepted and bound. Then call the ship tool, which the phone app does for you: `POST /api/v1/gates/{gate_id}/tools/ship` with header `X-Shipgate-Voice-Session: {session_id}`. Status becomes `rolling_out` at 10 percent.
7. For the bit-flip proof, call `POST /api/v1/gates/{gate_id}/fixture/flip-artefact-bit` after the go and before ship (needs `SHIPGATE_ALLOW_FIXTURE_MUTATION=1`). The ship call returns 409 `artefact hash changed` and the gate becomes `rejected`.
8. Look at the console: latency panel (n goes from 0 to 1 after a completed run), governance view (`Gemini Enterprise-ready`, not integrated), cost meter (blank prices), audit chain.

A scripted run of steps 1 to 7 against the in-process app (FastAPI test client, fake model) was checked on 2 Dec: go before review refused, vague answer refused, the full-id answer passed, go bound, ship accepted (200, `rolling_out`), and with a flipped bit the ship call returned 409. I did not run these steps against the Cloud Run URL, a browser, or a phone.
