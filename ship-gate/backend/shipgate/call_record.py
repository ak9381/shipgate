"""The call as a record: a transcript and an end-of-call decision summary, read from the audit trail only.

No model call. The same events always give the same answer. Every number here comes from an event or the
gate's own digest. Spoken words (the person's and the model's) are returned as plain data: screens set them
as text, never as markup.
"""

from __future__ import annotations

import os
import re
from datetime import datetime

DIGIT_WORDS = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine")
TEXT_CAP = 600
REASON_CAP = 400
GO_INTENTS = {"go": "Go", "allow": "Allow", "allow_once": "Allow once", "allow_install": "Allow"}


def spoken_prefix(digest: str, n: int = 4) -> str:
    """The first build characters as a person says them: digits as words, letters as capitals."""
    out = []
    for char in (digest or "").lower()[:n]:
        out.append(DIGIT_WORDS[int(char)] if char.isdigit() else char.upper())
    return ", ".join(out)


def build_short(digest: str) -> str:
    digest = (digest or "").lower()
    return f"{digest[:4]} {digest[4:8]}".strip() if digest else ""


def _strict() -> bool:
    return os.environ.get("SHIPGATE_SPOKEN_BUILD", "").strip() == "1"


def say_go_chip(digest: str) -> str:
    return f"Say: Go {digest[:4]}" if _strict() and digest else "Say: Go"


def _clip(text: object, cap: int = TEXT_CAP) -> str:
    value = " ".join(str(text or "").split())
    return value if len(value) <= cap else value[: cap - 1].rstrip() + "…"


def _sentence(text: object) -> str:
    value = _clip(text, 200).rstrip(".")
    return value[:1].upper() + value[1:] if value else ""


def _escalated_to(body: dict) -> str:
    named = str(body.get("escalated_to") or "").strip()
    if named:
        return named
    found = re.search(r"[Ee]scalated to ([^.]+)\.", str(body.get("question") or ""))
    return found.group(1).strip() if found else "a second approver"


def _item(event: dict, kind: str, text: str, tone: str = "neutral", who: str | None = None, label: str = "", n: int = 0) -> dict:
    return {
        "id": f"{str(event.get('hash') or '')[:12]}-{n}",
        "kind": kind,
        "who": who,
        "label": label,
        "text": text,
        "tone": tone,
        "ts": event.get("ts") or "",
    }


def _chips(event: dict, digest: str) -> list[dict]:
    """System chips for one audit event: what the gate did at that moment."""
    kind = event.get("kind")
    body = event.get("payload") or {}
    chip = lambda text, tone="neutral", n=0: _item(event, "chip", text, tone, n=n)  # noqa: E731
    if kind == "reviewer.verdict":
        verdict = str(body.get("verdict") or "")
        if verdict == "pass":
            return [chip("Reviewer passed", "sage"), chip(say_go_chip(digest), "sage", 1)]
        if verdict == "escalate":
            return [chip(f"Escalated to {_escalated_to(body)}", "clay")]
        question = _clip(body.get("question"), 240) or "say what this change does"
        return [chip(f"Reviewer asks: {question}", "ochre")]
    if kind == "voice.decision":
        intent = str(body.get("intent") or "")
        accepted = body.get("accepted") is True
        if accepted and intent in GO_INTENTS:
            bound = build_short(str(body.get("artefact_sha256") or digest))
            return [chip(f"{GO_INTENTS[intent]} bound to {bound}", "sage")]
        if accepted and intent == "hold":
            return [chip("Rolled back", "clay") if body.get("effect") == "rolled_back" else chip("Held", "ochre")]
        if accepted and intent == "block_install":
            return [chip("Blocked", "clay")]
        reason = body.get("reason")
        if not accepted and reason:
            return [chip(f"Refused: {_clip(reason, 160)}", "clay")]
        return []
    if kind == "tool.refused":
        if body.get("tool") == "say_go":
            return [chip(f"Didn't catch the build. {say_go_chip(digest)}", "ochre")]
        return [chip(f"Refused: {_clip(body.get('reason'), 160)}", "clay")]
    if kind == "tool.rejected":
        return [chip(f"Refused: {_clip(body.get('reason'), 160)}", "clay")]
    if kind == "tool.go":
        percent = body.get("percent")
        return [chip(f"Shipped at {int(percent)}%" if isinstance(percent, int) else "Shipped", "sage")]
    if kind == "tool.widen":
        percent = body.get("percent")
        return [chip(f"Widened to {int(percent)}%" if isinstance(percent, int) else "Widened", "sage")]
    if kind == "tool.rollback":
        effect = body.get("effect")
        if effect == "rolled_back":
            return [chip("Rolled back", "clay")]
        return [chip("Held", "ochre")] if effect == "held" else []
    if kind == "voice.barge_in":
        effect = body.get("effect")
        return [chip("Rolled back", "clay")] if effect == "rolled_back" else [chip("Held", "ochre")] if effect == "held" else []
    if kind in {"voice.silence", "reviewer.silence"}:
        return [chip("Silence. Held.", "ochre")]
    if kind == "console.stop":
        return [chip("Stopped from the desk", "clay")]
    if kind == "console.pause":
        return [chip("Paused from the desk", "ochre")]
    if kind in {"live.error", "live.refused"}:
        return [chip("Live voice unavailable. Held.", "ochre")]
    return []


