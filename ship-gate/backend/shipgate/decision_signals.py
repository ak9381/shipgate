"""Decision signals: measured speech facts about one voice decision, shown to the team.

What this is: response time, speech rate, pauses, hedge and certainty words, interruptions,
follow-ups, the reviewer path, the decision, the digest it bound to and the time of day. In Live
mode only, loudness and pitch variation computed here from the 16 kHz PCM (aggregates only; the
audio itself is never kept).

What this is not: identity (voice is not identity; the approver id is the declared speaker field
or "approver") and not emotion (no emotion labels; emotion recognition at work is restricted in
some places, for example the EU AI Act bans it in workplaces). There is no model in here.

The only effect on the gate: a low certainty band on a reason the reviewer passed asks exactly one
more question before a go counts. Signals never approve and never loosen. Any error fails closed
to that one question.
"""

from __future__ import annotations

import logging
import math
import re
import sys
import threading
import time
from array import array
from datetime import datetime, timezone
from operator import mul
from statistics import median

log = logging.getLogger("shipgate.signals")

NOTE = "Measured speech facts. Not identity, not emotion. Signals can only add a question; they never approve."
QUESTION = "You sounded unsure. Say which risk you accept."
RULE = (
    "Certainty band, a fixed rule. Unsure points: 1 per hedge phrase, plus 1 if the longest pause in the reason "
    "was 2.0 s or more, plus 1 per earlier follow-up in this session. Sure points: 1 per certainty phrase. "
    "Net = unsure minus sure. Low if net is 2 or more, medium if 1, high if 0 or less. No model. "
    "Low asks one more question before a go counts; it never approves."
)
LONG_PAUSE_S = 2.0
PAUSE_GAP_MS = 700  # transcript timing: a gap this long between new words counts as a pause

HEDGES = (
    "not sure", "not certain", "i think", "i guess", "i believe", "maybe", "perhaps", "probably", "possibly",
    "might", "kind of", "sort of", "hopefully",
    "pata nahi", "lagta hai", "shayad", "ho sakta hai",
    "पता नहीं", "लगता है", "शायद",
)
CERTAINTY = (
    "definitely", "certainly", "confirmed", "absolutely", "sure", "100 percent",
    "pakka", "bilkul", "zaroor",
    "पक्का", "बिल्कुल", "ज़रूर", "जरूर",
)
NOT_CERTAINTY = ("make sure", "making sure", "to ensure")

_LOCK = threading.Lock()
_UTTER: dict[str, list[dict]] = {}
_MAX_SESSIONS = 500
_MAX_PER_SESSION = 50

# Voice meter constants (16 kHz PCM16 mono, the Live relay's input format).
RATE = 16000
FRAME = 480  # 30 ms
FRAME_BYTES = FRAME * 2
FRAME_MS = 30
VOICED_RMS = 0.01  # fraction of full scale, about -40 dBFS
PITCH_EVERY = 3  # pitch on every 3rd voiced frame, to keep the relay cheap
MIN_PAUSE_MS = 250
MAX_PAUSE_MS = 3000


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _epoch(ts: str | None) -> float | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(str(ts)).timestamp()
    except ValueError:
        return None


def _r(value: float | None, digits: int = 2) -> float | None:
    return None if value is None else round(float(value), digits)


# Wording


def _norm(text: str) -> str:
    cleaned = re.sub(r"[^\w\s'ऀ-ॿ]", " ", str(text or "").lower())
    return " " + " ".join(cleaned.split()) + " "


def _find(padded: str, phrases: tuple[str, ...]) -> list[tuple[int, int, str]]:
    hits: list[tuple[int, int, str]] = []
    for phrase in sorted(phrases, key=len, reverse=True):
        needle = " " + phrase + " "
        start = padded.find(needle)
        while start != -1:
            end = start + len(needle)
            if not any(start < h_end - 1 and h_start < end - 1 for h_start, h_end, _ in hits):
                hits.append((start, end, phrase))
            start = padded.find(needle, start + 1)
    return sorted(hits)


def _mask(padded: str, hits: list[tuple[int, int, str]]) -> str:
    chars = list(padded)
    for start, end, _ in hits:
        for index in range(start + 1, end - 1):
            chars[index] = "#"
    return "".join(chars)


