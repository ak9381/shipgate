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
import threading
import time
from datetime import datetime, timezone

from . import device_auth

TRIAL_TTL_S = 86400
_ID = re.compile(r"^trial-(\d{10})-([0-9a-f]{8})-([0-9a-f]{6})$")
_HANDLE = re.compile(r"[A-Za-z0-9-]{1,39}")
_REPO = re.compile(r"[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}")
_lock = threading.Lock()
# Global cap counter: in-process, resets on restart or scale-to-zero; meant for the single-instance finale service.
_issued: dict[str, int] = {}  # UTC day -> trials issued


class TrialCapReached(Exception):
    pass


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


def _max_per_day() -> int:
    from .limits import _env_int

    return _env_int("SHIPGATE_TRIAL_MAX_PER_DAY", 50)


def reset_counts() -> None:
    with _lock:
        _issued.clear()


def issue(handle: str, repo: str, now: float | None = None, owner: bool = False) -> dict:
    """A team id, its key and a pairing code for one repo. owner (the demo key) skips the daily cap.
    ValueError on bad input, TrialCapReached past the cap, RuntimeError when the server cannot sign (fail closed)."""
    from .limits import utc_day

    if not isinstance(handle, str) or not _HANDLE.fullmatch(handle):
        raise ValueError("handle must be a GitHub user name")
    if not isinstance(repo, str) or not _REPO.fullmatch(repo):
        raise ValueError("repo must be owner/name")
    now = time.time() if now is None else now
    day = utc_day(now)
    with _lock:
        if not owner and _issued.get(day, 0) >= _max_per_day():
            raise TrialCapReached("trial cap reached for today")
        team_id = new_team_id(repo, now)
        exp = int(team_id.split("-")[1])
        key = key_for(team_id, now)
        code = device_auth.issue_code_for(principal=handle, scope=team_id, exp_cap=exp, now=now)
        if not key or not code.get("ok"):
            raise RuntimeError("trials cannot be signed on this server")
        if not owner:
            _issued[day] = _issued.get(day, 0) + 1
    return {
        "team_id": team_id,
        "key": key,
        "code": code["code"],
        "principal": code["principal"],
        "repo": repo,
        "expires_at": datetime.fromtimestamp(exp, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "code_expires_in_s": code["expires_in_s"],
    }
