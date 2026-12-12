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
from functools import lru_cache
from pathlib import Path

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
# The demo release adds a genuine new package. lodahs is the held lookalike, kept as a second line.
FIXTURE = FIXTURES / "demo-tzdata-lite.json"
LODAHS_FIXTURE = FIXTURES / "demo-lodahs.json"
# A page release that adds a script from a new outside host. Fictional.
WEB_CHECKOUT_FIXTURE = FIXTURES / "demo-web-checkout.json"
WEB_CHECKOUT_DIGEST = "sha256:" + "b" * 64
# Replay of a recorded sandbox run (ship-gate/sandbox) against a fictional bad package.
SANDBOX_FIXTURE = FIXTURES / "demo-sandbox-probe.json"
SANDBOX_REPORT = FIXTURES / "sandbox" / "demo-sandbox-report.json"
SANDBOX_DIGEST = "sha256:" + "e" * 64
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
    "web-checkout": ("web-checkout", WEB_CHECKOUT_FIXTURE, WEB_CHECKOUT_DIGEST),
    "demo-sandbox": ("demo-payments", SANDBOX_FIXTURE, SANDBOX_DIGEST),
}
# Keys that describe the service being released, not the package. Live mode keeps them from the fixture.
SERVICE_KEYS = ("ecosystem", "phase", "diff_text", "workflows", "dockerfile", "service", "image_digest", "known_script_hosts", "fleet")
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


# A developer install (`shipgate install <name>@<version>`) has no service around it: no diff, no CI
# workflow and no Dockerfile in the change. Only the package facts are read, live, the same way as the
# spoken "install <name>@<version>" line.
DEV_INSTALL_CONTEXT = {"ecosystem": "npm", "phase": "install", "diff_text": "", "workflows": [], "dockerfile": ""}
DEV_INSTALL_SERVICE = "developer install"


def _live_state(name: str, spec: str, context: dict | None = None, packument: dict | None = None) -> dict:
    from shipgate import registry_live

    if context is None:
        base = _load_fixture(FIXTURE, "demo-payments", DEMO_DIGEST)
        body = {key: base[key] for key in SERVICE_KEYS if key in base}
    else:
        body = json.loads(json.dumps(context))
    if spec.rfind("@") > 0:
        # OSV needs only name and version: start it now, the npm reads run meanwhile.
        from shipgate.advisories import prefetch_osv

        prefetch_osv("npm", spec.rsplit("@", 1)[0], spec.rsplit("@", 1)[1])
    try:
        body.update(registry_live.lookup(spec, packument=packument))
    except Exception as exc:  # network, timeout, parse, bad spec: fail closed
        reason = str(exc) if isinstance(exc, registry_live.RegistryError) else type(exc).__name__
        body["package_name"] = spec.rsplit("@", 1)[0] if spec.rfind("@") > 0 else spec
        body["version"] = spec.rsplit("@", 1)[1] if spec.rfind("@") > 0 else ""
        # A removed version or package is one plain sentence. Anything else keeps the "registry lookup failed" prefix.
        body["registry_failed"] = reason if isinstance(exc, registry_live.Unpublished) else f"registry lookup failed: {reason}"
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


# Lines the console offers. Read only: listing them opens no gate. "replay" marks fictional incident replays.
DEMO_LINES = (
    "ship demo-payments",
    "install lodahs",
    "push config bot-features",
    "push config bot-features-steady",
    "push content sensor-rules",
    "ship web-checkout",
    "ship demo-sandbox",
)


# Short titles for the replay menu: four to six words each. The incident class stays a separate field.
LINE_TITLES = {
    "ship demo-payments": "Payments release with new package",
    "install lodahs": "Lookalike package name",
    "push config bot-features": "Feature file doubles past limit",
    "push config bot-features-steady": "Feature file inside limits",
    "push content sensor-rules": "Content fields do not match",
    "ship web-checkout": "Page loads a new script host",
    "ship demo-sandbox": "Sandbox catches an install script",
}


