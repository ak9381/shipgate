"""Numbered excerpt bundles and citation checks.

Citations look like [E1:3]. A bare [3] is not an excerpt citation.
"""

from __future__ import annotations

import json
import re
import secrets

from shipgate.models import Finding

MAX_CHARS = 8000
CITE_RE = re.compile(r"\[(E\d+):(\d+)\]")
BARE_RE = re.compile(r"\[(\d+)\]")
LINE_RE = re.compile(r"^\[(E\d+):(\d+)\] (.*)$", re.M)
END_RE = re.compile(r"^<<END_PKG_DATA nonce=[0-9a-f]+>>$", re.M)
# Policy, not a measurement: one tool excerpt adds at most this many characters to the prompt.
EXCERPT_MAX_CHARS = 2000


def _wrap(text: str, width: int = 300) -> list[str]:
    if len(text) <= width:
        return [text]
    return [text[i : i + width] for i in range(0, len(text), width)]


def _escape_fence(text: str) -> str:
    return re.sub(r"PKG_DATA", "PKG-DATA-ESCAPED", text, flags=re.I)


def numbered_lines(excerpt_id: str, text: str, numbers: list[int], width: int = 300) -> str:
    """Cited source lines as `[E1:n] text`, n being the real line number in the file.

    Long lines are clipped, not wrapped, so the number stays the file's own line.
    """
    lines = text.split("\n")
    out = []
    for number in numbers:
        if not 1 <= number <= len(lines):
            continue
        raw = _escape_fence(lines[number - 1].rstrip())
        if len(raw) > width:
            raw = raw[:width] + f"… [line is {len(lines[number - 1]):,} chars]"
        out.append(f"[{excerpt_id}:{number}] {raw or '(blank)'}")
    return "\n".join(out)


def _prenumbered(text: str) -> list[tuple[int, str]]:
    """Lines already numbered as [E<n>:<line>] text, or [] when the text is not in that form."""
    rows = []
    for raw in text.splitlines():
        match = LINE_RE.match(raw)
        if not match:
            return []
        rows.append((int(match.group(2)), match.group(3)))
    return rows


def _excerpt_blocks(first: int, excerpts) -> list[str]:
    """Each (title, text) as the next E<n> excerpt: the title is line 1, the escaped text follows, capped."""
    blocks = []
    for offset, (title, text) in enumerate(excerpts):
        rows, size = [], 0
        for number, line in enumerate([str(title), *str(text).splitlines()], 1):
            row = f"[E{first + offset}:{number}] {_escape_fence(line)[:300]}"
            size += len(row) + 1
            if size > EXCERPT_MAX_CHARS:
                rows.append(f"[E{first + offset}:{number}] [excerpt cut at {EXCERPT_MAX_CHARS} chars]")
                break
            rows.append(row)
        blocks.append("\n".join(rows))
    return blocks


def add_excerpts(evidence_text: str, excerpts) -> tuple[str, list[str]]:
    """(bundle, new ids): tool results as the next E<n> excerpts inside the bundle's own nonce fence.

    Package text is escaped, so the only closing fence line is the real one. A bundle with no closing line (cut at
    MAX_CHARS) is returned unchanged: the new lines are missing, citations to them fail, and the gate holds."""
    ends = list(END_RE.finditer(evidence_text))
    if not excerpts or not ends:
        return evidence_text, []
    first = max((int(n) for n in re.findall(r"\[E(\d+):\d+\]", evidence_text)), default=0) + 1
    blocks = _excerpt_blocks(first, excerpts)
    at = ends[-1].start()
    return evidence_text[:at] + "\n\n".join(blocks) + "\n" + evidence_text[at:], [f"E{first + i}" for i in range(len(blocks))]


