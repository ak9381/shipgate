# Ship Gate (the code tree)

Start with the [top README](../README.md). It has the live link, the release flow, what is real and what is staged, and the limits. This page only says what is in this folder. State of this page: 6 Dec 2026.

Ship Gate holds a risky release or install until a person answers on the phone. Gemini Live says why it is held. The person says why they need it. A Gemini reviewer checks that reason. Only then does "go" count, and the go is bound to the artefact's SHA-256. A release from CI is shipped by the pipeline after its own re-hash. A changed bit gets HTTP 409.

## What is in this folder

| Path | What |
| --- | --- |
| `backend/` | FastAPI gate, checks, reviewer, policy floor, audit chain, Gemini Live relay, the phone page |
| `packages/web-console/` | Console (Vite, React) |
| `packages/mobile-expo/` | Android shell around the phone page (test build) |
| `packages/install-guard/` | npm and npx shims that ask the gate before an install |
| `gate-action/` | The one-step GitHub Action |
| `cli/` | The `shipgate` CLI for laptops and other CI systems |
| `sandbox/` | Package sandbox for the CI runner |
| `eval/` | Package eval: corpus, runner, recordings, results |
| `config/` | Change policy thresholds and the price file |
| `fixtures/`, `demo-service/`, `demo-release/` | Fictional demo data |
| `docs/` | CONNECT.md (step by step), unit economics and older notes |

## Run it

Commands assume your shell is in `ship-gate/`.

```bash
cd backend && uv sync && uv run pytest
uv run uvicorn shipgate.main:app --host 127.0.0.1 --port 8741
```

```bash
cd packages/web-console && npm install && npm run dev
```

The console runs on port 8742 and proxies `/api` to port 8741. The phone page is at `http://127.0.0.1:8741/phone`.

## Local default is a stub

`SHIPGATE_LLM` defaults to `fake`. That is a deterministic function, labelled `fake-LLM`. It is not Gemini and not Gemini Live. The default reviewer is a fake too, labelled "Not Gemini". A local run makes no network calls and no spend.

Gemini text runs only with `SHIPGATE_LLM=gemini` and `SHIPGATE_ALLOW_PAID_CALLS=1`. Gemini Live runs only with `SHIPGATE_LIVE=gemini` and `SHIPGATE_ALLOW_PAID_CALLS=1`. Both use Vertex AI with Application Default Credentials. The deployed Cloud Run service sets these. All switches are in [SETUP.md](../SETUP.md).

## What is live and what is not

| Piece | State |
| --- | --- |
| CI | Live through the Chai Shop pipeline (`ak9381/chai-shop`) on GitHub Actions, with the action in `gate-action/`. |
| Voice | Gemini Live (`gemini-3.8-live`) on Vertex AI, through the server relay. |
| Investigator and reviewer | `gemini-3.8-flash` on Vertex AI, temperature 0. |
| Package data | Live npm registry and OSV.dev. NVD only through what OSV aggregates. |
| Audit | Hash-chained log, also written to Cloud Logging (log `shipgate-audit`). |
| Gemini Enterprise | A request shape only. Never sent. Not an integration. |
| ADK | Optional extra. Not installed in the deployed image. |
| Cloud Deploy, Binary Authorization | Stubs behind flags. No Google API is called. |
| State | Firestore (`SHIPGATE_STATE=firestore`), one instance. Survives a redeploy; use a new `SHIPGATE_STATE_PREFIX` for a clean slate. |
| Push notifications | Not built. The phone page or app must be open. |

## Rules the code keeps

* A go, allow or allow once before a reviewer pass is refused. Two failed answers escalate.
* The go is bound to the build digest. The bytes are hashed again before anything ships.
* The model can only tighten a route. It has no ship tool.
* Unknown, timeout, parse error or unreachable service: hold or block, never allow.
* Final states are sticky. Silence holds a gate and rolls back a moving rollout.

The other files in `docs/` (`production.md`, `go-live.md`, `demo-script.md`, `gcp-fit.md`, `latency-benchmark.md`) were written before the Cloud Run deploy. Where they disagree with the top README, the top README is right.
