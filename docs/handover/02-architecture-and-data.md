# 2. Architecture and data

> Design record as of 2 Dec 2026 (commit `de46ddf`). The code has moved on: a much larger test suite, pairing, Gemini Live, the Setup page. Where this disagrees with the top-level `README.md`, the README is right.

Two pages. Source of truth is the code under `ship-gate/backend/shipgate/`.

## Shape

```
 phone (Expo)  ---- HTTP + /ws/voice ---->  FastAPI gate  <---- HTTP + /ws/console ----  console (Vite)
 install shims (npm, npx) -- POST /api/v1/install/check -->  |        (watch only, Stop, Pause)
 CI workflows ---- POST /api/v1/ci/webhook (HMAC) --------->  |
                                                              +--> store (memory) + audit chain (JSONL file)
                                                              +--> llm.py (fake | Gemini generate_content)
                                                              +--> reviewer.py (fake | Vertex)
                                                              +--> Google plumbing (flags, all stubbed)
```

One Python process holds everything. There is no database. Deployed, it is one Cloud Run service (`ship-gate`, project `ship-gate`, `us-central1`).

## Modules

| Module | Job |
| --- | --- |
| `main.py` | Routes, request models, three websockets. CORS is `*`. No auth except the CI webhook HMAC. |
| `engine.py` | The core. `_finish` builds a gate, `speak` is the voice state machine, `_tool` is the hash check, plus stop, pause, rollout health, latency report. |
| `services.py` | `begin_release`: "ship <service>" loads the `demo-payments` fixture, runs `preinstall.evaluate`, opens a release gate. |
| `preinstall.py` | 27 check ids (1 to 17 and e1 to e10). Each returns allow, hold or block with a reason. Unknown or missing input blocks. |
| `triage.py`, `scan.py`, `static_rules.py`, `advisories.py` | Typosquat, metadata, tarball inspection in memory (caps: 5 MB compressed, 20 MB decompressed, 1 MB per file, 300 members, no `..`, no links), OSV.dev lookup. Package code is never run. |
| `evidence.py` | Numbered excerpt bundle inside a nonce fence, plus the citation check. |
| `llm.py` | `FakeProvider`, `GeminiProvider`, call and token caps, `MEASURED` usage list. |
| `reviewer.py` | Fake reviewer rubric, Vertex reviewer, PR-comment payload. |
| `policy_floor.py`, `policy.py`, `risk.py` | The model can only tighten a route. CODEOWNERS approver list. Risk tier changes the words, never whether it asks. |
| `store.py`, `chain.py` | In-memory gates, sessions, replays. Hash-chained events, written to JSONL. |
| `governance.py`, `enterprise.py`, `cloud_deploy.py` | Fake sinks, fake ids, fake clients. The live branches do not call Google. |
| `latency_panel.py`, `device_latency.py`, `cost_meter.py`, `economics.py` | Measurements, all empty until a real run. |
| `live_relay.py`, `shield.py`, `identity.py`, `page.py`, `tools.py` | Live relay (off), temporary shield, approver identity (off), phone page payload (fake), blocking tool specs. |

## The gate state machine

Gate `status`: `awaiting`, `held`, `blocked`, `rejected`, `clear`, `allowed_once`, `allow_once_granted`, `swap_recommended`, `rolling_out`, `rolled_back`, `paused`, `stopped`.

Session `state`: `awaiting_decision` -> (reason accepted, go) -> `bound` -> `closed`. Stop and pause open `asking_why`.

Flow for a release:

1. `begin_release` evaluates the fixture. Each non-allow check becomes a `Finding`.
2. `_finish` builds the evidence bundle (nonce fence, numbered lines), asks the model for a verdict (`llm.investigate`), validates citations, then `tighten_route(floor, suggested)`. A failed or missing model result means hold. A failed citation check means voice. The gate opens `awaiting` with decision `hold`.
3. Events `gate.opened`, `scan.completed`, `evidence.ready`, `verdict.ready`, `tier.recorded`, `voice.alerted`, `page.pushed` are appended to the chain.
4. `speak` handles each utterance. A go, allow once, allow or load-it needs `session.review.verdict == "pass"` first. A go also needs the artefact hash to match.
5. The ship tool re-hashes `gate.artefact`, compares to the bound decision and to `announced_sha256`, then enters rollout at 10 percent. Widen adds 40 points.
6. Silence, stop, pause or a health spike change the state. Silence rolls back a rollout.

## Data

Everything is in process memory except the audit chain.

- **Gate** (`store.Gate`): id `g_...`, kind (release, install, preinstall, ci, cloud_deploy), repo, ref, status, decision, `announced_sha256`, `artefact` bytes, findings, evidence text and nonce, verdict text, provider and label, `live_gemini`, latency marks, rollout, tier, checks, review record, page, attestation, image digest.
- **Session** (`store.Session`): id `v_...`, gate id, state, prompt, alert reason, deadline, decisions, review result.
- **Event**: `{gate_id, kind, payload, ts, prev_hash, hash}`. `hash = sha256(canonical({gate_id, kind, payload, prev, ts}))`, genesis `"0" * 64`. Verified by `chain.verify_events`.
- **Replay**: each spoken decision, why and silence, for the compliance report.
- **Prices** (`ship-gate/config/prices.json`): four null prices and three source URLs.
- **Fixture** (`ship-gate/fixtures/demo-lodahs.json`): the `lodahs` package facts and the image digest.

The audit file defaults to `backend/.shipgate-audit/audit.jsonl` (`SHIPGATE_AUDIT_PATH` overrides). On Cloud Run it is on the container disk and is lost on a restart.

## Deployment

- Backend: `ship-gate/Dockerfile` (python 3.12 slim, copies `backend`, `config`, `fixtures`, runs uvicorn on `$PORT`). Deployed with `gcloud run deploy --source`. Env `SHIPGATE_LLM=fake`.
- Console and phone: local only. The console proxy target is fixed to `127.0.0.1:8741`.
- CI: three workflow files in `.github/workflows/`, never run. They call a deployed gate with an HMAC secret.
- Cloud integrations (Cloud Deploy, Binary Authorization, Cloud Logging, BigQuery, Gemini Enterprise, push): flags and fake clients only.

## Constraints that shape the design

- **Fail closed.** Every error path holds or blocks. The one gap: a real Gemini error other than `PaidCallsDisabled` returns HTTP 500 from `/api/v1/talk` instead of a held gate.
- **In-memory state** means one instance for the demo (`--max-instances=1`).
- **No auth** means the URL is a shared secret at best.
- **Latency** is measured from audit timestamps and device marks. Nothing is seeded.