def wording(text: str) -> dict:
    """Hedge and certainty phrases, verbatim, in the order spoken. 'sure' inside 'not sure' is a hedge."""
    padded = _norm(text)
    hedges = _find(padded, HEDGES)
    rest = _mask(padded, hedges + _find(padded, NOT_CERTAINTY))
    certainty = _find(rest, CERTAINTY)
    return {"hedges": [phrase for *_, phrase in hedges], "certainty": [phrase for *_, phrase in certainty]}


def certainty_band(*, hedges: int, certainty: int, longest_pause_s: float | None, prior_followups: int) -> dict:
    long_pause = 1 if (longest_pause_s is not None and longest_pause_s >= LONG_PAUSE_S) else 0
    unsure = int(hedges) + long_pause + int(prior_followups)
    sure = int(certainty)
    net = unsure - sure
    band = "low" if net >= 2 else "medium" if net == 1 else "high"
    return {
        "band": band,
        "unsure_points": unsure,
        "sure_points": sure,
        "net": net,
        "inputs": {
            "hedges": int(hedges),
            "certainty_words": sure,
            "longest_pause_s": longest_pause_s,
            "prior_followups": int(prior_followups),
        },
        "rule": RULE,
    }


# Timing


def _num(value, low: float = 0.0, high: float = 600_000.0) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if math.isnan(value) or value < low or value > high:
        return None
    return float(value)


def clean_timing(timing) -> dict | None:
    """Keep only plain numbers from a client. Pauses and voice aggregates are never taken from a client."""
    if not isinstance(timing, dict):
        return None
    marks = []
    raw = timing.get("marks")
    if isinstance(raw, list):
        for item in raw[:400]:
            if isinstance(item, (list, tuple)) and len(item) == 2:
                at, words = _num(item[0]), _num(item[1], 0, 10_000)
                if at is not None and words is not None:
                    marks.append([at, int(words)])
    return {
        "source": str(timing.get("source") or "client")[:40],
        "response_ms": _num(timing.get("response_ms")),
        "speech_ms": _num(timing.get("speech_ms")),
        "marks": marks,
    }


def _mark_pauses(marks: list) -> dict:
    count, longest, last_at, last_words = 0, None, None, None
    for at, words in sorted(marks, key=lambda item: item[0]):
        if last_words is None:
            last_at, last_words = at, words
            continue
        if words > last_words:
            gap = at - last_at
            if gap >= PAUSE_GAP_MS:
                count += 1
                longest = gap if longest is None else max(longest, gap)
            last_at, last_words = at, words
    return {"count": count, "longest_s": _r(longest / 1000.0) if longest is not None else None, "source": "transcript timing gaps"}


def _phone_source(source: str) -> str:
    return "phone: prompt end to first recognised words" if source.startswith("browser") else f"{source}: prompt end to first words"


def measure_utterance(text: str, timing, meter: dict | None = None) -> dict:
    """Facts for one utterance. Any field we could not measure is None with source 'none'."""
    clean = clean_timing(timing)
    words = len(str(text or "").split())
    speech_ms = clean["speech_ms"] if clean else None
    response_ms = clean["response_ms"] if clean else None
    response_source = _phone_source(clean["source"]) if clean and response_ms is not None else ""
    pauses = {"count": None, "longest_s": None, "source": "none"}
    if clean and len(clean["marks"]) >= 2:
        pauses = _mark_pauses(clean["marks"])
    voice = None
    if isinstance(meter, dict):
        meter_timing = meter.get("timing") or {}
        if meter_timing.get("pauses"):
            pauses = dict(meter_timing["pauses"])
        if speech_ms is None:
            speech_ms = meter_timing.get("speech_ms")
        if response_ms is None and meter_timing.get("response_ms") is not None:
            response_ms = meter_timing["response_ms"]
            response_source = "Live: model turn end to first voiced frame (audio frame clock; playback lag not removed)"
        summary = meter.get("summary")
        if isinstance(summary, dict) and summary.get("voiced_frames"):
            voice = dict(summary)
    rate = _r(words / (speech_ms / 1000.0)) if speech_ms and speech_ms >= 300 and words else None
    return {
        "words": words,
        "speech_s": _r(speech_ms / 1000.0) if speech_ms else None,
        "rate_wps": rate,
        "response_s": _r(response_ms / 1000.0) if response_ms is not None else None,
        "response_source": response_source or "none",
        "pauses": pauses,
        "voice": voice,
    }


