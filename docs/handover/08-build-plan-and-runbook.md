# 8. Build plan and runbook

> Design record as of 2 Dec 2026 (commit `de46ddf`). The code has moved on: a much larger test suite, pairing, Gemini Live, the Setup page. Where this disagrees with the top-level `README.md`, the README is right.

Today is Wed 2 Dec 2026. The prototype and the 1 to 2 minute video are due Sun 6 Dec 2026, 11:59 PM IST (the time of day is an assumption, check the dashboard). That is about four days. Time estimates below are my guesses, not measured.

Rule of order: the demo flow first, polish last. Each step ends with a check you can run. Do not start a step until the one above passes, except where marked parallel.

## What is left, in order

### Stage 1. Make the demo flow real (Wed 2 to Thu 3 Dec)

1. **Pick a demo that cannot be derailed (about 1 hour).** Decide that the demo shows Flow A and Flow B (doc 5). Run the backend locally and the console at `127.0.0.1:8742`. Check: you can run the 8 steps with the `curl` or console path in `SETUP.md` section 6 and see `rolling_out`, then the 409 after a bit flip.
2. **Fix reason recognition (about 1 to 2 hours).** Today only text starting with "i need", "because" or "reason " reaches the reviewer, and the fake reviewer needs seven literal rule ids (`HANDOVER.md` bugs). Change so that any answer while a reviewer question is open is a reason, and make the fake reviewer accept the rule's plain-language name as well as its id. Add pytest cases first (test first). Check: a natural sentence that names the package and accepts the risk passes in a test; the existing 122 still pass.
3. **Make the phone talk on Android (about half a day, the biggest unknown).** `SpeechRecognition` and `speechSynthesis` do not exist in React Native on Android. Two routes:
   - **Route A (safest, proposal):** serve a single static "phone page" from the FastAPI app that uses Chrome's `webkitSpeechRecognition` and `speechSynthesis`, and open it in Chrome on the Android phone. No APK. Check: on the real phone, say "because ..." and see the gate advance.
   - **Route B:** a native speech module in the Expo app with an EAS dev build (needs an Expo login and an EAS build). I have not checked which package supports the current Expo SDK. Do not choose one without reading its docs.
   Pick A first. Do B only if there is time left after Stage 2.
4. **Redeploy the current commit and pin one instance (about 30 minutes).** Cloud Run runs `adee225`, one commit behind. Redeploy with `--max-instances=1` and `SHIPGATE_ALLOW_FIXTURE_MUTATION=1` only for the recording window. Check: `GET <SERVICE_URL>/api/v1/health` returns `ok: true` and a `POST /api/v1/talk` opens a gate. Use `/api/v1/health`, not `/healthz`.
5. **Wire the console to the deployed service (about 1 hour).** The proxy is fixed to localhost. Either serve the built console from FastAPI (`StaticFiles`) or make the proxy target an env var. Check: the console on the deployed URL (or local console to the deployed API) shows the same gate you opened.

### Stage 2. Make Gemini do visible work (Thu 3 to Fri 4 Dec)

6. **Harden the Gemini paths first (about 2 hours).** Wrap `call_gemini` and the reviewer in `try/except` that returns a held gate and a visible "model failed" reason. Set a request timeout. Count reviewer calls and tokens in `reserve_call` and `record_usage`. Fence the spoken reason. Use the v2 prompt in doc 3, 3.5. Check: tests that inject a failing client show a held gate, not a 500.
7. **Run Gemini once, locally, with the cap on (about 1 hour).** Set `SHIPGATE_LLM=gemini`, `SHIPGATE_ALLOW_PAID_CALLS=1`, the project and region, keep `SHIPGATE_MAX_CALLS` small. Confirm the model id is real on Vertex (the default `gemini-3.8-flash` is unconfirmed). Check: `GET /api/v1/health` pill reads live, `live_gemini` becomes true only after you change the code to set it from a successful call (it is hard-coded false in `healthz`), and the audit shows tokens. Stay inside the Rs 2,000 credit cap. Check spend in the console.
8. **Reviewer eval (about 2 hours).** Run doc 7, 7.4 A. Keep the Gemini reviewer only if it meets the bar. Otherwise ship the fake one and say so.
9. **Prices and cost meter (about 30 minutes).** Fill `config/prices.json` from the three official pages, with the date. Check: `/api/v1/cost` shows a number.
10. **Measure latency (about 1 hour).** Ten real runs through the phone. Check: `/api/v1/latency/decisions` shows n = 10 with median and p95. Quote only what it prints.

### Stage 3. Close gaps judges will ask about (Fri 4 to Sat 5 Dec)

11. **Real audit sink (about 2 hours, optional).** Write the audit export to Cloud Logging instead of fake ids, or leave it as "Gemini Enterprise-ready, not integrated" and keep the label. Do not claim more.
12. **One live GitHub Actions run (about 1 hour).** Set the service HMAC secret and the repo secret (by name only, values never in git). Run the workflow once. Check: Actions shows one run and the gate opens in the console. Owner's decision.
13. **Fix `run_e2e.py` 29 of 31 and the deploy scripts that exit 2 (about 1 hour), or delete them from the README.** Honest docs beat broken scripts.
14. **Record the demo (Sat 5 Dec).** Rehearse twice with the script below. Record the 90 second cut. Do not use real company data.

### Stage 4. Polish last (Sat 5 to Sun 6 Dec)

