# Ship Gate

**A voice gate for installs and releases, built on Gemini Live and Gemini on Vertex AI.**

Installing a package or shipping a release usually takes one click, and nobody asks why. Ship Gate adds a phone call. A new npm package or a release is held, the approver's phone rings, and Gemini Live says why it is held and asks why you need it. A Gemini reviewer checks the spoken reason. Only then does a spoken "go" count, and it is bound to the SHA-256 of that exact build. A changed bit gets HTTP 409. Entry for Build with Google Gemini, problem statement 04 (Real-World Voice AI).

- **Demo video (2 minutes):** VIDEO_LINK_TBD
- **Live service:** https://ship-gate-387831123481.us-central1.run.app (health: [/api/v1/health](https://ship-gate-387831123481.us-central1.run.app/api/v1/health))
- **First video (6 Dec, 1:58):** https://youtu.be/DkFJewOEcpc

## Contents

1. [The story](#the-story)
2. [System design](#system-design): diagram, Google products, invariants
3. [Voice check](#voice-check)
4. [Setup and run](#setup-and-run): local, your own Google Cloud, guard a laptop, add the gate to CI
5. [Links](#links)
6. [Platforms](#platforms)
7. [Rate limits and safety](#rate-limits-and-safety)
8. [What the judges asked for, and what we did](#what-the-judges-asked-for-and-what-we-did)
9. [What works today, and what does not](#what-works-today-and-what-does-not)
10. [Honesty notes, licence and credits](#honesty-notes-licence-and-credits)

[![Watch the demo video](docs/images/hero.jpg)](https://youtu.be/DkFJewOEcpc)

## The story

Chai Shop is a small fictional test shop on Cloud Run. Today it adds card payments.

- **The install is held.** A developer runs `npm install` for the new payment package. npm points at Ship Gate, so the new version is held and the approver's phone rings once for the whole install.
- **The phone asks why.** Gemini Live says what the checks found and asks why the package is needed.
- **The voice check catches a hesitant answer.** "I think it should be fine, maybe." The words might pass, but the gate measured the hedge words and the rising end, so it asks one more question: what exactly did you check?
- **The reason and the go are bound to the build.** A clear reason passes the Gemini reviewer. The spoken "go" is bound to the package's digest, and only those exact bytes are served.
- **The release runs on Cloud Build.** The new code runs in a sandbox with the network cut. The phone rings again. "Just ship it" is refused. A real reason and a go let the pipeline re-hash the bytes and deploy a 10 percent canary on Cloud Run.
- **The canary goes bad, and a sentence rolls it back.** A test fault raises checkout errors on the new revision. Ship Gate sees the spike and calls back. "Roll it back" moves all traffic to the previous revision.

## System design

```mermaid
flowchart LR
    subgraph LAPTOP["Developer laptop"]
        NPM["npm install"]
    end
    subgraph CB["Cloud Build pipeline"]
        SBX["sandbox<br/>network cut"]
        WAIT["gate-wait<br/>holds for a spoken go"]
        RPK["repack-and-check<br/>re-hash, 409 on a change"]
        CAN["deploy-canary<br/>10 percent"]
        FOL["follow<br/>widen or roll back"]
        SBX --> WAIT --> RPK --> CAN --> FOL
    end
    subgraph SG["Ship Gate on Cloud Run"]
        PROXY["npm registry proxy"]
        ENG["gate engine<br/>plain code decides"]
        REL["Gemini Live relay<br/>7 tools, no ship tool"]
        AUD["audit hash chain"]
    end
    subgraph G["Google Cloud"]
        INV["Gemini on Vertex AI<br/>investigator, via Google ADK"]
        REV["Gemini on Vertex AI<br/>reviewer"]
        LIVE["Gemini Live API"]
        FS[("Firestore<br/>gate state")]
        LOG[("Cloud Logging<br/>shipgate-audit")]
        RUN["Cloud Run<br/>Chai Shop revisions"]
    end
    PHONE["Android app or /phone page"]

    NPM -->|"every download"| PROXY --> ENG
    SBX -->|"signed report"| ENG
    WAIT <-->|"signed webhook"| ENG
    RPK -->|"digest"| ENG
    FOL <-->|"signed health reports"| ENG
    CAN --> RUN
    FOL --> RUN
    ENG --> INV
    ENG -->|"spoken reason"| REV
    ENG <--> REL
    REL <-->|"audio and tool calls"| LIVE
    PHONE <-->|"WebSocket audio"| REL
    ENG <--> FS
    ENG --> AUD --> LOG
```

The gate engine decides, in plain code. Gemini explains, asks and judges the reason; it has no tool that ships. The pipeline moves traffic; Ship Gate holds no Cloud Run permission on the app it guards.

| Google product | What it does here | Where to check |
| --- | --- | --- |
| Gemini on Vertex AI (investigator) | Writes the hold reasons, each citing an evidence line such as `[E1:3]` | `shipgate/llm.py`; health `"llm": "gemini"` |
| Google ADK | Runs the investigator's tool step in Gemini mode | `shipgate/tools.py`; health `agent_runtime.mode: "adk"` |
| Gemini on Vertex AI (reviewer) | Judges the spoken reason: pass, or a follow-up question | `shipgate/reviewer.py`; health `"reviewer_label": "gemini-reviewer"` |
| Gemini Live API | The voice call, through a server relay; the phone holds no key | `shipgate/live_relay.py`; health `"live_model"` |
| Cloud Run | Hosts Ship Gate; in the Cloud Build release it also runs the 10 percent canary | the live URL; `ship-gate/examples/cloud-build/cloud-run-canary.sh` |
| Cloud Build | The release pipeline: sandbox, gate-wait, repack-and-check, image, canary, follow | `ship-gate/examples/cloud-build/chai-shop-release.yaml` |
| Firestore | Gates, sessions, audit events and the approvals ledger survive a restart | `shipgate/state_store.py`; health `"state_backend": "firestore"` |
| Cloud Logging | A copy of every audit event, insertId = event hash | `shipgate/audit_sink.py`; log `shipgate-audit` |
| Secret Manager | The CI signing key `shipgate-ci-hmac` for Cloud Build | `availableSecrets` in both Cloud Build files |
| Artifact Registry | Holds the release image built from the approved bytes | step `image` in `chai-shop-release.yaml` |

Paths are under `ship-gate/backend/`. The health values were read from the live service on 13 Dec 2026.

**Invariants.** Each one has tests in `ship-gate/backend/tests`.

- **Voice on every install and every release.** No auto-pass. Risk changes the words the phone speaks, never whether it asks. An install burst makes one call; only versions a person voiced are served again without a call.
- **The reviewer must pass the reason first.** A go before a reviewer pass is refused. Two failed answers escalate to a second approver.
- **The go is bound to the digest.** The ship step re-hashes the bytes. A different digest gets HTTP 409 and the gate is rejected.
- **The model can only tighten.** `policy_floor.tighten_route` keeps the stricter of the rules and the model. A model cannot loosen a route, set a price or pick a time.
- **Fail closed.** An unknown provider, a parse error, a timeout, an unreachable API or silence holds or blocks. Silence during a moving rollout rolls it back.

## Voice check

Code: [`ship-gate/backend/shipgate/voice_check.py`](ship-gate/backend/shipgate/voice_check.py).

The phone measures how an answer was said and sends numbers only, never audio: speech span, pauses, median pitch, mean loudness, and the pitch slope over the last 600 ms (the inflection). The server adds pace (words a minute) and hedge words from the transcript ("I think", "maybe", "probably", "not sure" and others). It then labels the answer's certainty with a fixed rule, no model:

| Label | Rule (first match wins) |
| --- | --- |
| Hedging | 2 or more hedge words |
| Not measured | delivery data missing or invalid (never Confident by default) |
| Unsure | 1 hedge word, and a rising end (above +3 semitones a second) or more than 1.5 s of pauses |
| Rushed | over 210 words a minute in an answer under 6 s |
| Confident | anything else |

A tone (Calm, Confident, Hesitant, Tense, Rushed) is estimated from pitch, loudness and pace. It is shown on the card and never used for a decision.

**Why the call asks a follow-up.** A reason can read well and still sound unsure. If the reviewer passed the reason but the answer was Unsure or Hedging, the gate turns that pass into one more question: "You sounded unsure. What exactly did you check?" The call speaks it with the measured facts ("you said 'maybe' twice, and your voice rose at the end"). Those words are fixed in code, never model text. At most two such questions in a gate.

**It can only tighten.** `voice_check.tighten` can turn a pass into a question. It never turns a follow-up, a fail or an escalation into a pass. Voice is not identity: identity comes from the paired phone.

## Setup and run

**Tested on macOS, 13 Dec 2026,** in a fresh copy of this branch with the default fake model: steps 1, 2, 3, 5 and 6, the one-line installer and the registry proxy check. Each step says what was not tested and why. The workflow `.github/workflows/readme-check.yml` runs steps 1, 2, 3 and 6 on Linux, macOS and Windows on every push and pull request (see [Platforms](#platforms)).

You need git, Python 3.11 or newer, [uv](https://docs.astral.sh/uv/) and Node 22.

### a. Local in 5 minutes, no key

The model defaults to a stub: `SHIPGATE_LLM=fake`, labelled `fake-LLM`. The stub reviewer says "Not Gemini". Nothing calls Google.

**1. Install.**
```bash
git clone https://github.com/ak9381/shipgate
cd shipgate/ship-gate/backend
uv sync
cd ../packages/web-console
npm ci
cd ../../backend
```

**2. Open one gate end to end, with no key.** Start the server in one terminal:
```bash
uv run uvicorn shipgate.main:app --host 127.0.0.1 --port 8741
# log line: SHIPGATE_LLM=fake provider=fake-LLM live_gemini=false. This is not live Gemini.
```
In a second terminal, open the fictional `demo-payments` release, say "go" too early, give a vague reason, a real one, then "go", then ship. This is the same path the phone takes.

bash:
```bash
B=http://127.0.0.1:8741
curl -s $B/api/v1/health | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d["llm"], d["provider_label"], d["reviewer_label"])'
R=$(curl -s -X POST $B/api/v1/talk -H 'content-type: application/json' -d '{"text":"ship demo-payments"}')
read G V H < <(printf '%s' "$R" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d["gate_id"], d["session_id"], d["gate"]["artefact_sha256"])')
say() { curl -s -X POST $B/api/v1/voice/$V/utterance -H 'content-type: application/json' \
  -d "{\"text\":\"$1\",\"artefact_sha256\":\"$H\"}" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d["intent"], d["accepted"], d.get("reason"), d["status"])'; }
say "go"
say "just ship it"
say "I need tzdata-lite for the timezone fix in demo-payments. It is a new package with a postinstall script and I accept the risk."
say "go"
curl -s -X POST $B/api/v1/gates/$G/tools/ship -H "X-Shipgate-Voice-Session: $V" -H "X-Shipgate-Artefact-Sha256: $H"; echo
```
PowerShell:
```powershell
$B = "http://127.0.0.1:8741"
$h = Invoke-RestMethod "$B/api/v1/health"; "$($h.llm) $($h.provider_label) $($h.reviewer_label)"
$r = Invoke-RestMethod -Method Post "$B/api/v1/talk" -ContentType "application/json" -Body '{"text":"ship demo-payments"}'
$G = $r.gate_id; $V = $r.session_id; $H = $r.gate.artefact_sha256
function Say($t) { $a = Invoke-RestMethod -Method Post "$B/api/v1/voice/$V/utterance" -ContentType "application/json" -Body (@{text = $t; artefact_sha256 = $H} | ConvertTo-Json); "$($a.intent) $($a.accepted) $($a.reason) $($a.status)" }
Say "go"
Say "just ship it"
Say "I need tzdata-lite for the timezone fix in demo-payments. It is a new package with a postinstall script and I accept the risk."
Say "go"
Invoke-RestMethod -Method Post "$B/api/v1/gates/$G/tools/ship" -Headers @{"X-Shipgate-Voice-Session" = $V; "X-Shipgate-Artefact-Sha256" = $H} | ConvertTo-Json -Compress
```
Output of the bash block on macOS, 13 Dec 2026. The PowerShell block was not run on this Mac; CI runs it on Windows.
```text
fake fake-LLM fake-reviewer. Not Gemini.
go False reviewer has not passed awaiting
reason False ask_follow_up held
reason True None held
go True None held
{"accepted":true,"status_code":200,"status":"rolling_out","rollout":{"percent":10,"paused":false,"error_rate":null,"baseline_error_rate":null},"artefact_sha256":"e3dac0fe1f10c8592b3f267de66bffe4398632659a0a90e8086493984dcf8723"}
```
Ship a new gate with a different digest and it returns HTTP 409, `"The artefact the pipeline is about to deploy is not the approved build."`, and the gate is `rejected`.

**3. Rebuild the data from the repo.** From `ship-gate/backend`, with the server still up. The replays ask OSV.dev about the `lodahs` lookalike; with no network that lookup fails closed and blocks it.
```bash
uv run python ../scripts/seed_replays.py
uv run python ../eval/run_eval.py --no-write
uv run python ../scripts/verify_snapshot.py ../evidence/snapshot-2026-12-06.json
```
On 13 Dec 2026: the poisoned npm replay was blocked and the others held; the eval printed `Passed: 51 of 51` and 37 of 37 threat cases; the snapshot chain printed `{"count": 499, "index": null, "ok": true}`.

**4. Real Gemini with your own project** (paid calls on your account). **Not tested here:** this README run made no paid call. Stop the step 2 server, set the variables, start it again.

bash:
```bash
gcloud auth application-default login
export SHIPGATE_LLM=gemini SHIPGATE_ALLOW_PAID_CALLS=1 SHIPGATE_REVIEWER=gemini SHIPGATE_LIVE=gemini
export SHIPGATE_GCP_PROJECT=your-project-id SHIPGATE_GCP_REGION=us-central1
uv run uvicorn shipgate.main:app --host 127.0.0.1 --port 8741
```
PowerShell:
```powershell
gcloud auth application-default login
$env:SHIPGATE_LLM = "gemini"; $env:SHIPGATE_ALLOW_PAID_CALLS = "1"; $env:SHIPGATE_REVIEWER = "gemini"; $env:SHIPGATE_LIVE = "gemini"
$env:SHIPGATE_GCP_PROJECT = "your-project-id"; $env:SHIPGATE_GCP_REGION = "us-central1"
uv run uvicorn shipgate.main:app --host 127.0.0.1 --port 8741
```
With `SHIPGATE_LLM=gemini` and no `SHIPGATE_ALLOW_PAID_CALLS=1`, the gate fails closed and says `gemini-disabled`. Keep the project id in your shell; the app reads no `.env` file.

**5. The console and the phone page.** With the server running, in another terminal:
```bash
cd ../packages/web-console
npm run dev
```
Open `http://127.0.0.1:8742` for the console (Vite proxies `/api` to 8741) and `http://127.0.0.1:8741/phone` for the phone page. Type `ship demo-payments` on the canvas. Both answered HTTP 200 on 13 Dec 2026.

**6. Tests.** From `ship-gate/backend`, then the console:
```bash
uv run pytest
cd ../packages/web-console
npm test
npm run build
```
On 13 Dec 2026: 1532 passed, 3 skipped; console tests 35 of 35; the build passed.

The API is FastAPI; interactive docs are at `http://127.0.0.1:8741/docs`. There is no MCP server. Pipelines call the API through the GitHub Action, the `shipgate` CLI (`ship-gate/cli/shipgate.py`) or the Cloud Build steps.

### b. Deploy to your own Google Cloud

**Not tested here:** this README run deployed nothing. These are the steps behind the live service; every flag and role is in [SETUP.md](SETUP.md#5-google-cloud).

1. Enable Cloud Run, Vertex AI, Firestore (Native mode), Cloud Logging, Secret Manager, Cloud Build and Artifact Registry in your project.
2. Deploy from the repo root (the Dockerfile is in `ship-gate/`). Keep one instance; gate state lives in one process:
   ```bash
   gcloud run deploy ship-gate --region=us-central1 --source=ship-gate --allow-unauthenticated --max-instances=1 --set-env-vars=SHIPGATE_LLM=fake
   ```
3. Turn on Gemini, Live, Firestore state and the Cloud Logging copy. The service account needs `roles/aiplatform.user`, `roles/datastore.user` and `roles/logging.logWriter`:
   ```bash
   gcloud run services update ship-gate --region=us-central1 --max-instances=1 \
     --update-env-vars=SHIPGATE_LLM=gemini,SHIPGATE_ALLOW_PAID_CALLS=1,SHIPGATE_REVIEWER=gemini,SHIPGATE_LIVE=gemini,SHIPGATE_GCP_PROJECT=your-project-id,SHIPGATE_GCP_REGION=us-central1,SHIPGATE_STATE=firestore,SHIPGATE_AUDIT_SINK=cloud-logging
   ```
4. Put the CI signing key in Secret Manager and give it to the service, never on a command line or in a file: `--update-secrets=SHIPGATE_CI_HMAC_SECRET=<secret-name>:latest`. Phone pairing needs `SHIPGATE_DEVICE_AUTH=1` and a `SHIPGATE_DEVICE_KEY` of at least 32 bytes, also from Secret Manager.
5. Check: `curl -s <your-service-url>/api/v1/health` shows `"llm": "gemini"`, `"state_backend": "firestore"` and `agent_runtime.mode`.

### c. Guard a laptop

The `shipgate` CLI has two switches. The installer writes only to `~/.shipgate`, checks every file against the server's SHA-256 manifest, and asks before it touches your PATH.

bash (macOS, Linux):
```bash
curl -fsSL https://<your-gate>/install.sh | sh
shipgate registry on        # npm downloads every package through the gate (edits ~/.npmrc, asks first)
shipgate guard on           # npm and npx ask the gate before an install (edits your shell profile, asks first)
```
PowerShell (Windows):
```powershell
irm https://<your-gate>/install.ps1 | iex
shipgate registry on
shipgate guard on
```
`shipgate registry off` puts `~/.npmrc` back byte for byte; `shipgate uninstall` removes it all. `registry on` needs `SHIPGATE_TEAM_ID` and `SHIPGATE_TEAM_KEY` from your server's `SHIPGATE_TEAM_KEYS`; the token it writes is a signature for this laptop's name, never the team key. A project `.npmrc`, `npm --registry` or `npm_config_registry` skips the gate. Details: [SETUP.md](SETUP.md#point-npm-at-the-gate).

**Pair a phone.** The server's owner does this, with their own secrets. With pairing on, the owner clicks **Pair a phone** in the console and gets a one-use code (10 minutes) and a QR code. The approver opens `/phone` and types the code. Only a paired phone can answer a CI release, and only a CODEOWNERS approver can say go. Step by step: [ship-gate/docs/CONNECT.md](ship-gate/docs/CONNECT.md).

**Tested on macOS, 13 Dec 2026, with a temporary home folder:** the installer from a local server, `shipgate --help` and `guard status`; and `ship-gate/scripts/registry_e2e.py`, which runs real npm through a local gate with a fake upstream. All 7 checks passed: a new install held, a voiced allow served, a malicious and a tampered package never installed, `registry off` restored `.npmrc`. **Not re-tested today on a real home folder:** `guard on` and `registry on` change the user's own npm and shell setup, which this run must not touch. **Pairing: not tested here,** it needs the owner's device key.

### d. Add the gate to CI

**Cloud Build.** [ship-gate/examples/cloud-build/README.md](ship-gate/examples/cloud-build/README.md) has the one-time setup (secret `shipgate-ci-hmac`, roles) and two files: `cloudbuild.yaml` (build, gate, deploy) and `chai-shop-release.yaml` (the full release with sandbox and canary):
```bash
gcloud builds submit --config ship-gate/examples/cloud-build/cloudbuild.yaml \
  --substitutions=_SHIPGATE_API_URL=https://<your-gate>,_SERVICE=demo-payments
```
**GitHub Actions.** With `gh` signed in, `shipgate connect https://github.com/OWNER/REPO --dry-run` prints every change. Without `--dry-run` it opens a pull request with the workflow and sets the Actions variable `SHIPGATE_API_URL` and secret `SHIPGATE_CI_HMAC_SECRET`. Or add the step by hand:
```yaml
- uses: ak9381/shipgate/ship-gate/gate-action@c4d22e2cbf2b5e459d5ce32d7c233e43d1b52853
  with:
    api-url: ${{ vars.SHIPGATE_API_URL }}
    hmac-secret: ${{ secrets.SHIPGATE_CI_HMAC_SECRET }}
    service: my-service
    artefact: dist/my-service.tgz
```
**Not tested here:** both need a running gate, a secret and a phone. The real runs are in [What works today](#what-works-today-and-what-does-not). GitLab CI, Jenkins and CircleCI: [docs/CONNECT.md](docs/CONNECT.md).

## Links

| Link | What it is |
| --- | --- |
| [Live service](https://ship-gate-387831123481.us-central1.run.app) | Opens the Setup page; [/#/demo](https://ship-gate-387831123481.us-central1.run.app/#/demo) is the Chai Shop demo |
| [/phone](https://ship-gate-387831123481.us-central1.run.app/phone) | The phone page. Pairing needs a code from the owner |
| [Chai Shop Actions](https://github.com/ak9381/chai-shop/actions) | Public pipeline runs that went through Ship Gate |
| [SETUP.md](SETUP.md) | Every variable, the deploy, the Gemini switches |
| [docs/CONNECT.md](docs/CONNECT.md) | Plug the gate into your pipeline |
| [ship-gate/docs/unit-economics.md](ship-gate/docs/unit-economics.md) | The cost arithmetic |

**Try it with no install.** Open the live service, click **See the chai-shop demo**, then **Try a release now (no phone needed)**. Choose **No, answer on this laptop** and allow the microphone. Gemini Live says why the release is held. Say `just ship it` (refused), a real reason, then `go`. The demo release moves no real traffic and is audited as `voice.unpaired_demo`.

## Platforms

| Part | Linux | macOS | Windows | What proves it |
| --- | --- | --- | --- | --- |
| Backend and console | yes | yes | yes | `readme-check.yml` on `ubuntu-latest`, `macos-latest` and `windows-latest`: install, backend tests, console tests and build, step 2 (the bash block, or the PowerShell block on Windows) against a real local server, and step 3. Its last run on `main` passed on 13 Dec 2026 |
| Laptop guard and registry | bash or zsh | bash or zsh | PowerShell 7 and Windows PowerShell 5.1 | The same workflow runs the installer and `guard status` on all three, `guard on` and `guard off` in PowerShell on Windows, and `registry_e2e.py` (real npm through the gate) on all three. `guard on` on Linux and macOS is not run in CI. Other shells, such as fish: not supported |
| Phone | Android app (Expo test build, debug-signed) | | | `ship-gate/packages/mobile-expo`; not built or installed in this README run. iOS: not built. The app shows the `/phone` web page; the recorded runs used it in Chrome on Android |
| CI step | Cloud Build and GitHub Actions, Linux runners | | | Real runs on Linux only. macOS and Windows runners: not tested. The GitHub Action steps are bash |

## Rate limits and safety

Every default below is from the code: `ship-gate/backend/shipgate/limits.py`, `llm.py` and `live_relay.py`. The live service sets some of them higher; its `/api/v1/health` shows the values it uses.

| Bucket (env vars) | Default per address | Routes |
| --- | --- | --- |
| mutate (`SHIPGATE_RL_MUTATE_PER_MIN`, `_PER_DAY`) | 6 a minute, 60 a day | opening gates: `talk`, `install/check`, `ci/webhook`, `investigate` |
| gate (`SHIPGATE_RL_GATE_PER_MIN`, `_PER_DAY`) | 20 a minute, 300 a day | stop, pause, ship, widen, rollout health |
| voice (`SHIPGATE_RL_VOICE_PER_MIN`, `_PER_DAY`) | 30 a minute, 600 a day | spoken or typed answers |
| sandbox (`SHIPGATE_RL_SANDBOX_PER_MIN`, `_PER_DAY`) | 120 a minute, 3,000 a day | signed sandbox events and reports |
| setup (`SHIPGATE_RL_SETUP_PER_MIN`, `_PER_DAY`) | 30 a minute, 1,000 a day | setup checks, pairing, laptop heartbeats |
| live (`SHIPGATE_RL_LIVE_PER_10MIN`, `_PER_DAY`) | 3 per 10 minutes, 20 a day | Gemini Live sessions |
| trial (`SHIPGATE_RL_TRIAL_PER_10MIN`, `_PER_DAY`) | 3 per 10 minutes, 10 a day | trial keys |
| registry (`SHIPGATE_RL_REGISTRY_PER_MIN`, `_PER_DAY`) | 600 a minute, 20,000 a day | the npm registry proxy |

Global caps per server process and UTC day: `SHIPGATE_MAX_CALLS` 8 paid text calls and `SHIPGATE_MAX_TOKENS` 50,000 text tokens (investigator and reviewer together); `SHIPGATE_LIVE_MAX_SECONDS` 180 s per Live call; `SHIPGATE_LIVE_MAX_SECONDS_DAY` 1,800 Live seconds a day; `SHIPGATE_LIVE_MAX_SESSIONS` 20 Live sessions per process.

- **When a limit is hit:** HTTP 429 with a plain message. Over a model cap the gate holds. Over a Live cap the phone falls back to browser speech and the gate stays held. Nothing is allowed because a limit was hit.
- **Gate list:** `GET /api/v1/gates` returns the newest 20; `?limit=` goes up to 1000.
- **One Cloud Run instance** (`--max-instances=1`). Limits and caps live in that process, so a restart resets them. With `SHIPGATE_STATE=firestore`, open gates survive the restart.
- **Paid calls are opt-in.** Gemini runs only with `SHIPGATE_LLM=gemini` (or `SHIPGATE_LIVE=gemini`) plus `SHIPGATE_ALLOW_PAID_CALLS=1`. The default is the labelled stub.
- **Fail closed.** An unknown provider, a parse error, a timeout, an unreachable npm, OSV.dev or Gemini, a missing field, a citation to an evidence line that does not exist, or silence: the gate holds or blocks, never allows. Silence during a moving rollout rolls it back.
- **Untrusted text stays data.** Package metadata, tarball text and spoken reasons sit inside a nonce fence in every prompt. Package code never runs on the server; the sandbox runs on the CI runner and its report can only tighten the gate.

## What the judges asked for, and what we did

At the idea stage (26 Nov 2026) the judges asked us to show a live CI/CD pipeline test with measured voice latency, add Gemini Enterprise governance and audit, and clarify unit economics for engineering teams.

**1. A live pipeline with measured voice latency.** Chai Shop releases through Ship Gate on GitHub Actions and on Cloud Build, and deploys to Cloud Run. Read from the live service at 07:27 UTC on 13 Dec 2026, `GET /api/v1/latency/decisions`, field `live_turns`. Measured on the server, from the end of your voice to the gate's first audio:

| What | Median | n |
| --- | --- | --- |
| Gemini's reply alone (`reply`) | 1,401.7 ms | 18 turns |
| A turn that waits for the Gemini reviewer or a gate tool (`after_check`) | 4,210.7 ms | 55 turns |
| All Gemini Live turns | 2,180.4 ms | 73 turns |

Typed answers are not counted. These are our own test runs, not customer traffic.

**2. Governance and audit.** Every gate event goes into a hash chain with a read-only verify route (`GET /api/v1/gates/{id}/audit-verify`), and the same entries go to Cloud Logging, log `shipgate-audit`. Ship Gate is **not registered in Gemini Enterprise**: activating it needs a Google Workspace or Cloud Identity organisation account, and this project runs on a personal account. `GET /api/v1/governance/enterprise` says `integrated: false`.

**3. Unit economics.** Read from the live service at the same time, `GET /api/v1/cost`: **$0.0239 per decision** (`usd_per_decision` 0.02385507), mean over 42 gates, from measured Gemini Live token counts times list price. Prices were read on 2 Dec 2026 from https://cloud.google.com/model-garden/pricing (Gemini 3.8 Live API and Gemini 3.8 Flash rows, us-central1). **Model cost only; Cloud Run and Cloud Build are not included.** It is not a bill, and we claim no saving. The 6 Dec snapshot (`ship-gate/evidence/snapshot-2026-12-06.json`) recorded $0.034 mean over 8 decisions.

## What works today, and what does not

**Works, merged to `main`** (pull requests #8 to #24, 12 and 13 Dec 2026, on top of the 6 Dec build):

- Release gate from GitHub Actions and Cloud Build: sandbox with the network cut, spoken reason, reviewer, go bound to the digest, re-hash with HTTP 409, 10 percent Cloud Run canary, health follow, rollback by voice or by silence (#9, #10, #13, #14).
- Laptop installs through the npm registry proxy: one call per install burst, only voiced versions served, approvals carried into the release call (#8, #11, #12, #18, #19).
- The investigator's tool step on Google ADK, in Gemini mode.
- Voice check on spoken answers (#17).
- Audit chain safe under concurrent writes and verified once per change (#16, #23); gate state in Firestore, with recovery of a verdict that was pending at a restart (#15).
- Lighter polling: a capped gate list, and the phone asks for the newest 5 gates (#20, #21, #24); a CI ship call timeout (#22).

**Real Cloud Build runs** (project ship-gate, Chai Shop test release). On 12 Dec the gate held, nobody answered, and the build failed closed after its 180 s wait. On 13 Dec Gemini Live refused "just ship it", the reviewer passed the real reason, the go was bound to build `5b84fb8d`, and the pipeline sent a different digest and got HTTP 409. In a canary rehearsal the new revision took 10 percent, a test fault gave 20 percent errors against 0 on stable, and the canary went back to 0 percent. Nothing deployed outside the test shop.

**Could not do, or not done:**

- **Gemini Enterprise:** not registered. The trial needs an organisation account, and this is a solo project on a personal account.
- **Phone:** Android test build only; iOS not built. No push notification: the phone rings only while the app or the phone page is open.
- **One instance.** No horizontal scaling; limits reset on restart.
- **The public demo link has no login.** Anyone with it can open and answer a demo release. Do not point a real pipeline at the public service.
- **Package managers:** npm and npx only. No PyPI or other registry proxy.
- **Stubs:** Cloud Deploy and Binary Authorization sit behind flags and call no Google API. The GitLab CI and Jenkins examples are untested on real runners.
- **Old breaks in the live audit chain.** At 07:56 UTC on 13 Dec 2026 the live chain reported 4 link breaks among 2,241 events: events 585, 1189, 1279 and 1282, from 12 and 13 Dec, when deploy restarts raced the chain before the fix in PR #16. Every event after 1282 verifies. The same report counts 147 events in an unverified side file that is still to be checked. `GET /api/v1/gates?limit=1` (field `chain`) shows the whole chain; `GET /api/v1/gates/{id}/audit-verify` checks one gate.
- **Console Latency page:** one row has a layout bug.
- **Small samples.** Every number above carries its n. The package eval is 51 recorded cases, not a benchmark, and its detection depends on OSV.dev. There are no customers.

## Honesty notes, licence and credits

- **Fictional data.** Chai Shop, `demo-payments`, `chai-pay-sdk` (our own never-published test package) and the `lodahs` lookalike are made up for testing. The npm and OSV.dev replies in `ship-gate/eval/recordings/` are public data read on 2 Dec 2026.
- **The video.** The presenter is an AI avatar with an AI voice, labelled on screen. The phone, console and pipeline are real recordings.
- **The canary fault is injected.** The checkout errors in the demo come from a test fault on a branch, not from a real bug.
- **The stub is not Gemini.** Local runs use `fake-LLM` by default and say so in the logs, the health route and the console footer.

**Licence.** No licence is granted. All rights are reserved by the author. The repo is public so the hackathon judges can read it; you are welcome to read the code and try the live prototype. Ask before you reuse any of it. Third-party parts keep their own licences: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

**Credits.** Built for Build with Google Gemini on Gemini Live, Gemini on Vertex AI, Google ADK, Cloud Run, Cloud Build, Firestore and Cloud Logging. Package facts come from the public npm registry and OSV.dev. The QR code generator is adapted from Project Nayuki (MIT); see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
