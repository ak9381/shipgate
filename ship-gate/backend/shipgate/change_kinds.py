"""What kind of change a gate holds, read from the release line or the CI payload.

Kinds: dependency, release, config, content, workflow, web-script.
Each kind has a one-line incident class: the kind of moment the gate is built to catch.
The text names the class of incident by date and type only. It never says a past incident would have been stopped.
"""

from __future__ import annotations

import re

KINDS = ("dependency", "release", "config", "content", "workflow", "web-script")

INCIDENT_CLASS = {
    "dependency": "Fresh version of a trusted package (the class behind the Sep 2025 npm hijacks)",
    "release": "Build goes out while a server still runs an old one (the class behind the 2012 trading outage)",
    "config": "Config file grew past its limit (the class behind the Nov 2025 CDN outage)",
    "content": "Content file and its reader disagree on fields (the class behind the Jul 2024 sensor outage)",
    "workflow": "Pipeline runs code it does not pin (the class behind the Mar 2025 CI action hijack)",
    "web-script": "Page loads code from a host you do not pin (the class behind the Jun 2024 script CDN takeover)",
}

# A line whose story is not its kind's incident class. The steady push passes every check, so it must not
# be captioned as an overflow. Every other line uses its kind's class.
LINE_CAPTION = {
    "push config bot-features-steady": "A config push inside every limit takes the canary ring, no phone page",
    "ship demo-sandbox": "Recorded sandbox run: an install script tries the network with it cut (the class behind the Sep 2025 npm worm)",
}


def line_caption(line: str, kind: str) -> str:
    """Caption for one release line: its own text if it has one, else its kind's incident class."""
    return LINE_CAPTION.get(" ".join(str(line or "").lower().split())) or incident_class(kind)


_PUSH = re.compile(r"^push (config|content) ([a-z0-9][a-z0-9._-]*)$")
_SCRIPT_TAG = re.compile(r"<script\b[^>]*\bsrc\s*=", re.I)


def parse_line(line: str) -> tuple[str, str]:
    """(change_kind, name) for a release line. Unknown shapes are a release of that name."""
    text = " ".join(str(line or "").strip().lower().split())
    if text.startswith("ship "):
        text = text[5:].strip()
    match = _PUSH.match(text)
    if match:
        return match.group(1), match.group(2)
    if text.startswith("install "):
        return "dependency", text[len("install ") :].strip()
    return "release", text


def kind_for_release(line: str, body: dict | None = None) -> str:
    """Kind for a 'ship <service>' style line. A diff that adds a script tag makes it a web-script change."""
    kind, _name = parse_line(line)
    if kind != "release":
        return kind
    body = body or {}
    declared = str(body.get("change_kind") or "")
    if declared in KINDS:
        return declared
    if _SCRIPT_TAG.search(str(body.get("diff_text") or "")):
        return "web-script"
    return "release"


def is_workflow_path(path: str) -> bool:
    return str(path).startswith(".github/workflows/") and str(path).endswith((".yml", ".yaml"))


def kind_for_ci(files: dict | None) -> str:
    """Kind for a CI payload, from the files it changes. The riskiest kind wins."""
    paths = [str(path) for path in (files or {})]
    if any(is_workflow_path(path) for path in paths):
        return "workflow"
    texts = files or {}
    for path in paths:
        if path.endswith(".json"):
            text = str(texts.get(path) or "")
            if '"content_update"' in text:
                return "content"
            if '"feature_config"' in text or '"fleet_config"' in text:
                return "config"
    for path in paths:
        if path.endswith((".html", ".htm", ".jinja", ".j2", ".hbs", ".vue", ".tsx", ".jsx")) and _SCRIPT_TAG.search(str(texts.get(path) or "")):
            return "web-script"
    if any(path.endswith(("package.json", "package-lock.json", "requirements.txt", "pom.xml", "go.sum", "Cargo.lock")) for path in paths):
        return "dependency"
    return "release"


def incident_class(kind: str) -> str:
    return INCIDENT_CLASS.get(kind, "")