15. **Console polish** (doc 4 proposal): the one-word status strip, the reviewer chat, the five latency ticks. Cut the long honesty paragraph on the phone.
16. **Docs drift:** update `README.md` and `ship-gate/docs/*` so they match the code. Delete old claims.
17. **Submission** (`/hack2skill-submission` helps, it never submits). Check the dashboard for fields, video limits and the deadline time. The owner submits.
18. Stop adding features at Sat 5 Dec evening. Sunday is for the video, the form and a clean tag.

## Runbook

### Daily start
```
cd ship-gate/backend && uv sync && uv run pytest          # expect 122 passed
uv run uvicorn shipgate.main:app --host 127.0.0.1 --port 8741
cd ship-gate/packages/web-console && npm ci && npm run dev  # http://127.0.0.1:8742
```

### Before each commit
`uv run pytest`, `npm run build` (console), `npm run typecheck` (mobile), `gitleaks detect --source .`, and the public name check. Commit normally. Never force-push, amend or rebase.

### Deploy
```
gcloud run deploy ship-gate --project=ship-gate --region=us-central1 --source=ship-gate \
  --allow-unauthenticated --set-env-vars=SHIPGATE_LLM=fake --min-instances=0 --max-instances=1
curl -s <SERVICE_URL>/api/v1/health
```
Ask the owner before the first deploy that turns paid calls on.

### Recording-day switch to Gemini (only if Stage 2 passed)
Set `SHIPGATE_LLM=gemini`, `SHIPGATE_ALLOW_PAID_CALLS=1`, `SHIPGATE_GCP_PROJECT`, `SHIPGATE_GCP_REGION`, `SHIPGATE_MAX_CALLS`. Switch back to fake right after the take. Details and caveats in `SETUP.md`.

### If something breaks
- Backend 500 on talk with Gemini on: switch to fake (above).
- Gate stuck: the state is in memory. Redeploy or restart the process.
- Reviewer keeps rejecting: see doc 5, fallbacks table.
- Phone cannot reach the service: use the local backend and the console.

## 5-minute demo script

(Same as doc 5. Speak slowly. Keep both honesty pills visible.)

| Time | On screen | Say |
| --- | --- | --- |
| 0:00 to 0:30 | Console, empty | "Every release and every install is approved by a click. Ship Gate makes the approval a conversation that checks you understood. Voice, on your phone, in your language." |
| 0:30 to 1:00 | Type `ship demo-payments`, press Ask the phone | "Release day. A new dependency, `lodahs`, was published a few days ago and runs an install script." |
| 1:00 to 1:45 | Gate held, findings, phone speaks the why | "It did not auto-pass. It held, and told me why in plain words, with the hash it will bind to." |
| 1:45 to 2:15 | Say "go", refused. Say "just needed it", reviewer asks | "A go does not count until the reviewer is satisfied. It is not a button." |
| 2:15 to 3:00 | Give the real reason, reviewer passes, say "go" with the hash | "I named the risks. Now my yes is bound to this exact build." |
| 3:00 to 3:45 | **Wow beat.** Flip one bit, ship refused with 409 | "Somebody changed the build after I said yes. The gate noticed, because my yes is tied to the bytes." |
| 3:45 to 4:30 | Audit chain, governance, latency, cost | "Every step is in a hash-chained log in the shape Google Cloud audit logs use. We show only what we measured." |
| 4:30 to 5:00 | Pills, the ask | "Today's reviewer is [offline or Gemini, say which]. Next: Gemini on every reason, and a pilot with one team." |

**The one wow moment** is "Talk your way past it, and it says no" (doc 1). **Fallback** if Gemini is slow or fails: the fake reviewer, labelled, or a pre-recorded take of the real one, labelled as a recording.

## 3 pitch lines for judges

1. "Approval today is a click. Ship Gate makes it a conversation: say why, and an AI reviewer checks that you understood before your yes counts."
2. "Your yes is bound to the exact build. Change one bit and the gate says no."
3. "It runs from a phone in plain language, with a hash-chained audit trail in Cloud Audit Logs shape. We label what is real and what is stubbed, and we show only what we measured."

Do not say line 1 is Gemini until step 7 and 8 pass. Line 3 holds for the audit shape and the labels only.

## 3 risks that could kill the demo, and how to avoid each

1. **The phone cannot listen or speak on Android.** The voice path uses browser APIs that React Native lacks, and no APK has been built. *Avoid:* do Stage 1 step 3, Route A, first. Test on the real phone on Thursday, not Saturday. Keep the typed or `curl` path ready and say it is typed. Record a clean take early as a backup.
2. **Gemini fails or stalls on camera, or the reason is rejected.** A Gemini error is currently an HTTP 500, the model id is unconfirmed, the cap and meter do not see the reviewer, and the fake reviewer needs the exact reason text. *Avoid:* Stage 2 steps 6 to 8, fall back to the fake reviewer with its label, rehearse the exact passing sentence, and never caption fake output as Gemini.
3. **The deployed service misbehaves or is abused.** State is in memory with up to 2 instances, the silence timer may not fire when the instance is idle, the API has no auth, and the revision is one commit behind. *Avoid:* redeploy with `--max-instances=1` and check `/api/v1/health` before every take, restart the revision just before recording, keep `SHIPGATE_ALLOW_FIXTURE_MUTATION` off except in the recording window, do not post the URL publicly, and keep the local backend ready as the backup.
