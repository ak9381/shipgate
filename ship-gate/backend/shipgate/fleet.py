"""Fleet attestation for a rollout. Each target reports the build digest it runs.

A widen is refused unless every target in the current ring reports the approved digest.
A target that has not reported counts as not confirmed. That is fail closed.
A content push also needs its canary ring to report healthy before it widens.
Targets here are fixture names. No real host is contacted.
"""

from __future__ import annotations


def ring_for_percent(percent: int) -> int:
    """Ring 0 is the canary (up to 10 percent), ring 1 up to 50, ring 2 beyond."""
    if percent <= 10:
        return 0
    if percent <= 50:
        return 1
    return 2


def approved_digest(gate) -> str:
    return str(getattr(gate, "image_digest", "") or gate.announced_sha256)


def attach(gate, fleet: dict) -> None:
    """Record the fleet targets for a gate. Reports start empty."""
    targets = []
    for item in fleet.get("targets") or []:
        if isinstance(item, dict) and item.get("name"):
            targets.append({"name": str(item["name"]), "ring": int(item.get("ring") or 0), "digest": str(item.get("digest") or "")})
    gate.fleet = {"targets": targets}


def report(gate, target: str, digest: str) -> dict:
    """A target reports the digest it runs. Unknown targets are refused."""
    fleet = getattr(gate, "fleet", None) or {}
    for item in fleet.get("targets") or []:
        if item["name"] == target:
            item["digest"] = str(digest or "")
            return {"ok": True, "target": target, "matches": item["digest"] == approved_digest(gate)}
    return {"ok": False, "reason": "unknown target"}


def _targets(n: int) -> str:
    return "target" if n == 1 else "targets"


def widen_refusal(gate) -> str | None:
    """A plain sentence when the widen must wait, or None when it may go ahead."""
    percent = int((getattr(gate, "rollout", None) or {}).get("percent") or 0)
    fleet = getattr(gate, "fleet", None) or {}
    targets = fleet.get("targets") or []
    if targets:
        ring = ring_for_percent(percent)
        current = [item for item in targets if item["ring"] <= ring]
        approved = approved_digest(gate)
        missing = [item for item in current if not item["digest"]]
        old = [item for item in current if item["digest"] and item["digest"] != approved]
        total = len(current)
        if old:
            verb = "runs" if len(old) == 1 else "run"
            return f"{len(old)} of {total} {_targets(total)} {verb} an old build."
        if missing:
            verb = "has" if len(missing) == 1 else "have"
            return f"{len(missing)} of {total} {_targets(total)} {verb} not reported a build."
    if getattr(gate, "change_kind", "") == "content":
        rollout = getattr(gate, "rollout", None) or {}
        rate = rollout.get("error_rate")
        base = rollout.get("baseline_error_rate") or 0.0
        if rate is None:
            return "The canary ring has not reported healthy yet."
        if rate >= 0.05 and (base <= 0 or rate >= base * 3):
            return "The canary ring is not healthy."
    return None


def public(gate) -> dict:
    fleet = getattr(gate, "fleet", None) or {}
    targets = fleet.get("targets") or []
    if not targets:
        return {}
    approved = approved_digest(gate)
    return {
        "approved": approved,
        "targets": [{**item, "matches": item["digest"] == approved} for item in targets],
        "widen_refusal": widen_refusal(gate),
    }


def report_for(gate_id: str, target: str, digest: str) -> dict:
    """Route helper: record one target's digest on a gate, audit it, and push the console update."""
    from shipgate.engine import _now, _publish_gate
    from shipgate.store import store

    gate = store.get_gate(gate_id)
    if gate is None:
        return {"ok": False, "status_code": 404, "reason": "unknown gate"}
    result = report(gate, target, digest)
    if result.get("ok"):
        store.append_event(gate.id, "fleet.report", {"target": target, "digest": digest[:80], "matches": result["matches"]}, _now())
        _publish_gate(gate)
        result["widen_refusal"] = widen_refusal(gate)
    return result