# Per-session utterance notes (in memory; text and numbers only)


def note_utterance(session_id: str, text: str, timing=None, channel: str = "http", meter: dict | None = None) -> dict:
    record = {
        "at": time.time(),
        "text": str(text or "").strip(),
        "channel": channel,
        "timing": clean_timing(timing),
        "meter": meter if isinstance(meter, dict) else None,
        "reason": False,
    }
    with _LOCK:
        if session_id not in _UTTER and len(_UTTER) >= _MAX_SESSIONS:
            _UTTER.pop(next(iter(_UTTER)))
        rows = _UTTER.setdefault(session_id, [])
        rows.append(record)
        del rows[:-_MAX_PER_SESSION]
    return record


def note_live_reason(session_id: str, text: str, voice_meter: "VoiceMeter") -> dict:
    """Called by the Live relay just before submit_reason. Stores the meter's aggregates, never audio."""
    return note_utterance(session_id, text, None, channel="gemini-live", meter={"timing": voice_meter.timing(), "summary": voice_meter.summary()})


def mark_reason(session_id: str, text: str) -> dict:
    wanted = str(text or "").strip()
    now = time.time()
    with _LOCK:
        for record in reversed(_UTTER.get(session_id, [])):
            if not record["reason"] and record["text"] == wanted and now - record["at"] < 120:
                record["reason"] = True
                return record
    record = note_utterance(session_id, wanted, None, channel="unknown")
    record["reason"] = True
    return record


def utterances(session_id: str) -> list[dict]:
    with _LOCK:
        return list(_UTTER.get(session_id, []))


def reset() -> None:
    with _LOCK:
        _UTTER.clear()


# Policy hook: only tightens


def reason_certainty(text: str, record: dict | None, prior_followups: int) -> dict:
    words = wording(text)
    measured = measure_utterance(text, (record or {}).get("timing"), (record or {}).get("meter"))
    band = certainty_band(
        hedges=len(words["hedges"]),
        certainty=len(words["certainty"]),
        longest_pause_s=measured["pauses"]["longest_s"],
        prior_followups=prior_followups,
    )
    band["hedges"] = words["hedges"]
    band["certainty"] = words["certainty"]
    return band


def _asked(gate_id: str, session_id: str) -> bool:
    from shipgate.store import store

    return any(
        event["kind"] == "signals.question" and (event.get("payload") or {}).get("session_id") == session_id
        for event in store.events_for(gate_id)
    )


def apply_reason_signals(gate, session, text: str, result: dict) -> dict:
    """Attach the certainty band to a reviewer result. A low band on a pass asks one more question, once.

    Output verdict is either the input verdict or ask_follow_up. It is never pass unless the input was pass.
    """
    from shipgate.store import store

    if not isinstance(result, dict):
        return result
    out = dict(result)
    try:
        # One shared budget: an earlier voice check question counts as this one.
        asked = _asked(gate.id, session.id) or bool((session.review or {}).get("voice_check_asks"))
        # followups_before is the count before this answer; for a split answer it is the count before its first part.
        before = result.get("followups_before", (session.review or {}).get("followups"))
        prior = int(before or 0) + (1 if asked else 0)
        record = mark_reason(session.id, text)
        cert = reason_certainty(text, record, prior)
        record["certainty"] = {key: cert[key] for key in ("band", "unsure_points", "sure_points", "inputs")}
    except Exception as exc:  # noqa: BLE001 - fail closed: one more question
        log.warning("decision signals failed: %s", type(exc).__name__)
        asked = False
        try:
            asked = _asked(gate.id, session.id)
        except Exception:  # noqa: BLE001 - already failing closed to one more question
            pass
        cert = {"band": "unknown", "rule": RULE, "error": "signals failed; fail closed to one more question", "hedges": [], "certainty": []}
    out["certainty"] = {"band": cert["band"], "rule": RULE, "inputs": cert.get("inputs"), "hedges": cert.get("hedges", []), "certainty": cert.get("certainty", [])}
    if result.get("verdict") != "pass" or asked:
        return out
    if cert["band"] in {"low", "unknown"}:
        out["verdict"] = "ask_follow_up"
        out["question"] = QUESTION
        out["reasons"] = [f"certainty band {cert['band']} (decision signals rule)"]
        out["signals_question"] = True
        store.append_event(
            gate.id,
            "signals.question",
            {
                "session_id": session.id,
                "band": cert["band"],
                "rule": RULE,
                "inputs": cert.get("inputs"),
                "hedges": cert.get("hedges", []),
                "question": QUESTION,
                "effect": "one more question before a go counts",
                **({"error": cert["error"]} if cert.get("error") else {}),
            },
            _now(),
        )
    return out


