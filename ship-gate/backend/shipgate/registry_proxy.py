"""npm and PyPI registry proxy on the gate. This file holds the laptop token check.

The token is sgr1.<team>.<laptop>.<hex>, where hex = HMAC-SHA256(team key, "registry|<team>|<laptop>").
The team key comes from main._team_key (team keys and trial keys), or SHIPGATE_CI_HMAC_SECRET for team
"shared", so .npmrc and pip.conf never hold the signing key. npm sends it as a Bearer token; pip sends it as
the Basic auth password. SHIPGATE_REGISTRY_DENY (comma list of team.laptop) revokes one laptop.
Every refusal raises Unauthorized with one fixed message: the token is never logged or echoed.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import os
import re
from collections.abc import Callable, Mapping

PREFIX = "sgr1"
REFUSED = "fail closed: registry token missing or not valid"
LAPTOP = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,39}$")


class Unauthorized(Exception):
    def __init__(self) -> None:
        super().__init__(REFUSED)


def _sign(team: str, laptop: str, key: str) -> str:
    return hmac.new(key.encode(), f"registry|{team}|{laptop}".encode(), hashlib.sha256).hexdigest()


def token_for(team: str, laptop: str, key: str) -> str:
    """ValueError when the team, laptop or key cannot make a token that caller would accept."""
    if not team or "." in team or not LAPTOP.fullmatch(laptop or "") or not key:
        raise ValueError("cannot make a registry token for this team and laptop")
    return f"{PREFIX}.{team}.{laptop}.{_sign(team, laptop, key)}"


def _token(headers: Mapping[str, str]) -> str:
    raw = str(headers.get("authorization") or headers.get("Authorization") or "").strip()
    scheme, _, value = raw.partition(" ")
    value = value.strip()
    if scheme.lower() == "bearer":
        return value
    if scheme.lower() == "basic":
        try:
            decoded = base64.b64decode(value, validate=True).decode("utf-8")
        except (binascii.Error, ValueError):
            raise Unauthorized() from None
        return decoded.partition(":")[2]
    raise Unauthorized()


def _denied(team: str, laptop: str) -> bool:
    return f"{team}.{laptop}" in {d.strip() for d in os.environ.get("SHIPGATE_REGISTRY_DENY", "").split(",")}


def caller(headers: Mapping[str, str], team_key: Callable[[str], str]) -> tuple[str, str]:
    """(gate_team, laptop) for a valid token. gate_team is "" for the shared CI team."""
    parts = _token(headers).split(".")
    if len(parts) != 4 or parts[0] != PREFIX:
        raise Unauthorized()
    _prefix, team, laptop, sent = parts
    if not team or not LAPTOP.fullmatch(laptop) or _denied(team, laptop):
        raise Unauthorized()
    key = (os.environ.get("SHIPGATE_CI_HMAC_SECRET") or "").strip() if team == "shared" else team_key(team)
    if not key or not hmac.compare_digest(sent.encode(), _sign(team, laptop, key).encode()):
        raise Unauthorized()
    return ("" if team == "shared" else team), laptop