def transcript(events: list[dict], digest: str = "") -> list[dict]:
    """Lines ("gate" and "you") and chips, in call order.

    Gemini Live: lines come from live.turn. Tools run inside a turn and are audited before it, so their chips
    wait and go after that turn's "you" line and before the gate's reply. The gate's lines say "Gemini" only
    when the relay was real; a stub says "Gate". Browser voice: the reviewed words are the person's line, and
    the gate's spoken prompts come from voice.prompt_spoken.
    """
    live = any(event.get("kind") == "live.turn" for event in events)
    items: list[dict] = []
    pending: list[dict] = []
    last_chip = ""
    for event in events:
        kind = event.get("kind")
        body = event.get("payload") or {}
        if kind == "live.turn":
            label = "Gemini" if body.get("real") is True else "Gate"
            user = _clip(body.get("user_text"))
            said = _clip(body.get("gate_text"))
            if user:
                items.append(_item(event, "line", user, who="you", label="You", n=0))
            items.extend(pending)
            pending = []
            if said:
                items.append(_item(event, "line", said, who="gate", label=label, n=1))
            continue
        if not live and kind == "voice.prompt_spoken" and body.get("prompt"):
            items.append(_item(event, "line", _clip(body.get("prompt")), who="gate", label="Gate"))
            continue
        if not live and kind == "reviewer.verdict" and str(body.get("transcript") or "").strip():
            items.append(_item(event, "line", _clip(body.get("transcript")), who="you", label="You", n=9))
        if not live and kind == "voice.why" and str(body.get("text") or "").strip():
            items.append(_item(event, "line", _clip(body.get("text")), who="you", label="You"))
            continue
        if kind in {"call.interrupted", "call.resumed"}:
            # Not part of a model turn: it marks the moment. Tool chips still waiting for their turn go first.
            items.extend(pending)
            pending = []
            text, tone = ("Interrupted", "ochre") if kind == "call.interrupted" else ("Back on the call", "neutral")
            items.append(_item(event, "chip", text, tone))
            last_chip = text
            continue
        for chip in _chips(event, digest):
            if chip["text"] == last_chip and chip["text"].startswith("Silence"):
                continue
            last_chip = chip["text"]
            (pending if live else items).append(chip)
    items.extend(pending)
    return items


# Summary


OUTCOME_WORD = {
    "bound": "Approved",
    "held": "Held",
    "blocked": "Blocked",
    "rejected": "Refused",
    "escalated": "Escalated",
    "rolled_back": "Rolled back",
    "open": "In progress",
}


def _hhmm(ts: str) -> str:
    try:
        return datetime.fromisoformat(ts).strftime("%H:%M") + " UTC"
    except (TypeError, ValueError):
        return "time not recorded"


def _last(events: list[dict], test) -> dict | None:
    for event in reversed(events):
        if test(event):
            return event
    return None


def _accepted_go(event: dict) -> bool:
    body = event.get("payload") or {}
    return event.get("kind") == "voice.decision" and body.get("accepted") is True and str(body.get("intent") or "") in GO_INTENTS


def _outcome(gate, events: list[dict]) -> tuple[str, dict | None]:
    status = str(getattr(gate, "status", "") or "")
    session_closed = False
    try:
        from shipgate.store import store

        session = store.get_session(gate.session_id) if getattr(gate, "session_id", None) else None
        session_closed = bool(session is not None and session.state == "closed")
    except Exception:
        session = None
    kinds = lambda *names: (lambda event: event.get("kind") in names)  # noqa: E731
    if status == "rejected":
        return "rejected", _last(events, kinds("tool.rejected", "tool.refused"))
    if status == "rolled_back":
        return "rolled_back", _last(events, kinds("tool.rollback", "voice.barge_in", "voice.silence", "voice.decision"))
    if status == "blocked":
        return "blocked", _last(events, kinds("voice.decision", "reviewer.silence", "voice.silence", "gate.opened"))
    if status in {"stopped", "paused"}:
        return "held", _last(events, kinds("console.stop", "console.pause", "live.tool"))
    go = _last(events, _accepted_go)
    verdict = _last(events, kinds("reviewer.verdict"))
    if go is not None and (verdict is None or verdict["ts"] <= go["ts"] or (verdict.get("payload") or {}).get("verdict") == "pass"):
        return "bound", go
    if verdict is not None and (verdict.get("payload") or {}).get("verdict") == "escalate":
        return "escalated", verdict
    # A silence hold before the person pressed Continue does not end the call: only what came after counts.
    resumed_at = max((i for i, e in enumerate(events) if e.get("kind") == "call.resumed"), default=-1)
    after = events[resumed_at + 1 :]
    held = _last(after, lambda e: (e.get("kind") == "voice.decision" and (e.get("payload") or {}).get("intent") == "hold" and (e.get("payload") or {}).get("accepted") is True) or e.get("kind") in {"voice.silence", "tool.rollback"})
    if held is not None or session_closed:
        return "held", held or (events[-1] if events else None)
    return "open", None


