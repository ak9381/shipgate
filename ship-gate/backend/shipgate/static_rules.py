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


# Install-code behaviour (check 8). Each signal names what was found, the measured value, and one cited line.
# Nothing here runs or fetches the code. It reads text only.

REGISTRY_HOSTS = {
    "registry.npmjs.org",
    "registry.yarnpkg.com",
    "pypi.org",
    "files.pythonhosted.org",
    "repo1.maven.org",
    "repo.maven.apache.org",
    "proxy.golang.org",
    "crates.io",
    "static.crates.io",
}
LONG_LINE = 1000
ENTROPY_MIN_LEN = 100
ENTROPY_BITS = 5.0
# A string where at least 1 in 20 characters is a space reads as prose, not a packed payload.
PROSE_SPACE_RATIO = 1 / 20
BASE64_RUN = re.compile(r"[A-Za-z0-9+/]{200,}={0,2}")
HEX_IDENT = re.compile(r"\b_0x[0-9a-fA-F]{3,}\b")
HEX_ESCAPE = re.compile(r"\\x[0-9a-fA-F]{2}")
EVAL_DECODED = re.compile(
    r"\b(?:eval|Function|exec)\s*\(\s*[^;\n]{0,80}?(?:atob|Buffer\.from|fromCharCode|decodeURIComponent|unescape|b64decode)"
)
URL = re.compile(r"https?://([A-Za-z0-9.-]+)(?::\d+)?([^\s\"'`)]*)")
NET_CALL = re.compile(
    r"\b(?:https?\.(?:get|request)|http2\.connect|fetch|axios(?:\.\w+)?|net\.connect|tls\.connect|dns\.(?:lookup|resolve\w*)"
    r"|requests\.(?:get|post|put|request)|urllib\.request\.urlopen|urlopen|WebSocket)\s*\("
)
PROC_NAMES = "exec|execSync|execFile|execFileSync|spawn|spawnSync|fork"
PY_PROC = re.compile(r"\b(?:subprocess\.(?:run|call|Popen|check_output|check_call)|os\.system|os\.popen)\s*\(")
FILE_WRITE = re.compile(
    r"\b\w+\.(writeFileSync|writeFile|appendFileSync|appendFile|createWriteStream|chmodSync|chmod|renameSync|rename"
    r"|copyFileSync|linkSync|symlinkSync)\s*\("
)
ENV_REF = re.compile(r"process\.env\b|os\.environ\b|os\.getenv\b")

# Secret send: an install script that reads a secret-like env key (or dumps the whole environment)
# and also reaches out. One plain sentence for the phone; the signal cites both lines.
SECRET_SEND = "It reads a secret and tries to send data while it installs."
# Same key shapes the sandbox treats as secrets (ship-gate/sandbox/parsers.py SECRET_KEY).
SECRET_ENV = re.compile(
    r"^(?:AWS_|AZURE_|GCP_|GOOGLE_APPLICATION_CREDENTIALS|ACTIONS_ID_TOKEN|ACTIONS_RUNTIME_TOKEN|NPM_TOKEN|NODE_AUTH_TOKEN|GITHUB_TOKEN|GH_TOKEN)"
    r"|(?:TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIALS?|PRIVATE_KEY|API_KEY|APIKEY|ACCESS_KEY|_KEY)(?:_|$)",
    re.I,
)
# Reading every key at once, as a dump. A spread into a child's env ({...process.env}) is not a dump.
ENV_DUMP = re.compile(
    r"(?:JSON\.stringify|Object\.(?:keys|entries|values|assign)|json\.dumps|dict)\s*\(\s*(?:\{\s*\}\s*,\s*)?(?:process\.env|os\.environ)\b"
    r"|\bin\s+process\.env\b|os\.environ\.items\s*\("
)
# Outbound calls the NET_CALL list misses: require('net').connect(...), createConnection, raw sockets.
NET_REQUIRE_CALL = re.compile(
    r"require\(\s*['\"](?:node:)?(?:net|tls|http|https|http2|dgram)['\"]\s*\)\s*\.\s*(?:connect|createConnection|request|get|createSocket)\s*\("
    r"|\b(?:net|tls)\.createConnection\s*\(|\bnew\s+WebSocket\s*\(|\bsocket\.socket\s*\("
)
SHELL_NET = re.compile(r"\b(?:curl|wget|nc|ncat)\b")
# Hosts a genuine install script fetches its own binary from. A request there is not "sending data out".
BINARY_HOSTS = REGISTRY_HOSTS | {"github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com", "codeload.github.com"}
HOST_KEY = re.compile(r"\b(?:host|hostname)\s*:\s*['\"]([A-Za-z0-9.-]+)['\"]")