def _line_package(name: str) -> str:
    """Package the line releases: the live demo package when the registry flag is on, else the fixture's."""
    spec = _live_spec(name)
    if spec:
        return spec
    line = SERVICE_LINES.get(name)
    if not line:
        return ""
    try:
        body = json.loads(line[1].read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    package, version = body.get("package_name"), body.get("version")
    return f"{package}@{version}" if package and version else str(package or "")


def release_lines() -> list[dict]:
    """Each demo line with its change kind, incident class and data source. Never opens a gate."""
    from shipgate import change_kinds, registry_live

    rows = []
    for line in DEMO_LINES:
        name = line[5:] if line.startswith("ship ") else line
        kind, _ = change_kinds.parse_line(name)
        if kind == "release" and name in SERVICE_LINES:
            try:
                body = json.loads(SERVICE_LINES[name][1].read_text(encoding="utf-8"))
            except (OSError, ValueError):
                body = {}
            kind = change_kinds.kind_for_release(name, body)
        live = _live_spec(name) is not None if registry_live.enabled() else False
        rows.append(
            {
                "line": line,
                "name": change_kinds.parse_line(name)[1],
                "change_kind": kind,
                "incident_class": change_kinds.incident_class(kind),
                "data": "live npm" if live else "fixture",
                "replay": not live and name != "demo-payments",
                "title": LINE_TITLES.get(line, change_kinds.parse_line(name)[1]),
                "caption": change_kinds.line_caption(line, kind),
                "package": _line_package(name),
            }
        )
    return rows


def begin_release(text: str) -> dict:
    raw = " ".join(text.strip().split())
    service = raw[5:].strip() if raw.lower().startswith("ship ") else raw
    service = service.strip().lower()
    if not service:
        return {"accepted": False, "intent": "start_release", "reason": "name the service", "shipped": False}
    from shipgate import change_kinds

    kind, name = change_kinds.parse_line(service)
    if kind in {"config", "content"}:
        return begin_push(kind, name)
    try:
        body = pipeline_state(service)
    except RuntimeError as exc:
        return {"accepted": False, "intent": "start_release", "reason": str(exc), "live": False, "shipped": False}
    if not body.get("ok"):
        return {"accepted": False, "intent": "start_release", "reason": body.get("reason"), "shipped": False}
    return _release_from_body(str(body.get("service") or service), body)


def begin_dev_install(name: str, version: str, dependencies: list | None = None, team: str = "") -> dict:
    """`shipgate install <name>@<version>` with no package facts sent. The server reads them itself.

    Same lookup and checks as the spoken "install <name>@<version>" line (live npm registry, OSV.dev, the
    install code in the tarball). Needs SHIPGATE_REGISTRY=live. A failed lookup blocks (fail closed).
    The gate binds to the package identity (name, version, integrity), so a spoken go or allow is for
    exactly this package. It always opens a voice session; risk only changes the words.
    """
    from shipgate.preinstall import identity_bytes

    spec = f"{name}@{version}"
    body = _live_state(f"install {spec}", spec, DEV_INSTALL_CONTEXT)
    if dependencies is not None:
        # What npm would add with it (the CLI's dry run). The dependency check reads OSV and publish times.
        body["dependencies"] = dependencies
    return open_dev_install(body, identity_bytes(body), team)


def open_dev_install(body: dict, artefact: bytes, team: str = "") -> dict:
    """The install gate for a body already read: one package, or a laptop's install burst (bursts.py)."""
    from shipgate.chain import sha256_hex

    body["image_digest"] = "sha256:" + sha256_hex(artefact)
    return _release_from_body(DEV_INSTALL_SERVICE, body, gate_kind="preinstall", artefact=artefact, team=team)


def _spec(body: dict) -> str:
    """name@version, or the name alone when there is no version (an install burst names its members)."""
    name, version = body.get("package_name"), body.get("version")
    return f"{name}@{version}" if version else str(name)


def _release_from_body(service: str, body: dict, *, gate_kind: str = "release", artefact: bytes | None = None, team: str = "") -> dict:
    """Checks and gate for a pipeline body (fixture or live registry). Shared by releases and installs."""
    from shipgate import change_kinds, registry_live
    from shipgate.preinstall import evaluate

    live_registry = bool(body.get("registry_live"))
    if live_registry and body.get("registry_failed"):
        # Fail closed: no checks ran, so nothing can be allowed. One blocking finding.
        failed = str(body["registry_failed"])
        report = {
            "decision": "block",
            "checks": _failed_lookup_checks(body, failed),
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
                "package": _spec(body),
                "file_sha256": str(body.get("file_sha256") or ""),
                "previous_version": str(body.get("previous_version") or ""),
            }
        else:
            source = {"kind": "fixture", "label": FIXTURE_SOURCE, "chip": "fixture", "read_at": "", "package": _spec(body)}
    for item in report["checks"]:
        live_check = live_registry and (item.get("id") in registry_live.LIVE_CHECK_IDS or item.get("id") == "registry")
        if str(item.get("source") or "").startswith("OSV"):
            continue  # checks 5 and 11 read OSV.dev, not the npm registry or a fixture, and carry their own label
        item["source"] = source["label"] if live_check else FIXTURE_SOURCE
    meta = {"service": service, "phase": "release"}
    if live_registry and not body.get("registry_failed"):
        # Registry text is untrusted. build_bundle puts meta inside the nonce fence.
        # A burst (merge body) fences the facts of every package in it.
        added = body.get("added_packages")
        meta["registry"] = [registry_live.fenced_facts(item) for item in added] if isinstance(added, list) and added else registry_live.fenced_facts(body)
    digest = str(body.get("image_digest") or "")
    line = str(body.get("line") or service)
    kind = "dependency" if line.startswith("install ") else change_kinds.kind_for_release(line, body)
    if line == "demo-sandbox":
        return _sandbox_replay(service, report, source, meta, digest, body, kind)
    return _open_gate(
        service=service,
        report=report,
        source=source,
        meta=meta,
        artefact=artefact if artefact is not None else digest.encode("utf-8"),
        digest=digest,
        ref=str(body.get("version") or ""),
        package=str(body.get("package_name") or service),
        change_kind=kind,
        fleet=body.get("fleet"),
        gate_kind=gate_kind,
        team=team,
    )


def _sandbox_replay(service: str, report: dict, source: dict, meta: dict, digest: str, body: dict, kind: str) -> dict:
    """Open the fixture gate, then attach the recorded sandbox report. Labelled REPLAY · recorded sandbox run."""
    from shipgate import engine

    opened = _open_gate(
        service=service,
        report=report,
        source=source,
        meta=meta,
        artefact=digest.encode("utf-8"),
        digest=digest,
        ref=str(body.get("version") or ""),
        package=str(body.get("package_name") or service),
        change_kind=kind,
        fleet=body.get("fleet"),
    )
    try:
        recorded = json.loads(SANDBOX_REPORT.read_text(encoding="utf-8"))
        result = engine.sandbox_report(opened["gate_id"], recorded, replay=True)
    except Exception as exc:  # a missing or bad recording holds; it never allows
        return {**opened, "sandbox_error": f"recorded sandbox report unavailable ({type(exc).__name__}); held"}
    if result.get("ok"):
        opened["gate"] = result["gate"]
        opened["status"] = result["gate"]["status"]
    return opened


def _failed_lookup_checks(body: dict, failed: str) -> list[dict]:
    """The registry read failed, so the gate blocks. OSV and the lookalike check still run, so the phone says why.

    Order: an OSV malicious record first, then the registry sentence, the lookalike, and known vulns.
    The extra checks can only add reasons. The decision stays block.
    """
    from shipgate import registry_live
    from shipgate.preinstall import check_known_vulns, check_malicious_advisory, check_typosquat

    registry = {"id": "registry", "name": "registry lookup", "decision": "block", "reason": failed, "live": True}
    try:
        name, version = registry_live.parse_spec(str(body.get("package_spec") or ""))
    except registry_live.RegistryError:
        return [registry]
    subject = {"ecosystem": "npm", "package_name": name, "version": version}
    malicious = check_malicious_advisory(subject)
    lookalike = check_typosquat(subject)
    vulns = check_known_vulns(subject)
    first = [malicious] if malicious["decision"] == "block" else []
    rest = [] if first else [malicious]
    return first + [registry, lookalike, vulns] + rest


def _headline(checks: list[dict]) -> str:
    """The one plain sentence for the phone, from the first new change-type check that did not allow.

    Live registry gates then name an OSV malicious record, a removed version, a known vuln, or a lookalike.
    """
    from shipgate.change_checks import NEW_IDS

    for wanted in ("block", "hold"):
        for item in checks:
            if item.get("id") in NEW_IDS and item.get("decision") == wanted:
                return str(item.get("headline") or item.get("reason") or "")
    live = any(item.get("live") for item in checks)
    for wanted in ("5", "registry", "11", "3"):
        for item in checks:
            if item.get("id") != wanted or item.get("decision") == "allow":
                continue
            if wanted == "11" or live:
                return str(item.get("reason") or "")
    return ""


def report_findings(report: dict, registry_label: str) -> tuple[list, dict]:
    """Findings for every check that did not allow, and the source label of each finding."""
    from shipgate.models import Finding

    sources = {f"preinstall-{item['id']}": item.get("source", FIXTURE_SOURCE) for item in report["checks"]}
    findings = [
        Finding(
            "registry-lookup" if item["id"] == "registry" else f"preinstall-{item['id']}",
            "block" if item["decision"] == "block" else "high",
            item["reason"],
            item["name"],
            # A check that carries its own cited excerpt (check 8) gets its own E-id in the bundle.
            excerpt_text=str((item.get("excerpt") or {}).get("text") or "") if isinstance(item.get("excerpt"), dict) else "",
        )
        for item in report["checks"]
        if item["decision"] != "allow"
    ]
    sources["registry-lookup"] = registry_label
    return findings, sources


def _open_gate(
    *,
    service: str,
    report: dict,
    source: dict,
    meta: dict,
    artefact: bytes,
    digest: str,
    ref: str,
    package: str,
    change_kind: str,
    fleet: dict | None = None,
    gate_kind: str = "release",
    team: str = "",
) -> dict:
    """Shared tail: findings from checks, the voice gate, change kind and the fleet record."""
    from shipgate import change_kinds
    from shipgate.chain import sha256_hex
    from shipgate.engine import _finish, _publish_gate, public_gate

    findings, sources = report_findings(report, source["label"])
    headline = _headline(report["checks"])
    gate = _finish(
        kind=gate_kind,
        repo=service,
        ref=ref,
        artefact=artefact,
        announced=sha256_hex(artefact),
        findings=findings,
        meta=meta,
        package=package,
        started=0.0,
        marks={"t0": 0.0, "t1": 0.0},
        codeowners="" if gate_kind == "preinstall" else "* @payments-reviewers @security-reviewers",
        signals={"headline": headline} if headline else None,
        team=team,
    )
    gate.checks = report["checks"]
    gate.image_digest = digest
    gate.identity_sha256 = report.get("identity_sha256") or ""
    gate.package_source = source
    gate.change_kind = change_kind
    gate.incident_class = change_kinds.incident_class(change_kind)
    gate.headline = headline
    for item in gate.findings:
        item["source"] = sources.get(str(item.get("rule_id") or ""), "local")
    _repoint_excerpts(gate)
    if isinstance(fleet, dict):
        from shipgate import fleet as fleet_mod

        fleet_mod.attach(gate, fleet)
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
        "change_kind": change_kind,
        "incident_class": gate.incident_class,
        "gate": viewed,
        "gate_id": gate.id,
        "session_id": gate.session_id,
        "status": gate.status,
        "decision": report["decision"],
        "reasons": [str(item.get("reason") or "") for item in report["checks"] if item.get("decision") != "allow"],
        "identity_sha256": gate.identity_sha256,
    }


