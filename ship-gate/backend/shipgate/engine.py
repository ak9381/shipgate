"""Open gates, bind spoken decisions, and re-check hashes at tool time."""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import logging
import os
import re
import time
import uuid
from datetime import datetime, timezone

from shipgate import advisories, analyse, decision_signals, evidence, llm, scan, triage
from shipgate.chain import canonical, flip_one_bit, sha256_hex
from shipgate.models import Finding, JDK_CVE
from shipgate.store import Gate, Session, clean_laptop, store
from shipgate.tools import hash_ok

log = logging.getLogger("shipgate.engine")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _approved_rerelease(fingerprint: str, gate_id: str, repo: str) -> bool:
    """True when every earlier gate with these findings is from the same repo and a person already approved one of
    them (a bound go): a re-release of an approved change, not a campaign (4 Dec 2026, Chai Shop re-releases)."""
    campaign = store.campaigns.get(fingerprint) or {}
    earlier = [gid for gid in campaign.get("gates", []) if gid != gate_id]
    gates = [store.get_gate(gid) for gid in earlier]
    if not earlier or any(g is None or (g.repo or "") != (repo or "") for g in gates):
        return False
    return any(any(e.get("kind") == "tool.go" for e in store.events_for(g.id)) for g in gates)


def _gid(prefix: str) -> str:
    return prefix + uuid.uuid4().hex[:12]


def _ms(start: float, mark: float) -> float:
    return round((mark - start) * 1000, 3)


def install_material(body: dict, dependencies: list[dict], tarball: bytes) -> bytes:
    deps = sorted(
        (
            {
                "name": dep.get("name"),
                "spec": dep.get("spec") or "",
                "version": dep.get("version"),
            }
            for dep in dependencies
        ),
        key=lambda item: (str(item["name"]), str(item["version"]), str(item["spec"])),
    )
    payload = {
        "dependencies": deps,
        "description": body.get("description") or "",
        "file_names": sorted(body.get("file_names") or []),
        "package_name": body.get("package_name") or "",
        "previous_publisher": body.get("previous_publisher"),
        "published_at": body.get("published_at"),
        "publisher": body.get("publisher"),
        "scripts": body.get("scripts") or {},
        "tarball_sha256": sha256_hex(tarball) if tarball else None,
        "version": body.get("version"),
    }
    return canonical(payload)


def ci_material(files: dict[str, str], commit_sha: str = "") -> bytes:
    parts = [f"commit\n{commit_sha}\n".encode("utf-8")]
    for path in sorted(files):
        data = files[path].encode("utf-8")
        parts.append(f"{path}\n{len(data)}\n".encode("utf-8") + data + b"\n")
    return b"".join(parts)


def _latency(start: float, marks: dict) -> dict:
    def at(name: str) -> float | None:
        if name not in marks:
            return None
        return _ms(start, marks[name])

    values = {key: at(key) for key in ("t0", "t1", "t2", "t3", "t4")}
    values["t0"] = 0.0
    return values


def refresh_segments(latency: dict) -> None:
    t0 = latency.get("t0_ci_trigger_ns") or latency.get("t0_server_ns")
    t1 = latency.get("t1_scan_complete_ns")
    t2 = latency.get("t2_voice_alert_spoken_ns") or latency.get("t2_server_ns")
    t3 = latency.get("t3_owner_speech_done_ns")
    t4 = latency.get("t4_hash_verified_release_ns")

    def ms(left, right):
        if isinstance(left, int) and isinstance(right, int):
            return round((right - left) / 1_000_000, 3)
        return None

    latency["scan_ms"] = ms(t0, t1)
    latency["voice_dispatch_ms"] = ms(t1, t2)
    latency["human_turn_ms"] = ms(t2, t3)
    latency["release_commit_ms"] = ms(t3, t4)
    latency["total_e2e_ms"] = ms(t0, t4)


def _public_session(session: Session | None, provider_label: str = "fake-LLM", live: bool = False) -> dict | None:
    if session is None:
        return None
    return {
        "id": session.id,
        "gate_id": session.gate_id,
        "state": session.state,
        "prompt": session.prompt,
        "alert_reason": session.alert_reason,
        "silence_remaining_s": (
            round(max(0.0, session.deadline - time.monotonic()), 3) if session.deadline is not None else None
        ),
        "provider_label": provider_label,
        "live_gemini": live,
        "prompt_short": short_prompt(session.prompt),
        "silence_pending": bool(getattr(session, "silence_pending", False)),
        "interrupted": bool(getattr(session, "interrupted", False)),
        "can_continue": bool(getattr(session, "interrupted", False)) and _continue_refusal(session) is None,
    }


_LONG_HEX = re.compile(r"\b([0-9a-f]{8})[0-9a-f]{56}\b")


def short_prompt(prompt: str) -> str:
    """Spoken-friendly prompt: each 64-char digest becomes its first 8 chars. The full prompt is kept too."""
    return _LONG_HEX.sub(r"\1", prompt or "")


def _fleet_public(gate: Gate) -> dict:
    from shipgate.fleet import public

    return public(gate)


def public_gate(gate: Gate) -> dict:
    from shipgate.services import is_demo_gate

    return {
        "id": gate.id,
        "kind": gate.kind,
        # A built-in demo release: ships nothing real, may be answered unpaired over HTTP. The phone page uses it
        # to skip the pairing card and to keep an unpinned phone off other visitors' demos (e2e review, 6 Dec 2026).
        "demo": is_demo_gate(gate),
        "repo": gate.repo,
        "ref": gate.ref,
        "status": gate.status,
        "decision": gate.decision,
        "artefact_sha256": gate.announced_sha256,
        "recomputed_sha256": sha256_hex(gate.artefact) if gate.artefact else gate.announced_sha256,
        "findings": gate.findings,
        "evidence": gate.evidence_text,
        "evidence_nonce": gate.evidence_nonce,
        "verdict": gate.verdict_text,
        "provider": gate.provider,
        "provider_label": gate.provider_label,
        "live_gemini": gate.live_gemini,
        "fail_closed": gate.fail_closed,
        "verdict_pending": gate.verdict_pending,
        "tool_calls": list(gate.tool_calls or []),
        "hold_words": gate.hold_words,
        "session_id": gate.session_id,
        "session": _public_session(
            store.get_session(gate.session_id) if gate.session_id else None,
            gate.provider_label,
            gate.live_gemini,
        ),
        "created_at": gate.created_at,
        "latency": gate.latency,
        "rollout": gate.rollout,
        "campaign_id": gate.campaign_id,
        "blast": gate.blast,
        "transaction": gate.transaction,
        "swap_to": gate.swap_to,
        "shields": list(getattr(gate, "shields", None) or []),
        "checks": list(getattr(gate, "checks", None) or []),
        "tier": dict(getattr(gate, "tier", None) or {}),
        "image_digest": getattr(gate, "image_digest", "") or "",
        "attestation": dict(getattr(gate, "attestation", None) or {}),
        "rollout_name": getattr(gate, "rollout_name", "") or "",
        "identity_sha256": getattr(gate, "identity_sha256", "") or "",
        # Where the package facts came from: {"kind": "live"|"fixture", "label", "chip", "read_at", "package"}.
        "package_source": dict(getattr(gate, "package_source", None) or {}),
        "page": dict(getattr(gate, "page", None) or {}),
        "review_record": dict(getattr(gate, "review_record", None) or {}),
        "audit_events": store.events_for(gate.id),
        "chain": store.chain_report(),
        "package": gate.package,
        # What kind of change this is and the class of incident it is built to catch (change_kinds.py).
        "change_kind": getattr(gate, "change_kind", "") or "",
        "incident_class": getattr(gate, "incident_class", "") or "",
        "headline": getattr(gate, "headline", "") or "",
        "ledger_line": getattr(gate, "ledger_line", "") or "",
        "fleet": _fleet_public(gate),
        "reviewer": _public_reviewer(store.get_session(gate.session_id) if gate.session_id else None),
        "live": dict(getattr(gate, "live", None) or {}),
        "live_provider_label": "gemini-live" if (getattr(gate, "live", None) or {}).get("succeeded") else "off",
        # Measured speech facts for this decision. Not identity, not emotion. See decision_signals.py.
        "signals": decision_signals.safe_gate_signals(gate),
        # Sandbox integration run: checklist rows, live timeline, headline. Empty when none was asked for.
        "sandbox": _public_sandbox(gate),
        # CI links: {"run_url": ...} when the webhook sent a validated GitHub Actions run URL. Empty otherwise.
        "ci": dict(getattr(gate, "ci", None) or {}),
        # The team whose per-team key signed the CI webhook (SHIPGATE_TEAM_KEYS). "" for the single shared key.
        "team": getattr(gate, "team", "") or "",
        # Which door asked for an install (install_source). The laptop label is never here: main adds it only for
        # the owner or the gate's own trial, so anonymous lists, sockets and replies never carry it.
        "source": getattr(gate, "source", "") or "",
        # A laptop install after npm ran: lockfile and snapshot hashes, for the CLI's re-check and restore.
        # Only what the CLI's restore needs. The package list and the advisory baseline stay on the server.
        "installed": {k: v for k, v in (getattr(gate, "installed", None) or {}).items() if k in ("snapshot", "lockfile_sha256")},
    }


def _public_sandbox(gate: Gate) -> dict:
    from shipgate.sandbox_gate import public

    return public(getattr(gate, "sandbox", None))


REVIEWER_FIELDS = ("verdict", "scores", "reasons", "question", "label", "live_gemini", "followups", "transcript", "escalated_to", "model_failed", "voice_check")


def _public_reviewer(session: Session | None) -> dict | None:
    """Latest reviewer verdict on this gate's session, or None before any reason was heard."""
    review = (session.review if session is not None else None) or {}
    if not review.get("verdict"):
        return None
    return {key: review.get(key) for key in REVIEWER_FIELDS if key in review}


def _snapshot(*records) -> "callable":
    """Copy a gate's and a session's fields. Calling the result puts them back."""
    saved = [(obj, copy.deepcopy({k: v for k, v in vars(obj).items() if k != "artefact"})) for obj in records if obj is not None]

    def undo() -> None:
        for obj, fields in saved:
            vars(obj).update(fields)

    return undo


def _audit_decision(undo, gate_id: str, kind: str, payload: dict, ts: str) -> dict:
    """Append a decision event. If it cannot be audited, undo what the decision changed and refuse it."""
    try:
        return store.append_event(gate_id, kind, payload, ts, decision=True)
    except Exception:
        undo()
        raise


def _publish_gate(gate: Gate, extra: dict | None = None) -> None:
    # Queue a Firestore save of the gate and its sessions (no-op unless SHIPGATE_STATE=firestore).
    store.persist_gate(gate.id)
    decision_signals.record_if_changed(gate)
    message = {"type": "gate", "gate": public_gate(gate)}
    if extra:
        message.update(extra)
    store.publish("console", gate.id, message)
    if gate.session_id:
        store.publish("voice", gate.session_id, {"type": "session", "session": _public_session(store.get_session(gate.session_id)), "gate_id": gate.id})


def _open_session(gate: Gate, state: str, prompt: str, reason: str, arm: bool) -> Session:
    session = Session(id=_gid("v_"), gate_id=gate.id, state=state, prompt=prompt, alert_reason=reason)
    if arm:
        store.arm(session, reason, prompt, state)
    store.add_session(session)
    gate.session_id = session.id
    return session


import threading as _threading

_GATE_LOCKS: dict = {}
_GATE_LOCKS_GUARD = _threading.Lock()
DECISION_INTENTS = {"go", "allow_once", "allow_install", "load_it"}
# Calls Ship Gate places after the go, where silence rolls back: a rollout's health alert, an install re-check.
ALERT_REASONS = frozenset({"health_spike", "install_recheck"})
# Final states (review 4 Dec 2026, S1, S4, S5). Nothing spoken, no Live tool, no silence and no ship call moves a
# gate out of one of these back to held, awaiting or rolling out. A new release needs a new gate.
FINAL_STATES = frozenset({"blocked", "rejected", "stopped", "paused", "rolled_back"})
FINAL_REASON = "a new release needs a new gate"


def _set_status(gate: Gate, new: str) -> bool:
    """Move the gate to `new` unless it sits in a final state and `new` is not final. Returns True if moved."""
    if gate.status in FINAL_STATES and new not in FINAL_STATES:
        log.info("gate %s stays %s; refused move to %s", gate.id, gate.status, new)
        return False
    gate.status = new
    return True


def gate_lock(gate_id: str):
    """One re-entrant lock per gate. speak, ship and the background verdict take it, so a verdict that
    lands while a decision is being recorded cannot interleave with it (review finding, 3 Dec 2026)."""
    with _GATE_LOCKS_GUARD:
        lock = _GATE_LOCKS.get(gate_id)
        if lock is None:
            lock = _GATE_LOCKS[gate_id] = _threading.RLock()
        return lock


def verdict_in_background() -> bool:
    """Run the investigator after the gate opens (SHIPGATE_ASYNC_VERDICT: auto, 1 or 0).

    auto: on only for real Gemini with paid calls allowed. The fake model stays synchronous.
    """
    mode = os.environ.get("SHIPGATE_ASYNC_VERDICT", "auto").strip().lower()
    if mode in {"0", "off", "false", "no"}:
        return False
    if mode in {"1", "on", "true", "yes"}:
        return True
    from shipgate.config import paid_calls_allowed

    return llm_mode_is_gemini() and paid_calls_allowed()


def _spawn(fn, *args) -> None:
    """Run fn in a daemon thread. Tests replace this to decide when the verdict lands."""
    import threading

    threading.Thread(target=fn, args=args, daemon=True, name="verdict").start()


def _investigate(text: str, draft: str, tools=None) -> tuple:
    """One investigator call. Returns (verdict, provider, label, live, failed, evidence_text, tool_calls). Never raises.

    tools: an install_tools.ToolBox for an install gate with live facts. evidence_text is then the bundle with the
    tool excerpts, and the verdict's citations are checked against it."""
    try:
        completed = llm.investigate(text, draft) if tools is None else llm.investigate(text, draft, tools)
        return (completed["text"], completed["provider"], completed["label"], completed["live_gemini"], False,
                completed.get("evidence_text") or text, list(completed.get("tool_calls") or []))
    except llm.PaidCallsDisabled as exc:
        provider = "gemini-disabled" if llm_mode_is_gemini() else "unavailable"
        log.warning("model unavailable, fail closed: %s", exc)
        return draft + "\n" + str(exc), provider, provider, False, True, text, []
    except Exception as exc:
        # Timeout, 403, quota or anything else from the model: hold the gate, never a 500, never an allow.
        reason = str(exc) if isinstance(exc, llm.ModelFailed) else f"model failed ({type(exc).__name__}). Fail closed."
        provider = "gemini-failed" if llm_mode_is_gemini() else "unavailable"
        log.warning("model failed, fail closed: %s", type(exc).__name__)
        return draft + "\n" + reason, provider, provider, False, True, text, []


def _results(result: tuple, text: str) -> tuple:
    """The seven fields of an _investigate result; a five-field one (older stubs) keeps the base bundle."""
    return tuple(result[:5]) + ((result[5], result[6]) if len(result) > 5 else (text, []))


def _with_reason(gate: Gate, words: str) -> str:
    """The words, then the investigation's fixed words (gate.hold_words) once the verdict landed on an open gate.

    Never the model's own text: a package can talk a model round, and these words reach the phone and Live."""
    line = gate.hold_words
    if not line or gate.verdict_pending or gate.status not in _OPEN_STATUSES:
        return words
    # A re-run replaces the earlier investigator line (always last, always our fixed opening) instead of adding one.
    return _EARLIER_WORDS.sub("", words) + " " + line


_EARLIER_WORDS = re.compile(r" (?:Gemini|fake-LLM) checked (?:OSV|the registry|install scripts|the file list)\b.*\Z", re.S)


def _note_tools(gate: Gate, tools, tool_calls: list) -> None:
    from shipgate.install_tools import hold_words

    gate.tool_calls = tool_calls
    gate.hold_words = hold_words(tools, tool_calls, gate.provider, gate.status)


def _cohort(provider: str) -> str:
    """Latency cohort from what actually ran: only a landed Gemini call is gemini-text (review, 3 Dec 2026)."""
    if provider == "gemini":
        return "gemini-text"
    if provider in {"gemini-pending", "gemini-failed", "gemini-disabled"}:
        return provider
    return "local-scripted-fake"


def _investigate_hedged(text: str, draft: str, tools=None) -> tuple:
    """The background verdict with one hedged request (see tests/test_verdict_hedge.py).

    If the first call has not answered after SHIPGATE_VERDICT_HEDGE_S (default 8 s; 0 turns it off), a second
    identical call goes out and the first good answer wins. A failure never beats a good answer.
    """
    try:
        hedge_after = float(os.environ.get("SHIPGATE_VERDICT_HEDGE_S", "8"))
    except ValueError:
        hedge_after = 8.0
    if hedge_after <= 0:
        return _investigate(text, draft, tools)
    import contextvars
    from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

    pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="verdict")
    try:
        # copy_context keeps the background deadline (a contextvar) inside the worker threads.
        first = pool.submit(contextvars.copy_context().run, _investigate, text, draft, tools)
        done, _ = wait({first}, timeout=hedge_after)
        if done:
            return first.result()
        log.info("verdict slower than %.1f s; one hedged request", hedge_after)
        second = pool.submit(contextvars.copy_context().run, _investigate, text, draft, tools)
        pending = {first, second}
        failure = None
        while pending:
            done, pending = wait(pending, return_when=FIRST_COMPLETED)
            for future in done:
                result = future.result()
                if not result[4]:
                    return result
                failure = failure or result
        return failure
    finally:
        pool.shutdown(wait=False)


_OPEN_STATUSES = {"awaiting", "held"}


def _tightened_event(gate_id: str, source: str, before: str, after: str, verdict: str, provider: str, citations_ok: bool,
                     extra: dict | None = None) -> None:
    """Audit a route the model made stricter, so a block names its cause: the model's own cited line.

    Called only when `after` is stricter than `before`. Live gate g_48eee6378f01 (4 Dec 2026) went to blocked
    with no event saying why."""
    from shipgate.policy_floor import _RANK

    if _RANK.get(after, 2) <= _RANK.get(before, 2):
        return
    cited = list(dict.fromkeys(re.findall(r"\[E\d+:\d+\]", verdict or "")))
    line = next((row.strip() for row in (verdict or "").splitlines() if row.strip()), "")[:300]
    store.append_event(
        gate_id,
        "verdict.tightened",
        {"source": source, "from": before, "to": after, "provider": provider, "citations": cited,
         "citations_ok": citations_ok, "line": line, **(extra or {})},
        _now(),
    )


_VERDICT_NEXT: dict[str, tuple | None] = {}
_VERDICT_LOCK = _threading.Lock()


