"""Voice check: how a spoken answer was delivered, measured on the phone, judged here by a fixed rule.

The phone sends numbers only (no audio): speech span, pauses, median pitch, mean loudness, the pitch slope
over the last 600 ms of voiced audio, and a short series of [ms, dBFS, Hz] points for the card. This module
cleans those numbers, adds pace and hedge words from the transcript, and names the answer's certainty.

Certainty rule (first match wins, no model):
  Hedging       2 or more hedge words (from the transcript, so it holds without delivery data)
  Not measured  delivery missing or invalid (never Confident by default)
  Unsure        1 hedge word AND (rising inflection OR more than 1.5 s of pauses)
  Rushed        pace above 210 words a minute AND the answer is shorter than 6 s
  Confident     anything else
Inflection: end slope above +3 semitones a second is Rising, below -3 is Falling, else Steady.

Tone (shown only, never used for a decision), estimated from prosody alone, first match wins:
  Rushed    pace above 210 words a minute
  Hesitant  more than 1.5 s of pauses, or pace below 110 words a minute
  Tense     pitch spread above 5 semitones and loudness above -20 dBFS
  Confident end not rising, loudness at least -35 dBFS and pitch spread at least 1.5 semitones
  Calm      anything else

Effect on the gate (tighten only): see tighten(). Certainty can turn a reviewer pass into one more
question; it never turns a follow-up, a fail or an escalation into a pass.
"""

from __future__ import annotations

import math
from statistics import pstdev

from shipgate.decision_signals import _find, _norm

HEDGES = ("i think", "maybe", "probably", "i guess", "not sure", "kind of", "sort of", "i believe", "hopefully", "should be", "um", "uh")
LABELS = ("Confident", "Unsure", "Hedging", "Rushed", "Not measured")
TONES = ("Calm", "Confident", "Hesitant", "Tense", "Rushed")
TONE_NOTE = "estimated from pitch, loudness and pace"
QUESTION = "You sounded unsure. What exactly did you check?"
RULE = (
    "Voice check, a fixed rule. Hedging: 2 or more hedge words. Unsure: 1 hedge word and a rising end or more than "
    "1.5 s of pauses. Rushed: over 210 words a minute in under 6 s. Else Confident. Missing data: not measured. "
    "Unsure or Hedging on a first passing answer asks one more question; Hedging on a later one asks once more, "
    "at most two in all. It never approves."
)

MAX_SPEECH_MS = 120_000
MAX_POINTS = 300
MIN_SPEECH_MS = 500
RISING_ST_S = 3.0
LONG_PAUSES_MS = 1500
FAST_WPM = 210
SHORT_MS = 6000


def _num(value, low: float, high: float) -> float | None:
    """A finite number clamped to [low, high], or None for anything else (bools, strings, NaN, inf)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return min(high, max(low, float(value)))


def clean_delivery(raw) -> dict | None:
    """Plain numbers from the phone, clamped. None when a required field is missing or the answer is too short."""
    if not isinstance(raw, dict):
        return None
    speech = _num(raw.get("speech_ms"), 0, MAX_SPEECH_MS)
    loud = _num(raw.get("mean_dbfs"), -100, 0)
    if speech is None or loud is None or speech < MIN_SPEECH_MS:
        return None
    pause = _num(raw.get("pause_ms"), 0, speech)
    points = []
    series = raw.get("series")
    for item in series[: MAX_POINTS * 4] if isinstance(series, list) else []:
        if not isinstance(item, (list, tuple)) or len(item) != 3:
            continue
        t, db = _num(item[0], 0, MAX_SPEECH_MS), _num(item[1], -100, 0)
        hz = None if item[2] is None else _num(item[2], 70, 400)
        if t is None or db is None or (item[2] is not None and hz is None):
            continue
        points.append([round(t), round(db, 1), None if hz is None else round(hz)])
    if len(points) > MAX_POINTS:
        step = math.ceil(len(points) / MAX_POINTS)
        points = points[::step]
    pitch = _num(raw.get("median_pitch_hz"), 70, 400)
    slope = _num(raw.get("end_slope_st_s"), -50, 50)
    return {
        "speech_ms": round(speech),
        "pause_ms": round(pause or 0),
        "median_pitch_hz": None if pitch is None else round(pitch),
        "mean_dbfs": round(loud, 1),
        "end_slope_st_s": None if slope is None else round(slope, 2),
        "series": points,
    }


def _say_word(phrase: str) -> str:
    return " ".join("I" if word == "i" else word for word in phrase.split())


def _quoted(hedges: list[str]) -> str:
    shown = [f"'{_say_word(h)}'" for h in hedges[:2]]
    more = f" and {len(hedges) - 2} more" if len(hedges) > 2 else ""
    return (" and ".join(shown) if not more else ", ".join(shown)) + more


def _inflection(slope: float | None) -> str | None:
    if slope is None:
        return None
    return "Rising" if slope > RISING_ST_S else "Falling" if slope < -RISING_ST_S else "Steady"


def _spread_st(series: list) -> float | None:
    pitched = [p[2] for p in series if p[2]]
    if len(pitched) < 3:
        return None
    return round(pstdev(12 * math.log2(hz / 100.0) for hz in pitched), 2)


def _tone(pace: float, pause_ms: int, loud: float, spread: float | None, inflection: str | None) -> str:
    if pace > FAST_WPM:
        return "Rushed"
    if pause_ms > LONG_PAUSES_MS or pace < 110:
        return "Hesitant"
    if spread is not None and spread > 5 and loud > -20:
        return "Tense"
    if inflection != "Rising" and loud >= -35 and spread is not None and spread >= 1.5:
        return "Confident"
    return "Calm"


def assess(text: str, raw_delivery) -> dict:
    """Certainty label, a plain why line, tone, the five stats and the card's curve."""
    padded = _norm(text)
    hits = _find(padded, HEDGES)
    hedges = [phrase for *_, phrase in hits]
    norm_words = max(1, len(padded.split()))
    words = len(str(text or "").split())
    clean = clean_delivery(raw_delivery)
    stats = {
        "pitch_hz": None, "loudness_dbfs": None, "pace_wpm": None, "inflection": None,
        "hedge_count": len(hedges), "hedges": hedges, "speech_s": None, "pause_s": None, "pitch_spread_st": None,
    }
    base = {"rule": RULE, "stats": stats, "series": [], "marks": [], "tone": None, "tone_note": TONE_NOTE}
    if clean is None:
        if len(hedges) >= 2:
            return {**base, "label": "Hedging", "why": f"{_quoted(hedges)} are hedge words. Delivery was not measured."}
        return {**base, "label": "Not measured", "why": "Delivery was not measured. The reviewer judged the words alone."}
    speech = clean["speech_ms"]
    pace = words / (speech / 60000.0)
    inflection = _inflection(clean["end_slope_st_s"])
    spread = _spread_st(clean["series"])
    stats.update(
        pitch_hz=clean["median_pitch_hz"], loudness_dbfs=clean["mean_dbfs"], pace_wpm=round(pace), inflection=inflection,
        speech_s=round(speech / 1000, 1), pause_s=round(clean["pause_ms"] / 1000, 1), pitch_spread_st=spread,
    )
    long_pauses = clean["pause_ms"] > LONG_PAUSES_MS
    if len(hedges) >= 2:
        label, why = "Hedging", f"{_quoted(hedges)} are hedge words."
    elif len(hedges) == 1 and (inflection == "Rising" or long_pauses):
        cause = "a rising end" if inflection == "Rising" else f"{stats['pause_s']} s of pauses"
        label, why = "Unsure", f"{_quoted(hedges)} and {cause} read as unsure."
    elif pace > FAST_WPM and speech < SHORT_MS:
        label, why = "Rushed", f"{round(pace)} words a minute in {stats['speech_s']} s reads as rushed."
    elif hedges:
        label, why = "Confident", "One hedge word, but a steady end and few pauses."
    else:
        label, why = "Confident", "No hedge words." + (" Steady at the end." if inflection in {"Steady", "Falling"} else "")
    # shortcut: hedge times are placed by word position across the speech span; the phone has no word timestamps.
    marks = [{"word": phrase, "at_ms": round(speech * padded[:start].count(" ") / norm_words)} for start, _end, phrase in hits]
    return {
        **base, "label": label, "why": why, "series": clean["series"], "marks": marks,
        "tone": _tone(pace, clean["pause_ms"], clean["mean_dbfs"], spread, inflection),
    }


