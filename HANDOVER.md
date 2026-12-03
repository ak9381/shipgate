# Ship Gate handover

Written 2 Dec 2026 (Asia/Calcutta) so the owner can carry on with no other context. Everything here was read from the code, the tests and a local run on that day. Where something is unknown it says so.

Start here, then read `SETUP.md` (run and deploy) and `docs/handover/ALL.md` (the eight design docs in one file).

## What Ship Gate is

Ship Gate is a voice gate for installs and releases. You say "ship demo-payments". It runs a checklist, holds the change, and pages a phone that speaks why. You say why you need it. A reviewer agent checks that answer. Only then does a spoken "go" count, and that go is bound to the build digest. Pause, stop, silence or a changed hash all keep it held or roll it back. Every step lands in a hash-chained audit log. Nothing auto-passes.

Event: Build with Google Gemini (Hack2skill), problem statement 04, Real-World Voice AI. Team Ship Gate, solo. **Prototype and a 1 to 2 minute demo video are due Sun 6 Dec 2026, 11:59 PM IST.** See `HACKATHON-RULES.md`.

## Current state (3 Dec 2026, 00:10 IST)

- Public repo: `ak9381/shipgate` on GitHub, branch `main`. No licence file, on purpose (see open decisions).
- Last commit: `a00bd7f` ("Package eval harness (51 real npm cases), sharper detection, CI path, console fixes").
- Tests: **435 passed** (`cd ship-gate/backend && uv run pytest`, about 15 seconds), run on 3 Dec.
- Deployed on Cloud Run: service `ship-gate`, project `ship-gate`, region `us-central1`, unauthenticated. URL: https://ship-gate-387831123481.us-central1.run.app. One URL serves the API, the console at `/` and the phone page at `/phone`. Health is `/api/v1/health`.
- The running revision was built from `b4dc7e8`, so it is behind `main`. On 3 Dec `/api/v1/eval/latest` answered 404 there. Redeploy `main` to serve the eval scorecard.
- The service runs `SHIPGATE_LLM=gemini` with the Gemini reviewer and the Live relay flag on. Health on 3 Dec: `llm: gemini`, `reviewer_label: gemini-reviewer`, `live_enabled: true`, `live_sessions_started: 0`.

Verified on Cloud Run:

- Gemini text investigation: `ship demo-payments` on live `esbuild@0.28.2` returned a Gemini report from `gemini-3.8-flash`, Vertex location `global` (3 Dec). The gate held, as policy requires.
- Cloud Logging audit sink: hash-chained entries written to log `shipgate-audit` (3 Dec).
- Live npm registry and OSV.dev lookups (2 Dec).
- Package eval: 51 of 51 on real npm packages. Live run on 2 Dec (`ship-gate/eval/results/2026-12-02-live.md`); the tests replay the recordings offline.

Not yet done:

- A real Gemini Live voice session with a person. The relay and seven tools (widen and rollback added 3 Dec 2026) are built and tested with a fake session only.
- A GitHub Actions run against the live service. `.github/workflows/ship-gate-release.yml` has never run. It needs the repo variable `SHIPGATE_API_URL` and the secret `SHIPGATE_CI_HMAC_SECRET`.
- Measured latency per voice turn and measured cost per decision. The cost model in `ship-gate/docs/unit-economics.md` is labelled ASSUMPTION.
- The demo video.

The sections below were written on 2 Dec at commit `de46ddf` and have not been revised. These points in them are out of date: the stubbed table rows for Model, Reviewer, Governance, Phone voice and Gemini Live relay; known bugs 2, 9 and 11; the "Real Gemini switch" open decision; and the test count of 122. Bugs 3 (state in memory), 4 (silence timer on Cloud Run) and 5 (no auth on the API) still apply to the deployed service. The phone is now the web page at `/phone`, not the Expo app.

## What works (real code, tested)

