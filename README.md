# Ship Gate

**A voice gate for risky releases, built on Gemini Live and Gemini on Vertex AI.**

Risky releases often ship on a click, with no reason given and no proof that the approved bytes are the bytes that ship. Ship Gate holds the release in CI, rings the approver's phone, and Gemini Live says why it is held and asks why you need it. A Gemini reviewer checks the spoken reason, and only then does "go" count, bound to that build's SHA-256.

**Live:** https://ship-gate-387831123481.us-central1.run.app · **Demo video (13 Dec 2026 update):** VIDEO_LINK_TBD · **First video (1:58):** https://youtu.be/DkFJewOEcpc · Build with Google Gemini, problem statement 04, Real-World Voice AI.

## Contents

- [Setup and run](#setup-and-run): install, open a gate with no key, rebuild the data, Gemini with your own key, the site, the API, the tests
- [Links](#links): the live site, the demo, the phone page, the video, the public CI runs
- [For judges](#for-judges): a 2-minute look, the [walk-through](#walkthrough), [live or recorded](#live-or-recorded), [connect your own repo](#connect-your-own-repo)
- [Why it matters](#why-it-matters) · [How it works](#how-it-works) · [Use case](#use-case) · [How it uses Gemini](#how-it-uses-gemini) · [How Ship Gate uses Google Cloud](#how-ship-gate-uses-google-cloud)
- [Where the data lives](#where-the-data-lives) · [Results](#results) · [Limits](#limits)
- [Licence](#licence)

[![Watch the demo video](docs/images/hero.jpg)](https://youtu.be/DkFJewOEcpc)

## Setup and run

[![README setup check](https://github.com/ak9381/shipgate/actions/workflows/readme-check.yml/badge.svg?branch=main)](https://github.com/ak9381/shipgate/actions/workflows/readme-check.yml)

**Tested on macOS by hand on 12 Dec 2026, and on macOS, Windows and Linux by the GitHub Actions workflow `.github/workflows/readme-check.yml` (the badge shows its latest run). You need git, Python 3.11 or newer, [uv](https://docs.astral.sh/uv/) and Node 22. Steps 1, 2, 3, 5, 6 and 7 need no key.**

**Real Gemini needs your own Google Cloud project (or a Gemini API key) and paid calls: see step 4.** On the public site, pairing a phone and the owner's device key are for the owner only, so judges cannot pair a phone there. The public site's demo release needs neither (see [For judges](#for-judges)).

Commands that differ are given twice, labelled **bash** (macOS, Linux) and **PowerShell** (Windows). Paths with `/` work in both.

**Fastest way: the `shipgate` command on your laptop.** Any Ship Gate server hands out a one-line installer: the public site, or your own from step 2 at `http://127.0.0.1:8741`. It needs Python 3.10 or newer. It checks every file against the server's SHA-256 manifest, writes only to `~/.shipgate`, and asks before it adds itself to your PATH. `connect` uses your own `gh`, signed in.

bash:
```bash
curl -fsSL https://ship-gate-387831123481.us-central1.run.app/install.sh | sh
# then, in a new terminal, so the shipgate command is on your PATH:
shipgate connect https://github.com/OWNER/REPO --dry-run     # prints every change, makes none
```
PowerShell:
```powershell
irm https://ship-gate-387831123481.us-central1.run.app/install.ps1 | iex
# then, in a new terminal, so the shipgate command is on your PATH:
shipgate connect https://github.com/OWNER/REPO --dry-run
```
Without `--dry-run` it opens a pull request with the workflow and, unless a rule already covers it, a CODEOWNERS line, and sets the Actions variable and secret (the key goes to `gh` on stdin, never on the command line). `shipgate guard on` makes npm and npx ask the gate first; `shipgate uninstall` removes it all. The CI check runs the installer on all three systems against a local server.

**Point npm at the gate.** On a laptop, `shipgate registry on` writes two lines to `~/.npmrc` (the gate as npm's registry, and a token for this laptop), so every npm download goes through the gate; `shipgate registry off` puts the file back. A CI runner sets the same two settings in its workflow, and a company can push them through device management. A project `.npmrc` or `npm --registry` skips the gate. Details: [SETUP.md](SETUP.md#point-npm-at-the-gate).

**1. Install.** Get uv first if you do not have it.

bash:
```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```
PowerShell:
```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```
Then, the same in bash and PowerShell:
```bash
git clone https://github.com/ak9381/shipgate
cd shipgate/ship-gate/backend
uv sync                                     # makes .venv and installs the backend
cd ../packages/web-console
npm ci                                      # "found 0 vulnerabilities", about 2 s on this Mac
cd ../../backend
```

**2. Open one gate end to end, with no key.** The model defaults to a stub (`SHIPGATE_LLM=fake`, labelled `fake-LLM`, never Gemini). Start the server in one terminal (same in both shells):
```bash
uv run uvicorn shipgate.main:app --host 127.0.0.1 --port 8741
# log line: SHIPGATE_LLM=fake provider=fake-LLM live_gemini=false. This is not live Gemini.
```
In a second terminal, open the fictional `demo-payments` release, try "go" too early, give a vague reason, a real one, then "go", then ship. This is the same path the phone takes.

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
Output from the bash block on this Mac, 12 Dec 2026 (PowerShell prints the same values):
```text
fake fake-LLM fake-reviewer. Not Gemini.
go False reviewer has not passed awaiting
reason False ask_follow_up held
reason True None held
go True None held
{"accepted":true,"status_code":200,"status":"rolling_out","rollout":{"percent":10,"paused":false,"error_rate":null,"baseline_error_rate":null},"artefact_sha256":"e3dac0fe1f10c8592b3f267de66bffe4398632659a0a90e8086493984dcf8723"}
```
Open a new gate the same way and ship it with a different digest (bash: `-H "X-Shipgate-Artefact-Sha256: $(printf '0%.0s' {1..64})"`; PowerShell: `"X-Shipgate-Artefact-Sha256" = ("0" * 64)`). It returns HTTP 409, `"The artefact the pipeline is about to deploy is not the approved build."`, and the gate is `rejected`. PowerShell shows the 409 as an error. A "go" sent without the digest is also refused and rejects the gate.

![The local console with the stub model: demo-payments HELD at step 4 of 6, the call ringing, "Phone with you?" on the right, and the footer saying model and reviewer are fake, not Gemini](docs/images/local-held.jpg)

*The local console after `ship demo-payments` (12 Dec 2026, stub model). The footer says what is fake.*

**3. Rebuild the data from what is in the repo.** The fixtures in `ship-gate/fixtures/` are committed. These replay them, the package eval and the recorded evidence. Same in both shells, from `ship-gate/backend`, with the server from step 2 still up. The eval and the snapshot check need no network. The replays go through the server, which asks OSV.dev about the lodahs@9.9.9 lookalike. OSV lists it as malicious (MAL-2025-25502), so that gate is blocked and takes no voice decision. With no network the lookup fails closed and blocks it too:
```bash
uv run python ../scripts/seed_replays.py           # 0.99 s on this Mac
# - poisoned npm: decision block status blocked chain True block recorded True
# - fleet canary: decision hold status held chain True voice.decision True
# - mismatched transaction: decision hold status held chain True voice.decision True
# - jdk image: decision hold status held chain True voice.decision True
# replays: 7
uv run python ../eval/run_eval.py --no-write       # 0.41 s, replays 51 recorded npm cases
# Corpus: 51 npm cases. Passed: 51 of 51.
# Threat cases (vulnerable, malicious, lookalike): 37 of 37 detected as expected.
uv run python ../scripts/verify_snapshot.py ../evidence/snapshot-2026-12-06.json
# {"count": 499, "index": null, "ok": true}         the recorded audit chain, 499 events
```
`--no-write` keeps the results folder as it is. Without it the eval writes `ship-gate/eval/results/<date>-offline.json`.

**4. Real Gemini with your own key** (paid calls on your account). Not run in this check: no paid call was made for this README. Stop the step 2 server, set the variables, then start it again.

bash:
```bash
gcloud auth application-default login                  # Vertex AI uses your gcloud sign-in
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
Then rerun the step 2 block first (the command line), then open the app (step 5). What to expect, from the code, not from a run here: `/api/v1/health` shows `"llm": "gemini"` and `"reviewer_label": "gemini-reviewer"`; the hold reasons come from `gemini-3.8-flash` with evidence citations; a reason is judged by the Gemini reviewer, so the exact sentence in step 2 may get a follow-up question instead of a pass. With `SHIPGATE_LLM=gemini` and no `SHIPGATE_ALLOW_PAID_CALLS=1`, the gate fails closed and says `gemini-disabled`. Without a project, `GEMINI_API_KEY` is used for the investigator and Live; the Gemini reviewer needs a project and region. Every variable, the daily caps and the Cloud Run deploy: [SETUP.md](SETUP.md).

**Where a key goes.** Three parts call a model: the investigator (writes the hold reasons) and the reviewer (judges your reason), both `gemini-3.8-flash`, and the voice call, `gemini-3.8-live` through the server relay. Nothing else needs a key, and the phone never holds one. Keep the project id and any key in your shell. The app does not read a `.env` file; if you keep one, `.gitignore` already covers `.env` and `.env.*`, so it is never committed.

**5. Open the site locally.** With the backend from step 2 or 4 running, start the console in another terminal (same in both shells):
```bash
cd ../packages/web-console
npm run dev                  # Local: http://127.0.0.1:8742/
```
Open `http://127.0.0.1:8742` for the console (it proxies `/api` to 8741) and `http://127.0.0.1:8741/phone` for the phone page. Both answered 200 on this Mac on 12 Dec 2026. Type `ship demo-payments` on the canvas, or open a gate from step 2 at `http://127.0.0.1:8742/?gate=<gate id>`.

![The local Setup page: Connect your repo, See the chai-shop demo, the three steps not checked, and the label "fake model, not Gemini"](docs/images/local-setup.jpg)

![The local phone page for demo-payments: HELD, "Needs your voice", tzdata-lite 1.0.0, build e3dac0fe, Hear why](docs/images/local-phone.jpg)

*Local Setup page and local phone page, 12 Dec 2026, stub model.*

**6. The API.** FastAPI, 60 paths; the interactive docs are at `http://127.0.0.1:8741/docs`. The routes a judge needs:

| Route | What it does |
| --- | --- |
| `GET /api/v1/health` | The model, the labels (`fake-LLM` or `gemini`), the caps and the flags |
| `GET /api/v1/setup/status?principal=<handle>&repo=<owner/name>` | The three setup checks: phone, repo, CI. Never green on an unknown |
| `POST /api/v1/talk` | Opens a release gate from a line such as `ship demo-payments` |
| `GET /api/v1/gates`, `GET /api/v1/gates/{id}` | The gates and their findings |
| `POST /api/v1/voice/{session}/utterance` | One spoken or typed answer |
| `POST /api/v1/gates/{id}/tools/ship` | Ship after a bound go; a different digest gets 409 |
| `GET /api/v1/gates/{id}/audit-verify` | Re-walks the hash chain, read only |
| `POST /api/v1/ci/webhook` | The signed CI call that opens a gate from a pipeline |
| `GET /api/v1/latency/decisions`, `/api/v1/cost`, `/api/v1/economics`, `/api/v1/evidence/snapshot` | The judges' numbers, each with its n |

There is no MCP server. Pipelines call the API through the GitHub Action or the `shipgate` CLI (`ship-gate/cli/shipgate.py`: release, install, status, warm, ping, connect, setup, guard, uninstall).

**7. Rerun the tests.**
```bash
uv run pytest -q -p no:warnings          # from ship-gate/backend: 1065 passed, 1 skipped on this Mac, 12 Dec 2026
cd ../packages/web-console
npm test                                 # tests 5, pass 5
npm run build
```
`tests/test_docs.py` checks this README: section order, the commands, both shells, the length and no secrets.

## Links

| Link | What it is |
| --- | --- |
| **[ship-gate-387831123481.us-central1.run.app](https://ship-gate-387831123481.us-central1.run.app)** | The live service on Cloud Run. Opens the Setup page |
| **[/#/demo](https://ship-gate-387831123481.us-central1.run.app/#/demo)** | The chai-shop demo: the three setup steps done on a real repo, and a release you can answer |
| **[/phone](https://ship-gate-387831123481.us-central1.run.app/phone)** | The phone page. Pairing needs a code from the owner |
| **[Video (1:58)](https://youtu.be/DkFJewOEcpc)** | The demo film. The presenter is an AI avatar of Akash with an AI voice, labelled on screen; the phone and console are real recordings |
| **[Chai Shop Actions](https://github.com/ak9381/chai-shop/actions)** | Every public pipeline run that went through Ship Gate |
| **[docs/CONNECT.md](docs/CONNECT.md)**, **[ship-gate/docs/CONNECT.md](ship-gate/docs/CONNECT.md)** | Plug the gate into your pipeline: full reference, and step by step |
| **[SETUP.md](SETUP.md)** | Every variable, the deploy, the Gemini switches |
| **[ship-gate/docs/unit-economics.md](ship-gate/docs/unit-economics.md)** | The cost arithmetic |

## For judges

**About 2 minutes, nothing to install, no key.**

1. Open https://ship-gate-387831123481.us-central1.run.app. The **Setup** page shows the three steps to connect a repo.
   ![The live Setup page: Connect your repo, the handle and repo fields, Test all three, and the three steps](docs/images/setup-landing.jpg)
2. Click **See the chai-shop demo**, then **Test all three**. Repo and CI go green from real data. The phone stays waiting unless the owner's paired phone is online, and the page says so.
   ![The chai-shop demo page after Test all three: repo and CI connected from real data, the phone waiting](docs/images/setup-demo.jpg)
3. Click **Try a release now (no phone needed)**. The canvas opens on a held release and asks **Phone with you?**
   ![The live canvas: the whole gate on one page, from Change through Checks, Sandbox, Call, Reason and Go](docs/images/console.jpg)
4. Choose **No, answer on this laptop** and allow the microphone. Gemini Live says why it is held and asks why you need it. Say or type `just ship it` (refused), then a real reason, then `go`. It shows RELEASED.
   ![Chai Shop run #51: the phone shows HELD and Gemini Live asks why](docs/images/demo-held-call.jpg)
5. Click **See the proof**. The Judges' evidence page gives latency, audit and cost, each with its n.
   ![The live Judges' evidence page: Live CI/CD run with measured voice latency, median 1763 ms, p95 7630 ms, n=18, with the Chai Shop run links](docs/images/live-proof.jpg)

The label at the top left reads **gemini · not Live** until a call starts, then **Gemini Live**. Live calls have caps: 3 minutes a call, 3 calls per 10 minutes, 30 minutes a day; when a cap is hit the gate holds. The step 4 picture is a frame from the video, on a paired Android phone; on a laptop the same panel opens beside the canvas.

<a id="walkthrough"></a>

<details>
<summary><b>Walk-through by screen, with a screenshot for each</b></summary>

#### The Setup page

A plain visit opens **Connect your repo**: the approver's GitHub handle, the repo, and three steps (Approver's phone, Your repo, CI/CD pipeline). Each **Test connection** runs on the server and turns green only on real evidence. **Go to the live canvas** unlocks at 3 of 3; **Skip to canvas** is always there.

<table>
<tr>
<td width="72%"><img src="docs/images/setup-landing.jpg" alt="The Setup page: Connect your repo, the handle and repo fields, Test all three, the three steps and 0 of 3 connected"></td>
<td width="28%"><img src="docs/images/setup-mobile.jpg" alt="The Setup page at phone width"></td>
</tr>
<tr><td colspan="2"><sub>The live service, 6 Dec 2026, on a laptop and at phone width.</sub></td></tr>
</table>

#### The chai-shop demo

The same three steps, already done on Chai Shop (`ak9381/chai-shop`), a small fictional shop on Cloud Run whose release workflow has one Ship Gate step. **Test all three** reads the real repo and its signed CI calls.

![The chai-shop demo page: Try a release now, the three steps, and Your repo connected from real data](docs/images/setup-demo.jpg)

#### The canvas

The whole gate on one page: Change, Checks, Sandbox, Call, Reason, Go, then the outcome. `ship demo-payments` reads live npm and OSV.dev data. The Audit chain and Cloud Logging cards list the entries written for your release.

![The Ship Gate canvas from Change through Checks, Sandbox, Call, Reason and Go](docs/images/console.jpg)

#### The call and the alert

On a held release, Gemini Live says why and asks why you need it. After a go, the pipeline deploys a 10 percent canary; if errors rise, Ship Gate calls back and "roll it back" or silence moves traffic back.

| The call | The alert |
| --- | --- |
| [![Run #51: the phone shows HELD and Gemini Live says the package comes from a file in the repo, not from npm](docs/images/demo-held-call.jpg)](docs/images/demo-held-call.jpg) | [![Run #52: the phone shows ALERT, the new build's error rate is twenty percent against zero on the baseline](docs/images/demo-rollback-alert.jpg)](docs/images/demo-rollback-alert.jpg) |
| Chai Shop run #51, phone page on Android and the console. | Chai Shop run #52, a test fault on a branch. |

<sub>Frames from the demo video. The figure on the left is an AI avatar of Akash, labelled on screen.</sub>

#### The proof

The Judges' evidence page holds the three asks with their numbers. The same audit entries are in Cloud Logging, log `shipgate-audit`, each insertId the event hash.

![Logs Explorer: the shipgate-audit log, one entry per gate event, each with its hash and the hash before it](docs/images/cloud-logging-audit.jpg)

#### The public runs

Every Chai Shop run is public. A run has three jobs: release (the gate), deploy (re-hash, 10 percent canary) and follow (traffic follows what the approver says).

![Chai Shop run #51: release, deploy and follow all passed](docs/images/connect-5-pipeline-graph.jpg)

![Chai Shop's Actions page: runs of Release, with Ship Gate, passed and failed](docs/images/actions-runs.jpg)

</details>

### Live or recorded

**Live now:** the Gemini Live call, the Gemini investigator and reviewer on Vertex AI, the live npm and OSV.dev lookups for `ship demo-payments` and `install <name>@<version>`, the refusal of an early go, the bound go and the re-hash, and the audit chain with its Cloud Logging copy. The demo release moves no real traffic and is audited as `voice.unpaired_demo`.

**Recorded:** the latency and cost numbers in `ship-gate/evidence/snapshot-2026-12-06.json` (Chai Shop runs of 5 and 6 Dec 2026, labelled "Recorded snapshot" in the console); the package eval recordings of 2 Dec 2026. **Fixtures:** the other console lines (`install lodahs`, `push config bot-features`, `push content sensor-rules`, `ship web-checkout`) replay fictional data and are labelled. Chai Shop is fictional, `chai-pay-sdk` 1.4.1 is our own never-published test package, and the canary fault is a test branch. Some rehearsal runs on 4 Dec 2026 used a laptop's synthetic voice as the approver.

### Connect your own repo

Tested on Chai Shop, public runs of 4 to 6 Dec 2026. You need your own Ship Gate service (the public one keeps its pairing key with the owner), its signing key `SHIPGATE_CI_HMAC_SECRET` (the same value on the server and in your CI), and an approver with the phone page open. Step by step: [ship-gate/docs/CONNECT.md](ship-gate/docs/CONNECT.md).

1. **Pair the approver's phone.** With `SHIPGATE_DEVICE_AUTH=1` and `SHIPGATE_DEVICE_KEY` on the service, the owner clicks **Pair a phone** and gets a one-use code (10 minutes) and a QR code. The approver types the code into **Pair this phone** on `/phone`. Only a paired phone can answer a CI release, and only a CODEOWNERS approver can say go. The paired handle must match a CODEOWNERS entry of the repo being released, or the gate refuses that person's go.
   <table><tr>
   <td width="62%"><img src="docs/images/setup-pair-panel.jpg" alt="The Pair a phone panel: a one-use code for a test handle and a QR code for the phone page"></td>
   <td width="38%"><img src="docs/images/setup-phone-paired.jpg" alt="The phone page after pairing: Paired as the test handle"></td>
   </tr></table>
2. **Connect the repo.** With `gh` signed in: `shipgate connect https://github.com/owner/name` after the installer above, or `python ship-gate/scripts/shipgate_connect.py --repo owner/name` from a clone (add `--dry-run` to check first). It opens a pull request that adds the workflow and sets the Actions variable `SHIPGATE_API_URL` and secret `SHIPGATE_CI_HMAC_SECRET`. Or add the step by hand:
   ```yaml
   - uses: ak9381/shipgate/ship-gate/gate-action@c4d22e2cbf2b5e459d5ce32d7c233e43d1b52853
     with:
       api-url: ${{ vars.SHIPGATE_API_URL }}
       hmac-secret: ${{ secrets.SHIPGATE_CI_HMAC_SECRET }}
       service: my-service
       artefact: dist/my-service.tgz
   ```
   ![The Ship Gate step in Chai Shop's release.yml](docs/images/connect-1-workflow-step.jpg)
   ![GitHub Actions secrets and variables: SHIPGATE_API_URL and SHIPGATE_CI_HMAC_SECRET, names only](docs/images/connect-2-secrets-and-variables.jpg)
3. **Connect CI/CD.** Run the workflow once, or send one signed ping: `python ship-gate/cli/shipgate.py ping --repo owner/name`. The CI check is green after one signed call. GitLab CI, Jenkins, CircleCI and Cloud Build: [docs/CONNECT.md](docs/CONNECT.md). Cloud Build example and its real runs: `ship-gate/examples/cloud-build` (see [How Ship Gate uses Google Cloud](#how-ship-gate-uses-google-cloud)).
   ![Run workflow on Chai Shop's Release, with Ship Gate](docs/images/connect-4-run-workflow.jpg)

## Why it matters

A release that goes out while one server still runs old code can cost a firm fast. In Knight Capital's 2012 case, the SEC order says the firm "lost more than $460 million" after about forty-five minutes of orders from a partial deploy ([SEC order 34-70694](https://www.sec.gov/litigation/admin/2013/34-70694.pdf), read 12 Dec 2026). Other classes Ship Gate is built for: package hijacks and known flaws ([CISA on the Sep 2025 npm compromise](https://www.cisa.gov/news-events/alerts/2025/09/23/widespread-supply-chain-compromise-impacting-npm-ecosystem), [CISA on Log4j](https://www.cisa.gov/news-events/news/apache-log4j-vulnerability-guidance)), a config file that grew past its limit ([post mortem](https://blog.cloudflare.com/18-november-2025-outage/)), and a content update that reached every machine at once ([root cause analysis](https://www.crowdstrike.com/wp-content/uploads/2024/08/Channel-File-291-Incident-Root-Cause-Analysis-08.06.2024.pdf)). None of this claims a past incident would have gone differently.

The approver is often away from the desk, so approval becomes a tap with no reason and no proof that the approved bytes ship. Ship Gate asks why, by voice, and binds the answer to the build.

## How it works

```mermaid
sequenceDiagram
    autonumber
    actor You as Approver (paired phone)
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
        CI->>CR: New revision, 10 percent
        You->>GL: Widen (50, 90, 100)
        loop about every 10 s
            CI->>SG: Signed health report
        end
        SG-->>You: Error spike. Ship Gate calls the phone
        GL->>You: The error rates. Roll back, or silence rolls back
        CI->>CR: All traffic on the previous revision
    end
```

```mermaid
flowchart LR
    subgraph CI["Your pipeline (GitHub Actions)"]
        STEP["Ship Gate step<br/>signed webhook, waits"]
        SBX["Sandbox on the runner<br/>network cut"]
        DEP["deploy and follow jobs<br/>re-hash, canary, health probe"]
    end
    subgraph SG["Ship Gate (FastAPI on Cloud Run)"]
        CHK["Checks<br/>npm registry, OSV.dev, change type"]
        ENG["Gate engine<br/>state machine, go bound to SHA-256"]
        REL["Gemini Live relay<br/>7 tools, no ship tool"]
        AUD["Audit chain<br/>hash-chained events"]
    end
    subgraph G["Google Cloud"]
        LIVE["Gemini Live API<br/>gemini-3.8-live, Vertex AI"]
        REV["Gemini reviewer<br/>gemini-3.8-flash, Vertex AI"]
        FS[("Firestore<br/>gate state")]
        LOG[("Cloud Logging")]
        RUN["Cloud Run service<br/>10% canary, widen, roll back"]
    end
    PHONE["Phone<br/>paired, rings, you speak"]

    STEP --> CHK
    SBX -->|"signed report"| CHK
    CHK --> ENG
    ENG <--> REL
    REL <-->|"audio + tool calls"| LIVE
    PHONE <-->|"WebSocket audio"| REL
    ENG -->|"spoken reason"| REV
    ENG --> AUD --> LOG
    ENG --> FS
    ENG -->|"go, digest"| DEP
    DEP -->|"moves traffic"| RUN
    DEP -->|"signed health reports"| ENG
```

The gate engine decides, in plain code. Gemini explains, asks and judges the reason; it has no tool that ships. The pipeline moves traffic; Ship Gate holds no Cloud Run permission. Final states (blocked, rejected, stopped, paused, rolled back) do not reopen. Silence, an unknown answer, a timeout or an unreachable service holds. After two failed answers the gate escalates to a second owner.

## Use case

Chai Shop's payday release adds `chai-pay-sdk` from a vendor folder and changes `config/fees.json`. CI holds it and the approver's phone rings. Gemini Live says the package comes from a file in the repo, not from npm, and asks why. The approver says what the change is for and accepts the risk; the reviewer passes it; "go" binds to the build. The deploy goes to 10 percent, a test fault raises errors, Ship Gate calls back, and "roll it back" moves traffic to the previous revision (runs #51 and #52).

**The paths that matter.**

- `go before a reason -> refused -> gate stays HELD`
- `reason accepted -> go bound to SHA-256 -> re-hash differs -> HTTP 409, nothing ships`
- `canary errors rise -> phone rings -> "roll it back" or silence -> previous revision`

## How it uses Gemini

**Gemini Live** (`gemini-3.8-live`, Vertex AI, through a server relay) is the call. Voice is the point: the approver is away from the desk, and a spoken reason is harder to give on autopilot than a tap. It has seven tools: `get_hold_reasons`, `submit_reason`, `say_go`, `hold`, `stop`, `widen`, `rollback`. There is no ship tool. `widen` is refused unless the rollout is live and every reported target serves the approved digest. You can talk over it: the relay passes the interrupt to the phone, and "ruk jao", "ruko" or "wait wait" takes the safe route. The prompt tells it to speak English, Hindi or Hinglish and to switch when you do.

**The investigator and the reviewer** (`gemini-3.8-flash`, Vertex AI, temperature 0). The investigator writes the hold reasons and must cite evidence lines (`[E1:3]`); a citation to a line that is not there fails closed. The reviewer checks the spoken reason against the findings: pass, or a follow-up question. Its route can only tighten the rules' route, never loosen it.

**Guards and limits.** Gemini runs only with `SHIPGATE_LLM=gemini` and `SHIPGATE_ALLOW_PAID_CALLS=1`; the default is the labelled stub. Package text and spoken reasons sit inside a nonce fence as data. Caps: 3 minutes a Live call, 3 calls per 10 minutes per address, 30 minutes of Live a day, and a daily cap on text calls. Over a cap, the gate holds.

**The judges' three asks.**

| Ask | Answer | Proof |
| --- | --- | --- |
| 1. A live CI/CD test with measured voice latency | Chai Shop releases through Ship Gate on GitHub Actions and deploys to Cloud Run. A spoken turn takes **1.8 s median (p95 7.6 s, n = 18)**, all Gemini Live turns, end of your voice to its first audio. | [Chai Shop Actions](https://github.com/ak9381/chai-shop/actions), `GET /api/v1/latency/decisions`, the Judges' evidence page |
| 2. Governance and audit | Our hash-chained log with a verify route; the same entries in Cloud Logging (log `shipgate-audit`); Google Cloud Audit Logs (Data Access) on for Vertex AI. **Not registered in Gemini Enterprise.** Google requires a verified Google Workspace or Cloud Identity organization to activate Gemini Enterprise ([Google codelab](https://codelabs.developers.google.com/building-ai-agents-3-ways), read 12 Dec 2026), and a solo developer's personal account has none. We checked on the console: the project can open the subscription form, but nothing was created or bought. Registration stays a request shape that was never sent. | `GET /api/v1/gates/{id}/audit-verify`, `GET /api/v1/governance/enterprise` (`integrated: false`) |
| 3. Clear unit economics | **$0.034 per decision** (mean, n = 8) at list price. Model cost only, not a bill, no Cloud Run, no saving claimed. | `GET /api/v1/cost`, `GET /api/v1/economics`, `ship-gate/config/prices.json` |

On other points: known flaws come from OSV.dev, read live (NVD only through what OSV aggregates). The pipeline sends the base branch's CODEOWNERS, so a release cannot add its own approver. The seven Live tools are plain function declarations on the Live API. The investigator's tool step runs on Google ADK (below); the Live call is not an ADK agent.

### How Ship Gate uses Google Cloud

Only services we can point to in the code, the config or the live service. Health is `GET /api/v1/health` on the live URL. Gemini Enterprise is not registered: it needs a Google Workspace or Cloud Identity organization (see the judges' asks above).

| Service | What it does | How to check |
| --- | --- | --- |
| Gemini on Vertex AI, investigator | Writes the hold reasons with cited evidence lines | Health: `"llm": "gemini"`, `last_real_gemini_text_call_at`; code `llm.py` |
| Gemini on Vertex AI, reviewer | Judges the spoken reason: pass or a follow-up | Health: `"reviewer_label": "gemini-reviewer"`; a gate's `reviewer.verdict` event |
| Gemini Live API | The voice call on the phone or laptop, through the server relay | Health: `"live_model": "gemini-3.8-live"`, `"live_provider_label": "gemini-live"`; `live_relay.py` |
| Google ADK | Runs the investigator's tool step in Gemini mode | Health: `agent_runtime.mode` is `adk` (`last_run` shows whether it ran since the last restart); `tools.py` |
| Cloud Run | Hosts Ship Gate; in the Cloud Build release it also serves the 10 percent canary and rolls it back | The live URL; `ship-gate/examples/cloud-build/cloud-run-canary.sh` |
| Cloud Build | The release pipeline: sandbox, gate, re-hash, image, canary, follow | `ship-gate/examples/cloud-build/chai-shop-release.yaml` and `cloudbuild.yaml`; runs below |
| Firestore | Gate state, sessions, audit events and the approvals ledger | Health: `"state_backend": "firestore"`, `state_persisted`; `state_store.py` |
| Cloud Logging | A copy of every audit event | Log name `shipgate-audit`, insertId = event hash; `audit_sink.py` |
| Cloud Audit Logs | Data Access logs for the Vertex AI calls | Turned on in the project console; nothing in the repo shows it |
| Secret Manager | The CI signing key `shipgate-ci-hmac` for Cloud Build | `availableSecrets` in both Cloud Build YAML files; for the service, set up per [SETUP.md](SETUP.md) |
| Artifact Registry | Holds the release image built from the approved bytes | `chai-shop-release.yaml` step `image` (`*-docker.pkg.dev`); a `--source` deploy also uses it ([SETUP.md](SETUP.md)) |

**Real Cloud Build runs** (project ship-gate, Chai Shop test release):

- 12 Dec 2026, build d0106678: the gate held the release, nobody answered, and the build failed closed after its 180 s wait. Nothing deployed.
- 13 Dec 2026 (IST), full go and 409 run: Gemini Live refused "just ship it", the Gemini reviewer passed the real reason, and the spoken go was bound to build `5b84fb8d`. The pipeline then sent a different digest, got HTTP 409, and the gate is `rejected`. Nothing deployed.
- 13 Dec 2026 (IST), canary rehearsal: deploy, canary and follow ran. The new revision took 10 percent, a test fault gave 20 percent errors against 0 on stable, Ship Gate saw the spike and the canary went back to 0 percent. The phone alert during a moving rollout was fixed on 13 Dec (PR #14).

## Where the data lives

| Path | What | Size |
| --- | --- | --- |
| `ship-gate/evidence/` | Dated snapshots of the recorded runs (5 and 6 Dec 2026) and their audit chains | 484 KB |
| `ship-gate/eval/recordings/` | 51 trimmed npm and OSV.dev replies, one per eval case | 480 KB |
| `ship-gate/eval/results/` | Eval scorecards, 2 Dec 2026 | 224 KB |
| `ship-gate/fixtures/` | Fictional demo data (`demo-payments`, `lodahs`, config and content replays) | 128 KB |
| `ship-gate/config/prices.json` | List prices read from Google's pricing page on 2 Dec 2026 | 2 KB |
| `ship-gate/config/change-policy.json` | Thresholds for the config shape check | 1 KB |
| Firestore (deployed service) | Gate state, sessions and audit events, so open gates survive a restart | not in the repo |
| Cloud Logging, log `shipgate-audit` | One entry per audit event, insertId = event hash | not in the repo |

The npm and OSV.dev replies are public data read on 2 Dec 2026; each package keeps its own licence. Everything else in the repo is fictional demo data. Third-party code: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Results

| Claim | n | Date | Source |
| --- | --- | --- | --- |
| Voice turn, end of your voice to Gemini Live's first audio: **median 1.8 s (1,763 ms), p95 7.6 s (7,630 ms)** | 18 turns | 5 and 6 Dec 2026 runs; read from the console on 6 Dec and again on the live Judges' evidence page on 12 Dec | `GET /api/v1/latency/decisions` (the file below splits the same 18 turns) |
| Gemini's reply alone: median 1,374 ms, p95 1,406 ms | 4 turns | 6 Dec 2026 | `ship-gate/evidence/snapshot-2026-12-06.json`, `voice_latency.reply` |
| Turns that wait for the reviewer or a gate tool: median 2.9 s, p95 10.7 s | 14 turns | 6 Dec 2026 | same file, `voice_latency.after_check` |
| Cost per decision at list price: mean $0.034, median $0.024 | 8 decisions | 6 Dec 2026, prices of 2 Dec | same file, `cost_per_decision` |
| Audit chain verifies | 499 events | captured 6 Dec, re-verified 12 Dec 2026 | `ship-gate/evidence/snapshot-2026-12-06.chain.jsonl`, `verify_snapshot.py` |
| Package eval: 51 of 51 passed; 37 of 37 threats held or blocked | 51 cases | live 2 Dec 2026, offline replay 12 Dec 2026 | `ship-gate/eval/results/2026-12-02-live.md` |
| Backend tests | 1065 passed, 1 skipped | 12 Dec 2026, macOS | `uv run pytest` |

**The honest misses.** `scripts/run_e2e.py` passed 29 of 31 checks on 2 Dec 2026 ([SETUP.md](SETUP.md)); on 12 Dec 2026 it stopped on a 60 s timeout in its local pipeline step on this Mac. The package eval is a sample of about 50 cases, not a benchmark, and detection depends on OSV.dev. Hinglish and barge-in are built and tested in code, but no number is claimed for Hindi or Hinglish turns. The snapshot's older `latency_cohorts` block still says "No live Gemini Live session has been run"; it counts pipeline stages only, and the Live numbers are under `voice_latency`.

## Limits

- **One instance.** State is in memory by default; with `SHIPGATE_STATE=firestore` (as on the public service) open gates survive a restart. A waiting job fails closed.
- **No push notification.** The phone rings only while the app or the phone page is open.
- **Voice is not identity.** Identity comes from pairing: each paired phone carries a signed token for one approver, checked against CODEOWNERS. The demo release takes an unpaired answer, with no approver name, audited as `voice.unpaired_demo`.
- **The demo link has no login.** Anyone with it can open a demo release, answer it, and stop or pause a gate. Do not point a real pipeline at the public service.
- **Small samples.** Every number carries its n. There are no customers and no pricing.
- **The Android app is a test build,** a shell around the phone page, not a store release.
- **One automatic path, fixture only.** A machine-generated config push that passes the shape check can enter the 10 percent ring with no call. A release from CI always asks.
- **Stubs.** Cloud Deploy and Binary Authorization are stubs behind flags and call no Google API. GitLab CI and Jenkins examples are untested on real runners.

## Licence

No licence is granted. All rights are reserved by the author. The repo is public so the hackathon judges can read it; you are welcome to read the code and try the live prototype. Ask before you reuse any of it. Third-party parts keep their own licences: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
