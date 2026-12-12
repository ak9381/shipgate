"""The files the one-line laptop installer downloads, read once at startup, and their SHA-256 manifest.

ROOT is ship-gate/ in a checkout and /app in the image (the Dockerfile copies the same paths). A missing file is
left out of the manifest, so an installer that needs it stops instead of installing part of a tool.
"""

from __future__ import annotations

import hashlib
import re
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


# Characters an address may hold inside the script's quotes: no quote, $, backtick, space or newline.
SAFE_URL = re.compile(r"[A-Za-z0-9.:/_~%\[\]-]+")
STOPPED = {
    "install.sh": 'echo "Ship Gate install stopped: this server\'s address is not safe to put in a script." >&2\nexit 1\n',
    "install.ps1": 'throw "Ship Gate install stopped: this server\'s address is not safe to put in a script."\n',
}


def script(name: str, api_url: str) -> str | None:
    """install.sh or install.ps1 with this gate's address filled in; None when it is not packaged.
    An address that could break out of the quotes gets a script that only stops (fail closed)."""
    path = ROOT / "installer" / name
    if not path.is_file():
        return None
    if not SAFE_URL.fullmatch(api_url):
        return STOPPED[name]
    return path.read_text(encoding="utf-8").replace("__SHIPGATE_API_URL__", api_url)