def build_bundle(header: str, findings: list[Finding], untrusted: dict, excerpts=()) -> tuple[str, str, list[Finding]]:
    nonce = secrets.token_hex(16)
    numbered = list(findings)
    blocks: list[str] = []
    excerpt_index = 1
    manifest_lines = [f"gate {header}"]
    code_blocks: list[tuple[Finding, str]] = []
    for finding in numbered:
        if finding.excerpt_text:
            code_blocks.append((finding, finding.excerpt_text))
        else:
            manifest_lines.append(f"{finding.rule_id} {finding.severity} {finding.summary}")
    manifest_id = f"E{excerpt_index}"
    excerpt_index += 1
    manifest_rendered: list[str] = []
    line_no = 1
    manifest_line_for_summary: dict[int, int] = {}
    summary_cursor = 0
    for raw in manifest_lines:
        for piece in _wrap(_escape_fence(raw)):
            manifest_rendered.append(f"[{manifest_id}:{line_no}] {piece}")
            if summary_cursor > 0:
                manifest_line_for_summary[summary_cursor] = line_no
            line_no += 1
        summary_cursor += 1
    summary_index = 0
    for finding in numbered:
        if finding.excerpt_text:
            continue
        summary_index += 1
        finding.excerpt_id = manifest_id
        finding.line = manifest_line_for_summary.get(summary_index, 1)
    blocks.append("\n".join(manifest_rendered))
    for finding, text in sorted(code_blocks, key=lambda item: -item[0].weight):
        excerpt_id = f"E{excerpt_index}"
        excerpt_index += 1
        rendered = []
        line_no = 1
        first_line = 1
        prenumbered = _prenumbered(text)
        if prenumbered:
            # A check's own excerpt keeps the file's line numbers under this bundle's E-id.
            rendered = [f"[{excerpt_id}:{number}] {_escape_fence(body)}" for number, body in prenumbered]
            finding.excerpt_id = excerpt_id
            finding.line = prenumbered[0][0]
            blocks.append("\n".join(rendered))
            continue
        for raw in _escape_fence(text).splitlines() or [text]:
            for piece in _wrap(raw):
                rendered.append(f"[{excerpt_id}:{line_no}] {piece}")
                if line_no == 1:
                    first_line = 1
                line_no += 1
        finding.excerpt_id = excerpt_id
        finding.line = first_line
        blocks.append("\n".join(rendered))
    blocks.extend(_excerpt_blocks(excerpt_index, excerpts))
    raw_data = json.dumps(untrusted, sort_keys=True, default=str)
    if len(raw_data) > 2000:
        raw_data = raw_data[:2000] + "…[data truncated]"
    fence = (
        f"<<PKG_DATA nonce={nonce}>>\n"
        + "\n\n".join(blocks)
        + f"\n{_escape_fence(raw_data)}\n"
        + f"<<END_PKG_DATA nonce={nonce}>>"
    )
    if len(fence) > MAX_CHARS:
        fence = fence[: MAX_CHARS - 40] + "\n[bundle truncated to 8000 chars]"
        fence = fence[:MAX_CHARS]
    return fence, nonce, numbered


def validate_citations(evidence_text: str, verdict: str) -> tuple[bool, list[str]]:
    if BARE_RE.search(verdict):
        return False, ["bare [N] citation does not point at an excerpt line"]
    cites = CITE_RE.findall(verdict)
    if not cites:
        return False, ["verdict has no excerpt citations"]
    present = {(match.group(1), int(match.group(2))): match.group(3) for match in LINE_RE.finditer(evidence_text)}
    missing = []
    for excerpt_id, line in cites:
        key = (excerpt_id, int(line))
        text = present.get(key)
        if text is None or text not in evidence_text:
            missing.append(f"{excerpt_id}:{line}")
    if missing:
        return False, ["cited excerpt text is not in the bundle: " + ", ".join(missing)]
    return True, []


def deterministic_verdict(route: str, findings: list[Finding]) -> str:
    cites = []
    for item in findings:
        if item.excerpt_id and item.line:
            cites.append(f"[{item.excerpt_id}:{item.line}]")
    if not cites:
        cites = ["[E1:1]"]
    joined = " ".join(cites)
    if route == "clear":
        return f"Verdict: allow. No holding findings {joined}."
    if route == "block":
        return f"Verdict: block. A hard rule failed {joined}."
    return f"Verdict: hold. A person on the phone has to decide {joined}."
