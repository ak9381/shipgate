"""Risk level shapes the phone conversation. Every change still goes to the phone, except the one audited config
auto-allow (services._auto_allow, SHIPGATE_AUTO_ALLOW_CONFIG)."""

from __future__ import annotations

import re

from shipgate.static_rules import SECRET_SEND


def _severity(finding) -> str:
    if isinstance(finding, dict):
        return str(finding.get("severity") or "").lower()
    return str(getattr(finding, "severity", "") or "").lower()


def _rule(finding) -> str:
    if isinstance(finding, dict):
        return str(finding.get("rule_id") or "")
    return str(getattr(finding, "rule_id", "") or "")


# Checks that only restate the process ("a person must decide") rather than what was found.
_PROCESS_RULES = {"preinstall-9", "preinstall-14", "preinstall-17"}


def _summary(finding) -> str:
    if isinstance(finding, dict):
        return str(finding.get("summary") or finding.get("reason") or "")
    return str(getattr(finding, "summary", "") or "")


# Check reasons are written for logs. Captions and speech get a plain sentence instead.
_PLAIN_REWRITES = (
    (re.compile(r"^package was published less than (\d+) hours ago$", re.I), "Published less than {0} hours ago"),
    (re.compile(r"^install-time script or native build step needs a person: (.+)$", re.I), "It runs code at install time ({0})"),
    (re.compile(r"^(\S+) is Damerau-Levenshtein \d+ from (\S+)$", re.I), "The name {0} is one typo away from {1}"),
    (re.compile(r"^Name looks like (\S+) \((\S+) is Damerau-Levenshtein \d+ from \S+\)$", re.I), "The name {1} is one typo away from {0}"),
    (re.compile(r"^publisher changed from the previous release$", re.I), "The publisher changed since the last release"),
)


# A CI dependency finding reads "name@1.2.3: <reason>". Speech drops the version and joins the name in.
_SPEC_PREFIX = re.compile(r"^((?:@[\w.-]+/)?[\w.-]+)@\d[\w.+-]*: (.+)$", re.S)


def plain_sentence(text: str) -> str:
    """One readable sentence: known check phrasings rewritten, first letter capitalised. No trailing period."""
    text = text.strip().rstrip(".")
    spec = _SPEC_PREFIX.match(text)
    if spec:
        name, rest = spec.group(1), plain_sentence(spec.group(2))
        # "It reads a secret..." about chai-pay-sdk becomes "Chai-pay-sdk reads a secret...".
        text = f"{name} {rest[3:]}" if rest.startswith("It ") else f"{name}: {rest}"
        return text[:1].upper() + text[1:]
    for pattern, template in _PLAIN_REWRITES:
        match = pattern.match(text)
        if match:
            text = template.format(*match.groups())
            break
    return text[:1].upper() + text[1:]


_LEAD = {"typosquat": 0, "maintainer change": 1, "registry source": 2}


def _detail(finding) -> str:
    if isinstance(finding, dict):
        return str(finding.get("detail") or "").lower()
    return str(getattr(finding, "detail", "") or "").lower()


def _plain_reasons(items: list) -> str:
    """Speak what was found, in plain words, never bare rule ids. At most two findings."""
    found = [item for item in items if _rule(item) not in _PROCESS_RULES]
    # What a person must hear first: a lookalike name, then a new publisher. Stable for the rest.
    # A secret read and sent out at install time leads everything.
    found.sort(key=lambda item: -1 if SECRET_SEND.rstrip(".") in _summary(item) else _LEAD.get(_detail(item), len(_LEAD)))
    texts: list[str] = []
    for item in found:
        text = plain_sentence(_summary(item))
        if text and text not in texts:
            texts.append(text)
        if len(texts) == 2:
            break
    if texts:
        return ". ".join(texts) + "."
    return "A check needs a person to decide before this goes out."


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
        reasons.append(_plain_reasons(highs + mediums))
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
