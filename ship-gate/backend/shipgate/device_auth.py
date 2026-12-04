"""Signed phone tokens. Off unless SHIPGATE_DEVICE_AUTH=1.

The owner mints a token for one approver (scripts/mint_device_token.py) and opens the pairing link on
their phone once. The phone sends the token on every voice call. The server checks the HMAC and the
expiry, and the principal in the token becomes the speaker of every decision on that call. With the
flag on, the approver policy (CODEOWNERS) applies too, so only a listed owner can say go or widen.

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
    return os.environ.get("SHIPGATE_DEVICE_KEY", "").encode()


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def mint(principal: str, days: float = 30, now: float | None = None, key: bytes | None = None) -> str:
    key = _key() if key is None else key
    if len(key) < 32:
        raise ValueError("SHIPGATE_DEVICE_KEY must be at least 32 bytes")
    name = principal.strip().lstrip("@").lower()
    if not name:
        raise ValueError("principal is empty")
    issued = time.time() if now is None else now
    body = _b64(json.dumps({"v": 1, "p": name, "iat": int(issued), "exp": int(issued + days * 86400)}, separators=(",", ":")).encode())
    mac = hmac.new(key, body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{mac}"


def verify(token: str, now: float | None = None) -> dict:
    """{"ok": bool, "principal": str, "reason": str}. Never raises."""
    key = _key()
    if len(key) < 32:
        return {"ok": False, "principal": "", "reason": "device key is not set on the server"}
    token = (token or "").strip()
    body, _, mac = token.partition(".")
    if not body or not mac:
        return {"ok": False, "principal": "", "reason": "phone is not paired"}
    good = hmac.new(key, body.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(good, mac):
        return {"ok": False, "principal": "", "reason": "phone token signature is wrong"}
    try:
        claims = json.loads(_unb64(body))
    except (ValueError, UnicodeDecodeError):
        return {"ok": False, "principal": "", "reason": "phone token is unreadable"}
    if claims.get("v") != 1 or not claims.get("p"):
        return {"ok": False, "principal": "", "reason": "phone token is unreadable"}
    if int(claims.get("exp") or 0) < (time.time() if now is None else now):
        return {"ok": False, "principal": "", "reason": "phone token expired; pair again"}
    return {"ok": True, "principal": str(claims["p"]), "reason": "paired"}


def token_from(headers: Mapping[str, str], query: Mapping[str, str] | None = None) -> str:
    lowered = {str(k).lower(): v for k, v in headers.items()}
    return str(lowered.get(HEADER) or (query or {}).get(QUERY) or "")


def check(headers: Mapping[str, str], query: Mapping[str, str] | None = None) -> dict:
    """With the flag off: ok, no principal. With it on: the token must verify."""
    if not required():
        return {"ok": True, "principal": "", "reason": "device auth off"}
    return verify(token_from(headers, query))
