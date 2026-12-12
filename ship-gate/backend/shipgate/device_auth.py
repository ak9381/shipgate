"""Signed phone tokens. Off unless SHIPGATE_DEVICE_AUTH=1.

The owner proves the device key and gets a 6-digit pairing code for one approver (the console's Pair a phone
panel, scripts/mint_device_token.py or shipgate_connect.py --pair). The approver types it on the phone and the
phone trades it for a signed token, which it sends on every voice call. The server checks the HMAC and the
expiry, and the principal in the token becomes the speaker of every decision on that call. With the flag on,
the approver policy (CODEOWNERS) applies too, so only a listed owner can say go or widen.

One exception, in main.device_auth_guard: a built-in demo gate (services.is_demo_gate) ships nothing real.
An unpaired laptop may answer it over HTTP only, with no principal, and any paired phone may answer it. A paired
phone does not claim a demo session. The voice sockets still need a paired phone.

Fail closed: with the flag on and no key set, every token is refused.
Stop and pause stay open. They only ever make a release safer.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from collections.abc import Mapping

HEADER = "x-shipgate-device"
QUERY = "t"


def required() -> bool:
    return os.environ.get("SHIPGATE_DEVICE_AUTH") == "1"


def _key() -> bytes:
    return os.environ.get("SHIPGATE_DEVICE_KEY", "").strip().encode()


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def mint(principal: str, days: float = 30, now: float | None = None, key: bytes | None = None, scope: str = "", exp: float | None = None) -> str:
    """scope: a trial team id. A scoped token answers only that team's gates (main._paired). No scope, no "s" claim,
    so tokens minted before scopes existed verify unchanged. exp, when given, overrides days."""
    key = _key() if key is None else key
    if len(key) < 32:
        raise ValueError("SHIPGATE_DEVICE_KEY must be at least 32 bytes")
    name = principal.strip().lstrip("@").lower()
    if not name:
        raise ValueError("principal is empty")
    issued = time.time() if now is None else now
    claims = {"v": 1, "p": name, "iat": int(issued), "exp": int(issued + days * 86400 if exp is None else exp)}
    if scope:
        claims["s"] = scope
    body = _b64(json.dumps(claims, separators=(",", ":")).encode())
    mac = hmac.new(key, body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{mac}"


def verify(token: str, now: float | None = None) -> dict:
    """{"ok": bool, "principal": str, "reason": str} plus "scope" for a trial token. Never raises."""
    key = _key()
    if len(key) < 32:
        return {"ok": False, "principal": "", "reason": "device key is not set on the server"}
    token = (token or "").strip()
    body, _, mac = token.partition(".")
    if not body or not mac:
        return {"ok": False, "principal": "", "reason": "phone is not paired"}
    good = hmac.new(key, body.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(good.encode(), mac.encode("utf-8", "replace")):
        return {"ok": False, "principal": "", "reason": "phone token signature is wrong"}
    try:
        claims = json.loads(_unb64(body))
    except (ValueError, UnicodeDecodeError):
        return {"ok": False, "principal": "", "reason": "phone token is unreadable"}
    if not isinstance(claims, dict) or claims.get("v") != 1 or not claims.get("p") or not isinstance(claims.get("s", ""), str):
        return {"ok": False, "principal": "", "reason": "phone token is unreadable"}
    if int(claims.get("exp") or 0) < (time.time() if now is None else now):
        return {"ok": False, "principal": "", "reason": "phone token expired; pair again"}
    # "scope" only when set: owner tokens return the exact shape they always did (callers read .get("scope", "")).
    return {"ok": True, "principal": str(claims["p"]), "reason": "paired"} | ({"scope": claims["s"]} if claims.get("s") else {})


SUBPROTOCOL = "shipgate"
SUBPROTOCOL_TOKEN = "sgt."


def offered_subprotocol(headers: Mapping[str, str]) -> str | None:
    """The phone's sockets offer ["shipgate", "sgt.<token>"]. Accept with "shipgate" so the browser keeps the socket."""
    lowered = {str(k).lower(): v for k, v in headers.items()}
    offered = [p.strip() for p in str(lowered.get("sec-websocket-protocol") or "").split(",")]
    return SUBPROTOCOL if SUBPROTOCOL in offered else None


def token_from(headers: Mapping[str, str], query: Mapping[str, str] | None = None) -> str:
    """Header for HTTP; the socket subprotocol for websockets (never the URL, which lands in request logs).
    The ?t= query is still read for an older page, but the phone no longer sends it."""
    lowered = {str(k).lower(): v for k, v in headers.items()}
    for item in str(lowered.get("sec-websocket-protocol") or "").split(","):
        item = item.strip()
        if item.startswith(SUBPROTOCOL_TOKEN):
            return item[len(SUBPROTOCOL_TOKEN):]
    return str(lowered.get(HEADER) or (query or {}).get(QUERY) or "")