# Per-decision signals


GO_INTENTS = {"go", "allow_once", "allow_install", "load_it", "widen"}
HOLD_INTENTS = {"hold", "block_install"}


def _decision(events: list[dict]) -> tuple[str, str, str]:
    """(decision, at, digest) from the gate's audit events. The last decision event wins."""
    decision, at, digest = "pending", "", ""
    for event in events:
        kind, body = event["kind"], event.get("payload") or {}
        if kind == "voice.decision" and body.get("accepted") is True:
            intent = str(body.get("intent") or "")
            if intent in GO_INTENTS:
                decision, at, digest = "go", event["ts"], str(body.get("artefact_sha256") or "")[:12]
            elif intent in HOLD_INTENTS:
                decision, at, digest = "hold", event["ts"], ""
        elif kind == "voice.silence" and body.get("effect") in {"held", "rolled_back"}:
            decision, at, digest = "hold", event["ts"], ""
        elif kind == "voice.barge_in" and body.get("cancelled"):
            decision, at, digest = "hold", event["ts"], ""
        elif kind == "reviewer.verdict" and body.get("verdict") == "escalate":
            decision, at, digest = "hold", event["ts"], ""
        elif kind == "console.stop":
            decision, at, digest = "stop", event["ts"], ""
    return decision, at, digest


def _approver(gate, events: list[dict]) -> tuple[str, str]:
    name = ""
    for event in events:
        if event["kind"] in {"reviewer.verdict", "voice.decision"}:
            speaker = str((event.get("payload") or {}).get("speaker") or "").strip()
            if speaker:
                name = speaker
    if not name:
        name = str((getattr(gate, "review_record", None) or {}).get("approver_principal") or "").strip()
    name = name.lstrip("@").lower()
    if name:
        return name, "declared speaker field"
    return "approver", "default: no declared approver"


def _stat(values: list[float]) -> dict:
    clean = [value for value in values if value is not None]
    return {"median": _r(median(clean)) if clean else None, "n": len(clean)}


