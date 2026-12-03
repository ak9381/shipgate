"""Sandbox integration reports and live events, as the gate sees them.

The sandbox itself never runs here. It runs on an ephemeral CI runner (or a developer's machine,
on purpose) via ship-gate/sandbox/. This server only receives HMAC-signed events and one signed
report per gate, validates them, and lets them tighten the gate.

Rules:
- Bad input fails closed: unknown schema, wrong types, oversize, unknown run: refused (4xx).
- A report can only tighten. fail -> hold; MAL- record or secret read plus a network attempt
  -> block; warn -> hold with the reason; pass -> nothing is loosened.
- The runner's own text (findings, its headline) is untrusted. It goes inside a nonce fence in
  the evidence. The spoken line is rebuilt here from validated structured fields.
"""

from __future__ import annotations

import json
import re
import time

STATUSES = ("pass", "warn", "fail")
LEVELS = ("pass", "warn", "fail", "info")
SECTIONS = ("resolve", "vulnerabilities", "install", "build_test", "react")
LABELS = {
    "resolve": "Resolve",
    "vulnerabilities": "Vulnerabilities",
    "install": "Install behaviour",
    "build_test": "Build and tests",
    "react": "React security",
    "summary": "Overall",
}
SCHEMA = "shipgate.sandbox/v1"
MAX_REPORT_BYTES = 256 * 1024
MAX_EVENTS_BYTES = 64 * 1024
MAX_BATCH = 50
MAX_EVENTS_PER_GATE = 2000
TIMELINE_KEEP = 300
DEFAULT_TIMEOUT_S = 900
EVENT_TYPES = {
    "run.start", "run.end", "stage.start", "stage.end", "finding", "net", "fs", "proc", "env", "deny",
    "script.start", "script.exit", "overall",
}
EVENT_STAGES = set(SECTIONS) | {"summary"}
RUN_ID = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
MAL_ID = re.compile(r"^MAL-[A-Za-z0-9-]{1,40}$")
ENV_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,80}$")
_RANK = {"pass": 0, "warn": 1, "fail": 2}
# Same sentence the static install-code check speaks (static_rules.SECRET_SEND).
SECRET_SEND = "It reads a secret and tries to send data while it installs."
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class Invalid(ValueError):
    """The input is not a sandbox report or batch this server accepts. Fail closed."""


def _text(value: object, limit: int) -> str:
    if not isinstance(value, str):
        raise Invalid("expected text")
    return _CONTROL.sub(" ", value)[:limit]


def _worst(values) -> str:
    out = "pass"
    for value in values:
        if _RANK.get(value, 2) > _RANK[out]:
            out = value if value in _RANK else "fail"
    return out


def _clip_json(value: object, limit: int) -> object:
    raw = json.dumps(value, default=str)
    if len(raw) <= limit:
        return value
    return {"truncated": True, "chars": len(raw)}


