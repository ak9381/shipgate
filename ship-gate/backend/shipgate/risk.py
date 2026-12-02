"""Risk level shapes the phone conversation. Every change still goes to the phone."""

from __future__ import annotations


def _severity(finding) -> str:
    if isinstance(finding, dict):
        return str(finding.get("severity") or "").lower()
    return str(getattr(finding, "severity", "") or "").lower()


def _rule(finding) -> str:
    if isinstance(finding, dict):
        return str(finding.get("rule_id") or "")
    return str(getattr(finding, "rule_id", "") or "")


def tier_from_signals(findings: list, signals: dict | None = None) -> dict:
    signals = signals or {}
    reasons: list[str] = []
    if signals.get("workflow_changed"):
        reasons.append("a workflow file changed")
    if signals.get("new_script_allow"):
        reasons.append("a new install-script allow-list entry")
    highs = [item for item in findings if _severity(item) in {"high", "block", "critical"}]
    mediums = [item for item in findings if _severity(item) == "medium"]
    blast = str(signals.get("blast") or "")
    if blast and blast != "limited":
        reasons.append("blast radius is " + blast)
    if highs or mediums:
        reasons.append("checks need a person: " + ", ".join(_rule(item) for item in (highs + mediums)[:4]))
    headline = str(signals.get("headline") or "").strip()
    if headline and (highs or mediums):
        # One plain sentence from the check that tripped. The phone speaks it instead of rule ids.
        return {"level": "risky", "tier": "risky", "reason": headline, "phone": True}
    if reasons:
        return {"level": "risky", "tier": "risky", "reason": "; ".join(reasons), "phone": True}
    subject = signals.get("summary") or "this change"
    return {
        "level": "clean",
        "tier": "clean",
        "reason": f"nothing risky found; this adds {subject}; okay to go?",
        "phone": True,
    }
