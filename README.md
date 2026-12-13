# Ship Gate

**A phone call in front of risky installs and releases, built on Gemini Live and Gemini on Vertex AI.**

Installing a package or shipping a release takes one click, and nobody asks why. Ship Gate puts a phone call in front of that click. A new npm package or a release is held. Your phone rings. Gemini Live tells you why it was held and asks why you need it. A Gemini reviewer checks your answer. Only then does a spoken "go" count, and it works only for that exact build. Change one bit and the pipeline gets HTTP 409. Entry for Build with Google Gemini, problem statement 04 (Real-World Voice AI).

- **Demo video (2 minutes):** https://youtu.be/MQWejXYd_AQ
- **Live service:** https://ship-gate-387831123481.us-central1.run.app (health: [/api/v1/health](https://ship-gate-387831123481.us-central1.run.app/api/v1/health))
- **First video (6 Dec, 1:58):** https://youtu.be/DkFJewOEcpc

## Contents

1. [The story](#the-story)
2. [System design](#system-design): diagram, one install and one release step by step, package checks, Google products, rules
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

Chai Shop is a made-up tea-shop app we use for testing. It runs on Cloud Run. This week it adds card payments.

1. **The install is held.** The developer runs `npm install moment` to format receipt dates. npm fetches through Ship Gate's registry proxy. This version is new to the repo and has 2 findings, so npm gets a 403. Here a 403 means "held until a person answers". The phone rings.
2. **The phone asks why.** Gemini Live says what the checks found and asks why the package is needed. The first answer is hesitant: "probably", "maybe". The Voice check marks it **Hedging**, and Gemini asks again. A real reason comes back **Confident** and passes the reviewer. "Go" installs it.
3. **The release is held too.** The developer commits, pushes and starts the release on Cloud Build. It carries the payments SDK (`chai-pay-sdk` 1.4.0, a vendored file) and moment. A sandbox with the network cut finds known vulnerabilities in moment. The release is held and the phone rings again.
4. **"Just ship it" is refused.** A real reason passes. The go is bound to the exact build digest. If a single bit changes, the pipeline gets HTTP 409.
5. **The canary goes bad and is rolled back.** Cloud Run sends the build to 10 percent of traffic. A checkout bug we planted for the demo makes errors jump to 20 percent, against 0 percent on the old build. Ship Gate calls and rolls it back. In the final take it rolled back 15 s after the alert fired. 90 percent of customers never saw it.

![The phone shows HELD while the terminal shows npm error 403 for moment@2.11.2](docs/images/install-held.jpg)

*Step 1: npm gets a 403 and the phone shows HELD. From the demo video, 13 Dec 2026.*

## System design

The short version: plain code decides, Gemini talks. The gate engine holds and releases changes. Gemini explains, asks and judges the reason, but it has no tool that ships. The pipeline moves traffic; Ship Gate has no Cloud Run permission on the app it guards.

```mermaid
flowchart LR
    subgraph LAPTOP["Developer laptop"]
        NPM["npm install"]
    end
    subgraph CB["Cloud Build release"]
        SBX["sandbox<br/>network cut"]
        WAIT["gate-wait<br/>waits for a spoken go"]
        RPK["repack-and-check<br/>re-hash, 409 on a change"]
        CAN["deploy-canary<br/>10 percent"]
        FOL["follow<br/>widen or roll back"]
        SBX --> WAIT --> RPK --> CAN --> FOL
    end
    subgraph SG["Ship Gate on Cloud Run"]
        PROXY["npm registry proxy"]
        ENG["gate engine<br/>plain code decides"]
        REL["Gemini Live relay<br/>no ship tool"]
        AUD["hash-chained audit log"]
    end
    subgraph G["Google Cloud"]
        INV["Gemini on Vertex AI<br/>investigator, on Google ADK"]
        REV["Gemini on Vertex AI<br/>reviewer"]
        LIVE["Gemini Live API"]
        FS[("Firestore<br/>gate state")]
        LOG[("Cloud Logging<br/>audit copy")]
        RUN["Cloud Run<br/>Chai Shop revisions"]
    end
    PHONE["Phone<br/>Android app or /phone page"]

    NPM -->|"every download"| PROXY --> ENG
    SBX -->|"signed report"| ENG
    WAIT <-->|"signed webhook"| ENG
    RPK -->|"digest"| ENG
    FOL <-->|"signed health reports"| ENG
    CAN --> RUN
    FOL --> RUN
    ENG -->|"evidence"| INV
    ENG -->|"spoken reason"| REV
    ENG <--> REL
    REL <-->|"audio and tool calls"| LIVE
    PHONE <-->|"WebSocket audio"| REL
    ENG <--> FS
    ENG --> AUD --> LOG
```

How to read it: the laptop and Cloud Build only talk to the gate engine. The engine asks Gemini for words and judgements, and keeps its state in Firestore. The phone talks to Gemini Live through the gate's relay, so the phone holds no Google key.

### One install, step by step

Here's what happens when the developer runs `npm install moment` on a guarded laptop.

1. Earlier, `shipgate registry on` pointed `~/.npmrc` at the gate. So npm asks Ship Gate for the package, not the public registry.
2. The proxy reads the package's metadata from the public npm registry and asks OSV.dev about that exact version. It runs the package checks (below).
3. This version is new to the repo, so the gate holds it. npm gets HTTP 403: "held: answer on your phone, then run the install again". One install burst makes one call, however many packages it pulls in.
4. The phone rings. Gemini Live reads the findings in its own words and asks why you need the package.
5. You answer. The Gemini reviewer judges the reason. The Voice check measures how you said it. A vague or hedged answer gets one more question.
6. You say "go". The gate adds that version to the team's approvals list. You run `npm install` again. The proxy fetches the tarball, checks its hash, and only then hands it to npm.

### One release, step by step

The Chai Shop release runs on Cloud Build ([`chai-shop-release.yaml`](ship-gate/examples/cloud-build/chai-shop-release.yaml)).

1. **plan-and-pack.** Work out which packages are new or changed, and pack the release into one file.
2. **gate-open.** Open a gate through a signed webhook. It holds.
3. **sandbox.** Install and test the new packages in a throwaway copy of the app with the network cut (on Linux, `unshare -n` plus `strace`). A signed report goes to the gate, and it can only tighten the gate. Here it found known vulnerabilities in moment.
4. **gate-wait.** The phone rings. "Just ship it" is refused, because no reason has passed the reviewer yet. A real reason passes, then "go". The go is bound to the SHA-256 of the packed file. If nobody answers, the step fails closed.
5. **repack-and-check.** Pack the same commit again from a clean checkout and re-hash it. A different digest gets HTTP 409 and the gate is rejected.
6. **image** and **deploy-canary.** Build the image from the approved bytes. Give the new revision 10 percent of traffic.
7. **follow.** Send signed health reports to the gate. When errors jump, the gate calls. "Roll it back", or silence, moves all traffic back to the old revision.

![The Gate canvas on the live console for the Chai Shop release: every step checked, outcome ROLLED BACK](docs/images/gate-canvas.jpg)

*The Gate canvas on the live console for a Chai Shop release. The bottom card says ROLLED BACK.*

![The phone shows ALERT, errors jumped, while Gemini Live says the error rate is 20 percent against 0 percent](docs/images/phone-alert.jpg)

*Step 7: the phone and the console both show ALERT. From the demo video.*

### The package checks

Each check gives its own reason. A missing fact is a hold or a block, never an allow. Code: [`preinstall.py`](ship-gate/backend/shipgate/preinstall.py), [`advisories.py`](ship-gate/backend/shipgate/advisories.py), [`triage.py`](ship-gate/backend/shipgate/triage.py).

- **OSV.dev.** Known vulnerabilities and malware records for the exact version. A malware record blocks. If OSV.dev can't be reached, the gate holds.
- **npm metadata.** Published less than 72 hours ago, a new publisher since the last release, an added dependency that is days old, no provenance attestation. Each one holds.
- **Install scripts.** A `preinstall`, `install`, `postinstall` or `prepare` script holds the package, because that code would run on your machine.
- **Look-alike names.** The name is compared with a list of popular packages: Damerau-Levenshtein distance 1 or 2, after dropping `-`, `_` and `.` and reading 0, 1, 3 and 5 as o, l, e and s. `lodahs` is 1 away from `lodash`.
- **Sandbox (releases only).** Runs on the CI runner, never on the Ship Gate server. It installs the package and runs its scripts and the app's tests with the network cut. A network attempt or a secret read goes in the report.

![The Installs and security page: a list of install gates and the reasons each call was given](docs/images/installs-page.jpg)

*The Installs and security page on the live console. Each install shows what the call was given.*

### Google products

| Google product | What it does here | Where to check |
| --- | --- | --- |
| Gemini Live API | The phone call. Explains why, asks why, listens. Goes through a server relay | `shipgate/live_relay.py`; health `"live_model"` |
| Gemini on Vertex AI (reviewer) | Judges the spoken reason: pass, or a follow-up question | `shipgate/reviewer.py`; health `"reviewer_label": "gemini-reviewer"` |
| Gemini on Vertex AI (investigator) | Gathers evidence and writes the hold reasons, each citing a line such as `[E1:3]` | `shipgate/llm.py`; health `"llm": "gemini"` |
| Google ADK | Runs the investigator agent | `shipgate/tools.py`; health `agent_runtime.mode: "adk"` |
| Cloud Run | Hosts Ship Gate, and runs the 10 percent canary for Chai Shop | the live URL; `ship-gate/examples/cloud-build/cloud-run-canary.sh` |
| Cloud Build | The release pipeline: sandbox, gate-wait, re-hash (409), canary, follow, rollback | `ship-gate/examples/cloud-build/chai-shop-release.yaml` |
| Firestore | Keeps gate state across restarts | `shipgate/state_store.py`; health `"state_backend": "firestore"` |
| Cloud Logging | An audit copy of every decision, next to Ship Gate's own hash-chained log | `shipgate/audit_sink.py`; log `shipgate-audit` |
| Secret Manager | Holds the CI signing key `shipgate-ci-hmac` | `availableSecrets` in both Cloud Build files |
| Artifact Registry | Holds the release image built from the approved bytes | step `image` in `chai-shop-release.yaml` |
| Gemini Enterprise | **Not registered.** The trial needs an organisation account, which we don't have | `GET /api/v1/governance/enterprise` says `integrated: false` |

Paths are under `ship-gate/backend/`. Health values were read from the live service on 13 Dec 2026.

### Rules the product never breaks

Each one has tests in `ship-gate/backend/tests`.

- **Voice on every install and every release.** No auto-pass. Risk changes only the words the phone says, never whether it asks. Only versions a person voiced are served again without a call.
- **The reviewer must pass the reason first.** A go before that is refused. Two failed answers escalate to a second approver.
- **The go is bound to the digest.** The pipeline re-hashes the bytes. A different digest gets HTTP 409.
- **The model can only tighten.** `policy_floor.tighten_route` keeps the stricter of the rules and the model. A model can't loosen a route, set a price or pick a time.
- **Fail closed.** Unknown, timeout, parse error, unreachable API or silence means hold. Silence during a moving rollout rolls it back.
- **Untrusted text stays data.** Package metadata, tarball text and spoken reasons sit inside a fenced prompt.

## Voice check

Code: [`ship-gate/backend/shipgate/voice_check.py`](ship-gate/backend/shipgate/voice_check.py). No model is involved.

A reason can read well and still sound unsure. The Voice check looks at how you said it, not only what you said.

**What the phone measures.** While you answer, the phone page reads the microphone through an AudioWorklet as 16 kHz audio. For each short frame it works out loudness (RMS, in dBFS) and pitch (autocorrelation, 70 to 400 Hz). It sends five numbers, never audio: how long you spoke, total pauses of 300 ms or more, median pitch, mean loudness, and the pitch slope over the last 600 ms (a least-squares line, in semitones a second). The slope tells a rising end from a falling one. Code: `measureDelivery` in [`static/phone.js`](ship-gate/backend/shipgate/static/phone.js).

**What the server adds.** It clamps the numbers; anything missing or odd means "not measured". It works out your pace in words a minute from the transcript. It counts hedge words from a fixed list: "I think", "maybe", "probably", "I guess", "not sure", "kind of", "sort of", "I believe", "hopefully", "should be", "um", "uh".

**The fixed rule.** First match wins:

| Label | Rule |
| --- | --- |
| Hedging | 2 or more hedge words |
| Not measured | delivery data missing or invalid (never Confident by default) |
| Unsure | 1 hedge word, and a rising end (above +3 semitones a second) or more than 1.5 s of pauses |
| Rushed | over 210 words a minute in an answer under 6 s |
| Confident | anything else |

A tone (Calm, Confident, Hesitant, Tense, Rushed) is also estimated from pitch spread, loudness and pace. It is shown on the card and never used for a decision.

**What it does to the gate.** It can only tighten. Say the reviewer passed your reason, but you sounded Unsure or Hedging. Then `voice_check.tighten` turns that pass into one more question: "You sounded unsure. What exactly did you check?" The call speaks it with the measured facts, like "you said 'maybe' twice, and your voice rose at the end". Those words are fixed in code, never model text. There are at most two such questions per gate. It never turns a follow-up, a fail or an escalation into a pass. Voice is not identity; identity comes from the paired phone.

![Two Voice check cards. Left: Hedging, tone Hesitant, hedge words marked on the waveform. Right: Confident, no hedge words](docs/images/voice-check.jpg)

*The two answers from the story. Left: Hedging (3 hedge words: "probably", "maybe", "I guess"; 2.0 s of pauses). Right: Confident. In the demo video the card is redrawn from the live gate's measured values.*

## Setup and run

**Tested on macOS, 13 Dec 2026,** in a fresh copy of this branch with the default fake model: steps 1, 2, 3, 5 and 6, the one-line installer and the registry proxy check. Each step says what was not tested and why. The workflow `.github/workflows/readme-check.yml` runs steps 1, 2, 3 and 6 on Linux, macOS and Windows on every push and pull request (see [Platforms](#platforms)).

You need git, Python 3.11 or newer, [uv](https://docs.astral.sh/uv/) and Node 22.

### a. Local in 5 minutes, no key

By default there is no Gemini. `SHIPGATE_LLM=fake` runs a stub labelled `fake-LLM`, and the stub reviewer says "Not Gemini". Nothing calls Google.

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
In a second terminal, paste the block below. It opens a release of the made-up `demo-payments` service. Then it answers the way the phone would: "go" too early, a vague reason, a real one, "go", then the ship call.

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
What the bash block printed on macOS, 13 Dec 2026. The PowerShell block was not run on this Mac; CI runs it on Windows.
```text
fake fake-LLM fake-reviewer. Not Gemini.
go False reviewer has not passed awaiting
reason False ask_follow_up held
reason True None held
go True None held
{"accepted":true,"status_code":200,"status":"rolling_out","rollout":{"percent":10,"paused":false,"error_rate":null,"baseline_error_rate":null},"artefact_sha256":"e3dac0fe1f10c8592b3f267de66bffe4398632659a0a90e8086493984dcf8723"}
```
Line by line: the early "go" is refused, "just ship it" gets a follow-up question, the real reason passes, "go" is accepted, and the ship call starts a 10 percent rollout. Ship a new gate with a different digest and you get HTTP 409, `"The artefact the pipeline is about to deploy is not the approved build."`, and the gate is `rejected`.

**3. Rebuild the data from the repo.** From `ship-gate/backend`, with the server still up. The replays ask OSV.dev about the `lodahs` look-alike; with no network that lookup fails closed and blocks it.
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
If you set `SHIPGATE_LLM=gemini` but not `SHIPGATE_ALLOW_PAID_CALLS=1`, the gate fails closed and says `gemini-disabled`. Keep the project id in your shell; the app reads no `.env` file.

**5. The console and the phone page.** With the server running, in another terminal:
```bash
cd ../packages/web-console
npm run dev
```
Open `http://127.0.0.1:8742` for the console (Vite passes `/api` to port 8741) and `http://127.0.0.1:8741/phone` for the phone page. Type `ship demo-payments` on the canvas. Both answered HTTP 200 on 13 Dec 2026.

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

**Not tested here:** this README run deployed nothing. These are the steps behind the live service. Every flag and role is in [SETUP.md](SETUP.md#5-google-cloud).

1. Turn on Cloud Run, Vertex AI, Firestore (Native mode), Cloud Logging, Secret Manager, Cloud Build and Artifact Registry in your project.
2. Deploy from the repo root (the Dockerfile is in `ship-gate/`). Keep one instance, because gate state lives in one process:
   ```bash
   gcloud run deploy ship-gate --region=us-central1 --source=ship-gate --allow-unauthenticated --max-instances=1 --set-env-vars=SHIPGATE_LLM=fake
   ```
3. Turn on Gemini, Live, Firestore state and the Cloud Logging copy. The service account needs `roles/aiplatform.user`, `roles/datastore.user` and `roles/logging.logWriter`:
   ```bash
   gcloud run services update ship-gate --region=us-central1 --max-instances=1 \
     --update-env-vars=SHIPGATE_LLM=gemini,SHIPGATE_ALLOW_PAID_CALLS=1,SHIPGATE_REVIEWER=gemini,SHIPGATE_LIVE=gemini,SHIPGATE_GCP_PROJECT=your-project-id,SHIPGATE_GCP_REGION=us-central1,SHIPGATE_STATE=firestore,SHIPGATE_AUDIT_SINK=cloud-logging
   ```
4. Put the CI signing key in Secret Manager and pass it to the service, never on a command line or in a file: `--update-secrets=SHIPGATE_CI_HMAC_SECRET=<secret-name>:latest`. Phone pairing needs `SHIPGATE_DEVICE_AUTH=1` and a `SHIPGATE_DEVICE_KEY` of at least 32 bytes, also from Secret Manager.
5. Check: `curl -s <your-service-url>/api/v1/health` shows `"llm": "gemini"`, `"state_backend": "firestore"` and `agent_runtime.mode`.

### c. Guard a laptop

![The Setup page: Gate a release on the left, Guard a laptop with the one-line installer on the right](docs/images/setup-start.jpg)

The `shipgate` CLI has two switches. The installer writes only to `~/.shipgate`, checks every file against the server's SHA-256 list, and asks before it touches your PATH.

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
`shipgate registry off` puts `~/.npmrc` back byte for byte; `shipgate uninstall` removes it all. `registry on` needs `SHIPGATE_TEAM_ID` and `SHIPGATE_TEAM_KEY` from your server's `SHIPGATE_TEAM_KEYS`. The token it writes is a signature for this laptop's name, never the team key. Watch out: a project `.npmrc`, `npm --registry` or `npm_config_registry` skips the gate. Details: [SETUP.md](SETUP.md#point-npm-at-the-gate).

**Pair a phone.** The server's owner does this with their own secrets. With pairing on, the owner clicks **Pair a phone** in the console and gets a one-use code (good for 10 minutes) and a QR code. The approver opens `/phone` and types the code. Only a paired phone can answer a CI release, and only a CODEOWNERS approver can say go. Step by step: [ship-gate/docs/CONNECT.md](ship-gate/docs/CONNECT.md).

![The Pair a phone panel: a one-use code, a QR code for the phone page, and a 10 minute timer](docs/images/setup-pair-panel.jpg)

**Tested on macOS, 13 Dec 2026, with a temporary home folder:** the installer from a local server, `shipgate --help` and `guard status`; and `ship-gate/scripts/registry_e2e.py`, which runs real npm through a local gate with a fake upstream. All 7 checks passed: a new install held, a voiced allow served, a malicious and a tampered package never installed, `registry off` restored `.npmrc`. **Not re-tested today on a real home folder:** `guard on` and `registry on` change the user's own npm and shell setup, which this run must not touch. **Pairing: not tested here,** it needs the owner's device key.

### d. Add the gate to CI

**Cloud Build.** [ship-gate/examples/cloud-build/README.md](ship-gate/examples/cloud-build/README.md) has the one-time setup (secret `shipgate-ci-hmac`, roles) and two files: `cloudbuild.yaml` (build, gate, deploy) and `chai-shop-release.yaml` (the full release with sandbox and canary):
```bash
gcloud builds submit --config ship-gate/examples/cloud-build/cloudbuild.yaml \
  --substitutions=_SHIPGATE_API_URL=https://<your-gate>,_SERVICE=demo-payments
```
**GitHub Actions.** With `gh` signed in, `shipgate connect https://github.com/OWNER/REPO --dry-run` prints every change it would make. Without `--dry-run` it opens a pull request with the workflow and sets the Actions variable `SHIPGATE_API_URL` and secret `SHIPGATE_CI_HMAC_SECRET`. Or add the step by hand:
```yaml
- uses: ak9381/shipgate/ship-gate/gate-action@c4d22e2cbf2b5e459d5ce32d7c233e43d1b52853
  with:
    api-url: ${{ vars.SHIPGATE_API_URL }}
    hmac-secret: ${{ secrets.SHIPGATE_CI_HMAC_SECRET }}
    service: my-service
    artefact: dist/my-service.tgz
```
**Not tested here:** both need a running gate, a secret and a phone. The real runs are in [What works today](#what-works-today-and-what-does-not). Jenkins and GitLab CI examples exist but are untested; see [docs/CONNECT.md](docs/CONNECT.md).

## Links

| Link | What it is |
| --- | --- |
| [Live service](https://ship-gate-387831123481.us-central1.run.app) | Opens the Setup page; [/#/demo](https://ship-gate-387831123481.us-central1.run.app/#/demo) is the Chai Shop demo |
| [/phone](https://ship-gate-387831123481.us-central1.run.app/phone) | The phone page. Pairing needs a code from the owner |
| [Chai Shop Actions](https://github.com/ak9381/chai-shop/actions) | Public pipeline runs that went through Ship Gate |
| [SETUP.md](SETUP.md) | Every variable, the deploy, the Gemini switches |
| [docs/CONNECT.md](docs/CONNECT.md) | Plug the gate into your pipeline |
| [ship-gate/docs/unit-economics.md](ship-gate/docs/unit-economics.md) | The cost arithmetic |

**Try it with no install.** Open the live service and click **See the chai-shop demo**, then **Try a release now (no phone needed)**. Choose **No, answer on this laptop** and allow the microphone. Gemini Live says why the release is held. Say `just ship it` (refused), then a real reason, then `go`. The demo release moves no real traffic and is audited as `voice.unpaired_demo`.

## Platforms

| Part | Linux | macOS | Windows | What proves it |
| --- | --- | --- | --- | --- |
| Backend and console | yes | yes | yes | `readme-check.yml` on `ubuntu-latest`, `macos-latest` and `windows-latest`: install, backend tests, console tests and build, step 2 (the bash block, or the PowerShell block on Windows) against a real local server, and step 3. Its last run on `main` passed on 13 Dec 2026 |
| Laptop guard and registry | bash or zsh | bash or zsh | PowerShell 7 and Windows PowerShell 5.1 | The same workflow runs the installer and `guard status` on all three, `guard on` and `guard off` in PowerShell on Windows, and `registry_e2e.py` (real npm through the gate) on all three. `guard on` on Linux and macOS is not run in CI. Other shells, such as fish: not supported |
| Phone | Android app (Expo test build, debug-signed) | | | `ship-gate/packages/mobile-expo`; not built or installed in this README run. **iOS: not built.** The app shows the `/phone` web page; the recorded runs used it in Chrome on Android |
| CI step | Cloud Build and GitHub Actions, Linux runners | | | Real runs on Linux only. Jenkins and GitLab CI: examples only, untested. macOS and Windows runners: not tested. The GitHub Action steps are bash |

## Rate limits and safety

Limits are per IP address, and env vars change them. The defaults below are from the code (`ship-gate/backend/shipgate/limits.py`, `llm.py` and `live_relay.py`). On 13 Dec 2026 the live service's `/api/v1/health` showed the same values.

| Bucket (env vars) | Default per address | Routes |
| --- | --- | --- |
| mutate (`SHIPGATE_RL_MUTATE_PER_MIN`, `_PER_DAY`) | 6 a minute, 60 a day | opening a gate: `talk`, `install/check`, `ci/webhook`, `investigate` |
| gate (`SHIPGATE_RL_GATE_PER_MIN`, `_PER_DAY`) | 20 a minute, 300 a day | gate actions: ship, stop, pause, widen, rollout health |
| voice (`SHIPGATE_RL_VOICE_PER_MIN`, `_PER_DAY`) | 30 a minute, 600 a day | spoken or typed answers |
| sandbox (`SHIPGATE_RL_SANDBOX_PER_MIN`, `_PER_DAY`) | 120 a minute, 3,000 a day | signed sandbox events and reports |
| setup (`SHIPGATE_RL_SETUP_PER_MIN`, `_PER_DAY`) | 30 a minute, 1,000 a day | setup checks, pairing, laptop heartbeats |
| live (`SHIPGATE_RL_LIVE_PER_10MIN`, `_PER_DAY`) | 3 per 10 minutes, 20 a day | Gemini Live sessions |
| trial (`SHIPGATE_RL_TRIAL_PER_10MIN`, `_PER_DAY`) | 3 per 10 minutes, 10 a day | trial keys |
| registry (`SHIPGATE_RL_REGISTRY_PER_MIN`, `_PER_DAY`) | 600 a minute, 20,000 a day | the npm registry proxy |

Daily caps per server process (UTC day): `SHIPGATE_MAX_CALLS` 8 paid text calls and `SHIPGATE_MAX_TOKENS` 50,000 text tokens (investigator and reviewer together); `SHIPGATE_LIVE_MAX_SECONDS` 180 s per Live call; `SHIPGATE_LIVE_MAX_SECONDS_DAY` 1,800 Live seconds a day; `SHIPGATE_LIVE_MAX_SESSIONS` 20 Live sessions per process.

- **When you hit a limit:** HTTP 429 with a plain message, and the gate stays held. Over a Live cap the phone falls back to browser speech. Nothing is ever allowed because a limit was hit.
- **Gate list:** `GET /api/v1/gates` returns the newest 20; `?limit=` goes up to 1000.
- **One Cloud Run instance** (`--max-instances=1`). Limits and caps live in that process, so a restart resets them. With `SHIPGATE_STATE=firestore`, open gates survive the restart.
- **Paid calls are opt-in.** Gemini runs only with `SHIPGATE_LLM=gemini` (or `SHIPGATE_LIVE=gemini`) plus `SHIPGATE_ALLOW_PAID_CALLS=1`. The default is the labelled stub.
- **Fail closed.** An unknown provider, a parse error, a timeout, an unreachable npm, OSV.dev or Gemini, a missing field, a citation to an evidence line that doesn't exist, or silence: the gate holds or blocks. Silence during a moving rollout rolls it back.
- **Untrusted text stays data.** Package metadata, tarball text and spoken reasons sit inside a nonce fence in every prompt. Package code never runs on the server. The sandbox runs on the CI runner, and its report can only tighten the gate.

## What the judges asked for, and what we did

At the idea stage (26 Nov 2026) the judges asked for three things: a live CI/CD pipeline test with measured voice latency, Gemini Enterprise governance and audit, and clear unit economics for engineering teams.

**1. A live pipeline with measured voice latency.** Chai Shop releases through Ship Gate on GitHub Actions and on Cloud Build, and deploys to Cloud Run. We read these numbers from the live service at 07:27 UTC on 13 Dec 2026 (`GET /api/v1/latency/decisions`, field `live_turns`). They are measured on the server, from the end of your voice to the gate's first audio:

| What | Median | n |
| --- | --- | --- |
| Gemini's reply alone (`reply`) | 1.4 s (1,401.7 ms) | 18 turns |
| A turn that waits for the Gemini reviewer or a gate tool (`after_check`) | 4.2 s (4,210.7 ms) | 55 turns |
| All Gemini Live turns | 2.2 s (2,180.4 ms) | 73 turns |

Typed answers are not counted. These are our own test runs, not customer traffic.

**2. Governance and audit.** Every gate event goes into a hash chain with a read-only verify route (`GET /api/v1/gates/{id}/audit-verify`). The same entries go to Cloud Logging, log `shipgate-audit`. Ship Gate is **not registered in Gemini Enterprise**: the trial needs a Google Workspace or Cloud Identity organisation account, and this project runs on a personal account. `GET /api/v1/governance/enterprise` says `integrated: false`.

**3. Unit economics.** Read from the live service at the same time (`GET /api/v1/cost`): **about $0.024 per decision** (`usd_per_decision` 0.02385507), the mean over 42 gates, from measured Gemini Live token counts times list price. Prices were read on 2 Dec 2026 from https://cloud.google.com/model-garden/pricing (Gemini 3.8 Live API and Gemini 3.8 Flash rows, us-central1). **Model cost only; Cloud Run and Cloud Build are not included.** It is not a bill, and we claim no saving. The 6 Dec snapshot (`ship-gate/evidence/snapshot-2026-12-06.json`) recorded $0.034 mean over 8 decisions.

## What works today, and what does not

**Works, merged to `main`** (pull requests #8 to #24, 12 and 13 Dec 2026, on top of the 6 Dec build):

- Release gate from GitHub Actions and Cloud Build: sandbox with the network cut, spoken reason, reviewer, go bound to the digest, re-hash with HTTP 409, 10 percent Cloud Run canary, health follow, rollback by voice or by silence (#9, #10, #13, #14).
- Laptop installs through the npm registry proxy: one call per install burst, only voiced versions served, approvals carried into the release call (#8, #11, #12, #18, #19).
- The investigator agent on Google ADK, in Gemini mode.
- Voice check on spoken answers (#17).
- Audit chain safe under concurrent writes and verified once per change (#16, #23); gate state in Firestore, with recovery of a verdict that was pending at a restart (#15).
- Lighter polling: a capped gate list, and the phone asks for the newest 5 gates (#20, #21, #24); a CI ship call timeout (#22).

**Real Cloud Build runs** (project ship-gate, Chai Shop test release). On 12 Dec the gate held, nobody answered, and the build failed closed after its 180 s wait. On 13 Dec Gemini Live refused "just ship it", the reviewer passed the real reason, the go was bound to build `5b84fb8d`, and the pipeline sent a different digest and got HTTP 409. In the canary run the new revision took 10 percent, the planted bug gave 20 percent errors against 0 percent on the old revision, and the canary was rolled back to 0 percent. Nothing deployed outside the test shop.

**Could not do, or not done:**

- **Gemini Enterprise:** not registered. The trial needs an organisation account, and this is a solo project on a personal account.
- **Phone:** Android test build only; iOS is not built. No push notification: the phone rings only while the app or the phone page is open.
- **One instance.** No horizontal scaling; limits reset on restart.
- **The public demo link has no login.** Anyone with it can open and answer a demo release. Don't point a real pipeline at the public service.
- **Package managers:** npm and npx only. No PyPI or other registry proxy.
- **Stubs:** Cloud Deploy and Binary Authorization sit behind flags and call no Google API. The GitLab CI and Jenkins examples are untested on real runners.
- **Old breaks in the live audit chain.** At 07:56 UTC on 13 Dec 2026 the live chain reported 4 link breaks among 2,241 events: events 585, 1189, 1279 and 1282, from 12 and 13 Dec, when deploy restarts raced the chain before the fix in PR #16. Every event since #1282 verifies. The same report counts 147 events in an unverified side file that is still to be checked. `GET /api/v1/gates?limit=1` (field `chain`) shows the whole chain; `GET /api/v1/gates/{id}/audit-verify` checks one gate.
- **Console Latency page:** one row has a layout bug.
- **Small samples.** Every number above carries its n. The package eval is 51 recorded cases, not a benchmark, and how much it catches depends on OSV.dev. There are no customers.

## Honesty notes, licence and credits

- **Made-up data.** Chai Shop, `demo-payments`, `chai-pay-sdk` (our own never-published test package) and the `lodahs` look-alike are made up for testing. The npm and OSV.dev replies in `ship-gate/eval/recordings/` are public data read on 2 Dec 2026.
- **The video.** The presenter is an AI avatar with an AI voice, labelled on screen. The phone, console and pipeline are real recordings.
- **The canary bug is planted.** The checkout errors in the demo come from a bug we added on a test branch, not from a real one.
- **The stub is not Gemini.** Local runs use `fake-LLM` by default and say so in the logs, the health route and the console footer.

**Licence.** No licence is granted. All rights are reserved by the author. The repo is public so the hackathon judges can read it; you are welcome to read the code and try the live prototype. Ask before you reuse any of it. Third-party parts keep their own licences: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

**Credits.** Built for Build with Google Gemini on Gemini Live, Gemini on Vertex AI, Google ADK, Cloud Run, Cloud Build, Firestore and Cloud Logging. Package facts come from the public npm registry and OSV.dev. The QR code generator is adapted from Project Nayuki (MIT); see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
