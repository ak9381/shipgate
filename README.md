# Ship Gate

[![Demo video](https://img.shields.io/badge/demo%20video-1%3A58%20on%20YouTube-ff0000)](https://youtu.be/DkFJewOEcpc)
[![Live prototype](https://img.shields.io/badge/live-Cloud%20Run-1a73e8)](https://ship-gate-387831123481.us-central1.run.app)
[![Public CI runs](https://img.shields.io/badge/CI-Chai%20Shop%20runs-2ea44f)](https://github.com/ak9381/chai-shop/actions)
[![Gemini Live](https://img.shields.io/badge/Gemini%20Live-Vertex%20AI-8e75b2)](#how-gemini-is-used)
[![Hackathon](https://img.shields.io/badge/Build%20with%20Google%20Gemini-Real--World%20Voice%20AI-fbbc04)](#the-judges-three-asks)

*A phone call that asks why before a risky release ships.*

Ship Gate is a release gate for on-call engineers. When CI is about to ship something risky, it holds the release, rings the approver's phone, says why, and takes a spoken, reasoned go that is bound to that exact build.

[![Watch the demo video](docs/images/hero.jpg)](https://youtu.be/DkFJewOEcpc)

**Demo video (1:58):** https://youtu.be/DkFJewOEcpc ·
**Live prototype (Setup page):** https://ship-gate-387831123481.us-central1.run.app ·
**Demo, no setup:** https://ship-gate-387831123481.us-central1.run.app/#/demo ·
**Public pipeline runs:** https://github.com/ak9381/chai-shop/actions

<sub>The hero image is the video thumbnail. The person on it is an AI avatar of Akash with an AI voice, and it is labelled as such in the video. The phone screen is a real run.</sub>

Built for **Build with Google Gemini**, Open Innovation track, problem statement 04: **Real-World Voice AI**. State of this page: 6 Dec 2026.

**Contents:** [How to review](#how-to-review-in-five-minutes) · [The problem](#the-problem) · [What Ship Gate does](#what-ship-gate-does) ·
[Try the demo](#try-the-demo-no-setup) · [Set up Ship Gate](#set-up-ship-gate-step-by-step) ·
[How it works](#how-it-works) · [Architecture](#architecture) · [How Gemini is used](#how-gemini-is-used) ·
[The judges' three asks](#the-judges-three-asks) · [Real and staged](#real-and-staged) ·
[What it gates](#what-it-gates) · [Limits](#limits) · [Tests and eval](#tests-and-eval) ·
[Run it locally](#run-it-locally) · [Repo map](#repo-map) · [Licence](#licence)

---

## How to review in five minutes

No account, no phone and no setup needed.

1. **Watch the video** (1:58): https://youtu.be/DkFJewOEcpc. It shows the real Gemini Live call on a paired Android phone and a real CI release.
2. **Open the demo:** https://ship-gate-387831123481.us-central1.run.app/#/demo (or **See the chai-shop demo** on the Setup page). Click **Test all three**. Repo and CI go green from real data. The phone stays "Waiting" unless Akash's paired phone is online.
3. **Run a release yourself:** click **Try a release now (no phone needed)**. It asks **Phone with you?** Choose **No, answer on this laptop**, or scan the code to answer in your phone's browser. Allow the microphone: Gemini Live says why the release is held and asks why you need it. Speak, or type:
   * `just ship it`. It is refused. The gate stays HELD and the reviewer asks again.
   * A real reason, for example why you need this version. A real Gemini reviewer checks it.
   * `go` (you can add the build id shown on screen). The go is bound to that build, the bytes are re-hashed, and it shows RELEASED.
4. **See the proof:** click **See the proof** for the judges' evidence page (latency, audit, cost, each with its n). The **Cloud Logging** card on the canvas lists the log entries written for your release.
5. **See real pipeline runs:** https://github.com/ak9381/chai-shop/actions. Every run is public.

The label at the top left reads **gemini · not Live** until a call starts (the text models are real Gemini; no voice call is running yet). Once you answer a release and allow the microphone it reads **Gemini Live**. The **i** next to it explains this. The demo release moves no real traffic and is audited as `voice.unpaired_demo`. A release from CI rings only the approver's paired phone. Live calls have caps: 3 minutes a call, 3 calls per 10 minutes, 30 minutes a day; when a cap is hit the gate holds.

---

## The problem

Risky releases often ship on a click. A dependency that is hours old, a config file that grew past its limit, a content update that goes to every machine at once: each has caused real outages and compromises (sources in [What it gates](#what-it-gates)). The person who can approve is often away from the desk, so the approval becomes a tap on a button with no reason behind it, and no proof that the bytes approved are the bytes that ship.

## What Ship Gate does

Ship Gate is for the on-call approver who is away from the desk.

1. The pipeline holds a risky release and runs the checks (npm registry, OSV.dev, a sandbox on the runner).
2. The phone rings. **Gemini Live says why the release is held** and asks why you need it.
3. You say your reason. **A Gemini reviewer checks that answer** against the findings.
4. Only then does "go" count, and only for the build you were told about: **the go is bound to the artefact's SHA-256**.
5. The pipeline re-hashes the bytes before deploy. A changed bit gets HTTP 409 and nothing ships.
6. The deploy goes to a 10 percent canary. If errors rise, **Ship Gate calls you back**, and "roll it back" or silence puts traffic back on the previous revision.

| The call: held, Gemini Live asks why | The alert: errors rose on the canary |
| --- | --- |
| [![Run #51: the phone shows HELD and Gemini Live says the package comes from a file in the repo, not from npm, and asks why](docs/images/demo-held-call.jpg)](docs/images/demo-held-call.jpg) | [![Run #52: the phone shows ALERT, Gemini Live says the new build's error rate is twenty percent against zero on the baseline](docs/images/demo-rollback-alert.jpg)](docs/images/demo-rollback-alert.jpg) |
| Chai Shop run #51. The phone page on Android (left) and the console (right). | Chai Shop run #52, a test fault on a branch. "Roll it back" or silence moves traffic back. |

<sub>Frames from the demo video. The phone and console are real recordings of the Chai Shop runs. The figure on the left is an AI avatar of Akash with an AI voice, labelled on screen.</sub>

---

## Try the demo (no setup)

Open **https://ship-gate-387831123481.us-central1.run.app/#/demo**. It is the same three setup steps, already done on Chai Shop (`ak9381/chai-shop`), a small fictional shop on Cloud Run whose release workflow has one Ship Gate step.

* **Test all three** runs the real checks against the real repo. Repo and CI go green from real data: the public workflow, and signed CI gates from that repo. The phone goes green only when Akash's paired phone is online, and the page says so.
* **Try a release now (no phone needed)** opens a demo release on the live canvas. You answer it here, by voice or typing. Real CI releases need the paired phone.
* **Open the live canvas** goes straight to the canvas.
* **See real pipeline runs:** [Chai Shop's Actions page](https://github.com/ak9381/chai-shop/actions). The runs are public.

![The chai-shop demo page: Try a release now, the three steps, and Your repo connected from real data](docs/images/setup-demo.jpg)

<sub>The live demo page on 6 Dec 2026, after <b>Test all three</b>: repo and CI connected from real data, the phone waiting because the paired phone was offline.</sub>

**The canvas and the phone page, by hand:**

1. **Open the canvas:** https://ship-gate-387831123481.us-central1.run.app/#/ (or **Skip to canvas** on the Setup page). It is a live workflow canvas. Start the default line, `ship demo-payments`. A held gate opens with the findings. **Answer on this laptop** opens the phone panel beside it.
2. **The phone page:** https://ship-gate-387831123481.us-central1.run.app/phone. For a demo release, scan the code the console shows: the phone page opens on that release and Gemini Live answers there, no pairing needed. A plain `/phone` with no release shows **Pair this phone**; pairing needs a code from the owner (see [Step 1](#step-1-pair-the-approvers-phone)) and is what lets the phone ring for a release from CI. Either way a "go" with no accepted reason is refused.

![The Ship Gate canvas: the whole gate on one page, from Change through Checks, Sandbox, Call, Reason and Go to the outcome](docs/images/console.jpg)

The first request can take a few seconds while Cloud Run starts. `/api/v1/health` shows the model and flags the running revision uses. The public service runs with `SHIPGATE_STATE=firestore` (its `/api/v1/health` shows `state_backend: firestore`), so open gates survive a restart; without that flag they live in memory. The public runs are the lasting evidence. Links of the form `#/node/...`, `/?gate=...` and `/phone?gate=...` open a gate while the service still keeps it; an old gate id that is gone opens the canvas at READY.

---

## Set up Ship Gate (step by step)

Open **https://ship-gate-387831123481.us-central1.run.app**. A plain visit opens the **Setup** page, **Connect your repo**: three steps, Approver's phone, Your repo and CI/CD pipeline.

* **What you type:** the approver's GitHub handle and your repo (`owner/name`), then **Test connection** on each step, or **Test all three**. Each check runs on the server and turns green only on real evidence.
* **What each step shows:** one line on what its test proves. **How to pair**, **Show command** and **Show CI step** open the QR code, the connect command and the CI step.
* **The count and the two links:** the page shows "n of 3 connected". **Go to the live canvas** unlocks at 3 of 3. **Skip to canvas** in the header is always there.

<table>
<tr>
<td width="72%"><img src="docs/images/setup-landing.jpg" alt="The Setup page: Connect your repo, the approver's GitHub handle and repo fields, Test all three, the Approver's phone, Your repo and CI/CD pipeline steps, and 0 of 3 connected"></td>
<td width="28%"><img src="docs/images/setup-mobile.jpg" alt="The Setup page at phone width"></td>
</tr>
<tr><td colspan="2"><sub>The Setup page on the live service, 6 Dec 2026, on a laptop and at phone width. <b>See the chai-shop demo</b> is the judges' way in. The <b>i</b> next to the top-left label explains what it means.</sub></td></tr>
</table>

You need a Ship Gate service URL, its signing key (`SHIPGATE_CI_HMAC_SECRET`, the same value on the server and in your CI), and an approver with the phone page or app open. The step-by-step guide is [ship-gate/docs/CONNECT.md](ship-gate/docs/CONNECT.md); the full reference (CircleCI, Cloud Build, the canary contract, per-team keys, limits) is [docs/CONNECT.md](docs/CONNECT.md).

### Step 1. Pair the approver's phone

Pairing is on when the service has `SHIPGATE_DEVICE_AUTH=1` and `SHIPGATE_DEVICE_KEY`. Then only a paired phone can answer a release from CI, an install or a Cloud Deploy gate, and only an approver listed in the repo's CODEOWNERS can say go. One exception: the console's built-in demo release can be answered without pairing, on the laptop or in a phone's browser, by Gemini Live, typing or browser speech. That answer has no approver name, moves no real traffic, and the audit marks it as `voice.unpaired_demo`. The other voice socket (`/ws/voice`) still needs a paired phone.

1. The owner clicks **Pair a phone** (in the Setup page's header, or under **How to pair** on the Approver's phone step), enters the approver's GitHub handle and the owner key. The key is used only in the browser to sign. It is never sent or stored.
2. The page shows a 6-digit code (one use, 10 minutes) and a QR code for the phone page.
3. The approver opens the phone page (scan the QR, or go to `/phone`) and types the code into **Pair this phone**. The phone page now says "Paired as @handle".
4. **Test connection**. The Setup page's Test connection reads the status; the phone itself sends the signed hello on load, after pairing, or from its own Test connection. The check is green when that handle's phone said hello in the last 15 minutes. It proves the phone is online. With pairing off, it says "pairing is off on this server" and stays grey.

<table>
<tr>
<td width="62%"><img src="docs/images/setup-pair-panel.jpg" alt="The Pair a phone panel: a 6-digit code for @octocat, 9:59 left, and a QR code for the phone page"></td>
<td width="38%"><img src="docs/images/setup-phone-paired.jpg" alt="The phone page after pairing: Test connection, Forget this phone, Paired as @octocat"></td>
</tr>
<tr><td colspan="2"><sub>Local run, test handle <code>@octocat</code>, a code that has long expired. <b>Forget this phone</b> removes the pairing from the phone.</sub></td></tr>
</table>

You can also mint a code from a terminal, where `SHIPGATE_DEVICE_KEY` is set: `python ship-gate/scripts/mint_device_token.py <github-handle> --base <service URL>`, or `shipgate_connect.py --pair <handle>` (below). Treat the code like a password: whoever holds it speaks as that handle. Codes live in the server's memory, so a restart drops unused ones.

### Step 2. Connect the repo

**With the connect script.** From a checkout of this repo, with `gh` signed in (with the `workflow` scope) and admin on the repo:

```bash
export SHIPGATE_API_URL=https://<your-gate>
export SHIPGATE_CI_HMAC_SECRET=...   # the gate's signing key
python3 ship-gate/scripts/shipgate_connect.py --repo owner/name
```

Run it from the root of a clone of github.com/ak9381/shipgate with `gh` signed in. Add `--dry-run` to check without changing anything.
Options such as `--service my-service` are in `--help`. The key is never printed or logged.

`shipgate connect` is the same script; it works only from that clone, not from a pipx install. It checks first (`gh` signed in, the gate answers, the key matches the server) and changes nothing if a check fails. Then it opens a pull request that adds `.github/workflows/ship-gate-release.yml` (never a push to the default branch), and sets the Actions variable `SHIPGATE_API_URL` and the secret `SHIPGATE_CI_HMAC_SECRET` through `gh`, the key on stdin. Add `--pair <handle>` to also mint a pairing code. Exit codes: `0` done, `1` setup problem, `2` a Ship Gate check failed, `3` a GitHub change failed part way (re-running is safe). Review the pull request, put in your own build and deploy steps, and merge it.

**By hand.** Add the step to your workflow (template: [ship-gate/examples/github-actions/ship-gate-release.yml](ship-gate/examples/github-actions/ship-gate-release.yml)):

```yaml
- uses: ak9381/shipgate/ship-gate/gate-action@c4d22e2cbf2b5e459d5ce32d7c233e43d1b52853
  with:
    api-url: ${{ vars.SHIPGATE_API_URL }}
    hmac-secret: ${{ secrets.SHIPGATE_CI_HMAC_SECRET }}
    service: my-service
    artefact: dist/my-service.tgz
```

The step passes only when a go is bound to that artefact's digest and the re-hash matches. Anything else fails the job. Your deploy step should deploy only that digest. Pin the action to a commit SHA, as above. Set the job's `timeout-minutes` above `wait-seconds`. Full example, every input and the outputs (`gate-id`, `digest`, `console-url`, `phone-url`): [ship-gate/gate-action/README.md](ship-gate/gate-action/README.md).

![The Ship Gate step in Chai Shop's release.yml: sandbox the new package, check the config, then wait for a spoken go](docs/images/connect-1-workflow-step.jpg)

<sub>Chai Shop's step also sandboxes new packages, shape-checks `config/fees.json` against `origin/main`, and has an off-by-default one-bit tamper test.</sub>

Then, in **Settings → Secrets and variables → Actions**, save:

* **Variable** `SHIPGATE_API_URL`: your Ship Gate service URL (https).
* **Secret** `SHIPGATE_CI_HMAC_SECRET`: the signing key. The service holds the same value. Never commit it.

Or with the CLI: `gh variable set SHIPGATE_API_URL --body <SERVICE_URL>` and `gh secret set SHIPGATE_CI_HMAC_SECRET` (it prompts). Per-team keys are also supported: [docs/CONNECT.md](docs/CONNECT.md).

![GitHub Actions secrets and variables: the variable SHIPGATE_API_URL and the secret SHIPGATE_CI_HMAC_SECRET, names only](docs/images/connect-2-secrets-and-variables.jpg)

<sub>Secret values are never shown by GitHub. The variable is the public prototype URL.</sub>

**Test connection.** The server reads the repo's public workflow files from GitHub and is green when one has `uses: ak9381/shipgate/ship-gate/gate-action@` (commented lines do not count). A private repo cannot be read this way; use the CI test. If GitHub rate-limits or times out, the check shows "could not check right now" (amber), never green.

### Step 3. Connect CI/CD

The CI check is green after your CI makes one signed call to this gate: either a real CI release from that repo, or a ping. It proves that a holder of the signing secret called. The page shows the date of the last signed call.

* **GitHub Actions:** run the workflow once. In **Actions**, choose it and **Run workflow**.
* **Any other CI, or a terminal:** with `SHIPGATE_API_URL` and `SHIPGATE_CI_HMAC_SECRET` in the environment,

  ```bash
  python ship-gate/cli/shipgate.py ping --repo owner/name
  python ship-gate/cli/shipgate.py release --service my-service --artefact dist/my-service.tgz
  ```

  `shipgate release` reads CODEOWNERS from `--base-ref` (default `origin/main`), so the CI job needs git and the base branch fetched.

  `ping` sends one signed hello. Exit codes: `0` the gate heard it, `1` fail closed (wrong key, bad repo name, unreachable gate, rate limited). `release` exits `0` only when a spoken go is bound to that artefact's sha256 and the ship call re-hashed the same bytes. Examples: [any shell](ship-gate/examples/shell/release-with-ship-gate.sh) (run against a local gate with the stub model), [GitLab CI](ship-gate/examples/gitlab-ci/.gitlab-ci.yml) and [Jenkins](ship-gate/examples/jenkins/Jenkinsfile) (both untested on real runners).

![Run workflow on Chai Shop's Release, with Ship Gate: branch to release, follow minutes, and the tamper test box](docs/images/connect-4-run-workflow.jpg)

<sub>Chai Shop's workflow takes the branch to release, how long the follow job watches the gate, and a TEST box that flips one bit to show the 409.</sub>

The run has three jobs: **release** (the gate, then install, test, build), **deploy** (re-hash, new Cloud Run revision, 10 percent canary) and **follow** (moves traffic to match what the approver says, and sends health reports).

![Chai Shop run #51: release, deploy and follow all passed, total 23m 59s](docs/images/connect-5-pipeline-graph.jpg)

Every run is public:

![Chai Shop's Actions page: 53 runs of Release, with Ship Gate, passed and failed](docs/images/actions-runs.jpg)

### All green: go to the live canvas

At 3 of 3 connected, **Go to the live canvas** opens. The next release from your CI holds there, and the paired phone rings.

**A laptop instead of CI:**

```bash
pipx install "git+https://github.com/ak9381/shipgate#subdirectory=ship-gate/cli"
export SHIPGATE_API_URL=https://<your-gate>
shipgate install left-pad@1.3.0
```

`npm install` runs only after an allow on the phone. GitLab CI, Jenkins, CircleCI, Cloud Build, the canary contract and per-team keys: [docs/CONNECT.md](docs/CONNECT.md).

---

## How it works

### One release, end to end

```mermaid
sequenceDiagram
    autonumber
    actor You as Approver (paired Android phone)
    participant CI as GitHub Actions
    participant SG as Ship Gate (Cloud Run)
    participant GL as Gemini Live
    participant GR as Gemini reviewer
    participant CR as Cloud Run canary

    You->>CI: Run workflow
    CI->>SG: Signed webhook: artefact, SHA-256, CODEOWNERS
    SG->>SG: Checks: npm registry, OSV.dev, change type
    CI->>SG: Signed sandbox report (new package run with the network cut)
    SG-->>You: Held. The phone rings
    GL->>You: Why it is held, and why do you need it?
    You->>GL: Your spoken reason
    SG->>GR: Reason plus findings
    GR-->>SG: Accepted, or a follow-up question
    You->>GL: Go
    SG->>SG: Go bound to the artefact's SHA-256
    CI->>SG: Re-hash of the bytes about to deploy
    alt digest differs
        SG-->>CI: HTTP 409. Gate rejected. Nothing ships
    else same bytes
        SG-->>CI: Bound. Deploy job may run
        CI->>CR: New revision, check it serves the digest, 10 percent
        You->>GL: Widen (50, 90, 100)
        loop about every 10 s
            CI->>CR: Probe checkout on new and previous revision
            CI->>SG: Signed health report
        end
        SG-->>You: Error spike. Ship Gate calls the phone
        GL->>You: The error rates. Roll back, or silence rolls back
        CI->>CR: All traffic on the previous revision
    end
```

### Step by step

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

### Setup checks

The Setup page (`/`) and the demo (`#/demo`) call three routes. None of them can approve or ship, and none returns a secret. Hellos and pings are kept in memory only, so a restart clears them (a live CI gate still counts).

| Route | What it does |
| --- | --- |
| `GET /api/v1/setup/status?principal=<handle>&repo=<owner/name>` | The three checks (phone, repo, CI), each with a state and a label, plus how many are connected. Unknown or a GitHub error is never green. |
| `POST /api/v1/setup/phone-hello` | The paired phone page sends its device token. The server verifies it and records that handle as online. Answers 200 with `ok` true or false (429 when rate limited). |
| `POST /api/v1/setup/ci-ping` | Body `{repo}`, signed exactly like the gate webhook (`x-shipgate-signature`). Sent by `shipgate.py ping`. An unsigned call from outside gets 401. |

The repo check reads public workflow files from GitHub only when the service has `SHIPGATE_SETUP_GITHUB=1`. Code: `ship-gate/backend/shipgate/setup_checks.py`.

### Gate states

```mermaid
stateDiagram-v2
    [*] --> awaiting: gate opened, checks run
    awaiting --> blocked: checks route to block
    awaiting --> held: findings ready, phone rings
    held --> held: weak reason, follow-up question
    held --> rolling_out: go after reviewer pass and the re-hash matches (10 percent)
    held --> rejected: digest changed (HTTP 409)
    held --> stopped: Stop
    rolling_out --> rolling_out: widen to 50, 90, 100
    rolling_out --> paused: Pause
    rolling_out --> rolled_back: roll back, hold or silence on an alert
    blocked --> [*]
    rejected --> [*]
    stopped --> [*]
    paused --> [*]
    rolled_back --> [*]
```

Final states are sticky. A blocked, rejected, stopped, paused or rolled back gate does not reopen. A new release needs a new gate. Silence, an unknown answer, a timeout or an unreachable service holds. None of them releases. After two failed answers the gate escalates to a second owner (with only one owner listed, it stays held).

---

## Architecture

```mermaid
flowchart LR
    subgraph CI["Your pipeline (GitHub Actions)"]
        STEP["Ship Gate step<br/>signed webhook, waits"]
        SBX["Sandbox on the runner<br/>network cut, strace"]
        DEP["deploy and follow jobs<br/>re-hash, canary, health probe"]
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
    NPM["npm registry + OSV.dev"]
    PHONE["Android phone<br/>paired, rings, you speak"]
    CON["Web console<br/>watch only"]

    STEP --> CHK
    SBX -->|"signed report"| CHK
    CHK <--> NPM
    CHK --> ENG
    ENG <--> REL
    REL <-->|"audio + tool calls"| LIVE
    PHONE <-->|"WebSocket audio"| REL
    ENG -->|"spoken reason"| REV
    ENG --> AUD
    AUD --> LOG
    ENG --> FS
    ENG -->|"go, digest"| DEP
    DEP -->|"moves traffic"| RUN
    DEP -->|"signed health reports"| ENG
    CON -.->|"read"| ENG
```

- **Who decides:** the gate engine, in plain code. Gemini explains, asks and judges the reason; it has no tool that ships, and its route can only tighten the rules' route.
- **What binds the yes:** the go is stored with the artefact's SHA-256. The deploy job hashes the bytes again and sends that digest; any change gets HTTP 409.
- **Who moves traffic:** the pipeline's deploy and follow jobs (in Chai Shop they sign in with Workload Identity Federation, no keys; see that repo's `release.yml`). Ship Gate itself holds no Cloud Run permission. The pipeline moves traffic; the gate decides.
- **Who can speak:** with pairing on, only a paired phone (HMAC device token from a one-time pairing code) can answer or approve a release from CI, and only a CODEOWNERS approver of that service can say go. The built-in demo release is the one exception: it can be answered from an unpaired laptop or phone (Gemini Live or HTTP), with no approver name, and the audit records `voice.unpaired_demo`. Stop and Pause stay open to anyone, so the gate can always be made safer.
- **What is kept:** on the deployed service, gate state in Firestore (survives a redeploy; the default is memory); every event in a hash chain, mirrored to Cloud Logging; Google's own Cloud Audit Logs record each Gemini call.

---

## How Gemini is used

| Part | Model | What it does | What it cannot do |
| --- | --- | --- | --- |
| The call | Gemini Live (`gemini-3.8-live`, Vertex AI), through a server relay | Says why the release is held, asks why you need it, hears go, widen, hold or roll back, states the error rates on an alert | Ship. There is no ship tool |
| The investigator | `gemini-3.8-flash`, Vertex AI, temperature 0 | Writes the hold reasons from the findings, citing evidence lines (`[E1:3]`) | Cite a line that is not in the evidence; the citation check fails closed |
| The reviewer | `gemini-3.8-flash`, Vertex AI, temperature 0 | Checks the spoken reason against the findings: accept, or ask a follow-up | Loosen a route. Its route can only tighten the rules' route |

Gemini Live has seven tools: `get_hold_reasons`, `submit_reason`, `say_go`, `hold`, `stop`, `widen`, `rollback`. There is no ship tool. The model cannot release anything, and it can only tighten a route. `widen` is refused unless the rollout is live and every reported target serves the approved digest. The phone holds no Google credential.

Locally the default model is a stub: `SHIPGATE_LLM` defaults to `fake`, labelled `fake-LLM`. It is never presented as Gemini. Gemini runs only with `SHIPGATE_LLM=gemini` and `SHIPGATE_ALLOW_PAID_CALLS=1`. The Cloud Run service sets both.

**Barge-in and Hinglish.** You can talk over Gemini Live: the relay passes the model's interrupt signal to the phone, which drops the rest of the reply (`live_relay.py`, audit event `live.interrupted`; `phone.js`). "ruk jao", "ruko" or "wait wait" is a barge-in that takes the safe route: it cancels a go or widen the ship tool has not run, and rolls back a rollout that is on a health alert (`engine.barge_in`). The Live prompt tells the model to speak English, Hindi or Hinglish and to switch when the person does, and "haan" or "chalao" counts as a go on a Live call (`live_relay.SYSTEM_INSTRUCTION`, `GO_WORDS`). No separate number is claimed for Hindi or Hinglish turns.

---

## The judges' three asks

| Ask | Answer | Where to find proof |
| --- | --- | --- |
| 1. A live CI/CD test with measured voice latency | Chai Shop releases through Ship Gate on GitHub Actions and deploys to Cloud Run. **A spoken turn takes 1.8 s median (p95 7.6 s, n = 18)**: all Gemini Live turns, end of your voice to its first audio, read from the console on 6 Dec (the figure in the video, deck and form). The later snapshot splits the same kind of turns in two groups. Gemini's reply, from the end of your voice to its first audio: median 1,374 ms, p95 1,406 ms, n = 4. Turns that wait for a check (the Gemini reviewer or a gate tool): median 2.9 s, p95 10.7 s, n = 14. Recorded runs of 5 and 6 Dec 2026, snapshot in `ship-gate/evidence/snapshot-2026-12-06.json`. | Public runs: https://github.com/ak9381/chai-shop/actions. Workflow: `.github/workflows/release.yml` in that repo. Live numbers: `GET /api/v1/latency/decisions`, and the console's **Judges' evidence** page (`#/node/judges`). |
| 2. Governance and audit | Three records. Our own hash-chained log, with a verify route. The same entries in Cloud Logging, log `shipgate-audit`, where each insertId is the event hash. Google Cloud Audit Logs (Data Access) are switched on for Vertex AI, so Google's own log records the Gemini calls. **This is not a Gemini Enterprise integration.** Registering the agent there is written as a request shape only and has never been sent. | `GET /api/v1/gates/{id}/audit-verify`. Logs Explorer: `logName="projects/ship-gate/logs/shipgate-audit"`. `GET /api/v1/governance/enterprise` reads `integrated: false`. |
| 3. Clear unit economics | Cost per decision at list price: $0.034 (mean), n = 8 decisions, from the same snapshot. It is a model cost only. It is not a bill, it leaves out Cloud Run, and no saving is claimed. Prices were read from Google's pricing page on 2 Dec 2026 and are in `ship-gate/config/prices.json`. | `GET /api/v1/cost` (measured) and `GET /api/v1/economics` (the arithmetic, line by line). Notes: [ship-gate/docs/unit-economics.md](ship-gate/docs/unit-economics.md). |

![Logs Explorer in project ship-gate: the shipgate-audit log, one entry per gate event, each with its hash and the hash before it](docs/images/cloud-logging-audit.jpg)

<sub>Logs Explorer on 6 Dec 2026, query <code>logName="projects/ship-gate/logs/shipgate-audit"</code>, showing the entries from a demo release (<code>voice.typed</code>, <code>reviewer.verdict</code>, <code>voice.unpaired_demo</code>). The console needs access to the project, so this screenshot stands in for the link. In the app, the <b>Cloud Logging</b> card lists the same entry ids.</sub>

The numbers above are from the recorded runs of 5 and 6 Dec 2026 (Chai Shop releases #45 to #53). The endpoints above give the live numbers, each with its own n.

The 1.8 s figure is the console's voice latency on 6 Dec (median 1,763 ms, p95 7,630 ms, n = 18). The snapshot's two groups split the same kind of turns, so their medians differ. All are measured; none is an estimate.

Live numbers reset on restart; the dated snapshot in `ship-gate/evidence/` keeps the recorded run's numbers (`GET /api/v1/evidence/snapshot`, labelled "Recorded snapshot" in the console), re-verifiable with `ship-gate/scripts/verify_snapshot.py`.

The snapshot's older `latency_cohorts` block still carries the note "No live Gemini Live session has been run". That panel counts pipeline stage timings only, not Live turns; the Live numbers are under `voice_latency` in the same file.

On other points from the feedback:

* **OSV.dev and NVD.** Known flaws come from OSV.dev, read live. NVD data reaches Ship Gate only through what OSV aggregates. Ship Gate does not query NVD for each package.
* **CODEOWNERS.** The pipeline sends the base branch's CODEOWNERS with each release, so a release cannot add its own author. With paired phones on, only a listed owner can say go or widen on a CI release.
* **ADK.** The seven tools are plain function declarations on the Gemini Live API. `google-adk` is an optional extra and is not installed in the deployed service. We do not claim an ADK agent.

---

## Real and staged

**Real:**

* The Chai Shop pipeline on GitHub Actions, the Linux sandbox on the runner, the live npm and OSV.dev lookups.
* The Gemini Live call, the Gemini investigator and the Gemini reviewer, all on Vertex AI.
* The refusal of a go without an accepted reason, the follow-up question, the bound go, the pipeline re-hash and the 409.
* The 10 percent canary, the widen steps and the rollback. These move real Cloud Run traffic.
* The canary health probe. The errors it counts are real HTTP errors.
* The hash-chained audit log and the Cloud Logging sink.

**Staged, and labelled wherever it appears:**

* **In the demo video,** the presenter is an AI avatar of Akash with an AI voice, labelled on screen. The background music is AI-generated. The phone and console footage are real screen recordings of the Chai Shop runs.
* Chai Shop is fictional. Nothing is sold. There are no customers yet.
* The tampered package (`chai-pay-sdk` 1.4.1) is our own test package. It was never published. The secret it reads is a dummy. The server it tries to reach is a fake receiver on 127.0.0.1 inside the CI job.
* The canary fault is a test fault on a branch (`feature/payments-flaky`). The fee typo is a config change made for the demo (`config/card-fee-typo`).
* Some rehearsal runs on 4 Dec 2026 used a laptop's synthetic voice as the approver.
* On the console, `ship demo-payments` and `install <name>@<version>` read live npm and OSV.dev data. The other lines (`install lodahs`, `push config bot-features`, `push content sensor-rules`, `ship web-checkout`) are fixture replays with fictional data. The console labels them.
* `demo-payments` is a fictional service. Cloud Deploy and Binary Authorization are stubs behind flags and call no Google API.
* Locally the default model is a stub (see [How Gemini is used](#how-gemini-is-used)).

---

## What it gates

Each row is built to catch a moment. None of this claims a past incident would have gone differently.

| Change type | Built to catch the moment when | Class of incident |
| --- | --- | --- |
| Dependency | a release pulls a version that is hours old, runs code at install time, or carries a known flaw | package hijacks and known CVEs ([CISA on Log4j](https://www.cisa.gov/news-events/news/apache-log4j-vulnerability-guidance), [CISA on the Sep 2025 npm compromise](https://www.cisa.gov/news-events/alerts/2025/09/23/widespread-supply-chain-compromise-impacting-npm-ecosystem)) |
| Config push | a config file changes size or shape and is about to reach everything at once | config file grew past its limit ([post mortem](https://blog.cloudflare.com/18-november-2025-outage/)) |
| Content update | a content update goes to every machine at once and its fields do not match what the reader reads | content file and reader disagree on fields ([root cause analysis](https://www.crowdstrike.com/wp-content/uploads/2024/08/Channel-File-291-Incident-Root-Cause-Analysis-08.06.2024.pdf)) |
| Release | a switch is flipped while one server still runs old code | partial deploy ([SEC order](https://www.sec.gov/litigation/admin/2013/34-70694.pdf)) |

From CI, dependencies, vendored packages, config files, pages and workflow files inside the artefact are checked. More in [docs/handover/01-product-requirements.md](docs/handover/01-product-requirements.md).

---

## Limits

* **State is in memory, on one instance.** By default a restart or a redeploy clears open gates and the live panels. With `SHIPGATE_STATE=firestore` gates, sessions and the audit chain are saved to Firestore and come back after a restart. It is still one instance. Entries already in Cloud Logging stay. A waiting job fails closed.
* **No push notification.** The phone rings only while the app or the phone page is open.
* **Voice is not identity.** Ship Gate does not recognise speakers. Identity comes from pairing: with `SHIPGATE_DEVICE_AUTH=1` each phone carries a signed token for one approver, and the voice sockets and every voice decision route refuse an unpaired caller for a CI release, an install or a Cloud Deploy gate. The token's name is checked against CODEOWNERS. The built-in demo release takes an unpaired answer (Gemini Live, typed or browser speech); it has no approver name and is audited as `voice.unpaired_demo`. A paired phone does not attach itself to a demo release. Stop and pause stay open, since they only make a release safer.
* **The demo link has no login.** Anyone with the link can open a demo release, answer it, and stop or pause any gate. With pairing off they can answer any gate. With pairing on, a release from CI can be answered only by a paired phone. Rate limits and daily caps on paid Gemini calls apply. When a cap is hit the gate holds. Do not point a real pipeline at this link.
* **Gemini Enterprise, ADK and NVD:** see [The judges' three asks](#the-judges-three-asks).
* **The Android app is a test build,** a native shell around the phone page. It is not a store release.
* **One automatic path, fixture only.** A machine-generated config push that passes the shape check can enter the 10 percent ring with no call, and is audited. It is reachable only from a console fixture line. A release from CI always asks.
* **Decision signals only tighten.** The server measures speech facts such as pauses and hedge words. A low certainty band adds one more question. Signals never approve and never label emotion.
* **Small samples.** Every number carries its n.
* There are no customers and no pricing.

---

## Tests and eval

**Tests.** The backend test suite runs offline with the stub model: `cd ship-gate/backend && uv run pytest`.

**Package eval, 51 of 51.** Real npm packages, read live from the npm registry and OSV.dev on 2 Dec 2026. Code graders, no model scoring. The tests replay the recordings offline. Scorecard: [ship-gate/eval/results/2026-12-02-live.md](ship-gate/eval/results/2026-12-02-live.md). Method and limits: [ship-gate/eval/README.md](ship-gate/eval/README.md). It is a sample of about 50 cases, not a benchmark. Detection of vulnerable and malicious versions depends on OSV.dev.

---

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

---

## Repo map

```
ship-gate/backend/                FastAPI gate, reviewer, policy floor, audit chain, Live relay, phone page
ship-gate/packages/web-console/   Console (Vite, React)
ship-gate/packages/mobile-expo/   Android shell around the phone page
ship-gate/packages/install-guard/ npm and npx shims that ask the gate before an install
ship-gate/gate-action/            The one-step GitHub Action
ship-gate/cli/                    The shipgate CLI (one Python file): release, install, status, warm, ping, connect
ship-gate/scripts/                shipgate_connect.py (connect a repo), mint_device_token.py, CI helpers
ship-gate/examples/               CI templates: GitHub Actions, GitLab CI, Jenkins, any shell
ship-gate/sandbox/                Package sandbox for the CI runner
ship-gate/eval/                   Package eval: corpus, runner, recordings, results
ship-gate/evidence/               Dated snapshot of the recorded runs
ship-gate/config/                 Change policy thresholds and the price file
ship-gate/fixtures/               Fictional demo data
ship-gate/docs/                   CONNECT.md (step by step), unit economics, production notes
docs/CONNECT.md                   Full reference for plugging the gate into your pipeline
docs/images/                      Screenshots and demo frames used on this page
docs/handover/                    Design docs: requirements, architecture, prompts, API, evaluation
SETUP.md                          Run, test and deploy
```

## Licence

No licence is granted. All rights are reserved by the author. The repo is public so the hackathon judges can read it; you are welcome to read the code and try the live prototype. Ask before you reuse any of it. Third-party parts keep their own licences: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
