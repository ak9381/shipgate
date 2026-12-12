"""Per-client rate limits and global daily spend caps. In memory, one process, no new dependency.

The service runs as one Cloud Run instance, so process memory is the whole picture. A restart
clears the per-client buckets; the global daily caps also restart, which is why they are small.

Rules:
- Each limited route belongs to a bucket. A bucket has a short window (token bucket that refills
  steadily) and a UTC-day count. Either one empty means 429 with a plain message.
- The client is the X-Forwarded-For hop that Cloud Run's front end adds (the rightmost one). Phone pairing
  (/api/v1/devices/pair) keys its wrong-code lockout on the same hop.
  Hops to the left of it are written by the caller and can be faked, so they are not used.
- A request with no X-Forwarded-For from loopback (local dev, tests) is not limited per client.
  Global daily caps still apply to it.
- X-Shipgate-Demo-Key equal to SHIPGATE_DEMO_KEY skips the per-client limits (for recording).
  The key is never logged and never returned. Global daily caps still apply.
- The fixture bit flip needs the demo key whenever SHIPGATE_DEMO_KEY is set.
"""

from __future__ import annotations

import hmac
import os
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone

DEMO_HEADER = "x-shipgate-demo-key"
LOOPBACK = {None, "", "127.0.0.1", "::1", "localhost", "testclient"}


@dataclass(frozen=True)
class Rule:
    name: str
    per_window: int
    window_s: float
    per_day: int
    message: str


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return max(0, int(raw))
    except ValueError:
        return default


def rules() -> dict[str, Rule]:
    """Read on each call so tests and deploys can change them with env vars."""
    return {
        "mutate": Rule(
            "mutate",
            _env_int("SHIPGATE_RL_MUTATE_PER_MIN", 6),
            60.0,
            _env_int("SHIPGATE_RL_MUTATE_PER_DAY", 60),
            "Too many gate requests from this address. Wait a minute and try again.",
        ),
        "gate": Rule(
            "gate",
            _env_int("SHIPGATE_RL_GATE_PER_MIN", 20),
            60.0,
            _env_int("SHIPGATE_RL_GATE_PER_DAY", 300),
            "Too many gate actions from this address. Wait a minute and try again.",
        ),
        "voice": Rule(
            "voice",
            _env_int("SHIPGATE_RL_VOICE_PER_MIN", 30),
            60.0,
            _env_int("SHIPGATE_RL_VOICE_PER_DAY", 600),
            "Too many voice messages from this address. Wait a minute and try again.",
        ),
        "sandbox": Rule(
            "sandbox",
            _env_int("SHIPGATE_RL_SANDBOX_PER_MIN", 120),
            60.0,
            _env_int("SHIPGATE_RL_SANDBOX_PER_DAY", 3000),
            "Too many sandbox posts from this address. Wait a minute and try again.",
        ),
        "setup": Rule(
            "setup",
            _env_int("SHIPGATE_RL_SETUP_PER_MIN", 30),
            60.0,
            _env_int("SHIPGATE_RL_SETUP_PER_DAY", 1000),
            "Too many setup checks from this address. Wait a minute and try again.",
        ),
        "live": Rule(
            "live",
            _env_int("SHIPGATE_RL_LIVE_PER_10MIN", 3),
            600.0,
            _env_int("SHIPGATE_RL_LIVE_PER_DAY", 20),
            "Live voice limit reached for this address. Still held. The phone uses browser speech.",
        ),
        "trial": Rule(
            "trial",
            _env_int("SHIPGATE_RL_TRIAL_PER_10MIN", 3),
            600.0,
            _env_int("SHIPGATE_RL_TRIAL_PER_DAY", 10),
            "Too many trial keys from this address. Try again later.",
        ),
        "registry": Rule(
            "registry",
            _env_int("SHIPGATE_RL_REGISTRY_PER_MIN", 600),
            60.0,
            _env_int("SHIPGATE_RL_REGISTRY_PER_DAY", 20000),
            "Too many registry requests from this address. Wait a minute and try again.",
        ),
    }


# Which HTTP routes count against which bucket. Only POST is limited, plus the registry proxy reads below.
ROUTES: list[tuple[re.Pattern, str]] = [
    (re.compile(r"^/api/v1/(talk|preinstall|install/check|ci/webhook|cloud-deploy/notification|break-glass)$"), "mutate"),
    (re.compile(r"^/api/v1/metrics/latency/bench$"), "mutate"),
    (re.compile(r"^/api/v1/gates/[^/]+/investigate$"), "mutate"),
    (re.compile(r"^/api/v1/gates/[^/]+/(stop|pause|rollout/health|fleet/report|shields/offer|shields/retire|tools/ship|tools/widen|install/installed|install/recheck)$"), "gate"),
    (re.compile(r"^/api/v1/voice/[^/]+/(utterance|silence)$"), "voice"),
    (re.compile(r"^/api/v1/gates/[^/]+/sandbox-(events|report)$"), "sandbox"),
    (re.compile(r"^/api/v1/setup/(phone-hello|ci-ping)$"), "setup"),
    (re.compile(r"^/api/v1/devices/(pair|code)$"), "setup"),
    (re.compile(r"^/api/v1/laptops/heartbeat$"), "setup"),
    (re.compile(r"^/api/v1/trial$"), "trial"),
]
FIXTURE_FLIP = re.compile(r"^/api/v1/gates/[^/]+/fixture/flip-artefact-bit$")