def _repoint_excerpts(gate) -> None:
    """A check's own excerpt is numbered [E1:n] when it is built. In the gate bundle it has its own E-id.

    Re-point the check's excerpt and signal citations to that E-id so every citation matches the bundle.
    """
    import re

    by_rule = {str(item.get("rule_id") or ""): item for item in gate.findings}
    for check in gate.checks:
        excerpt = check.get("excerpt")
        if not isinstance(excerpt, dict) or not excerpt.get("text"):
            continue
        finding = by_rule.get(f"preinstall-{check.get('id')}")
        new_id = str((finding or {}).get("excerpt_id") or "")
        old_id = str(excerpt.get("id") or "E1")
        if not new_id or new_id == old_id:
            continue
        pattern = re.compile(r"\[" + re.escape(old_id) + r":(\d+)\]")
        excerpt["id"] = new_id
        excerpt["text"] = pattern.sub(lambda m: f"[{new_id}:{m.group(1)}]", str(excerpt["text"]))
        for signal in check.get("signals") or []:
            if isinstance(signal, dict) and signal.get("evidence"):
                signal["evidence"] = pattern.sub(lambda m: f"[{new_id}:{m.group(1)}]", str(signal["evidence"]))


# ---------------------------------------------------------------- config and content pushes

# Release lines for pushes: (kind, name) -> (fixture folder, file key in push.json, file override).
PUSH_LINES = {
    ("config", "bot-features"): ("config-bot-features", None),
    # Same push with a file that stays inside every threshold. Takes the automatic path when it is on.
    ("config", "bot-features-steady"): ("config-bot-features", "steady.json"),
    ("content", "sensor-rules"): ("content-sensor-rules", None),
}


