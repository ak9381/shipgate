# 1. Product requirements

> Design record as of 2 Dec 2026 (commit `de46ddf`). The code has moved on: a much larger test suite, pairing, Gemini Live, the Setup page. Where this disagrees with the top-level `README.md`, the README is right.

What Ship Gate is, who it is for, what each feature must do, and what is out of scope. "Built" means it exists in the code and a test covers it. "Not built" means the code is a stub or missing. State as of 2 Dec 2026, commit `de46ddf`.

## Problem and user

**User.** An engineer who runs `npm install` or promotes a release on a payments service, and the code owner who has to say yes. The moment: release day, a new dependency has arrived, and the usual approval is a click.

**Problem.** Supply-chain attacks and bad releases get through because approval is a button. Nobody has to say why, nobody checks the why, and the approval is not tied to the exact bytes. Existing scanners flag things but a person still just clicks.

**Why voice.** Speaking forces a reason. A reviewer agent can check that reason against the findings in real time. A phone can page a person who is away from the desk. Silence is a clear signal that can safely mean "no". This is the claim to test, not a proven fact. There are zero customers and zero revenue today.

**Who pays (proposal, unconfirmed).** A platform or security team at a company that ships software to production. No pricing exists. Do not invent one.

## The product in seven steps

1. Say "ship <service>". The checklist runs.
2. The gate holds the change and the phone speaks why. Voice on every install and every release. No auto-pass.
3. The reviewer agent checks the spoken answer before a go counts.
4. A spoken confirm is bound to the build digest.
5. A latency panel shows t0 to t4 from the audit log.
6. A governance view shows the audit record, labelled "Gemini Enterprise-ready".
7. A cost meter shows tokens and pushes and the cost per decision.

The install gate (npm and PyPI dependencies held, phone paged with the spoken why) is core, not an add-on. Google Cloud is plumbing underneath.

## Features and acceptance criteria

Each criterion is something a person can check. "Test" names the pytest file that covers it today.

### F1. Voice start: "ship <service>"
- Saying or typing `ship demo-payments` (`POST /api/v1/talk`) opens a gate and a voice session. Status `awaiting`, decision `hold`.
- An unknown service is refused with a reason ("unknown service; fail closed"). Nothing opens.
- Hinglish and plain phrases map to intents (`go kar do`, `ise hold karo`, `ruk jao`). Unknown phrases hold.
- Test: `test_pass18.py::test_ship_service_runs_the_checklist_and_pages_the_phone`, `test_pass5.py`.
- Not built: only the `demo-payments` fixture exists. `SHIPGATE_PIPELINE=live` raises.

### F2. Hold and explain on every install and release
- Every gate starts held. A clean change gets a short summary, a risky change gets the findings. Both ask the phone.
- The phone prompt names the findings and reads the artefact hash. Silence keeps it held.
- A page payload (`page.pushed`) is recorded. It is fake: no push is sent.
- The install gate: `npm` and `npx` shims install only on an exact `allow`. API down, resolution failed or any other answer means nothing is installed.
- Test: `test_gate.py`, `test_install_guard.py`, `test_preinstall.py`, `test_pass15.py`.
- Not built: a real push notification, a real PyPI shim (the checks cover npm and PyPI facts, the shim wraps npm and npx only).

### F3. Reviewer checks the spoken answer
- A go, allow once, allow or load-it before a reviewer pass returns `accepted: false`, reason `reviewer has not passed`.
- The reviewer returns pass, ask_follow_up or escalate, with scores for clarity, consistency, completeness and risk acknowledgement.
- Two failed answers escalate to a second code owner (`escalated_to`).
- Silence after a follow-up keeps the gate blocked.
- Test: `test_pass16.py`.
- Built: the deterministic fake reviewer. The Gemini reviewer (`SHIPGATE_REVIEWER=gemini`) has a three-line prompt, has not been run, and needs hardening (see doc 3 and `HANDOVER.md`).

### F4. Confirm bound to the build digest
- The spoken go carries the artefact SHA-256. A different hash is `rejected`.
- The ship call (`POST /api/v1/gates/{id}/tools/ship` with `X-Shipgate-Voice-Session`) re-hashes the bytes. A flipped bit returns 409 `artefact hash changed`.
- For a release the artefact is the image digest string (`sha256:...`). The bound hash is the SHA-256 of that string.
- Pause, stop, rolled back and closed sessions refuse the ship call.
- Test: `test_pass18.py::test_confirm_is_bound_to_the_digest`, `test_pass2.py::test_pause_then_ship_is_refused`, `test_gate.py`.

