---
description: Score Ship Gate and the current build against the Build with Google Gemini rubric (use case 20, Gemini Enterprise 25, product quality 25, innovation and presentation 20, social 10), the PS 04 voice checklist, and the judge feedback. Writes a gap list to docs/HACKATHON-FIT.md.
argument-hint: "[optional focus: idea, build, video, social]"
disable-model-invocation: true
---

Score Ship Gate for Build with Google Gemini, PS 04 Open Innovation: Real-World Voice AI. Focus: $ARGUMENTS (if empty: idea, current build, video plan, social plan).

This command is original to this project. The official rules are summarised in `HACKATHON-RULES.md`. Re-read the official pages if the web is available (links are in that file). Do not invent rules, fields or limits. Mark anything you cannot verify as "check the dashboard".

You do not edit app code. You read the repo, run read-only checks (`uv run pytest`, `curl <SERVICE_URL>/api/v1/health`), and write `docs/HACKATHON-FIT.md`.

## 1. Eligibility and hard rules (pass, fail or unknown)
- A working prototype exists and the owner can run it (see `SETUP.md`).
- A demo video of 1 to 2 minutes is planned or done. Due Sun 6 Dec 2026, 11:59 PM IST.
- No employer or client data, code, names or logos anywhere in the repo, video or text.
- The model is labelled honestly everywhere (`fake-LLM` or `gemini`). No fake output captioned as Gemini.
- No invented numbers. Latency, cost and price values are measured or cited.
- Spend is inside the credit cap.

A fail here is a **blocker**.

## 2. The five criteria
Score each 1 to 10 with one line of evidence (path, URL, or "not built"). Use the organisers' words:
1. **Use case and business impact (20%).** Whether the problem is real and the solution would be adopted.
2. **Gemini Enterprise capability (25%).** Depth and correctness of Gemini Enterprise use, and the agentic design behind it. Be strict: is Gemini doing visible work, or is the stub doing it? Is the governance view real or `Gemini Enterprise-ready` only?
3. **Product quality and execution (25%).** Does the prototype work, how it is built, how complete the demo is.
4. **Innovation and presentation (20%).** Originality and clarity of the demo video.
5. **User generated content (10%).** Build-journey posts on social media, reach and engagement. Posts are the owner's call. Never post for him.

Weighted total = sum of (score x weight) / 10, as a percentage.

## 3. PS 04 voice checklist
Tick or flag each: live voice with turn-taking; at least one barge-in; more than one language or code-switched speech (Hinglish); at least one real backend action; visible latency (t0 to t4, p50 and p95, measured); unit economics with cited prices; 1 to 2 minute video.

## 4. The three judge asks
Live CI/CD pipeline test with measured voice latency; Gemini Enterprise governance and audit integration; clear unit economics. For each: done, partly, or not done, and the gap.

## 5. Output
Write `docs/HACKATHON-FIT.md` with: date (Asia/Calcutta), git head, eligibility table, scores and total, the checklist, the three asks, and a **gap list** ordered by score gain per hour (blockers first). Each gap gets a size (S, M, L) and whether it must land before the video. End with one paragraph: "If only three things get fixed before the deadline, they are...".

Then tell the owner the total and the top three gaps, and wait.