def gate_signals(gate) -> dict:
    from shipgate.store import store

    events = store.events_for(gate.id)
    sid = gate.session_id or ""
    records = utterances(sid) if sid else []
    measured = [(record, measure_utterance(record["text"], record["timing"], record.get("meter"))) for record in records]
    reasons = [(record, facts) for record, facts in measured if record["reason"]]
    decision, decision_at, digest = _decision(events)
    approver, approver_source = _approver(gate, events)

    # Response time: the first answer in the session.
    response = {"first_words_s": None, "source": "not measured", "n": 0}
    first = next((facts for _, facts in measured if facts["response_s"] is not None), None)
    if first is not None:
        response = {"first_words_s": first["response_s"], "source": first["response_source"], "n": 1}
    else:
        spoken = next((event for event in events if event["kind"] == "voice.prompt_spoken"), None)
        answer = next(
            (event for event in events if spoken and event["kind"] in {"reviewer.verdict", "voice.decision"} and event["ts"] >= spoken["ts"]),
            None,
        )
        start, end = _epoch(spoken["ts"]) if spoken else None, _epoch(answer["ts"]) if answer else None
        if start is not None and end is not None and end >= start:
            response = {"first_words_s": _r(end - start), "source": "server: prompt spoken to answer received (includes speaking time)", "n": 1}

    # Reviewer question to the next answer.
    verdicts = [event for event in events if event["kind"] == "reviewer.verdict"]
    answers = []
    for event in verdicts:
        if (event.get("payload") or {}).get("verdict") == "pass":
            continue
        asked_at = _epoch(event["ts"])
        after = next(((record, facts) for record, facts in reasons if asked_at is not None and record["at"] > asked_at + 0.001), None)
        if after is None:
            continue
        record, facts = after
        if facts["response_s"] is not None:
            answers.append({"s": facts["response_s"], "source": facts["response_source"]})
        else:
            gap = record["at"] - asked_at
            answers.append({"s": _r(gap), "source": "server: question sent to answer received (includes speaking time)"})

    rates = [facts["rate_wps"] for _, facts in measured if facts["rate_wps"] is not None]
    rate_sources = sorted({(record["timing"] or {}).get("source") or record["channel"] for record, facts in measured if facts["rate_wps"] is not None})
    paused = [facts["pauses"] for _, facts in reasons if facts["pauses"]["count"] is not None]
    hedges = [phrase for record, _ in reasons for phrase in wording(record["text"])["hedges"]]
    certain = [phrase for record, _ in reasons for phrase in wording(record["text"])["certainty"]]
    voices = [facts["voice"] for _, facts in reasons if facts["voice"]]

    path = []
    for event in verdicts:
        body = event.get("payload") or {}
        reasons_text = " ".join(str(item) for item in (body.get("reasons") or []))
        path.append("signals_question" if "decision signals rule" in reasons_text else str(body.get("verdict") or ""))
    followups = sum(1 for item in path if item != "pass")

    last_reason = reasons[-1][0] if reasons else None
    if last_reason is not None and last_reason.get("certainty"):
        band = dict(last_reason["certainty"])
    elif last_reason is not None:
        band = reason_certainty(last_reason["text"], last_reason, 0)
        band = {key: band[key] for key in ("band", "unsure_points", "sure_points", "inputs")}
    else:
        band = {"band": "unknown", "inputs": None}
    band["rule"] = RULE
    band["n"] = len(reasons)

    count = lambda kind: sum(1 for event in events if event["kind"] == kind)  # noqa: E731
    at = _epoch(decision_at)
    return {
        "gate_id": gate.id,
        "session_id": sid,
        "service": gate.repo,
        "change": gate.package or gate.kind,
        "approver": approver,
        "approver_source": approver_source,
        "decision": decision,
        "decision_at": decision_at,
        "hour_utc": datetime.fromtimestamp(at, timezone.utc).hour if at is not None else None,
        "digest_bound": digest,
        "response": response,
        "question_to_answer": {
            "values_s": [item["s"] for item in answers],
            "median_s": _stat([item["s"] for item in answers])["median"],
            "n": len(answers),
            "source": answers[0]["source"] if answers else "not measured",
        },
        "speech_rate": {
            "wps_mean": _r(sum(rates) / len(rates)) if rates else None,
            "per_utterance": rates,
            "n": len(rates),
            "source": ", ".join(rate_sources) if rates else "not measured",
        },
        "pauses": {
            "count": sum(item["count"] for item in paused) if paused else None,
            "longest_s": max((item["longest_s"] for item in paused if item["longest_s"] is not None), default=None) if paused else None,
            "n": len(paused),
            "source": paused[-1]["source"] if paused else "not measured",
        },
        "wording": {"hedges": hedges, "certainty": certain, "n": len(reasons), "words": sum(facts["words"] for _, facts in reasons)},
        "voice": voices[-1] if voices else None,
        "voice_note": "voice variation, not emotion" if voices else "no Live audio in this session",
        "interruptions": {
            "barge_in": count("voice.barge_in"),
            "tap_interrupt": count("voice.tap_interrupt"),
            "live_interrupted": count("live.interrupted"),
            "source": "audit events",
        },
        "followups": followups,
        "signals_question": count("signals.question") > 0,
        "reviewer_path": path,
        "certainty": band,
        "model": "none: fixed rule only",
        "note": NOTE,
    }


def safe_gate_signals(gate) -> dict | None:
    if not getattr(gate, "session_id", None):
        return None
    try:
        return gate_signals(gate)
    except Exception as exc:  # noqa: BLE001 - signals never break the gate view
        log.warning("decision signals view failed: %s", type(exc).__name__)
        return None


def _key(signals: dict) -> tuple:
    return (
        signals.get("decision"),
        signals.get("decision_at"),
        (signals.get("certainty") or {}).get("band"),
        signals.get("followups"),
        (signals.get("wording") or {}).get("n"),
    )


