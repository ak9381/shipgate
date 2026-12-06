"""Setup page checks: is the phone online, does the repo use the gate action, has CI called us.

Memory only (one Cloud Run instance; a restart clears hellos and pings, and a live gate still counts for CI).
Fail closed: unknown, error, timeout or a GitHub 403/429 is never green. GitHub trouble is "unknown" (amber).
Every outbound GitHub call is behind SHIPGATE_SETUP_GITHUB=1. No secret is read, stored or returned here.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

REPO_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}$")
# Case-insensitive, with an optional quote: GitHub accepts both (review 6 Dec 2026, M5).
USES_LINE = re.compile(r"(?:-\s*)?uses:\s*[\"']?ak9381/shipgate/ship-gate/gate-action@", re.IGNORECASE)
HELLO_WINDOW_S = 15 * 60
MAX_FILES = 10
MAX_BYTES = 256 * 1024
TIMEOUT_S = 5
PASS_TTL_S = 3600
OTHER_TTL_S = 60
GITHUB_PER_HOUR = 50
CLIENT_NEW_PER_HOUR = 20  # new repo lookups per address per hour; the global GitHub cap above still holds
TOTAL_TIME_S = 8.0
_clock = time.monotonic

_lock = threading.Lock()
_hellos: dict[str, float] = {}
_pings: dict[str, float] = {}
_cache: dict[str, tuple[float, dict]] = {}
_github_calls: list[float] = []
_client_checks: dict[str, list[float]] = {}


def reset() -> None:
    with _lock:
        _hellos.clear()
        _pings.clear()
        _cache.clear()
        _github_calls.clear()
        _client_checks.clear()


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()


def _name(principal: str) -> str:
    return str(principal or "").strip().lstrip("@").lower()


# Phone


def record_phone_hello(principal: str, now: float | None = None) -> None:
    with _lock:
        _hellos[_name(principal)] = time.time() if now is None else now


def phone_status(principal: str, now: float | None = None) -> dict:
    from shipgate import device_auth

    if not device_auth.required():
        return {"state": "off", "label": "pairing is off on this server", "last_seen": None}
    seen = _hellos.get(_name(principal))
    now = time.time() if now is None else now
    if seen is not None and 0 <= now - seen <= HELLO_WINDOW_S:
        return {"state": "ok", "label": "phone is online", "last_seen": seen}
    if seen is not None:
        return {"state": "waiting", "label": "phone was last seen more than 15 minutes ago", "last_seen": seen}
    return {"state": "waiting", "label": "waiting for the phone to say hello", "last_seen": None}


# CI


def record_ci_ping(repo: str, now: float | None = None) -> None:
    with _lock:
        _pings[repo.lower()] = time.time() if now is None else now


def ci_status(repo: str) -> dict:
    from shipgate.store import store

    key = repo.lower()
    run_url = re.compile(rf"https://github\.com/{re.escape(key)}/actions/runs/[0-9]{{1,20}}", re.IGNORECASE)
    seen: list[datetime] = []
    ping = _pings.get(key)
    if ping is not None:
        seen.append(datetime.fromtimestamp(ping, tz=timezone.utc))
    for gate in store.list_gates():
        if gate.kind != "ci":
            continue
        url = str((gate.ci or {}).get("run_url") or "")
        if run_url.fullmatch(url):
            try:
                when = datetime.fromisoformat(gate.created_at)
                seen.append(when if when.tzinfo else when.replace(tzinfo=timezone.utc))
            except ValueError:
                seen.append(datetime.fromtimestamp(0, tz=timezone.utc))
    if not seen:
        return {"state": "waiting", "label": "no signed call from CI yet", "last_signed": None}
    return {"state": "ok", "label": "CI has made a signed call", "last_signed": max(seen).isoformat()}


# Repo


def _default_fetch(url: str) -> tuple[int, str]:
    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None

    if not url.startswith(("https://api.github.com/", "https://raw.githubusercontent.com/")):
        return 0, ""
    opener = urllib.request.build_opener(_NoRedirect)
    req = urllib.request.Request(url, headers={"User-Agent": "shipgate-setup-check", "Accept": "application/vnd.github+json"})
    try:
        with opener.open(req, timeout=TIMEOUT_S) as resp:
            return resp.status, resp.read(MAX_BYTES + 1).decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, ""


def _result(state: str, label: str) -> dict:
    return {"state": state, "label": label}


class _Unknown(Exception):
    pass


def _budget(now: float) -> None:
    with _lock:
        _github_calls[:] = [t for t in _github_calls if t > now - 3600]
        if len(_github_calls) >= GITHUB_PER_HOUR:
            raise _Unknown("hourly GitHub cap")
        _github_calls.append(now)


def _check(repo: str, fetch, now: float) -> dict:
    deadline = _clock() + TOTAL_TIME_S

    def call(url: str) -> tuple[int, str]:
        if _clock() > deadline:
            raise _Unknown("took too long")
        _budget(now)
        try:
            return fetch(url)
        except Exception:
            raise _Unknown("fetch failed") from None

    status, text = call(f"https://api.github.com/repos/{repo}/contents/.github/workflows")
    if status == 404:
        return _result("missing", "no workflows found; the repo may be private (can't read it publicly; use the CI test)")
    if status != 200:
        raise _Unknown(f"listing {status}")
    try:
        listing = json.loads(text)
    except ValueError:
        raise _Unknown("listing unreadable") from None
    if not isinstance(listing, list):
        raise _Unknown("listing unreadable")
    paths = []
    for item in listing:
        if not isinstance(item, dict) or item.get("type") != "file":
            continue
        name = str(item.get("name") or "")
        if name.lower().endswith((".yml", ".yaml")) and re.fullmatch(r"[A-Za-z0-9._-]{1,100}", name):
            paths.append(f".github/workflows/{name}")
    # Likely names first, so ten other workflows cannot hide the gate's file (review 6 Dec 2026, M3).
    paths.sort(key=lambda p: not any(word in p.rsplit("/", 1)[-1].lower() for word in ("ship", "gate", "release")))
    skipped = False
    for path in paths[:MAX_FILES]:
        status, body = call(f"https://raw.githubusercontent.com/{repo}/HEAD/{path}")
        if status != 200:
            skipped = True
            continue
        if len(body) > MAX_BYTES:
            continue
        for line in body.splitlines():
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            if USES_LINE.match(stripped):
                return _result("ok", "a workflow uses the Ship Gate action")
    if skipped:
        # A file could not be read (429, 5xx, 404 after listing): not found would be a guess (review 6 Dec 2026, M4).
        raise _Unknown("a workflow file could not be read")
    return _result("missing", "no workflow uses the Ship Gate action yet")


def repo_status(repo: str, fetch=None, now: float | None = None, client: str = "") -> dict:
    repo = str(repo or "")
    if not REPO_RE.fullmatch(repo):
        return _result("invalid", "repo must look like owner/name")
    if os.environ.get("SHIPGATE_SETUP_GITHUB") != "1":
        return _result("off", "repo check is off on this server")
    now = time.time() if now is None else now
    key = repo.lower()
    hit = _cache.get(key)
    if hit and hit[0] > now:
        return dict(hit[1])
    with _lock:
        mine = [t for t in _client_checks.get(client, []) if t > now - 3600]
        if len(mine) >= CLIENT_NEW_PER_HOUR:
            _client_checks[client] = mine
            return _result("unknown", "too many repo checks from here, try again later")
        mine.append(now)
        _client_checks[client] = mine
        if len(_client_checks) > 2000:
            _client_checks.clear()
    try:
        out = _check(repo, fetch or _default_fetch, now)
    except _Unknown:
        out = _result("unknown", "could not check right now")
    # The console shows "checked <time>" from this (review 6 Dec 2026, M12). A cached answer keeps its own time.
    out["last_checked"] = now
    ttl = PASS_TTL_S if out["state"] == "ok" else OTHER_TTL_S
    with _lock:
        if len(_cache) > 500:
            _cache.clear()
        _cache[key] = (now + ttl, out)
    return dict(out)