def _ask_verdict(gate_id: str, text: str, draft: str, floor: str, tools=None, background: bool = True) -> None:
    """At most one investigator call in flight per gate. Asks while one runs keep only the newest evidence, and one
    re-run covers them when it returns (a burst growing fast costs two calls, not one per member)."""
    with _VERDICT_LOCK:
        if gate_id in _VERDICT_NEXT:
            _VERDICT_NEXT[gate_id] = (text, draft, floor, tools)
            return
        _VERDICT_NEXT[gate_id] = None
    if background:
        _spawn(_verdict_runs, gate_id, text, draft, floor, tools)
    else:
        _verdict_runs(gate_id, text, draft, floor, tools)


def _verdict_runs(gate_id: str, text: str, draft: str, floor: str, tools=None) -> None:
    args: tuple | None = (text, draft, floor, tools)
    error: Exception | None = None
    while args is not None:
        try:
            _complete_verdict(gate_id, *args)
        except Exception as exc:
            # _complete_verdict already held the gate. The newest evidence still gets its run; the error is raised after.
            error = error or exc
        with _VERDICT_LOCK:
            args = _VERDICT_NEXT.pop(gate_id, None)
            if args is not None:
                _VERDICT_NEXT[gate_id] = None
    if error is not None:
        raise error


def _complete_verdict(gate_id: str, text: str, draft: str, floor: str, tools=None) -> None:
    """The background verdict lands. It can only tighten: block blocks, a failure holds."""
    try:
        _land_verdict(gate_id, text, draft, floor, tools)
    finally:
        gate = store.get_gate(gate_id)
        if gate is not None and getattr(gate, "verdict_pending", False) and gate.evidence_text == text:
            # Something failed after the model call: fail closed, never leave the gate pending forever.
            with gate_lock(gate_id):
                gate.fail_closed = True
                if gate.status == "awaiting":
                    gate.status, gate.decision = "held", "hold"
                gate.verdict_pending = False
                store.append_event(gate.id, "verdict.ready", {"provider": "unavailable", "decision": gate.decision, "background": True, "error": True}, _now())
            _publish_gate(gate)


def _land_verdict(gate_id: str, text: str, draft: str, floor: str, tools=None) -> None:
    from shipgate.page import build_page
    from shipgate.policy_floor import suggested_route, tighten_route

    with llm.background_deadline():
        verdict, provider, label, live, failed, extended, tool_calls = _results(_investigate_hedged(text, draft, tools), text)
    route = tighten_route(floor, suggested_route(verdict))
    model_route, model_text = route, verdict
    # Citations count only against the bundle the model saw, tool excerpts included.
    ok, problems = evidence.validate_citations(extended, verdict)
    if not ok:
        verdict = verdict + "\nCitation check failed (" + "; ".join(problems) + "). Fail closed."
        route = "block" if route == "block" else "voice"
    gate = store.get_gate(gate_id)
    if gate is None:
        return
    with gate_lock(gate_id):
        if gate.evidence_text != text:
            # The evidence changed while the model ran (an install burst grew). The newer verdict decides.
            store.append_event(gate.id, "verdict.stale", {"provider": provider}, _now())
            return
        if not failed:
            _tightened_event(gate.id, "investigator", floor, model_route, model_text, provider, ok)
        current = gate.verdict_text or ""
        gate.verdict_text = verdict + current[len(draft):] if current.startswith(draft) else verdict + "\n" + current
        gate.provider, gate.provider_label, gate.live_gemini = provider, label, live
        if failed or not ok:
            gate.fail_closed = True
        if route == "block" and gate.status in _OPEN_STATUSES | {"allow_once_granted", "swap_recommended"}:
            gate.status, gate.decision = "blocked", "block"
        elif gate.fail_closed and gate.status == "awaiting":
            gate.status, gate.decision = "held", "hold"
        if isinstance(gate.latency, dict):
            gate.latency["verdict_ready_ns"] = time.time_ns()
            gate.latency["provider_label"] = label
            gate.latency["cohort"] = _cohort(provider)
            refresh_segments(gate.latency)
        # A go said while pending was refused; give the person one full silence window to say it again.
        session = store.get_session(gate.session_id) if gate.session_id else None
        if session is not None and session.deadline is not None and gate.status in _OPEN_STATUSES:
            from shipgate.config import silence_seconds

            session.deadline = max(session.deadline, time.monotonic() + silence_seconds())
        # Status first, then the pending flag: a ship racing this sees either pending or the final status.
        gate.verdict_pending = False
        gate.evidence_text = extended
        _note_tools(gate, tools, tool_calls)
        if session is not None and tool_calls:
            session.prompt = _with_reason(gate, session.prompt)
            gate.page = build_page(gate.id, gate.session_id, session.prompt)
        store.append_event(gate.id, "verdict.ready", {"provider": provider, "live_gemini": live, "decision": gate.decision, "background": True,
                                                      "tool_calls": tool_calls}, _now())
    log.info("gate=%s verdict landed provider=%s route=%s status=%s fail_closed=%s", gate.id, provider, route, gate.status, gate.fail_closed)
    _publish_gate(gate)


def _finish(
    *,
    kind: str,
    repo: str,
    ref: str,
    artefact: bytes,
    announced: str,
    findings: list[Finding],
    meta: dict,
    package: str,
    started: float,
    marks: dict,
    blast: dict | None = None,
    transaction: dict | None = None,
    one_shot: bool = False,
    codeowners: str = "",
    signals: dict | None = None,
    t0_server_ns: int | None = None,
    t0_client_ns: int | None = None,
    t1_ns: int | None = None,
    team: str = "",
) -> Gate:
    gate_id = _gid("g_")
    fp = triage.fingerprint(package, [item.rule_id for item in findings])
    prior = store.remember_campaign(fp, gate_id)
    campaign_id = prior or ("c_" + fp[:8])
    if prior and findings and not _approved_rerelease(fp, gate_id, repo):
        findings.append(Finding("campaign-memory", "medium", f"matches earlier campaign {prior}", prior))
    header = f"gate {gate_id} kind={kind} package={package or repo}"
    text, nonce, findings = evidence.build_bundle(header, findings, meta)
    evidence_ready_ns = time.time_ns()
    route = "clear" if one_shot else triage.route_for(findings)
    floor = route
    draft = evidence.deterministic_verdict(route, findings)
    pending = (not one_shot) and verdict_in_background()
    from shipgate.install_tools import for_meta

    tools = None if one_shot else for_meta(kind, meta)
    base_text, tool_calls = text, []
    if pending:
        # The phone rings now with the fixed plain reasons; the model verdict lands later and can only tighten.
        pending_label = "gemini-pending" if llm_mode_is_gemini() else "model-pending"
        verdict, provider, label, live, provider_failed = draft, pending_label, pending_label, False, False
    else:
        verdict, provider, label, live, provider_failed, text, tool_calls = _results(_investigate(text, draft, tools), text)
    if not one_shot:
        from shipgate.policy_floor import suggested_route, tighten_route

        route = tighten_route(floor, suggested_route(verdict))
    model_route, model_text = route, verdict
    ok, problems = evidence.validate_citations(text, verdict)
    fail_closed = provider_failed or not ok
    if not ok:
        verdict = verdict + "\nCitation check failed (" + "; ".join(problems) + "). Fail closed."
        route = "voice" if route != "block" else "block"
    if one_shot:
        status, decision = "allowed_once", "allow"
        fail_closed = False
    elif route == "clear" and not fail_closed:
        status, decision = "awaiting", "hold"
    elif route == "block":
        status, decision = "blocked", "block"
    elif fail_closed:
        status, decision = "held", "hold"
    else:
        status, decision = "awaiting", "hold"
    from shipgate.governance import release_blocked

    blocked, _why = release_blocked()
    if blocked and decision == "allow":
        status, decision = "held", "hold"
        fail_closed = True
    verdict_ready_ns = time.time_ns()
    latency = {
        # QA (3 Dec 2026): the live Gemini service labelled its gates "local-scripted-fake".
        "cohort": _cohort(provider),
        "provider_label": label,
        "live_gemini": False,
        "t0_ci_trigger_ns": t0_client_ns,
        "t0_server_ns": t0_server_ns or time.time_ns(),
        "t1_scan_complete_ns": t1_ns or time.time_ns(),
        "evidence_ready_ns": evidence_ready_ns,
        "verdict_ready_ns": verdict_ready_ns,
        "t2_server_ns": None,
        "t2_client_ns": None,
        "t2_voice_alert_spoken_ns": None,
        "t3_owner_speech_done_ns": None,
        "t4_hash_verified_release_ns": None,
    }
    refresh_segments(latency)
    gate = Gate(
        id=gate_id,
        kind=kind,
        repo=repo,
        ref=ref,
        status=status,
        announced_sha256=announced,
        artefact=artefact,
        findings=[item.to_dict() for item in findings],
        evidence_text=text,
        evidence_nonce=nonce,
        verdict_text=verdict,
        provider=provider,
        provider_label=label,
        live_gemini=live,
        fail_closed=fail_closed,
        decision=decision,
        created_at=_now(),
        latency=latency,
        rollout={"percent": 0, "paused": False, "error_rate": None, "baseline_error_rate": None},
        campaign_id=campaign_id,
        blast=blast or {},
        transaction=transaction or {"present": False, "flagged": False, "reasons": []},
        package=package,
        fingerprint=fp,
        codeowners=codeowners,
        verdict_pending=pending,
        verdict_pending_at=time.time() if pending else 0.0,
        team=team,
    )
    _note_tools(gate, tools, tool_calls)
    from shipgate.risk import tier_from_signals

    gate.tier = tier_from_signals(
        findings,
        {"blast": (blast or {}).get("impact") if isinstance(blast, dict) else "", "kind": kind, "summary": package or repo, **(signals or {})},
    )
    store.add_gate(gate)
    ts = gate.created_at
    store.append_event(gate.id, "gate.opened", {"kind": kind, "repo": repo, "decision": decision}, ts)
    store.append_event(gate.id, "scan.completed", {"findings": len(findings), "route": route}, ts)
    if not one_shot and not pending and not provider_failed:
        _tightened_event(gate.id, "investigator", floor, model_route, model_text, provider, ok)
    store.append_event(gate.id, "evidence.ready", {"nonce": nonce, "chars": len(text)}, ts)
    if pending:
        store.append_event(gate.id, "verdict.pending", {"provider": provider, "decision": decision}, ts)
    else:
        store.append_event(gate.id, "verdict.ready", {"provider": provider, "live_gemini": live, "decision": decision}, ts)
    store.append_event(gate.id, "tier.recorded", {"tier": gate.tier["tier"], "reason": gate.tier["reason"]}, ts)
    if status == "awaiting":
        if gate.tier.get("level") == "clean":
            prompt = gate.tier["reason"] + f" Hash {announced}."
        else:
            prompt = (
                f"Here is why this is held. {gate.tier['reason']} Artefact {announced}. "
                "Say why you need it, then go, allow, or block. Silence keeps it blocked."
            )
        if (transaction or {}).get("_readback_mismatch"):
            scanned = transaction.get("scanned") or {}
            parsed = transaction.get("readback") or {}
            prompt += (
                f" Read-back scanned from {scanned.get('from')} to {scanned.get('to')}"
                f" amount {scanned.get('amount')}."
                f" Parsed from {parsed.get('from')} to {parsed.get('to')}"
                f" amount {parsed.get('amount')}."
            )
        elif (transaction or {}).get("present"):
            prompt += (
                f" Read-back: from {transaction.get('from')} to {transaction.get('to')}"
                f" amount {transaction.get('amount')}."
            )
        _open_session(gate, "awaiting_decision", prompt, "voice", True)
        store.append_event(gate.id, "voice.alerted", {"session_id": gate.session_id, "reason": gate.tier.get("level")}, ts)
    else:
        _open_session(
            gate,
            "awaiting_decision",
            "Here is why this is held. " + gate.tier["reason"] + f" Artefact {announced}. Silence keeps it blocked.",
            "voice",
            True,
        )
        store.append_event(gate.id, "voice.alerted", {"session_id": gate.session_id, "reason": gate.tier.get("level")}, ts)
    opened = store.get_session(gate.session_id) if gate.session_id else None
    if opened is not None:
        opened.prompt = _with_reason(gate, opened.prompt)
    if opened is not None and silence_starts_on() == "spoken":
        # The countdown starts when the phone says the prompt finished speaking, not at gate open.
        opened.deadline = None
        opened.silence_pending = True
    from shipgate.page import build_page

    spoken = store.get_session(gate.session_id).prompt if gate.session_id else gate.tier["reason"]
    gate.page = build_page(gate.id, gate.session_id, spoken)
    store.append_event(gate.id, "page.pushed", {"sent": False, "transport": gate.page["transport"], "screen": "why"}, ts)
    log.info(
        "gate=%s decision=%s provider=%s live_gemini=%s fail_closed=%s",
        gate.id,
        decision,
        provider,
        live,
        fail_closed,
    )
    _publish_gate(gate)
    if pending:
        _ask_verdict(gate.id, base_text, draft, floor, tools)
    return gate


# Package facts a caller may send to /api/v1/preinstall. With none of them, the server reads them itself.
PREINSTALL_EVIDENCE_KEYS = (
    "published_at",
    "scripts",
    "publisher",
    "resolved",
    "file_sha256",
    "manifest_integrity",
    "lock_integrity",
    "source_excerpt",
    "diff_text",
    "added_packages",
)


def _bare_install(body: dict) -> tuple[str, str] | None:
    """(name, version) when the body names one npm package and carries no package facts."""
    if str(body.get("phase") or "install") != "install" or str(body.get("ecosystem") or "npm") != "npm":
        return None
    if any(key in body for key in PREINSTALL_EVIDENCE_KEYS):
        return None
    name, version = str(body.get("package_name") or "").strip(), str(body.get("version") or "").strip()
    return (name, version) if name and version else None


INSTALL_SOURCES = {"install-guard": "laptop npm guard", "shipgate-cli": "shipgate install", "registry-proxy": "registry proxy"}


def install_source(requested_by: object) -> str:
    """Which door asked for an install, in words. Anything unknown is "" (shown as "source not recorded")."""
    return INSTALL_SOURCES.get(requested_by, "") if isinstance(requested_by, str) else ""


def laptop_decision(gate: Gate) -> str:
    """The Laptops panel word for where an install gate stands."""
    if gate.status in ("clear", "allow_once_granted", "installed"):
        return "allowed"
    return "blocked" if gate.status in ("blocked", "rejected") else "held"


def _tag_install(gate_id: object, body: dict) -> None:
    """Record the door and the laptop label on an install gate. The label only updates a laptop row that a signed
    heartbeat or a registry token created: an unsigned install never creates one and never sets its guard state."""
    gate = store.get_gate(str(gate_id or ""))
    if gate is None:
        return
    gate.source = install_source(body.get("requested_by"))
    gate.laptop = clean_laptop(body.get("laptop"))
    store.persist_gate(gate.id)
    if gate.laptop:
        package = f"{gate.package or gate.repo}@{gate.ref}" if gate.ref else (gate.package or gate.repo)
        store.note_laptop(gate.team, gate.laptop, decision={"package": package, "decision": laptop_decision(gate), "gate_id": gate.id})


def run_preinstall(body: dict, team: str = "") -> dict:
    from shipgate import registry_live
    from shipgate.preinstall import _check, evaluate

    bare = _bare_install(body)
    if bare and registry_live.enabled():
        # One source of truth: the same live lookup and checks as the spoken "install <name>@<version>".
        from shipgate.services import begin_dev_install

        opened = begin_dev_install(*bare, dependencies=body.get("dependencies"), team=team)
        report = {
            "decision": opened.get("decision") or "block",
            "status": opened.get("status"),
            "gate_id": opened.get("gate_id"),
            "session_id": opened.get("session_id"),
            "reasons": opened.get("reasons") or [],
            "identity_sha256": opened.get("identity_sha256") or "",
            "package_source": opened.get("package_source"),
            "checks": (opened.get("gate") or {}).get("checks") or [],
            "phase": "install",
            "install": False,
            "live_lookup": True,
            "live_gemini": False,
        }
        _tag_install(report["gate_id"], body)
        return report
    started = time.perf_counter()
    report = evaluate(body)
    if bare:
        # No facts were sent and this gate does not read the registry. Say so first; still fail closed.
        off = _check(
            "registry",
            "registry lookup",
            "block",
            "package facts were not sent and the live registry lookup is off on this gate (SHIPGATE_REGISTRY is not live); fail closed",
        )
        report["checks"].insert(0, off)
        report["reasons"].insert(0, off["reason"])
        report["decision"] = "block"
    findings = [
        Finding(
            f"preinstall-{item['id']}",
            "block" if item["decision"] == "block" else "high",
            item["reason"],
            item["name"],
        )
        for item in report["checks"]
        if item["decision"] != "allow"
    ]
    artefact = canonical({"package_name": body.get("package_name"), "decision": report["decision"]})
    gate = _finish(
        kind="preinstall",
        repo=str(body.get("package_name") or body.get("ecosystem") or "package"),
        ref=str(body.get("version") or ""),
        artefact=artefact,
        announced=sha256_hex(artefact),
        findings=findings,
        meta={"phase": report["phase"]},
        package=str(body.get("package_name") or ""),
        started=started,
        marks={"t0": started, "t1": time.perf_counter()},
        codeowners=str(body.get("codeowners") or ""),
        team=team,
    )
    gate.checks = report["checks"]
    gate.identity_sha256 = report.get("identity_sha256") or ""
    session = store.get_session(gate.session_id) if gate.session_id else None
    why = (report.get("why") or {}).get("text") or ""
    if session is not None and report["decision"] != "allow" and why:
        evidence = " ".join(report.get("reasons") or [])
        session.prompt = why + ((" " + evidence) if evidence else "")
        from shipgate.page import build_page

        gate.page = build_page(gate.id, gate.session_id, session.prompt)
    elif session is not None and gate.tier.get("level") == "clean":
        session.prompt = gate.tier["reason"]
        from shipgate.page import build_page

        gate.page = build_page(gate.id, gate.session_id, session.prompt)
    store.append_event(
        gate.id,
        "preinstall.checked",
        {
            "decision": report["decision"],
            "phase": report["phase"],
            "reasons": report["reasons"],
            "live_lookup": report["live_lookup"],
        },
        _now(),
    )
    if report["decision"] != "allow":
        store.append_event(
            gate.id,
            "preinstall.ticket",
            {"sent": False, "reason": "GitHub ticket creation is off"},
            _now(),
        )
    report["gate_id"] = gate.id
    report["session_id"] = gate.session_id
    report["status"] = gate.status
    for event in report.get("waivers") or []:
        store.append_event(gate.id, event["kind"], event, _now())
    _tag_install(gate.id, body)
    _publish_gate(gate)
    return report


def llm_mode_is_gemini() -> bool:
    from shipgate.config import llm_mode

    return llm_mode() == "gemini"


def _decode_tarball(body: dict) -> tuple[bytes, Finding | None]:
    raw = body.get("tarball_b64")
    if not raw:
        return b"", None
    try:
        return base64.b64decode(raw, validate=True), None
    except Exception:
        return b"", Finding("resolution-failed", "block", "tarball encoding failed; fail closed")