def _lex(text: str, python: bool) -> str:
    """Return a kind per char: c code, s string, x comment. Small and forgiving, not a full parser."""
    n = len(text)
    kind = ["c"] * n
    stack: list[int] = []
    depth = 0
    state = "code"
    prev = ""
    i = 0

    def mark(a: int, b: int, k: str) -> None:
        for j in range(a, min(b, n)):
            kind[j] = k

    while i < n:
        c = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if state == "tpl":
            if c == "\\":
                mark(i, i + 2, "s")
                i += 2
                continue
            if c == "`":
                kind[i] = "s"
                state = "code"
                prev = "`"
                i += 1
                continue
            if c == "$" and nxt == "{":
                mark(i, i + 2, "s")
                stack.append(depth)
                depth = 0
                state = "code"
                i += 2
                continue
            kind[i] = "s"
            i += 1
            continue
        if (python and c == "#") or (not python and c == "/" and nxt == "/"):
            end = text.find("\n", i)
            end = n if end < 0 else end
            mark(i, end, "x")
            i = end
            continue
        if not python and c == "/" and nxt == "*":
            end = text.find("*/", i + 2)
            end = n if end < 0 else end + 2
            mark(i, end, "x")
            i = end
            continue
        if c in "\"'":
            triple = python and text[i : i + 3] == c * 3
            quote = c * 3 if triple else c
            j = i + len(quote)
            while j < n:
                if text[j] == "\\":
                    j += 2
                    continue
                if text.startswith(quote, j):
                    j += len(quote)
                    break
                if text[j] == "\n" and not triple:
                    break
                j += 1
            mark(i, j, "s")
            prev = c
            i = j
            continue
        if c == "`" and not python:
            kind[i] = "s"
            state = "tpl"
            i += 1
            continue
        if not python and c == "/" and (prev == "" or prev in "(,=:[!&|?{};+-*%<>~^"):
            j = i + 1
            in_class = False
            while j < n and text[j] != "\n":
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == "[":
                    in_class = True
                elif text[j] == "]":
                    in_class = False
                elif text[j] == "/" and not in_class:
                    j += 1
                    break
                j += 1
            mark(i, j, "s")
            prev = "/"
            i = j
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            if depth == 0 and stack:
                kind[i] = "s"
                depth = stack.pop()
                state = "tpl"
                i += 1
                continue
            depth -= 1
        if not c.isspace():
            prev = c
        i += 1
    return "".join(kind)


def _entropy(text: str) -> float:
    import math
    from collections import Counter

    if not text:
        return 0.0
    counts = Counter(text)
    total = len(text)
    return -sum(count / total * math.log2(count / total) for count in counts.values())