- FastAPI gate, 36 HTTP routes plus 3 websockets (`docs/handover/06-api-and-data-contracts.md`).
- Voice flow: `ship <service>` runs the checklist on the `demo-payments` fixture, holds it, opens a voice session with a spoken why.
- Reviewer step: a go, allow once, allow or load-it is refused until the reviewer passes the spoken reason. Two failed answers escalate to a second code owner.
- Confirm bound to the build digest: the ship tool re-hashes the bytes. A flipped bit is rejected. Verified again in a local run on 2 Dec.
- Pause, stop, rolled back and closed sessions all refuse the ship call (the old "ship after Pause or Stop" hole is fixed and tested).
- Silence takes the safe route: a pending gate stays held, a moving rollout rolls back.
- Hash-chained audit log with a verify script, an export in Cloud Audit Logs field shape, and a per-gate compliance report.
- Install gate: `npm` and `npx` shims that resolve with `--dry-run --ignore-scripts`, ask the gate, and install only on an exact allow.
- 28 pre-install check ids (1 to 17 and e1 to e11): published age, install scripts, typosquat, maintainer change, registry source, secrets in diff, lockfile drift, workflow pins, and more. Some apply only to installs, merges or releases.
- Console: watch-only plus Ask the phone, Stop and Pause. Phone: Expo screen with relay, listen and a test harness.

## What is stubbed or empty (be honest about these in the demo)

| Piece | State today |
| --- | --- |
| Model | `SHIPGATE_LLM=fake` by default. The fake is a deterministic function. It is not Gemini. Every health reply, log and pill says `fake-LLM`. |
| Reviewer | The default reviewer is a deterministic fake, labelled "fake-reviewer. Not Gemini." `SHIPGATE_REVIEWER=gemini` has a Vertex path but it has not been run. |
| Latency panel | Reads the audit log. With no completed run it shows **n = 0**. A scripted local run gives n = 1 and a median of about 10 ms. That is the machinery, not human voice latency. Device marks from a real phone: none. |
| Cost meter | Counts tokens and pushes, but `ship-gate/config/prices.json` has **no prices** (all null), so cost per decision stays blank. `docs/unit-economics.md` has modelled prices with assumed volumes, copied from a 26 Nov 2026 price sheet. Re-check them before you quote them. |
| Governance | `/api/v1/audit/export` and `/api/v1/gates/{id}/audit-export` use fake ids and say `Gemini Enterprise-ready`, `integrated: false`. Nothing is written to Cloud Logging. No Gemini Enterprise call has ever been made. |
| Cloud Deploy, Binary Authorization, push | Behind flags (`SHIPGATE_CLOUD_DEPLOY`, `SHIPGATE_BINAUTHZ`, `SHIPGATE_PUSH`). The "live" branches only return `live-not-called`, or raise. No Google API is called. The default is a fake client. |
| `SHIPGATE_PIPELINE=live` | `services.pipeline_state` raises. Only the fixture works. |
| Workflows | `.github/workflows/*.yml` have never run. They need `SHIPGATE_API_URL` (a repo variable) and `SHIPGATE_CI_HMAC_SECRET` (a repo secret). Neither is set. |
| Phone voice | The phone app uses browser `SpeechRecognition` and `speechSynthesis`. React Native on Android has neither, so **on a real Android build the phone cannot listen or speak yet.** Chrome has them, so the Expo web target should work once `react-dom` and `react-native-web` are added (they are not in `package.json`; untested). No microphone has been captured on a device. See risk 1 in `docs/handover/08-build-plan-and-runbook.md`. |
| Gemini Live relay | `/ws/live/{id}` is wired and off. It only reads one message and closes. No Live session has ever been opened. |
| Identity | `SHIPGATE_IDENTITY=off` by default. IAP is header-shape only. Voice is not identity. |

## Known bugs and gaps

