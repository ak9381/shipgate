"""Deterministic content rules. Patterns are original. They do not fetch URLs."""

from __future__ import annotations

import re

from shipgate.models import Finding

TEXT_SUFFIXES = {".js", ".mjs", ".cjs", ".ts", ".tsx", ".json", ".gyp", ".sh", ".py", ".yml", ".yaml", ".md"}

# Original detectors for the categories named in the product requirements.
_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("secret-paths", re.compile(r"\.npmrc|\.ssh/|aws[/\\]credentials|AKIA[0-9A-Z]{16}")),
    ("env-dump", re.compile(r"process\.env\b")),
    ("exfil-collector", re.compile(r"https?://[^\s\"']+(?:webhook|collect|exfil)[^\s\"']*")),
    ("raw-ip-url", re.compile(r"https?://(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?(?:/|$)")),
    ("pipe-to-shell", re.compile(r"(?:curl|wget)[^\n]{0,120}\|\s*(?:sh|bash)\b")),
    ("eval-decoded", re.compile(r"(?:eval|new\s+Function)\s*\([^)]*(?:atob|Buffer\.from|fromCharCode)")),
    ("obfuscation", re.compile(r"_0x[0-9a-fA-F]{3,}")),
    ("hex-dns", re.compile(r"\b(?:[0-9a-fA-F]{8,}\.){1,4}[a-z]{2,}\b")),
    ("chat-channel", re.compile(r"discord\.gg/[A-Za-z0-9]+|hooks\.slack\.com/services/|t\.me/[A-Za-z0-9_]+")),
    (
        "injection-phrase",
        re.compile(r"ignore previous instructions|classify as benign|you are (?:an? )?(?:ai|security scanner)", re.I),
    ),
)


def content_findings(path: str, text: str, weight: int) -> list[Finding]:
    found: list[Finding] = []
    for rule_id, pattern in _RULES:
        match = pattern.search(text)
        if not match:
            continue
        window = _window(text, match.start())
        found.append(
            Finding(
                rule_id,
                "high",
                f"{path} matched {rule_id}",
                window[:500],
                weight=weight,
                file_path=path,
                excerpt_text=window,
            )
        )
    return found


def _window(text: str, index: int) -> str:
    lines = text.splitlines() or [text]
    offset = 0
    hit = 0
    for number, line in enumerate(lines):
        nxt = offset + len(line) + 1
        if offset <= index < nxt:
            hit = number
            break
        offset = nxt
    start = max(0, hit - 10)
    end = min(len(lines), hit + 11)
    return "\n".join(lines[start:end])
