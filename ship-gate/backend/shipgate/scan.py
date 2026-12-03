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


# Selective read for the live registry line. Big packages (lodash has about 1,050 files) trip MAX_MEMBERS in
# scan_tarball. Install-code analysis only needs package.json and the files the install scripts name, so this
# walks the headers with wider caps and decompresses only those files. Never extracts, never executes.
SELECT_MAX_MEMBERS = 20000
SELECT_MAX_DECLARED = 200 * 1024 * 1024


def read_install_files(data: bytes, wanted: set[str]) -> tuple[dict[str, str], str]:
    """({path without the top folder: text}, problem). problem is "" when the read was safe.

    A link, a path that escapes, an oversize file or a broken archive among the wanted files is a problem.
    The caller holds on a problem; it never allows.
    """
    if len(data) > COMPRESSED_MAX:
        return {}, f"compressed tarball is {len(data)} bytes, over the {COMPRESSED_MAX} byte cap"
    texts: dict[str, str] = {}
    declared = 0
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as tar:
            for count, member in enumerate(tar, 1):
                if count > SELECT_MAX_MEMBERS:
                    return texts, f"tarball has over {SELECT_MAX_MEMBERS} members"
                declared += max(member.size, 0)
                if declared > SELECT_MAX_DECLARED:
                    return texts, f"tarball declares over {SELECT_MAX_DECLARED} bytes"
                raw = (member.name or "").replace("\\", "/")
                parts = raw.split("/")
                if raw.startswith("/") or ".." in parts:
                    return texts, f"member path escapes the archive: {raw[:120]}"
                inner = "/".join(parts[1:]) if len(parts) > 1 else raw
                if inner not in wanted:
                    continue
                if member.issym() or member.islnk():
                    return texts, f"archive contains a link at {inner[:120]}"
                if not member.isfile():
                    continue
                if member.size > PER_FILE_MAX:
                    return texts, f"{inner[:120]} is over the {PER_FILE_MAX} byte per-file cap"
                handle = tar.extractfile(member)
                blob = handle.read(PER_FILE_MAX + 1) if handle is not None else b""
                if len(blob) > PER_FILE_MAX:
                    return texts, f"{inner[:120]} is over the {PER_FILE_MAX} byte per-file cap"
                texts[inner] = blob.decode("utf-8", errors="replace").replace("\r\n", "\n")
    except (tarfile.TarError, OSError, EOFError) as exc:
        return texts, f"tarball could not be read ({type(exc).__name__})"
    return texts, ""


def read_member(data: bytes, path: str, cap: int) -> tuple[bytes | None, str]:
    """(bytes, "") for one regular file in the archive, or (None, problem). Never extracts, never executes.

    Used for a vendored package tarball inside a release artefact. A link, an oversize file or a broken
    archive is a problem; the caller holds on it.
    """
    if len(data) > COMPRESSED_MAX:
        return None, f"compressed tarball is {len(data)} bytes, over the {COMPRESSED_MAX} byte cap"
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as tar:
            for count, member in enumerate(tar, 1):
                if count > MAX_MEMBERS:
                    return None, f"artefact has over {MAX_MEMBERS} members"
                if _normal_path(member.name or "") != path:
                    continue
                if member.issym() or member.islnk():
                    return None, f"{path[:120]} is a link"
                if not member.isfile():
                    return None, f"{path[:120]} is not a file"
                if member.size > cap:
                    return None, f"{path[:120]} is {member.size} bytes, over the {cap} byte cap"
                handle = tar.extractfile(member)
                blob = handle.read(cap + 1) if handle is not None else b""
                if len(blob) > cap:
                    return None, f"{path[:120]} is over the {cap} byte cap"
                return blob, ""
    except (tarfile.TarError, OSError, EOFError) as exc:
        return None, f"artefact could not be read ({type(exc).__name__})"
    return None, f"{path[:120]} is not in the release artefact"