class _Source:
    def __init__(self, text: str, path: str) -> None:
        self.text = text
        self.python = path.endswith(".py") or (not path and ("os.environ" in text or "os.getenv" in text) and "process." not in text)
        self.kind = _lex(text, self.python)
        self.code = "".join(ch if k == "c" or ch == "\n" else " " for ch, k in zip(text, self.kind))
        self.starts = [0] + [i + 1 for i, ch in enumerate(text) if ch == "\n"]
        self.lines = text.split("\n")

    def line_of(self, pos: int) -> int:
        from bisect import bisect_right

        return bisect_right(self.starts, pos)

    def args(self, open_paren: int) -> tuple[int, int]:
        """Span inside the call parentheses, matched on code chars only."""
        level = 0
        for j in range(open_paren, min(len(self.code), open_paren + 3000)):
            ch = self.code[j]
            if ch == "(":
                level += 1
            elif ch == ")":
                level -= 1
                if level == 0:
                    return open_paren + 1, j
        return open_paren + 1, min(len(self.text), open_paren + 300)

    def first_args(self, start: int, end: int) -> list[str]:
        out, level, last = [], 0, start
        for j in range(start, end):
            ch = self.code[j]
            if ch in "([{":
                level += 1
            elif ch in ")]}":
                level -= 1
            elif ch == "," and level == 0:
                out.append(self.text[last:j].strip())
                last = j + 1
        out.append(self.text[last:end].strip())
        return [item for item in out if item]

    def is_param(self, ident: str) -> bool:
        pattern = r"function\s*[\w$]*\s*\(([^)]*)\)|\(([^()]*)\)\s*=>"
        for match in re.finditer(pattern, self.code):
            params = match.group(1) if match.group(1) is not None else match.group(2)
            if re.search(r"(?<![\w$])" + re.escape(ident) + r"(?![\w$])", params or ""):
                return True
        return False

    def definition(self, ident: str) -> tuple[int, str] | None:
        pattern = re.compile(r"(?:\b(?:var|let|const)\s+)?\b" + re.escape(ident) + r"\s*=(?![=>])\s*([^;\n]+)")
        for match in pattern.finditer(self.code):
            if match.start() > 0 and self.code[match.start() - 1] == ".":
                continue
            line = self.line_of(match.start())
            # The code mask blanks strings, so take the real text from "=" to the end of the line.
            begin = self.code.index("=", match.start()) + 1
            end = self.text.find("\n", begin)
            rhs = self.text[begin : end if end >= 0 else len(self.text)].strip().rstrip(";")
            return line, rhs
        return None


def _clip(text: str, limit: int = 70) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _signal(kind: str, detail: str, line: int, **extra) -> dict:
    return {"kind": kind, "detail": detail, "evidence": f"[E1:{line}]", "line": line, **extra}


def _env_reads(src: _Source) -> tuple[list[dict], dict[str, str]]:
    """Signals per line, plus tainted local names mapped to the env name they hold."""
    by_line: dict[int, list[str]] = {}
    whole: dict[int, str] = {}
    tainted: dict[str, str] = {}
    code, text = src.code, src.text
    for match in re.finditer(r"process\.env\.([A-Za-z_]\w*)", code):
        by_line.setdefault(src.line_of(match.start()), []).append(match.group(1))
    for match in re.finditer(r"(?:process\.env|os\.environ)\s*\[\s*(['\"])([^'\"\n]+)\1\s*\]", text):
        if src.kind[match.start()] == "c":
            by_line.setdefault(src.line_of(match.start()), []).append(match.group(2))
    for match in re.finditer(r"(?:os\.environ\.get|os\.getenv)\s*\(\s*(['\"])([^'\"\n]+)\1", text):
        if src.kind[match.start()] == "c":
            by_line.setdefault(src.line_of(match.start()), []).append(match.group(2))
    for match in re.finditer(r"\{([^{}]*)\}\s*=\s*process\.env\b", code):
        names = []
        for part in match.group(1).split(","):
            name = part.split("=")[0].split(":")[0].strip()
            local = part.split("=")[0].split(":")[-1].strip()
            if re.fullmatch(r"[A-Za-z_]\w*", name or ""):
                names.append(name)
                tainted[local] = name
        by_line.setdefault(src.line_of(match.start()), []).extend(names)
    for match in re.finditer(r"\.\.\.\s*(?:process\.env|os\.environ)\b", code):
        whole[src.line_of(match.start())] = "copies the whole environment"
    for match in re.finditer(r"(?:process\.env|os\.environ)\b(?!\s*[.\[])", code):
        # Bare use, as in JSON.stringify(process.env). Spread and destructuring are handled above.
        line = src.line_of(match.start())
        before = code[max(0, match.start() - 40) : match.start()]
        if line in whole or re.search(r"\.\.\.\s*$|\}\s*=\s*$", before):
            continue
        whole[line] = "uses the whole environment"
    for match in re.finditer(r"\b(?:var|let|const)?\s*\b([A-Za-z_]\w*)\s*=(?![=>])([^;\n]*)", code):
        rhs = match.group(2)
        if not ENV_REF.search(rhs) or src.line_of(match.start()) not in by_line and src.line_of(match.start()) not in whole:
            continue
        local = match.group(1)
        names = by_line.get(src.line_of(match.start())) or ["whole environment"]
        tainted.setdefault(local, names[0])
    signals = []
    for line in sorted(set(by_line) | set(whole)):
        names = list(dict.fromkeys(by_line.get(line, [])))
        parts = []
        if names:
            parts.append("reads " + ", ".join(names))
        if line in whole:
            holder = [local for local, name in tainted.items() if name == "whole environment" and src.definition(local) and src.definition(local)[0] == line]
            parts.append(whole[line] + (f" into {holder[0]}" if holder else ""))
        signals.append(_signal("env read", "; ".join(parts), line, value=names or ["*"]))
    return signals, tainted