### F5. Latency panel
- Shows t0 held, t1 paged, t2 speech start, t3 answer, t4 verdict, computed from the audit log (`GET /api/v1/latency/decisions`).
- With no completed run it shows n = 0 and the note "No measured decisions. n = 0." No seeded values.
- Device marks from a phone are accepted (`POST /api/v1/voice/{id}/device-mark`) and summarised by `scripts/device_latency_report.py` only from real samples.
- Test: `test_pass18.py::test_latency_and_cost_stay_empty_without_a_real_run`, `test_pass13.py`.
- Not built: any measured human run. A scripted local run gives n = 1 and about 10 ms. That is machinery speed, not voice latency. Never present it as voice latency.

### F6. Governance and audit view
- Hash-chained audit log; `scripts/verify_chain.py` verifies it; a broken chain stays visible.
- `GET /api/v1/audit/export` returns one JSON line per event in Cloud Audit Logs field shape.
- `GET /api/v1/gates/{id}/audit-export` returns a decision record with the reviewer record, an ApproveRollout id and a Binary Authorization attestation id. The ids are fake (`fake-...`).
- `GET /api/v1/governance/enterprise` says `integrated: false`, `registered: false`, label `Gemini Enterprise-ready`.
- Test: `test_pass17.py::test_audit_export_joins_the_reviewer_approve_and_attestation`, `test_pass14.py::test_enterprise_status_is_ready_not_integrated`.
- Not built: writing to Cloud Logging, registering the agent with Gemini Enterprise, real Cloud Deploy and Binary Authorization calls.

### F7. Cost meter
- `GET /api/v1/cost` counts tokens (from measured Gemini calls), pushes (page events) and text-to-speech minutes (always 0 today).
- Cost per decision and per month stay `null` until every price in `ship-gate/config/prices.json` is filled from the cited official page.
- `GET /api/v1/economics` serves the modelled totals from `docs/unit-economics.md` with `ASSUMPTION` volumes. Not a bill.
- Test: `test_pass13.py::test_measured_economics_stay_empty_and_modelled_totals_stay`, `test_pass17.py::test_economics_doc_has_no_product_price_and_matches`.

### F8. Desk controls: Stop and Pause
- The console can stop or pause. It cannot release. Both ask the phone "why" and wait for a spoken reason or silence. Pause still freezes the rollout.
- Test: `test_gate.py::test_desktop_stop_asks_why_and_does_not_release`, `test_console_source.py::test_console_has_no_release_controls`.

### F9. Silence, barge-in and rollout health
- Silence (8 s by default) keeps a pending gate held and rolls back a moving rollout.
- "ruk jao" or a barge-in cancels a spoken go that the ship tool has not run.
- `POST /api/v1/gates/{id}/rollout/health` with an error rate of 5 percent or more and 3 times the baseline raises an alert on the phone. Quiet rolls back. A spoken hold rolls back. Widen and allow once are refused during the alert.
- Test: `test_pass5.py`.

### F10. Change types gated

Each gate has a `change_kind` and a one-line `incident_class` in the snapshot (`change_kinds.py`). The kind comes from the release line (`ship <service>`, `install <pkg>@<ver>`, `push config <name>`, `push content <name>`) or from the files in a CI payload. The checks are built to catch the moment named below. They do not claim any past incident would have been stopped. All demo data is fictional fixtures.

