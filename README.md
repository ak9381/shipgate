# Ship Gate

**Your release waits for your spoken reason, and your yes only counts for those exact bytes.**

Ship Gate is for the on call approver who is away from the desk, on a phone, speaking English or Hinglish. A risky change is held. The phone says why. A spoken "go" counts only after a reviewer accepts the spoken reason, and only for the build digest that was read out.

Entry for Build with Google Gemini, problem statement 04, Real World Voice AI. State of this page: 3 Dec 2026, 00:10 IST.

## Try it

* **Live link:** https://ship-gate-387831123481.us-central1.run.app
* **Demo video:** [VIDEO URL]

What to click:

1. Open the link in Chrome on a laptop. This is the console. Press **Try it** for the guided tour. You can also leave `ship demo-payments` in the box and press **Ask the phone**. A held gate opens with the findings.
2. Open `/phone` in Chrome on an Android phone, or in Chrome on the same laptop. Allow the microphone. The page says why the release is held and asks why you need it.
3. Say a reason. Then say "go" with the first characters of the hash. A bare "go" with no accepted reason is refused.

What is live and what is fixture at the link:

| Line | Data |
| --- | --- |
| `ship demo-payments` | Live. Reads `esbuild@0.28.2` from the npm registry and asks OSV.dev. Gemini writes the investigation. |
| `install <name>@<version>` | Live. Any exact npm version. |
| `install lodahs`, `push config bot-features`, `push content sensor-rules`, `ship web-checkout` | Fixture replays. All names and data are fictional. The console labels them. |

The first request can take a few seconds while Cloud Run starts an instance. `/api/v1/health` shows which model and which flags the running revision uses.

## How it works

The loop the problem statement asks for, mapped to the code:

| Step | What does it | Where |
| --- | --- | --- |
| Voice | The phone page streams audio to a Gemini Live relay on the server. The phone holds no Google credential. | `ship-gate/backend/shipgate/live_relay.py`, `static/phone.js` |
| Understanding | Gemini Live has seven tools: `get_hold_reasons`, `submit_reason`, `say_go`, `hold`, `stop`, `widen`, `rollback`. There is no ship tool. The model cannot release anything. `widen` is refused unless the rollout is live and every target serves the approved digest; `rollback` only tightens. | `live_relay.py` |
| Gemini reasoning | Gemini (`gemini-3.8-flash`) investigates the change from fenced evidence and must cite excerpt lines. A reviewer checks the spoken reason against the findings. | `llm.py`, `evidence.py`, `reviewer.py` |
| Action | A policy floor decides the route. The model can only tighten it. The server binds the go to the build digest and hashes the bytes again before rollout. One changed bit is refused with HTTP 409. | `policy_floor.py`, `engine.py` |
| Measurable outcome | Every step lands in a hash chained audit log. Each entry is also written to Cloud Logging. Latency and cost are read from that record. | `chain.py`, `audit_sink.py`, `latency_panel.py`, `decision_cost.py` |

Silence keeps a gate held and rolls back a rollout that is already moving. An unknown answer, a timeout or an unreachable service holds. Nothing in that list releases.

## What it gates

Each row is built to catch a moment. None of this claims a past incident would have gone differently.