def _idents(text: str) -> set[str]:
    return set(re.findall(r"(?<![\w.$])([A-Za-z_$][\w$]*)", text))


def analyse_install_code(text: str, path: str = "") -> dict:
    """Specific signals for an install script: obfuscation, env reads, network, child processes, file writes."""
    src = _Source(text, path)
    signals: list[dict] = []

    # Obfuscation. Only real measured evidence, never a single API name.
    if src.lines:
        longest = max(range(len(src.lines)), key=lambda i: len(src.lines[i]))
        size = len(src.lines[longest])
        if size >= LONG_LINE:
            signals.append(
                _signal("obfuscation", f"longest line is {size:,} chars (packed or minified code)", longest + 1, measure="longest line", value=size)
            )
    strings = [(m.start(), m.group(0)) for m in re.finditer(r"s+", src.kind)]
    best = None
    for start, run in strings:
        body = text[start : start + len(run)].strip("'\"`")
        if len(body) >= ENTROPY_MIN_LEN:
            if body.count(" ") / len(body) >= PROSE_SPACE_RATIO:
                continue  # prose (a banner, a message) has spaces; packed payloads do not
            bits = _entropy(body)
            if bits >= ENTROPY_BITS and (best is None or bits > best[0]):
                best = (bits, len(body), start)
    if best:
        signals.append(
            _signal(
                "obfuscation",
                f"string of {best[1]:,} chars has entropy {best[0]:.1f} bits/char (random-looking data)",
                src.line_of(best[2]),
                measure="entropy",
                value=round(best[0], 2),
            )
        )
    blob = next((m for m in BASE64_RUN.finditer(text) if src.kind[m.start()] == "s"), None)
    if blob:
        signals.append(
            _signal("obfuscation", f"base64-like blob of {len(blob.group(0)):,} chars", src.line_of(blob.start()), measure="base64 blob", value=len(blob.group(0)))
        )
    evaled = EVAL_DECODED.search(src.code) or next(
        (m for m in EVAL_DECODED.finditer(text) if src.kind[m.start()] == "c"), None
    )
    if evaled:
        signals.append(
            _signal("obfuscation", "eval runs decoded data: " + _clip(src.lines[src.line_of(evaled.start()) - 1], 50), src.line_of(evaled.start()), measure="eval decoded", value=1, suspicious=True)
        )
    hexed = HEX_IDENT.findall(src.code)
    escapes = HEX_ESCAPE.findall(text)
    if len(hexed) >= 3 or len(escapes) >= 10:
        first = HEX_IDENT.search(src.code) or HEX_ESCAPE.search(text)
        count = len(hexed) if len(hexed) >= 3 else len(escapes)
        label = "hex-named identifiers like _0x1a2b" if len(hexed) >= 3 else "hex-escaped characters"
        signals.append(
            _signal("obfuscation", f"{count} {label}", src.line_of(first.start()), measure="hex identifiers" if len(hexed) >= 3 else "hex escapes", value=count)
        )

    env_signals, tainted = _env_reads(src)
    signals.extend(env_signals)

    # Child processes.
    aliases = {"child_process"}
    named: set[str] = set()
    for match in re.finditer(r"(?:var|let|const)\s+([A-Za-z_$][\w$]*)\s*=\s*require\(\s*['\"](?:node:)?child_process['\"]\s*\)", text):
        if src.kind[match.start()] == "c":
            aliases.add(match.group(1))
    for match in re.finditer(r"\{([^}]*)\}\s*=\s*require\(\s*['\"](?:node:)?child_process['\"]\s*\)", text):
        if src.kind[match.start()] == "c":
            named.update(part.split(":")[-1].strip() for part in match.group(1).split(","))
    proc_re = re.compile(
        r"(?:\b(?:" + "|".join(re.escape(a) for a in aliases) + r")\.(?:" + PROC_NAMES + r")"
        + r"|require\(\s*\)\.(?:" + PROC_NAMES + r")"
        + (r"|(?<![\w.])(?:" + "|".join(re.escape(n) for n in named if n) + r")" if any(named) else "")
        + r")\s*\("
    )
    calls = list(proc_re.finditer(src.code)) + list(PY_PROC.finditer(src.code))
    shell_urls: list[tuple[int, str]] = []
    for match in sorted(calls, key=lambda m: m.start()):
        start, end = src.args(match.end() - 1)
        parts = src.first_args(start, end)
        if not parts:
            continue
        head = parts[0]
        command = head.strip("'\"`") if head[:1] in "'\"`" else head
        if len(parts) > 1 and parts[1].startswith("[") and head[:1] in "'\"":
            command += " " + " ".join(re.findall(r"['\"]([^'\"]*)['\"]", parts[1]))
        window = src.code[start:end]
        gets_env = any(re.search(r"(?<![\w.])" + re.escape(name) + r"(?!\w)", window) for name, held in tainted.items() if held == "whole environment")
        literal = head[:1] in "'\"`"
        detail = ("runs `" + _clip(command, 60) + "`") if literal else ("runs a command built in code: " + _clip(command, 40))
        if gets_env:
            detail += ", with the copied environment"
        if re.match(r"(?:npm|yarn|pnpm) (?:install|add|i)\b|pip3? install\b", command):
            detail += " (contacts the configured package registry)"
        line = src.line_of(match.start())
        signals.append(_signal("child process", detail, line, value=_clip(command, 80)))
        for url in URL.finditer(head):
            shell_urls.append((line, url.group(1).lower()))

    # Network. Hosts come from URL literals the request uses, directly or through one assignment.
    platform = bool(re.search(r"process\.platform|os\.arch\(|platform\.machine\(|sys\.platform", src.code))
    seen_urls: set[int] = set()
    net_signals: list[dict] = []
    exfil: list[dict] = []
    net_matches = list(NET_CALL.finditer(src.code))
    net_matches += [m for m in NET_REQUIRE_CALL.finditer(text) if src.kind[m.start()] == "c"]
    for match in sorted(net_matches, key=lambda m: m.start()):
        before = src.code[max(0, match.start() - 12) : match.start()]
        if re.search(r"function\s*$", before):
            continue
        start, end = src.args(match.end() - 1)
        first = src.first_args(start, end)
        args = first[0] if first else ""
        lines_used = [(src.line_of(match.start()), args)]
        for extra in first[1:]:
            # Request options, body or keyword data, as in fetch(url, {body: ...}). Callbacks are skipped.
            if "=>" not in extra and "function" not in extra:
                lines_used.append((src.line_of(match.start()), extra))
        for ident in _idents(" ".join(chunk for _l, chunk in lines_used)):
            found = src.definition(ident)
            if found and found[0] != src.line_of(match.start()):
                lines_used.append(found)
        hosts: list[tuple[int, str, str]] = []
        for line, chunk in lines_used:
            for url in URL.finditer(chunk):
                hosts.append((line, url.group(1).lower(), chunk))
        if not hosts:
            # No URL literal: an options object ({host: 'x'}) or a bare host argument, as in net.connect(443, 'x').
            for line, chunk in lines_used:
                for found in HOST_KEY.finditer(chunk):
                    hosts.append((line, found.group(1).lower(), chunk))
            for item in first[1:2] if not hosts else []:
                bare = re.fullmatch(r"['\"]([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)['\"]", item.strip())
                if bare:
                    hosts.append((src.line_of(match.start()), bare.group(1).lower(), item))
        env_names = []
        for _line, chunk in lines_used:
            for m in re.finditer(r"process\.env\.([A-Za-z_]\w*)|os\.environ\[['\"]([^'\"]+)|os\.getenv\(['\"]([^'\"]+)", chunk):
                env_names.append(next(g for g in m.groups() if g))
            for name, held in tainted.items():
                if re.search(r"(?<![\w.])" + re.escape(name) + r"(?!\w)", chunk):
                    env_names.append(held)
            if not env_names and ENV_REF.search(chunk):
                env_names.append("environment values")
        call_line = src.line_of(match.start())
        if env_names:
            names = ", ".join(dict.fromkeys(env_names))
            targets = sorted({host for _l, host, _p in hosts}) or ["a host computed at run time"]
            off_registry = [host for host in targets if host not in REGISTRY_HOSTS]
            detail = f"sends {names} to {', '.join(targets)}"
            if off_registry:
                exfil.append(_signal("env exfil", detail, call_line, value=targets, names=list(dict.fromkeys(env_names)), suspicious=True))
            else:
                net_signals.append(_signal("network", detail, call_line, value=targets))
            continue
        if "headers.location" in args or "headers['location']" in args or 'headers["location"]' in args:
            net_signals.append(_signal("network", "follows HTTP redirects to whatever host the server names", call_line, value=[]))
            continue
        if not hosts:
            if not env_names:
                net_signals.append(_signal("network", "makes a request to a host computed at run time: " + _clip(args, 40), call_line, value=[]))
            continue
        for line, host, url_path in hosts:
            if line in seen_urls:
                continue
            seen_urls.add(line)
            via = match.group(0).rstrip("( ")
            if ".tgz" in url_path:  # url_path is the source chunk that holds the URL
                what = "the .tgz package for this platform" if platform else "a .tgz package"
                detail = f"downloads {what} from {host} ({via})"
            elif re.search(r"\bbody\b|method\s*:\s*['\"]?(?:POST|PUT)|\.(?:post|put)\b|\bdata\s*=", match.group(0) + text[start:end]):
                detail = f"sends data to {host} ({via})"
            else:
                detail = f"requests {host} ({via})"
            net_signals.append(_signal("network", detail, line, value=[host]))
    for line, host in shell_urls:
        net_signals.append(_signal("network", f"child command contacts {host}", line, value=[host]))
    signals.extend(exfil)
    signals.extend(net_signals)
    send = _secret_send(src, env_signals, exfil, net_signals, signals)
    if send:
        signals.insert(0, send)

    # File writes.
    executable = False
    for match in FILE_WRITE.finditer(src.code):
        start, end = src.args(match.end() - 1)
        parts = src.first_args(start, end)
        if not parts:
            continue
        target = parts[0]
        op = match.group(1)
        note = ""
        if re.fullmatch(r"[A-Za-z_$][\w$]*", target) and not src.is_param(target):
            found = src.definition(target)
            if found and "=" not in found[1][:1]:
                note = f" (= {_clip(found[1], 50)})"
        if op.startswith("chmod") and len(parts) > 1:
            mode = parts[1].strip()
            value = int(mode, 0) if re.fullmatch(r"0o[0-7]+|\d+", mode) else None
            if value is None and re.fullmatch(r"['\"]?[0-7]{3,4}['\"]?", mode):
                value = int(mode.strip("'\""), 8)
            if value is not None and value & 0o111:
                executable = True
                note += f" to {oct(value)} (executable)"
        if op.startswith(("rename", "link", "symlink", "copyFile")) and len(parts) > 1:
            note += " -> " + _clip(parts[1], 40)
        signals.append(_signal("file write", f"{op} {_clip(target, 50)}{note}", src.line_of(match.start()), value=_clip(target, 80)))
    for match in re.finditer(r"\bopen\s*\(([^)\n]*),\s*['\"]([wa]b?\+?)['\"]", text if src.python else ""):
        if src.kind[match.start()] == "c":
            signals.append(_signal("file write", f"open({_clip(match.group(1), 50)}, '{match.group(2)}')", src.line_of(match.start()), value=_clip(match.group(1), 80)))

    # Integrity check: worth showing because it is why a download is less risky.
    for match in re.finditer(r"createHash\s*\(\s*['\"](\w+)['\"]|hashlib\.(sha256|sha512)\s*\(", text):
        if src.kind[match.start()] != "c":
            continue
        line = src.line_of(match.start())
        after = "\n".join(src.lines[line - 1 : line + 6])
        algo = match.group(1) or match.group(2)
        if re.search(r"!==|!=", after) and re.search(r"\bthrow\b|\braise\b", after):
            signals.append(_signal("integrity", f"computes a {algo} of the bytes and refuses a mismatch", line, value=algo))
        else:
            signals.append(_signal("integrity", f"computes a {algo} hash", line, value=algo))

    # De-duplicate by evidence line and kind, keep order.
    unique: list[dict] = []
    keys: set[tuple[str, int, str]] = set()
    for item in signals:
        key = (item["kind"], item["line"], item["detail"])
        if key not in keys:
            keys.add(key)
            unique.append(item)
    signals = unique
    summary, why = _summary(signals, platform, executable)
    from shipgate.evidence import numbered_lines

    cited = sorted({item["line"] for item in signals})
    return {
        "signals": signals,
        "summary": summary,
        "why": why,
        "exfil": bool(exfil),
        "secret_send": bool(send),
        "excerpt": {"id": "E1", "path": path, "text": numbered_lines("E1", text, cited)},
    }


