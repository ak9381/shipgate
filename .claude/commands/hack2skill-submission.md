---
description: Prepare the Hack2skill prototype submission pack (text, links, video checklist) and a pre-flight check. Never submits anything. Writes docs/SUBMISSION-PACK.md.
argument-hint: "[optional: text, video, links, preflight]"
disable-model-invocation: true
---

Prepare the Build with Google Gemini prototype submission for Ship Gate. Focus: $ARGUMENTS (if empty, everything).

This command is original to this project. It replaces a Devpost-style flow: this event runs on Hack2skill, behind a login.

## Hard rules
- **Never submit, register, post or message on the owner's behalf.** You prepare text and a checklist. He presses the button.
- The submission form fields and limits are behind login. Do not guess them. If the owner pastes the form fields, use those. Otherwise mark each as "check the dashboard".
- Never put the credit code, billing id, secrets, emails or private notes in the pack.

## Steps
1. Read `HACKATHON-RULES.md`, `HANDOVER.md`, `docs/handover/05-user-flows-and-demo-script.md` and `docs/handover/08-build-plan-and-runbook.md`.
2. **Pre-flight.** Confirm and report PASS, FAIL or UNKNOWN:
   - `cd ship-gate/backend && uv run pytest` passes.
   - The deployed service answers `GET /api/v1/health` and the revision matches the last good commit.
   - The demo runs from scratch with the steps in `SETUP.md`.
   - The video is 1 to 2 minutes and shows the real product with honest labels.
   - The repo has no secrets (`gitleaks detect --source .`) and no private names.
   - The ROFR and promo licence terms are re-read (`HACKATHON-RULES.md`). The owner has accepted them.
3. **Text.** Draft, in plain human language, short sentences, no hype:
   - one-line pitch;
   - problem, who has it, why voice;
   - how it works (the seven steps in `docs/handover/01-product-requirements.md`);
   - what is real and what is stubbed, said openly;
   - unit economics, with measured numbers only (or "not measured yet");
   - how to try it (links, test steps).
   Offer a full version and a short version of each. Count characters with Python `len()` and label any cap as a precaution unless the dashboard shows one.
4. **Links.** Public repo, video link, deck if any, the deployed URL if the owner wants it shown. Check each link loads in a logged-out browser.
5. **Video checklist.** Length 1 to 2 minutes; voice clear; model labelled honestly; no private names; export format and size per the dashboard.
6. **Social (10%).** Draft a LinkedIn post that tags Google Cloud, YourStory and Hack2skill and uses #BuildwithGemini. Mark it DRAFT. The owner may prefer that colleagues do not see it. Ask before anything is posted.

## Output
Write `docs/SUBMISSION-PACK.md`. Tell the owner what is ready, what is missing, and what only he can do (login, upload, submit, post). Then wait.
