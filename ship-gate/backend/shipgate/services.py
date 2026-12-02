"""Service release started by 'ship <service>'. The pipeline snapshot is a local fixture unless a live flag is on.

SHIPGATE_PIPELINE=live does not perform a lookup from this process. SHIPGATE_REGISTRY=live reads the demo
package (SHIPGATE_DEMO_PACKAGE, default esbuild@0.28.2) or "install <name>@<version>" from the public npm
registry (registry_live.py). The service context (diff, workflows, Dockerfile, image digest) stays fixture data.
Package data is data. Nothing in it is executed.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
# The demo release adds a genuine new package. lodahs is the held lookalike, kept as a second line.
FIXTURE = FIXTURES / "demo-tzdata-lite.json"
LODAHS_FIXTURE = FIXTURES / "demo-lodahs.json"
DEMO_DIGEST = "sha256:" + "d" * 64
LODAHS_DIGEST = "sha256:" + "c" * 64
# Spoken or typed lines that pick a release line. "install lodahs" is the blocked-typosquat example.
SERVICE_LINES = {
    "demo-payments": ("demo-payments", FIXTURE, DEMO_DIGEST),
    "demo-payments-lodahs": ("demo-payments", LODAHS_FIXTURE, LODAHS_DIGEST),
    "install lodahs": ("demo-payments", LODAHS_FIXTURE, LODAHS_DIGEST),
    "install tzdata-lite": ("demo-payments", FIXTURE, DEMO_DIGEST),
    # Rehearsal fallback that stays on the fixture even when SHIPGATE_REGISTRY=live.
    "demo-payments-fixture": ("demo-payments", FIXTURE, DEMO_DIGEST),
}
# Keys that describe the service being released, not the package. Live mode keeps them from the fixture.
SERVICE_KEYS = ("ecosystem", "phase", "diff_text", "workflows", "dockerfile", "service", "image_digest")
FIXTURE_SOURCE = "fixture"
FIXED_CLOCK = datetime(2026, 12, 1, tzinfo=timezone.utc)


def _load_fixture(path: Path = FIXTURE, service: str = "demo-payments", digest: str = DEMO_DIGEST) -> dict:
    body = json.loads(path.read_text(encoding="utf-8"))
    body["service"] = service
    body["image_digest"] = body.get("image_digest") or digest
    return body


def _live_spec(name: str) -> str | None:
    """Package spec for a live registry line, or None when the line stays on a fixture."""
    from shipgate import registry_live

    if not registry_live.enabled():
        return None
    if name == "demo-payments":
        return registry_live.demo_package()
    if name.startswith("install ") and "@" in name[len("install ") :].lstrip("@"):
        return name[len("install ") :].strip()
    return None


def _live_state(name: str, spec: str) -> dict:
    from shipgate import registry_live

    base = _load_fixture(FIXTURE, "demo-payments", DEMO_DIGEST)
    body = {key: base[key] for key in SERVICE_KEYS if key in base}
    try:
        body.update(registry_live.lookup(spec))
    except Exception as exc:  # network, timeout, parse, bad spec: fail closed
        reason = str(exc) if isinstance(exc, registry_live.RegistryError) else type(exc).__name__
        body["package_name"] = spec.rsplit("@", 1)[0] if spec.rfind("@") > 0 else spec
        body["version"] = spec.rsplit("@", 1)[1] if spec.rfind("@") > 0 else ""
        body["registry_failed"] = f"registry lookup failed: {reason}"
    body["line"] = name
    body["ok"] = True
    body["live"] = False
    body["registry_live"] = True
    body["package_spec"] = spec
    return body


def pipeline_state(service: str) -> dict:
    name = " ".join(service.strip().lower().split())
    if os.environ.get("SHIPGATE_PIPELINE") == "live":
        raise RuntimeError("live pipeline state was not called from this process")
    spec = _live_spec(name)
    if spec:
        return _live_state(name, spec)
    line = SERVICE_LINES.get(name)
    factory = (lambda: _load_fixture(line[1], line[0], line[2])) if line else None
    if factory is None:
        return {"ok": False, "reason": "unknown service; fail closed"}
    body = factory()
    body["line"] = name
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
    from shipgate import registry_live

    service = str(body.get("service") or service)
    live_registry = bool(body.get("registry_live"))
    if live_registry and body.get("registry_failed"):
        # Fail closed: no checks ran, so nothing can be allowed. One blocking finding.
        failed = str(body["registry_failed"])
        report = {
            "decision": "block",
            "checks": [{"id": "registry", "name": "registry lookup", "decision": "block", "reason": failed, "live": True}],
            "identity_sha256": "",
        }
        source = {"kind": "live", "label": "npm registry, live, lookup failed", "chip": "live npm", "read_at": "", "package": str(body.get("package_spec") or "")}
    else:
        report = evaluate(body, registry_live.now() if live_registry else FIXED_CLOCK)
        if live_registry:
            label = str(body.get("registry_source") or "")
            source = {
                "kind": "live",
                "label": label,
                "chip": "live npm",
                "read_at": str(body.get("registry_read_at") or ""),
                "package": f"{body.get('package_name')}@{body.get('version')}",
                "file_sha256": str(body.get("file_sha256") or ""),
                "previous_version": str(body.get("previous_version") or ""),
            }
        else:
            source = {"kind": "fixture", "label": FIXTURE_SOURCE, "chip": "fixture", "read_at": "", "package": f"{body.get('package_name')}@{body.get('version')}"}
    for item in report["checks"]:
        live_check = live_registry and (item.get("id") in registry_live.LIVE_CHECK_IDS or item.get("id") == "registry")
        item["source"] = source["label"] if live_check else FIXTURE_SOURCE
    sources = {f"preinstall-{item['id']}": item["source"] for item in report["checks"]}
    findings = [
        Finding(
            "registry-lookup" if item["id"] == "registry" else f"preinstall-{item['id']}",
            "block" if item["decision"] == "block" else "high",
            item["reason"],
            item["name"],
        )
        for item in report["checks"]
        if item["decision"] != "allow"
    ]
    sources["registry-lookup"] = source["label"]
    meta = {"service": service, "phase": "release"}
    if live_registry and not body.get("registry_failed"):
        # Registry text is untrusted. build_bundle puts meta inside the nonce fence.
        meta["registry"] = registry_live.fenced_facts(body)
    digest = str(body.get("image_digest") or "")
    artefact = digest.encode("utf-8")
    gate = _finish(
        kind="release",
        repo=service,
        ref=str(body.get("version") or ""),
        artefact=artefact,
        announced=sha256_hex(artefact),
        findings=findings,
        meta=meta,
        package=str(body.get("package_name") or service),
        started=0.0,
        marks={"t0": 0.0, "t1": 0.0},
        codeowners="* @payments-reviewers @security-reviewers",
    )
    gate.checks = report["checks"]
    gate.image_digest = digest
    gate.identity_sha256 = report.get("identity_sha256") or ""
    gate.package_source = source
    for item in gate.findings:
        item["source"] = sources.get(str(item.get("rule_id") or ""), "local")
    from shipgate.engine import _publish_gate

    _publish_gate(gate)
    viewed = public_gate(gate)
    return {
        "accepted": True,
        "intent": "start_release",
        "service": service,
        "shipped": False,
        "live": False,
        "live_gemini": False,
        "package_source": source,
        "gate": viewed,
        "gate_id": gate.id,
        "session_id": gate.session_id,
        "status": gate.status,
        "decision": report["decision"],
    }
