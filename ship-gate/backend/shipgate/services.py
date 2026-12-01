"""Service release started by 'ship <service>'. The pipeline snapshot is a local fixture unless the live flag is on.

The live flag does not perform a lookup from this process. The fixture package is data. Nothing in it is executed.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

FIXTURE = Path(__file__).resolve().parents[2] / "fixtures" / "demo-lodahs.json"
DEMO_DIGEST = "sha256:" + "c" * 64


def _load_fixture() -> dict:
    body = json.loads(FIXTURE.read_text(encoding="utf-8"))
    body["service"] = "demo-payments"
    body["image_digest"] = body.get("image_digest") or DEMO_DIGEST
    return body


def pipeline_state(service: str) -> dict:
    name = service.strip().lower()
    if os.environ.get("SHIPGATE_PIPELINE") == "live":
        raise RuntimeError("live pipeline state was not called from this process")
    factory = {"demo-payments": _load_fixture}.get(name)
    if factory is None:
        return {"ok": False, "reason": "unknown service; fail closed"}
    body = factory()
    body["ok"] = True
    body["live"] = False
    return body


def begin_release(text: str) -> dict:
    from shipgate.engine import _finish, public_gate
    from shipgate.models import Finding
    from shipgate.preinstall import evaluate
    from shipgate.chain import sha256_hex

    raw = " ".join(text.strip().split())
    service = raw[5:].strip() if raw.lower().startswith("ship ") else raw
    service = service.strip().lower()
    if not service:
        return {"accepted": False, "intent": "start_release", "reason": "name the service", "shipped": False}
    try:
        body = pipeline_state(service)
    except RuntimeError as exc:
        return {"accepted": False, "intent": "start_release", "reason": str(exc), "live": False, "shipped": False}
    if not body.get("ok"):
        return {"accepted": False, "intent": "start_release", "reason": body.get("reason"), "shipped": False}
    report = evaluate(body, datetime(2026, 12, 1, tzinfo=timezone.utc))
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
    digest = str(body.get("image_digest") or "")
    artefact = digest.encode("utf-8")
    gate = _finish(
        kind="release",
        repo=service,
        ref=str(body.get("version") or ""),
        artefact=artefact,
        announced=sha256_hex(artefact),
        findings=findings,
        meta={"service": service, "phase": "release"},
        package=str(body.get("package_name") or service),
        started=0.0,
        marks={"t0": 0.0, "t1": 0.0},
        codeowners="* @payments-reviewers @security-reviewers",
    )
    gate.checks = report["checks"]
    gate.image_digest = digest
    gate.identity_sha256 = report.get("identity_sha256") or ""
    viewed = public_gate(gate)
    return {
        "accepted": True,
        "intent": "start_release",
        "service": service,
        "shipped": False,
        "live": False,
        "live_gemini": False,
        "gate": viewed,
        "gate_id": gate.id,
        "session_id": gate.session_id,
        "status": gate.status,
        "decision": report["decision"],
    }