def check_install(body: dict, team: str = "") -> dict:
    started = time.perf_counter()
    t0_server = time.time_ns()
    marks = {"t0": started, "t1": started}
    name = str(body.get("package_name") or "").strip()
    if body.get("resolution_error") or not name:
        finding = triage.resolution_failed(str(body.get("resolution_error") or "package name missing"))
        artefact = canonical({"error": finding.detail, "package_name": name})
        gate = _finish(
            kind="install",
            repo=name or "unresolved",
            ref=str(body.get("version") or ""),
            artefact=artefact,
            announced=sha256_hex(artefact),
            findings=[finding],
            meta={"error": finding.detail},
            package=name,
            started=started,
            marks=marks,
            team=team,
        )
        gate.fail_closed = True
        _tag_install(gate.id, body)
        return _install_body(gate)
    tarball, terror = _decode_tarball(body)
    dependencies = triage.extract_deps(body.get("dry_run"), body.get("dependencies"))
    artefact = install_material(body, dependencies, tarball)
    announced = sha256_hex(artefact)
    findings: list[Finding] = []
    if terror:
        findings.append(terror)
    scanned = scan.scan_tarball(
        tarball,
        scripts=body.get("scripts") or {},
        known_fingerprints=store.fingerprint_index(),
    ) if tarball else None
    if scanned:
        findings.extend(scanned.findings)
    findings.extend(triage.triage_metadata({**body, "package_name": name}, dependencies))
    advised = advisories.package_advisories(dependencies, name, body.get("version"))
    findings.extend(advised)
    marks["t1"] = time.perf_counter()
    t1_ns = time.time_ns()
    one_shot = store.consume_one_shot(announced, team)
    gate = _finish(
        kind="install",
        repo=name,
        ref=str(body.get("version") or ""),
        artefact=artefact,
        announced=announced,
        findings=findings,
        meta=_untrusted(body, dependencies),
        package=name,
        started=started,
        marks=marks,
        one_shot=one_shot,
        t0_server_ns=t0_server,
        t0_client_ns=body.get("t0_ci_trigger_ns"),
        t1_ns=t1_ns,
        team=team,
    )
    from shipgate.preinstall import advisory_items

    # Dependency advisories are grouped into at most five spoken risks. The package's own stay as they are.
    own = f"{name}@{body.get('version') or ''}"
    pairs = [(str(dep.get("name") or ""), str(dep.get("version") or "")) for dep in dependencies] + [(name, str(body.get("version") or ""))]
    items = [item for item in advisory_items(advised, pairs) if item["package"] != own]
    if items:
        blocks = any(item["kind"] in ("malicious", "unknown") for item in items)
        gate.checks = [{"id": "deps", "name": "dependencies", "decision": "block" if blocks else "hold",
                        "reason": " ".join(item["text"] for item in items[:4]), "items": items}]
        store.persist_gate(gate.id)  # _finish already saved the gate; save it again with the deps check
    if one_shot:
        store.append_event(gate.id, "allow_once.consumed", {"artefact_sha256": announced}, _now())
    if scanned:
        for digest, rule_id, path in scanned.remember:
            store.remember_fingerprint(digest, gate.id, rule_id, path)
    for event in advisories.waiver_events(body, datetime.now(timezone.utc)):
        store.append_event(gate.id, event["kind"], event, _now())
    _tag_install(gate.id, body)
    return _install_body(gate)


def _untrusted(body: dict, dependencies: list[dict]) -> dict:
    return {
        "description": body.get("description") or "",
        "dependencies": dependencies[:50],
        "package_name": body.get("package_name"),
        "scripts": body.get("scripts") or {},
        "version": body.get("version"),
    }


def _install_body(gate: Gate) -> dict:
    return {
        "decision": gate.decision,
        "status": gate.status,
        "gate_id": gate.id,
        "session_id": gate.session_id,
        "artefact_sha256": gate.announced_sha256,
        "reasons": [item["summary"] for item in gate.findings],
        "findings": gate.findings,
        "provider": gate.provider,
        "provider_label": gate.provider_label,
        "live_gemini": gate.live_gemini,
        "fail_closed": gate.fail_closed,
        "session": _public_session(
            store.get_session(gate.session_id) if gate.session_id else None,
            gate.provider_label,
            gate.live_gemini,
        ),
        "page": dict(gate.page or {}),
        "verdict": gate.verdict_text,
    }


def _with_readback(raw: str | None, decoded: dict) -> dict:
    if not raw:
        return decoded
    try:
        back = analyse.read_back_transaction(raw)
    except json.JSONDecodeError:
        return decoded
    updated = dict(decoded)
    updated["readback"] = back["parsed"]
    updated["scanned"] = back["scanned"]
    if back["mismatch"]:
        updated["flagged"] = True
        reasons = list(updated.get("reasons") or [])
        reasons.append("read-back does not match the parsed fields")
        updated["reasons"] = reasons
        updated["_readback_mismatch"] = True
    return updated


def _tar_text(texts: dict[str, str], suffix: str) -> str | None:
    for path, text in texts.items():
        if path == suffix or path.endswith("/" + suffix):
            return text
    return None


