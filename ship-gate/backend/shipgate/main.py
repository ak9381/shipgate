"""Ship Gate HTTP and websocket API."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

import hashlib
import hmac
import json
import os
import re
import time

from fastapi import Body, Depends, FastAPI, Header, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pathlib import Path
from pydantic import BaseModel, Field, field_validator

from shipgate import engine, state_store, trial
from shipgate.config import advisory_mode, llm_mode, provider_label
from shipgate.limits import RateLimitMiddleware
from shipgate.llm import startup_banner
from shipgate.preinstall import DEP_NAME
from shipgate.store import store
from shipgate.tools import adk_registration, agent_runtime

log = logging.getLogger("shipgate")


@asynccontextmanager
async def lifespan(app: FastAPI):
    store.loop = asyncio.get_running_loop()
    # Memory mode reads the local audit file. SHIPGATE_STATE=firestore rebuilds saved state first.
    store.load_state()
    store.start_watcher()
    from shipgate import evidence_snapshot

    snapshot = evidence_snapshot.reload()
    log.warning("evidence snapshot=%s", snapshot["served_from"] if snapshot else "none")
    log.warning("%s", startup_banner())
    log.warning("advisory_mode=%s tools=%s", advisory_mode(), adk_registration()["mode"])
    import threading

    from shipgate import llm as _llm

    threading.Thread(target=_llm.warm_now, daemon=True, name="gemini-warmup").start()
    yield
    store.stop_watcher()
    if store.persist is not None:
        # Cloud Run gives a few seconds after SIGTERM; drain queued Firestore writes within them.
        store.persist.flush(timeout=3.0)


app = FastAPI(title="Ship Gate", version="0.1.0", lifespan=lifespan)


@app.exception_handler(state_store.AuditRefused)
def audit_refused(_request: Request, exc: state_store.AuditRefused) -> JSONResponse:
    # Fail closed: a decision that cannot be audited is undone before this is raised (engine._audit_decision).
    log.error("audit refused: %s", exc)
    return JSONResponse(status_code=503, content={"detail": "audit unavailable; nothing changed", "reason": str(exc)})
# Rate limits sit inside CORS, so a 429 still carries the CORS headers the browser needs to read it.
app.add_middleware(RateLimitMiddleware)
# CORS is open on purpose: the API keeps no cookies and allow_credentials is off, so another origin cannot
# borrow a session. The phone token is sent in a header by the phone page only. Tighten allow_origins to the
# service origin before any real use.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")


def _paired(session_id: str, headers, query) -> dict:
    """SHIPGATE_DEVICE_AUTH=1: the phone's signed token must verify. Its principal becomes the session's speaker."""
    from shipgate import device_auth

    result = device_auth.check(headers, query)
    if result["ok"] and result.get("scope"):
        # A trial phone answers only gates its own trial team opened, checked before any principal is set.
        from shipgate.services import is_demo_gate

        session = store.get_session(session_id)
        gate = store.get_gate(session.gate_id) if session is not None else None
        if gate is not None and is_demo_gate(gate):
            return result | {"principal": ""}  # like an unpaired laptop on the demo: no principal
        if gate is None or getattr(gate, "team", "") != result["scope"]:
            return {"ok": False, "principal": "", "reason": "this phone is paired for a trial repo only"}
    if result["ok"] and result["principal"]:
        session = store.get_session(session_id)
        if session is not None:
            from shipgate.services import is_demo_gate

            # A paired phone does not claim a built-in demo gate (review 6 Dec 2026, I1). An unpinned /phone
            # opens the socket of any ringing gate; claiming a visitor's demo locked their laptop answer out.
            if not is_demo_gate(store.get_gate(session.gate_id)):
                session.principal = result["principal"]
    return result


@app.post("/api/v1/devices/code")
def device_code(body: dict = Body(default_factory=dict)) -> JSONResponse:
    """Owner only: an HMAC proof over principal and time, made with SHIPGATE_DEVICE_KEY, buys a 6-digit pairing code."""
    from shipgate import device_auth

    if not device_auth.required():
        return JSONResponse(status_code=404, content={"ok": False, "reason": "pairing is off"})
    try:
        ts = int(body.get("ts") or 0)
    except (TypeError, ValueError):
        ts = 0
    result = device_auth.issue_code(str(body.get("principal") or ""), ts, str(body.get("proof") or ""))
    return JSONResponse(status_code=200 if result["ok"] else 403, content=result)


@app.post("/api/v1/devices/pair")
def device_pair(request: Request, body: dict = Body(default_factory=dict)) -> JSONResponse:
    """The phone trades a pairing code for its signed token. One use, 10 minutes."""
    from shipgate import device_auth

    if not device_auth.required():
        return JSONResponse(status_code=404, content={"ok": False, "reason": "pairing is off"})
    from shipgate.limits import client_ip

    # The address Cloud Run sees is the last X-Forwarded-For hop; the hops before it are written by the caller
    # (review 6 Dec 2026, I7: forged first hops spread failures and tripped the global lockout for everyone).
    client = client_ip(request.headers, request.client.host if request.client else None)[0]
    result = device_auth.redeem_code(str(body.get("code") or ""), client=client)
    return JSONResponse(status_code=200 if result["ok"] else 403, content=result)


def _unpaired_demo(sid: str, parts: list[str], voice: bool) -> bool:
    """An unpaired caller may answer a demo gate only (services.is_demo_gate). Unknown session or gate: no.

    For widen, the gate in the path and the session in the header must be the same demo gate.
    An answer (utterance, widen) is written to the audit as voice.unpaired_demo, with no principal.
    """
    from shipgate.services import is_demo_gate

    session = store.get_session(sid) if sid else None
    if session is None:
        return False
    gate = store.get_gate(session.gate_id)
    if not is_demo_gate(gate):
        return False
    if not voice and parts[3] != gate.id:
        return False
    return True


def _mark_unpaired_demo(request: Request, route: str) -> None:
    """Audit an unpaired demo answer from inside the route, so after the rate limiter (review 6 Dec 2026, I6)."""
    sid = getattr(request.state, "unpaired_demo_sid", "")
    session = store.get_session(sid) if sid else None
    if session is None:
        return
    store.append_event(
        session.gate_id,
        "voice.unpaired_demo",
        {"route": route, "session_id": session.id, "device": "unpaired", "principal": ""},
        engine._now(),
    )


@app.middleware("http")
async def device_auth_guard(request: Request, call_next):
    """Decision routes need a paired phone when SHIPGATE_DEVICE_AUTH=1, except on a built-in demo gate, which an unpaired
    laptop may answer over HTTP only (see _unpaired_demo; the voice sockets still need a paired phone). Stop and pause stay
    open: they only make things safer."""
    from shipgate import device_auth

    parts = request.url.path.strip("/").split("/")
    voice = request.method == "POST" and len(parts) >= 5 and parts[:3] == ["api", "v1", "voice"]
    widen = request.method == "POST" and len(parts) == 6 and parts[:3] == ["api", "v1", "gates"] and parts[4:] == ["tools", "widen"]
    if device_auth.required() and (voice or widen):
        sid = parts[3] if voice else str(request.headers.get("x-shipgate-voice-session") or "")
        result = _paired(sid, request.headers, request.query_params)
        if not result["ok"] and _unpaired_demo(sid, parts, voice):
            # Owner decision 6 Dec 2026: the console's built-in demo may be answered on the laptop.
            # No principal is set. The route marks the answer in the audit as from an unpaired device.
            request.state.unpaired_demo_sid = sid
            return await call_next(request)
        if not result["ok"]:
            return JSONResponse(status_code=401, content={"accepted": False, "fail_closed": True, "reason": result["reason"] + ". Gate stays held."})
        if result.get("scope") and not result["principal"]:
            # A trial phone on a demo gate (_paired) answers with no principal: audit it like the unpaired laptop.
            request.state.unpaired_demo_sid = sid
        if widen and result.get("scope") and getattr(store.get_session(sid), "gate_id", None) != parts[3]:
            # The scope was checked on the session's gate; a trial phone may not widen a different one.
            return JSONResponse(status_code=401, content={"accepted": False, "fail_closed": True, "reason": "this phone is paired for a trial repo only. Gate stays held."})
        if widen:
            from shipgate.policy import approver_allows

            gate = store.get_gate(parts[3])
            if gate is not None:
                allowed, why = approver_allows(gate, result["principal"], "widen")
                if not allowed:
                    return JSONResponse(status_code=403, content={"accepted": False, "fail_closed": True, "reason": why})
    return await call_next(request)


class InstallIn(BaseModel):
    package_name: str = ""
    version: str | None = None
    description: str = ""
    scripts: dict[str, str] = Field(default_factory=dict)
    scripts_inspected: bool = True
    file_names: list[str] = Field(default_factory=list)
    dependencies: list[dict] = Field(default_factory=list)
    previous_dependencies: list[dict] | None = None
    published_at: str | None = None
    publisher: str | None = None
    previous_publisher: str | None = None
    tarball_b64: str | None = None
    dry_run: dict | None = None
    resolution_error: str | None = None
    requested_by: str = "api"
    command: str = ""
    # A label only (store.clean_laptop drops anything else). Never used for auth.
    laptop: str | None = None


class CIIn(BaseModel):
    event: str = "pull_request"
    repo: str
    ref: str = "refs/heads/main"
    files: dict[str, str] = Field(default_factory=dict)
    codeowners: str = ""
    transaction: dict | None = None
    package_name: str | None = None
    package_version: str | None = None
    scripts: dict[str, str] = Field(default_factory=dict)
    dependencies: list[dict] = Field(default_factory=list)
    published_at: str | None = None
    publisher: str | None = None
    previous_publisher: str | None = None
    description: str = ""
    delivery: str = ""
    commit_sha: str = ""
    artefact_b64: str | None = None
    t0_ci_trigger_ns: int | None = None
    blame_root: str | None = None
    # Change-type checks: which files are new, the workflow paths before this change, and page script hosts seen before.
    added_files: list[str] = Field(default_factory=list)
    previous_workflow_paths: list[str] | None = None
    known_script_hosts: list[str] = Field(default_factory=list)
    # A sandbox run will report for this gate (ship-gate/sandbox). The approver is paged after it reports or times out.
    sandbox_expected: bool = False
    # Optional link to the GitHub Actions run that sent this. Validated in the route; a bad one fails closed.
    run_url: str | None = None
    sandbox_timeout_s: int | None = None
    # file: dependency tarballs the artefact does not carry, {repo path: base64}. Checked against the lockfile.
    vendored: dict[str, str] = Field(default_factory=dict)
    # Changed config or content files with their last good version (B6, B13). Validated in the route:
    # [{path, kind: "config"|"content", new, last_good?, reader?, rollout?}]. Data only; never run.
    changes: object = None


class UtteranceIn(BaseModel):
    text: str = ""
    artefact_sha256: str | None = None
    scripted_intent: str | None = None
    speaker: str | None = None
    # Optional phone timing for decision signals: response_ms, speech_ms, marks [[ms, words], ...].
    timing: dict | None = None
    # Optional voice check delivery measured on the phone (numbers only; voice_check.clean_delivery clamps it).
    delivery: dict | None = None
    # "typed" marks a typed answer (no mic). Any other value is ignored and the turn stays "http".
    channel: str | None = None


class HealthIn(BaseModel):
    error_rate: float = Field(ge=0, le=1, allow_inf_nan=False)
    baseline_error_rate: float = Field(default=0.01, ge=0, le=1, allow_inf_nan=False)


@app.get("/healthz")
@app.get("/api/v1/health")
def healthz() -> dict:
    from shipgate import limits
    from shipgate import live_relay as live
    from shipgate import llm as llm_module
    from shipgate import registry_live
    from shipgate.config import fixture_mutation_allowed, paid_calls_allowed, readback_enabled
    from shipgate.reviewer import reviewer_label

    mode = llm_mode()
    return {
        "fixture_mutation_enabled": fixture_mutation_allowed(),
        "readback_enabled": readback_enabled(),
        "device_auth": os.environ.get("SHIPGATE_DEVICE_AUTH") == "1",
        "spoken_build": live.spoken_build_required(),
        "reviewer_label": reviewer_label(),
        "ok": True,
        "llm": mode,
        "provider_label": provider_label() if mode != "gemini" else "gemini",
        "live_gemini": live.any_live_session(),
        "live_enabled": live.live_enabled(),
        "live_model": live.live_model(),
        "live_voice": live.live_voice(),
        "live_provider_label": "gemini-live" if live.live_enabled() and live.any_live_session() else "off",
        "live_sessions_started": live.sessions_started(),
        "last_real_gemini_text_call_at": llm_module.last_real_text_call_at(),
        "caps_remaining": {
            "paid_text_calls_remaining": llm_module.calls_remaining_today() if paid_calls_allowed() else 0,
            "paid_text_calls_used": llm_module.max_calls() - llm_module.calls_remaining_today(),
            "paid_text_calls_per_day": llm_module.max_calls(),
            "live_seconds_remaining": live.seconds_remaining_today() if live.live_enabled() else 0,
            "live_seconds_used": round(live.max_seconds_day() - live.seconds_remaining_today(), 3),
            # Deprecated aliases kept for old clients: both hold the REMAINING value, not the amount used today.
            "paid_text_calls_today": llm_module.calls_remaining_today() if paid_calls_allowed() else 0,
            "live_seconds_today": live.seconds_remaining_today() if live.live_enabled() else 0,
            "live_seconds_per_day": live.max_seconds_day(),
            "live_seconds_per_session": live.max_seconds(),
            "day": limits.utc_day(),
            "resets": "00:00 UTC",
        },
        "limits": limits.public_limits(),
        "advisory_mode": advisory_mode(),
        "registry_live": registry_live.enabled(),
        # state_backend is "memory" or "firestore"; state_error says why a requested Firestore is off.
        **state_store.status(store.persist),
        "demo_package": registry_live.demo_package() if registry_live.enabled() else "",
        "note": startup_banner(),
        "trial_enabled": trial.enabled(),
        "agent_runtime": agent_runtime(),
    }


@app.post("/api/v1/trial")
def trial_issue(request: Request, body: dict = Body(...)):
    """A 24 h trial for one repo: team id, key and pairing code. Rate limited per client in limits.ROUTES.
    The key goes back to the caller only: the audit gets team, repo and principal."""
    from shipgate import limits

    if not trial.enabled():
        return JSONResponse(status_code=404, content={"ok": False, "reason": "trials are off"})
    try:
        issued = trial.issue(body.get("handle"), body.get("repo"), owner=limits.demo_key_ok(request.headers))
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"ok": False, "reason": str(exc)})
    except trial.TrialCapReached as exc:
        retry = limits._seconds_to_midnight(time.time())
        return JSONResponse(
            status_code=429,
            content={"ok": False, "reason": str(exc), "retry_after_seconds": retry, "fail_closed": True},
            headers={"Retry-After": str(int(retry))},
        )
    except RuntimeError as exc:
        return JSONResponse(status_code=503, content={"ok": False, "reason": str(exc)})
    store.append_event(
        issued["team_id"],
        "trial.issued",
        # principal_claimed: the handle is self-declared, not verified against GitHub.
        {"team_id": issued["team_id"], "repo": issued["repo"], "principal": issued["principal"], "principal_claimed": True},
        engine._now(),
    )
    return {"ok": True, **issued, "api_url": _public_url(request)}


def _public_url(request: Request) -> str:
    """SHIPGATE_PUBLIC_URL when set. Else the request base, https when the TLS front end says so:
    uvicorn on Cloud Run does not trust X-Forwarded-Proto, so base_url alone is http."""
    configured = os.environ.get("SHIPGATE_PUBLIC_URL", "").strip().rstrip("/")
    if configured:
        return configured
    base = request.base_url
    if request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower() == "https":
        base = base.replace(scheme="https")
    return str(base).rstrip("/")


@app.post("/api/v1/warm")
def warm():
    """Prewarm the instance and the Gemini text path when a release starts. Needs no secret: it reads
    nothing and changes nothing, and it calls Gemini at most once per SHIPGATE_WARM_EVERY_S."""
    from shipgate import llm as _llm

    return _llm.warm_now()


async def _install_team(request: Request) -> str:
    """Decision 10: an optional x-shipgate-team signs the raw body. Valid scopes the install gate to that team,
    bad is 401, and no team header stays allowed with team "" (as before)."""
    team = (request.headers.get("x-shipgate-team") or "").strip()
    if not team:
        return ""
    return _require_hmac(await request.body(), request.headers.get("x-shipgate-signature"), None, team) or ""


@app.post("/api/v1/preinstall")
def preinstall(body: dict = Body(...), team: str = Depends(_install_team)) -> dict:
    return engine.run_preinstall(body, team)


SHA256_HEX = r"^[0-9a-f]{64}$"


class InstalledPackage(BaseModel):
    name: str = Field(min_length=1, max_length=214)
    version: str = Field(min_length=1, max_length=64)

    @field_validator("name")
    @classmethod
    def _package_name(cls, value: str) -> str:
        # Same rule as preinstall.DEP_NAME (a pydantic pattern with it is over the Rust regex size limit).
        if not DEP_NAME.match(value):
            raise ValueError("not a package name")
        return value


class InstalledIn(BaseModel):
    lockfile_sha256: str = Field(pattern=SHA256_HEX)
    # shortcut: one OSV querybatch holds 1000 queries, so a bigger lockfile is refused; chunk it if real projects hit this.
    packages: list[InstalledPackage] = Field(max_length=1000)
    snapshot: dict[str, str]


def _gate_result(result: dict) -> dict:
    if result.get("ok"):
        return result
    raise HTTPException(status_code=result.get("status_code", 409), detail=result.get("reason", "fail closed"))


INSTALLED_MAX_BYTES = 512 * 1024


@app.post("/api/v1/gates/{gate_id}/install/installed")
async def install_installed(gate_id: str, request: Request) -> dict:
    """The CLI ran npm after an allow: the new lockfile hash, its packages and the pre-install snapshot hashes.

    Signed like rollout/health (unsigned only on loopback with no key set). The signer is bound to the install:
    only the same team (or the same shared key) may re-check it later."""
    raw, team = await _signed_json(request, INSTALLED_MAX_BYTES, gate_id)
    try:
        body = InstalledIn.model_validate(raw)
    except ValueError:
        raise HTTPException(status_code=400, detail="fail closed: lockfile_sha256, packages and snapshot are required") from None
    if set(body.snapshot) != {"package.json", "package-lock.json"} or not all(re.fullmatch(SHA256_HEX, v) for v in body.snapshot.values()):
        raise HTTPException(status_code=400, detail="fail closed: snapshot needs package.json and package-lock.json sha256")
    pairs = list(dict.fromkeys((p.name, p.version) for p in body.packages))
    # The OSV baseline read can take seconds; keep it off the event loop.
    return _gate_result(await asyncio.to_thread(engine.mark_installed, gate_id, body.lockfile_sha256, pairs, body.snapshot, team or ""))


@app.post("/api/v1/gates/{gate_id}/install/recheck")
async def install_recheck(gate_id: str, request: Request) -> dict:
    """Ask OSV again about an allowed install. A new malicious or critical listing calls the phone. Signed by the
    same team that recorded the install."""
    _raw, team = await _signed_json(request, 1024, gate_id)
    return _gate_result(await asyncio.to_thread(engine.install_recheck, gate_id, team or ""))


@app.post("/api/v1/install/check")
def install_check(body: InstallIn, team: str = Depends(_install_team)) -> JSONResponse:
    from shipgate.preinstall import MAX_DEPENDENCIES

    if len(body.dependencies) > MAX_DEPENDENCIES:
        return JSONResponse(
            status_code=400,
            content={
                "decision": "block",
                "fail_closed": True,
                "reasons": [f"more than {MAX_DEPENDENCIES} dependencies, too many to check; fail closed"],
                "live_gemini": False,
                "provider_label": "unavailable",
            },
        )
    try:
        payload = engine.check_install(body.model_dump(), team)
    except Exception:
        log.exception("install check failed")
        return JSONResponse(
            status_code=503,
            content={
                "decision": "block",
                "fail_closed": True,
                "reasons": ["gate error; fail closed"],
                "live_gemini": False,
                "provider_label": "unavailable",
            },
        )
    return JSONResponse(status_code=200, content=payload)


def _registry_refusal(status: int, reason: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": reason})


@app.post("/registry/npm/-/shipgate/burst")
def registry_npm_burst(request: Request, body: object = Body(None)) -> JSONResponse:
    """The CLI's preflight: {"packages": [{"name", "version"}]} (at most 1000). All new pairs go into one burst."""
    from shipgate import registry_proxy
    from shipgate.registry_live import _NAME, _VERSION

    try:
        team, laptop = _registry_caller(request)
    except registry_proxy.Unauthorized:
        return _registry_refusal(401, registry_proxy.REFUSED)
    packages = body.get("packages") if isinstance(body, dict) else None
    if not isinstance(packages, list) or len(packages) > registry_proxy.BURST_MAX:
        return _registry_refusal(400, f"send packages: a list of at most {registry_proxy.BURST_MAX} name and version pairs")
    pairs: list[tuple[str, str]] = []
    for item in packages:
        name = item.get("name") if isinstance(item, dict) else None
        version = item.get("version") if isinstance(item, dict) else None
        if not isinstance(name, str) or not isinstance(version, str) or not _NAME.fullmatch(name) or not _VERSION.fullmatch(version):
            return _registry_refusal(400, "every package needs an npm name and an exact version")
        pairs.append((name, version))
    try:
        status, reply = registry_proxy.preflight(team, laptop, list(dict.fromkeys(pairs)))
    except Exception:
        log.exception("registry preflight failed")
        return _registry_refusal(503, "gate error; fail closed")
    return JSONResponse(status_code=status, content=reply)