def check(headers: Mapping[str, str], query: Mapping[str, str] | None = None) -> dict:
    """With the flag off: ok, no principal. With it on: the token must verify."""
    if not required():
        return {"ok": True, "principal": "", "reason": "device auth off"}
    return verify(token_from(headers, query))


# Pairing codes. The Android app's deep links carry no fragment, so a long token cannot reach it by link.
# The owner proves the key (an HMAC over principal and time) and gets a 6-digit code that lives 10 minutes
# and works once. The approver types it on the phone; the phone trades it for its token. Codes live in
# memory, so a restart drops them; mint a new one.
CODE_TTL_S = 600
PROOF_SKEW_S = 120
MAX_FAILURES = 10  # wrong codes per 10 minutes from one client before that client is locked out
MAX_FAILURES_ALL = 200  # across all clients: a spray from many addresses gets at most 200 guesses per 10 minutes against a million codes

_codes: dict[str, tuple[str, float, str, float]] = {}  # code -> (principal, code expiry, scope, token exp cap)
_failures: dict[str, list[float]] = {}


def proof(principal: str, ts: int, key: bytes | None = None) -> str:
    key = _key() if key is None else key
    return hmac.new(key, f"pair-code.{principal.strip().lstrip('@').lower()}.{int(ts)}".encode(), hashlib.sha256).hexdigest()


def issue_code(principal: str, ts: int, given_proof: str, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    if len(_key()) < 32:
        return {"ok": False, "reason": "device key is not set on the server"}
    if abs(now - int(ts)) > PROOF_SKEW_S:
        return {"ok": False, "reason": "proof is too old; check the clock and try again"}
    if not hmac.compare_digest(proof(principal, ts).encode(), str(given_proof or "").encode("utf-8", "replace")):
        return {"ok": False, "reason": "proof is wrong"}
    return _store_code(principal, "", 0.0, now)


def issue_code_for(principal: str, scope: str, exp_cap: float, now: float | None = None) -> dict:
    """A code for a trial phone, with no owner proof. Only trial.issue calls it; it never gets its own route.
    The token it buys is scoped to the trial team and lives at most a day, and never past exp_cap."""
    now = time.time() if now is None else now
    if len(_key()) < 32:
        return {"ok": False, "reason": "device key is not set on the server"}
    if not scope:
        return {"ok": False, "reason": "scope is empty"}
    return _store_code(principal, scope, float(exp_cap), now)


def _store_code(principal: str, scope: str, exp_cap: float, now: float) -> dict:
    import secrets

    name = principal.strip().lstrip("@").lower()
    if not name:
        return {"ok": False, "reason": "principal is empty"}
    for code, entry in list(_codes.items()):
        if entry[1] < now:
            _codes.pop(code, None)
    code = f"{secrets.randbelow(10**6):06d}"
    _codes[code] = (name, now + CODE_TTL_S, scope, exp_cap)
    return {"ok": True, "code": code, "principal": name, "expires_in_s": CODE_TTL_S}


def redeem_code(code: str, now: float | None = None, client: str = "") -> dict:
    """Per-client lockout, so one address's wrong codes do not lock the owner out. The client is the last
    X-Forwarded-For hop (the address Cloud Run sees; main.device_pair). A global cap (MAX_FAILURES_ALL) still pauses
    all pairing for 10 minutes under a wide spray (independent review, 4 Dec 2026)."""
    now = time.time() if now is None else now
    for key in list(_failures):
        _failures[key] = [t for t in _failures[key] if t >= now - CODE_TTL_S]
        if not _failures[key]:
            del _failures[key]
    mine = _failures.get(client, [])
    if len(mine) >= MAX_FAILURES or sum(len(v) for v in _failures.values()) >= MAX_FAILURES_ALL:
        return {"ok": False, "reason": "too many wrong codes; wait 10 minutes"}
    entry = _codes.pop(str(code or "").strip(), None)
    if entry is None or entry[1] < now:
        _failures.setdefault(client, []).append(now)
        return {"ok": False, "reason": "code is wrong or expired"}
    principal, _expires, scope, exp_cap = entry
    if scope:
        token = mint(principal, now=now, scope=scope, exp=min(now + 86400, exp_cap))
    else:
        token = mint(principal, now=now)
    return {"ok": True, "principal": principal, "token": token, "scope": scope}


def reset_codes() -> None:
    _codes.clear()
    _failures.clear()
