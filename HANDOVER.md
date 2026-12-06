# Ship Gate handover

Written 2 Dec 2026 (Asia/Calcutta) so the owner can carry on with no other context. Last updated 6 Dec 2026. Everything here was read from the code, the tests, the live health endpoint and the public Chai Shop runs. Where something is unknown it says so.

Start here, then read `SETUP.md` (run and deploy) and `docs/handover/ALL.md` (the eight design docs in one file).

## What Ship Gate is

Ship Gate is a voice gate for installs and releases. You say "ship demo-payments". It runs a checklist, holds the change, and pages a phone that speaks why. You say why you need it. A reviewer agent checks that answer. Only then does a spoken "go" count, and that go is bound to the build digest. Pause, stop, silence or a changed hash all keep it held or roll it back. Every step lands in a hash-chained audit log. No release or install from CI auto-passes. One fixture-only config push can enter the 10 percent ring with no call, and is audited (README, Limits).

Event: Build with Google Gemini (Hack2skill), problem statement 04, Real-World Voice AI. Team Ship Gate, solo. **Prototype and a 1 to 2 minute demo video are due Sun 6 Dec 2026, 11:59 PM IST.** See `HACKATHON-RULES.md`.

## Current state (4 Dec 2026, 23:30 IST, with 6 Dec updates)

- Public repo: `ak9381/shipgate` on GitHub, branch `main`. No licence file, on purpose: all rights reserved (see open decisions).
- Last code commit: see `git log -1` on main (4 Dec night: pairing, CODEOWNERS on the live path, Firestore state, UI copy pass, independent review fixes).
- Tests: the backend test suite (`cd ship-gate/backend && uv run pytest`, offline, stub model). Run it for the current count.
- Deployed on Cloud Run: service `ship-gate`, project `ship-gate`, region `us-central1`, unauthenticated at the edge. Live flags: `SHIPGATE_DEVICE_AUTH=1` (key in Secret Manager `shipgate-device-key`; the owner phone is paired as `ak9381`), `SHIPGATE_STATE=firestore`, max instances 1. URL: https://ship-gate-387831123481.us-central1.run.app. One URL serves the API, the console at `/` and the phone page at `/phone`. Health is `/api/v1/health`.
- The service runs `SHIPGATE_LLM=gemini` with the Gemini reviewer and the Live relay on. Health on 4 Dec: `llm: gemini`, `reviewer_label: gemini-reviewer`, `live_enabled: true`, `live_model: gemini-3.8-live`, `advisory_mode: live`, `registry_live: true`.
- On 4 Dec at 16:10 IST the running revision answered 404 on `GET /api/v1/gates/{id}/summary`, so it was behind `main` (that route came in `67f63d9`). Redeploy `main` to serve the call summary.
- The live demo product is Chai Shop, public repo `ak9381/chai-shop`, deployed to Cloud Run. Its workflow `.github/workflows/release.yml` has one Ship Gate step (the action pinned at `c4d22e2`), a Linux sandbox on the runner, a real 10 percent canary, a follow job that widens by voice, and a checkout probe that sends signed health reports. Public runs on 4 Dec: https://github.com/ak9381/chai-shop/actions.

How approving works now:

- After the Gemini reviewer passes the spoken reason, approving is "Go". The go binds server-side to the artefact's SHA-256. `SHIPGATE_SPOKEN_BUILD=1` is a stricter mode that also asks for the first build characters.
- A gate opened by the signed CI webhook is shipped by the pipeline, not by the phone. The pipeline re-hashes the bytes it is about to deploy and sends the digest in `X-Shipgate-Artefact-Sha256`. A different digest gets HTTP 409 and the gate is rejected.
- Final states are sticky: blocked, rejected, stopped, paused and rolled back do not reopen. A new release needs a new gate.
- A canary error spike makes Ship Gate call the phone through Gemini Live. "Roll it back" or silence rolls back.
- The phone and the console show the live transcript and a decision summary built from the audit trail (no model call).
- Gemini investigator and reviewer: `gemini-3.8-flash` on Vertex AI, temperature 0. Gemini Live: `gemini-3.8-live` on Vertex AI.

Verified:

- Spoken Gemini Live sessions on Cloud Run (4 Dec). Some rehearsal turns used a laptop's synthetic voice as the approver. Health showed `live_sessions_started: 2` since the last restart.
- GitHub Actions runs against the live service, from Chai Shop (4 Dec, public).
- Gemini text investigation and reviewer on Vertex AI. Health showed `last_real_gemini_text_call_at` on 4 Dec.
- Cloud Logging audit sink: hash-chained entries written to log `shipgate-audit` (3 Dec).
- Live npm registry and OSV.dev lookups (2 Dec and 4 Dec health).
- Package eval: 51 of 51 on real npm packages. Live run on 2 Dec (`ship-gate/eval/results/2026-12-02-live.md`); the tests replay the recordings offline.
- Recorded latency and cost numbers are saved in `ship-gate/evidence/snapshot-2026-12-06.json` (re-check with `scripts/verify_snapshot.py`).
- Demo video: https://youtu.be/DkFJewOEcpc (linked in the README).

Not yet done, or not checked from the repo:

- Google Cloud Audit Logs (Data Access) for Vertex AI are switched on in the project, per the owner. Nothing in this repo shows it. Take the Logs Explorer screenshot before quoting it.

Limits that still hold: one instance only (Firestore keeps state across restarts, but two instances would overwrite each other), no push notification (the page or app must be open), Gemini Enterprise registration is a request shape only, `google-adk` is optional and not installed in the image, NVD is reached only through OSV. Phone pairing (signed tokens, CODEOWNERS on the live path) is on in the deployed service.

The sections below were first written on 2 Dec at commit `de46ddf`. On 4 Dec the stubbed table and known bugs 2, 9 and 11 were corrected. Known bugs 6, 7, 8, 10, 12, 14 and 15 were not rechecked against today's code: read the code before you rely on them. Bug 3 (state in memory) is fixed live by Firestore state. Bug 5 is narrowed: voice decisions on CI, install and Cloud Deploy gates need a paired phone, but anyone with the URL can still open a demo gate, answer it over HTTP (audited as `voice.unpaired_demo`), and stop or pause any gate. The phone is the web page at `/phone`, with an Android shell around it.

## What works (real code, tested)

- FastAPI gate with HTTP routes and websockets (`docs/handover/06-api-and-data-contracts.md` is older; `/openapi.json` on the service is current).
- Voice flow: `ship <service>` runs the checklist on the `demo-payments` fixture, holds it, opens a voice session with a spoken why.
- Reviewer step: a go, allow once, allow or load-it is refused until the reviewer passes the spoken reason. Two failed answers escalate to a second code owner.
- Confirm bound to the build digest: the ship tool re-hashes the bytes. A flipped bit is rejected. Verified again in a local run on 2 Dec.
- Pause, stop, rolled back and closed sessions all refuse the ship call (the old "ship after Pause or Stop" hole is fixed and tested).
- Silence takes the safe route: a pending gate stays held, a moving rollout rolls back.
- Hash-chained audit log with a verify script, an export in Cloud Audit Logs field shape, and a per-gate compliance report.
- Install gate: `npm` and `npx` shims that resolve with `--dry-run --ignore-scripts`, ask the gate, and install only on an exact allow.
- 28 pre-install check ids (1 to 17 and e1 to e11): published age, install scripts, typosquat, maintainer change, registry source, secrets in diff, lockfile drift, workflow pins, and more. Some apply only to installs, merges or releases.
- Console: a live workflow canvas, the live transcript and decision summary, Stop and Pause. Phone: the web page at `/phone`, plus an Android shell.

## What is stubbed or empty (be honest about these in the demo)