@app.get("/registry/npm/{rest:path}")
def registry_npm(rest: str, request: Request) -> Response:
    """A packument (tarball URLs point at the gate; it never opens a burst) or a tarball, read whole and hash-checked
    before it is sent, only when a person voiced that exact file. Plain def: FastAPI runs it in its thread pool."""
    from shipgate import registry_proxy
    from shipgate.registry_live import NotFound, RegistryError

    try:
        team, laptop = _registry_caller(request)
    except registry_proxy.Unauthorized:
        return _registry_refusal(401, registry_proxy.REFUSED)
    try:
        kind, name, version = registry_proxy.parse_npm_path(rest)
    except ValueError:
        return _registry_refusal(400, "not an npm package path")
    try:
        if kind == "packument":
            return Response(registry_proxy.packument_body(name, _public_url(request)), media_type="application/json")
        url, integrity = registry_proxy.npm_dist(name, version)
        decision = registry_proxy.decide(team, laptop, "npm", name, version, integrity)
    except registry_proxy.Busy:
        return _registry_refusal(503, registry_proxy.BUSY)
    except NotFound:
        return _registry_refusal(404, "not on npm")
    except RegistryError:
        return _registry_refusal(502, "registry read failed; fail closed")
    except Exception:
        log.exception("registry decide failed")
        return _registry_refusal(503, "gate error; fail closed")
    if decision.action == "busy":
        return _registry_refusal(503, decision.reason)
    if decision.action != "serve":
        return _registry_refusal(403, decision.reason)
    try:
        # Verify then send: the whole file is read and hash-checked before one byte goes out, with its Content-Length.
        body = registry_proxy.fetch_verified(url, integrity, registry_proxy.file_max())
    except registry_proxy.Busy:
        return _registry_refusal(503, registry_proxy.BUSY)
    except NotFound:
        return _registry_refusal(404, "not on npm")
    except RegistryError:
        return _registry_refusal(502, "the file failed its check; fail closed")
    return Response(body, media_type="application/octet-stream")


