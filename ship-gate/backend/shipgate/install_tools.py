"""The investigator's four tools for an install hold: OSV, registry facts, install scripts, the file-list diff.

A ToolBox is bound to the held package. The model only names a tool; it cannot name another package, URL or host.
Plain code runs the tool. Every result is plain text of at most MAX_LINES lines and never raises: a failure is the
text "<tool> could not be read: <reason>". The text is untrusted package data and goes into the prompt only inside
the evidence nonce fence (evidence.add_excerpts). Tarballs are listed in memory; nothing is extracted or run.
"""

from __future__ import annotations

import io
import json
import re
import tarfile
from urllib.parse import quote

TOOL_NAMES = ("osv_lookup", "registry_facts", "install_scripts", "file_list_diff")
# Policy, not a measurement: tool runs per investigation, lines per result, characters per line.
MAX_TOOL_CALLS = 4
MAX_LINES = 40
LINE_CHARS = 200
SCRIPT_LINES = 20
# Policy: held members of one install the tools read in one investigator run.
MAX_PACKAGES = 5
# Only these shapes of tool facts reach the phone's words; anything else is left out.
SAFE_ID = re.compile(r"^(GHSA|CVE|MAL|PYSEC)-[A-Za-z0-9-]+$")
SAFE_PATH = re.compile(r"^[A-Za-z0-9._/-]{1,100}$")
TOOL_WORDS = {"osv_lookup": "OSV", "registry_facts": "the registry", "install_scripts": "install scripts", "file_list_diff": "the file list"}

DECLARATIONS = [
    {"name": "osv_lookup", "description": "OSV advisories for the held package version: ids, aliases, severity, fixed version."},
    {"name": "registry_facts", "description": "npm registry facts: publisher, previous publisher, publish time, provenance."},
    {"name": "install_scripts", "description": "Install hooks and the first 20 lines of the script file they run."},
    {"name": "file_list_diff", "description": "Files added and removed in the tarball against the previous version."},
]


def _clip(lines: list[str]) -> str:
    lines = [line[:LINE_CHARS] for line in lines]
    if len(lines) > MAX_LINES:
        lines = lines[: MAX_LINES - 1] + [f"... and {len(lines) - MAX_LINES + 1} more lines"]
    return "\n".join(lines)