| Piece | State today |
| --- | --- |
| Model | `SHIPGATE_LLM=fake` by default, locally. The fake is a deterministic function. It is not Gemini, and it is labelled `fake-LLM`. The Cloud Run service runs `gemini-3.8-flash` on Vertex AI. |
| Reviewer | The local default reviewer is a deterministic fake, labelled "fake-reviewer. Not Gemini." The Cloud Run service runs the Gemini reviewer (`reviewer_label: gemini-reviewer`). |
| Latency panel | Reads the audit log, in two groups: Gemini's reply, and turns that wait for a check. It is in memory, so it shows **n = 0** after a restart. The recorded numbers are frozen in `ship-gate/evidence/`. |
| Cost meter | Counts tokens per decision. `ship-gate/config/prices.json` holds list prices read on 2 Dec 2026, with the source inside. `/api/v1/cost` is in memory and empties on a restart. The team volumes in `docs/unit-economics.md` are ASSUMPTION. Re-check prices before you quote them. |
| Governance | The hash chain is written to Cloud Logging, log `shipgate-audit`. `/api/v1/governance/enterprise` says `Gemini Enterprise-ready`, `integrated: false`. No Gemini Enterprise call has ever been made. |
| Cloud Deploy, Binary Authorization, push | Behind flags (`SHIPGATE_CLOUD_DEPLOY`, `SHIPGATE_BINAUTHZ`, `SHIPGATE_PUSH`). The "live" branches only return `live-not-called`, or raise. No Google API is called. The default is a fake client. |
| `SHIPGATE_PIPELINE=live` | `services.pipeline_state` raises. Only the fixture works. |
| Workflows | The live pipeline is in `ak9381/chai-shop` and has run. The workflows in this repo's `.github/workflows/` are older examples and are not the live path. |
| Phone voice | The phone is the web page at `/phone`, in Chrome or inside the Android shell (`ship-gate/packages/mobile-expo`, a test build). With Live on it streams audio to Gemini Live. When a cap is hit it falls back to browser speech, labelled as not Gemini. No push notification: the page or app must be open. |
| Gemini Live relay | `/ws/live/{id}` is on in the Cloud Run service (`gemini-3.8-live`). Seven tools, no ship tool. Off locally unless `SHIPGATE_LIVE=gemini` and `SHIPGATE_ALLOW_PAID_CALLS=1` (independent of `SHIPGATE_LLM`). |
| Identity | `SHIPGATE_IDENTITY=off` by default. IAP is header-shape only. Voice is not identity. |

## Known bugs and gaps

1. **Cloud Run reserves `/healthz` on `run.app` URLs.** Use `/api/v1/health`.
2. **The live revision can lag `main`.** On 4 Dec it did not yet serve `/api/v1/gates/{id}/summary`. Redeploy to fix it (command in SETUP.md). A redeploy clears gates.
3. **State is in memory.** Gates, sessions and the audit chain live in the process. Cloud Run with max 2 instances can send one request to an instance that never saw the gate (404), and a cold start loses everything. For the demo, deploy with `--max-instances=1`. The audit file lives on the container disk and is lost on restart.
4. **Silence timer on Cloud Run.** The 8 second silence watcher is a background thread. Cloud Run throttles CPU between requests by default, so the timer may fire late. Not tested on Cloud Run. Use the explicit `POST /api/v1/voice/{id}/silence` in the demo, or deploy with CPU always allocated (it costs more).
5. **The API has no auth.** CORS is `*`. `--allow-unauthenticated` means anyone with the URL can open gates, stop or pause them, and speak to a session. Only the CI webhook is HMAC-protected, and only when `SHIPGATE_CI_HMAC_SECRET` is set. Fine for a throwaway demo URL. Not fine as a product. Narrowed since: see the note above the "What works" section. Sandbox reports, health reports, fleet reports and the setup ping are signed like the webhook.
6. **Real Gemini errors are not handled.** `engine._finish` only catches `PaidCallsDisabled`. A timeout, a 403 or a quota error from `generate_content` bubbles up as HTTP 500 on `/api/v1/talk`. Nothing releases, but the demo would show an error. The Gemini reviewer (`reviewer._dial_vertex_review`) has the same gap and no timeout.
7. **The Gemini reviewer is blind to the call cap and cost meter.** `SHIPGATE_MAX_CALLS` and `SHIPGATE_MAX_TOKENS` only cover `llm.call_gemini`. The reviewer builds its own client. Fix that before switching it on under a spend cap.
8. **The fake reviewer wants literal rule ids.** For a risky gate it only passes when the spoken reason contains every risky rule id (for `demo-payments`: `preinstall-1`, `-2`, `-3`, `-4`, `-14`, `-17`, `-9`), the package name, and the word "risk". That is how the tests pass it. A person talking naturally will not. The real Gemini reviewer is meant to replace this, and its prompt is three lines.
9. **Model ids.** `gemini-3.8-flash` (text) and `gemini-3.8-live` (voice) are served on Vertex AI for this project. Health showed both in use on 4 Dec.
10. **The release gate uses a fixed clock.** `services.begin_release` evaluates the fixture at `2026-12-01`. If you change the fixture's publish date, remember the 72 hour rule is measured from that fixed date.
11. **Doc drift.** `README.md`, this file and `ship-gate/README.md` were corrected on 4 Dec. `ship-gate/docs/` (`production.md`, `go-live.md`, `demo-script.md`, `gcp-fit.md`) and `docs/handover/` are older and may still say "not deployed". The top README wins.
12. **`scripts/run_e2e.py` passes 29 of 31 checks** (run on 2 Dec). The two failures are "pause after go still fails closed" and "allow without a spoken go keeps waiting". On a rerun the pipeline ended with `fail closed: timed out waiting for the phone` instead of `fail closed: paused`. Nothing was released, so it still fails closed. The text or timing the harness expects looks stale. Not diagnosed. The pytest suite covers the same behaviour (`test_pause_then_ship_is_refused`, `test_stop_then_ship_is_refused`) and passes.
13. `deploy/cloud-run.sh`, `deploy/agent-engine.sh` and `deploy/register-gemini-enterprise.sh` never deploy. They exit 2 even with `--confirm`. Use the `gcloud run deploy` command in SETUP.md.
14. **Only some sentences reach the reviewer.** `engine.parse_intent` treats a sentence as a reason only if it starts with "i need", "because" or "reason ", or contains "just needed". Anything else is `unknown` and just holds, and a sentence starting with "go " is a go. Real speech will often miss this. See `docs/handover/03-ai-agent-instructions.md`, 3.7.
15. **`scripted_intent` in an utterance overrides the text parser** for any caller. The reviewer pass and hash checks still apply, but it is another reason the API must not be public in production.

