# CLAUDE.md: Ship Gate project rules

Ship Gate is a voice gate for installs and releases. You say "ship <service>". It runs a checklist, holds the change, pages a phone that speaks why, checks the spoken reason with a reviewer agent, and binds a spoken confirm to the build digest. Entry for Build with Google Gemini, PS 04. **Prototype and a 1 to 2 minute demo video are due Sun 6 Dec 2026, 11:59 PM IST.**

Read these first, in order: `HANDOVER.md` (state, bugs, open decisions), `SETUP.md` (run and deploy), `docs/handover/ALL.md` (all eight design docs), `HACKATHON-RULES.md`.

## Hard rules

1. **Default `SHIPGATE_LLM=fake`.** Never claim the stub is Gemini. The fake is labelled `fake-LLM` and the fake reviewer says "Not Gemini". Keep those labels in logs, health, UI and video.
2. **Never invent numbers.** Latency, cost, price, token counts, traffic, customers: measured or cited, or say "not measured". Cite the source and the date for any price. The cost meter stays blank until `ship-gate/config/prices.json` is filled from an official page.
3. **No paid spend beyond the Rs 2,000 credit cap** without the owner's okay. Spend only from the hackathon credit. Real Gemini only behind `SHIPGATE_LLM=gemini` plus `SHIPGATE_ALLOW_PAID_CALLS=1`.
4. **Never commit secrets or credit codes.** No keys, tokens, billing account ids, emails or `.env` files. Run `gitleaks detect --source .` before a push. The repo is public.
5. **No force-push and no history rewrite.** No amend, rebase, squash, filter-branch or `--no-verify`. Add commits.
6. **Voice on every install and every release. No auto-pass.** Risk only changes the words the phone speaks, never whether it asks. Silence keeps a gate held and rolls back a moving rollout.
7. **The reviewer must accept the spoken reason before a confirm counts.** A go, allow, allow once or load-it before a reviewer pass is refused. Two failed answers escalate to a second approver.
8. **The confirm is bound to the build digest.** The ship tool re-hashes the bytes. A changed bit is rejected. Pause, stop, rolled back and closed sessions refuse the ship call.
9. **The model can only tighten policy.** `policy_floor.tighten_route` keeps the stricter of the floor and the model's suggestion. Never let a model loosen a route, set a price, or decide a time.
10. **Fail closed.** Unknown provider, parse error, timeout, unreachable API, missing field: hold or block, never allow.
11. **Untrusted text stays data.** Package metadata, tarball contents and a spoken reason go inside the nonce fence. Citations must point at real excerpt lines (`[E1:3]`).
12. **Do not post, submit, register or message anyone** (Hack2skill, LinkedIn, anyone) without the owner's explicit okay. Prepare drafts and stop.
13. **Public repo hygiene.** No employer, client or private-project names, no personal email, no private notes. Fictional data only (`demo-payments`, `lodahs`).

## Working rules

- Run tests before each push: `cd ship-gate/backend && uv run pytest` (122 passed at handover). Also `npm run build` in the console and `npm run typecheck` in the phone app when you touch them. `/verify` runs the lot.
- **Push after every milestone.** Small commits, plain messages that say what changed and why.
- Test first for gate, reviewer, policy and route changes (`tdd-workflow` skill).
- Every cloud call goes behind a flag, has a fake client, and has a test proving the default does not dial Google.
- Prefer extending existing files over new dependencies. No copyleft dependencies.
- Writing should sound human: short sentences, simple words, still technical. No hype, no filler, no emoji.

## Stack and commands

Python FastAPI backend with uv and pytest; Vite React console; Expo React Native phone app (Android only for now); Cloud Run in project `ship-gate`, region `us-central1`.

```bash
cd ship-gate/backend && uv sync && uv run pytest
cd ship-gate/backend && uv run uvicorn shipgate.main:app --host 127.0.0.1 --port 8741
cd ship-gate/packages/web-console && npm install && npm run dev      # port 8742
cd ship-gate/packages/mobile-expo && npm install && npm run typecheck
```

Deploy and env vars: `SETUP.md`. Health check on Cloud Run is `/api/v1/health` (Cloud Run reserves `/healthz` on run.app URLs).

## Where things are

| Need | Path |
| --- | --- |
| Gate, state machine | `ship-gate/backend/shipgate/engine.py` |
| Routes and models | `ship-gate/backend/shipgate/main.py` |
| Reviewer, policy floor, prompts | `reviewer.py`, `policy_floor.py`, `llm.py`, `evidence.py` |
| Pre-install checks | `preinstall.py` |
| Audit chain | `chain.py`, `store.py` |
| Console and phone | `ship-gate/packages/web-console`, `ship-gate/packages/mobile-expo` |
| Design docs | `docs/handover/` (start at `ALL.md`) |
| ECC picks | `docs/handover/ECC-PICKS.md` |

## Slash commands (`.claude/commands/`)

`/grill-idea` stress-tests the idea. `/hackathon-fit` scores the build against the rubric. `/hack2skill-submission` prepares the submission pack (never submits). `/verify` runs the verification loop.

## The private mirror

A private dev mirror may exist on Cursor Origin. It may be ahead of or behind this repo. This repo is the source of truth. Do not copy private notes into it.

## Context

Keep this file short. Put lasting facts in `HANDOVER.md` and tick items in `docs/handover/08-build-plan-and-runbook.md`. `/clear` between tasks. Some files under `.claude/` are adapted from Everything Claude Code (MIT). See `.claude/ECC-LICENSE`.
