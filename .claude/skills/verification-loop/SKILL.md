---
name: verification-loop
description: Before a push, actually run tests, types, build, secret scan and the public-name check, then report PASS or FAIL. Use before every push and after every deploy.
---

<!--
  Lean adaptation of skills/verification-loop from Everything Claude Code (ECC),
  https://github.com/affaan-m/ECC/blob/4adeee6732a12d1540f49a4d50a38ce8c97f9a53/skills/verification-loop/SKILL.md
  MIT Licence, Copyright (c) 2026 Affaan Mustafa. See .claude/ECC-LICENSE.
  Replaced the generic checks with this repo's commands and added a deploy check.
-->

# Verification loop

Run the commands. Do not claim a pass you did not just see. Use `set -o pipefail`.

1. **Backend tests.** `cd ship-gate/backend && uv run pytest`. Expect 122 passed at handover. Record the count.
2. **Console build.** `cd ship-gate/packages/web-console && npm ci && npm run build` (runs `tsc -b` then Vite). Lint with `npm run lint`.
3. **Phone types.** `cd ship-gate/packages/mobile-expo && npm ci && npm run typecheck`.
4. **Secrets.** `gitleaks detect --source . --no-banner` (install gitleaks if missing). Then read `git diff --stat` for stray files.
5. **Public text check.** The repo is public. Grep your diff for anything that names an employer, a client, a person, an email address, a billing id or a credit code. Keep the list of banned names outside the repo.
6. **Diff review.** Unintended edits, weakened tests, a new paid call, a new route with no test.
7. **After a deploy only.** `curl -s <SERVICE_URL>/api/v1/health` returns `"ok": true` and the expected `llm` value. Check `gcloud run services describe` for the revision you meant to ship. Passing locally does not prove the deployed revision.

```
VERIFICATION REPORT
Backend tests: PASS/FAIL (N passed)
Console build: PASS/FAIL
Phone types:   PASS/FAIL
Secrets:       PASS/FAIL
Public text:   PASS/FAIL
Diff:          N files, notes
Deploy:        VERIFIED / NOT PERFORMED
Overall:       READY / NOT READY
Issues:
1. ...
```
