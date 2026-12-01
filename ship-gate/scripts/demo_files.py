"""Load the payments demo as a CI artefact. No network."""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "demo-service"


def load_demo_files() -> dict[str, str]:
    files: dict[str, str] = {}
    for path in DEMO.rglob("*"):
        if not path.is_file():
            continue
        if any(part in {".github", "node_modules"} for part in path.parts):
            continue
        files[path.relative_to(DEMO).as_posix()] = path.read_text(encoding="utf-8")
    return files


def artefact_bytes(files: dict[str, str], commit_sha: str = "") -> bytes:
    parts = [f"commit\n{commit_sha}\n".encode("utf-8")]
    for path in sorted(files):
        data = files[path].encode("utf-8")
        parts.append(f"{path}\n{len(data)}\n".encode("utf-8") + data + b"\n")
    return b"".join(parts)


def ci_payload(event: str = "pull_request", commit_sha: str = "local", clean: bool = False) -> dict:
    if clean:
        files = {
            "package.json": '{"name":"clean-demo","version":"1.0.0","private":true}\n',
            "src/index.js": "module.exports = 1;\n",
        }
        return {
            "event": event,
            "repo": "clean-demo",
            "ref": "refs/heads/main",
            "files": files,
            "commit_sha": commit_sha,
            "package_name": "clean-demo",
            "package_version": "1.0.0",
            "published_at": "2020-01-01T00:00:00Z",
            "description": "clean local fixture",
        }
    files = load_demo_files()
    transaction = None
    if "transactions/route.json" in files:
        transaction = json.loads(files["transactions/route.json"])
    package = json.loads(files.get("package.json") or "{}")
    return {
        "event": event,
        "repo": package.get("name") or "demo-payments",
        "ref": "refs/heads/main" if event == "release" else "refs/pull/1/head",
        "files": files,
        "codeowners": files.get("CODEOWNERS", ""),
        "transaction": transaction,
        "package_name": package.get("name"),
        "package_version": package.get("version"),
        "description": package.get("description") or "",
        "commit_sha": commit_sha,
        "blame_root": str(DEMO),
    }
