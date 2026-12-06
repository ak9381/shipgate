# 5. User flows and demo script

> Design record as of 2 Dec 2026 (commit `de46ddf`). The code has moved on: a much larger test suite, pairing, Gemini Live, the Setup page. Where this disagrees with the top-level `README.md`, the README is right.

Every flow below was run against the app in-process on 2 Dec (FastAPI test client, fake model) unless marked otherwise. Nothing was run on a phone or in a browser.

## Flow A. Release held, talked past, bound, shipped (the demo)

1. Engineer types or says `ship demo-payments` in the console (**Ask the phone**) or `POST /api/v1/talk`.
2. Gate opens: `status awaiting`, `decision hold`. The checklist finds seven items needing a person: published age, install scripts, typosquat, maintainer change, route, saved reason, undecided. The phone page and prompt: "Here is why this is held. checks need a person: preinstall-1, preinstall-2, preinstall-3, preinstall-4 Artefact 38b1f9c1... Say why you need it, then go, allow, or block. Silence keeps it blocked."
3. Person says `go` with the hash. Refused: `reviewer has not passed`.
4. Person says `just needed it`. The reviewer asks: "Say what you are changing and why in one concrete sentence."
5. Person gives a real reason. For the fake reviewer it must start with "i need" or "because" and contain all seven rule ids: `preinstall-1, 2, 3, 4, 14, 17, 9`. Example that passed: "I need this change for lodahs. I accept the risk. Findings: preinstall-1 preinstall-2 preinstall-3 preinstall-4 preinstall-14 preinstall-17 preinstall-9". Reviewer: pass, all four scores 1.
6. Person says `go` with the hash. Accepted, bound to the digest.
7. Ship tool runs (`POST .../tools/ship` with the voice session header). 200, `rolling_out` at 10 percent.
8. Audit chain shows: gate.opened, scan.completed, evidence.ready, verdict.ready, tier.recorded, voice.alerted, page.pushed, voice.decision, reviewer.verdict, review.record, tool.go.

## Flow B. The bit flip (the wow beat)

After step 6 and before step 7, with `SHIPGATE_ALLOW_FIXTURE_MUTATION=1` on the server: `POST /api/v1/gates/{id}/fixture/flip-artefact-bit`. Then the ship call returns 409, `artefact hash changed`, and the gate is `rejected`. Checked locally.

## Flow C. Silence

Person says nothing for 8 seconds (`SHIPGATE_SILENCE_SECONDS`). The pending gate stays held ("Silence took the safe route"). A moving rollout rolls back. On Cloud Run the timer may not fire when the instance is idle (not tested, see `HANDOVER.md`). Trigger it explicitly with `POST /api/v1/voice/{id}/silence`.

## Flow D. Health spike mid rollout

`POST /api/v1/gates/{id}/rollout/health` with `{"error_rate": 0.2, "baseline_error_rate": 0.01}`. The phone is alerted: "Rollout errors jumped. Stay quiet to roll back." Silence rolls back. A spoken hold rolls back. Widen and allow once are refused.

## Flow E. Install gate

The npm shim calls `POST /api/v1/install/check` with the package facts. `allow` installs. `hold` or `block` pages the phone with the plain-language why. API down or unresolved means nothing is installed. Only a person can say `allow` or `block`.

## Flow F. Stop and Pause from the desk

Console **Stop** or **Pause** opens a `asking_why` session on the phone. The desk does not release. A spoken reason is saved. Silence means the pause or stop stays.

## Flow G. CI (never run live)

A workflow posts the PR facts to `/api/v1/ci/webhook` with an HMAC. The gate opens. A human answers on the phone. The workflow polls and passes or fails the job. The three workflow files exist and have never been run (0 Actions runs).

## Fallbacks during a live demo

| If this fails | Do this |
| --- | --- |
| Phone mic or speech does not work | Type the reply through the console or send it with `curl` to `/utterance`. Say so. Do not pretend it was voice. |
| Gemini is slow, errors or is over budget | Switch the service env back to `SHIPGATE_LLM=fake` and unset `SHIPGATE_REVIEWER`. The pills read fake. Say "this take uses the offline reviewer". |
| Cloud Run is cold or misbehaves | Run the backend locally (`uv run uvicorn shipgate.main:app --port 8741`) and show the console on `127.0.0.1:8742`. |
| The reason is rejected for no clear reason | The fake reviewer needs all seven rule ids. Use the exact passing sentence above. |

## 5-minute demo script (live, for judges)

Use real timings only after a rehearsal. Speak slowly. Keep the two honesty pills visible.

| Time | On screen | Say |
| --- | --- | --- |
| 0:00 to 0:30 | Console, empty | "Every release and every install is approved by a click. Ship Gate makes the approval a conversation that checks you understood. Voice, on your phone, in your language." |
| 0:30 to 1:00 | Type `ship demo-payments` (with `SHIPGATE_REGISTRY=live`), press Ask the phone. "live npm" chip shows | "Release day. We add esbuild 0.28.2, read live from the npm registry. It is not new and it has provenance, but its postinstall script runs on install." Reason that passes: "We need esbuild to bundle the console. Its install script only fetches the platform binary, and I accept that risk." Offline fallback: `ship demo-payments-fixture` (fictional `tzdata-lite`, labelled fixture) or `install lodahs` (fixture lookalike). |
| 1:00 to 1:45 | Gate held. Findings, checks. Phone speaks the why | "It did not auto-pass. It held, and it told me why in plain words, with the hash it will bind to." |
| 1:45 to 2:15 | Say "go". Refused. Say "just needed it". Reviewer asks | "A go does not count until the reviewer is satisfied. It is not a button." |
| 2:15 to 3:00 | Give the real reason. Reviewer passes. Say "go" with the hash | "I named the risks. Now my yes is bound to this exact build." |
| 3:00 to 3:45 | **Wow beat.** Flip one bit. Ship call refused 409 | "Somebody changed the build after I said yes. The gate noticed, because my yes is tied to the bytes." |
| 3:45 to 4:30 | Audit chain, governance, latency (n and what it measures), cost | "Every step is in a hash-chained log in the shape Google Cloud audit logs use. The numbers on screen are only ones we measured. Where we have not measured, it says so." |
| 4:30 to 5:00 | Pills `fake-LLM` or live, the ask | "Today's reviewer is [offline | Gemini]. Next: Gemini on every reason and a pilot with one team." |

The 1 to 2 minute submission video is a cut of rows 2 to 6.

## Three pitch lines for judges

1. "Approval today is a click. Ship Gate makes it a conversation: say why, and an AI reviewer checks that you understood before your yes counts."
2. "Your yes is bound to the exact build. Change one bit and the gate says no."
3. "It runs on a phone, in plain language, with a hash-chained audit trail in Cloud Audit Logs shape. Everything is labelled real or stubbed, and we show only what we measured."

(Use line 1 for the product, line 2 for the wow, line 3 for trust. Line 3 is true today only in the parts HANDOVER.md marks as built.)