def record_if_changed(gate) -> None:
    """Append one signals.decision audit event when a session's decision (or its signals) change."""
    from shipgate.store import store

    try:
        signals = safe_gate_signals(gate)
        if not signals or signals["decision"] == "pending":
            return
        last = None
        for event in store.events_for(gate.id):
            if event["kind"] == "signals.decision" and (event.get("payload") or {}).get("session_id") == signals["session_id"]:
                last = event["payload"]
        if last is not None and _key(last) == _key(signals):
            return
        store.append_event(gate.id, "signals.decision", signals, _now())
    except Exception as exc:  # noqa: BLE001 - the record is extra; never block the gate
        log.warning("decision signals record failed: %s", type(exc).__name__)


def list_decisions() -> list[dict]:
    from shipgate.store import store

    latest: dict[tuple, dict] = {}
    with store._lock:
        events = list(store.events)
    for event in events:
        if event["kind"] != "signals.decision":
            continue
        body = dict(event.get("payload") or {})
        body["recorded_at"] = event["ts"]
        latest[(event["gate_id"], body.get("session_id"))] = body
    return sorted(latest.values(), key=lambda item: item.get("recorded_at") or "", reverse=True)


TIME_BUCKETS = (("00-06", 0, 6), ("06-12", 6, 12), ("12-18", 12, 18), ("18-24", 18, 24))


def approver_summary(approver_id: str, decisions: list[dict] | None = None) -> dict:
    rows = [row for row in (decisions if decisions is not None else list_decisions()) if row.get("approver") == approver_id]
    rows = sorted(rows, key=lambda item: item.get("recorded_at") or "")
    n = len(rows)
    response = [(row.get("response") or {}).get("first_words_s") for row in rows]
    followed = sum(1 for row in rows if int(row.get("followups") or 0) > 0 or row.get("signals_question"))
    hedged = sum(1 for row in rows if (row.get("wording") or {}).get("hedges"))
    bands = {"low": 0, "medium": 0, "high": 0, "unknown": 0}
    for row in rows:
        band = (row.get("certainty") or {}).get("band") or "unknown"
        bands[band if band in bands else "unknown"] += 1
    hours = {name: 0 for name, *_ in TIME_BUCKETS}
    for row in rows:
        hour = row.get("hour_utc")
        for name, low, high in TIME_BUCKETS:
            if isinstance(hour, int) and low <= hour < high:
                hours[name] += 1
    outcomes = {"go": 0, "hold": 0, "stop": 0}
    for row in rows:
        if row.get("decision") in outcomes:
            outcomes[row["decision"]] += 1
    return {
        "approver": approver_id,
        "decisions": {"n": n},
        "outcomes": outcomes,
        "response_s": {**_stat(response), "source": "per decision, first answer"},
        "followup_rate": {"value": _r(followed / n) if n else None, "n": n},
        "hedge_rate": {"value": _r(hedged / n) if n else None, "n": n, "meaning": "share of decisions with at least one hedge phrase"},
        "certainty": bands,
        "time_of_day_utc": hours,
        "series": [
            {
                "gate_id": row.get("gate_id"),
                "at": row.get("decision_at"),
                "response_s": (row.get("response") or {}).get("first_words_s"),
                "band": (row.get("certainty") or {}).get("band"),
                "decision": row.get("decision"),
            }
            for row in rows
        ],
        "note": NOTE,
    }


def listing() -> dict:
    decisions = list_decisions()
    approvers = sorted({row.get("approver") or "approver" for row in decisions})
    return {
        "decisions": decisions,
        "n": len(decisions),
        "approvers": [approver_summary(name, decisions) for name in approvers],
        "rule": RULE,
        "model": "none: fixed rule only",
        "note": NOTE,
    }


# Voice meter: Live PCM in, aggregates out. Pure Python; numpy is not a dependency.


def _welford(state: list, value: float) -> None:
    state[0] += 1
    delta = value - state[1]
    state[1] += delta / state[0]
    state[2] += delta * (value - state[1])


def _moments(state: list) -> tuple[float | None, float | None]:
    if state[0] == 0:
        return None, None
    return state[1], state[2] / state[0]