def _loopback(host: str | None) -> bool:
    return host in {None, "", "127.0.0.1", "::1", "localhost", "testclient"}


def _team_key(team: str) -> str:
    """The signing key for one team from SHIPGATE_TEAM_KEYS ({"team-id": "secret"}), stripped. "" when unknown.

    An unreadable key list counts as empty, so every named team is refused (fail closed).
    A "trial-" team gets its derived 24 h key from trial.key_for ("" when off, expired, tampered or denied).
    """
    if team.startswith("trial-"):
        from shipgate import trial

        return trial.key_for(team)
    try:
        keys = json.loads(os.environ.get("SHIPGATE_TEAM_KEYS") or "{}")
    except ValueError:
        log.warning("SHIPGATE_TEAM_KEYS is not valid JSON; every team-signed call is refused")
        return ""
    if not isinstance(keys, dict):
        return ""
    value = keys.get(team)
    return value.strip() if isinstance(value, str) else ""


def _registry_caller(request: Request) -> tuple[str, str]:
    """(gate_team, laptop) from the registry token. Raises registry_proxy.Unauthorized; the token is never logged."""
    from shipgate import registry_proxy

    return registry_proxy.caller(request.headers, _team_key)


def _require_hmac(raw: bytes, header: str | None, host: str | None = None, team: str | None = None) -> str | None:
    """Check the body signature. Returns the verified team id, or None for the single legacy secret.

    A named team (X-Shipgate-Team) is checked only against that team's key, on loopback too.
    """
    team = (team or "").strip()
    if team:
        secret = _team_key(team)
        if not secret:
            raise HTTPException(status_code=401, detail="fail closed: unknown team")
        if not header or not header.startswith("sha256="):
            raise HTTPException(status_code=401, detail="fail closed: missing signature")
        digest = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(header.removeprefix("sha256=").encode("utf-8", "replace"), digest.encode()):
            raise HTTPException(status_code=401, detail="fail closed: bad signature for this team")
        return team
    # Strip surrounding whitespace: a secret piped into Secret Manager keeps a trailing newline.
    secret = (os.environ.get("SHIPGATE_CI_HMAC_SECRET") or "").strip()
    if not secret:
        if not _loopback(host):
            raise HTTPException(status_code=401, detail="fail closed: unsigned non-loopback call")
        return None
    if not header or not header.startswith("sha256="):
        raise HTTPException(status_code=401, detail="fail closed: missing signature")
    digest = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(header.removeprefix("sha256=").encode("utf-8", "replace"), digest.encode()):
        raise HTTPException(status_code=401, detail="fail closed: bad signature")
    return None


