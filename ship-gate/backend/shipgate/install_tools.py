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


def speakable(verdict: str) -> str:
    """The verdict's first line without [E..] tags, for the phone to speak."""
    first = next((row.strip() for row in str(verdict or "").splitlines() if row.strip()), "")
    return " ".join(re.sub(r"\[E\d+:\d+\]", " ", first).split())[:300]


class ToolBox:
    def __init__(self, ecosystem: str, name: str, version: str, previous_version: str = ""):
        self.ecosystem, self.name, self.version, self.previous_version = ecosystem, name, version, previous_version
        self._packument: dict | None = None
        self._tarballs: dict[str, bytes] = {}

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

    def osv_lookup(self) -> str:
        def read() -> list[str]:
            from shipgate.advisories import osv_query

            rows = osv_query(self.ecosystem, self.name, self.version)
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
            head = f"{self.name}@{self.version} against {self.previous_version}: {len(added)} added, {len(removed)} removed"
            return [head, *(f"added: {p}" for p in added), *(f"removed: {p}" for p in removed)]

        return self._run("file_list_diff", read)


def _names(data: bytes) -> set[str]:
    """Member paths of a tarball, listed in memory. Nothing is extracted."""
    from shipgate.scan import SELECT_MAX_MEMBERS

    names: set[str] = set()
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as tar:
        for count, member in enumerate(tar, 1):
            if count > SELECT_MAX_MEMBERS:
                raise tarfile.TarError(f"over {SELECT_MAX_MEMBERS} members")
            if member.isfile():
                names.add((member.name or "").replace("\\", "/"))
    return names


def for_meta(kind: str, meta: dict) -> ToolBox | None:
    """A ToolBox for an install gate with live registry facts, or None. The facts are the server's own reads.

    A burst lists every member; the tools read the newest held one (else the newest). They are npm only, because
    only the npm reader (registry_live.fenced_facts) writes these facts."""
    from shipgate.registry_live import RegistryError, parse_spec

    if kind not in {"install", "preinstall"} or not isinstance(meta, dict):
        return None
    facts = meta.get("registry")
    rows = [f for f in (facts if isinstance(facts, list) else [facts]) if isinstance(f, dict)]
    if not rows:
        return None
    row = next((f for f in reversed(rows) if f.get("held")), rows[-1])
    try:
        name, version = parse_spec(str(row.get("package") or ""))
    except RegistryError:
        return None
    return ToolBox("npm", name, version, str(row.get("previous_version") or ""))