def estimate_pitch(samples) -> float | None:
    """Autocorrelation pitch on one 30 ms frame, downsampled to 8 kHz. 60 to 400 Hz. None if not periodic."""
    pairs = [(a + b) * 0.5 for a, b in zip(samples[0::2], samples[1::2])]
    n = len(pairs)
    if n < 160:
        return None
    mean = sum(pairs) / n
    x = [value - mean for value in pairs]
    r0 = sum(map(mul, x, x))
    if r0 <= 0:
        return None
    low, high = 20, min(133, n - 2)  # 8000/400 .. 8000/60
    corr = {lag: sum(map(mul, x[: n - lag], x[lag:])) for lag in range(low - 1, high + 2)}
    best = max(range(low, high + 1), key=lambda lag: corr[lag])
    normal = corr[best] / (r0 * (n - best) / n)
    if normal < 0.5:
        return None
    left, mid, right = corr[best - 1], corr[best], corr[best + 1]
    denom = left - 2 * mid + right
    shift = 0.5 * (left - right) / denom if denom else 0.0
    if abs(shift) > 1:
        shift = 0.0
    return 8000.0 / (best + shift)


class VoiceMeter:
    """Loudness, pitch and pause aggregates from 16 kHz PCM16 mono. Keeps no audio beyond one partial frame."""

    def __init__(self) -> None:
        self._carry = b""
        self.frames = 0
        self.voiced = 0
        self._loud = [0, 0.0, 0.0]
        self._pitch = [0, 0.0, 0.0]
        self._first_voiced: int | None = None
        self._last_voiced: int | None = None
        self._gap = 0
        self.pauses = 0
        self._longest_pause = 0
        self._prompt_end: int | None = None
        self._response: int | None = None

    def feed(self, pcm: bytes) -> None:
        data = self._carry + bytes(pcm or b"")
        whole = len(data) - len(data) % FRAME_BYTES
        self._carry = data[whole:]
        for offset in range(0, whole, FRAME_BYTES):
            self._frame(data[offset : offset + FRAME_BYTES])

    def mark_prompt_end(self) -> None:
        self._prompt_end = self.frames
        self._response = None

    def _frame(self, chunk: bytes) -> None:
        samples = array("h")
        samples.frombytes(chunk)
        if sys.byteorder == "big":
            samples.byteswap()
        index = self.frames
        self.frames += 1
        rms = math.sqrt(sum(map(mul, samples, samples)) / len(samples)) / 32768.0
        if rms < VOICED_RMS:
            if self._last_voiced is not None:
                self._gap += 1
            return
        if self._last_voiced is not None and self._gap:
            gap_ms = self._gap * FRAME_MS
            if MIN_PAUSE_MS <= gap_ms <= MAX_PAUSE_MS:
                self.pauses += 1
                self._longest_pause = max(self._longest_pause, gap_ms)
        self._gap = 0
        if self._first_voiced is None:
            self._first_voiced = index
        self._last_voiced = index
        if self._prompt_end is not None and self._response is None and index >= self._prompt_end:
            self._response = index - self._prompt_end
        self.voiced += 1
        _welford(self._loud, 20.0 * math.log10(rms))
        if (self.voiced - 1) % PITCH_EVERY == 0:
            pitch = estimate_pitch(samples)
            if pitch is not None:
                _welford(self._pitch, pitch)

    def timing(self) -> dict:
        span = None
        if self._first_voiced is not None and self._last_voiced is not None:
            span = (self._last_voiced - self._first_voiced + 1) * FRAME_MS
        return {
            "source": "Live PCM energy",
            "speech_ms": span,
            "response_ms": self._response * FRAME_MS if self._response is not None else None,
            "pauses": {
                "count": self.pauses,
                "longest_s": _r(self._longest_pause / 1000.0) if self.pauses else None,
                "source": "Live PCM energy",
            },
        }

    def summary(self) -> dict:
        loud_mean, loud_var = _moments(self._loud)
        pitch_mean, pitch_var = _moments(self._pitch)
        return {
            "label": "voice variation, not emotion",
            "source": "Live PCM 16 kHz, server side",
            "frames": self.frames,
            "voiced_frames": self.voiced,
            "loudness_dbfs_mean": _r(loud_mean),
            "loudness_dbfs_var": _r(loud_var, 3),
            "pitch_hz_mean": _r(pitch_mean, 1),
            "pitch_hz_var": _r(pitch_var, 2),
            "pitch_n": self._pitch[0],
            "method": "30 ms frames; voiced if RMS >= 1% of full scale; pitch by autocorrelation at 8 kHz on every 3rd voiced frame",
        }