# https://github.com/<owner>/<repo>/actions/runs/<id>, nothing else (no query, no fragment, no other host).
RUN_URL = re.compile(r"https://github\.com/[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}/actions/runs/[0-9]{1,20}")


@app.post("/api/v1/ci/webhook")
async def ci_webhook(request: Request) -> dict:
    raw = await request.body()
    host = request.client.host if request.client else None
    team = _require_hmac(raw, request.headers.get("x-shipgate-signature"), host, request.headers.get("x-shipgate-team"))
    try:
        body = CIIn.model_validate_json(raw)
    except Exception:
        raise HTTPException(status_code=400, detail="fail closed: bad webhook") from None
    data = body.model_dump()
    if data.get("run_url") and not RUN_URL.fullmatch(str(data["run_url"])):
        raise HTTPException(status_code=400, detail="fail closed: run_url is not a GitHub Actions run URL")
    if team and team.startswith("trial-"):
        from shipgate import trial

        # Bind on the run URL's owner/repo: the gate action sends the service name in "repo".
        run_url = str(data.get("run_url") or "")
        if not run_url or not trial.repo_matches(team, "/".join(run_url.split("/")[3:5])):
            raise HTTPException(status_code=401, detail="fail closed: trial key is for another repo")
    from shipgate.change_checks import InvalidChanges, validate_changes

    try:
        data["changes"] = validate_changes(data.get("changes"))
    except InvalidChanges as exc:
        raise HTTPException(status_code=400, detail=f"fail closed: {exc}") from None
    host = request.client.host if request.client else None
    if not _loopback(host):
        data["blame_root"] = None
    # Set from the verified header only. A "team" in the body is not a CIIn field and is dropped.
    data["team"] = team or ""
    try:
        return engine.open_ci(data)
    except engine.ArtefactRejected as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except Exception:
        log.exception("ci webhook failed")
        raise HTTPException(status_code=503, detail="gate error; fail closed") from None


async def _signed_json(request: Request, limit: int, gate_id: str | None = None) -> tuple[object, str | None]:
    """Read, size-cap and HMAC-check a body, then parse it. Returns (body, verified team). Every failure is a refusal.

    With gate_id, a trial team may only sign for a gate its own team opened. An unknown gate passes
    here so the route keeps its usual 404.
    """
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit:
        raise HTTPException(status_code=413, detail="fail closed: body over the size cap")
    raw = await request.body()
    if len(raw) > limit:
        raise HTTPException(status_code=413, detail="fail closed: body over the size cap")
    host = request.client.host if request.client else None
    team = _require_hmac(raw, request.headers.get("x-shipgate-signature"), host, request.headers.get("x-shipgate-team"))
    if gate_id is not None and team and team.startswith("trial-"):
        gate = store.get_gate(gate_id)
        if gate is not None and gate.team != team:
            raise HTTPException(status_code=401, detail="fail closed: this key is for another gate")
    try:
        return json.loads(raw), team
    except ValueError:
        raise HTTPException(status_code=400, detail="fail closed: body is not JSON") from None


@app.post("/api/v1/gates/{gate_id}/sandbox-events")
async def sandbox_events(gate_id: str, request: Request) -> dict:
    """Live sandbox observations, HMAC signed, batched. Deduped by (run_id, seq)."""
    from shipgate import sandbox_gate

    body, _ = await _signed_json(request, sandbox_gate.MAX_EVENTS_BYTES, gate_id)
    try:
        run_id, events = sandbox_gate.validate_events(body)
    except sandbox_gate.Invalid as exc:
        raise HTTPException(status_code=400, detail=f"fail closed: {exc}") from None
    result = engine.sandbox_events(gate_id, run_id, events)
    if not result.get("ok"):
        raise HTTPException(status_code=result.get("status_code", 400), detail=result.get("reason") or "fail closed")
    return {key: result[key] for key in ("accepted", "duplicates", "events_total")}


@app.post("/api/v1/gates/{gate_id}/sandbox-report")
async def sandbox_report(gate_id: str, request: Request) -> dict:
    """The final sandbox report, HMAC signed. It can only tighten the gate."""
    from shipgate import sandbox_gate

    body, _ = await _signed_json(request, sandbox_gate.MAX_REPORT_BYTES, gate_id)
    try:
        result = engine.sandbox_report(gate_id, body)
    except sandbox_gate.Invalid as exc:
        raise HTTPException(status_code=400, detail=f"fail closed: {exc}") from None
    if not result.get("ok"):
        raise HTTPException(status_code=result.get("status_code", 400), detail=result.get("reason") or "fail closed")
    return result["gate"]


@app.get("/api/v1/setup/status")
def setup_status(request: Request, principal: str = "", repo: str = "") -> dict:
    """The three setup checks. An empty param leaves that check waiting. Never returns a secret."""
    from shipgate import limits, setup_checks

    waiting = {"state": "waiting", "label": "not checked yet"}
    phone = setup_checks.phone_status(principal) if principal.strip() else dict(waiting, last_seen=None)
    repo_check = setup_checks.repo_status(repo, client=limits.client_ip(request.headers, request.client.host if request.client else None)[0]) if repo.strip() else dict(waiting)
    if not repo.strip():
        ci = dict(waiting, last_signed=None)
    elif setup_checks.REPO_RE.fullmatch(repo):
        ci = setup_checks.ci_status(repo)
    else:
        ci = {"state": "invalid", "label": "repo must look like owner/name", "last_signed": None}
    parts = {"phone": phone, "repo": repo_check, "ci": ci}
    return parts | {"connected": sum(1 for part in parts.values() if part["state"] == "ok")}


@app.post("/api/v1/setup/phone-hello")
def setup_phone_hello(request: Request) -> dict:
    """The paired phone says hello. 200 with ok true or false, so a page never treats a bad token as a crash (429 when rate limited)."""
    from shipgate import device_auth, setup_checks

    if not device_auth.required():
        return {"ok": False, "principal": "", "reason": "pairing is off"}
    result = device_auth.verify(device_auth.token_from(request.headers, request.query_params))
    if result["ok"] and result.get("scope"):
        # A trial phone for the same handle must never turn the owner's phone check green.
        return {"ok": False, "principal": "", "reason": "this phone is paired for a trial repo only"}
    if result["ok"]:
        setup_checks.record_phone_hello(result["principal"])
    return {"ok": bool(result["ok"]), "principal": result["principal"], "reason": result["reason"]}


@app.post("/api/v1/setup/ci-ping")
async def setup_ci_ping(request: Request) -> dict:
    """CI proves it holds the signing secret. Signed exactly like the gate webhook (so, like the webhook, a loopback call is accepted unsigned when no secret is set)."""
    from shipgate import setup_checks

    body, team = await _signed_json(request, limit=2048)
    repo = body.get("repo") if isinstance(body, dict) else None
    if not isinstance(repo, str) or not setup_checks.REPO_RE.fullmatch(repo):
        raise HTTPException(status_code=400, detail="fail closed: repo must look like owner/name")
    if team and team.startswith("trial-"):
        from shipgate import trial

        if not trial.repo_matches(team, repo):
            raise HTTPException(status_code=401, detail="fail closed: trial key is for another repo")
    setup_checks.record_ci_ping(repo)
    return {"ok": True}


def _trial_teams(request: Request, raw: bytes = b"") -> set[str]:
    """The trial teams this caller proves: a phone token scoped to one, or the body signed with that trial's key."""
    from shipgate import device_auth

    teams: set[str] = set()
    token = device_auth.token_from(request.headers)
    if token:
        result = device_auth.verify(token)
        if result["ok"] and result.get("scope"):
            teams.add(result["scope"])
    team = str(request.headers.get("x-shipgate-team") or "").strip()
    if team.startswith("trial-"):
        try:
            if _require_hmac(raw, request.headers.get("x-shipgate-signature"), None, team) == team:
                teams.add(team)
        except HTTPException:
            pass
    return teams


def _is_trial(gate) -> bool:
    return str(getattr(gate, "team", "") or "").startswith("trial-")


