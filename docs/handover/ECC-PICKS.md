# ECC picks for Ship Gate

Everything Claude Code (ECC) is an open-source kit of agents, skills, commands, hooks and rules. Source: [github.com/affaan-m/ECC](https://github.com/affaan-m/ECC), MIT licence, Copyright (c) 2026 Affaan Mustafa. We read it at commit `4adeee6732a12d1540f49a4d50a38ce8c97f9a53` only. The licence text and attribution are in `.claude/ECC-LICENSE`, and every copied or adapted file has a header note with its upstream URL at that commit.

We did **not** install ECC. We copied or adapted the pieces below by hand. No ECC runtime, plugin or hook runner is in this repo. Some other repositories with ECC-like names exist. Nothing here came from them. Every file below was fetched from `affaan-m/ECC` at the pinned commit, and the licence file in this repo matches the upstream one. Nothing was included whose origin could not be confirmed.

Fit marks for **this** stack: Python FastAPI with uv and pytest, Vite React with `tsc`, Expo React Native (Android), Cloud Run. These differ from the marks made for an earlier, different project. For example, the FastAPI and Python reviewers were "skip" there and are "take" here.

## Included

| Piece | Type | Mark | Why it is here | Changes |
| --- | --- | --- | --- | --- |
| `planner` | agent | Take | Orders multi-file work before coding. Read-only. | Ship Gate file ownership and stack, with the fail-closed and no-history-rewrite rules. |
| `code-reviewer` | agent | Take | A review pass before each commit. | Ship Gate checklist added: secrets, gate fail-open, confirm not bound to the digest, model loosening policy, fake labelled as Gemini. |
| `fastapi-reviewer` | agent | Take | The backend is FastAPI. | Upstream body, plus a Ship Gate notes section (no auth by design, in-memory state, Gemini caps and timeouts, ship tool must re-hash). |
| `python-reviewer` | agent | Take | Backend is Python 3.11 or later. | Upstream body, plus short notes. |
| `security-reviewer` | agent | Take | The product is a security gate and has an open API. | Upstream body, plus notes: `process.env` means `os.environ`, `npm audit` for the two Node packages, gitleaks, prompt injection and digest binding. |
| `tdd-workflow` | skill | Take | 122 pytest tests exist. New behaviour gets a test first. | Commands changed to `uv run pytest`, console build and mobile typecheck. |
| `verification-loop` | skill | Take | One checklist before every push. | Ship Gate commands: pytest, `npm run build`, `npm run typecheck`, gitleaks, a post-deploy health check on `/api/v1/health`. |
| `strategic-compact`, `context-budget`, `context-and-decisions` | skills | Take | Four days, one long context. Facts go to `HANDOVER.md`. | Folded into one `context-saving` skill. |
| `ui-demo` | skill | Take | A demo video is the submission. | Upstream text unchanged below a "Ship Gate notes" section (console on `127.0.0.1:8742`, honest labels, Playwright installed outside the repo, no video committed). |
| `video-editing` | skill | Take | Cutting the 1 to 2 minute video. | Lean, ffmpeg only. The Remotion, ElevenLabs and fal parts are removed. |
| Hook `session:start` | hook | Take | Prints the first-read reminder. | Reduced to one echo (`.claude/hooks/session-start.sh`). |
| Hook `pre:compact` | hook | Take | Reminds you to write facts down before a compact. | One echo. |
| Hook `session:end:marker` | hook | Take | Same, at the end. | One echo. |
| Hook idea `pre:config-protection` | hook | Take (idea only) | Guards against a damaging command. | Rewritten from scratch as `pre-bash-guard.sh`. It blocks force-push, branch delete, `--no-verify`, `reset --hard`, `clean -f`, rebase, `commit --amend`, `filter-branch` and `gcloud projects delete`. It allows `uv`, `pytest`, `npm`, `gcloud` (including deploys, which `settings.json` makes ask), `curl` and `gitleaks`. |

Not from ECC (original to this project): `.claude/commands/` (`grill-idea`, `hackathon-fit`, `hack2skill-submission`, `verify`), `.claude/settings.json` and the root files.

## Maybe (read upstream before copying one file)

| Piece | Type | Use if |
| --- | --- | --- |
| `typescript-reviewer`, `react-reviewer` | agent | You do a large console or phone-app refactor. |
| `tdd-guide` | agent | You want a second TDD voice. `tdd-workflow` already covers it. |
| `security-review`, `security-scan`, `agent-security-hardening` | skill | You add Gemini tool use or a public API with auth. Read for prompt-injection ideas. |
| `api-design`, `backend-patterns` | skill | You redesign routes. Not needed now. |
| `cost-aware-llm-pipeline`, `prompt-caching-strategy` | skill | You push Gemini volume. Prices are still null. |
| `eval-harness`, `agent-eval` | skill | You build the reviewer eval set in doc 7, 7.4. Read first, copy only the part you need. |
| `react-patterns`, `react-testing`, `react-performance`, `typescript-patterns`, `frontend-patterns`, `frontend-a11y`, `accessibility`, `design-system` | skill | You polish the console. |
| `git-workflow`, `conventional-commit-review`, `github-ops` | skill | You want tidier commits. Never use it to rewrite history here. |
| `checkpoint`, `save-session`, `resume-session`, `plan`, `plan-prd` | command | You want session notes. `HANDOVER.md` already does it. |
| `python-testing`, `python-patterns`, `fastapi-patterns` | skill | Marked "skip" for the previous project. For Ship Gate they would be "maybe". They overlap with the agents above. Not copied, to stay lean. |
| `react-native-patterns` | skill | You build the native speech route (doc 8, Stage 1 step 3, Route B). Read upstream first. |

## Skip (wrong stack, wrong domain, or too heavy)

- Other-language reviewers and build resolvers (Go, Rust, C++, Java, Kotlin, Django, Rails, Laravel, Spring, Flutter and so on).
- `docker-patterns` and `deployment-patterns`: the repo has one small Dockerfile and one `gcloud run deploy` command. The runbook covers it.
- `e2e-testing` and `e2e-runner`: no end-to-end browser suite is planned. `ui-demo` is for recording.
- `continuous-learning`, `continuous-learning-v2`, `hookify*`, the plan-canvas pieces, and hook runtimes: these are built around hook runtimes or learning loops. Not needed for a four day sprint.
- `council-multi-model` and the multi-model commands: not read in detail. Skipped because Ship Gate should not call other model providers.
- `remotion-video-creation`, `manim-video`, `videodb`, short-video distribution: heavy or a posting tool. We cut with ffmpeg.
- The rules directory (all language rule packs): `CLAUDE.md` holds the rules in one short file.

## What to check if you add more

1. Fetch from `github.com/affaan-m/ECC` only, at a pinned commit, and read the file before copying.
2. Keep the licence header and an upstream URL in the file.
3. Run the name and secret checks in `CLAUDE.md` before you commit.
4. A hook must not block `uv`, `pytest`, `npm` or `gcloud`. Test it with `echo '{"tool_input":{"command":"uv run pytest"}}' | .claude/hooks/pre-bash-guard.sh` and expect exit 0.
