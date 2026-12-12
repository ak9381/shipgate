"""Stateless 24 h trial team ids and keys. Off unless SHIPGATE_TRIAL=1.

The id carries its own expiry and a hash of the repo it is for. The key is an HMAC of the id under the device
key, so nothing is stored and the key is never logged. Editing the expiry changes the id, so the old key no
longer fits. SHIPGATE_TRIAL_DENY (comma-separated ids) revokes an id early. Fail closed: "" means no key.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import time

from . import device_auth

TRIAL_TTL_S = 86400
_ID = re.compile(r"^trial-(\d{10})-([0-9a-f]{8})-([0-9a-f]{6})$")


def enabled() -> bool:
    return os.environ.get("SHIPGATE_TRIAL") == "1"


def _repo8(repo: str) -> str:
    return hashlib.sha256(repo.strip().lower().encode()).hexdigest()[:8]


def new_team_id(repo: str, now: float) -> str:
    return f"trial-{int(now + TRIAL_TTL_S)}-{_repo8(repo)}-{secrets.token_hex(3)}"


def key_for(team_id: str, now: float | None = None) -> str:
    m = _ID.fullmatch(team_id or "")
    key = device_auth._key()
    if not enabled() or not m or len(key) < 32:
        return ""
    if int(m.group(1)) < (time.time() if now is None else now):
        return ""
    if team_id in {d.strip() for d in os.environ.get("SHIPGATE_TRIAL_DENY", "").split(",")}:
        return ""
    return hmac.new(key, f"trial-key.{team_id}".encode(), hashlib.sha256).hexdigest()


def repo_matches(team_id: str, repo: str) -> bool:
    m = _ID.fullmatch(team_id or "")
    return enabled() and bool(m) and hmac.compare_digest(m.group(2), _repo8(repo))
