# 6. API and data contracts

> Design record as of 2 Dec 2026 (commit `de46ddf`). The code has moved on: a much larger test suite, pairing, Gemini Live, the Setup page. Where this disagrees with the top-level `README.md`, the README is right.

Taken from the FastAPI app (`ship-gate/backend/shipgate/main.py`) at `de46ddf`. The live schema is `GET /openapi.json` on the deployed service, or locally `uv run python -c "from shipgate.main import app; import json; print(json.dumps(app.openapi()))"`. The deployed revision (`adee225`) is one commit behind. If the two differ, the code in `main` wins.

Base path `/api/v1`. JSON in, JSON out. No auth, CORS `*`. The one exception is the CI webhook. Fail closed means: on any error the answer is a refusal, never a pass.

## Quick reference

| Method and path | Body or params | Returns |
| --- | --- | --- |
| `GET /api/v1/health` (also `GET /healthz`, which Cloud Run swallows on `run.app`) | none | `{ok, llm, provider_label, live_gemini, advisory_mode, note}`. `live_gemini` is always `false` here. |
| `POST /api/v1/talk` | `{"text": "ship demo-payments"}` (the word `ship` is added if missing) | 200 with the opened gate: `{accepted, intent, status, decision, gate_id, session_id, gate, shipped}`. 400 with `detail` for an unknown service. |
| `POST /api/v1/voice/{session_id}/utterance` | `{text, artefact_sha256?, scripted_intent?, speaker?}` | The speak result (below). 404 `unknown session`. |
| `POST /api/v1/voice/{session_id}/silence` | none | Fires the silence path for that session. |
| `POST /api/v1/voice/{session_id}/device-mark` | `{mark, ns}` | Records a device timing mark. |
| `GET /api/v1/voice/{session_id}` | none | The public session. |
| `POST /api/v1/gates/{id}/tools/ship` | header `X-Shipgate-Voice-Session` | 200 `{accepted, status:"rolling_out", rollout, artefact_sha256}`, or a refusal with `status_code` 409, 403 or others, mapped into the HTTP code. |
| `POST /api/v1/gates/{id}/tools/widen` | same header | 200 when 10 percent becomes 50 percent, else refusal. |
| `POST /api/v1/gates/{id}/stop` and `/pause` | none | Opens an `asking_why` session on the phone. Does not release. |
| `POST /api/v1/gates/{id}/rollout/health` | `{error_rate, baseline_error_rate=0.01}` | Raises a health alert at 5 percent or more and 3 times baseline. |
| `POST /api/v1/gates/{id}/investigate` | none | Re-runs the investigator. |
| `GET /api/v1/gates`, `GET /api/v1/gates/{id}` | `status?` | List or one public gate with events, checks and records. |
| `GET /api/v1/gates/{id}/audit-export` | none | One decision record in Cloud Audit Logs shape. |
| `GET /api/v1/gates/{id}/compliance-report?format=md` | `format` | Report, markdown or JSON. |
| `GET /api/v1/gates/{id}/replays`, `GET /api/v1/replays` | none | Spoken decisions, whys and silences. |
| `GET /api/v1/gates/{id}/review-comment` | none | PR-comment payload. `sent` is false unless `SHIPGATE_REVIEW_COMMENT=1`. |
| `POST /api/v1/gates/{id}/shields/offer`, `/retire` | `ShieldOfferIn`, `ShieldRetireIn` | Temporary request-filter shield template. |
| `POST /api/v1/gates/{id}/fixture/flip-artefact-bit` | none | Flips one bit of the artefact. Refused unless `SHIPGATE_ALLOW_FIXTURE_MUTATION=1`. Used for the 409 demo beat. |
| `POST /api/v1/install/check` | `InstallIn` | Install gate decision for one package. |
| `POST /api/v1/preinstall` | free-form dict | Runs the 27-check evaluation. |
| `POST /api/v1/ci/webhook` | `CIIn`, header `X-Shipgate-Signature: sha256=<hmac>` | Opens a CI gate. See the HMAC rule below. |
| `POST /api/v1/cloud-deploy/notification` | notification dict | Maps a Cloud Deploy event to a gate. Stub. |
| `POST /api/v1/break-glass` | `{principals[], reason}` | Records a break-glass. |
| `GET /api/v1/latency/decisions` | none | `{n, median_ms, p95_ms, stages, note}`. |
| `GET /api/v1/metrics/latency`, `POST /api/v1/metrics/latency/bench?n=` | | Older metrics view and an explicit bench that is labelled a bench. |
| `GET /api/v1/cost?releases_per_month=` | | Measured counts and null prices (see doc 1, F7). |
| `GET /api/v1/economics` | | Modelled totals from the doc, labelled `ASSUMPTION`. |
| `GET /api/v1/governance/enterprise` | none | `{integrated:false, registered:false, label, ...}`. |
| `GET /api/v1/audit/export?format=`, `GET /api/v1/audit/review?gate_id=` | | Whole-log export (JSON lines) and a review view. |
| WebSocket `/ws/voice/{session_id}`, `/ws/console/{gate_id}`, `/ws/live/{session_id}` | | Voice session updates and clock pings, console updates, live relay (off). |

## Key request models