def triggers(check: dict) -> list[str]:
    """The concrete facts behind an Unsure or Hedging label, for the 'why asked' strip."""
    stats = check["stats"]
    out = []
    count = stats["hedge_count"]
    if count:
        out.append(f"{count} hedge word{'s' if count != 1 else ''} ({', '.join(_say_word(h) for h in stats['hedges'][:3])})")
    if stats["inflection"] == "Rising":
        out.append("rising inflection at the end")
    if stats["pause_s"] and stats["pause_s"] * 1000 > LONG_PAUSES_MS:
        out.append(f"{stats['pause_s']} s of pauses")
    return out


def spoken_line(check: dict, question: str) -> str:
    """Fixed words built from measured facts. Hedges come from our own list, never from model text."""
    hedges = check["stats"]["hedges"]
    parts = []
    for phrase in dict.fromkeys(hedges):
        n = hedges.count(phrase)
        parts.append(f"'{_say_word(phrase)}'" + (" twice" if n == 2 else f" {n} times" if n > 2 else ""))
    said = "you said " + " and ".join(parts) if parts else "your answer"
    rose = ", and your voice rose at the end" if check["stats"]["inflection"] == "Rising" else ""
    return f"You sounded unsure: {said}{rose}. {question}"


def tighten(result: dict, check: dict, failed_before: int, asks_before: int) -> dict:
    """Turn a reviewer pass into one more question when the answer sounded unsure. Never the other way.

    First answer (no failed answer, no earlier voice check question): Unsure or Hedging asks. Later answers:
    only Hedging asks, and at most two voice check questions in all. Then the usual rules apply."""
    out = dict(result)
    label = check["label"]
    first = failed_before == 0 and asks_before == 0
    fire = result.get("verdict") == "pass" and (
        (first and label in {"Unsure", "Hedging"}) or (label == "Hedging" and asks_before < 2)
    )
    card = {**check, "outcome": "none", "triggers": triggers(check)}
    asks = asks_before
    if fire:
        asks += 1
        question = QUESTION  # fixed words only: never a model's text
        out["verdict"] = "ask_follow_up"
        out["question"] = question
        out["reasons"] = list(result.get("reasons") or []) + [f"voice check: {label} (fixed rule)"]
        card.update(outcome="asked", question=question, say=spoken_line(check, question))
    out["voice_check"] = card
    out["voice_check_asks"] = asks
    return out


def audit_view(card: dict | None) -> dict | None:
    """What the audit keeps: label, why, tone, stats, triggers and the outcome. Not the curve."""
    if not card:
        return None
    return {key: card.get(key) for key in ("label", "why", "tone", "stats", "triggers", "outcome", "question", "rule") if key in card}
