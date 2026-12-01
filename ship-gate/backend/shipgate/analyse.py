"""Transaction decode, blast radius, CODEOWNERS, and git blame invites."""

from __future__ import annotations

import fnmatch
import json
import subprocess
from pathlib import Path

from shipgate.triage import unsafe_dependency_url

INTERNAL_DESTINATIONS = {"ledger.internal", "payments.local"}


class _DuplicateKey(ValueError):
    pass


def _pairs(pairs: list[tuple[str, object]]) -> dict:
    found: dict = {}
    for key, value in pairs:
        if key in found:
            raise _DuplicateKey(key)
        found[key] = value
    return found


def _plain(value: object, present: bool) -> str:
    if not present:
        return ""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return json.dumps(value)
    return str(value)


def _skip_ws(text: str, index: int) -> int:
    while index < len(text) and text[index] in " \t\r\n":
        index += 1
    return index


def _read_string(text: str, index: int) -> tuple[str, int]:
    if index >= len(text) or text[index] != '"':
        raise ValueError("expected string")
    index += 1
    chars: list[str] = []
    while index < len(text):
        char = text[index]
        if char == '"':
            return "".join(chars), index + 1
        if char == "\\":
            index += 1
            if index >= len(text):
                raise ValueError("bad escape")
            escaped = text[index]
            chars.append({"n": "\n", "r": "\r", "t": "\t", '"': '"', "\\": "\\"}.get(escaped, escaped))
            index += 1
            continue
        chars.append(char)
        index += 1
    raise ValueError("unterminated string")


def _skip_value(text: str, index: int) -> int:
    if index >= len(text):
        raise ValueError("missing value")
    if text[index] == '"':
        _, index = _read_string(text, index)
        return index
    if text[index] == "{":
        return _skip_container(text, index, "{", "}")
    if text[index] == "[":
        return _skip_container(text, index, "[", "]")
    while index < len(text) and text[index] not in ",}]":
        index += 1
    return index


def _skip_container(text: str, index: int, open_ch: str, close_ch: str) -> int:
    depth = 0
    in_string = False
    escaped = False
    while index < len(text):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char == open_ch:
            depth += 1
        elif char == close_ch:
            depth -= 1
            if depth == 0:
                return index + 1
        index += 1
    raise ValueError("unterminated value")


def _read_atom(text: str, index: int) -> tuple[str, int]:
    if text.startswith("true", index):
        return "true", index + 4
    if text.startswith("false", index):
        return "false", index + 5
    if text.startswith("null", index):
        return "null", index + 4
    end = index
    while end < len(text) and text[end] not in ",}] \t\r\n":
        end += 1
    return text[index:end], end


def _first_top_level(text: str) -> dict[str, str]:
    index = _skip_ws(text, 0)
    if index >= len(text) or text[index] != "{":
        raise ValueError("not an object")
    index += 1
    found: dict[str, str] = {}
    while True:
        index = _skip_ws(text, index)
        if index < len(text) and text[index] == "}":
            break
        key, index = _read_string(text, index)
        index = _skip_ws(text, index)
        if index >= len(text) or text[index] != ":":
            raise ValueError("expected colon")
        index = _skip_ws(text, index + 1)
        if index < len(text) and text[index] == '"':
            value, index = _read_string(text, index)
        elif index < len(text) and text[index] in "{[":
            value = ""
            index = _skip_value(text, index)
        else:
            value, index = _read_atom(text, index)
        if key in {"from", "to", "amount"} and key not in found:
            found[key] = value
        index = _skip_ws(text, index)
        if index < len(text) and text[index] == ",":
            index += 1
            continue
        break
    return {key: found.get(key, "") for key in ("from", "to", "amount")}