def _laptop_viewer(request: Request) -> set[str] | None | bool:
    """Who may see laptop names: None for the owner, the trial teams a scoped phone or trial key proves, else False.

    The owner is the demo key header, a phone token with no scope, or loopback when SHIPGATE_DEMO_KEY is unset."""
    from shipgate import device_auth, limits

    if limits.demo_key_ok(request.headers):
        return None
    token = device_auth.token_from(request.headers)
    if token:
        result = device_auth.verify(token)
        if result["ok"] and not result.get("scope"):
            return None
    teams = _trial_teams(request)
    if teams:
        return teams
    if not limits.demo_key_set() and limits.exempt_peer(request.headers, request.client.host if request.client else None):
        return None
    return False


def _shown_gate(gate, viewer: set[str] | None | bool) -> dict:
    """public_gate plus the laptop label, only for the owner (non-trial gates) or the gate's own trial."""
    engine.recover_lost_verdict(gate)  # each gate a poll shows (phone, console, CI gate-wait) heals a verdict lost with its instance
    body = engine.public_gate(gate)
    if (viewer is None and not _is_trial(gate)) or (isinstance(viewer, set) and gate.team in viewer):
        body["laptop"] = getattr(gate, "laptop", "") or ""
    return body


# Newest gates only: every gate carries its audit trail, so the full list grew to megabytes and filled the instance.
GATES_LIST_DEFAULT = 20
# An install burst can hold over a thousand checks; the list shows the first ones, GET /gates/{id} has them all.
GATES_LIST_CHECKS = 60


@app.get("/api/v1/gates")
def list_gates(request: Request, status: str | None = None, limit: int | None = Query(None, ge=1, le=1000)) -> dict:
    """Newest gates first, at most `limit` (default GATES_LIST_DEFAULT), each with its first GATES_LIST_CHECKS checks."""
    # A trial gate names a judge's repo: only that trial's phone or key lists it.
    mine = _trial_teams(request)
    viewer = _laptop_viewer(request)
    cap = limit or GATES_LIST_DEFAULT
    gates: list[dict] = []
    for gate in store.list_gates():
        if _is_trial(gate) and gate.team not in mine:
            continue
        shown = _shown_gate(gate, viewer)
        if status and shown["status"] != status:
            continue
        checks = shown.get("checks") or []
        if len(checks) > GATES_LIST_CHECKS:
            shown = {**shown, "checks": checks[:GATES_LIST_CHECKS], "checks_total": len(checks)}
        gates.append(shown)
        if len(gates) >= cap:
            break
    return {"gates": gates, "chain": store.chain_report()}


@app.post("/api/v1/talk")
def talk(body: dict = Body(...)) -> dict:
    from shipgate.services import begin_release

    text = str(body.get("text") or "").strip()
    if not text.lower().startswith("ship "):
        text = "ship " + text
    result = begin_release(text)
    if not result.get("accepted"):
        raise HTTPException(status_code=400, detail=result.get("reason") or "fail closed")
    return result


@app.get("/api/v1/release-lines")
def list_release_lines() -> dict:
    """Demo release lines with change kind and incident class. Read only: opens no gate."""
    from shipgate.services import release_lines

    return {"lines": release_lines(), "note": "Replays use fictional fixture data."}


@app.get("/api/v1/eval/latest")
def eval_latest() -> dict:
    """Latest package eval scorecard (ship-gate/eval/results/latest.json). Read only: runs nothing."""
    default = Path(__file__).resolve().parents[2] / "eval" / "results" / "latest.json"
    path = Path(os.environ.get("SHIPGATE_EVAL_RESULTS") or default)
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"available": False, "reason": "no eval result on this server; run ship-gate/eval/run_eval.py"}
    if not isinstance(result, dict):
        return {"available": False, "reason": "eval result is not an object"}
    rows = [
        {key: row.get(key) for key in ("group", "spec", "expected", "decision", "passed", "why", "fired", "kinds", "headline", "lookup_ms", "checks")}
        for row in result.get("rows") or []
        if isinstance(row, dict)
    ]
    return {
        "available": True,
        "mode": result.get("mode"),
        "run_at": result.get("run_at"),
        "summary": result.get("summary"),
        "rows": rows,
        "note": "Graders are code. Cases run the install line with SHIPGATE_LLM=fake (not Gemini).",
    }


@app.get("/api/v1/latency/decisions")
def latency_decisions() -> dict:
    from shipgate.latency_panel import decision_latency

    grouped: dict[str, list] = {}
    for event in store.events:
        grouped.setdefault(event["gate_id"], []).append(event)
    from shipgate.latency_sources import by_source

    body = decision_latency(grouped)
    body.update(by_source(store.list_gates(), grouped))
    return body


@app.get("/api/v1/evidence/snapshot")
def evidence_snapshot_route() -> dict:
    """The newest recorded snapshot bundled in the image (ship-gate/evidence/). 404 when none. Not live numbers."""
    from shipgate import evidence_snapshot

    snapshot = evidence_snapshot.current()
    if snapshot is None:
        raise HTTPException(status_code=404, detail="no recorded snapshot on this server")
    return snapshot


@app.get("/api/v1/cost")
def cost(releases_per_month: float | None = None) -> dict:
    from shipgate.cost_meter import live_usage, quote_usage
    from shipgate.llm import MEASURED

    pushes = sum(1 for event in store.events if event.get("kind") == "page.pushed")
    tokens_in = sum(int(row.get("input_tokens") or 0) for row in MEASURED)
    tokens_out = sum(int(row.get("output_tokens") or 0) for row in MEASURED)
    body = quote_usage(tokens_in, tokens_out, 0.0, pushes, releases_per_month)
    body["live"] = live_usage([gate.live for gate in store.list_gates()])
    from shipgate.decision_cost import cost_body

    grouped: dict[str, list] = {}
    for event in store.events:
        grouped.setdefault(event["gate_id"], []).append(event)
    body.update(cost_body(store.list_gates(), grouped, pushes, releases_per_month))
    return body


@app.get("/api/v1/signals/decisions")
def signals_decisions() -> dict:
    """Measured speech facts per voice decision, newest first, with n. Not identity, not emotion."""
    from shipgate.decision_signals import listing

    return listing()


@app.get("/api/v1/gates/{gate_id}/signals")
def gate_signals(gate_id: str) -> dict:
    from shipgate.decision_signals import gate_signals as compute

    gate = store.get_gate(gate_id)
    if gate is None:
        raise HTTPException(status_code=404, detail="unknown gate")
    return compute(gate)


@app.get("/api/v1/approvers/{approver_id}/signals")
def approver_signals(approver_id: str) -> dict:
    from shipgate.decision_signals import approver_summary

    return approver_summary(approver_id.strip().lstrip("@").lower())


@app.get("/api/v1/gates/{gate_id}")
def get_gate(gate_id: str, request: Request) -> dict:
    gate = store.get_gate(gate_id)
    if gate is None:
        raise HTTPException(status_code=404, detail="unknown gate")
    return _shown_gate(gate, _laptop_viewer(request))


@app.post("/api/v1/laptops/heartbeat")
async def laptop_heartbeat(request: Request) -> dict:
    """A laptop says its guard state: {"laptop", "guard": "on"|"off"|"proxy"}. Signed like the CI webhook; this and a
    registry token are the only ways a laptop row is created."""
    from shipgate.store import GUARD_STATES, clean_laptop

    body, team = await _signed_json(request, 1024)
    laptop = clean_laptop(body.get("laptop")) if isinstance(body, dict) else ""
    guard = body.get("guard") if isinstance(body, dict) else None
    if not laptop or guard not in GUARD_STATES:
        raise HTTPException(status_code=400, detail="fail closed: send laptop (a short plain label) and guard (on, off or proxy)")
    store.note_laptop(team or "", laptop, guard=guard, create=True)
    return {"ok": True}


@app.get("/api/v1/laptops")
def list_laptops(request: Request) -> dict:
    """The owner sees every laptop outside a trial; a trial's phone or key sees only that trial's. Anyone else: none."""
    viewer = _laptop_viewer(request)
    if viewer is False:
        return {"laptops": [], "scoped": False}
    return {"laptops": store.laptops_for(viewer), "scoped": True}


@app.post("/api/v1/gates/{gate_id}/investigate")
def investigate(gate_id: str) -> dict:
    viewed = engine.reinvestigate(gate_id)
    if viewed is None:
        raise HTTPException(status_code=404, detail="unknown gate")
    return viewed


async def _own_trial_only(gate_id: str, request: Request) -> None:
    """Stop and pause stay open, except on a trial gate: only its own trial's phone or key may end it."""
    gate = store.get_gate(gate_id)
    if gate is None or not _is_trial(gate):
        return
    raw = await request.body()
    if len(raw) > 1024 or gate.team not in _trial_teams(request, raw):
        # 403, and no "pair" or "token" in the words: the phone page forgets its pairing on those.
        raise HTTPException(status_code=403, detail="fail closed: only this trial's phone or key can stop or pause its gate")