| Change type | Built to catch the moment when | Class of incident | Data in the demo |
| --- | --- | --- | --- |
| Dependency | a release pulls a version that is hours old, runs code at install time, or carries a known flaw | package hijacks and known CVEs ([CISA on Log4j](https://www.cisa.gov/news-events/news/apache-log4j-vulnerability-guidance), [CISA on the Sep 2025 npm compromise](https://www.cisa.gov/news-events/alerts/2025/09/23/widespread-supply-chain-compromise-impacting-npm-ecosystem)) | live npm and OSV.dev |
| Config push | a generated config file changes size or shape and is about to reach the whole network at once | config file grew past its limit ([post mortem](https://blog.cloudflare.com/18-november-2025-outage/)) | fixture |
| Content update | a content update is about to go to every machine at once, and its fields do not match what the reader reads | content file and reader disagree on fields ([root cause analysis](https://www.crowdstrike.com/wp-content/uploads/2024/08/Channel-File-291-Incident-Root-Cause-Analysis-08.06.2024.pdf)) | fixture |
| Release | a switch is flipped while one server still runs old code | partial deploy ([SEC order](https://www.sec.gov/litigation/admin/2013/34-70694.pdf)) | fixture fleet |

More in [docs/handover/01-product-requirements.md](docs/handover/01-product-requirements.md), section F10: outside script hosts on a web page and CI workflow changes, with the checks and what is not built.

## Proof

**Package eval, 51 of 51.** Real npm packages, read live from the npm registry and OSV.dev on 2 Dec 2026. Code graders, no model scoring. The tests replay the recordings offline.

| Group | Passed | Blocked | Held | Allowed |
| --- | --- | --- | --- | --- |
| Known vulnerable versions | 14 of 14 | 4 | 10 | 0 |
| Known malicious versions | 17 of 17 | 17 | 0 | 0 |
| Lookalike names | 6 of 6 | 5 | 1 | 0 |
| Genuine install scripts | 7 of 7 | 0 | 7 | 0 |
| Clean genuine packages | 7 of 7 | 0 | 7 | 0 |

Scorecard: [ship-gate/eval/results/2026-12-02-live.md](ship-gate/eval/results/2026-12-02-live.md). Method and limits: [ship-gate/eval/README.md](ship-gate/eval/README.md). The corpus is a sample of about 50 cases, not a benchmark. Detection of vulnerable and malicious versions depends on OSV.dev.

**Tests.** 435 pass (`cd ship-gate/backend && uv run pytest`, run 3 Dec 2026).

**Verified on Cloud Run:**

* Console at `/` and phone page at `/phone` served from one URL (3 Dec 2026).
* Gemini text investigation with `gemini-3.8-flash` on Vertex AI, location `global`, on the live `esbuild@0.28.2` release line (3 Dec 2026).
* Cloud Logging audit sink writing hash chained entries to log `shipgate-audit` (3 Dec 2026).
* Live npm registry and OSV.dev lookups (2 Dec 2026).

**Not measured yet:**

* A real Gemini Live voice session with a person. The relay and the seven tools are built and tested with a fake session. No person has spoken to it yet.
* A GitHub Actions run against the live service. The workflow exists and has not run.
* Latency per voice turn and cost per decision. Both read "not measured" until real sessions exist.

## The judges' three asks

| Ask | Where it is answered | State |
| --- | --- | --- |
| A live CI/CD test with measured voice latency | Console, **Judges’ asks** view. Workflow: `.github/workflows/ship-gate-release.yml`. It builds, opens a gate through a signed webhook, and waits for the spoken go. | Built. Not run on GitHub Actions yet. Latency n is 0. |
| Governance and audit | Console, **Proof** view: the audit chain, chain verify, and the Cloud Logging entry ids for the gate. In Logs Explorer: `logName="projects/ship-gate/logs/shipgate-audit"`. | Cloud Logging sink verified. This is the Gemini Live API and function calling on Gemini Enterprise Agent Platform, with audit in Cloud Logging. It is not a Gemini Enterprise governance integration. |
| Clear unit economics | Console, **Judges’ asks** view, and [ship-gate/docs/unit-economics.md](ship-gate/docs/unit-economics.md). | ASSUMPTION until measured. Modelled on Vertex list prices read on 2 Dec 2026: about $0.041 per decision (one 60 s Gemini Live call with 4 turns, one Gemini investigation call, one reviewer call). The arithmetic for every line is in `GET /api/v1/economics`. No measured cost per decision yet. |

## Honesty

**Real:** the gate and its state machine, the reviewer step, the digest bound go and the one bit refusal, the hash chained audit log, the Cloud Logging sink, the live npm and OSV.dev lookups, the Gemini text investigation, the 51 case eval.

**Fixture:** the config, content, web script and lookalike replays. The fleet that reports digests is a set of fixture targets. `demo-payments` is a fictional service. Cloud Deploy and Binary Authorization are stubs behind flags and call no Google API.

**Not yet run:** a Gemini Live session with a person, a GitHub Actions run against the live service, measured latency and cost.

Other things to know:

* **Voice is not identity.** Ship Gate does not recognise speakers. The approver is a declared field. The security claim is narrower: a stolen CI token cannot answer a live spoken question about this change.
* **Decision signals only tighten, and they are disclosed.** The server measures speech facts such as pauses and hedge words. A low certainty band adds one more question before a go counts. Signals never approve, never loosen, and never label emotion. The rule is fixed, has no model in it, and is shown in the console.
* **One automatic path.** A machine generated config push that passes the shape check and has a canary ring enters the 10 percent ring with no page, and is audited. A health spike still pages the phone. Content and code never take this path.
* **Local default is the stub.** `SHIPGATE_LLM` defaults to `fake`, a deterministic function labelled `fake-LLM`. It is never presented as Gemini. Gemini runs only with `SHIPGATE_LLM=gemini` and `SHIPGATE_ALLOW_PAID_CALLS=1`. The Cloud Run service sets both.
* **The demo API has no login.** Anyone with the link can open a gate, within per address rate limits and daily caps on paid Gemini calls and Live seconds. When a cap is hit the gate holds and the phone falls back to browser speech. That is acceptable for a demo link and not for production.
* **State is in memory.** A restart clears gates and the local chain file. Entries already in Cloud Logging stay.
* There are no customers and no pricing. Adoption is a bet we have not tested.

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

Replay the eval offline:

```bash
cd ship-gate/backend
uv run python ../eval/run_eval.py
```

## Deploy

One Cloud Run service serves the API, the console and the phone page. Commands, environment variables and the switches for Gemini, Gemini Live and the Cloud Logging sink are in [SETUP.md](SETUP.md).

To put the gate in your own pipeline (GitHub Actions, GitLab CI, Jenkins, CircleCI, a laptop terminal, Cloud Deploy), see [docs/CONNECT.md](docs/CONNECT.md).

## Repo map

```
ship-gate/backend/               FastAPI gate, reviewer, policy floor, audit chain, Live relay, phone page
ship-gate/packages/web-console/  Console (Vite, React)
ship-gate/packages/install-guard/ npm and npx shims that ask the gate before an install
ship-gate/eval/                  Package eval: corpus, runner, recordings, results
ship-gate/config/                Change policy thresholds and the price file
ship-gate/fixtures/              Fictional demo data
ship-gate/docs/                  Unit economics, production notes
.github/workflows/               Release workflow that waits for the spoken go
docs/handover/                   Design docs: requirements, architecture, prompts, API, evaluation
SETUP.md                         Run, test and deploy
HANDOVER.md                      Current state, known bugs, open decisions
```
