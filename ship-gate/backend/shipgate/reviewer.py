"""Reviewer step before go or allow. The default reviewer is a deterministic fake, not Gemini."""

from __future__ import annotations

import os

LABEL = "fake-reviewer. Not Gemini."
VAGUE = ("just needed", "lgtm", "whatever", "because i said")


def _tokens(gate_like: dict) -> list[str]:
    found = []
    for item in gate_like.get("findings") or []:
        rule = str(item.get("rule_id") or "").lower()
        if rule:
            found.append(rule)
    for word in str(gate_like.get("package") or "").lower().replace("-", " ").split():
        if len(word) > 3:
            found.append(word)
    return found


def gemini_review(text: str, gate_like: dict) -> dict:
    """Vertex reviewer. Reached only when SHIPGATE_REVIEWER=gemini, paid calls are on, and a project and region are set.

    Tests do not set that combination. This function does not dial unless all three are present.
    """
    project = os.environ.get("GOOGLE_CLOUD_PROJECT", "").strip() or os.environ.get("SHIPGATE_GCP_PROJECT", "").strip()
    region = os.environ.get("GOOGLE_CLOUD_LOCATION", "").strip() or os.environ.get("SHIPGATE_GCP_REGION", "").strip()
    paid = os.environ.get("SHIPGATE_ALLOW_PAID_CALLS") == "1"
    if not paid or not project or not region:
        return {
            "verdict": "ask_follow_up",
            "scores": {},
            "reasons": ["live reviewer was not called"],
            "question": "The live reviewer was not called. Paid calls are off.",
            "label": "gemini-reviewer. Not called. Not Gemini.",
            "live_gemini": False,
            "followups": 0,
        }
    return _dial_vertex_review(text, gate_like, project, region)


def _dial_vertex_review(text: str, gate_like: dict, project: str, region: str) -> dict:
    from google import genai

    client = genai.Client(vertexai=True, project=project, location=region)
    response = client.models.generate_content(
        model=os.environ.get("SHIPGATE_GEMINI_MODEL", "gemini-3.8-flash"),
        contents=(
            "Score this release reason. Reply with one word: pass, followup, or escalate.\n"
            f"Reason: {text}\nPackage: {gate_like.get('package')}\n"
        ),
    )
    word = str(getattr(response, "text", "") or "").strip().lower()
    verdict = "pass" if word.startswith("pass") else "escalate" if word.startswith("escalat") else "ask_follow_up"
    return {
        "verdict": verdict,
        "scores": {},
        "reasons": ["vertex reviewer"],
        "question": "" if verdict == "pass" else "Say the concrete change again.",
        "label": "gemini-reviewer",
        "live_gemini": False,
        "followups": 0,
    }


def review_answer(text: str, gate_like: dict) -> dict:
    if os.environ.get("SHIPGATE_REVIEWER") == "gemini":
        return gemini_review(text, gate_like)
    cleaned = " ".join(text.strip().lower().split())
    vague = len(cleaned.split()) < 8 or any(phrase in cleaned for phrase in VAGUE)
    tokens = _tokens(gate_like)
    risky = [item for item in (gate_like.get("findings") or []) if str(item.get("severity") or "").lower() in {"high", "block", "critical", "medium"}]
    consistency = 1
    if tokens and not any(token in cleaned for token in tokens):
        consistency = 0
    if "logging dashboard" in cleaned and not any("log" in token for token in tokens):
        consistency = 0
    missing = [str(item.get("rule_id") or "") for item in risky if str(item.get("rule_id") or "").lower() not in cleaned]
    completeness = 0 if missing else 1
    risk_ack = 1 if (not risky or "risk" in cleaned) else 0
    clarity = 0 if vague else 1
    scores = {
        "clarity": clarity,
        "consistency": consistency,
        "completeness": completeness,
        "risk_acknowledgement": risk_ack,
    }
    reasons = [name for name, score in scores.items() if score == 0]
    if not reasons:
        return {
            "verdict": "pass",
            "scores": scores,
            "reasons": ["the reason is specific and matches this change"],
            "question": "",
            "label": LABEL,
            "live_gemini": False,
        }
    question = {
        "clarity": "Say what you are changing and why in one concrete sentence. 'Just needed it' is not enough.",
        "consistency": "Your reason does not match this package or these findings. Say what this change does.",
        "completeness": "Address this finding: " + (missing[0] if missing else "the risky check") + ".",
        "risk_acknowledgement": "Say that you accept the risk of this change.",
    }[reasons[0]]
    return {
        "verdict": "ask_follow_up",
        "scores": scores,
        "reasons": reasons,
        "question": question,
        "label": LABEL,
        "live_gemini": False,
    }


def comment_payload(record: dict) -> dict:
    post = os.environ.get("SHIPGATE_REVIEW_COMMENT") == "1"
    lines = [
        "Ship Gate review",
        "Risk: " + str(record.get("risk_level") or ""),
        "What changed: " + str(record.get("what_changed") or ""),
        "Why it is needed: " + str(record.get("why_needed") or ""),
        "Hash: " + str(record.get("exact_hash") or ""),
        "Approver: " + str(record.get("approver_principal") or ""),
        "Reviewer: " + str((record.get("reviewer") or {}).get("verdict") or "") + " (" + LABEL + ")",
    ]
    return {
        "body": "\n".join(lines),
        "sent": False,
        "transport": "live-not-called" if post else "off",
        "live_gemini": False,
    }
