"""The files the one-line laptop installer downloads, read once at startup, and their SHA-256 manifest.

ROOT is ship-gate/ in a checkout and /app in the image (the Dockerfile copies the same paths). A missing file is
left out of the manifest, so an installer that needs it stops instead of installing part of a tool.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCES = {
    "shipgate.py": "cli/shipgate.py",
    "shipgate_connect.py": "scripts/shipgate_connect.py",
    "guard/package.json": "packages/install-guard/package.json",
    "guard/bin/npm.js": "packages/install-guard/bin/npm.js",
    "guard/bin/npx.js": "packages/install-guard/bin/npx.js",
    "guard/lib/guard.js": "packages/install-guard/lib/guard.js",
    "templates/ship-gate-release.yml": "examples/github-actions/ship-gate-release.yml",
    "templates/CODEOWNERS": "installer/CODEOWNERS",
}
FILES = {name: (ROOT / rel).read_bytes() for name, rel in SOURCES.items() if (ROOT / rel).is_file()}
MANIFEST = {"files": {name: hashlib.sha256(data).hexdigest() for name, data in FILES.items()}}


def script(name: str, api_url: str) -> str | None:
    """install.sh or install.ps1 with this gate's address filled in; None when it is not packaged."""
    path = ROOT / "installer" / name
    return path.read_text(encoding="utf-8").replace("__SHIPGATE_API_URL__", api_url) if path.is_file() else None
