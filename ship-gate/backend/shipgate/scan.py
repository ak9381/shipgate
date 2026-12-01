"""In-memory tarball scan. Never extracts to disk and never executes."""

from __future__ import annotations

import hashlib
import io
import re
import tarfile
from dataclasses import dataclass, field

from shipgate.models import Finding
from shipgate.static_rules import TEXT_SUFFIXES, content_findings

COMPRESSED_MAX = 5 * 1024 * 1024
DECOMPRESSED_MAX = 20 * 1024 * 1024
PER_FILE_MAX = 1 * 1024 * 1024
MAX_MEMBERS = 300


@dataclass
class ScannedFile:
    path: str
    sha256: str
    size: int


@dataclass
class ScanResult:
    findings: list[Finding] = field(default_factory=list)
    files: list[ScannedFile] = field(default_factory=list)
    texts: dict[str, str] = field(default_factory=dict)
    remember: list[tuple[str, str, str]] = field(default_factory=list)


def scan_tarball(
    data: bytes,
    scripts: dict | None = None,
    known_fingerprints: dict[str, dict] | None = None,
) -> ScanResult:
    result = ScanResult()
    if len(data) > COMPRESSED_MAX:
        result.findings.append(
            Finding(
                "tarball-oversize",
                "high",
                f"compressed tarball is {len(data)} bytes, over the {COMPRESSED_MAX} byte cap",
            )
        )
        return result
    texts: dict[str, str] = {}
    try:
        bio = io.BytesIO(data)
        with tarfile.open(fileobj=bio, mode="r:*") as tar:
            members = tar.getmembers()
            if len(members) > MAX_MEMBERS:
                result.findings.append(
                    Finding(
                        "tarball-too-many",
                        "block",
                        f"{len(members)} members exceeds the {MAX_MEMBERS} member cap",
                    )
                )
                return result
            decompressed = 0
            for member in members:
                name = _normal_path(member.name or "")
                result.findings.extend(_path_findings(member, name))
                if not member.isfile():
                    continue
                if member.size > PER_FILE_MAX:
                    result.findings.append(
                        Finding("tarball-oversize", "high", f"{name} declares {member.size} bytes", name[:180])
                    )
                    continue
                handle = tar.extractfile(member)
                blob = handle.read(PER_FILE_MAX + 1) if handle is not None else b""
                if len(blob) > PER_FILE_MAX:
                    result.findings.append(Finding("tarball-oversize", "high", f"{name} exceeds the per-file cap", name[:180]))
                    continue
                decompressed += len(blob)
                if decompressed > DECOMPRESSED_MAX:
                    result.findings.append(
                        Finding(
                            "tarball-oversize",
                            "high",
                            f"decompressed bytes exceed the {DECOMPRESSED_MAX} byte cap",
                        )
                    )
                    return result
                digest = hashlib.sha256(_normalized_bytes(blob)).hexdigest()
                result.files.append(ScannedFile(path=name, sha256=digest, size=len(blob)))
                prior = (known_fingerprints or {}).get(digest)
                if prior:
                    result.findings.append(
                        Finding(
                            "file-fingerprint",
                            "high",
                            f"{name} matches a stored file fingerprint",
                            str(prior.get("gate_id") or ""),
                            file_path=name,
                            excerpt_text=f"sha256 {digest} previously seen on {prior.get('path')}",
                        )
                    )
                if _is_text(name):
                    text = blob.decode("utf-8", errors="replace").replace("\r\n", "\n")
                    texts[name] = text
    except (tarfile.TarError, OSError, EOFError) as exc:
        result.findings.append(Finding("tarball-malformed", "block", "tarball could not be read", str(exc)[:200]))
        return result
    reachable = _reachable(texts, scripts or {})
    for path, text in texts.items():
        weight = 2 if path in reachable else 1
        hits = content_findings(path, text, weight)
        result.findings.extend(hits)
        if hits:
            result.remember.append((result.files[[item.path for item in result.files].index(path)].sha256, hits[0].rule_id, path))
    result.texts = texts
    return result


def _normalized_bytes(blob: bytes) -> bytes:
    return blob.replace(b"\r\n", b"\n")


def _normal_path(name: str) -> str:
    return name.replace("\\", "/").lstrip("./")


def _is_text(name: str) -> bool:
    lower = name.lower()
    return any(lower.endswith(suffix) for suffix in TEXT_SUFFIXES) or lower.endswith("binding.gyp")


def _path_findings(member: tarfile.TarInfo, name: str) -> list[Finding]:
    found: list[Finding] = []
    raw = member.name or ""
    parts = raw.replace("\\", "/").split("/")
    if raw.startswith("/") or raw.startswith("\\") or ".." in parts:
        found.append(Finding("path-traversal", "block", "member path escapes the archive", raw[:180]))
    if member.issym() or member.islnk():
        found.append(Finding("tarball-symlink", "block", "archive contains a link", raw[:180]))
    if name.endswith("binding.gyp") or name.split("/")[-1] == "binding.gyp":
        found.append(Finding("binding-gyp", "high", "archive contains binding.gyp", name[:180], file_path=name))
    return found


def _reachable(files: dict[str, str], scripts: dict) -> set[str]:
    blob = "\n".join(str(value) for value in scripts.values())
    entries = {path for path in files if path.split("/")[-1] and path.split("/")[-1] in blob}
    entries.update(path for path in files if path.endswith("binding.gyp"))
    seen: set[str] = set()
    stack = list(entries)
    while stack:
        path = stack.pop()
        if path in seen or path not in files:
            continue
        seen.add(path)
        folder = path.rsplit("/", 1)[0] if "/" in path else ""
        for rel in re.findall(r"""(?:require\s*\(|from)\s*['"](\.[^'"]+)['"]""", files[path]):
            cleaned = rel.split("?")[0]
            if not any(cleaned.endswith(suffix) for suffix in TEXT_SUFFIXES):
                cleaned += ".js"
            pieces = []
            if folder:
                pieces.extend(folder.split("/"))
            for part in cleaned.split("/"):
                if part in {"", "."}:
                    continue
                if part == "..":
                    if pieces:
                        pieces.pop()
                    continue
                pieces.append(part)
            candidate = "/".join(pieces)
            if candidate in files:
                stack.append(candidate)
    return seen