def _and(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def hold_words(tools, ran, provider: str, status: str) -> str:
    """The phone's and Live's words for the investigation. Our own fixed words, built only from structured facts the
    tools recorded (validated shapes) and the landed route. The model's free text never goes in here."""
    checked = [TOOL_WORDS[n] for n in TOOL_NAMES if n in (ran or [])]
    if tools is None or not checked:
        return ""
    who = "Gemini" if provider == "gemini" else "fake-LLM"
    route = "Blocked" if status == "blocked" else "Held"
    text = f"{who} checked {_and(checked)}. {route}: {'; '.join(box.summary() for box in tools.boxes)}."
    if tools.held_total > len(tools.boxes):
        text += f" {len(tools.boxes)} of {tools.held_total} held packages checked by {who}'s tools."
    return text


class ToolBox:
    def __init__(self, ecosystem: str, name: str, version: str, previous_version: str = ""):
        self.ecosystem, self.name, self.version, self.previous_version = ecosystem, name, version, previous_version
        self._packument: dict | None = None
        self._tarballs: dict[str, bytes] = {}
        self.facts: dict = {}  # structured, validated facts for the spoken words (hold_words)

    def summary(self) -> str:
        f, bits = self.facts, []
        if "osv_ids" in f:
            bits.append(f"OSV lists {', '.join(f['osv_ids'][:3])}" if f["osv_ids"] else "no OSV advisory")
        if "age_hours" in f:
            bits.append(f"published {f['age_hours']} hours ago")
        if "hooks" in f:
            runs = f" runs {f['script']}" if f.get("script") else ""
            bits.append(f"install scripts: {', '.join(f['hooks'])}{runs}" if f["hooks"] else "no install scripts")
        if "added" in f:
            bits.append(f"{f['added']} files added, {f['removed']} removed")
        return f"{self.name}@{self.version}" + (": " + ", ".join(bits) if bits else "")

    def _run(self, tool: str, read) -> str:
        from shipgate.advisories import OSVError
        from shipgate.registry_live import RegistryError

        try:
            return _clip(read())
        except (RegistryError, OSVError) as exc:
            reason = str(exc)[:120] or type(exc).__name__
        except Exception as exc:  # any other failure is text too: the investigator holds, it never crashes
            reason = type(exc).__name__
        return f"{tool} could not be read: {reason}"

    def _npm(self) -> dict:
        from shipgate import registry_live

        if self.ecosystem != "npm":
            raise registry_live.RegistryError(f"{self.ecosystem} packages are not read by this tool")
        if self._packument is None:
            doc = json.loads(registry_live._fetch(f"{registry_live.REGISTRY}/{quote(self.name, safe='@')}", registry_live.PACKUMENT_MAX))
            if not isinstance(doc, dict) or doc.get("name") != self.name or not isinstance(doc.get("versions"), dict):
                raise registry_live.RegistryError("registry reply is not this package")
            self._packument = doc
        return self._packument

    def _doc(self, version: str) -> dict:
        from shipgate.registry_live import RegistryError

        doc = self._npm()["versions"].get(version)
        if not isinstance(doc, dict):
            raise RegistryError(f"version {version} is not in the registry reply")
        return doc

    def _tarball(self, version: str) -> bytes:
        from shipgate import registry_live

        dist = self._doc(version).get("dist") or {}
        url = str(dist.get("tarball") or "") if isinstance(dist, dict) else ""
        if not url.startswith(registry_live.REGISTRY + "/"):
            raise registry_live.RegistryError("tarball is outside the public npm registry; not fetched")
        if version not in self._tarballs:
            self._tarballs[version] = registry_live._fetch(url, registry_live.TARBALL_MAX)
        return self._tarballs[version]

    def _note_age(self, published) -> None:
        from datetime import datetime

        from shipgate import registry_live

        try:
            hours = int((registry_live.now() - datetime.fromisoformat(str(published).replace("Z", "+00:00"))).total_seconds() // 3600)
        except (TypeError, ValueError):
            return
        if hours >= 0:
            self.facts["age_hours"] = hours

    def osv_lookup(self) -> str:
        def read() -> list[str]:
            from shipgate.advisories import osv_query

            rows = osv_query(self.ecosystem, self.name, self.version)
            self.facts["osv_ids"] = [str(r.get("id")) for r in rows if SAFE_ID.match(str(r.get("id") or ""))]
            if not rows:
                return [f"OSV lists no advisories for {self.name}@{self.version}"]
            return [
                f"{row.get('id')}: aliases {', '.join(row.get('aliases') or []) or 'none'}; severity {row.get('severity') or 'not given'}; "
                f"malicious {'yes' if row.get('malicious') else 'no'}; fixed in {', '.join(row.get('fixed') or []) or 'no fixed version'}"
                for row in rows
            ]

        return self._run("osv_lookup", read)

    def registry_facts(self) -> str:
        def read() -> list[str]:
            from shipgate.registry_live import _publisher

            doc = self._doc(self.version)
            previous = self._doc(self.previous_version) if self.previous_version else {}
            dist = doc.get("dist") if isinstance(doc.get("dist"), dict) else {}
            attest = dist.get("attestations") if isinstance(dist.get("attestations"), dict) else {}
            listed = isinstance(attest.get("provenance"), dict) and attest["provenance"].get("predicateType")
            self._note_age((self._npm().get("time") or {}).get(self.version))
            return [
                f"package: {self.name}@{self.version}",
                f"published: {(self._npm().get('time') or {}).get(self.version) or 'not given'}",
                f"publisher: {_publisher(doc) or 'not given'}",
                f"previous version: {self.previous_version or 'none'}",
                f"previous publisher: {(_publisher(previous) or 'not given') if previous else 'none'}",
                f"provenance: {'listed' if listed else 'missing'}",
            ]

        return self._run("registry_facts", read)

    def install_scripts(self) -> str:
        def read() -> list[str]:
            from shipgate.registry_live import INSTALL_HOOKS, _script_files
            from shipgate.scan import read_install_files

            scripts = self._doc(self.version).get("scripts")
            hooks = {k: str(v) for k, v in (scripts if isinstance(scripts, dict) else {}).items() if k in INSTALL_HOOKS}
            self.facts["hooks"] = [k for k in INSTALL_HOOKS if k in hooks]  # names from our fixed list
            if not hooks:
                return [f"{self.name}@{self.version} has no install hooks ({', '.join(INSTALL_HOOKS)})"]
            lines = [f"{hook}: {command}" for hook, command in hooks.items()]
            files = _script_files(hooks)
            if not files:
                return lines + ["the hooks run a command, not a file in this package"]
            texts, problem = read_install_files(self._tarball(self.version), set(files))
            if problem:
                return lines + [f"tarball could not be read safely: {problem}"]
            path = next((f for f in files if f in texts), "")
            if SAFE_PATH.match(path) and ".." not in path:
                self.facts["script"] = path
            if not path:
                return lines + [f"{files[0]} is not in the tarball"]
            return lines + [f"{path}, first {SCRIPT_LINES} lines:", *texts[path].splitlines()[:SCRIPT_LINES]]

        return self._run("install_scripts", read)

    def file_list_diff(self) -> str:
        def read() -> list[str]:
            if not self.previous_version:
                return [f"{self.name}@{self.version} has no previous version to compare"]
            now, before = _names(self._tarball(self.version)), _names(self._tarball(self.previous_version))
            added, removed = sorted(now - before), sorted(before - now)
            self.facts.update(added=len(added), removed=len(removed))
            head = f"{self.name}@{self.version} against {self.previous_version}: {len(added)} added, {len(removed)} removed"
            return [head, *(f"added: {p}" for p in added), *(f"removed: {p}" for p in removed)]

        return self._run("file_list_diff", read)


def _names(data: bytes) -> set[str]:
    """Member paths of a tarball, listed in memory. Nothing is extracted. Stops early past the scan caps."""
    from shipgate import scan
    from shipgate.registry_live import RegistryError

    names: set[str] = set()
    declared = 0
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as tar:
        for count, member in enumerate(tar, 1):
            declared += max(member.size, 0)
            if count > scan.SELECT_MAX_MEMBERS or declared > scan.SELECT_MAX_DECLARED:
                raise RegistryError("file list too large")
            if member.isfile():
                names.add((member.name or "").replace("\\", "/"))
    return names


class ToolSet:
    """The four tools over the held members of one install, at most MAX_PACKAGES, as one investigator run."""

    def __init__(self, boxes: list[ToolBox], held_total: int):
        self.boxes, self.held_total = boxes, held_total

    def _all(self, name: str) -> str:
        if len(self.boxes) == 1:
            return getattr(self.boxes[0], name)()
        per = max(4, MAX_LINES // len(self.boxes))
        lines: list[str] = []
        for box in self.boxes:
            lines += [f"{box.name}@{box.version}:", *getattr(box, name)().splitlines()[: per - 1]]
        return _clip(lines)

    def osv_lookup(self) -> str:
        """OSV advisories for each held package version."""
        return self._all("osv_lookup")

    def registry_facts(self) -> str:
        """npm registry facts for each held package."""
        return self._all("registry_facts")

    def install_scripts(self) -> str:
        """Install hooks and the script file each held package runs."""
        return self._all("install_scripts")

    def file_list_diff(self) -> str:
        """Files added and removed against the previous version, for each held package."""
        return self._all("file_list_diff")


def for_meta(kind: str, meta: dict) -> ToolSet | None:
    """The tools for an install gate with live registry facts, or None. The facts are the server's own reads.

    Every held member is read, up to MAX_PACKAGES, members with an advisory first, then the newest. A row with no
    "held" mark (a single install) counts as held. With none held, the newest member is read. npm only, because
    only the npm reader (registry_live.fenced_facts) writes these facts."""
    from shipgate.registry_live import RegistryError, parse_spec

    if kind not in {"install", "preinstall"} or not isinstance(meta, dict):
        return None
    facts = meta.get("registry")
    rows = [f for f in (facts if isinstance(facts, list) else [facts]) if isinstance(f, dict)]
    held = [f for f in reversed(rows) if f.get("held", True)] or rows[-1:]
    held.sort(key=lambda f: not f.get("advisories"))  # stable: advisories first, newest first within each
    boxes = []
    for row in held[:MAX_PACKAGES]:
        try:
            name, version = parse_spec(str(row.get("package") or ""))
        except RegistryError:
            continue
        boxes.append(ToolBox("npm", name, version, str(row.get("previous_version") or "")))
    return ToolSet(boxes, len(held)) if boxes else None