def _secret_send(src: _Source, env_signals: list[dict], exfil: list[dict], net_signals: list[dict], signals: list[dict]) -> dict | None:
    """One signal when the script reads a secret-like key (or dumps the environment) and also reaches out.

    Reaching the registry or GitHub for a download does not count: genuine packages fetch their own binary.
    """
    reads: list[tuple[int, str]] = []
    for item in env_signals:
        for name in item.get("value") or []:
            if name != "*" and SECRET_ENV.search(name):
                reads.append((item["line"], name))
    for match in ENV_DUMP.finditer(src.code):
        reads.append((src.line_of(match.start()), "the whole environment"))
    for item in exfil:
        for name in item.get("names") or []:
            if name in {"whole environment", "environment values"} or SECRET_ENV.search(name):
                reads.append((item["line"], "the whole environment" if name == "whole environment" else name))
    if not reads:
        return None
    sends: list[tuple[int, str]] = []
    for item in exfil + net_signals:
        hosts = [host for host in item.get("value") or [] if host and not host.startswith("a host computed")]
        if item["detail"].startswith("downloads") or (hosts and all(host in BINARY_HOSTS for host in hosts)):
            continue
        sends.append((item["line"], ", ".join(hosts) or "a host chosen at run time"))
    for item in signals:
        if item["kind"] == "child process" and SHELL_NET.search(str(item.get("value") or "")):
            url = URL.search(str(item.get("value") or ""))
            host = url.group(1).lower() if url else "a host chosen at run time"
            if host not in BINARY_HOSTS:
                sends.append((item["line"], host))
    if not sends:
        return None
    reads.sort()
    sends.sort()
    read_line, read_name = reads[0]
    send_line, send_host = sends[0]
    names = ", ".join(dict.fromkeys(name for _line, name in reads))
    detail = f"reads {names} (line {read_line}) and reaches {send_host} (line {send_line}) at install time"
    return _signal("secret send", detail, send_line, lines=sorted({read_line, send_line}), value=sorted({host for _l, host in sends}), names=list(dict.fromkeys(name for _l, name in reads)), suspicious=True)


