"""Fleet attestation for a rollout. Each target reports the build digest it runs.

A widen is refused unless every target in the current ring reports the approved digest.
A target that has not reported counts as not confirmed. That is fail closed.
A content push also needs its canary ring to report healthy before it widens.

Two sources of targets:
- fixture: a push manifest names the targets (edge-01 ...). Reports for other names are refused.
- reported: a deploy job posts a signed snapshot of the revisions that carry this release
  (Cloud Run revisions, say), with the digest each one serves and its traffic percent. Each snapshot
  replaces the last one. Ship Gate never contacts a host; it only reads what the job reports.
"""

from __future__ import annotations

import re

MAX_TARGETS = 32
NAME_RE = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?")


def ring_for_percent(percent: int) -> int:
    """Ring 0 is the canary (up to 10 percent), ring 1 up to 50, ring 2 beyond."""
    if percent <= 10:
        return 0
    if percent <= 50:
        return 1
    return 2


def approved_digest(gate) -> str:
    return str(getattr(gate, "image_digest", "") or gate.announced_sha256)


def same_digest(a: str, b: str) -> bool:
    """'sha256:<hex>' and '<hex>' name the same digest. Empty never matches."""
    left = str(a or "").strip().lower().removeprefix("sha256:")
    right = str(b or "").strip().lower().removeprefix("sha256:")
    return bool(left) and left == right


def normal_digest(value: object) -> str:
    """'sha256:<64 hex>' or '' when the value is not a sha256 digest."""
    text = str(value or "").strip().lower().removeprefix("sha256:")
    return "sha256:" + text if len(text) == 64 and all(c in "0123456789abcdef" for c in text) else ""


class InvalidReport(ValueError):
    pass


def validate_report(body: object) -> list[dict]:
    """A deploy job's snapshot: {"targets": [{name, digest, percent?, ring?}]}. Raises InvalidReport."""
    if not isinstance(body, dict):
        raise InvalidReport("report is not a JSON object")
    items = body.get("targets")
    if not isinstance(items, list) or not items:
        raise InvalidReport("report has no targets")
    if len(items) > MAX_TARGETS:
        raise InvalidReport(f"report has more than {MAX_TARGETS} targets")
    out, seen = [], set()
    for item in items:
        if not isinstance(item, dict):
            raise InvalidReport("a target is not an object")
        name = item.get("name")
        if not isinstance(name, str) or not NAME_RE.fullmatch(name) or name in seen:
            raise InvalidReport("a target name is missing, repeated or not a revision name")
        digest = normal_digest(item.get("digest"))
        if not digest:
            raise InvalidReport(f"target {name} has no sha256 digest")
        percent = item.get("percent")
        if percent is not None and (isinstance(percent, bool) or not isinstance(percent, int) or not 0 <= percent <= 100):
            raise InvalidReport(f"target {name} has a traffic percent outside 0 to 100")
        ring = item.get("ring", 0)
        if isinstance(ring, bool) or not isinstance(ring, int) or not 0 <= ring <= 2:
            raise InvalidReport(f"target {name} has a ring outside 0 to 2")
        seen.add(name)
        out.append({"name": name, "ring": ring, "digest": digest, "percent": percent})
    return out


def report_snapshot(gate, targets: list[dict], source: str) -> dict:
    """Record a deploy job's snapshot. A fixture fleet only accepts its own target names."""
    fleet = getattr(gate, "fleet", None) or {}
    if fleet.get("targets") and fleet.get("source") != "reported":
        known = {item["name"]: item for item in fleet["targets"]}
        if any(item["name"] not in known for item in targets):
            return {"ok": False, "reason": "unknown target"}
        for item in targets:
            known[item["name"]]["digest"] = item["digest"]
            if item["percent"] is not None:
                known[item["name"]]["percent"] = item["percent"]
    else:
        gate.fleet = {"source": "reported", "reported_by": source[:40], "targets": [dict(item) for item in targets]}
    approved = approved_digest(gate)
    return {"ok": True, "targets": [{"name": item["name"], "matches": same_digest(item["digest"], approved)} for item in targets]}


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
            return {"ok": True, "target": target, "matches": same_digest(item["digest"], approved_digest(gate))}
    return {"ok": False, "reason": "unknown target"}


def widen_needs_fleet() -> bool:
    """SHIPGATE_WIDEN_NEEDS_FLEET=1: a CI gate cannot widen before a deploy job reports (fail closed)."""
    import os

    return os.environ.get("SHIPGATE_WIDEN_NEEDS_FLEET", "").strip().lower() in {"1", "true", "on", "yes"}


