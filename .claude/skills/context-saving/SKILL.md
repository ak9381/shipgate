---
name: context-saving
description: Keep the context window small and write anything that must last into repo files. Use at session start, before /compact or /clear, in a long session, or when switching task.
---

<!--
  Lean combination of the ECC skills strategic-compact, context-budget and context-and-decisions,
  from https://github.com/affaan-m/ECC (commit 4adeee6732a12d1540f49a4d50a38ce8c97f9a53).
  MIT Licence, Copyright (c) 2026 Affaan Mustafa. See .claude/ECC-LICENSE.
  ECC's line: "Optimize the context window. Persist everything else."
-->

# Context saving

## Persist first
Durable facts go in the repo, not the chat:
- `HANDOVER.md`: current state, what works, what is stubbed, known bugs, open decisions.
- `docs/handover/08-build-plan-and-runbook.md`: what is left and in which order. Tick items off.
- `docs/handover/DECISIONS.md`: one line per decision that is not obvious. Create it when you need it.

Before `/compact` or `/clear`, update those files if anything changed. The session hooks print a reminder.

## Tips
- Read docs on demand. Do not paste whole files into the chat.
- `/clear` between unrelated tasks. `/compact` when a long task is half done.
- Compact at a natural break: after a milestone is pushed, not in the middle of a failing test.
- Do not write notes to shadow paths outside the repo.
- Keep `CLAUDE.md` short. Put detail in `docs/handover/`.