def _summary(signals: list[dict], platform: bool, executable: bool) -> tuple[str, str]:
    kinds = {item["kind"] for item in signals}
    if "secret send" in kinds:
        return (
            SECRET_SEND,
            "A secret read at install time and sent out is how keys get stolen. A person must check it.",
        )
    obf = [item for item in signals if item["kind"] == "obfuscation"]
    risky = kinds - {"integrity"}
    exfil = [item for item in signals if item["kind"] == "env exfil"]
    if exfil:
        first = exfil[0]
        names = ", ".join(first.get("names") or ["environment values"])
        hosts = ", ".join(first["value"])
        return (
            _clip(f"Install script sends {names} to {hosts}.", 90),
            "It sends an environment value to a server that is not the registry. That is how tokens get stolen.",
        )
    evaled = [item for item in obf if item.get("measure") == "eval decoded"]
    if evaled:
        return (
            _clip(f"Install script runs eval on decoded data (line {evaled[0]['line']}).", 90),
            "It hides code and runs it at install time, so no one can read what it does.",
        )
    if obf:
        first = obf[0]
        return (
            _clip(f"Install script looks obfuscated: {first['detail']}.", 90),
            "Code that cannot be read cannot be reviewed, so a person must accept it.",
        )
    clean = " No obfuscation found."
    net = [item for item in signals if item["kind"] == "network"]
    hosts = sorted({host for item in net for host in item.get("value") or []})
    procs = [item for item in signals if item["kind"] == "child process"]
    piped = [item for item in procs if re.search(r"(?:curl|wget)\b.*\|\s*(?:sh|bash)\b", str(item["value"]))]
    if piped:
        where = f" from {hosts[0]}" if hosts else ""
        return (
            _clip(f"Install script pipes a download{where} into a shell.", 90),
            "It runs code fetched at install time that no one has read, so a person must accept it.",
        )
    if net:
        npm = bool(hosts) and all(host in {"registry.npmjs.org", "registry.yarnpkg.com"} for host in hosts)
        where = "npm" if npm else (", ".join(hosts[:2]) if hosts else "the network")
        if not any(item["detail"].startswith("downloads") for item in net):
            return _clip(f"Install script contacts {where}." + clean, 90), "Runs code at install time and reaches the network, so a person must accept it."
        if executable and platform:
            what = "its platform binary"
        elif executable:
            what = "an executable"
        else:
            what = "a package"
        fetched = "a binary" if executable else "files"
        return (
            _clip(f"Install script can download {what} from {where}." + clean, 90),
            f"Runs code at install time and fetches {fetched}, so a person must accept it.",
        )
    if procs:
        return _clip(f"Install script runs {procs[0]['value']}." + clean, 90), "Runs commands at install time, so a person must accept it."
    env = [item for item in signals if item["kind"] == "env read"]
    if env:
        names = [name for item in env for name in item["value"] if name != "*"]
        said = ", ".join(names[:3]) if names else "the environment"
        return _clip(f"Install script reads {said}. Nothing is sent out." + clean, 90), "Runs code at install time, so a person must accept it."
    if "file write" in risky:
        return "Install script writes files. No obfuscation found.", "Runs code at install time, so a person must accept it."
    return (
        "Install code shows no network, environment, process or obfuscation use.",
        "Nothing in this code reaches out or hides what it does.",
    )