def read_back_transaction(raw: str) -> dict:
    """Compare a last-wins parse with a duplicate-key parse and a top-level scan.

    Two json.loads calls on the same bytes cannot disagree. The independent
    check is a parser that rejects duplicate keys, plus the first top-level value.
    """
    empty = {"parsed": {}, "scanned": {}, "mismatch": True, "body": {}, "reason": "undecodable"}
    if not isinstance(raw, str):
        return empty
    try:
        parsed_body = json.loads(raw)
    except json.JSONDecodeError:
        return empty
    if not isinstance(parsed_body, dict):
        return {**empty, "reason": "non-object", "body": parsed_body}
    try:
        json.loads(raw, object_pairs_hook=_pairs)
        duplicate = False
    except _DuplicateKey:
        duplicate = True
    except json.JSONDecodeError:
        return empty
    try:
        scanned = _first_top_level(raw)
    except ValueError:
        return {**empty, "reason": "unscannable", "body": parsed_body}
    parsed = {key: _plain(parsed_body.get(key), key in parsed_body) for key in ("from", "to", "amount")}
    return {
        "parsed": parsed,
        "scanned": scanned,
        "mismatch": duplicate or parsed != scanned,
        "body": parsed_body,
        "reason": "duplicate" if duplicate else "",
    }


def decode_transaction(tx: dict | None) -> dict:
    if not tx:
        return {"present": False, "flagged": False, "reasons": []}
    if not isinstance(tx, dict):
        return {
            "present": True,
            "flagged": True,
            "reasons": ["transaction is not an object"],
            "from": None,
            "to": "",
            "amount": None,
            "fetched": False,
            "kind": "unreadable",
        }
    destination = str(tx.get("to") or "")
    reasons: list[str] = []
    flagged = False
    if "://" in destination or destination.startswith("file:"):
        flagged = True
        reasons.append("destination is a URL and was not fetched")
        unsafe = unsafe_dependency_url(destination)
        if unsafe:
            reasons.append(unsafe)
    elif destination and destination not in INTERNAL_DESTINATIONS:
        flagged = True
        reasons.append("destination is not on the internal allowlist")
    return {
        "present": True,
        "kind": tx.get("kind") or "unknown",
        "from": tx.get("from"),
        "to": destination,
        "amount": tx.get("amount"),
        "flagged": flagged,
        "reasons": reasons,
        "fetched": False,
    }


def parse_codeowners(text: str) -> list[tuple[str, list[str]]]:
    rules: list[tuple[str, list[str]]] = []
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) >= 2:
            rules.append((parts[0], parts[1:]))
    return rules


def _match(pattern: str, path: str) -> bool:
    rel = path.lstrip("/")
    pat = pattern.lstrip("/")
    if pat == "*":
        return True
    if pat.endswith("/"):
        folder = pat
        return rel.startswith(folder) or rel == folder.rstrip("/")
    if any(token in pat for token in "*?["):
        return fnmatch.fnmatch(rel, pat) or fnmatch.fnmatch(rel, pat.rstrip("/") + "/*")
    return rel == pat or rel.startswith(pat + "/")


def owners_for_paths(text: str, paths: list[str]) -> list[dict]:
    rules = parse_codeowners(text)
    invites = []
    seen = set()
    for path in paths:
        chosen: list[str] = []
        for pattern, owners in rules:
            if _match(pattern, path):
                chosen = owners
        for owner in chosen:
            key = (owner, path)
            if key in seen:
                continue
            seen.add(key)
            invites.append({"owner": owner, "path": path, "channel": "review-invite", "sent": False})
    return invites


def git_blame_authors(root: str | None, paths: list[str]) -> list[str]:
    if not root:
        return []
    base = Path(root)
    if not base.exists():
        return []
    authors: set[str] = set()
    for rel in paths[:8]:
        try:
            proc = subprocess.run(
                ["git", "blame", "-w", "--line-porcelain", "--", rel],
                cwd=base,
                capture_output=True,
                text=True,
                timeout=4,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if proc.returncode != 0:
            continue
        for line in proc.stdout.splitlines():
            if line.startswith("author "):
                authors.add(line[len("author ") :])
    return sorted(authors)


def blast_radius(files: list[str], codeowners: str, transaction: dict, blame_root: str | None) -> dict:
    services = []
    if any("payment" in path for path in files):
        services.append("payments")
    owners = owners_for_paths(codeowners, files)
    impact = "limited"
    if transaction.get("flagged"):
        impact = "payment routing change"
    elif services:
        impact = "payments code"
    return {
        "services": services,
        "files": files,
        "owners": sorted({item["owner"] for item in owners}),
        "reviewer_invites": owners,
        "blame_authors": git_blame_authors(blame_root, files),
        "impact": impact,
    }
