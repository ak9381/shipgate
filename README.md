# Ship Gate

Ship Gate is one product. You say "ship <service>". It runs the install checklist, holds the change, and pages the phone with why. A reviewer checks the spoken reason before a confirm counts, and that confirm is bound to the build digest. Google Cloud is the plumbing underneath: Cloud Deploy, Binary Authorization, and Cloud Logging. The install gate is the headline. Every change is voiced. Nothing auto-passes. Silence keeps it held. This tree is not deployed.

Owner: Akash K Raju. Prototype target: Sunday 6 Dec 2026, 11:59 PM IST.

The tree the design describes as `ship-gate/` is the `ship-gate/` directory in this repository. The two-minute words are in `ship-gate/docs/demo-script.md`. The commands a person would run later are in `ship-gate/docs/go-live.md`. They were not run here.

## What is real

- The FastAPI gate, hash-chained audit log, in-memory tarball scan, metadata triage, phantom-URL checks, evidence bundle, citation check, and voice state machine.
- PATH shims for `npm` and `npx` that resolve with `npm --dry-run --json --ignore-scripts`, ask the gate, and install only on an exact `allow`. If the API is down, resolution fails, or the decision is anything else, nothing is installed.
- A Vite console that can stop or pause. It cannot release.
- An Expo phone screen where hold, allow once, swap, go, widen, and silence are decided. Desktop stop and desktop pause both make the phone ask why. Pause still freezes the rollout.
- A payments demo, local CI scripts, and an end-to-end harness. Timings in the harness are from the fake model.

## What is fake

`SHIPGATE_LLM` defaults to `fake`. Logs, `/healthz`, and the console say **fake-LLM**. That provider is a deterministic local function. It is not Gemini, not Gemini Live, and not a stand-in that we describe as live.

`google-genai` is an optional extra. `generate_content` uses the verified name `gemini-3.8-flash` and is not a Live session: `live_gemini` stays false. Paid calls stay off unless `SHIPGATE_LLM=gemini` and `SHIPGATE_ALLOW_PAID_CALLS=1`. This build sets neither, and it does not call a paid endpoint. If Gemini is selected without paid calls, the gate fail-closes and labels the result `gemini-disabled`.

`google-adk` is an optional extra. When that package imports, ship and widen are registered as blocking tools. The local tools still run. No model client is constructed. The extra is not installed in the default `uv sync`.

The phone has a scripted-audio path for tests and a device-relay path for an EAS dev build. The relay is the backend. The app does not hold a Google credential. No microphone was captured here, and no Live socket was opened. A temporary shield loads only when someone says load it with that shield's hash. Gemini Enterprise registration is described as Gemini Enterprise-ready, not integrated, until a person sends it. `docs/production.md` inside `ship-gate/` lists what is wired and what Akash still has to switch on.

## What is live and what is local

| Piece | State |
| --- | --- |
| CI | Local pipeline (`ship-gate/scripts/ci_pipeline.py`, `ship-gate/scripts/run_ci_locally.py`). Not GitHub Actions. `.github/workflows/shipgate-gate.yml` is waiting on a GitHub repo and has not been run. The job does not boot a runner-local API and does not require an immediate allow before the wait. A later Actions run also needs `SHIPGATE_API_URL` and `SHIPGATE_CI_HMAC_SECRET` set on that repo. Neither is set. The file has still not been run. |
| Live | Wired, off. No Live session has been opened. |
| Governance | Local JSONL chain and an export in Cloud Audit Logs field shape. The one Google product slot is empty. |
| Economics | Modelled from the 26 Nov 2026 price sheet. Volumes are ASSUMPTION. Not a bill. |

## What is not deployed

No GCP project, no Cloud Run service, no GitHub repository, no live GitHub Actions run, no npm publish. `.github/workflows/shipgate-gate.yml` calls `ship-gate/scripts/ci_pipeline.py` without booting an API, and it has not been run on GitHub Actions. The job does not boot a runner-local API and does not require an immediate allow before the wait. A later Actions run also needs `SHIPGATE_API_URL` and `SHIPGATE_CI_HMAC_SECRET` set on that repo. Neither is set. The file has still not been run. The files under `ship-gate/demo-service/.github/` are the same kind of unrun shape. `ship-gate/scripts/run_ci_locally.py` and `ship-gate/scripts/ci_pipeline.py` are what actually run, locally.

Live GitHub Actions, live Gemini, and Cloud Run stay blocked on Akash: GCP credits, and an explicit okay to create the GitHub repository.

## Safety choices that are already in force

- Silence holds a pending gate and rolls back a rollout that is already moving.
- A spoken go, allow once, or widen is bound to the artefact SHA-256. The release tool hashes the bytes again. A one-bit change is rejected.
- Tarball inspection stays in memory. Caps: 5 MB compressed, 20 MB decompressed, 1 MB per file, 300 members. Paths with `..`, absolute paths, and links are refused. Package code is not executed.
- URL dependencies are classified and not fetched. There is no DNS lookup.
- Outside tests, dependency advisory lookup uses OSV.dev `querybatch` (GHSA aliases included). A failed lookup does not release. Tests pin `SHIPGATE_ADVISORY_MODE=fixture`.
- Unknown provider, unknown utterance, unreachable API, or failed resolution does not release.
- CVE-2026-114938 is recorded as High, CVSS 8.1, from NVD, OpenJDK, and CERT-EU. It was not in OSV.dev as of 19 Nov 2026. The demo image is `eclipse-temurin:21.0.9_10-jdk`, which Docker Hub listed on 29 Nov 2026. The image was not pulled. Severity stays High.
- The runtime Java shield (step 29) is not in this build.

## Run it

```bash
cd ship-gate/backend
uv sync
uv run pytest
uv run uvicorn shipgate.main:app --host 127.0.0.1 --port 8741
```

In another shell:

```bash
cd ship-gate/packages/web-console
npm install
npm run dev
```

The console is a local Vite app. It is not deployed. It proxies `/api` to the API port above, so start the API on 8741.

```bash
cd ship-gate/packages/mobile-expo
npm run typecheck
```

```bash
cd ship-gate
python3 scripts/run_e2e.py
python3 scripts/run_latency_bench.py
python3 scripts/run_ci_locally.py --boot
```

Put the shim directory first on `PATH` (`ship-gate/packages/install-guard/bin`) or set `SHIPGATE_REAL_NPM` to the real npm binary. `SHIPGATE_API_URL` defaults to the local API on port 8741.

## Layout

```
ship-gate/backend/          FastAPI gate
ship-gate/packages/install-guard/
ship-gate/packages/web-console/
ship-gate/packages/mobile-expo/
ship-gate/demo-service/     payments demo, CODEOWNERS, mock JDK image
ship-gate/scripts/          local CI, latency bench, replays, e2e harness
ship-gate/docs/             handoff notes and unit economics
```