def bucket_for(method: str, path: str) -> str | None:
    if method.upper() == "GET" and path == "/api/v1/setup/status":
        return "setup"
    # GET is the proxy read and POST the burst preflight. FastAPI's @app.get answers HEAD with 405; HEAD is listed
    # anyway so a HEAD route added later never skips the limit.
    if method.upper() in ("GET", "HEAD", "POST") and path.startswith("/registry/"):
        return "registry"
    if method.upper() != "POST":
        return None
    for pattern, name in ROUTES:
        if pattern.match(path):
            return name
    return None


# Client identity


def client_ip(headers, peer: str | None) -> tuple[str, bool]:
    """(address, forwarded). Uses the rightmost X-Forwarded-For hop when present."""
    raw = headers.get("x-forwarded-for") if headers is not None else None
    if raw:
        hops = [hop.strip() for hop in str(raw).split(",") if hop.strip()]
        if hops:
            return hops[-1], True
    return (peer or ""), False


def exempt_peer(headers, peer: str | None) -> bool:
    """Local dev and tests: loopback peer with no forwarding header."""
    address, forwarded = client_ip(headers, peer)
    return not forwarded and address in LOOPBACK


def demo_key_set() -> bool:
    return bool(os.environ.get("SHIPGATE_DEMO_KEY", "").strip())


def demo_key_ok(headers) -> bool:
    """True only when SHIPGATE_DEMO_KEY is set and the header matches it exactly. Never logged."""
    key = os.environ.get("SHIPGATE_DEMO_KEY", "").strip()
    if not key or headers is None:
        return False
    sent = str(headers.get(DEMO_HEADER) or "").strip()
    return bool(sent) and hmac.compare_digest(sent.encode(), key.encode())


# Buckets


def utc_day(now: float | None = None) -> str:
    return datetime.fromtimestamp(time.time() if now is None else now, tz=timezone.utc).strftime("%Y-%m-%d")


class Limiter:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._tokens: dict[tuple[str, str], tuple[float, float]] = {}
        self._days: dict[tuple[str, str], tuple[str, int]] = {}

    def reset(self) -> None:
        with self._lock:
            self._tokens.clear()
            self._days.clear()

    def take(self, bucket: str, client: str, now: float | None = None) -> tuple[bool, str, float]:
        """(allowed, message, retry_after_seconds). Takes one token when allowed."""
        rule = rules()[bucket]
        moment = time.monotonic() if now is None else now
        wall = time.time() if now is None else now
        key = (bucket, client)
        with self._lock:
            day = utc_day(wall)
            seen_day, used = self._days.get(key, (day, 0))
            if seen_day != day:
                used = 0
            if used >= rule.per_day:
                return False, rule.message + " Daily limit reached for this address.", _seconds_to_midnight(wall)
            capacity = float(rule.per_window)
            rate = capacity / rule.window_s if rule.window_s > 0 else 0.0
            tokens, last = self._tokens.get(key, (capacity, moment))
            tokens = min(capacity, tokens + max(0.0, moment - last) * rate)
            if tokens < 1.0:
                wait = (1.0 - tokens) / rate if rate > 0 else rule.window_s
                self._tokens[key] = (tokens, moment)
                return False, rule.message, round(wait, 1)
            self._tokens[key] = (tokens - 1.0, moment)
            self._days[key] = (day, used + 1)
            return True, "", 0.0


def _seconds_to_midnight(now: float) -> float:
    return float(86400 - int(now) % 86400)


limiter = Limiter()


def check(bucket: str, headers, peer: str | None) -> tuple[bool, str, float]:
    """Per-client check used by the middleware and the websockets."""
    if demo_key_ok(headers) or exempt_peer(headers, peer):
        return True, "", 0.0
    address, _ = client_ip(headers, peer)
    return limiter.take(bucket, address or "unknown")


def public_limits() -> dict:
    """Numbers only. No key, no address."""
    return {
        name: {"per_window": rule.per_window, "window_seconds": int(rule.window_s), "per_day": rule.per_day}
        for name, rule in rules().items()
    } | {
        "client": "rightmost X-Forwarded-For hop",
        "demo_key_configured": demo_key_set(),
        "fixture_flip_needs_demo_key": demo_key_set(),
    }


class RateLimitMiddleware:
    """Pure ASGI. Limits the POST routes listed in ROUTES, GET /api/v1/setup/status and /registry/ reads. Websockets check their own buckets."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http":
            bucket = bucket_for(scope.get("method", ""), scope.get("path", ""))
            if bucket:
                from starlette.datastructures import Headers
                from starlette.responses import JSONResponse

                headers = Headers(scope=scope)
                peer = (scope.get("client") or (None,))[0]
                allowed, message, retry = check(bucket, headers, peer)
                if not allowed:
                    response = JSONResponse(
                        status_code=429,
                        content={"detail": message, "limit": bucket, "retry_after_seconds": retry, "fail_closed": True},
                        headers={"Retry-After": str(max(1, int(retry + 0.999)))},
                    )
                    await response(scope, receive, send)
                    return
        await self.app(scope, receive, send)