def _vendored_reader(raw: bytes, texts: dict[str, str], body: dict):
    """Read a file: dependency's tarball for the gate. First from the artefact (next to its package.json),
    then from the signed webhook's "vendored" field ({repo path: base64}). Bytes only; nothing runs.
    The lockfile integrity check (e2) binds field bytes to the lockfile inside the artefact.
    """
    import posixpath

    from shipgate import ci_deps

    root = ""
    for path in texts:
        if path == "package.json" or path.endswith("/package.json"):
            if not root or path.count("/") < root.count("/") + 1:
                root = posixpath.dirname(path)
            if path.count("/") <= 1:
                break
    supplied = body.get("vendored") if isinstance(body.get("vendored"), dict) else {}

    def read(rel: str) -> tuple[bytes | None, str]:
        data, problem = scan.read_member(raw, posixpath.join(root, rel) if root else rel, ci_deps.VENDORED_MAX_BYTES)
        if data is not None:
            return data, ""
        encoded = supplied.get(rel)
        if not isinstance(encoded, str):
            return None, problem
        if len(encoded) > (ci_deps.VENDORED_MAX_BYTES // 3) * 4 + 4:
            return None, f"{rel[:120]} is over the {ci_deps.VENDORED_MAX_BYTES} byte cap"
        try:
            return base64.b64decode(encoded, validate=True), ""
        except Exception:
            return None, f"{rel[:120]} is not valid base64"

    return read


def open_ci(body: dict) -> dict:
    started = time.perf_counter()
    t0_server = time.time_ns()
    if body.get("artefact_b64"):
        return _open_ci_tarball(body, started, t0_server)
    marks = {"t0": started}
    files = dict(body.get("files") or {})
    artefact = ci_material(files, str(body.get("commit_sha") or ""))
    announced = sha256_hex(artefact)
    dockerfile = files.get("Dockerfile")
    manifest = None
    if "jdk-image-manifest.json" in files:
        try:
            manifest = json.loads(files["jdk-image-manifest.json"])
        except json.JSONDecodeError:
            manifest = None
    transaction = body.get("transaction")
    if transaction is None and "transactions/route.json" in files:
        try:
            transaction = json.loads(files["transactions/route.json"])
        except json.JSONDecodeError:
            transaction = {"kind": "unreadable", "to": ""}
    decoded = analyse.decode_transaction(transaction)
    decoded = _with_readback(files.get("transactions/route.json"), decoded)
    dependencies = triage.extract_deps(None, body.get("dependencies"))
    meta_body = {
        "package_name": body.get("package_name") or body.get("repo") or "",
        "version": body.get("package_version"),
        "scripts": body.get("scripts") or {},
        "file_names": list(files),
        "published_at": body.get("published_at"),
        "publisher": body.get("publisher"),
        "previous_publisher": body.get("previous_publisher"),
        "description": body.get("description") or "",
    }
    findings = triage.triage_metadata(meta_body, dependencies)
    findings.extend(advisories.package_advisories(dependencies, meta_body["package_name"], body.get("package_version")))
    findings.extend(advisories.jdk_findings(dockerfile, manifest))
    findings.extend(triage.fleet_canary_findings(files))
    from shipgate.change_checks import ci_change_checks, ci_findings

    findings.extend(ci_findings(body))
    changed = ci_change_checks(body.get("changes") or [], files) if body.get("changes") else None
    if changed:
        findings.extend(changed["findings"])
    if decoded.get("flagged"):
        findings.append(
            Finding(
                "transaction-destination",
                "high",
                "transaction destination needs a person",
                "; ".join(decoded.get("reasons") or []),
            )
        )
    if decoded.get("_readback_mismatch"):
        findings.append(
            Finding(
                "transaction-readback",
                "high",
                "transaction read-back does not match the parsed fields",
                str(decoded.get("readback")),
            )
        )
    marks["t1"] = time.perf_counter()
    t1_ns = time.time_ns()
    blast = analyse.blast_radius(
        list(files),
        body.get("codeowners") or files.get("CODEOWNERS") or "",
        decoded,
        body.get("blame_root"),
    )
    owners = body.get("codeowners") or files.get("CODEOWNERS") or ""
    gate = _finish(
        kind="ci",
        repo=str(body.get("repo") or "repo"),
        ref=str(body.get("ref") or ""),
        artefact=artefact,
        announced=announced,
        findings=findings,
        meta={"files": list(files), "transaction": decoded, "description": meta_body["description"]},
        package=meta_body["package_name"],
        started=started,
        marks=marks,
        blast=blast,
        codeowners=owners,
        transaction=decoded,
        t0_server_ns=t0_server,
        t0_client_ns=body.get("t0_ci_trigger_ns"),
        t1_ns=t1_ns,
        signals={"headline": changed["headline"]} if changed and changed["headline"] else None,
        team=str(body.get("team") or ""),  # verified signer, on the gate before any save or publish
    )
    from shipgate.change_kinds import incident_class, kind_for_ci

    gate.change_kind = kind_for_ci(files)
    if changed:
        _attach_change_checks(gate, changed)
    gate.incident_class = incident_class(gate.change_kind)
    _note_run_url(gate, body)
    if body.get("sandbox_expected"):
        sandbox_expect(gate, body.get("sandbox_timeout_s"))
    return public_gate(gate)


def _note_ledger(gate: Gate, deps) -> None:
    """Release to laptop: a malicious dependency blocks that version on every laptop of the team. Then each
    dependency's ledger row lists this release. A spoken block of the whole release is not copied to its packages."""
    from shipgate import ledger

    for name, version, file_hash, reason, who in deps.malicious:
        ledger.block(gate.team, "npm", name, version, file_hash, gate_id=gate.id, who=who, reason=reason)
    for name, version, file_hash in deps.pairs:
        ledger.note_release(gate.team, "npm", name, version, file_hash, gate.id)


class ArtefactRejected(Exception):
    pass


def _attach_change_checks(gate: Gate, changed: dict) -> None:
    """Show the CI config and content checks on the gate. A dependency change keeps its own kind."""
    gate.checks = list(getattr(gate, "checks", None) or []) + changed["checks"]
    if changed["headline"]:
        gate.headline = changed["headline"]
    if changed["kind"] and getattr(gate, "change_kind", "") in {"", "release", "config"}:
        from shipgate.change_kinds import incident_class

        gate.change_kind = changed["kind"]
        gate.incident_class = incident_class(gate.change_kind)
    store.append_event(
        gate.id,
        "ci.changes",
        {"files": [{"file": c["file"], "check": c["id"], "decision": c["decision"]} for c in changed["checks"]]},
        _now(),
    )


def _note_run_url(gate: Gate, body: dict) -> None:
    """Keep the CI run link the route already validated, and the team whose key signed the webhook.

    The run link is a label. The team is not: it is set only from the verified x-shipgate-team header, and it
    decides which trial phone may answer this gate (main._paired) and which trial key may act on it.
    """
    url = str(body.get("run_url") or "")
    team = str(body.get("team") or "")
    if team:
        gate.team = team
        store.append_event(gate.id, "ci.signed", {"team": team}, _now())
    if url:
        gate.ci = {"run_url": url}
    if url or team:
        _publish_gate(gate)


def _open_ci_tarball(body: dict, started: float, t0_server: int) -> dict:
    encoded = body["artefact_b64"]
    limit = (scan.COMPRESSED_MAX // 3) * 4 + 4
    if not isinstance(encoded, str) or len(encoded) > limit:
        raise ArtefactRejected("fail closed: artefact over the compressed cap")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except Exception as exc:
        raise ArtefactRejected("fail closed: artefact is not valid base64") from exc
    announced = sha256_hex(raw)
    scanned = scan.scan_tarball(raw, scripts={})
    package_text = _tar_text(scanned.texts, "package.json")
    package = {}
    if package_text:
        try:
            package = json.loads(package_text)
        except json.JSONDecodeError:
            package = {}
    dockerfile = _tar_text(scanned.texts, "Dockerfile")
    manifest_text = _tar_text(scanned.texts, "jdk-image-manifest.json")
    manifest = None
    if manifest_text:
        try:
            manifest = json.loads(manifest_text)
        except json.JSONDecodeError:
            manifest = None
    route_text = _tar_text(scanned.texts, "transactions/route.json")
    transaction = None
    if route_text:
        try:
            transaction = json.loads(route_text)
        except json.JSONDecodeError:
            transaction = {"kind": "unreadable", "to": ""}
    decoded = analyse.decode_transaction(transaction)
    decoded = _with_readback(route_text, decoded)
    meta_body = {
        "package_name": package.get("name") or body.get("repo") or "artefact",
        "version": package.get("version"),
        "scripts": package.get("scripts") or {},
        "file_names": list(scanned.texts),
        "description": package.get("description") or "",
    }
    findings = list(scanned.findings)
    findings.extend(triage.triage_metadata(meta_body, []))
    findings.extend(advisories.jdk_findings(dockerfile, manifest))
    findings.extend(triage.fleet_canary_findings(scanned.texts))
    # Each dependency the artefact's package.json lists gets the same checks as 'install <name>@<version>'.
    from shipgate import ci_deps

    team = str(body.get("team") or "")  # verified signer; "" is the shared CI team
    deps = ci_deps.check_artefact(package, _tar_text(scanned.texts, "package-lock.json"), _vendored_reader(raw, scanned.texts, body), team)
    findings.extend(deps.findings)
    from shipgate.change_checks import ci_change_checks

    # Changed config and content files, checked against the copy inside the artefact (B6, B13).
    changed = ci_change_checks(body.get("changes") or [], scanned.texts) if body.get("changes") else None
    if changed:
        findings.extend(changed["findings"])
    # Page scripts (e15) and workflows (e3) inside the artefact, against any base-branch copy sent.
    from shipgate.change_checks import artefact_surface_checks

    surfaces = artefact_surface_checks(
        [item.path for item in scanned.files],
        scanned.texts,
        lambda path: scan.read_member(raw, path, scan.PER_FILE_MAX),
        body.get("changes") or [],
    )
    findings.extend(surfaces["findings"])
    headline = _first_headline(changed, surfaces)
    if decoded.get("flagged"):
        findings.append(
            Finding(
                "transaction-destination",
                "high",
                "transaction destination needs a person",
                "; ".join(decoded.get("reasons") or []),
            )
        )
    if decoded.get("_readback_mismatch"):
        findings.append(
            Finding(
                "transaction-readback",
                "high",
                "transaction read-back does not match the parsed fields",
                str(decoded.get("readback")),
            )
        )
    t1_ns = time.time_ns()
    meta = {"package": meta_body["package_name"], "commit_sha": body.get("commit_sha")}
    if deps.changes:
        meta["dependencies"] = deps.changes
    if deps.fenced:
        # Registry text is untrusted. build_bundle puts meta inside the nonce fence.
        meta["registry"] = deps.fenced
    if deps.ledger_facts:
        # A person's spoken reason from the team ledger. Untrusted: inside the nonce fence only.
        meta["ledger"] = deps.ledger_facts
    gate = _finish(
        kind="ci",
        repo=str(body.get("repo") or meta_body["package_name"]),
        ref=str(body.get("ref") or ""),
        artefact=raw,
        announced=announced,
        findings=findings,
        meta=meta,
        # The board shows "service / change": the change is the dependency when the release adds one.
        package=deps.label or meta_body["package_name"],
        started=started,
        marks={"t0": started, "t1": time.perf_counter()},
        # Who may approve (base-branch CODEOWNERS from the release script). Dropped here before 4 Dec 2026.
        codeowners=str(body.get("codeowners") or ""),
        transaction=decoded,
        t0_server_ns=t0_server,
        t0_client_ns=body.get("t0_ci_trigger_ns"),
        t1_ns=t1_ns,
        signals={"headline": headline} if headline else None,
        team=str(body.get("team") or ""),  # verified signer, on the gate before any save or publish
    )
    if deps.changes or deps.findings:
        from shipgate.change_kinds import incident_class
        from shipgate.services import _repoint_excerpts

        gate.ledger_line = deps.ledger_line
        gate.checks = deps.checks
        gate.package_source = deps.source
        gate.change_kind = "dependency"
        gate.incident_class = incident_class("dependency")
        for item in gate.findings:
            if item.get("rule_id") in deps.sources:
                item["source"] = deps.sources[item["rule_id"]]
        _repoint_excerpts(gate)
        _publish_gate(gate)
    if changed:
        _attach_change_checks(gate, changed)
        _publish_gate(gate)
    if surfaces["checks"]:
        _attach_change_checks(gate, surfaces)
        if headline:
            gate.headline = headline
        _publish_gate(gate)
    _note_ledger(gate, deps)
    _note_run_url(gate, body)
    if body.get("sandbox_expected"):
        sandbox_expect(gate, body.get("sandbox_timeout_s"))
    return public_gate(gate)


def _first_headline(*results: dict | None) -> str:
    """The spoken headline: the first block across the checks, else the first hold."""
    for wanted in ("block", "hold"):
        for result in results:
            for item in (result or {}).get("checks") or []:
                if item.get("decision") == wanted:
                    return str(item.get("headline") or item.get("reason") or "")
    return ""


# Every intent parse_intent can return. A scripted intent outside this list is treated as "unknown"
# (review 6 Dec 2026, C1: a made-up intent counted as accepted and cleared the silence rollback).
KNOWN_INTENTS = frozenset(
    {
        "barge", "start_release", "hold", "rollback", "swap", "allow_once", "go", "widen", "load_it",
        "block_install", "allow_install", "reason", "unknown",
    }
)

# A go is one of these whole phrases (after punctuation is dropped), or a Hindi "go kar do" / "go karo".
# "go back", "go no further" and "confirm nothing" are not a go (review 6 Dec 2026, I5).
GO_PHRASES = frozenset(
    {
        "go", "go ahead", "go for it", "go go", "go now", "go please", "go ahead please", "go ahead now",
        "go ahead and ship", "go ahead and ship it", "confirm", "confirm it", "confirmed", "confirm go",
    }
)


def _go_with_digest(cleaned: str) -> bool:
    """"go 5b84", "go e3dac0fe..." or "go five bee eight four": go followed only by hex characters, number words
    or letter names (at least 4 characters), the digest read aloud.
    The hash check still decides; this only keeps "go back" or "go home" from counting as a go."""
    head, _, tail = cleaned.partition(" ")
    if head not in {"go", "confirm"} or not tail:
        return False
    from shipgate.live_relay import SPOKEN_HEX

    tokens = tail.split()
    if not all(re.fullmatch(r"[0-9a-f]+", token) or token in SPOKEN_HEX for token in tokens):
        return False
    return len("".join(SPOKEN_HEX.get(token, token) for token in tokens)) >= 4


def parse_intent(text: str) -> tuple[str, str]:
    cleaned = " ".join(text.strip().lower().replace(".", " ").replace(",", " ").split())
    if cleaned in {"ruk jao", "ruko", "wait wait"} or "ruk jao" in cleaned:
        return "barge", ""
    if cleaned.startswith("ship "):
        return "start_release", cleaned[5:].strip()
    if any(token in f" {cleaned} " for token in (" mat ", " nahi ", " nahin ")) and ("widen" in cleaned or "go" in cleaned):
        return "hold", ""
    # Roll back only tightens. It never needs a reviewer pass or a hash.
    if cleaned.startswith(("roll back", "rollback", "roll it back")) or "rollback kar" in cleaned or "roll back kar" in cleaned:
        return "rollback", ""
    for marker in ("swap karo ", "swap kar do ", "swap to ", "swap "):
        if cleaned.startswith(marker) or f" {marker}" in f" {cleaned}":
            rest = cleaned.split(marker, 1)[1]
            rest = rest.replace(" pe", "").replace(" par", "").strip()
            return "swap", rest
    if cleaned == "swap":
        return "swap", ""
    if "allow once kar" in cleaned or cleaned == "allow once" or cleaned.startswith("allow once"):
        return "allow_once", ""
    if "go kar do" in cleaned or "go karo" in cleaned or cleaned in GO_PHRASES or _go_with_digest(cleaned):
        return "go", ""
    if any(phrase in cleaned for phrase in ("hold karo", "hold kar do", "ise rok", "rok do")) or cleaned.startswith("hold") or cleaned in {
        "no",
        "stop",
        "do not ship",
        "don't ship",
    }:
        return "hold", ""
    if "widen kar" in cleaned or cleaned.startswith("widen"):
        return "widen", ""
    if cleaned in {"load it", "load"} or cleaned.startswith("load it"):
        return "load_it", ""
    if cleaned in {"block", "block it"}:
        return "block_install", ""
    if cleaned == "allow" or cleaned.startswith("allow this"):
        return "allow_install", ""
    if "just needed" in cleaned or cleaned.startswith("i need") or cleaned.startswith("because") or cleaned.startswith("reason "):
        return "reason", ""
    return "unknown", ""


def _shipped(gate: Gate) -> bool:
    """True once the ship tool has run for this gate (a tool.go event)."""
    return any(event.get("kind") == "tool.go" for event in store.events_for(gate.id))


def barge_in(session_id: str, text: str = "") -> dict:
    """Takes the gate lock, like speak and ship (review 6 Dec 2026, I10)."""
    session = store.get_session(session_id)
    gate_id = session.gate_id if session is not None else ""
    if not gate_id:
        return _barge_in(session_id, text)
    with gate_lock(gate_id):
        return _barge_in(session_id, text)


def _barge_in(session_id: str, text: str = "") -> dict:
    """Cancel a spoken go or widen that the ship tool has not run yet.

    Silence and this interruption take the safe route. No latency mark is added.
    """
    session = store.get_session(session_id)
    if session is None:
        return {"accepted": False, "fail_closed": True, "reason": "unknown session", "cancelled": []}
    gate = store.get_gate(session.gate_id)
    if gate is None:
        return {"accepted": False, "fail_closed": True, "reason": "unknown gate", "cancelled": []}
    events = store.events_for(gate.id)
    shipped = any(event["kind"] == "tool.go" for event in events)
    widened = any(event["kind"] == "tool.widen" for event in events)
    cancelled: list[str] = []
    for decision in session.decisions:
        if not decision.get("accepted") or decision.get("cancelled"):
            continue
        if decision.get("intent") == "go" and not shipped:
            decision["accepted"] = False
            decision["cancelled"] = "barge-in"
            cancelled.append("go")
        elif decision.get("intent") == "widen" and not widened:
            decision["accepted"] = False
            decision["cancelled"] = "barge-in"
            cancelled.append("widen")
    if session.alert_reason == "health_spike" and gate.status == "rolling_out":
        gate.status = "rolled_back"
        gate.decision = "hold"
        gate.rollout["percent"] = 0
        session.state = "closed"
        session.silence_consumed = True
        session.prompt = "Barge-in took the safe route. The rollout is rolled back."
        store.clear_deadline(session)
        store.append_event(
            gate.id,
            "voice.barge_in",
            {"text": text, "cancelled": cancelled, "effect": "rolled_back"},
            _now(),
        )
        _save_replay(gate, session, "barge-in", text or "(barge-in)", "barge", gate.announced_sha256, True)
        _publish_gate(gate)
        return {
            "accepted": True,
            "intent": "barge",
            "cancelled": cancelled,
            "status": gate.status,
            "shipped": False,
        }
    if cancelled and "go" in cancelled and gate.status != "rolling_out" and _set_status(gate, "held"):
        gate.decision = "hold"
    session.state = "closed"
    session.prompt = "Barge-in took the safe route. The pending release is cancelled." if cancelled else "Nothing was pending."
    store.clear_deadline(session)
    store.append_event(
        gate.id,
        "voice.barge_in",
        {"text": text, "cancelled": cancelled, "effect": "held" if cancelled else "nothing-pending"},
        _now(),
    )
    _save_replay(gate, session, "barge-in", text or "(barge-in)", "barge", gate.announced_sha256, True)
    _publish_gate(gate)
    return {
        "accepted": True,
        "intent": "barge",
        "cancelled": cancelled,
        "status": gate.status,
        "shipped": False,
    }


def _accepted_hash(gate: Gate, spoken: str) -> bool:
    recomputed = sha256_hex(gate.artefact) if gate.artefact else ""
    return bool(spoken) and spoken == gate.announced_sha256 and spoken == recomputed


def _policy_refusal(gate: Gate, session: Session, text: str, intent: str, spoken: str, speaker: str | None, why: str) -> dict:
    session.prompt = "You are not on the approver list for this service. The gate stays as it is."
    store.append_event(
        gate.id,
        "voice.decision",
        {
            "intent": intent,
            "accepted": False,
            "artefact_sha256": spoken,
            "speaker": speaker or "",
            "reason": "policy_refused",
            "policy": why,
        },
        _now(),
    )
    _publish_gate(gate)
    return {
        "accepted": False,
        "intent": intent,
        "status": gate.status,
        "artefact_sha256": gate.announced_sha256,
        "shipped": False,
        "reason": "policy_refused",
    }


def _load_shield(gate: Gate, session: Session, text: str, spoken: str, speaker: str | None, channel: str) -> dict:
    offered = next((item for item in gate.shields if item.get("state") == "offered"), None)
    if offered is None:
        store.append_event(
            gate.id,
            "shield.refused",
            {"reason": "no shield is offered", "speaker": speaker or "", "accepted": False},
            _now(),
        )
        _publish_gate(gate)
        return {"accepted": False, "intent": "load_it", "status": gate.status, "reason": "no shield is offered", "shipped": False}
    if spoken != offered.get("sha256"):
        store.append_event(
            gate.id,
            "shield.refused",
            {
                "reason": "shield hash does not match",
                "artefact_sha256": spoken,
                "shield_sha256": offered.get("sha256"),
                "speaker": speaker or "",
                "accepted": False,
            },
            _now(),
        )
        _publish_gate(gate)
        return {"accepted": False, "intent": "load_it", "status": gate.status, "reason": "shield hash does not match", "shipped": False}
    offered["state"] = "loaded"
    offered["loaded"] = True
    session.prompt = "The shield is loaded for this hash. The ship tool was not called."
    if not gate.latency:
        gate.latency = {}
    gate.latency["human_turn_channel"] = channel
    store.append_event(
        gate.id,
        "shield.loaded",
        {"shield_sha256": offered["sha256"], "speaker": speaker or "", "accepted": True, "policy": "approver"},
        _now(),
    )
    _publish_gate(gate)
    return {
        "accepted": True,
        "intent": "load_it",
        "status": gate.status,
        "shield_sha256": offered["sha256"],
        "shipped": False,
    }


def attach_shield(gate_id: str, finding: dict, now: float | None = None) -> dict:
    from shipgate.shield import offer

    gate = store.get_gate(gate_id)
    if gate is None:
        return {"ok": False, "reason": "unknown gate"}
    built = offer(finding, now if now is not None else time.time())
    if built is None:
        store.append_event(gate.id, "shield.refused", {"reason": "tests did not pass or a fix exists", "accepted": False}, _now())
        _publish_gate(gate)
        return {"ok": False, "reason": "shield was not offered"}
    gate.shields.append(built)
    session = store.get_session(gate.session_id) if gate.session_id else None
    if session is not None and session.state != "closed":
        session.prompt = f"Load it? Shield {built['sha256']}. Stay quiet and it stays unloaded."
    store.append_event(
        gate.id,
        "shield.tested",
        {"attack": built["tests"]["attack"], "normal": built["tests"]["normal"], "ok": True},
        _now(),
    )
    store.append_event(
        gate.id,
        "shield.offered",
        {"shield_sha256": built["sha256"], "rule_id": built["rule"]["rule_id"], "expires_at": built["expires_at"]},
        _now(),
    )
    _publish_gate(gate)
    return {"ok": True, "shield": built}


def retire_shields(gate_id: str, *, now: float | None = None, fixed_versions: list[str] | None = None) -> dict:
    from shipgate.shield import retire

    gate = store.get_gate(gate_id)
    if gate is None:
        return {"ok": False, "reason": "unknown gate"}
    removed = []
    for item in gate.shields:
        reason = retire(item, now=now, fixed_versions=fixed_versions)
        if reason:
            removed.append(item.get("sha256"))
            store.append_event(
                gate.id,
                "shield.removed",
                {"shield_sha256": item.get("sha256"), "reason": reason},
                _now(),
            )
    if removed:
        _publish_gate(gate)
    return {"ok": True, "removed": removed}


def _leave_shields_unloaded(gate: Gate) -> None:
    changed = False
    for item in gate.shields:
        if item.get("state") == "offered" and not item.get("loaded"):
            item["state"] = "not_loaded"
            changed = True
            store.append_event(
                gate.id,
                "shield.not_loaded",
                {"shield_sha256": item.get("sha256"), "reason": "silence"},
                _now(),
            )
    if changed:
        session = store.get_session(gate.session_id) if gate.session_id else None
        if session is not None:
            session.prompt = session.prompt + " The shield was not loaded."


def _gate_view(gate: Gate) -> dict:
    return {
        "package": gate.package or gate.repo,
        "findings": gate.findings or [],
    }


def _write_review_record(gate: Gate, session: Session, transcript: str, principal: str, exact_hash: str) -> dict:
    record = {
        "what_changed": gate.package or gate.repo or gate.kind,
        "why_needed": transcript,
        "change_summary": gate.tier.get("reason") if gate.tier else "",
        "checks": list(getattr(gate, "checks", None) or []),
        "risk_level": (gate.tier or {}).get("level") or (gate.tier or {}).get("tier"),
        "approver_principal": principal,
        "exact_hash": exact_hash,
        "timestamps": {"at": _now()},
        "reviewer": dict(session.review or {}),
        "live_gemini": False,
    }
    gate.review_record = record
    store.append_event(gate.id, "review.record", record, record["timestamps"]["at"])
    return record


def _reviewer_blocks(gate: Gate, session: Session, text: str, intent: str, spoken: str, speaker: str | None) -> dict:
    session.prompt = "Say why this change is needed before go or allow. A go before that review passes is not accepted."
    store.append_event(
        gate.id,
        "voice.decision",
        {
            "intent": intent,
            "accepted": False,
            "reason": "reviewer has not passed",
            "artefact_sha256": spoken,
            "speaker": speaker or "",
        },
        _now(),
    )
    _publish_gate(gate)
    return {
        "accepted": False,
        "intent": intent,
        "status": gate.status,
        "reason": "reviewer has not passed",
        "shipped": False,
    }


def _submit_reason(gate: Gate, session: Session, text: str, speaker: str | None, continues: bool = False, delivery=None) -> dict:
    from shipgate import reviewer, voice_check
    from shipgate.policy import allow_list

    previous = session.review or {}
    escalated_to = str(previous.get("escalated_to") or "")
    speaker_name = (speaker or "").strip().lstrip("@").lower()
    # A continuation is the rest of one spoken answer that Live split at a pause. It is joined with the part
    # before it only once per answer: a chained continuation is a new answer, so it cannot reset the count.
    # It may clear an escalation only when the count escalated on the first part of this same answer; a
    # model "escalate" is final for this person (review 4 Dec 2026, S7).
    can_continue = bool(continues and str(previous.get("transcript") or "").strip() and not previous.get("continued"))
    if previous.get("verdict") == "escalate" and previous.get("escalated_by") != "count":
        can_continue = False
    if previous.get("verdict") == "escalate" and not can_continue and (not speaker_name or speaker_name != escalated_to.lower()):
        # An escalation sticks: a new reason from the same (or an unnamed) person cannot clear it; only the
        # named second approver can answer now (rehearsal 4 Dec 2026, gate g_e6328ca56c28). A continuation of
        # the very answer that was escalated by the count is still re-reviewed whole below.
        held = dict(previous)
        held["question"] = f"This was escalated to {escalated_to or 'a second approver'}. Only they can answer now."
        session.review = held
        session.prompt = held["question"]
        store.append_event(
            gate.id,
            "reviewer.verdict",
            {"verdict": "escalate", "question": held["question"], "followups": held.get("followups"),
             "label": held.get("label", ""), "live_gemini": False, "speaker": speaker or "", "transcript": text,
             "reasons": ["escalation sticks"]},
            _now(),
        )
        _publish_gate(gate)
        return {"accepted": False, "intent": "reason", "status": gate.status, "reviewer": held, "shipped": False, "reason": "escalate"}
    base = int(previous.get("followups") or 0)
    asks_before = int(previous.get("voice_check_asks") or 0)
    followed_up = (
        str(previous.get("transcript") or "").strip()
        if not can_continue and previous.get("verdict") == "ask_follow_up"
        else ""
    )
    if can_continue:
        # One spoken answer that Live split at a pause (4 Dec 2026). Review the whole answer, and count from
        # where the count stood before its first part, so the split does not add a failed answer.
        text = str(previous["transcript"]).strip() + " " + text.strip()
        base = int(previous.get("followups_before", base) or 0)
        asks_before = int(previous.get("voice_check_asks_before", asks_before) or 0)
    check = voice_check.assess(text, delivery)

    view = _gate_view(gate)
    if gate.kind == "ci" and gate.repo and gate.repo != view.get("package"):
        # A CI release names the service and the change. A reason may name either one.
        view["service"] = gate.repo
    # Fenced data for the reviewer, only when it can tighten. The delivery is client data, so a "Confident"
    # is never shown to the reviewer. The decision below stays in code.
    if check["label"] in {"Unsure", "Hedging"}:
        view["voice_check"] = {"label": check["label"], "why": check["why"]}
    result = reviewer.review_answer(text, view)
    if result["verdict"] != "pass" and followed_up:
        # An answer to a follow-up question may only add what was asked for. If it fails alone, judge it with the
        # reason it follows (rehearsal 4 Dec 2026, gate g_d88362e57cc0: judged alone, it escalated).
        joined = followed_up + " " + text.strip()
        together = reviewer.review_answer(joined, view)
        if together["verdict"] == "pass":
            result, text = together, joined
    followups = base
    # A reviewer model failure is not the person's failed answer: it holds, asks again, and never counts toward
    # escalation (live 4 Dec 2026, g_8d369910d2d4: a Vertex ServerError plus one more answer "escalated").
    if result["verdict"] != "pass" and not result.get("model_failed"):
        followups += 1
    result["followups"] = followups
    result["followups_before"] = base
    result["transcript"] = text
    result["continued"] = can_continue
    # Two failed answers escalate. A model "escalate" (an evasive or suspicious answer) is honoured at once.
    if result["verdict"] != "pass" and (followups >= 2 or result["verdict"] == "escalate"):
        two = followups >= 2
        result["escalated_by"] = "model" if result["verdict"] == "escalate" else "count"
        result["verdict"] = "escalate"
        owners = sorted(allow_list(gate))
        speaker_name = (speaker or "").strip().lstrip("@").lower()
        others = [name for name in owners if name != speaker_name]
        # Never hand the release back to the person who just failed to justify it. With no other owner listed,
        # it waits for "a second approver" and stays held.
        result["escalated_to"] = others[0] if others else "a second approver"
        result["question"] = ("Two answers were not enough." if two else "The reviewer flagged this answer.") + " Escalated to " + result["escalated_to"] + "."
    # Voice check can only tighten: an unsure or hedging pass asks one more question (voice_check.tighten).
    result = voice_check.tighten(result, check, base, asks_before)
    result["voice_check_asks_before"] = asks_before
    # Decision signals can only tighten: a low certainty band on a pass asks one more question, once.
    result = decision_signals.apply_reason_signals(gate, session, text, result)
    session.review = result
    if result["verdict"] == "pass":
        judged_by_gemini = str(result.get("label") or "").startswith("gemini-reviewer")
        session.prompt = "Reason passed. " + ("" if judged_by_gemini else "This is not Gemini. ") + "To approve, say: Go."
    else:
        session.prompt = result["question"] + " Reviewer: " + result["label"]
        if gate.status == "awaiting":
            gate.status = "held"
            gate.decision = "hold"
    store.append_event(
        gate.id,
        "reviewer.verdict",
        {
            "verdict": result["verdict"],
            "scores": result.get("scores"),
            "reasons": result.get("reasons"),
            "question": result.get("question"),
            "followups": followups,
            "label": result["label"],
            "live_gemini": False,
            "speaker": speaker or "",
            "transcript": text,
            **({"escalated_to": result["escalated_to"]} if result.get("escalated_to") else {}),
            "voice_check": voice_check.audit_view(result.get("voice_check")),
        },
        _now(),
    )
    _write_review_record(gate, session, text, speaker or "", gate.announced_sha256)
    _publish_gate(gate)
    store.publish(
        "voice",
        session.id,
        {"type": "reviewer", "gate_id": gate.id, "reviewer": _public_reviewer(session), "prompt": session.prompt},
    )
    return {
        "accepted": result["verdict"] == "pass",
        "intent": "reason",
        "status": gate.status,
        "reviewer": result,
        "shipped": False,
        "reason": None if result["verdict"] == "pass" else result["verdict"],
    }


def _install_voice(gate: Gate, session: Session, text: str, intent: str, spoken: str, speaker: str | None) -> dict:
    if intent == "block_install":
        undo = _snapshot(gate, session)
        gate.status = "blocked"
        gate.decision = "block"
        session.state = "closed"
        session.prompt = "Block is recorded. The install stays blocked."
        _audit_decision(
            undo,
            gate.id,
            "voice.decision",
            {"intent": "block_install", "accepted": True, "speaker": speaker or "", "artefact_sha256": spoken},
            _now(),
        )
        if gate.burst:
            from shipgate import bursts

            bursts.approve(gate, speaker or "")
        _publish_gate(gate)
        return {"accepted": True, "intent": "block_install", "status": gate.status, "install": False, "shipped": False}
    expected = getattr(gate, "identity_sha256", "") or ""
    if not expected or spoken != expected:
        store.append_event(
            gate.id,
            "voice.decision",
            {
                "intent": "allow_install",
                "accepted": False,
                "reason": "package identity hash does not match",
                "speaker": speaker or "",
                "artefact_sha256": spoken,
            },
            _now(),
        )
        _publish_gate(gate)
        return {
            "accepted": False,
            "intent": "allow_install",
            "status": gate.status,
            "install": False,
            "reason": "package identity hash does not match",
            "shipped": False,
        }
    undo = _snapshot(gate, session)
    gate.status = "clear"
    gate.decision = "allow"
    session.state = "bound"
    session.prompt = "Allow is bound to this package name, version, and integrity hash."
    _audit_decision(
        undo,
        gate.id,
        "voice.decision",
        {
            "intent": "allow_install",
            "accepted": True,
            "speaker": speaker or "",
            "artefact_sha256": spoken,
            "identity_sha256": expected,
        },
        _now(),
    )
    if gate.burst:
        from shipgate import bursts

        bursts.approve(gate, speaker or "")
    _publish_gate(gate)
    return {"accepted": True, "intent": "allow_install", "status": gate.status, "install": True, "shipped": False}


def refresh_burst(gate_id: str, report: dict, artefact: bytes, prompt: str, meta: dict | None = None) -> bool:
    """A version joined an open install burst: new member set, checks, words, and evidence over every member.

    False once the burst is frozen, so the hash a person is binding never changes under them (rule 8). The fenced
    evidence and the findings are rebuilt from all members, and the verdict is asked again: a go or allow waits for
    it (verdict_pending), and a verdict over the older evidence is dropped when it lands."""
    from shipgate import bursts
    from shipgate.page import build_page
    from shipgate.services import FIXTURE_SOURCE, _headline, _repoint_excerpts, report_findings

    with gate_lock(gate_id):
        gate = store.get_gate(gate_id)
        session = store.get_session(gate.session_id) if gate is not None and gate.session_id else None
        if gate is None or session is None or bursts.frozen(gate):
            return False
        digest = sha256_hex(artefact)
        gate.artefact = artefact
        gate.announced_sha256 = gate.identity_sha256 = digest
        gate.image_digest = "sha256:" + digest
        gate.checks = report["checks"]
        findings, sources = report_findings(report, str((gate.package_source or {}).get("label") or ""))
        text, nonce, findings = evidence.build_bundle(f"gate {gate.id} kind={gate.kind} package={gate.package or gate.repo}", findings, meta or {})
        gate.findings = [item.to_dict() for item in findings]
        for item in gate.findings:
            item["source"] = sources.get(str(item.get("rule_id") or ""), FIXTURE_SOURCE)
        gate.evidence_text, gate.evidence_nonce = text, nonce
        _repoint_excerpts(gate)
        gate.headline = _headline(report["checks"])
        floor = triage.route_for(findings)
        draft = evidence.deterministic_verdict(floor, findings)
        gate.verdict_text = draft
        gate.verdict_pending, gate.verdict_pending_at = True, time.time()
        session.prompt = prompt
        gate.page = build_page(gate.id, gate.session_id, prompt)
        store.append_event(gate.id, "burst.refreshed", {"members": len(gate.burst.get("members") or []), "identity_sha256": digest, "nonce": nonce}, _now())
        store.append_event(gate.id, "verdict.pending", {"provider": "investigator", "decision": gate.decision, "evidence": "refreshed"}, _now())
        _publish_gate(gate)
        from shipgate.install_tools import for_meta

        _ask_verdict(gate.id, text, draft, floor, for_meta(gate.kind, meta or {}), verdict_in_background())
        return True


def verdict_recovery_s() -> float:
    """How long a background verdict may stay pending before it counts as lost (SHIPGATE_VERDICT_RECOVERY_S).

    Default 120 s: twice the 45 s background model deadline plus 30 s. A policy choice, not a measurement."""
    try:
        value = float(os.environ.get("SHIPGATE_VERDICT_RECOVERY_S", "") or 120)
    except ValueError:
        return 120.0
    return value if value > 0 else 120.0


def recover_lost_verdict(gate: Gate | None) -> bool:
    """A verdict pending past the deadline was lost (its instance was replaced, 12 Dec 2026). Hold, never allow.

    The person can still give a reason and the reviewer still judges it; only the model's tightening is missing."""
    if gate is None or not getattr(gate, "verdict_pending", False):
        return False
    started = getattr(gate, "verdict_pending_at", 0.0) or 0.0
    if not started:
        # A gate saved before verdict_pending_at existed: its opening time is the best start we have.
        try:
            started = datetime.fromisoformat(gate.created_at).timestamp()
        except (TypeError, ValueError):
            started = 0.0
    if time.time() - started < verdict_recovery_s():
        return False
    with gate_lock(gate.id):
        if not gate.verdict_pending:
            return False
        gate.fail_closed = True
        if gate.status == "awaiting":
            gate.status, gate.decision = "held", "hold"
        gate.verdict_text = (gate.verdict_text or "") + "\nEvidence check lost; held. Give a reason; the reviewer still decides."
        session = store.get_session(gate.session_id) if gate.session_id else None
        if session is not None and session.deadline is not None and gate.status in _OPEN_STATUSES:
            from shipgate.config import silence_seconds

            session.deadline = max(session.deadline, time.monotonic() + silence_seconds())
        gate.verdict_pending = False
        store.append_event(gate.id, "verdict.lost", {"provider": "unavailable", "decision": gate.decision,
                                                     "pending_s": round(time.time() - started, 1)}, _now())
    log.warning("gate=%s verdict lost after %.0fs; held", gate.id, time.time() - started)
    _publish_gate(gate)
    return True


def _awaiting_reason(gate: Gate, session: Session) -> bool:
    """The gate is held for a spoken reason and the reviewer has not passed yet."""
    if session.state != "awaiting_decision" or session.alert_reason == "health_spike":
        return False
    if gate.status in {"rolling_out", "rolled_back", "stopped", "paused", "blocked", "clear", "allowed_once"}:
        return False
    return (session.review or {}).get("verdict") != "pass"


def speak(
    session_id: str,
    text: str,
    artefact_sha256: str | None,
    scripted_intent: str | None = None,
    channel: str = "http",
    speaker: str | None = None,
    continues: bool = False,
    delivery=None,
) -> dict:
    """`continues`: this reason is the rest of the previous one (a spoken answer split at a pause).
    Only the Live relay sets it. The two parts are reviewed together and count as one answer."""
    session = store.get_session(session_id)
    gate_id = session.gate_id if session is not None else ""
    if not gate_id:
        return _speak(session_id, text, artefact_sha256, scripted_intent, channel, speaker, continues, delivery)
    with gate_lock(gate_id):
        return _speak(session_id, text, artefact_sha256, scripted_intent, channel, speaker, continues, delivery)


def _speak(
    session_id: str,
    text: str,
    artefact_sha256: str | None,
    scripted_intent: str | None = None,
    channel: str = "http",
    speaker: str | None = None,
    continues: bool = False,
    delivery=None,
) -> dict:
    session = store.get_session(session_id)
    store.touch(session)
    if session is None:
        return {"accepted": False, "fail_closed": True, "reason": "unknown session"}
    # The signed phone token names the approver for every path: HTTP, the voice socket and Gemini Live.
    speaker = speaker or session.principal or None
    gate = store.get_gate(session.gate_id)
    if gate is None:
        return {"accepted": False, "fail_closed": True, "reason": "unknown gate"}
    if _sandbox_running(gate):
        # The approver is not asked until the sandbox reports. Nothing spoken counts before that.
        return {"accepted": False, "fail_closed": True, "reason": "sandbox still running; held", "status": gate.status, "shipped": False}
    if scripted_intent is not None and scripted_intent not in KNOWN_INTENTS:
        scripted_intent = "unknown"
    intent_now = scripted_intent or parse_intent(text)[0]
    if intent_now == "rollback":
        # Tightening is always allowed, on a closed session too, and before a pause or stop's "why"
        # (review 6 Dec 2026, I3: the first "roll back" after a pause was saved as the reason).
        return rollback(gate.id, session_id, text or "roll back", channel)
    if session.state == "asking_why":
        replay = _save_replay(gate, session, "why", text, "", artefact_sha256 or "", True)
        session.state = "closed"
        session.prompt = "Reason saved."
        store.clear_deadline(session)
        store.append_event(gate.id, "voice.why", {"text": text}, _now())
        _publish_gate(gate)
        return {"accepted": True, "intent": "why", "status": gate.status, "replay": replay, "shipped": False}
    if session.state == "closed":
        # Audit only. Do not append a decision: the ship tool still reads the earlier go.
        intent, _arg = (scripted_intent, "") if scripted_intent else parse_intent(text)
        spoken = artefact_sha256 or ""
        at = _now()
        session.prompt = "This session is closed. The gate stays as it is."
        store.append_event(
            gate.id,
            "voice.decision",
            {
                "intent": intent,
                "accepted": False,
                "artefact_sha256": spoken,
                "reason": "session closed",
            },
            at,
        )
        replay = _save_replay(gate, session, "decision", text, intent, spoken, False)
        _publish_gate(gate)
        return {
            "accepted": False,
            "intent": intent,
            "status": gate.status,
            "artefact_sha256": gate.announced_sha256,
            "swap_to": gate.swap_to,
            "replay": replay,
            "shipped": False,
            "reason": "session closed",
        }
    intent, arg = (scripted_intent, "") if scripted_intent else parse_intent(text)
    if session.alert_reason == "install_recheck" and gate.status == "installed":
        # This call can only roll the install back. A hold or barge-in takes that safe route; anything else
        # (an allow, a go, a reason) changes nothing and the silence countdown keeps running.
        if intent in {"hold", "barge"}:
            return rollback(gate.id, session_id, text or intent, channel)
        why = "install re-check alert: only roll back counts"
        session.prompt = "This call only rolls the install back. Say roll it back, or stay quiet to roll it back."
        store.append_event(gate.id, "voice.refused", {"intent": intent, "reason": why}, _now())
        _publish_gate(gate)
        return {"accepted": False, "intent": intent, "status": gate.status, "reason": why, "shipped": False}
    if intent == "barge":
        return barge_in(session_id, text)
    if intent == "start_release":
        from shipgate.services import begin_release

        return begin_release(arg or text)
    if intent in DECISION_INTENTS:
        recover_lost_verdict(gate)
    if intent in DECISION_INTENTS and (getattr(gate, "verdict_pending", False) or gate.status in FINAL_STATES):
        # No decision counts before the Gemini verdict lands, or on a final gate (blocked, rejected, stopped,
        # paused, rolled back): no one-shot grant, no bound go, no Cloud Deploy approval (reviews 3 and 4 Dec 2026).
        model = "Gemini" if llm_mode_is_gemini() else "The model"
        if gate.status == "blocked":
            why = "gate is blocked"
        elif gate.status in FINAL_STATES:
            why = f"gate is {gate.status}; {FINAL_REASON}"
        else:
            why = f"{model} is still checking the evidence; held"
        store.append_event(gate.id, "voice.refused", {"intent": intent, "reason": why}, _now())
        return {"accepted": False, "intent": intent, "status": gate.status, "reason": why, "shipped": False}
    if intent in DECISION_INTENTS and session.review.get("verdict") != "pass":
        return _reviewer_blocks(gate, session, text, intent, artefact_sha256 or "", speaker)
    if intent == "unknown" and not scripted_intent and _awaiting_reason(gate, session) and text.strip():
        intent = "reason"
    if intent == "reason":
        return _submit_reason(gate, session, text, speaker, continues, delivery)
    if gate.status in FINAL_STATES and intent != "block_install":
        # A hold, an unrecognised sentence, a widen, a swap or an allow once never reopens a final gate.
        why = f"gate is {gate.status}; {FINAL_REASON}"
        session.prompt = f"This gate is {gate.status.replace('_', ' ')}. Nothing changes. A new release needs a new gate."
        store.append_event(gate.id, "voice.refused", {"intent": intent, "reason": why}, _now())
        _publish_gate(gate)
        return {"accepted": False, "intent": intent, "status": gate.status, "reason": why, "shipped": False}
    from shipgate.policy import APPROVALS, approver_allows, policy_enabled

    if policy_enabled() and intent in APPROVALS:
        allowed, why = approver_allows(gate, speaker, intent)
        if not allowed:
            return _policy_refusal(gate, session, text, intent, artefact_sha256 or "", speaker, why)
    if intent == "load_it":
        return _load_shield(gate, session, text, artefact_sha256 or "", speaker, channel)
    if intent in {"allow_install", "block_install"}:
        return _install_voice(gate, session, text, intent, artefact_sha256 or "", speaker)
    if scripted_intent == "swap" and text.lower().startswith("swap"):
        _, arg = parse_intent(text)
    spoken = artefact_sha256 or ""
    undo = _snapshot(gate, session)
    grant_one_shot = False
    needs_hash = intent in {"go", "allow_once", "widen"}
    matched = _accepted_hash(gate, spoken) if needs_hash else True
    accepted = matched and intent != "unknown"
    alert_rollout = session.alert_reason == "health_spike" and gate.status == "rolling_out"
    handled_alert = False
    if alert_rollout and intent == "unknown":
        accepted = False
        handled_alert = True
    elif intent == "hold" and gate.status == "rolling_out":
        # A hold during a live rollout (an alert, or a call opened again to widen) takes the safe route:
        # rolled back, the same as silence on an alert. Before 4 Dec 2026 a hold without an alert left the
        # gate "held", which the deploy job also read as roll back but the phone showed as a resumable hold.
        gate.status = "rolled_back"
        gate.decision = "hold"
        gate.rollout["percent"] = 0
        accepted = True
        session.state = "closed"
        session.silence_consumed = True
        session.prompt = "Hold took the safe route. The rollout is rolled back."
        handled_alert = True
    elif alert_rollout and intent in {"widen", "allow_once", "swap"}:
        accepted = False
        matched = False
        session.prompt = "This alert does not change the rollout. Stay quiet to roll back."
        handled_alert = True
    if gate.status == "rolled_back" and intent == "unknown":
        accepted = False
        handled_alert = True
    if handled_alert:
        pass
    elif intent == "unknown":
        accepted = False
        # An unrecognised sentence never moves a shipped gate (review 6 Dec 2026, I4): "okay thanks" on an open
        # call turned a healthy rollout into held, which the deploy job reads as roll back. Before ship it holds.
        if gate.status not in {"rolling_out", "clear"} and not _shipped(gate):
            gate.status = "held"
            gate.decision = "hold"
    elif intent == "hold" or not matched:
        if intent == "go" and not matched:
            gate.status = "rejected"
            gate.decision = "hold"
            accepted = False
        elif intent == "allow_once" and not matched:
            gate.status = "rejected"
            accepted = False
        elif intent == "widen" and not matched:
            accepted = False
        elif intent == "hold":
            gate.status = "held"
            gate.decision = "hold"
            accepted = True
    elif intent == "allow_once":
        grant_one_shot = True  # granted only after the decision is audited
        gate.status = "allow_once_granted"
        gate.decision = "hold"
    elif intent == "swap":
        gate.status = "swap_recommended"
        gate.swap_to = arg or "known-good"
        gate.decision = "hold"
    elif intent == "go":
        gate.decision = "hold"
        # Binding only. The ship tool re-checks the bytes before rollout.
    elif intent == "widen":
        gate.decision = "hold"
    decision = {
        "intent": intent,
        "text": text,
        "artefact_sha256": spoken,
        "accepted": accepted,
        "at": _now(),
        **({"speaker": speaker} if speaker else {}),
    }
    session.decisions.append(decision)
    if accepted and intent == "go":
        session.state = "bound"
        session.prompt = "Go is bound to this artefact. The ship tool still has to re-check the hash."
    try:
        if accepted and intent == "go":
            # Written before the decision: a go refused by the audit leaves this record without a decision event.
            _write_review_record(gate, session, (session.review or {}).get("transcript") or text, speaker or "", spoken)
        _audit_decision(
            undo,
            gate.id,
            "voice.decision",
            {
                "intent": intent,
                "accepted": accepted,
                "artefact_sha256": spoken,
                **({"speaker": speaker} if speaker else {}),
                **({"effect": "rolled_back"} if accepted and intent == "hold" and gate.status == "rolled_back" else {}),
            },
            decision["at"],
        )
    except Exception:
        undo()  # the silence deadline is still armed, so a held or moving gate still falls back safely
        raise
    if grant_one_shot:
        store.grant_one_shot(spoken, gate.id, gate.team)
    if accepted and intent == "go" and gate.kind == "cloud_deploy":
        from shipgate.cloud_deploy import approve_after_go

        approve_after_go(gate, speaker or "")
    keep_deadline = (
        session.alert_reason == "health_spike"
        and gate.status == "rolling_out"
        and intent in {"unknown", "widen", "allow_once", "swap"}
        and not accepted
    )
    if not keep_deadline:
        store.clear_deadline(session)
    if intent == "widen":
        _stamp(gate, "widen_spoken_ns")
    elif accepted and intent in {"go", "hold", "allow_once", "swap"}:
        _stamp(gate, "t3_owner_speech_done_ns")
        gate.latency["human_turn_channel"] = channel
    replay = _save_replay(gate, session, "decision", text, intent, spoken, accepted)
    _publish_gate(gate)
    return {
        "accepted": accepted,
        "intent": intent,
        "status": gate.status,
        "artefact_sha256": gate.announced_sha256,
        "swap_to": gate.swap_to,
        "replay": replay,
        "shipped": False,
        "reason": None if accepted or intent == "hold" else "artefact hash does not match" if needs_hash else "unrecognised decision; holding",
    }


def _stamp(gate: Gate, field_name: str) -> None:
    if not gate.latency:
        gate.latency = {}
    gate.latency[field_name] = time.time_ns()
    refresh_segments(gate.latency)


def record_clock_sample(session_id: str, client_ts_ns: int, server_ns: int) -> dict:
    session = store.get_session(session_id)
    if session is None:
        return {"ok": False}
    session.clock_samples.append(int(client_ts_ns) - int(server_ns))
    if len(session.clock_samples) >= 3:
        ordered = sorted(session.clock_samples)
        session.clock_offset_ns = ordered[len(ordered) // 2]
    return {"ok": True, "samples": len(session.clock_samples), "clock_offset_ns": session.clock_offset_ns}


def silence_starts_on() -> str:
    """'spoken' (default): the silence countdown starts on prompt_spoken or the first alert_ack. 'open': at gate open."""
    value = os.environ.get("SHIPGATE_SILENCE_START", "spoken").strip().lower()
    return "open" if value == "open" else "spoken"


def activity(session_id: str, kind: str) -> dict | None:
    """The person is answering (typing). Counts as a sign of life and pushes a running silence countdown out
    by one window. QA round 2: the 8 s timer closed the call while someone typed a long reason."""
    from shipgate.config import silence_seconds

    session = store.get_session(session_id)
    if session is None:
        return None
    store.touch(session)
    # A health-spike alert is not pushed out: typing must not defer the rollback (review 6 Dec 2026, M8).
    if session.deadline is not None and session.state not in {"closed"} and session.alert_reason not in ALERT_REASONS:
        session.deadline = max(session.deadline, time.monotonic() + silence_seconds())
    return {"ok": True, "kind": kind, "silence_remaining_s": round(session.deadline - time.monotonic(), 1) if session.deadline else None}


# Interrupted calls (4 Dec 2026, seen twice on an Android phone): an incoming cellular call took the screen,
# the page was suspended, the Live socket dropped and the silence timer held the gate about 40 s later. Safe,
# but the person came back to a dead call. The silence rule is unchanged: an interrupted call still holds on
# silence and nothing ships. What changes: the person can Continue on the same session. If silence held the
# gate while they were away, and the gate is still only held (never a final state), Continue reopens it. The
# reviewer must still pass and the go still binds to the digest. A plain silence, with nobody called away,
# stays closed as before.
SILENCE_RESUME_SOURCES = {"timeout", "explicit"}


def _held_by_silence(gate: Gate, session: Session) -> bool:
    """The session was closed by the silence rule (not a ring timeout, a readback or a hold) and the gate is held."""
    if session.state != "closed" or gate.status != "held":
        return False
    for event in reversed(store.events_for(gate.id)):
        kind = event.get("kind")
        body = event.get("payload") or {}
        if kind == "voice.silence":
            return body.get("effect") == "held" and body.get("source") in SILENCE_RESUME_SOURCES
        if kind in {"call.resumed", "tool.rollback", "voice.barge_in"}:
            return False
        if kind == "voice.decision" and body.get("accepted") is True:
            return False  # refused words said on the closed call do not count
    return False


def _continue_refusal(session: Session) -> str | None:
    """Why this session cannot be continued, or None. Never changes anything."""
    gate = store.get_gate(session.gate_id)
    if gate is None:
        return "unknown gate"
    if gate.status in FINAL_STATES:
        return f"gate is {gate.status}; {FINAL_REASON}"
    if gate.status not in {"awaiting", "held"}:
        return f"gate is {gate.status}"
    if session.alert_reason == "health_spike":
        return "a rollout alert has its own call"
    if session.state == "awaiting_decision":
        return None
    if session.state == "closed" and getattr(session, "interrupted", False) and _held_by_silence(gate, session):
        return None
    if session.state == "bound":
        return "the go is already bound"
    return "this session is closed"


def continue_line(gate: Gate, session: Session, held_by_silence: bool) -> str:
    """What the gate says first when the person comes back. Server words, never the model's."""
    from shipgate.live_relay import go_prompt

    head = "Held by silence while you were away. Nothing shipped." if held_by_silence else "Nothing shipped."
    if (session.review or {}).get("verdict") == "pass":
        return f"{head} Your reason was accepted. {go_prompt(gate.announced_sha256 or '')}"
    return f"{head} Say why you need it."


def call_interrupted(session_id: str, source: str) -> dict | None:
    """Something else took the phone mid-call. Audit it once. Nothing else moves: silence still holds."""
    session = store.get_session(session_id)
    if session is None:
        return None
    gate = store.get_gate(session.gate_id)
    if gate is None:
        return None
    with gate_lock(gate.id):
        if session.state != "awaiting_decision" or gate.status in FINAL_STATES or session.interrupted:
            return {"ok": True, "recorded": False, "state": session.state, "status": gate.status}
        session.interrupted = True
        store.append_event(gate.id, "call.interrupted", {"session_id": session.id, "source": str(source or "")[:40]}, _now())
        _publish_gate(gate)
        return {"ok": True, "recorded": True, "state": session.state, "status": gate.status}


def resume_call(session_id: str) -> dict | None:
    """Continue an interrupted call on the same session. Reopens a silence hold of a non-final gate only."""
    from shipgate.config import silence_seconds

    session = store.get_session(session_id)
    if session is None:
        return None
    gate = store.get_gate(session.gate_id)
    if gate is None:
        return None
    with gate_lock(gate.id):
        refusal = _continue_refusal(session)
        if refusal:
            store.append_event(gate.id, "call.resume_refused", {"session_id": session.id, "reason": refusal}, _now())
            return {"ok": False, "reason": refusal, "status": gate.status, "state": session.state, "shipped": False}
        held = session.state == "closed"
        was_interrupted = session.interrupted
        now = time.monotonic()
        if held:
            session.state = "awaiting_decision"
            session.silence_consumed = False
            session.silence_pending = False
            session.deadline = now + silence_seconds()
        elif session.deadline is not None:
            session.deadline = max(session.deadline, now + silence_seconds())
        session.interrupted = False
        session.resumed = {"held_by_silence": held}
        line = continue_line(gate, session, held)
        if held:
            session.prompt = line
        store.touch(session)
        if was_interrupted:
            store.append_event(gate.id, "call.resumed", {"session_id": session.id, "after": "silence" if held else "interruption"}, _now())
        _publish_gate(gate)
        return {
            "ok": True,
            "held_by_silence": held,
            "reviewer": (session.review or {}).get("verdict") or "not yet",
            "say": line,
            "status": gate.status,
            "state": session.state,
            "shipped": False,
            "silence_remaining_s": _public_session(session)["silence_remaining_s"],
        }


def prompt_spoken(session_id: str) -> dict:
    """The phone finished speaking the prompt. Start the silence countdown once. Silence still holds."""
    store.touch(store.get_session(session_id))
    session = store.get_session(session_id)
    if session is None:
        return {"ok": False, "reason": "unknown session"}
    if not session.silence_pending or session.state != "awaiting_decision" or session.silence_consumed:
        return {"ok": True, "armed": False, "silence_remaining_s": _public_session(session)["silence_remaining_s"]}
    from shipgate.config import silence_seconds

    session.silence_pending = False
    session.deadline = time.monotonic() + silence_seconds()
    gate = store.get_gate(session.gate_id)
    if gate is not None:
        # The prompt is the gate's own line (server text), so a reopened phone can show what was asked.
        store.append_event(gate.id, "voice.prompt_spoken", {"session_id": session.id, "silence_s": silence_seconds(), "prompt": str(session.prompt or "")[:600]}, _now())
        _publish_gate(gate)
    return {"ok": True, "armed": True, "silence_remaining_s": _public_session(session)["silence_remaining_s"]}


def stop_speaking(session_id: str, client_ts_ns: int | None = None) -> dict:
    """The person tapped to stop the phone talking. Record a mark only. The session stays open; nothing is cancelled."""
    store.touch(store.get_session(session_id))
    session = store.get_session(session_id)
    if session is None:
        return {"ok": False, "reason": "unknown session"}
    gate = store.get_gate(session.gate_id)
    if gate is None:
        return {"ok": False, "reason": "unknown gate"}
    server_ns = time.time_ns()
    if not gate.latency:
        gate.latency = {}
    gate.latency.setdefault("tap_interrupts_ns", []).append(server_ns)
    store.append_event(
        gate.id,
        "voice.tap_interrupt",
        {"session_id": session.id, "client_ts_ns": int(client_ts_ns or 0), "effect": "none"},
        _now(),
    )
    return {"ok": True, "state": session.state, "server_ns": server_ns}


def alert_ack(session_id: str, client_ts_ns: int) -> dict:
    store.touch(store.get_session(session_id))
    session = store.get_session(session_id)
    if session is None:
        return {"ok": False}
    gate = store.get_gate(session.gate_id)
    if gate is None:
        return {"ok": False}
    if session.silence_pending:
        prompt_spoken(session_id)
    server_ns = time.time_ns()
    if gate.latency.get("t2_server_ns"):
        return {"ok": True, "t2_server_ns": gate.latency["t2_server_ns"], "ignored": True}
    gate.latency["t2_server_ns"] = server_ns
    gate.latency["t2_client_ns"] = int(client_ts_ns)
    gate.latency["t2_voice_alert_spoken_ns"] = int(client_ts_ns) - int(session.clock_offset_ns or 0)
    refresh_segments(gate.latency)
    return {"ok": True, "t2_server_ns": server_ns}


def _save_replay(gate: Gate, session: Session, kind: str, text: str, intent: str, artefact: str, accepted: bool) -> dict:
    replay = {
        "id": _gid("r_"),
        "gate_id": gate.id,
        "session_id": session.id,
        "kind": kind,
        "text": text,
        "intent": intent,
        "artefact_sha256": artefact,
        "accepted": accepted,
        "at": _now(),
    }
    store.add_replay(replay)
    return replay


def silence_transition(session_id: str, source: str) -> dict | None:
    """Takes the gate lock, like speak and ship (review 6 Dec 2026, I10)."""
    session = store.get_session(session_id)
    gate_id = session.gate_id if session is not None else ""
    if not gate_id:
        return _silence_transition(session_id, source)
    with gate_lock(gate_id):
        return _silence_transition(session_id, source)


def _silence_transition(session_id: str, source: str) -> dict | None:
    session = store.get_session(session_id)
    if session is None or session.silence_consumed:
        return None
    if source == "timeout" and (session.deadline is None or time.monotonic() < session.deadline):
        return None
    gate = store.get_gate(session.gate_id)
    if gate is None:
        return None
    if source == "timeout" and recover_lost_verdict(gate):
        return None  # recovery gave the person a fresh silence window to give a reason
    if source == "timeout" and getattr(gate, "verdict_pending", False):
        # QA round 2: a go said while the verdict was pending is refused, so silence must not close the call
        # before the verdict lands; the approver could never say go. Push the countdown out instead.
        from shipgate.config import silence_seconds

        session.deadline = time.monotonic() + silence_seconds()
        return None
    session.silence_consumed = True
    session.deadline = None
    if session.state == "asking_why":
        _save_replay(gate, session, "silence", "(silence)", "silence", gate.announced_sha256, True)
        session.state = "closed"
        if gate.status == "paused":
            session.prompt = "No reason was spoken. The pause stands."
        else:
            session.prompt = "No reason was spoken. The stop stands."
        store.append_event(gate.id, "voice.silence", {"source": source, "effect": "reason-unspoken"}, _now())
        _publish_gate(gate)
        return {"status": gate.status, "effect": "reason-unspoken"}
    if gate.status == "rolling_out" or (gate.status == "installed" and session.alert_reason == "install_recheck"):
        gate.status = "rolled_back"
        gate.decision = "hold"
        gate.rollout["percent"] = 0
        effect = "rolled_back"
    elif gate.status in FINAL_STATES or gate.status in {"clear", "allowed_once", "installed"}:
        effect = "unchanged"
    else:
        gate.status = "held"
        gate.decision = "hold"
        effect = "held"
    session.state = "closed"
    session.prompt = "Silence took the safe route."
    if source == "ring_timeout":
        # QA round 3: a call closed for being idle is not 'silence after the call began'. Say what happened.
        held_by_person = _hold_after_go(session) or any(
            d.get("intent") == "hold" and d.get("accepted", True) for d in session.decisions[-1:]
        )
        if held_by_person:
            effect = "hold_expired"
            session.prompt = "The hold timed out. Nothing shipped."
        else:
            session.prompt = "No one answered. Nothing shipped."
    _stamp(gate, "silence_recorded_ns")
    _save_replay(gate, session, "silence", "(silence)", "silence", gate.announced_sha256, True)
    store.append_event(gate.id, "voice.silence", {"source": source, "effect": effect}, _now())
    if session.review and session.review.get("verdict") != "pass":
        store.append_event(gate.id, "reviewer.silence", {"effect": "blocked", "live_gemini": False}, _now())
        session.prompt = "Silence keeps this blocked."
    _leave_shields_unloaded(gate)
    _publish_gate(gate)
    return {"status": gate.status, "effect": effect}


def _advance_refused(gate: Gate, session: Session | None) -> str | None:
    if gate.status in {"paused", "stopped", "rolled_back"}:
        return f"rollout is {gate.status}"
    if gate.status == "blocked":
        return "gate is blocked"
    if gate.status in FINAL_STATES:
        return f"gate is {gate.status}; {FINAL_REASON}"
    recover_lost_verdict(gate)
    if getattr(gate, "verdict_pending", False):
        return "Gemini is still checking the evidence; held"
    sandbox = getattr(gate, "sandbox", None) or {}
    if sandbox.get("state") == "running":
        return "sandbox still running"
    if sandbox.get("route") == "block":
        return "sandbox report blocks this release"
    if session is not None and session.state == "closed":
        return "session closed"
    if session is not None and _hold_after_go(session):
        return "put on hold after the go; say go again to continue"
    return None


def _hold_after_go(session: Session) -> bool:
    """A spoken hold after the last go cancels that go. A hold always wins."""
    for decision in reversed(session.decisions):
        intent = decision.get("intent")
        if intent == "go":
            return False
        if intent in {"hold", "rollback"} and decision.get("accepted", True):
            return True
    return False


PIPELINE_MISMATCH = "The artefact the pipeline is about to deploy is not the approved build."


def ship(gate_id: str, session_id: str, pipeline_sha256: str | None = None) -> dict:
    """The ship tool. pipeline_sha256 is the digest the pipeline re-hashed from the bytes it is about to
    deploy (X-Shipgate-Artefact-Sha256). When sent, it must equal the digest the go is bound to."""
    from shipgate.governance import release_blocked

    blocked, why = release_blocked()
    if blocked:
        return {"accepted": False, "status_code": 409, "reason": why}
    gate = store.get_gate(gate_id)
    if gate is None:
        return _ship(gate_id, session_id, None, pipeline_sha256)
    with gate_lock(gate.id):
        return _ship(gate_id, session_id, gate, pipeline_sha256)


PIPELINE_SHIPS = "the pipeline ships this gate: it re-hashes the artefact and sends X-Shipgate-Artefact-Sha256"


def _ship(gate_id: str, session_id: str, gate, pipeline_sha256: str | None = None) -> dict:
    session = store.get_session(session_id) if session_id else None
    if gate is not None and gate.kind == "ci" and not (pipeline_sha256 or "").strip():
        # A gate opened by the signed CI webhook is shipped by the pipeline only, after its own re-hash (and the
        # opt-in one-bit tamper test). A header-less call (the phone) changes nothing (review 4 Dec 2026, S2).
        store.append_event(gate.id, "tool.refused", {"tool": "go", "reason": PIPELINE_SHIPS}, _now())
        _publish_gate(gate)
        return {"accepted": False, "status_code": 409, "reason": PIPELINE_SHIPS, "status": gate.status}
    if gate is not None:
        refused = _advance_refused(gate, session)
        from shipgate.config import readback_enabled

        if refused is None and session is not None and readback_enabled() and not getattr(session, "readback_ok", False):
            refused = "readback not given yet: read back the last four of the build first"
        if refused:
            store.append_event(gate.id, "tool.refused", {"tool": "go", "reason": refused}, _now())
            _publish_gate(gate)
            return {"accepted": False, "status_code": 409, "reason": refused, "status": gate.status}
        if pipeline_sha256 is not None and session is not None and session.gate_id == gate.id:
            sent = pipeline_sha256.strip().lower().removeprefix("sha256:")
            if sent != (gate.announced_sha256 or "").lower():
                # A changed bit in the pipeline's copy. Rejected, like a changed bit in the server's copy.
                gate.status = "rejected"
                gate.decision = "hold"
                session.state = "closed"
                store.clear_deadline(session)
                shown = sent[:64] if all(c in "0123456789abcdef" for c in sent) else "(not a sha256 digest)"
                store.append_event(
                    gate.id,
                    "tool.rejected",
                    {"tool": "go", "reason": PIPELINE_MISMATCH, "pipeline_sha256": shown, "bound": gate.announced_sha256},
                    _now(),
                )
                _publish_gate(gate)
                return {
                    "accepted": False,
                    "status_code": 409,
                    "reason": PIPELINE_MISMATCH,
                    "pipeline_sha256": shown,
                    "bound": gate.announced_sha256,
                    "status": gate.status,
                }
        if gate.status in {"rolling_out", "clear"} and refused is None:
            # Already shipped. A repeat call (a pipeline that re-checks its bytes after another caller shipped)
            # confirms the digest above and changes nothing: it must not reset a widened rollout to 10 percent.
            store.append_event(gate.id, "tool.ship_repeat", {"status": gate.status, "checked": pipeline_sha256 is not None}, _now())
            _publish_gate(gate)
            return {"accepted": True, "status_code": 200, "status": gate.status, "rollout": gate.rollout,
                    "artefact_sha256": gate.announced_sha256, "already_shipped": True}
    return _tool(gate_id, session_id, "go", _enter_rollout)


def _latest(session: Session, intent: str) -> dict | None:
    if session.state == "closed":
        return None
    for decision in reversed(session.decisions):
        if decision.get("intent") == intent:
            if decision.get("used"):
                # A spoken widen moves one ring once. The unsigned route cannot replay it (review 4 Dec 2026, S6).
                return None
            return decision
    return None


def _tool(gate_id: str, session_id: str, intent: str, apply) -> dict:
    gate = store.get_gate(gate_id)
    session = store.get_session(session_id) if session_id else None
    if gate is None or session is None or session.gate_id != gate.id:
        return {"accepted": False, "status_code": 403, "reason": "voice session required"}
    refused = _advance_refused(gate, session)
    if refused:
        store.append_event(gate.id, "tool.refused", {"tool": intent, "reason": refused}, _now())
        _publish_gate(gate)
        return {"accepted": False, "status_code": 409, "reason": refused, "status": gate.status}
    decision = _latest(session, intent)
    if decision is None:
        store.append_event(gate.id, "tool.refused", {"tool": intent, "reason": f"no spoken {intent} for this artefact"}, _now())
        _publish_gate(gate)
        return {"accepted": False, "status_code": 409, "reason": f"no spoken {intent} for this artefact"}
    ok, detail = hash_ok(gate, decision)
    recomputed = sha256_hex(gate.artefact) if gate.artefact else ""
    if not ok:
        gate.status = "rejected"
        gate.decision = "hold"
        store.append_event(
            gate.id,
            "tool.rejected",
            {"tool": intent, "reason": detail, "recomputed": recomputed, "bound": decision.get("artefact_sha256")},
            _now(),
        )
        _publish_gate(gate)
        return {
            "accepted": False,
            "status_code": 409,
            "reason": detail,
            "recomputed": recomputed,
            "bound": decision.get("artefact_sha256"),
            "announced": gate.announced_sha256,
            "status": gate.status,
        }
    undo = _snapshot(gate, session)
    apply(gate)
    refused = False
    moved = {"percent": int(gate.rollout.get("percent") or 0)} if gate.status in {"rolling_out", "paused"} else {}
    _audit_decision(undo, gate.id, f"tool.{intent}", {"artefact_sha256": recomputed, "blocking": True, **moved}, _now())
    if intent == "widen":
        decision["used"] = True
    if intent == "go":
        _stamp(gate, "t4_hash_verified_release_ns")
        if gate.kind == "preinstall" and gate.burst and gate.status == "clear":
            # A shipped go clears an install burst like a spoken allow: approve writes the ledger rows the proxy serves.
            from shipgate import bursts

            refused = not bursts.approve(gate, decision.get("speaker") or "")
    _publish_gate(gate)
    return {"accepted": True, "status_code": 200, "status": gate.status, "rollout": gate.rollout, "artefact_sha256": recomputed,
            **({"ledger_refused": True} if refused else {})}


def _enter_rollout(gate: Gate) -> None:
    if gate.status in FINAL_STATES:
        return
    if gate.kind == "preinstall":
        # An install has no rollout: the bound go clears this exact package for the developer's machine.
        gate.status = "clear"
        gate.decision = "allow"
        return
    gate.status = "rolling_out"
    gate.decision = "allow"
    gate.rollout["percent"] = 10
    gate.rollout["paused"] = False


def widen(gate_id: str, session_id: str) -> dict:
    gate = store.get_gate(gate_id)
    if gate is not None and gate.status != "rolling_out":
        session = store.get_session(session_id) if session_id else None
        if session is None or session.gate_id != gate.id:
            return {"accepted": False, "status_code": 403, "reason": "voice session required"}
        return {"accepted": False, "status_code": 409, "reason": "widen requires an active rollout", "status": gate.status}
    if gate is not None:
        # Every target in the current ring must run the approved digest; content needs a healthy canary (fleet.py).
        from shipgate.fleet import widen_refusal

        held = widen_refusal(gate)
        if held:
            store.append_event(gate.id, "tool.refused", {"tool": "widen", "reason": held}, _now())
            _publish_gate(gate)
            return {"accepted": False, "status_code": 409, "reason": held, "status": gate.status}

    def apply(bound: Gate) -> None:
        bound.rollout["percent"] = min(100, int(bound.rollout.get("percent") or 0) + 40)

    return _tool(gate_id, session_id, "widen", apply)


ROLLED_FORWARD = {"rolling_out", "paused", "clear", "installed"}
FINAL_HOLDS = {"rolled_back", "stopped", "blocked", "rejected"}


def rollback(gate_id: str, session_id: str, text: str = "roll back", channel: str = "http") -> dict:
    """The person said roll back. It only tightens.

    A rollout that moved (rolling out, paused, clear) goes to rolled back at 0 percent. A gate that never
    shipped is held, and a go not yet shipped is cancelled. A stopped, blocked, rejected or rolled back
    gate stays as it is. No reviewer pass and no hash are needed: nothing moves forward.
    """
    gate = store.get_gate(gate_id)
    if gate is None:
        return {"accepted": False, "status_code": 404, "reason": "unknown gate"}
    session = store.get_session(session_id) if session_id else None
    if session is None or session.gate_id != gate.id:
        return {"accepted": False, "status_code": 403, "reason": "voice session required"}
    with gate_lock(gate.id):
        before = int(gate.rollout.get("percent") or 0)
        if gate.status in ROLLED_FORWARD:
            gate.status = "rolled_back"
            gate.rollout["percent"] = 0
            effect = "rolled_back"
        elif gate.status in FINAL_HOLDS:
            effect = "unchanged"
        else:
            gate.status = "held"
            effect = "held"
        gate.decision = "hold" if gate.status != "blocked" else gate.decision
        at = _now()
        session.decisions.append({"intent": "rollback", "text": text, "artefact_sha256": "", "accepted": True, "at": at})
        if session.alert_reason in ALERT_REASONS or effect == "rolled_back":
            session.silence_consumed = True
        if effect == "rolled_back":
            # Rolled back is final: this session can bind nothing more (review 4 Dec 2026, S4).
            session.state = "closed"
        store.clear_deadline(session)
        if effect == "rolled_back" and gate.installed:
            session.prompt = "Rolled back. The laptop puts back its files from before the install."
        else:
            session.prompt = "Rolled back. The rollout is at 0 percent." if effect == "rolled_back" else "Held. Nothing ships."
        store.append_event(
            gate.id,
            "tool.rollback",
            {"effect": effect, "percent_before": before, "channel": channel, "blocking": True},
            at,
        )
        _save_replay(gate, session, "decision", text, "rollback", gate.announced_sha256, True)
        _publish_gate(gate)
        return {"accepted": True, "status_code": 200, "intent": "rollback", "effect": effect, "status": gate.status, "rollout": gate.rollout, "shipped": False}


def stop(gate_id: str) -> dict:
    with gate_lock(gate_id):
        return _stop(gate_id)


def _stop(gate_id: str) -> dict:
    gate = store.get_gate(gate_id)
    if gate is None:
        return {"ok": False, "status_code": 404}
    gate.status = "stopped"
    gate.decision = "hold"
    session = store.get_session(gate.session_id) if gate.session_id else None
    if session is None:
        session = _open_session(gate, "asking_why", "Why did you stop this?", "desktop_stop", True)
    else:
        store.arm(session, "desktop_stop", "Why did you stop this?", "asking_why")
    store.append_event(gate.id, "console.stop", {"asks": "why"}, _now())
    _publish_gate(gate, {"type": "ask_why"})
    store.publish("voice", session.id, {"type": "ask_why", "prompt": session.prompt, "gate_id": gate.id})
    return {"ok": True, "asked_phone": True, "session_id": session.id, "status": gate.status}


def pause(gate_id: str) -> dict:
    with gate_lock(gate_id):
        return _pause(gate_id)


def _pause(gate_id: str) -> dict:
    gate = store.get_gate(gate_id)
    if gate is None:
        return {"ok": False, "status_code": 404}
    if gate.status in FINAL_STATES or (_shipped(gate) and gate.status not in {"rolling_out", "clear"}):
        # Pause only tightens (review 6 Dec 2026, I2). A stopped, rolled back, blocked or rejected gate, or a shipped
        # gate the deploy job is rolling back (held after ship), keeps its state: "paused" would turn roll back into freeze.
        store.append_event(gate.id, "console.pause", {"paused": False, "effect": "unchanged", "status": gate.status}, _now())
        _publish_gate(gate)
        return {"ok": True, "asked_phone": False, "session_id": gate.session_id, "status": gate.status, "effect": "unchanged"}
    gate.status = "paused"
    gate.rollout["paused"] = True
    session = store.get_session(gate.session_id) if gate.session_id else None
    if session is None:
        session = _open_session(gate, "asking_why", "Why did you pause this?", "desktop_pause", True)
    else:
        store.arm(session, "desktop_pause", "Why did you pause this?", "asking_why")
    store.append_event(gate.id, "console.pause", {"paused": True, "asks": "why"}, _now())
    _publish_gate(gate, {"type": "ask_why"})
    store.publish("voice", session.id, {"type": "ask_why", "prompt": session.prompt, "gate_id": gate.id})
    return {"ok": True, "asked_phone": True, "session_id": session.id, "status": gate.status}


def rollout_health(gate_id: str, error_rate: float, baseline: float, failed: int | None = None) -> dict:
    """`failed`: failed probe requests on the new build in the report's window, when the probe sends counts.
    A spike then also needs at least config.health_min_failed() of them, so one flaky request does not page."""
    from shipgate.config import health_min_failed

    gate = store.get_gate(gate_id)
    if gate is None:
        return {"ok": False, "status_code": 404}
    gate.rollout["error_rate"] = error_rate
    gate.rollout["baseline_error_rate"] = baseline
    spike = error_rate >= 0.05 and (baseline <= 0 or error_rate >= baseline * 3)
    need = health_min_failed()
    if spike and failed is not None and failed < need:
        spike = False
    store.append_event(
        gate.id,
        "rollout.health",
        {"error_rate": error_rate, "baseline": baseline, "spike": spike,
         **({"failed": failed, "min_failed": need} if failed is not None else {})},
        _now(),
    )
    session = store.get_session(gate.session_id) if gate.session_id else None
    # A probe reports every few seconds. Page once per alert: a repeat spike must not restart the
    # silence countdown (silence still rolls back) or re-page a person who answered with a go.
    already = session is not None and session.alert_reason == "health_spike"
    if spike and gate.status == "rolling_out" and not already:
        prompt = "Rollout errors jumped. Stay quiet to roll back. A spoken go keeps this exact artefact. Do not widen."
        if session is None:
            session = _open_session(gate, "awaiting_decision", prompt, "health_spike", True)
        else:
            store.arm(session, "health_spike", prompt, "awaiting_decision")
        store.append_event(gate.id, "voice.alerted", {"reason": "health_spike", "session_id": session.id}, _now())
        public = _public_session(session, gate.provider_label, gate.live_gemini)
        store.publish(
            "voice",
            session.id,
            {
                "type": "alert",
                "prompt": prompt,
                "reason": "health_spike",
                "artefact_sha256": gate.announced_sha256,
                "silence_remaining_s": public.get("silence_remaining_s") if public else None,
            },
        )
    _publish_gate(gate)
    return {"ok": True, "spike": spike, "status": gate.status, "rollout": gate.rollout}


INSTALL_KINDS = {"install", "preinstall"}


def _osv_now(pairs: list[tuple[str, str]]) -> dict[tuple[str, str], list]:
    """Fresh OSV findings per (name, version). The cache is dropped for these pairs: a re-check must see new listings."""
    for pair in pairs:
        advisories._LIVE_CACHE.pop(pair, None)
    return advisories._live_rows(pairs)


def mark_installed(gate_id: str, lockfile_sha256: str, packages: list[tuple[str, str]], snapshot: dict[str, str], team: str = "") -> dict:
    """npm ran after the phone allowed it. Record the lockfile, its packages and the snapshot hashes.

    The advisory ids OSV lists right now are the baseline: a re-check calls only for a listing that is new.
    An OSV read that fails here leaves the baseline short, so a later re-check may call for an older listing.
    That errs toward calling."""
    with gate_lock(gate_id):
        gate = store.get_gate(gate_id)
        if gate is None:
            return {"ok": False, "status_code": 404, "reason": "unknown gate"}
        if (getattr(gate, "team", "") or "") not in {"", team}:
            return {"ok": False, "status_code": 401, "reason": "fail closed: this gate belongs to another team"}
        if gate.kind not in INSTALL_KINDS or gate.status != "clear" or gate.decision != "allow" or gate.installed:
            return {"ok": False, "status_code": 409, "reason": "only an allowed install not yet recorded can be marked installed"}
        found = _osv_now(packages)
        known = sorted({f.rule_id for items in found.values() for f in items if f.rule_id != "advisory-unknown"})
        gate.status = "installed"
        gate.installed = {
            "package": f"{gate.package or gate.repo} at {gate.ref}" if gate.ref else (gate.package or gate.repo),
            "lockfile_sha256": lockfile_sha256,
            "packages": [list(pair) for pair in packages],
            "snapshot": dict(snapshot),
            "known": known,
            # The signer that recorded the install ("" for the shared key or local mode). Only it may re-check.
            "team": team,
            "at": _now(),
        }
        store.append_event(gate.id, "install.installed", {"lockfile_sha256": lockfile_sha256, "packages": len(packages), "snapshot": dict(snapshot)}, _now())
        _publish_gate(gate)
        return {"ok": True, "status": gate.status}


def _new_listings(gate: Gate) -> tuple[list[dict], str]:
    """([{name, version, id, kind}], "") for new malicious or critical listings, or ([], why OSV could not be read)."""
    pairs = [(str(name), str(version)) for name, version in gate.installed.get("packages") or []]
    known = set(gate.installed.get("known") or [])
    hits: list[dict] = []
    for (name, version), found in _osv_now(pairs).items():
        if any(f.rule_id == "advisory-unknown" for f in found):
            return [], "OSV could not be read"
        new = {f.rule_id for f in found} - known
        hits += [{"name": name, "version": version, "id": vid, "kind": "malicious"} for vid in sorted(new) if vid.startswith("MAL-")]
        rest = {vid for vid in new if not vid.startswith("MAL-")}
        if not rest:
            continue
        # querybatch rows carry no severity; read the full records for the new ids only.
        try:
            rows = advisories.osv_query("npm", name, version)
        except advisories.OSVError:
            return [], "OSV could not be read"
        for row in rows:
            if rest & {row["id"], *row["aliases"]} and (row["malicious"] or row["severity"] == "critical"):
                hits.append({"name": name, "version": version, "id": row["id"], "kind": "malicious" if row["malicious"] else "critical"})
    return hits, ""


def install_recheck_prompt(gate: Gate, hits: list[dict]) -> str:
    first = hits[0]
    kind = "as malicious" if first["kind"] == "malicious" else "as critical"
    listed = f"listed {first['name']} at {first['version']} {kind}, {first['id']}"
    more = f" It listed {len(hits) - 1} more." if len(hits) > 1 else ""
    return f"Since you installed {gate.installed.get('package')}, OSV {listed}.{more} Roll it back? Silence rolls it back."


def install_recheck(gate_id: str, team: str = "") -> dict:
    """Ask OSV again about an allowed install. A new MAL- or critical listing calls the phone: roll it back, or
    silence rolls it back. Never through allow-once or triage: only this gate's own lockfile packages."""
    with gate_lock(gate_id):
        gate = store.get_gate(gate_id)
        if gate is None:
            return {"ok": False, "status_code": 404, "reason": "unknown gate"}
        session = store.get_session(gate.session_id) if gate.session_id else None
        if gate.installed and gate.installed.get("team", "") != team:
            return {"ok": False, "status_code": 401, "reason": "fail closed: another signer recorded this install"}
        if gate.status != "installed" or not gate.installed:
            return {"ok": True, "alerted": False, "status": gate.status}
        if session is not None and session.alert_reason == "install_recheck" and not session.silence_consumed:
            return {"ok": True, "alerted": True, "status": gate.status, "findings": gate.installed.get("alert") or []}
        hits, problem = _new_listings(gate)
        store.append_event(gate.id, "install.rechecked", {"findings": [h["id"] for h in hits], **({"error": problem} if problem else {})}, _now())
        if problem:
            return {"ok": False, "status_code": 503, "reason": f"fail closed: {problem}; not re-checked"}
        if not hits:
            return {"ok": True, "alerted": False, "status": gate.status, "findings": []}
        prompt = install_recheck_prompt(gate, hits)
        gate.installed["alert"] = hits
        if session is None:
            session = _open_session(gate, "awaiting_decision", prompt, "install_recheck", True)
        else:
            store.arm(session, "install_recheck", prompt, "awaiting_decision")
        store.append_event(gate.id, "voice.alerted", {"reason": "install_recheck", "session_id": session.id, "findings": [h["id"] for h in hits]}, _now())
        public = _public_session(session, gate.provider_label, gate.live_gemini)
        store.publish(
            "voice",
            session.id,
            {
                "type": "alert",
                "prompt": prompt,
                "reason": "install_recheck",
                "artefact_sha256": gate.announced_sha256,
                "silence_remaining_s": public.get("silence_remaining_s") if public else None,
            },
        )
        _publish_gate(gate)
        return {"ok": True, "alerted": True, "status": gate.status, "findings": hits}


def flip_artefact(gate_id: str) -> dict:
    gate = store.get_gate(gate_id)
    if gate is None:
        return {"ok": False, "status_code": 404}
    gate.artefact = flip_one_bit(gate.artefact)
    recomputed = sha256_hex(gate.artefact)
    store.append_event(gate.id, "fixture.bitflip", {"recomputed": recomputed, "announced": gate.announced_sha256}, _now())
    _publish_gate(gate)
    return {"ok": True, "announced": gate.announced_sha256, "recomputed": recomputed}


def reinvestigate(gate_id: str) -> dict | None:
    gate = store.get_gate(gate_id)
    if gate is None:
        return None
    draft = evidence.deterministic_verdict(triage.route_for([]), [])
    # Rebuild a cited draft from the lines already stored.
    draft = gate.verdict_text.split("\nProvider:")[0].strip() or draft
    try:
        completed = llm.investigate(gate.evidence_text, draft)
        text = completed["text"]
        provider = completed["provider"]
        live = completed["live_gemini"]
        label = completed["label"]
    except llm.PaidCallsDisabled as exc:
        text = draft + "\n" + str(exc)
        provider = "gemini-disabled" if llm_mode_is_gemini() else "unavailable"
        live = False
        label = provider
    ok, _problems = evidence.validate_citations(gate.evidence_text, text)
    if ok:
        gate.verdict_text = text
        gate.provider = provider
        gate.provider_label = label
        gate.live_gemini = live
    else:
        gate.fail_closed = True
        if gate.status == "awaiting":
            gate.status = "held"
            gate.decision = "hold"
    store.append_event(gate.id, "verdict.reviewed", {"provider": provider, "citations_ok": ok, "live_gemini": live}, _now())
    _publish_gate(gate)
    return public_gate(gate)


def adk_not_installed() -> bool:
    from shipgate.tools import adk_registration

    return not bool(adk_registration().get("adk"))


def compliance(gate_id: str) -> dict:
    gate = store.get_gate(gate_id)
    if gate is None:
        return {"ok": False, "status_code": 404}
    chain = store.chain_report()
    jdk = [item for item in gate.findings if item["rule_id"] == JDK_CVE]
    lines = [
        f"# Compliance report {gate.id}",
        "",
        f"Status: {gate.status}",
        f"Decision: {gate.decision}",
        f"Artefact SHA-256: {gate.announced_sha256}",
        f"Provider: {gate.provider_label}",
        f"Live Gemini: {gate.live_gemini}",
        f"Latency cohort: {gate.latency.get('cohort')}",
        "ADK: not installed" if adk_not_installed() else "ADK: installed, local tools still enforce the hash",
        "Policy: Stop and Pause only. Both ask the phone why. Silence takes the safe route. Spoken go is hash-bound. Unknown and unreachable states fail closed.",
        f"Audit chain ok: {chain['ok']} ({chain['count']} events)",
        "",
        "## Events",
    ]
    for event in store.events_for(gate.id):
        lines.append(f"- {event['kind']} {event['hash']} prev {event['prev_hash']}")
    lines.extend(["", "## Spoken decisions"])
    session = store.get_session(gate.session_id) if gate.session_id else None
    for decision in (session.decisions if session else []):
        lines.append(
            f"- {decision.get('intent')} accepted={decision.get('accepted')} bound={decision.get('artefact_sha256')}"
        )
    lines.extend(["", "## Why replays"])
    for replay in store.replays_for(gate.id):
        if replay.get("kind") == "why":
            lines.append(f"- {replay.get('text')}")
    invites = (gate.blast or {}).get("reviewer_invites") or []
    lines.extend(["", "## Reviewer invites"])
    if invites:
        for invite in invites:
            lines.append(f"- {invite.get('owner')} {invite.get('path')} recorded, not sent")
    else:
        lines.append("- none recorded")
    lines.extend(["", "## Findings"])
    for item in gate.findings:
        lines.append(f"- {item['severity']} {item['rule_id']}: {item['summary']}")
    if jdk:
        lines.append("")
        lines.append(
            "CVE-2026-114938 is High, CVSS 8.1, from NVD, OpenJDK and CERT-EU. "
            "Sources: https://services.nvd.nist.gov/rest/json/cves/2.0?cveId=CVE-2026-114938 , "
            "https://cert.europa.eu/publications/security-advisories/2026-021/ , "
            "https://openjdk.org/groups/vulnerability/advisories/2026-11-17 . "
            "It was not in OSV.dev as of 19 Nov 2026. Severity stays High."
        )
    lines.append("")
    lines.append("Historical incidents are outside what this report claims.")
    return {"ok": True, "markdown": "\n".join(lines), "chain": chain, "gate": public_gate(gate)}


def latency_report() -> dict:
    cohorts: dict[str, dict] = {
        "local-scripted-fake": {"records": [], "live_gemini": False},
        "live-gemini": {"records": [], "live_gemini": True, "note": "No run in this cohort. This older panel counts pipeline stage timings only; Gemini Live turn latency is in /api/v1/latency/decisions."},
    }
    labels = set()
    for gate in store.list_gates():
        lat = gate.latency or {}
        cohort = lat.get("cohort") or "local-scripted-fake"
        cohorts.setdefault(cohort, {"records": [], "live_gemini": bool(lat.get("live_gemini"))})
        cohorts[cohort]["records"].append(lat)
        if lat.get("provider_label"):
            labels.add(lat["provider_label"])
    def stages_for(records: list[dict]) -> dict:
        names = ["scan_ms", "voice_dispatch_ms", "human_turn_ms", "release_commit_ms", "total_e2e_ms"]
        built = {}
        for name in names:
            values = [row[name] for row in records if isinstance(row.get(name), (int, float))]
            built[name] = {"p50": _percentile(values, 50), "p95": _percentile(values, 95), "n": len(values)}
        return built
    rendered = {}
    for name, row in cohorts.items():
        records = row["records"]
        rendered[name] = {
            "n": len(records),
            "complete_runs": sum(1 for item in records if _pipeline_run(item)),
            "live_gemini": bool(row.get("live_gemini")) and name == "live-gemini" and len(records) > 0,
            "provider_label": records[-1].get("provider_label") if records else None,
            "stages": stages_for(records),
            "note": row.get("note") if not records else None,
        }
    if not rendered["live-gemini"]["n"]:
        rendered["live-gemini"]["note"] = "No run in this cohort. This older panel counts pipeline stage timings only; Gemini Live turn latency is in /api/v1/latency/decisions."
        rendered["live-gemini"]["live_gemini"] = False
    provider_label = labels.pop() if len(labels) == 1 else ("mixed" if labels else None)
    return {
        "provider_label": provider_label,
        "live_gemini": rendered["live-gemini"]["n"] > 0,
        "note": "Cohorts are not mixed. Not live Gemini Live latency unless cohort is live-gemini.",
        "samples": sum(item["n"] for item in rendered.values()),
        "cohorts": rendered,
        "stages": rendered["local-scripted-fake"]["stages"],
    }


def _add(bucket: list, left, right) -> None:
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        bucket.append(round(right - left, 3))


def _percentile(values: list[float], percent: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if percent <= 0:
        return ordered[0]
    if percent >= 100:
        return ordered[-1]
    import math

    rank = math.ceil(len(ordered) * percent / 100) - 1
    rank = min(max(rank, 0), len(ordered) - 1)
    return ordered[rank]


def _pipeline_run(lat: dict) -> bool:
    """A counted bench run spoke over the voice socket and released at the ship tool."""
    if lat.get("human_turn_channel") != "voice-websocket":
        return False
    if lat.get("cohort") == "live-gemini":
        return False
    if not isinstance(lat.get("t4_hash_verified_release_ns"), int):
        return False
    release = lat.get("release_commit_ms")
    if not isinstance(release, (int, float)) or release <= 0:
        return False
    for name in ("scan_ms", "voice_dispatch_ms", "human_turn_ms", "release_commit_ms", "total_e2e_ms"):
        if not isinstance(lat.get(name), (int, float)):
            return False
    return True


def run_bench(n: int = 12) -> dict:
    """Compatibility summary. The measured cohort is produced by scripts/run_latency_bench.py."""
    report = latency_report()
    local = report["cohorts"]["local-scripted-fake"]
    report["bench_n"] = n
    complete = int(local.get("complete_runs") or 0)
    report["result"] = "pass" if complete >= n and report["live_gemini"] is False else "fail"
    report["cohort"] = "local-scripted-fake"
    report["provider_label"] = local.get("provider_label") or report.get("provider_label")
    return report


# ---------------------------------------------------------------- sandbox integration (sandbox_gate.py)


def _sandbox_running(gate: Gate) -> bool:
    return (getattr(gate, "sandbox", None) or {}).get("state") == "running"


def sandbox_expect(gate: Gate, timeout_s: int | None = None) -> None:
    """A sandbox run is coming for this gate. Hold the page until it reports or times out."""
    from shipgate import sandbox_gate

    gate.sandbox = sandbox_gate.new_state(int(timeout_s or sandbox_gate.DEFAULT_TIMEOUT_S))
    session = store.get_session(gate.session_id) if gate.session_id else None
    if session is not None:
        gate.sandbox["held_prompt"] = session.prompt
        session.prompt = "Sandbox running. The gate stays held until it reports."
        store.clear_deadline(session)
        session.silence_pending = False
    store.append_event(gate.id, "sandbox.waiting", {"deadline_at": gate.sandbox["deadline_at"]}, _now())
    _publish_gate(gate)


def _sandbox_voice(gate: Gate, state: str, text: str) -> None:
    if gate.session_id:
        store.publish("voice", gate.session_id, {"type": "sandbox", "gate_id": gate.id, "state": state, "text": text[:160]})


def sandbox_events(gate_id: str, run_id: str, events: list[dict]) -> dict:
    """Append a validated batch to the gate's live timeline. Dedupe by (run_id, seq)."""
    from shipgate import sandbox_gate

    gate = store.get_gate(gate_id)
    if gate is None:
        return {"ok": False, "status_code": 404, "reason": "unknown gate"}
    if not gate.sandbox:
        sandbox_expect(gate)
    sandbox = gate.sandbox
    if sandbox.get("run_id") and sandbox["run_id"] != run_id:
        return {"ok": False, "status_code": 409, "reason": "events from a different sandbox run"}
    if sandbox.get("state") != "running":
        return {"ok": False, "status_code": 409, "reason": f"sandbox already {sandbox.get('state')}"}
    fresh = [event for event in events if event["seq"] not in sandbox["seen"]]
    if sandbox["events_total"] + len(fresh) > sandbox_gate.MAX_EVENTS_PER_GATE:
        return {"ok": False, "status_code": 429, "reason": "sandbox event cap for this gate reached"}
    first = not sandbox.get("run_id")
    sandbox["run_id"] = run_id
    for event in sorted(fresh, key=lambda row: row["seq"]):
        sandbox["seen"].add(event["seq"])
        sandbox["timeline"].append(event)
        sandbox["events_total"] += 1
        if event["type"] == "stage.end" and event["stage"] in sandbox_gate.SECTIONS:
            sandbox["stages"][event["stage"]] = {"status": event.get("status", "fail"), "line": event["text"]}
    sandbox["timeline"] = sandbox["timeline"][-sandbox_gate.TIMELINE_KEEP :]
    if first:
        store.append_event(gate.id, "sandbox.started", {"run_id": run_id}, _now())
    if fresh:
        _publish_gate(gate)
        _sandbox_voice(gate, "running", fresh[-1]["text"])
    return {"ok": True, "status_code": 200, "accepted": len(fresh), "duplicates": len(events) - len(fresh), "events_total": sandbox["events_total"]}


def _sandbox_rearm(gate: Gate, prompt: str) -> None:
    store.touch(store.get_session(gate.session_id) if gate.session_id else None)
    session = store.get_session(gate.session_id) if gate.session_id else None
    if session is None or session.state == "closed":
        return
    store.arm(session, "voice", prompt, "awaiting_decision")
    if silence_starts_on() == "spoken":
        session.deadline = None
        session.silence_pending = True
    from shipgate.page import build_page

    gate.page = build_page(gate.id, gate.session_id, prompt)
    store.append_event(gate.id, "page.pushed", {"sent": False, "transport": gate.page["transport"], "screen": "why"}, _now())


def _prompt_for(gate: Gate, held_prompt: str, line: str, route: str) -> str:
    announced = gate.announced_sha256
    if route == "block" or gate.status == "blocked":
        return f"Blocked. {gate.tier.get('reason', line)} Artefact {announced}. Silence keeps it blocked."
    if route == "voice":
        return (
            f"Here is why this is held. {gate.tier.get('reason', line)} Artefact {announced}. "
            "Say why you need it, then go, allow, or block. Silence keeps it blocked."
        )
    return f"{held_prompt} {line}".strip()


def sandbox_report(gate_id: str, report: dict, *, replay: bool = False) -> dict:
    """Attach one validated sandbox report. Tightens only. Raises sandbox_gate.Invalid on bad input."""
    from shipgate import sandbox_gate
    from shipgate.policy_floor import suggested_route, tighten_route

    gate = store.get_gate(gate_id)
    if gate is None:
        return {"ok": False, "status_code": 404, "reason": "unknown gate"}
    if gate.status in {"rolling_out", "clear", "allowed_once", "allow_once_granted"}:
        return {"ok": False, "status_code": 409, "reason": f"gate already {gate.status}; sandbox report too late"}
    sandbox = gate.sandbox or {}
    digest = hashlib.sha256(json.dumps(report, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if sandbox.get("state") == "done":
        # A CI retry of the very same report (a slow reply) gets the same answer and changes nothing.
        if sandbox.get("report_sha256") == digest:
            return {"ok": True, "status_code": 200, "gate": public_gate(gate), "repeat": True}
        return {"ok": False, "status_code": 409, "reason": "this gate already has a sandbox report"}
    norm = sandbox_gate.validate_report(report)
    if sandbox.get("run_id") and sandbox["run_id"] != norm["run_id"]:
        return {"ok": False, "status_code": 409, "reason": "report from a different sandbox run"}
    if not sandbox:
        sandbox = sandbox_gate.new_state(sandbox_gate.DEFAULT_TIMEOUT_S)
    timed_out = sandbox.get("state") == "timed_out"
    held_prompt = str(sandbox.get("held_prompt") or "")
    pol = sandbox_gate.policy(norm)
    line = sandbox_gate.spoken_headline(norm)
    sandbox.update(
        {
            "state": "done",
            "run_id": norm["run_id"],
            "report_sha256": digest,
            "headline": line,
            "overall": norm["overall"],
            "route": pol["route"],
            "reasons": pol["reasons"][:6],
            "rows": sandbox_gate.rows(norm),
            "replay": replay,
            "label": "REPLAY · recorded sandbox run" if replay else f"sandbox run · {norm['environment'].get('runner') or 'unknown runner'}",
            "environment": norm["environment"],
            "received_at": _now(),
        }
    )
    gate.sandbox = sandbox

    # Evidence: the runner's text is untrusted, so it goes in its own nonce fence with numbered lines.
    used = [int(m) for m in re.findall(r"\[E(\d+):\d+\]", gate.evidence_text or "")]
    excerpt = f"E{(max(used) if used else 0) + 1}"
    lines = [
        f"sandbox report, untrusted runner output, run {norm['run_id']}, {norm['environment'].get('os')} {norm['environment'].get('isolation')}",
        "runner headline: " + (norm["runner_headline"] or "(none)"),
        f"overall {norm['overall']}; spoken line: {line}",
    ]
    for name in sandbox_gate.SECTIONS:
        section = norm["sections"][name]
        first = next((row["text"] for row in section["findings"] if row["level"] == section["status"]), "")
        lines.append(f"{name} {section['status']}: {first}"[:300])
    nonce = uuid.uuid4().hex
    body = "\n".join(f"[{excerpt}:{i}] {evidence._escape_fence(text)}" for i, text in enumerate(lines, 1))
    gate.evidence_text = (gate.evidence_text or "") + f"\n<<PKG_DATA nonce={nonce}>>\n{body}\n<<END_PKG_DATA nonce={nonce}>>"

    source = "sandbox replay (recorded run)" if replay else f"sandbox ({norm['environment'].get('runner') or 'runner'})"
    added: list[Finding] = []
    for row in sandbox_gate.finding_rows(norm, pol["route"]):
        section_index = 4 + sandbox_gate.SECTIONS.index(row["rule_id"].removeprefix("sandbox-"))
        item = Finding(row["rule_id"], row["severity"], row["summary"], row["detail"], line=section_index, excerpt_id=excerpt)
        added.append(item)
        data = item.to_dict()
        data["kind"] = "sandbox"
        data["source"] = source
        gate.findings.append(data)

    current = "block" if gate.status == "blocked" else "voice"
    route = tighten_route(current, pol["route"])
    draft = evidence.deterministic_verdict(route, added or [Finding("sandbox-summary", "info", line, line=3, excerpt_id=excerpt)])
    try:
        completed = llm.investigate(gate.evidence_text, draft)
        verdict = completed["text"]
        ok, _problems = evidence.validate_citations(gate.evidence_text, verdict)
        if ok:
            before_model = route
            route = tighten_route(route, suggested_route(verdict))
            if route != before_model:
                # The model's re-read of the sandbox evidence is stricter than the sandbox policy. Say so.
                _tightened_event(gate.id, "sandbox", before_model, route, verdict, str(completed.get("provider") or ""), True,
                                 {"sandbox_route": pol["route"]})
            gate.verdict_text = gate.verdict_text + "\nSandbox: " + verdict
        else:
            gate.fail_closed = True
    except Exception as exc:  # model failed: hold, never allow
        log.warning("sandbox verdict failed, fail closed: %s", type(exc).__name__)
        gate.fail_closed = True

    if route == "block":
        gate.status, gate.decision = "blocked", "block"
    else:
        gate.decision = "hold"
        if gate.fail_closed and gate.status == "awaiting":
            gate.status = "held"
    if pol["route"] != "clear" or timed_out:
        old = str((gate.tier or {}).get("reason") or "")
        reason = line if not old or (gate.tier or {}).get("level") == "clean" or timed_out else f"{old} {line}"
        gate.tier = {"level": "risky", "tier": "risky", "reason": reason, "phone": True}
    store.append_event(
        gate.id,
        "sandbox.report",
        {"run_id": norm["run_id"], "overall": norm["overall"], "route": pol["route"], "final_route": route, "replay": replay, "statuses": {n: norm["sections"][n]["status"] for n in sandbox_gate.SECTIONS}},
        _now(),
    )
    _sandbox_rearm(gate, _prompt_for(gate, held_prompt, line, "block" if route == "block" else ("voice" if pol["route"] != "clear" or timed_out else "clear")))
    _publish_gate(gate)
    _sandbox_voice(gate, "done", line)
    return {"ok": True, "status_code": 200, "gate": public_gate(gate)}


def sandbox_timeout(gate_id: str) -> dict | None:
    """The sandbox did not report in time. Hold, and only then page the approver."""
    gate = store.get_gate(gate_id)
    if gate is None or not _sandbox_running(gate):
        return None
    gate.sandbox["state"] = "timed_out"
    gate.sandbox["headline"] = "Sandbox did not report in time. Held."
    gate.fail_closed = True
    gate.decision = "block" if gate.status == "blocked" else "hold"
    if gate.status == "awaiting":
        gate.status = "held"
    gate.findings.append({**Finding("sandbox-timeout", "high", "Sandbox did not report in time; held", "sandbox").to_dict(), "kind": "sandbox", "source": "gate clock"})
    gate.tier = {"level": "risky", "tier": "risky", "reason": "Sandbox did not report in time. Held.", "phone": True}
    store.append_event(gate.id, "sandbox.timed_out", {"run_id": gate.sandbox.get("run_id") or ""}, _now())
    _sandbox_rearm(gate, _prompt_for(gate, "", "Sandbox did not report in time.", "voice"))
    _publish_gate(gate)
    _sandbox_voice(gate, "timed_out", gate.sandbox["headline"])
    return public_gate(gate)


# Digest readback (SHIPGATE_READBACK=1). After a go, the approver says the last four of the 8-character
# build id (digest characters 5 to 8). Extra proof for people only: a match ships nothing, the ship tool
# still re-hashes the bytes, and a second wrong readback closes the session to held.
READBACK_TRIES = 2
_HEX4 = re.compile(r"^[0-9a-f]{4}$")


def readback_digits(gate: Gate) -> str:
    digest = str(gate.announced_sha256 or "").lower().removeprefix("sha256:")
    return digest[4:8]


def readback(session_id: str, digits: str | None, mode: str = "spoken") -> dict:
    store.touch(store.get_session(session_id))
    session = store.get_session(session_id)
    if session is None:
        return {"ok": False, "status_code": 404, "reason": "unknown session"}
    gate = store.get_gate(session.gate_id)
    if gate is None:
        return {"ok": False, "status_code": 404, "reason": "unknown gate"}
    if session.state != "bound":
        return {"ok": False, "status_code": 409, "reason": "no bound go to read back", "held": session.state == "closed"}
    heard = "".join(str(digits or "").split()).lower()
    mode = "typed" if mode == "typed" else "spoken"
    expected = readback_digits(gate)
    held = False
    if not heard:
        result, ok = "not_given", False
    elif _HEX4.match(heard) and len(expected) == 4 and heard == expected:
        result, ok = "matched", True
        session.readback_ok = True
    else:
        result, ok = "mismatch", False
        session.readback_misses += 1
        if session.readback_misses >= READBACK_TRIES:
            held = True
            session.state = "closed"
            session.prompt = "The readback did not match. That is not this build. Nothing ships."
            store.clear_deadline(session)
            if gate.status not in {"rolling_out", "clear", "rejected", "stopped", "paused", "rolled_back", "blocked"}:
                gate.status = "held"
                gate.decision = "hold"
    store.append_event(
        gate.id,
        "voice.readback",
        {
            "ok": ok,
            "result": result,
            "mode": mode,
            "attempt": session.readback_misses if result == "mismatch" else None,
            "heard": heard if _HEX4.match(heard) else "",
            "held": held,
        },
        _now(),
    )
    _publish_gate(gate)
    return {"ok": ok, "status_code": 200, "result": result, "held": held, "status": gate.status, "tries_left": max(0, READBACK_TRIES - session.readback_misses)}