@app.post("/api/v1/gates/{gate_id}/stop")
async def stop_gate(gate_id: str, request: Request) -> dict:
    await _own_trial_only(gate_id, request)
    result = await asyncio.to_thread(engine.stop, gate_id)  # takes the gate lock; keep it off the event loop
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail="unknown gate")
    return result


@app.post("/api/v1/gates/{gate_id}/pause")
async def pause_gate(gate_id: str, request: Request) -> dict:
    await _own_trial_only(gate_id, request)
    result = await asyncio.to_thread(engine.pause, gate_id)  # takes the gate lock; keep it off the event loop
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail="unknown gate")
    return result


HEALTH_REPORT_MAX_BYTES = 8 * 1024


@app.post("/api/v1/gates/{gate_id}/rollout/health")
async def rollout_health(gate_id: str, request: Request) -> dict:
    """A deploy job's health probe: error rate of the new build vs the previous one, as fractions.

    Signed like the fleet report (unsigned only on loopback with no key set). Extra probe fields
    are ignored. A repeat spike updates the numbers but does not page again (engine.rollout_health).
    """
    raw, _ = await _signed_json(request, HEALTH_REPORT_MAX_BYTES, gate_id)
    try:
        body = HealthIn.model_validate(raw)
    except ValueError:
        raise HTTPException(status_code=400, detail="fail closed: error_rate and baseline_error_rate are fractions from 0 to 1") from None
    result = engine.rollout_health(gate_id, body.error_rate, body.baseline_error_rate, _failed_count(raw))
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail="unknown gate")
    return result


def _failed_count(raw) -> int | None:
    """samples.new.failed (or .err) from a probe report: failed requests on the new build. None when absent or odd."""
    new = ((raw or {}).get("samples") or {}).get("new") if isinstance(raw, dict) else None
    if not isinstance(new, dict):
        return None
    for key in ("failed", "err"):
        value = new.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            return value
    return None


FLEET_REPORT_MAX_BYTES = 32 * 1024


@app.post("/api/v1/gates/{gate_id}/fleet/report")
async def fleet_report(gate_id: str, request: Request) -> dict:
    """A deploy job reports what each revision serves, HMAC signed like the CI webhook.

    Widen waits until every reported target serves the approved digest (docs/CONNECT.md).
    """
    from shipgate.fleet import report_body_for

    body, _ = await _signed_json(request, FLEET_REPORT_MAX_BYTES, gate_id)
    result = report_body_for(gate_id, body)
    if result.get("status_code") == 404:
        raise HTTPException(status_code=404, detail="unknown gate")
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("reason") or "fail closed")
    return result


@app.get("/api/v1/gates/{gate_id}/rollout")
def rollout_state(gate_id: str) -> dict:
    """What a deploy job polls to follow spoken decisions: action, percent, paused, rolled back."""
    from shipgate.fleet import rollout_state as state_for

    gate = store.get_gate(gate_id)
    if gate is None:
        raise HTTPException(status_code=404, detail="unknown gate")
    return state_for(gate)


@app.get("/api/v1/gates/{gate_id}/compliance-report")
def compliance_report(gate_id: str, format: str = "json"):
    result = engine.compliance(gate_id)
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail="unknown gate")
    if format == "md":
        return PlainTextResponse(result["markdown"])
    return result


@app.get("/api/v1/gates/{gate_id}/replays")
def gate_replays(gate_id: str) -> dict:
    if store.get_gate(gate_id) is None:
        raise HTTPException(status_code=404, detail="unknown gate")
    return {"replays": store.replays_for(gate_id)}


@app.get("/api/v1/replays")
def all_replays() -> dict:
    return {"replays": store.replays_for()}


@app.get("/api/v1/metrics/latency")
def metrics() -> dict:
    return engine.latency_report()


@app.get("/api/v1/economics")
def economics(request: Request) -> dict:
    from shipgate.economics import measured_summary, quote

    overrides = {key: value for key, value in request.query_params.items()}
    body = quote(overrides)
    body["measured"] = measured_summary()
    return body


class DeviceMarkIn(BaseModel):
    mark: str
    ns: int


@app.post("/api/v1/voice/{session_id}/device-mark")
def device_mark(session_id: str, body: DeviceMarkIn) -> dict:
    from shipgate.device_latency import record_device_mark

    result = record_device_mark(session_id, body.mark, body.ns)
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail=result.get("reason") or "unknown session")
    return result


@app.get("/api/v1/audit/export")
def audit_export(format: str = "cloud-audit-log-shape"):
    if format != "cloud-audit-log-shape":
        raise HTTPException(status_code=400, detail="unsupported format")
    from shipgate import audit_sink

    note = audit_sink.export_note()
    lines = []
    for event in store.events:
        method = {
            "gate.opened": "shipgate.gate.open",
            "voice.decision": "shipgate.voice.decision",
            "console.pause": "shipgate.console.pause",
            "console.stop": "shipgate.console.stop",
        }.get(event["kind"], "shipgate." + event["kind"])
        record = {
            "insertId": event["hash"],
            "timestamp": event["ts"],
            "severity": "NOTICE",
            "labels": {"prev_hash": event["prev_hash"]},
            "resource": {"type": "shipgate.local/gate", "labels": {"gate_id": event["gate_id"]}},
            "protoPayload": {
                "@type": "type.googleapis.com/google.cloud.audit.AuditLog",
                "serviceName": "shipgate.local",
                "methodName": method,
                "resourceName": f"gates/{event['gate_id']}",
                "request": {
                    "gate_id": event["gate_id"],
                    "kind": event["kind"],
                    "payload": event["payload"],
                    "ts": event["ts"],
                },
                "response": {"hash": event["hash"]},
            },
            "x_shipgate_note": note,
            "x_shipgate_sink": audit_sink.event_status(event),
        }
        lines.append(json.dumps(record, sort_keys=True))
    response = PlainTextResponse("\n".join(lines) + ("\n" if lines else ""), media_type="application/x-ndjson")
    response.headers["x-shipgate-note"] = note
    return response


@app.post("/api/v1/metrics/latency/bench")
def latency_bench(n: int = 12) -> dict:
    count = min(max(n, 1), 30)
    return engine.run_bench(count)


@app.post("/api/v1/voice/{session_id}/utterance")
async def utterance(session_id: str, request: Request) -> dict:
    from shipgate.identity import principal_from

    try:
        body = UtteranceIn.model_validate(await request.json())
    except (ValueError, TypeError):
        # Not JSON, not an object, or a field of the wrong type (pydantic's error is a ValueError).
        # Review 6 Dec 2026, M1: this was a 500. Nothing is recorded; the gate stays as it is.
        raise HTTPException(status_code=400, detail="body must be a JSON object with text as a string; gate stays held") from None
    identified = principal_from(request.headers)
    from shipgate.decision_signals import note_utterance

    from shipgate.config import scripted_intents_allowed

    channel = "typed" if body.channel == "typed" else "http"
    _mark_unpaired_demo(request, "utterance")
    note_utterance(session_id, body.text, body.timing, channel=channel)
    result = engine.speak(
        session_id,
        body.text,
        body.artefact_sha256,
        # A client-named intent counts only with SHIPGATE_ALLOW_SCRIPTED_INTENT=1 (review 6 Dec 2026, C1).
        body.scripted_intent if scripted_intents_allowed() else None,
        channel=channel,
        speaker=identified.get("principal") or None,
        delivery=body.delivery,
    )
    if result.get("reason") == "unknown session":
        raise HTTPException(status_code=404, detail="unknown session")
    if channel == "typed":
        # Same rules as speech. The audit says the last answer was typed, so no screen can show it as voice.
        session = store.get_session(session_id)
        if session is not None:
            store.append_event(
                session.gate_id,
                "voice.typed",
                {"intent": result.get("intent") or "", "accepted": result.get("accepted") is True},
                engine._now(),
            )
            gate = store.get_gate(session.gate_id)
            if gate is not None:
                engine._publish_gate(gate)
    return result


class ReadbackIn(BaseModel):
    digits: str = ""
    mode: str = "spoken"


@app.post("/api/v1/voice/{session_id}/readback")
def voice_readback(session_id: str, body: ReadbackIn) -> JSONResponse:
    """Last four of the build, said back after a go. Off unless SHIPGATE_READBACK=1. Extra proof only."""
    from shipgate.config import readback_enabled

    if not readback_enabled():
        raise HTTPException(status_code=404, detail="not found")
    result = engine.readback(session_id, body.digits[:64], body.mode)
    code = int(result.pop("status_code", 200))
    if code == 404:
        raise HTTPException(status_code=404, detail=result.get("reason") or "unknown session")
    return JSONResponse(status_code=code, content=result)


