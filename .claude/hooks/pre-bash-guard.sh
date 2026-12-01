#!/usr/bin/env bash
# Lean PreToolUse (Bash) guard, inspired by the ECC hook pre:config-protection
# (https://github.com/affaan-m/ECC, MIT, Copyright (c) 2026 Affaan Mustafa. See .claude/ECC-LICENSE).
# Blocks destructive git patterns and a few project-specific mistakes.
# It does NOT block uv, pytest, npm, gcloud (including deploys), curl or gitleaks. Those are what Ship Gate needs.
# gcloud run deploy is not in the allow list in settings.json, so Claude Code asks before each deploy.
# Reads the hook payload (JSON) from stdin. Never prints secrets.
payload=$(cat)
printf '%s' "$payload" | python3 -c '
import json, re, sys
raw = sys.stdin.read()
cmd = ""
try:
    data = json.loads(raw) if raw.strip() else {}
    cmd = (
        data.get("tool_input", {}).get("command")
        or data.get("command")
        or data.get("input", {}).get("command")
        or ""
    )
except Exception:
    cmd = ""
patterns = [
    (r"git\s+push\s+[^\n]*--force", "force-push is denied"),
    (r"git\s+push\s+(?:[^\n]*\s)?-f(\s|$)", "force-push is denied"),
    (r"git\s+push\s+[^\n]*--delete", "deleting a remote ref is denied"),
    (r"git\s+[^\n]*--no-verify", "--no-verify is denied"),
    (r"git\s+reset\s+[^\n]*--hard", "git reset --hard is denied"),
    (r"git\s+clean\s+[^\n]*-[a-zA-Z]*f", "git clean -f is denied"),
    (r"git\s+rebase\b", "rebase rewrites history and is denied"),
    (r"git\s+commit\s+[^\n]*--amend", "amend rewrites history and is denied"),
    (r"git\s+filter-(branch|repo)", "history rewrite is denied"),
    (r"gcloud\s+projects\s+delete", "deleting the GCP project is denied"),
]
for pat, msg in patterns:
    if re.search(pat, cmd):
        sys.stderr.write(f"[shipgate] blocked: {msg}. Ask the owner if you really need a recovery path.\n")
        sys.exit(2)
sys.exit(0)
'
