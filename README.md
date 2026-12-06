# Ship Gate

**A risky release waits for your spoken reason. Your go counts only for those exact bytes.**

Ship Gate is for the on-call approver who is away from the desk. The pipeline holds a release, the phone rings, and Gemini Live says why. You say why you need it. A Gemini reviewer checks that answer. Only then does "go" count, and only for the build you were told about.

Entry for Build with Google Gemini, problem statement 04, Real-World Voice AI. State of this page: 4 Dec 2026.

**Demo video (1:58): https://youtu.be/DkFJewOEcpc**

## See it in 60 seconds

1. **Open the console:** https://ship-gate-387831123481.us-central1.run.app. The home page is a live workflow canvas. Start the default line, `ship demo-payments`. A held gate opens with the findings.
2. **Open the phone page:** add `/phone` to that link, in Chrome on a phone or the same laptop. Allow the microphone. Gemini Live says why the release is held and asks why you need it. Say a reason. When the reviewer accepts it, say "Go". A "go" with no accepted reason is refused.
3. **See real pipeline runs:** [Chai Shop's Actions page](https://github.com/ak9381/chai-shop/actions). Chai Shop is a small fictional shop on Cloud Run ([repo](https://github.com/ak9381/chai-shop)). Its release workflow has one Ship Gate step. The runs are public.

The first request can take a few seconds while Cloud Run starts. `/api/v1/health` shows the model and flags the running revision uses. Gates live in memory, so the live panels are empty after a restart unless the service runs with `SHIPGATE_STATE=firestore`. The public runs are the lasting evidence.

## How a release flows

```mermaid
flowchart TD
    A[Pipeline: one Ship Gate step sends the artefact] --> B[Checks: npm registry, OSV.dev, sandbox on the runner]
    B --> C[Held. Phone rings. Gemini Live says why]
    C --> D[You say your reason]
    D --> E{Gemini reviewer}
    E -- weak --> F[Follow-up question, or escalate after two]
    F --> D
    E -- accepted --> G[You say Go. Server binds it to the artefact's SHA-256]
    G --> H{Pipeline re-hashes before deploy}
    H -- changed bit --> I[HTTP 409. Nothing ships]
    H -- same bytes --> J[10 percent canary. Widen by voice]
    J -- canary errors rise --> K[Ship Gate calls the phone. Roll back by voice or by silence]
```

| Step | What does it | Where |
| --- | --- | --- |
| The pipeline asks | One GitHub Actions step, or the `shipgate` CLI, sends the artefact over a signed webhook and waits. | `ship-gate/gate-action/`, `ship-gate/cli/shipgate.py` |
| Checks | Live npm registry and OSV.dev lookups. A new package is installed in a Linux sandbox on the GitHub runner with the network cut. | `registry_live.py`, `advisories.py`, `ship-gate/sandbox/` |
| The call | The phone page streams audio to a Gemini Live relay on the server (`gemini-3.8-live` on Vertex AI). The phone holds no Google credential. | `live_relay.py`, `static/phone.js` |
| The reason | A Gemini investigator and a Gemini reviewer (`gemini-3.8-flash` on Vertex AI, temperature 0). The investigator must cite evidence lines. The reviewer checks the spoken reason against the findings. | `llm.py`, `evidence.py`, `reviewer.py` |
| The go | "Go" after a reviewer pass. The server binds it to the artefact's SHA-256. A stricter mode (`SHIPGATE_SPOKEN_BUILD=1`) also asks for the first build characters. | `engine.py` |
| The ship | A release from CI is shipped by the pipeline, not by the phone. The pipeline re-hashes the bytes it is about to deploy and sends that digest. A different digest gets HTTP 409 and the gate is rejected. | `engine.py`, `scripts/ci_release_gate.py` |
| The rollout | The deploy job follows the gate: 10 percent first, then "widen" by voice to 50, 90 and 100. | [docs/CONNECT.md](docs/CONNECT.md), "Canary on Cloud Run" |
| The alert | The pipeline probes the canary and sends signed health reports. If errors rise, Ship Gate calls the phone and Gemini Live states the rates. "Roll it back" or silence puts traffic back on the previous revision. | `live_relay.py`, `main.py` |
| The record | Every step lands in a hash-chained audit log and in Cloud Logging. The phone and the console show the live transcript and a decision summary built from that log. | `chain.py`, `audit_sink.py`, `call_record.py` |

## Architecture

```mermaid
flowchart LR
    subgraph CI["Your pipeline (GitHub Actions)"]
        STEP["Ship Gate step<br/>signed webhook, waits"]
        SBX["Sandbox on the runner<br/>network cut, strace"]
        DEP["Deploy job<br/>re-hash, canary, health probe"]
    end
    subgraph SG["Ship Gate (FastAPI on Cloud Run)"]
        CHK["Checks<br/>npm registry, OSV.dev, change type"]
        ENG["Gate engine<br/>state machine, go bound to SHA-256"]
        REL["Gemini Live relay<br/>audio both ways, 7 tools, no ship tool"]
        AUD["Audit chain<br/>hash-chained events"]
    end
    subgraph G["Google Cloud"]
        LIVE["Gemini Live API<br/>gemini-3.8-live, Vertex AI"]
        REV["Gemini reviewer<br/>gemini-3.8-flash, Vertex AI"]
        FS[("Firestore<br/>gate state")]
        LOG[("Cloud Logging + Cloud Audit Logs")]
        RUN["Cloud Run service<br/>10% canary, widen, roll back"]
    end
    PHONE["Android phone<br/>paired, rings, you speak"]
    CON["Web console<br/>watch only"]

    STEP --> CHK
    SBX --> CHK
    CHK --> ENG
    ENG <--> REL
    REL <-->|"audio + tool calls"| LIVE
    PHONE <-->|"WebSocket audio"| REL
    ENG -->|"spoken reason"| REV
    ENG --> AUD
    AUD --> LOG
    ENG --> FS
    ENG -->|"go, digest"| DEP
    DEP --> RUN
    DEP -->|"signed health reports"| ENG
    CON -.->|"read"| ENG
```

- **Who decides:** the gate engine, in plain code. Gemini explains, asks and judges the reason; it has no tool that ships, and its route can only tighten the rules' route.
- **What binds the yes:** the go is stored with the artefact's SHA-256. The deploy job hashes the bytes again and sends that digest; any change gets HTTP 409.
- **Who can speak:** only a paired phone (HMAC device token from a one-time pairing code) can answer or approve, and for a release only a CODEOWNERS approver of that service can say go. Stop and Pause stay open to anyone, so the gate can always be made safer.
- **What is kept:** gate state in Firestore (survives a redeploy); every event in a hash chain, mirrored to Cloud Logging; Google's own Cloud Audit Logs record each Gemini call.

Gemini Live has seven tools: `get_hold_reasons`, `submit_reason`, `say_go`, `hold`, `stop`, `widen`, `rollback`. There is no ship tool. The model cannot release anything, and it can only tighten a route. `widen` is refused unless the rollout is live and every reported target serves the approved digest.

Final states are sticky. A blocked, rejected, stopped, paused or rolled back gate does not reopen. A new release needs a new gate. Silence, an unknown answer, a timeout or an unreachable service holds. None of them releases.

## The judges' three asks

| Ask | Answer | Where to find proof |
| --- | --- | --- |
| 1. A live CI/CD test with measured voice latency | Chai Shop releases through Ship Gate on GitHub Actions and deploys to Cloud Run. Latency is measured on the server, in two groups. Gemini's reply, from the end of your voice to its first audio: median 1,374 ms, p95 1,406 ms, n = 4. Turns that wait for a check (the Gemini reviewer or a gate tool): median 2.9 s, p95 10.7 s, n = 14. Recorded runs of 5 and 6 Dec 2026, snapshot in `ship-gate/evidence/snapshot-2026-12-06.json`. | Public runs: https://github.com/ak9381/chai-shop/actions. Workflow: `.github/workflows/release.yml` in that repo. Live numbers: `GET /api/v1/latency/decisions`, and the console's **Judges' asks** view. |
| 2. Governance and audit | Three records. Our own hash-chained log, with a verify route. The same entries in Cloud Logging, log `shipgate-audit`, where each insertId is the event hash. Google Cloud Audit Logs (Data Access) are switched on for Vertex AI, so Google's own log records the Gemini calls. **This is not a Gemini Enterprise integration.** Registering the agent there is written as a request shape only and has never been sent. | `GET /api/v1/gates/{id}/audit-verify`. Logs Explorer: `logName="projects/ship-gate/logs/shipgate-audit"`. `GET /api/v1/governance/enterprise` reads `integrated: false`. |
| 3. Clear unit economics | Cost per decision at list price: $0.034 (mean), n = 8 decisions, from the same snapshot. It is a model cost only. It is not a bill, it leaves out Cloud Run, and no saving is claimed. Prices were read from Google's pricing page on 2 Dec 2026 and are in `ship-gate/config/prices.json`. | `GET /api/v1/cost` (measured) and `GET /api/v1/economics` (the arithmetic, line by line). Notes: [ship-gate/docs/unit-economics.md](ship-gate/docs/unit-economics.md). |

The numbers above are from the recorded runs of 5 and 6 Dec 2026 (Chai Shop releases #45 to #53). The endpoints above give the live numbers, each with its own n.

Live numbers reset on restart; the dated snapshot in `ship-gate/evidence/` keeps the recorded run's numbers (`GET /api/v1/evidence/snapshot`, labelled "Recorded snapshot" in the console), re-verifiable with `ship-gate/scripts/verify_snapshot.py`.

On other points from the feedback:

* **OSV.dev and NVD.** Known flaws come from OSV.dev, read live. NVD data reaches Ship Gate only through what OSV aggregates. Ship Gate does not query NVD for each package.
* **CODEOWNERS.** The pipeline sends the base branch's CODEOWNERS with each release, so a release cannot add its own author. With paired phones on, only a listed owner can say go or widen, and after two failed answers the gate escalates to a second owner (with only one owner listed, it stays held).
* **ADK.** The seven tools are plain function declarations on the Gemini Live API. `google-adk` is an optional extra and is not installed in the deployed service. We do not claim an ADK agent.

## Connect your own

**A repo, one step:**

```yaml
- uses: ak9381/shipgate/ship-gate/gate-action@dcf529b1de9121500680d9abc04c2bc2d0bbf0ae
  with:
    api-url: ${{ vars.SHIPGATE_API_URL }}
    hmac-secret: ${{ secrets.SHIPGATE_CI_HMAC_SECRET }}
    service: my-service
    artefact: dist/my-service.tgz
```

The step passes only when a go is bound to that artefact's digest and the re-hash matches. Anything else fails the job. Your deploy step should deploy only that digest.

**A laptop:**

```bash
pipx install "git+https://github.com/ak9381/shipgate#subdirectory=ship-gate/cli"
export SHIPGATE_API_URL=https://<your-gate>
shipgate install left-pad@1.3.0
```

`npm install` runs only after an allow on the phone. GitLab CI, Jenkins, CircleCI, Cloud Build, the canary contract and per-team keys: [docs/CONNECT.md](docs/CONNECT.md).

## Real and staged

**Real:**

* The Chai Shop pipeline on GitHub Actions, the Linux sandbox on the runner, the live npm and OSV.dev lookups.
* The Gemini Live call, the Gemini investigator and the Gemini reviewer, all on Vertex AI.
* The refusal of a go without an accepted reason, the follow-up question, the bound go, the pipeline re-hash and the 409.
* The 10 percent canary, the widen steps and the rollback. These move real Cloud Run traffic.
* The canary health probe. The errors it counts are real HTTP errors.
* The hash-chained audit log and the Cloud Logging sink.

**Staged, and labelled wherever it appears:**

* Chai Shop is fictional. Nothing is sold.
* The tampered package (`chai-pay-sdk` 1.4.1) is our own test package. It was never published. The secret it reads is a dummy. The server it tries to reach is a fake receiver on 127.0.0.1 inside the CI job.
* The canary fault is a test fault on a branch (`feature/payments-flaky`). The fee typo is a config change made for the demo (`config/card-fee-typo`).
* Some rehearsal runs on 4 Dec 2026 used a laptop's synthetic voice as the approver.
* On the console, `ship demo-payments` and `install <name>@<version>` read live npm and OSV.dev data. The other lines (`install lodahs`, `push config bot-features`, `push content sensor-rules`, `ship web-checkout`) are fixture replays with fictional data. The console labels them.
* `demo-payments` is a fictional service. Cloud Deploy and Binary Authorization are stubs behind flags and call no Google API.
* Locally the default model is a stub. `SHIPGATE_LLM` defaults to `fake`, labelled `fake-LLM`. It is never presented as Gemini. Gemini runs only with `SHIPGATE_LLM=gemini` and `SHIPGATE_ALLOW_PAID_CALLS=1`. The Cloud Run service sets both.

## What it gates

Each row is built to catch a moment. None of this claims a past incident would have gone differently.

| Change type | Built to catch the moment when | Class of incident |
| --- | --- | --- |
| Dependency | a release pulls a version that is hours old, runs code at install time, or carries a known flaw | package hijacks and known CVEs ([CISA on Log4j](https://www.cisa.gov/news-events/news/apache-log4j-vulnerability-guidance), [CISA on the Sep 2025 npm compromise](https://www.cisa.gov/news-events/alerts/2025/09/23/widespread-supply-chain-compromise-impacting-npm-ecosystem)) |
| Config push | a config file changes size or shape and is about to reach everything at once | config file grew past its limit ([post mortem](https://blog.cloudflare.com/18-november-2025-outage/)) |
| Content update | a content update goes to every machine at once and its fields do not match what the reader reads | content file and reader disagree on fields ([root cause analysis](https://www.crowdstrike.com/wp-content/uploads/2024/08/Channel-File-291-Incident-Root-Cause-Analysis-08.06.2024.pdf)) |
| Release | a switch is flipped while one server still runs old code | partial deploy ([SEC order](https://www.sec.gov/litigation/admin/2013/34-70694.pdf)) |

From CI, dependencies, vendored packages, config files, pages and workflow files inside the artefact are checked. More in [docs/handover/01-product-requirements.md](docs/handover/01-product-requirements.md).

## Limits

* **State is in memory, on one instance.** By default a restart or a redeploy clears open gates and the live panels. With `SHIPGATE_STATE=firestore` gates, sessions and the audit chain are saved to Firestore and come back after a restart. It is still one instance. Entries already in Cloud Logging stay. A waiting job fails closed.
* **No push notification.** The phone rings only while the app or the phone page is open.
* **Voice is not identity.** Ship Gate does not recognise speakers. Identity comes from pairing: with `SHIPGATE_DEVICE_AUTH=1` each phone carries a signed token for one approver, every voice decision route and both voice sockets refuse an unpaired caller, and the token's name is checked against CODEOWNERS. Stop and pause stay open, since they only make a release safer.
* **The demo link has no login unless pairing is on.** Without it, anyone with the link can open a gate and can also answer one. Rate limits and daily caps on paid Gemini calls apply. When a cap is hit the gate holds. Do not point a real pipeline at this link.
* **Gemini Enterprise registration is a request shape only.** It has never been sent.
* **ADK is optional and not installed.** NVD is reached only through OSV.
* **The Android app is a test build,** a native shell around the phone page. It is not a store release.
* **One automatic path, fixture only.** A machine-generated config push that passes the shape check can enter the 10 percent ring with no call, and is audited. It is reachable only from a console fixture line. A release from CI always asks.
* **Decision signals only tighten.** The server measures speech facts such as pauses and hedge words. A low certainty band adds one more question. Signals never approve and never label emotion.
* **Small samples.** Every number carries its n.
* There are no customers and no pricing. There is no licence file yet.

## Tests and eval

**Tests.** 900 pass (`cd ship-gate/backend && uv run pytest`, run 4 Dec 2026).

**Package eval, 51 of 51.** Real npm packages, read live from the npm registry and OSV.dev on 2 Dec 2026. Code graders, no model scoring. The tests replay the recordings offline. Scorecard: [ship-gate/eval/results/2026-12-02-live.md](ship-gate/eval/results/2026-12-02-live.md). Method and limits: [ship-gate/eval/README.md](ship-gate/eval/README.md). It is a sample of about 50 cases, not a benchmark. Detection of vulnerable and malicious versions depends on OSV.dev.

## Run it locally

Needs Python 3.11 or newer, [uv](https://docs.astral.sh/uv/) and Node.js.

```bash
cd ship-gate/backend
uv sync
uv run pytest
uv run uvicorn shipgate.main:app --host 127.0.0.1 --port 8741
```

```bash
cd ship-gate/packages/web-console
npm install
npm run dev
```

The console is at `http://127.0.0.1:8742`. The phone page is at `http://127.0.0.1:8741/phone`. This runs the stub model and fixtures, with no network calls and no spend.

Deploy, environment variables and the switches for Gemini, Gemini Live and Cloud Logging: [SETUP.md](SETUP.md).

## Repo map

```
ship-gate/backend/                FastAPI gate, reviewer, policy floor, audit chain, Live relay, phone page
ship-gate/packages/web-console/   Console (Vite, React)
ship-gate/packages/mobile-expo/   Android shell around the phone page
ship-gate/packages/install-guard/ npm and npx shims that ask the gate before an install
ship-gate/gate-action/            The one-step GitHub Action
ship-gate/cli/                    The shipgate CLI (one Python file)
ship-gate/sandbox/                Package sandbox for the CI runner
ship-gate/eval/                   Package eval: corpus, runner, recordings, results
ship-gate/config/                 Change policy thresholds and the price file
ship-gate/fixtures/               Fictional demo data
ship-gate/docs/                   Unit economics, production notes
docs/CONNECT.md                   Plug the gate into your pipeline
docs/handover/                    Design docs: requirements, architecture, prompts, API, evaluation
SETUP.md                          Run, test and deploy
HANDOVER.md                       Current state, known bugs, open decisions
```