def validate_report(report: object) -> dict:
    """Normalised report, or Invalid. Statuses can only be raised here, never lowered."""
    if not isinstance(report, dict):
        raise Invalid("report is not an object")
    if report.get("schema") != SCHEMA:
        raise Invalid("unknown report schema")
    run_id = report.get("run_id")
    if not isinstance(run_id, str) or not RUN_ID.match(run_id):
        raise Invalid("bad run_id")
    sections = report.get("sections")
    if not isinstance(sections, dict):
        raise Invalid("sections missing")
    out_sections: dict[str, dict] = {}
    for name in SECTIONS:
        raw = sections.get(name)
        if not isinstance(raw, dict):
            raise Invalid(f"section {name} missing")
        status = raw.get("status")
        if status not in STATUSES:
            raise Invalid(f"section {name} has a bad status")
        findings = raw.get("findings")
        if not isinstance(findings, list) or len(findings) > 60:
            raise Invalid(f"section {name} findings are not a short list")
        rows = []
        for item in findings:
            if not isinstance(item, dict) or item.get("level") not in LEVELS:
                raise Invalid(f"section {name} has a bad finding")
            row = {"level": item["level"], "text": _text(item.get("text", ""), 300)}
            if item.get("observed_by") is not None:
                row["observed_by"] = _text(item["observed_by"], 80)
            rows.append(row)
        evidence = raw.get("evidence", {})
        if not isinstance(evidence, dict):
            raise Invalid(f"section {name} evidence is not an object")
        duration = raw.get("duration_ms", 0)
        if not isinstance(duration, int) or duration < 0:
            raise Invalid(f"section {name} has a bad duration")
        # A fail finding under a pass status is read as fail. Never the other way round.
        status = _worst([status] + [row["level"] for row in rows if row["level"] in STATUSES and row["level"] != "pass"])
        out_sections[name] = {"status": status, "findings": rows, "evidence": evidence, "duration_ms": duration}

    install = out_sections["install"]["evidence"]
    hosts = install.get("hosts", [])
    secrets = install.get("secret_keys", [])
    outside = install.get("files_outside", [])
    if not isinstance(hosts, list) or not all(isinstance(h, dict) and isinstance(h.get("host"), str) for h in hosts):
        raise Invalid("install hosts are malformed")
    if not isinstance(secrets, list) or not all(isinstance(k, str) and ENV_KEY.match(k) for k in secrets):
        raise Invalid("install secret_keys are malformed")
    if not isinstance(outside, list) or not all(isinstance(f, dict) and isinstance(f.get("path"), str) for f in outside):
        raise Invalid("install files_outside are malformed")
    malicious = out_sections["vulnerabilities"]["evidence"].get("malicious", [])
    if not isinstance(malicious, list) or not all(isinstance(m, str) and MAL_ID.match(m) for m in malicious):
        raise Invalid("malicious ids are malformed")
    # Structured facts can only raise a section.
    if hosts or secrets or outside:
        install_section = out_sections["install"]
        install_section["status"] = "fail"
    if malicious:
        out_sections["vulnerabilities"]["status"] = "fail"

    summary = report.get("summary")
    if not isinstance(summary, dict):
        raise Invalid("summary missing")
    claimed = summary.get("status")
    if claimed not in STATUSES:
        raise Invalid("summary has a bad status")
    overall = _worst([claimed] + [out_sections[name]["status"] for name in SECTIONS])
    env = report.get("environment") if isinstance(report.get("environment"), dict) else {}
    duration = report.get("duration_ms", summary.get("duration_ms", 0))
    for name in SECTIONS:
        out_sections[name]["evidence"] = _clip_json(out_sections[name]["evidence"], 24_000)
    return {
        "run_id": run_id,
        "sections": out_sections,
        "overall": overall,
        "runner_headline": _text(summary.get("headline", ""), 300) if isinstance(summary.get("headline", ""), str) else "",
        "environment": {key: _text(str(env.get(key, "")), 80) for key in ("os", "isolation", "isolation_label", "runner", "node", "npm")},
        "duration_ms": duration if isinstance(duration, int) and duration >= 0 else 0,
        "facts": {
            "hosts": [_text(h["host"], 120) for h in hosts][:20],
            "secret_keys": secrets[:20],
            "files_outside": [_text(f["path"], 200) for f in outside][:20],
            "malicious": malicious[:20],
        },
        "subject": _clip_json(report.get("subject", {}), 2000) if isinstance(report.get("subject", {}), dict) else {},
    }


def policy(norm: dict) -> dict:
    """{"route": "clear"|"voice"|"block", "reasons": [...]}. Only tightens: a pass adds nothing."""
    facts = norm["facts"]
    reasons: list[str] = []
    if facts["malicious"]:
        reasons.append("OSV malicious package record " + ", ".join(facts["malicious"][:3]))
    if facts["secret_keys"] and facts["hosts"]:
        reasons.append(f"{SECRET_SEND.rstrip('.')} ({', '.join(facts['secret_keys'][:3])}; {', '.join(facts['hosts'][:3])})")
    if reasons:
        return {"route": "block", "reasons": reasons}
    for name in SECTIONS:
        status = norm["sections"][name]["status"]
        if status != "pass":
            first = next((row["text"] for row in norm["sections"][name]["findings"] if row["level"] == status), "")
            reasons.append(f"{LABELS[name]} {status}" + (f": {first}" if first else ""))
    if norm["overall"] != "pass" and not reasons:
        reasons.append(f"sandbox overall {norm['overall']}")
    return {"route": "voice" if reasons else "clear", "reasons": reasons}


def spoken_headline(norm: dict) -> str:
    """The phone line, rebuilt from validated facts and statuses. Never the runner's free text."""
    facts = norm["facts"]
    sections = norm["sections"]
    parts: list[str] = []
    n = len(facts["hosts"])
    if n and facts["secret_keys"]:
        parts.append(SECRET_SEND)
    elif n:
        parts.append(f"install script tried to reach {n} host{'s' if n != 1 else ''} with the network cut.")
    elif facts["secret_keys"]:
        parts.append("install script read " + ", ".join(facts["secret_keys"][:2]) + ".")
    elif facts["files_outside"]:
        parts.append("install script wrote outside the project.")
    elif sections["install"]["status"] == "warn":
        parts.append("install behaviour needs a look.")
    if facts["malicious"]:
        parts.append(f"malicious package record {facts['malicious'][0]}.")
    elif sections["vulnerabilities"]["status"] == "fail":
        parts.append("high or critical advisories found.")
    elif sections["vulnerabilities"]["status"] == "warn":
        parts.append("known advisories found.")
    if sections["resolve"]["status"] == "fail":
        parts.append("dependency tree does not resolve.")
    if not parts:
        parts.append("all checks passed.")
    if sections["build_test"]["status"] == "pass":
        parts.append("Tests passed.")
    elif sections["build_test"]["status"] == "fail":
        parts.append("Build or tests failed.")
    if not parts:
        parts.append("all checks passed.")
    parts = parts[:3]
    parts[1:] = [part[0].upper() + part[1:] for part in parts[1:]]
    return "Sandbox: " + " ".join(parts)