```
UtteranceIn   { text: str = "", artefact_sha256: str|null, scripted_intent: str|null, speaker: str|null }
HealthIn      { error_rate: float, baseline_error_rate: float = 0.01 }
DeviceMarkIn  { mark: str, ns: int }
InstallIn     { package_name, version?, description="", scripts={}, file_names=[], dependencies=[],
                previous_dependencies?, published_at?, publisher?, previous_publisher?, tarball_b64?,
                dry_run?, resolution_error?, requested_by="", command="" }
CIIn          { event="pull_request", repo, ref="refs/heads/main", files={}, codeowners="", transaction?,
                package_name?, package_version?, scripts={}, dependencies=[], published_at?, publisher?,
                previous_publisher?, description="", delivery="", commit_sha="", artefact_b64?,
                t0_ci_trigger_ns?, blame_root? }
BreakGlassIn  { principals: [str], reason: str }
ShieldOfferIn { rule_id, severity, summary, no_fix: bool, fixed_in: [str] }
ShieldRetireIn{ now?, fixed_versions: [str] }
```

Facts that are easy to get wrong:

- `scripted_intent` overrides the text parser. Any caller can send `scripted_intent: "go"`. The reviewer pass and the hash check still apply. Useful for a scripted fallback, and a reason to keep the API private in production.
- `speaker` in the body is ignored. The principal comes only from `identity.principal_from(headers)`, which is off unless `SHIPGATE_IDENTITY` is set.
- `artefact_sha256` in an utterance is the hash the person said. It must equal the announced hash.

## Speak result (utterance)

```
{ accepted: bool, intent: str, status: str, reason: str|null, shipped: bool,
  artefact_sha256?: str, swap_to?: str, reviewer?: {...}, replay?: {...}, fail_closed?: bool }
```

Refusal reasons in `engine.py`: `reviewer has not passed`, `ask_follow_up`, `unknown session`, `unknown gate`, `session closed`, `policy_refused`, `health_spike`, `silence`, `voice session required`, `widen requires an active rollout`, `no spoken go for this artefact`, `package identity hash does not match`, `shield hash does not match`, `shield was not offered`, `no shield is offered`, `tests did not pass or a fix exists`, and the hash detail from `hash_ok` (for example `artefact hash changed`). Match on `accepted` and `intent`, not the exact reason string.

The `reviewer` object: `{verdict: pass|ask_follow_up|escalate, scores: {clarity, consistency, completeness, risk_acknowledgement}, reasons: [...], question, label, live_gemini, followups, transcript, escalated_to?}`.

## Public gate (the console reads this)

Main fields of `engine.public_gate`: `id`, `kind`, `repo`, `ref`, `status`, `decision`, `announced_sha256`, `artefact_sha256`, `image_digest`, `findings[]`, `checks[]` (`{id, name, decision, reason}`), `evidence_text`, `verdict_text`, `provider`, `label`, `live_gemini`, `fail_closed`, `tier`, `session` (with `prompt`), `rollout` (`{percent, paused, error_rate, baseline_error_rate}`), `blast`, `shields[]`, `review_record`, `attestation`, `page`, `chain`, `audit_events[]` (`{kind, hash, ...}`), `latency`. Read `ship-gate/packages/web-console/src/App.tsx` for the exact keys the console uses.

## CI webhook signature

`X-Shipgate-Signature: sha256=` followed by `hex(hmac_sha256(SHIPGATE_CI_HMAC_SECRET, raw_body))`. Rules in `_require_hmac`:

- Secret set: header required and compared in constant time. Missing or wrong means 401.
- Secret not set: only a loopback caller passes. On Cloud Run the caller is never loopback, so the webhook returns 401 until the secret is set on the service.
- From a non-loopback caller, `blame_root` is dropped.

## Audit event

```
{ gate_id, kind, payload, ts, prev_hash, hash }
hash = sha256(canonical_json({gate_id, kind, payload, prev: prev_hash, ts}))   # genesis prev = 64 zeros
```

Kinds in one release run (checked on 2 Dec): `gate.opened`, `scan.completed`, `evidence.ready`, `verdict.ready`, `tier.recorded`, `voice.alerted`, `page.pushed`, `voice.decision`, `reviewer.verdict`, `review.record`, `tool.go`. Others in the code: `tool.widen`, `tool.refused`, `tool.rejected`, `rollout.health`, `voice.silence`, `voice.why`, `reviewer.silence`, `console.stop`, `console.pause`, `allow_once.consumed`, `fixture.bitflip`, `shield.refused`, `verdict.reviewed`. The release ship call writes `tool.go`, not `tool.ship`.

`GET /api/v1/gates/{id}/audit-export` returns `{insertId, jsonPayload: {label, integrated, live_gemini, sent, reviewer, approveRollout: {id, sent, ...}, binaryAuthorization: {id, ...}}, ...}`. The ids start with `fake-`. Nothing is sent to Google.

## Errors

- 400: unknown service or bad webhook body.
- 401: webhook signature.
- 404: unknown session or gate.
- 409: the artefact hash changed since the confirm.
- 503: gate error. Fail closed.
- 500: a Gemini error that is not `PaidCallsDisabled` (known gap, see `HANDOVER.md`).

## Environment variables and the config file

All variables are in `SETUP.md`. The price file `ship-gate/config/prices.json` has `tokens_in_usd_per_million`, `tokens_out_usd_per_million`, `tts_usd_per_minute`, `push_usd_each` (all null) and `sources` (three official URLs).