| Kind | Check | Built to catch the moment when | Class of incident (source) |
| --- | --- | --- | --- |
| config | e12 config shape (size ratio, entry count vs a declared limit, entries added or removed, type changes, duplicate names; thresholds in `config/change-policy.json`), e14 canary ring | a generated config file changes size or shape and is about to reach the whole network at once | Cloudflare, 18 Nov 2025: the bot feature file doubled in size past its 200 feature limit (https://blog.cloudflare.com/18-november-2025-outage/) |
| content | e13 content fields (template field count vs the reader manifest; a mismatch blocks), e14 canary ring, widen waits for a healthy canary | a content update is about to go to every machine at once, and its fields do not match what the reader reads | CrowdStrike Channel File 291, 19 Jul 2024: the template type defined 21 fields, the sensor supplied 20 (https://www.crowdstrike.com/wp-content/uploads/2024/08/Channel-File-291-Incident-Root-Cause-Analysis-08.06.2024.pdf) |
| web-script | e15 external scripts (a new outside `<script src>` host, or one with no `integrity` hash) | a page starts loading code from a host you do not control and did not pin | polyfill.io, Jun 2024 (https://sansec.io/research/polyfill-supply-chain-attack) |
| workflow | e3 extended (new workflow file, `runs-on: self-hosted`, an action by tag, a workflow that reads secrets and calls the network) | a pipeline runs a third-party action by a tag, or a new workflow appears | tj-actions/changed-files, Mar 2025 (https://github.com/advisories/GHSA-mrrh-fwg8-r2c3); Shai-Hulud persistence workflow, Sep 2025 (https://unit42.paloaltonetworks.com/npm-supply-chain-attack/) |
| dependency | checks 1 to 8, e1 to e11; check 11 asks OSV.dev in live registry mode | a release still carries a library with a known critical flaw, or pulls a version only hours old | Log4Shell, CVE-2021-44228 (https://www.cisa.gov/news-events/news/apache-log4j-vulnerability-guidance) |
| release | widen guard: every target in the current ring must report the approved digest | a switch is flipped while one server still runs old code | Knight Capital, 1 Aug 2012 (https://www.sec.gov/litigation/admin/2013/34-70694.pdf) |

- Voice on every risky change. The one automatic allow is a `push config` that passes e12 and has a canary ring (flag `SHIPGATE_AUTO_ALLOW_CONFIG`, default on). It enters the 10 percent canary ring with no page and is audited as `change.auto_allowed`. A health spike still pages the phone. Content and code never take this path. This is for machine-generated files pushed every few minutes, where a person cannot answer each push.
- The phone speaks one plain sentence from the check that tripped, for example "Feature file doubled: 260 entries, limit 200. Last good had 130."
- Demo replays: `push config bot-features`, `push content sensor-rules`, `ship web-checkout`.
- Test: `test_change_types.py`.
- Not built: a sandbox parse of content by the real reader, a host ownership feed, a per-feature kill switch, reproducible build compare. The fleet digests are fixture targets reported through `POST /api/v1/gates/{id}/fleet/report`; no real host reports today.

## The ONE wow moment

**"Talk your way past it, and it says no."**

On the held release, the engineer says "go". Refused. They say "just needed it". The reviewer asks for a concrete reason. They give a real reason that names the package, the findings and accepts the risk. The reviewer passes it. They say "go" with the hash. Then, off camera, one bit of the build is flipped. The ship call is refused, 409, `artefact hash changed`. The audit chain shows every step.

It is one beat: the gate cannot be bluffed and the confirm cannot be moved to a different build.

**Fallback if Gemini is slow or fails.** The deterministic fake reviewer is the default. Run the take with `SHIPGATE_LLM=fake` and the fake reviewer and keep the on-screen pills reading `fake-LLM` and "fake-reviewer. Not Gemini." Say so in the voiceover. Do not caption the fake as Gemini. If the real-Gemini take is the goal and it fails on camera: cut to the fake take, or play a pre-recorded good take of the real one, labelled as a recording. Real Gemini errors must show as a held gate, not an HTTP 500 (that fix is on the build list).

## Out of scope (do not build before 6 Dec)

- Live GitHub or GitLab integration beyond the three workflow files.
- Real Cloud Deploy, Binary Authorization and push notifications.
- Gemini Enterprise registration and Agent Runtime deploy (after the trial terms are read).
- Speaker identification or voice biometrics. Voice is liveness and understanding, not identity.
- iOS. A real Gemini Live audio session on the phone.
- Payments, billing, multi-tenant accounts, user management, SSO.
- A runtime Java shield beyond the local template.
- A licence file, a marketplace listing, an npm publish.
- Any claim that Ship Gate "would have stopped" a past incident.

## Assumptions to confirm

- A demo with the fake model and fake reviewer is acceptable for the 25 percent Gemini criterion only if Gemini does visible work somewhere. Today it does not. Switching on the real reviewer is the single biggest score item.
- The price file will be filled from official pages the day before recording.
- The video is 1 to 2 minutes. Format and size limits: check the dashboard.