1. **Cloud Run reserves `/healthz` on `run.app` URLs.** Use `/api/v1/health`.
2. **`de46ddf` is not deployed.** The live revision `ship-gate-00001-7rp` is on `adee225`, so `/api/v1/health` returns 404 there today. Redeploy to fix it (command in SETUP.md).
3. **State is in memory.** Gates, sessions and the audit chain live in the process. Cloud Run with max 2 instances can send one request to an instance that never saw the gate (404), and a cold start loses everything. For the demo, deploy with `--max-instances=1`. The audit file lives on the container disk and is lost on restart.
4. **Silence timer on Cloud Run.** The 8 second silence watcher is a background thread. Cloud Run throttles CPU between requests by default, so the timer may fire late. Not tested on Cloud Run. Use the explicit `POST /api/v1/voice/{id}/silence` in the demo, or deploy with CPU always allocated (it costs more).
5. **The API has no auth.** CORS is `*`. `--allow-unauthenticated` means anyone with the URL can open gates, stop or pause them, and speak to a session. Only the CI webhook is HMAC-protected, and only when `SHIPGATE_CI_HMAC_SECRET` is set. Fine for a throwaway demo URL. Not fine as a product.
6. **Real Gemini errors are not handled.** `engine._finish` only catches `PaidCallsDisabled`. A timeout, a 403 or a quota error from `generate_content` bubbles up as HTTP 500 on `/api/v1/talk`. Nothing releases, but the demo would show an error. The Gemini reviewer (`reviewer._dial_vertex_review`) has the same gap and no timeout.
7. **The Gemini reviewer is blind to the call cap and cost meter.** `SHIPGATE_MAX_CALLS` and `SHIPGATE_MAX_TOKENS` only cover `llm.call_gemini`. The reviewer builds its own client. Fix that before switching it on under a spend cap.
8. **The fake reviewer wants literal rule ids.** For a risky gate it only passes when the spoken reason contains every risky rule id (for `demo-payments`: `preinstall-1`, `-2`, `-3`, `-4`, `-14`, `-17`, `-9`), the package name, and the word "risk". That is how the tests pass it. A person talking naturally will not. The real Gemini reviewer is meant to replace this, and its prompt is three lines.
9. **Gemini model id is unconfirmed on Vertex.** Code defaults to `gemini-3.8-flash` (`SHIPGATE_GEMINI_MODEL`). I could not confirm that id is served in the project's region. Check before the switch.
10. **The release gate uses a fixed clock.** `services.begin_release` evaluates the fixture at `2026-12-01`. If you change the fixture's publish date, remember the 72 hour rule is measured from that fixed date.
11. **Doc drift.** `README.md` and parts of `ship-gate/docs/` still say "not deployed" and "no GCP project". They are older than the Cloud Run deploy. The unit economics file and `docs/go-live.md` are otherwise accurate to the code.
12. **`scripts/run_e2e.py` passes 29 of 31 checks** (run on 2 Dec). The two failures are "pause after go still fails closed" and "allow without a spoken go keeps waiting". On a rerun the pipeline ended with `fail closed: timed out waiting for the phone` instead of `fail closed: paused`. Nothing was released, so it still fails closed. The text or timing the harness expects looks stale. Not diagnosed. The pytest suite covers the same behaviour (`test_pause_then_ship_is_refused`, `test_stop_then_ship_is_refused`) and passes.
13. `deploy/cloud-run.sh`, `deploy/agent-engine.sh` and `deploy/register-gemini-enterprise.sh` never deploy. They exit 2 even with `--confirm`. Use the `gcloud run deploy` command in SETUP.md.
14. **Only some sentences reach the reviewer.** `engine.parse_intent` treats a sentence as a reason only if it starts with "i need", "because" or "reason ", or contains "just needed". Anything else is `unknown` and just holds, and a sentence starting with "go " is a go. Real speech will often miss this. See `docs/handover/03-ai-agent-instructions.md`, 3.7.
15. **`scripted_intent` in an utterance overrides the text parser** for any caller. The reviewer pass and hash checks still apply, but it is another reason the API must not be public in production.

## Open decisions (owner decides)

- **Real Gemini switch.** Spend only from the hackathon credit and stay inside the owner's Rs 2,000 credit-only cap. Needs: Vertex enabled, a Cloud Run service account with Vertex access, `SHIPGATE_LLM=gemini`, `SHIPGATE_ALLOW_PAID_CALLS=1`, `SHIPGATE_GCP_PROJECT`, `SHIPGATE_GCP_REGION`. Fix bugs 6 and 7 first.
- **Gemini Enterprise trial.** Start only after the owner has read the trial terms. `ship-gate/docs/unit-economics.md` notes a 30-day trial and that Standard or Plus is needed to register a custom ADK agent. That came from the vendor FAQ and has not been re-checked. Licensing is marked "to confirm" in code.
- **Licence.** None for now. The hackathon rules require no specific licence. The organiser gets a 6-month right of first refusal on submitted materials and a perpetual non-exclusive promo licence. Re-read `HACKATHON-RULES.md` before any sale, transfer or exclusive deal.
- **Android build.** An EAS preview APK (`npx eas-cli build --profile preview --platform android`) needs an Expo login. Android only for now. The voice gap above matters more than the APK.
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
- Last good code commit: `de46ddf`, 122 tests passing.
- Rules: no force-push, no amend, no rebase, no squash. History is public. Add commits.

## What to do next

Open `docs/handover/08-build-plan-and-runbook.md`. The order is: unblock the voice path on the phone, switch on real Gemini safely, record a measured run, then polish. The deadline is four days away.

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