## Open decisions (owner decides)

- **Real Gemini switch.** Done: the Cloud Run service runs Gemini text and Gemini Live on Vertex AI. Spend only from the hackathon credit and stay inside the owner's cap. Daily caps on paid calls and Live seconds are in `/api/v1/health`; they live in process memory, so a restart resets them.
- **Gemini Enterprise trial.** Start only after the owner has read the trial terms. `ship-gate/docs/unit-economics.md` notes a 30-day trial and that Standard or Plus is needed to register a custom ADK agent. That came from the vendor FAQ and has not been re-checked. Licensing is marked "to confirm" in code.
- **Licence.** None for now. The hackathon rules require no specific licence. The organiser gets a 6-month right of first refusal on submitted materials and a perpetual non-exclusive promo licence. Re-read `HACKATHON-RULES.md` before any sale, transfer or exclusive deal.
- **Android build.** The Android app is a native shell around the phone page, built and tested on a device (`ship-gate/packages/mobile-expo`). It is a test build, not a store release. Android only for now.
- **Passkey co-sign.** A passkey co-sign step on the owner's Google account is on hold. It needs the owner. Nothing in the repo depends on it.

## Secrets: names only, never values

| Name | Where it belongs |
| --- | --- |
| `GEMINI_API_KEY` | Only if you use the developer API instead of Vertex. Prefer Vertex with Application Default Credentials. Secret Manager, never git. |
| `SHIPGATE_CI_HMAC_SECRET` | Cloud Run env (from Secret Manager) and the GitHub repo secret of the same name. |
| GCP credentials | Application Default Credentials on your machine, or the Cloud Run service account. No key files in the repo. |
| Billing account id | Needed once for the budget alert. Never commit it. |
| Hackathon credit code | Redeemed already. Never write it in a file, commit or chat. |
| Expo login | Interactive, for EAS builds only. |

`gitleaks detect --source .` was clean on 2 Dec before this pack was committed.

## Branches and the last good commit

- Branch: `main` only. No other branches.
- Last good code commit: the head of main. Run the backend test suite to confirm it passes.
- Rules: no force-push, no amend, no rebase, no squash. History is public. Add commits.

## What to do next

Submitted on 6 Dec 2026. Next: keep the repo and the live prototype accurate. `docs/handover/08-build-plan-and-runbook.md` has the older build order.

## The handover docs

| File | What it is |
| --- | --- |
| `docs/handover/01-product-requirements.md` | Product, features with acceptance criteria, the one wow moment, out of scope |
| `docs/handover/02-architecture-and-data.md` | Two-page architecture, state machine, data |
| `docs/handover/03-ai-agent-instructions.md` | The real prompts, reviewer rules, policy ceiling, intents |
| `docs/handover/04-design-system.md` | Console and phone design as built, plus gaps |
| `docs/handover/05-user-flows-and-demo-script.md` | Flows A to G, fallbacks, 5-minute script, pitch lines |
| `docs/handover/06-api-and-data-contracts.md` | Routes, models, errors, audit shape |
| `docs/handover/07-ai-evaluation-and-safety.md` | What is tested, what is not, an eval plan |
| `docs/handover/08-build-plan-and-runbook.md` | What is left in order, runbook, demo script, pitch lines, 3 risks |
| `docs/handover/ALL.md` | All eight in one file |