@lru_cache(maxsize=1)
def _demo_services() -> frozenset[str]:
    """Service names of the built-in demo lines: the release fixtures and the push manifests."""
    names = {line[0] for line in SERVICE_LINES.values()}
    for folder, _override in PUSH_LINES.values():
        try:
            manifest = json.loads((FIXTURES / folder / "push.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(manifest, dict) and manifest.get("service"):
            names.add(str(manifest["service"]))
    return frozenset(names)


def is_demo_gate(gate) -> bool:
    """True only for a gate the built-in demo line opened (POST /api/v1/talk or a spoken "ship <line>").

    Signal: kind "release" plus a demo fixture service. Only services.py makes kind "release" gates
    (_open_gate's default and _auto_allow), and only for a known fixture line: an unknown line fails closed
    before a gate exists. The signed CI webhook makes kind "ci", Cloud Deploy "cloud_deploy", installs
    "preinstall" or "install", so a CI gate that borrows a demo service name is still not a demo.
    A demo gate ships nothing real: its rollout is in-memory state on a fixture digest.
    Anything else, or no gate at all, is not a demo (fail closed).
    """
    if gate is None or getattr(gate, "kind", "") != "release":
        return False
    return str(getattr(gate, "repo", "") or "") in _demo_services()


def _read(folder: Path, name: object) -> str | None:
    if not isinstance(name, str) or not name or "/" in name or ".." in name:
        return None
    try:
        return (folder / name).read_text(encoding="utf-8")
    except OSError:
        return None


def push_report(kind: str, name: str) -> dict:
    """Run the push checks on the fixture. Returns {ok, manifest, checks, decision, artefact, auto}."""
    import json as _json

    from shipgate import change_checks
    from shipgate.preinstall import _check, _combine, check_route, check_ticket
    from shipgate.why import WHY

    line = PUSH_LINES.get((kind, name))
    if line is None:
        return {"ok": False, "reason": f"unknown {kind} push; fail closed"}
    folder = FIXTURES / line[0]
    try:
        manifest = _json.loads((folder / "push.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"ok": False, "reason": f"{kind} push manifest is unreadable; fail closed"}
    policy = change_checks.load_policy()
    plan = manifest.get("rollout")
    plan_text = _read(folder, plan) if isinstance(plan, str) else (_json.dumps(plan) if isinstance(plan, dict) else None)
    if kind == "config":
        new_text = _read(folder, line[1] or manifest.get("new"))
        last_text = _read(folder, manifest.get("last_good"))
        limit = manifest.get("max_entries")
        checks = [
            change_checks.check_config_shape(new_text, last_text, str(manifest.get("name") or name), limit if isinstance(limit, int) else None, policy),
            change_checks.check_canary_ring(plan_text),
        ]
        artefact_text = new_text
    else:
        artefact_text = _read(folder, manifest.get("content"))
        checks = [
            change_checks.check_content_fields(artefact_text, _read(folder, manifest.get("reader"))),
            change_checks.check_canary_ring(plan_text),
        ]
    for item in checks:
        item["source"] = FIXTURE_SOURCE
    shape_ok = all(item["decision"] == "allow" for item in checks)
    checks.append(check_route({}, checks))
    decision = _combine(checks)
    checks.append(check_ticket({}, decision))
    if decision == "allow":
        checks.append(_check("9", "undecided", "allow", "every supplied check decided"))
    else:
        checks.append(_check("9", "undecided", decision, "a check held or blocked; nothing ships until a spoken decision allows it"))
    decision = _combine(checks)
    for item in checks:
        item["why"] = item.get("why") or WHY.get(item["id"], item["reason"])
        item.setdefault("source", FIXTURE_SOURCE)
    from shipgate.governance import release_blocked

    auto = kind == "config" and shape_ok and change_checks.auto_allow_config(policy) and not release_blocked()[0]
    return {
        "ok": True,
        "manifest": manifest,
        "checks": checks,
        "decision": decision,
        "artefact": (artefact_text or "").encode("utf-8"),
        "auto": auto,
    }


def begin_push(kind: str, name: str) -> dict:
    """'push config <name>' or 'push content <name>'. Content never takes the automatic path."""
    import hashlib

    from shipgate import change_kinds

    result = push_report(kind, name)
    if not result.get("ok"):
        return {"accepted": False, "intent": "start_release", "reason": result.get("reason"), "shipped": False}
    manifest = result["manifest"]
    service = str(manifest.get("service") or name)
    artefact = result["artefact"]
    digest = "sha256:" + hashlib.sha256(artefact).hexdigest()
    source = {"kind": "fixture", "label": FIXTURE_SOURCE, "chip": "fixture", "read_at": "", "package": name}
    if result["auto"]:
        return _auto_allow(kind, name, service, result, artefact, digest, source)
    report = {"decision": result["decision"], "checks": result["checks"], "identity_sha256": digest[7:]}
    meta = {"service": service, "phase": "push", "change_kind": kind, "file": name}
    return _open_gate(
        service=service,
        report=report,
        source=source,
        meta=meta,
        artefact=artefact,
        digest=digest,
        ref=str(manifest.get("version") or ""),
        package=name,
        change_kind=kind,
        fleet=manifest.get("fleet"),
    )


def _auto_allow(kind: str, name: str, service: str, result: dict, artefact: bytes, digest: str, source: dict) -> dict:
    """The one automatic allow. A config push that passed the shape check and has a canary ring.

    It enters the canary ring only (10 percent). It is audited like any gate. A health spike still pages
    the phone and silence still rolls it back. Widening still needs a spoken widen.
    """
    from shipgate import change_kinds
    from shipgate.chain import sha256_hex
    from shipgate.engine import _gid, _now, _publish_gate, public_gate
    from shipgate.store import Gate, store

    shape = next((item for item in result["checks"] if item["id"] == "e12"), {})
    gate = Gate(
        id=_gid("g_"),
        kind="release",
        repo=service,
        ref=str(result["manifest"].get("version") or ""),
        status="rolling_out",
        announced_sha256=sha256_hex(artefact),
        artefact=artefact,
        findings=[],
        evidence_text="",
        evidence_nonce="",
        verdict_text="Automatic config path: the shape check passed and a canary ring goes first. No model was asked.",
        provider="none",
        provider_label="automatic",
        live_gemini=False,
        fail_closed=False,
        decision="allow",
        created_at=_now(),
        rollout={"percent": 10, "paused": False, "error_rate": None, "baseline_error_rate": None},
        package=name,
    )
    gate.checks = result["checks"]
    gate.image_digest = digest
    gate.package_source = source
    gate.change_kind = kind
    gate.incident_class = change_kinds.incident_class(kind)
    gate.headline = str(shape.get("reason") or "")
    gate.tier = {"level": "clean", "tier": "clean", "reason": gate.headline, "phone": False}
    store.add_gate(gate)
    ts = gate.created_at
    store.append_event(gate.id, "gate.opened", {"kind": "release", "repo": service, "decision": "allow"}, ts)
    store.append_event(gate.id, "scan.completed", {"findings": 0, "route": "automatic"}, ts)
    store.append_event(
        gate.id,
        "change.auto_allowed",
        {"change_kind": kind, "file": name, "shape": shape.get("shape"), "reason": gate.headline, "rollout_percent": 10, "policy": "auto_allow_config"},
        ts,
    )
    fleet = result["manifest"].get("fleet")
    if isinstance(fleet, dict):
        from shipgate import fleet as fleet_mod

        fleet_mod.attach(gate, fleet)
    _publish_gate(gate)
    return {
        "accepted": True,
        "intent": "start_release",
        "service": service,
        "shipped": False,
        "automatic": True,
        "live": False,
        "live_gemini": False,
        "package_source": source,
        "change_kind": kind,
        "incident_class": gate.incident_class,
        "gate": public_gate(gate),
        "gate_id": gate.id,
        "session_id": None,
        "status": gate.status,
        "decision": "allow",
    }