@app.post("/api/v1/voice/{session_id}/activity")
def voice_activity(session_id: str, body: dict | None = None):
    kind = str((body or {}).get("kind") or "typing")[:20]
    result = engine.activity(session_id, kind)
    if result is None:
        raise HTTPException(status_code=404, detail="unknown session")
    return result


@app.post("/api/v1/voice/{session_id}/prompt-spoken")
def voice_prompt_spoken(session_id: str) -> dict:
    result = engine.prompt_spoken(session_id)
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail="unknown session")
    return result


@app.post("/api/v1/voice/{session_id}/stop-speaking")
def voice_stop_speaking(session_id: str) -> dict:
    result = engine.stop_speaking(session_id)
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail=result.get("reason") or "unknown session")
    return result


@app.post("/api/v1/voice/{session_id}/interrupted")
def voice_interrupted(session_id: str, body: dict | None = None) -> dict:
    """The phone lost the call to something else (page hidden, socket dropped). Audit only; silence still holds."""
    result = engine.call_interrupted(session_id, str((body or {}).get("source") or "phone")[:40])
    if result is None:
        raise HTTPException(status_code=404, detail="unknown session")
    return result


@app.post("/api/v1/voice/{session_id}/resume")
def voice_resume(session_id: str):
    """Continue an interrupted call on the same session. 409 when it cannot be continued; nothing ships either way."""
    result = engine.resume_call(session_id)
    if result is None:
        raise HTTPException(status_code=404, detail="unknown session")
    return JSONResponse(status_code=200 if result.get("ok") else 409, content=result)


@app.post("/api/v1/voice/{session_id}/silence")
def silence(session_id: str) -> dict:
    result = engine.silence_transition(session_id, source="explicit")
    if result is None:
        session = store.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="unknown session")
        return {"status": "unchanged", "effect": "already-consumed"}
    return result


class ShieldOfferIn(BaseModel):
    rule_id: str = "EXAMPLE-2026-0001"
    severity: str = "high"
    summary: str = "example advisory with no fixed version"
    no_fix: bool = True
    fixed_in: list[str] = Field(default_factory=list)


@app.post("/api/v1/gates/{gate_id}/shields/offer")
def offer_shield(gate_id: str, body: ShieldOfferIn) -> dict:
    result = engine.attach_shield(gate_id, body.model_dump())
    if not result.get("ok"):
        raise HTTPException(status_code=409, detail=result.get("reason") or "shield was not offered")
    return result


class ShieldRetireIn(BaseModel):
    now: float | None = None
    fixed_versions: list[str] = Field(default_factory=list)


@app.post("/api/v1/gates/{gate_id}/shields/retire")
def retire_shield(gate_id: str, body: ShieldRetireIn) -> dict:
    result = engine.retire_shields(gate_id, now=body.now, fixed_versions=body.fixed_versions or None)
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail=result.get("reason") or "unknown gate")
    return result


@app.post("/api/v1/cloud-deploy/notification")
def cloud_deploy_notification(body: dict = Body(...)) -> dict:
    from shipgate.cloud_deploy import open_from_notification

    result = open_from_notification(body, signals=body.get("signals") or {})
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("reason") or "fail closed")
    return result


class BreakGlassIn(BaseModel):
    principals: list[str] = Field(default_factory=list)
    reason: str = ""


@app.post("/api/v1/break-glass")
def break_glass(body: BreakGlassIn) -> dict:
    from shipgate.cloud_deploy import break_glass as local_override

    result = local_override(body.principals, body.reason)
    store.append_event(
        "local",
        "break_glass",
        {"ok": result.get("ok"), "marked": result.get("marked"), "sent": False, "principals": result.get("principals") or []},
        engine._now(),
    )
    if not result.get("ok"):
        raise HTTPException(status_code=403, detail=result.get("marked") or "break-glass refused")
    return result


@app.get("/api/v1/gates/{gate_id}/audit-export")
def gate_audit_export(gate_id: str) -> dict:
    from shipgate.governance import decision_export

    gate = store.get_gate(gate_id)
    if gate is None:
        raise HTTPException(status_code=404, detail="unknown gate")
    return decision_export(gate, store.events_for(gate_id))


@app.get("/api/v1/gates/{gate_id}/audit-verify")
def gate_audit_verify(gate_id: str) -> dict:
    """Re-walk the hash chain and say ok or broken. Read only."""
    from shipgate import audit_sink

    if store.get_gate(gate_id) is None:
        raise HTTPException(status_code=404, detail="unknown gate")
    body = audit_sink.verify_gate(gate_id)
    body["sink"] = audit_sink.gate_status(gate_id, [str(event.get("hash") or "") for event in store.events_for(gate_id)])
    return body


@app.get("/api/v1/gates/{gate_id}/summary")
def gate_summary(gate_id: str) -> dict:
    """The call transcript and the end-of-call decision summary, from the audit trail only. No model call."""
    from shipgate.call_record import summary_for

    gate = store.get_gate(gate_id)
    if gate is None:
        raise HTTPException(status_code=404, detail="unknown gate")
    return summary_for(gate, store.events_for(gate_id))


@app.get("/api/v1/gates/{gate_id}/review-comment")
def review_comment(gate_id: str) -> dict:
    from shipgate.reviewer import comment_payload

    gate = store.get_gate(gate_id)
    if gate is None:
        raise HTTPException(status_code=404, detail="unknown gate")
    return comment_payload(gate.review_record or {})


@app.get("/api/v1/governance/enterprise")
def enterprise_status() -> dict:
    from shipgate.enterprise import status

    return status()


@app.get("/api/v1/audit/review")
def audit_review(gate_id: str) -> dict:
    from shipgate.enterprise import review_release

    gate = store.get_gate(gate_id)
    if gate is None:
        raise HTTPException(status_code=404, detail="unknown gate")
    events = store.events_for(gate_id)
    chain = store.chain_report()
    return {"release": review_release(gate, events, chain), "gemini_enterprise_api": False}


@app.get("/api/v1/voice/{session_id}")
def get_voice(session_id: str) -> dict:
    session = store.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="unknown session")
    gate = store.get_gate(session.gate_id)
    return {
        "session": engine._public_session(session),
        "gate": engine.public_gate(gate) if gate else None,
    }


def _run_tool(gate_id: str, session_id: str | None, fn) -> JSONResponse:
    result = fn(gate_id, session_id or "")
    code = int(result.get("status_code") or 200)
    return JSONResponse(status_code=code, content=result)


@app.post("/api/v1/gates/{gate_id}/tools/ship")
def tool_ship(
    gate_id: str,
    x_shipgate_voice_session: str | None = Header(default=None),
    x_shipgate_artefact_sha256: str | None = Header(default=None),
) -> JSONResponse:
    """Ship after a bound go. A pipeline sends the digest it re-hashed from the bytes it will deploy
    (X-Shipgate-Artefact-Sha256); a different digest is rejected with 409."""
    return _run_tool(gate_id, x_shipgate_voice_session, lambda g, s: engine.ship(g, s, x_shipgate_artefact_sha256))


@app.post("/api/v1/gates/{gate_id}/tools/widen")
def tool_widen(
    gate_id: str,
    request: Request,
    x_shipgate_voice_session: str | None = Header(default=None),
) -> JSONResponse:
    _mark_unpaired_demo(request, "widen")
    return _run_tool(gate_id, x_shipgate_voice_session, engine.widen)


@app.post("/api/v1/gates/{gate_id}/fixture/flip-artefact-bit")
def flip_bit(gate_id: str, request: Request) -> dict:
    from shipgate.config import fixture_mutation_allowed
    from shipgate.limits import demo_key_ok, demo_key_set

    if not fixture_mutation_allowed():
        raise HTTPException(status_code=404, detail="not found")
    if demo_key_set() and not demo_key_ok(request.headers):
        raise HTTPException(status_code=403, detail="owner only: the fixture flip needs the demo key")
    result = engine.flip_artefact(gate_id)
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail="unknown gate")
    return result