def _targets(n: int) -> str:
    return "target" if n == 1 else "targets"


def widen_refusal(gate) -> str | None:
    """A plain sentence when the widen must wait, or None when it may go ahead."""
    percent = int((getattr(gate, "rollout", None) or {}).get("percent") or 0)
    fleet = getattr(gate, "fleet", None) or {}
    targets = fleet.get("targets") or []
    if not targets and getattr(gate, "kind", "") == "ci" and widen_needs_fleet():
        return "No deploy job has reported what the revisions serve yet."
    if targets:
        ring = ring_for_percent(percent)
        current = [item for item in targets if item["ring"] <= ring]
        approved = approved_digest(gate)
        missing = [item for item in current if not item["digest"]]
        old = [item for item in current if item["digest"] and not same_digest(item["digest"], approved)]
        total = len(current)
        if old:
            verb = "runs" if len(old) == 1 else "run"
            return f"{len(old)} of {total} {_targets(total)} {verb} an old build."
        if missing:
            verb = "has" if len(missing) == 1 else "have"
            return f"{len(missing)} of {total} {_targets(total)} {verb} not reported a build."
        shares = [item.get("percent") for item in current if item.get("percent") is not None]
        if shares and sum(shares) < percent:
            # The deploy job has not moved traffic to the gate's percent yet. Widen waits for it.
            return f"The new build serves {sum(shares)} percent. The gate is at {percent} percent."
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
        "source": fleet.get("source") or "fixture",
        "targets": [{**item, "matches": same_digest(item["digest"], approved)} for item in targets],
        "widen_refusal": widen_refusal(gate),
    }


def report_body_for(gate_id: str, body: object) -> dict:
    """Route helper for a signed report: the snapshot form, or the older single {target, digest} form."""
    from shipgate.engine import _now, _publish_gate
    from shipgate.store import store

    gate = store.get_gate(gate_id)
    if gate is None:
        return {"ok": False, "status_code": 404, "reason": "unknown gate"}
    if isinstance(body, dict) and "targets" not in body and "target" in body:
        return report_for(gate_id, str(body.get("target") or ""), str(body.get("digest") or ""))
    try:
        targets = validate_report(body)
    except InvalidReport as exc:
        return {"ok": False, "status_code": 400, "reason": f"fail closed: {exc}"}
    source = str(body.get("source") or "deploy-job") if isinstance(body, dict) else "deploy-job"
    result = report_snapshot(gate, targets, source)
    if result.get("ok"):
        store.append_event(
            gate.id,
            "fleet.report",
            {"source": source[:40], "targets": [{"name": t["name"], "digest": t["digest"], "percent": t["percent"]} for t in targets]},
            _now(),
        )
        result["widen_refusal"] = widen_refusal(gate)
        _publish_gate(gate)
    return result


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


def rollout_state(gate) -> dict:
    """What a deploy job polls to follow the gate. The job moves traffic; the gate only decides.

    action:
      wait       nothing is shipped yet. Deploy nothing new, or keep the new revision at 0 percent.
      serve      send `percent` of traffic to the revision serving `approved_digest`.
      freeze     paused. Keep traffic as it is; do not widen.
      roll_back  send all traffic back to the previous revision (new build at 0 percent).
    An unknown status rolls back. That is fail closed.
    """
    from shipgate.store import store

    rollout = getattr(gate, "rollout", None) or {}
    status = str(gate.status or "")
    shipped = any(event.get("kind") == "tool.go" for event in store.events_for(gate.id))
    percent = int(rollout.get("percent") or 0)
    if status in {"rolling_out", "clear"} and shipped:
        action = "serve"
    elif status == "paused" and shipped:
        action = "freeze"
    elif not shipped and status in {"held", "awaiting", "paused", "allow_once_granted", "swap_recommended"}:
        action, percent = "wait", 0
    else:
        action, percent = "roll_back", 0
    approved = normal_digest(approved_digest(gate)) or approved_digest(gate)
    return {
        "gate_id": gate.id,
        "status": status,
        "action": action,
        "percent": percent,
        "paused": bool(rollout.get("paused")) or status == "paused",
        "rolled_back": status == "rolled_back",
        "shipped": shipped,
        "approved_digest": approved,
        "ring": ring_for_percent(percent),
        "widen_refusal": widen_refusal(gate) if action == "serve" else None,
        "fleet": public(gate),
    }