def rows(norm: dict) -> list[dict]:
    """The six checklist rows: one per section plus Overall."""
    out = []
    for name in SECTIONS:
        section = norm["sections"][name]
        status = section["status"]
        line = next((row["text"] for row in section["findings"] if row["level"] == status), "")
        if not line:
            line = section["findings"][0]["text"] if section["findings"] else status
        out.append(
            {
                "key": name,
                "label": LABELS[name],
                "status": status,
                "line": line[:160],
                "findings": section["findings"][:20],
                "evidence": _clip_json(section["evidence"], 6000),
                "duration_ms": section["duration_ms"],
            }
        )
    out.append({"key": "summary", "label": "Overall", "status": norm["overall"], "line": spoken_headline(norm), "findings": [], "evidence": {}, "duration_ms": norm["duration_ms"]})
    return out


def finding_rows(norm: dict, route: str) -> list[dict]:
    """Gate findings (kind sandbox) for each section that did not pass."""
    out = []
    for name in SECTIONS:
        section = norm["sections"][name]
        status = section["status"]
        if status == "pass":
            continue
        line = next((row["text"] for row in section["findings"] if row["level"] == status), status)
        if name == "install" and norm["facts"]["secret_keys"] and norm["facts"]["hosts"]:
            line = SECRET_SEND  # rebuilt from validated facts, not the runner's text
        severity = "block" if route == "block" and name in ("install", "vulnerabilities") and status == "fail" else ("high" if status == "fail" else "medium")
        out.append({"rule_id": f"sandbox-{name}", "severity": severity, "summary": f"Sandbox {LABELS[name].lower()} {status}: {line[:200]}", "detail": LABELS[name]})
    return out


def validate_events(body: object) -> tuple[str, list[dict]]:
    if not isinstance(body, dict):
        raise Invalid("batch is not an object")
    run_id = body.get("run_id")
    if not isinstance(run_id, str) or not RUN_ID.match(run_id):
        raise Invalid("bad run_id")
    events = body.get("events")
    if not isinstance(events, list) or not events or len(events) > MAX_BATCH:
        raise Invalid(f"events must be a list of 1 to {MAX_BATCH}")
    out = []
    for event in events:
        if not isinstance(event, dict):
            raise Invalid("event is not an object")
        seq = event.get("seq")
        if not isinstance(seq, int) or isinstance(seq, bool) or not 1 <= seq <= 1_000_000:
            raise Invalid("bad seq")
        if event.get("run_id", run_id) != run_id:
            raise Invalid("event from another run")
        kind = event.get("type")
        stage = event.get("stage")
        if kind not in EVENT_TYPES or stage not in EVENT_STAGES:
            raise Invalid("unknown event type or stage")
        status = event.get("status")
        if status is not None and status not in STATUSES:
            raise Invalid("bad event status")
        data = event.get("data") if isinstance(event.get("data"), dict) else {}
        row = {
            "seq": seq,
            "ts": _text(str(event.get("ts", "")), 40),
            "type": kind,
            "stage": stage,
            "text": _text(event.get("text", ""), 240),
        }
        if status:
            row["status"] = status
        if data.get("denied") is True:
            row["denied"] = True
        observed = data.get("observed_by")
        if isinstance(observed, str):
            row["observed_by"] = _text(observed, 40)
        out.append(row)
    return run_id, out


def public(sandbox: dict | None) -> dict:
    """What the console and phone read. Empty dict when no sandbox was asked for."""
    if not sandbox:
        return {}
    view = {key: sandbox.get(key) for key in ("state", "run_id", "headline", "overall", "route", "reasons", "rows", "replay", "label", "environment", "received_at", "started_at", "deadline_at", "events_total")}
    view["timeline"] = list(sandbox.get("timeline") or [])[-60:]
    view["stages"] = dict(sandbox.get("stages") or {})
    return {key: value for key, value in view.items() if value is not None}


def new_state(timeout_s: int) -> dict:
    now = time.time()
    timeout = max(60, min(int(timeout_s or DEFAULT_TIMEOUT_S), 1800))
    return {
        "state": "running",
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
        "deadline": now + timeout,
        "deadline_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now + timeout)),
        "timeline": [],
        "seen": set(),
        "events_total": 0,
        "stages": {},
    }