@app.websocket("/ws/live/{session_id}")
async def live_phone(websocket: WebSocket, session_id: str) -> None:
    """Gemini Live relay. Binary PCM16 16 kHz in, binary PCM16 24 kHz out. No Google credential on the phone."""
    from shipgate.limits import check
    from shipgate.live_relay import live_enabled, run_relay

    from shipgate.device_auth import offered_subprotocol

    await websocket.accept(subprotocol=offered_subprotocol(websocket.headers))
    paired = _paired(session_id, websocket.headers, websocket.query_params)
    unpaired_demo = not paired["ok"] and _unpaired_demo(session_id, [], True)
    # A trial phone on a demo gate is let through with no principal (_paired): audit it like the unpaired laptop.
    unpaired_demo = unpaired_demo or bool(paired["ok"] and paired.get("scope") and not paired["principal"])
    if not paired["ok"] and not unpaired_demo:
        await websocket.send_json({"type": "error", "code": "unpaired", "text": paired["reason"] + ". Gate stays held."})
        await websocket.close()
        return
    if unpaired_demo:
        # Owner decision 6 Dec 2026 (night): a built-in demo gate ships nothing real, so a judge on a laptop or an
        # unpaired phone may hear Gemini Live on it. No principal is set. The Live caps below still apply.
        session = store.get_session(session_id)
        store.append_event(
            session.gate_id,
            "voice.unpaired_demo",
            {"route": "live", "session_id": session_id, "device": "unpaired", "principal": ""},
            engine._now(),
        )
    if live_enabled():
        peer = websocket.client.host if websocket.client else None
        allowed, message, _retry = check("live", websocket.headers, peer)
        if not allowed:
            await websocket.send_json({"type": "error", "code": "cap", "text": message})
            await websocket.close()
            return
    try:
        await run_relay(websocket, session_id)
    except WebSocketDisconnect:
        return
    try:
        await websocket.close()
    except Exception:  # noqa: BLE001 - already closed by the phone
        pass


SPEECH_TYPES = {"utterance", "scripted", "decision", "speech"}


@app.websocket("/ws/voice/{session_id}")
async def voice_ws(websocket: WebSocket, session_id: str) -> None:
    from shipgate.device_auth import offered_subprotocol

    await websocket.accept(subprotocol=offered_subprotocol(websocket.headers))
    paired = _paired(session_id, websocket.headers, websocket.query_params)
    if not paired["ok"]:
        await websocket.send_json({"type": "error", "error": paired["reason"], "code": "unpaired", "fail_closed": True})
        await websocket.close()
        return
    session = store.get_session(session_id)
    if session is None:
        await websocket.send_json({"type": "error", "error": "unknown session", "fail_closed": True})
        await websocket.close()
        return
    queue: asyncio.Queue = asyncio.Queue()
    store.subscribe("voice", session_id, queue)
    await websocket.send_json({"type": "session", "session": engine._public_session(session)})
    import time as _time

    for seq in range(1, 4):
        await websocket.send_json({"type": "clock_ping", "seq": seq, "server_ns": _time.time_ns()})
    try:
        while True:
            incoming = asyncio.create_task(websocket.receive_json())
            outgoing = asyncio.create_task(queue.get())
            done, pending = await asyncio.wait({incoming, outgoing}, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            if incoming in done:
                try:
                    message = incoming.result()
                except (ValueError, UnicodeDecodeError, KeyError):
                    message = None
                if not isinstance(message, dict):
                    # Review 6 Dec 2026, M2: one bad frame dropped the socket. Answer and keep listening.
                    await websocket.send_json({"type": "error", "text": "frame must be a JSON object"})
                else:
                    try:
                        kind = message.get("type")
                        if kind == "clock_pong":
                            result = engine.record_clock_sample(
                                session_id,
                                int(message.get("client_ts_ns") or 0),
                                int(message.get("server_ns") or 0),
                            )
                            await websocket.send_json({"type": "clock", **result})
                        elif kind == "alert_ack":
                            result = engine.alert_ack(session_id, int(message.get("client_ts_ns") or 0))
                            await websocket.send_json({"type": "alert_ack", **result})
                        elif kind == "barge_in":
                            result = engine.barge_in(session_id, message.get("text") or "")
                            await websocket.send_json({"type": "barge_in", **result})
                        elif kind == "silence":
                            result = engine.silence_transition(session_id, source="explicit") or {"effect": "unchanged"}
                            await websocket.send_json({"type": "silence", **result})
                        elif kind == "stop_speaking":
                            result = engine.stop_speaking(session_id, int(message.get("client_ts_ns") or 0))
                            await websocket.send_json({"type": "stop_speaking", **result})
                        elif kind == "prompt_spoken":
                            result = engine.prompt_spoken(session_id)
                            await websocket.send_json({"type": "prompt_spoken", **result})
                        elif kind not in SPEECH_TYPES:
                            await websocket.send_json({"type": "error", "text": "unknown message"})
                        else:
                            from shipgate.config import scripted_intents_allowed
                            from shipgate.decision_signals import note_utterance
                            from shipgate.limits import check

                            peer = websocket.client.host if websocket.client else None
                            allowed, limited, _retry = check("voice", websocket.headers, peer)
                            if not allowed:
                                await websocket.send_json({"type": "error", "code": "rate_limited", "text": limited + " Gate stays held."})
                            else:
                                note_utterance(session_id, message.get("text") or "", message.get("timing"), channel="voice-websocket")
                                result = engine.speak(
                                    session_id,
                                    message.get("text") or "",
                                    message.get("artefact_sha256"),
                                    (message.get("scripted_intent") or (message.get("decision") if kind == "scripted" else None))
                                    if scripted_intents_allowed()
                                    else None,
                                    channel="voice-websocket",
                                )
                                await websocket.send_json({"type": "decision", **result})
                    except (ValueError, TypeError, AttributeError):
                        await websocket.send_json({"type": "error", "text": "bad message; gate stays as it is"})
            if outgoing in done:
                await websocket.send_json(outgoing.result())
    except WebSocketDisconnect:
        pass
    finally:
        store.unsubscribe("voice", session_id, queue)


@app.websocket("/ws/console/{gate_id}")
async def console_ws(websocket: WebSocket, gate_id: str) -> None:
    await websocket.accept()
    gate = store.get_gate(gate_id)
    if gate is None:
        await websocket.send_json({"type": "error", "error": "unknown gate", "fail_closed": True})
        await websocket.close()
        return
    queue: asyncio.Queue = asyncio.Queue()
    store.subscribe("console", gate_id, queue)
    await websocket.send_json({"type": "snapshot", "gate": engine.public_gate(gate)})
    try:
        while True:
            message = await queue.get()
            await websocket.send_json(message)
    except WebSocketDisconnect:
        pass
    finally:
        store.unsubscribe("console", gate_id, queue)


# One Cloud Run URL: the phone page, its assets and the built console, all after the API routes.
STATIC_DIR = Path(__file__).resolve().parent / "static"
CONSOLE_DIST = Path(__file__).resolve().parents[2] / "packages" / "web-console" / "dist"


@app.get("/phone", include_in_schema=False)
def phone_page():
    page = STATIC_DIR / "phone.html"
    if not page.is_file():
        raise HTTPException(status_code=404, detail="phone page is not built")
    return FileResponse(page, media_type="text/html")


app.mount("/static", StaticFiles(directory=STATIC_DIR, check_dir=False), name="static")


@app.get("/install.sh", include_in_schema=False)
@app.get("/install.ps1", include_in_schema=False)
def install_script(request: Request):
    """The one-line laptop installer, with this gate's address in it. It checks every file against the manifest."""
    from shipgate import installer

    text = installer.script(request.url.path.lstrip("/"), _public_url(request))
    if text is None:
        raise HTTPException(status_code=404, detail="the installer is not packaged on this server")
    return PlainTextResponse(text)


@app.get("/install/manifest.json", include_in_schema=False)
def install_manifest():
    from shipgate import installer

    return installer.MANIFEST


@app.get("/install/{name:path}", include_in_schema=False)
def install_file(name: str):
    """Only the files named in the manifest, as the exact bytes it hashed."""
    from shipgate import installer

    if name not in installer.FILES:
        raise HTTPException(status_code=404, detail="not an installer file")
    return Response(installer.FILES[name], media_type="text/plain; charset=utf-8")


def _revalidate(path: str) -> bool:
    """Pages and unversioned files: the browser must check the ETag each load."""
    return path in ("/", "/phone") or path.endswith(".html") or path.startswith(("/static/", "/install"))


def add_cache_headers(target: FastAPI) -> None:
    """Without this a browser kept the old dark console after a deploy (3 Dec 2026)."""

    @target.middleware("http")
    async def _no_cache_pages(request, call_next):
        response = await call_next(request)
        if request.method in ("GET", "HEAD") and _revalidate(request.url.path):
            response.headers["Cache-Control"] = "no-cache"
        return response


add_cache_headers(app)


def mount_console(target: FastAPI, dist: Path | str | None = None) -> bool:
    """Serve a built console at "/". Mounted last so /api, /ws, /phone and /static still match first."""
    path = Path(dist or os.environ.get("SHIPGATE_CONSOLE_DIST") or CONSOLE_DIST)
    if not (path / "index.html").is_file():
        return False
    target.mount("/", StaticFiles(directory=path, html=True), name="console")
    return True


mount_console(app)
