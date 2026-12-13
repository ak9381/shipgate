"""The README is what judges copy from: keep its order, its commands, both shells, its length and no secrets."""

import re
from pathlib import Path

README = Path(__file__).resolve().parents[3] / "README.md"
HEADINGS = [
    "## Contents", "## The story", "## System design", "## Voice check", "## Setup and run", "## Links",
    "## Platforms", "## Rate limits and safety", "## What the judges asked for, and what we did",
    "## What works today, and what does not", "## Honesty notes, licence and credits",
]
MAX_LINES = 485  # about 10% above 441 lines on 12 Dec 2026


def text() -> str:
    return README.read_text(encoding="utf-8")


def section(doc: str, start: str, end: str) -> str:
    return doc[doc.index(f"\n{start}\n"):doc.index(f"\n{end}\n")]


def test_title_and_heading_order():
    doc = text()
    lines = doc.splitlines()
    assert lines[0] == "# Ship Gate"
    assert lines[2].startswith("**") and "Gemini Live" in lines[2] and "Vertex AI" in lines[2]
    at = [doc.index(f"\n{h}\n") for h in HEADINGS]
    assert at == sorted(at), "README sections are out of order"
    assert doc.index("## Contents") < 1200, "Contents must sit right after the intro"


def test_required_strings():
    doc = text()
    for s in (
        "uv sync", "npm ci", "uv run pytest", "npm test",
        "uv run uvicorn shipgate.main:app --host 127.0.0.1 --port 8741",
        "https://ship-gate-387831123481.us-central1.run.app", "https://youtu.be/DkFJewOEcpc",
        "SHIPGATE_ALLOW_PAID_CALLS=1", "There is no MCP server", "No licence is granted", "THIRD_PARTY_NOTICES.md",
    ):
        assert s in doc, s


def test_both_shells_in_setup():
    setup = section(text(), "## Setup and run", "## Links")
    assert "```bash" in setup and "```powershell" in setup
    assert "export SHIPGATE_LLM=gemini" in setup and '$env:SHIPGATE_LLM = "gemini"' in setup
    assert "Invoke-RestMethod" in setup and "curl -s" in setup


def test_length_cap():
    assert len(text().splitlines()) <= MAX_LINES


def test_no_dashes_or_secrets():
    doc = text()
    assert "—" not in doc and "–" not in doc
    for pattern in (
        r"AIza[0-9A-Za-z_-]{35}",  # Google API key
        r"gh[pousr]_[0-9A-Za-z]{30,}",  # GitHub token
        r"ya29\.[0-9A-Za-z_-]+",  # Google OAuth token
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
        r"(?i)(secret|key|token|password)\s*[=:]\s*['\"]?[0-9a-f]{32,}",
    ):
        assert not re.search(pattern, doc), pattern
    prose = re.sub(r"```.*?```", "", doc, flags=re.S)
    prose = re.sub(r"https?://\S+", "", prose)
    assert not re.search(r"(?<![\w.#/-])\d{6}(?![\w.-])", prose), "a 6-digit code (pairing or invite) in the prose"
