"""Temporary request-filter shield. Templates only. Gemini does not write the rule."""

from __future__ import annotations

from shipgate.chain import canonical, sha256_hex

ATTACK = {"path": "/unsafe", "headers": {"x-example-payload": "exploit"}}
NORMAL = {"path": "/health", "headers": {}}
TTL_SECONDS = 14 * 24 * 3600


def unfixed(finding: dict) -> bool:
    if not finding:
        return False
    if finding.get("fixed_in"):
        return False
    if finding.get("no_fix") is True:
        return str(finding.get("severity") or "").lower() in {"high", "critical"}
    fixed = finding.get("fixed_in")
    return fixed == [] and str(finding.get("severity") or "").lower() in {"high", "critical"}


def template_for(finding: dict) -> dict:
    return {
        "kind": "request-filter",
        "action": "block",
        "path_contains": "/unsafe",
        "header": "x-example-payload",
        "header_contains": "exploit",
        "rule_id": str(finding.get("rule_id") or "EXAMPLE-2026-0001"),
    }


def decide(rule: dict, request: dict) -> str:
    path = str(request.get("path") or "")
    if rule.get("path_contains") and rule["path_contains"] in path:
        return "block"
    headers = request.get("headers") or {}
    header_name = str(rule.get("header") or "")
    needle = str(rule.get("header_contains") or "")
    if needle and needle in str(headers.get(header_name) or ""):
        return "block"
    return "pass"


def tests_pass(rule: dict) -> tuple[bool, dict]:
    attack = decide(rule, ATTACK)
    normal = decide(rule, NORMAL)
    ok = attack == "block" and normal == "pass"
    return ok, {"attack": attack, "normal": normal, "ok": ok}


def offer(finding: dict, now: float) -> dict | None:
    if not unfixed(finding):
        return None
    rule = template_for(finding)
    ok, report = tests_pass(rule)
    if not ok:
        return None
    digest = sha256_hex(canonical(rule))
    return {
        "state": "offered",
        "sha256": digest,
        "rule": rule,
        "tests": report,
        "explanation": (
            "This shield blocks one request pattern from a local template. "
            "A live Gemini call is off, so this sentence is not a model reply."
        ),
        "expires_at": now + TTL_SECONDS,
        "loaded": False,
    }


def retire(shield: dict, *, now: float | None = None, fixed_versions: list[str] | None = None) -> str | None:
    if shield.get("state") == "removed":
        return None
    if fixed_versions:
        shield["state"] = "removed"
        shield["loaded"] = False
        shield["removed_reason"] = "fixed version shipped"
        return "fixed version shipped"
    if now is not None and float(now) >= float(shield.get("expires_at") or 0):
        shield["state"] = "removed"
        shield["loaded"] = False
        shield["removed_reason"] = "ttl"
        return "ttl"
    return None
