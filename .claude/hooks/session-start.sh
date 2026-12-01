#!/usr/bin/env bash
# Lean SessionStart hook inspired by the ECC hook session:start
# (https://github.com/affaan-m/ECC, MIT, Copyright (c) 2026 Affaan Mustafa. See .claude/ECC-LICENSE).
# It only prints a reminder. No ECC runtime is installed.
echo "[shipgate] Read CLAUDE.md and HANDOVER.md first. Default SHIPGATE_LLM=fake. Run uv run pytest before each push. Write lasting facts to HANDOVER.md."
exit 0