def _reason_short(text: str) -> str:
    """The person's first clause, in their words, for the one-line summary. The full reason is in `reason`."""
    first = re.split(r"(?<=[.!?])\s", text, maxsplit=1)[0].rstrip(".!? ")
    if len(first) > 90:
        clause = re.split(r"[,;:]\s", first, maxsplit=1)[0]
        first = clause if len(clause) >= 20 else first
    if len(first) > 90:
        first = first[:90].rsplit(" ", 1)[0] + "…"
    return first.rstrip(".")


def summary_for(gate, events: list[dict]) -> dict:
    """End-of-call decision summary from the audit trail. Deterministic; no model call."""
    from shipgate import audit_sink

    digest = str(getattr(gate, "announced_sha256", "") or "")
    outcome, deciding = _outcome(gate, events)
    verdicts = [e for e in events if e.get("kind") == "reviewer.verdict"]
    last_verdict = (verdicts[-1].get("payload") or {}) if verdicts else {}
    go = _last(events, _accepted_go)
    record = _last(events, lambda e: e.get("kind") == "review.record")
    principal = ""
    for source in (go and go.get("payload"), record and record.get("payload"), last_verdict):
        principal = str((source or {}).get("speaker") or (source or {}).get("approver_principal") or "").strip()
        if principal:
            break
    label = str(last_verdict.get("label") or "")
    gemini = label.strip() == "gemini-reviewer"
    followups: list[str] = []
    for event in verdicts:
        body = event.get("payload") or {}
        question = _clip(body.get("question"), 240)
        if body.get("verdict") != "pass" and question and question not in followups:
            followups.append(question)
    reason = _clip(last_verdict.get("transcript"), REASON_CAP)
    service = str(getattr(gate, "repo", "") or getattr(gate, "package", "") or getattr(gate, "kind", "") or "this release")
    change = str(((record or {}).get("payload") or {}).get("what_changed") or getattr(gate, "package", "") or getattr(gate, "kind", "") or "")
    short = build_short(digest)
    at = str((deciding or {}).get("ts") or "")
    who = principal or "approver"
    sink = audit_sink.event_status(deciding) if deciding else {"insertId": None}
    verified = audit_sink.verify_gate(gate.id)
    reviewer_word = "Gemini" if gemini else "Not Gemini"
    escalated_to = _escalated_to(last_verdict) if last_verdict.get("verdict") == "escalate" else ""

    if outcome == "bound":
        line = f"Approved by {who} at {_hhmm(at)}: {service}"
        line += f"; {_reason_short(reason)}" + ("" if _reason_short(reason).endswith("…") else ".") if reason else "."
        line += f" Reviewer passed ({reviewer_word}). Bound to {short}."
    elif outcome == "escalated":
        line = f"Escalated to {escalated_to} at {_hhmm(at)}: {service}. The reviewer did not pass the reason ({reviewer_word}). Nothing ships."
    elif outcome == "open":
        line = f"In progress: {service}. Nothing ships until a go is bound."
    else:
        install = getattr(gate, "kind", "") in ("preinstall", "install")
        tail = {"rejected": "Nothing shipped.", "rolled_back": "Back on the last good build.", "blocked": "Nothing installs." if install else "Nothing ships.", "held": "Nothing ships."}[outcome]
        line = f"{OUTCOME_WORD[outcome]} at {_hhmm(at)}: {service}. {tail}"
        if outcome == "rejected":
            refusal = _sentence(((deciding or {}).get("payload") or {}).get("reason"))
            line = f"Refused at {_hhmm(at)}: {service}. {refusal + '. ' if refusal else ''}{tail}"

    return {
        "gate_id": gate.id,
        "outcome": outcome,
        "outcome_word": OUTCOME_WORD[outcome],
        "ended": outcome != "open",
        "status": str(getattr(gate, "status", "") or ""),
        "at": at,
        "line": line,
        "approver": {"name": who, "known": bool(principal)},
        "what": {"service": service, "change": change, "build": short, "build_sha256": digest},
        "reason": reason,
        "reviewer": {
            "verdict": str(last_verdict.get("verdict") or ""),
            "label": label,
            "gemini": gemini,
            "word": reviewer_word if verdicts else "",
            "followups": followups,
            "escalated_to": escalated_to,
        },
        "links": {
            "audit_event": str((deciding or {}).get("hash") or ""),
            "cloud_logging_insert_id": sink.get("insertId"),
            "cloud_logging_log": audit_sink.log_name(),
        },
        "chain_verified": bool(verified.get("ok")),
        "transcript": transcript(events, digest),
        "source": "audit events only. No model call.",
    }
