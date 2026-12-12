"""npm and PyPI registry proxy on the gate. This file holds the laptop token check.

The token is sgr1.<team>.<laptop>.<hex>, where hex = HMAC-SHA256(team key, "registry|<team>|<laptop>").
The team key comes from main._team_key (team keys and trial keys), or SHIPGATE_CI_HMAC_SECRET for team
"shared", so .npmrc and pip.conf never hold the signing key. npm sends it as a Bearer token; pip sends it as
the Basic auth password. SHIPGATE_REGISTRY_DENY (comma list of team.laptop) revokes one laptop.
Every refusal raises Unauthorized with one fixed message: the token is never logged or echoed.

decide() is the answer for one version: OSV asked fresh (MAL or unknown blocks; only MAL is written to the ledger), then the team ledger. Only a
version a person allowed (ledger "approved") is served. Everything else is held in one install burst per laptop (bursts.py). There is no clean cache.

The npm routes (main.py) use parse_npm_path, rewrite_packument (every tarball URL points back at the gate), npm_dist
(the upstream URL and integrity, from a short dist cache) and stream_verified (hash while streaming, fixed hosts only).
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import os
import re
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import timezone

PREFIX = "sgr1"
REFUSED = "fail closed: registry token missing or not valid"
LAPTOP = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,39}$")


class Unauthorized(Exception):
    def __init__(self) -> None:
        super().__init__(REFUSED)


def _sign(team: str, laptop: str, key: str) -> str:
    return hmac.new(key.encode(), f"registry|{team}|{laptop}".encode(), hashlib.sha256).hexdigest()


def token_for(team: str, laptop: str, key: str) -> str:
    """ValueError when the team, laptop or key cannot make a token that caller would accept."""
    if not team or "." in team or not LAPTOP.fullmatch(laptop or "") or not key:
        raise ValueError("cannot make a registry token for this team and laptop")
    return f"{PREFIX}.{team}.{laptop}.{_sign(team, laptop, key)}"


def _token(headers: Mapping[str, str]) -> str:
    raw = str(headers.get("authorization") or headers.get("Authorization") or "").strip()
    scheme, _, value = raw.partition(" ")
    value = value.strip()
    if scheme.lower() == "bearer":
        return value
    if scheme.lower() == "basic":
        try:
            decoded = base64.b64decode(value, validate=True).decode("utf-8")
        except (binascii.Error, ValueError):
            raise Unauthorized() from None
        return decoded.partition(":")[2]
    raise Unauthorized()


def _denied(team: str, laptop: str) -> bool:
    return f"{team}.{laptop}" in {d.strip() for d in os.environ.get("SHIPGATE_REGISTRY_DENY", "").split(",")}


def caller(headers: Mapping[str, str], team_key: Callable[[str], str]) -> tuple[str, str]:
    """(gate_team, laptop) for a valid token. gate_team is "" for the shared CI team."""
    parts = _token(headers).split(".")
    if len(parts) != 4 or parts[0] != PREFIX:
        raise Unauthorized()
    _prefix, team, laptop, sent = parts
    if not team or not LAPTOP.fullmatch(laptop) or _denied(team, laptop):
        raise Unauthorized()
    key = (os.environ.get("SHIPGATE_CI_HMAC_SECRET") or "").strip() if team == "shared" else team_key(team)
    if not key or not hmac.compare_digest(sent.encode(), _sign(team, laptop, key).encode()):
        raise Unauthorized()
    return ("" if team == "shared" else team), laptop


HELD = "held: answer on your phone, then run the install again"
BUSY = "gate busy; try again"
CHANGED = "the registry changed while it was checked; fail closed"


@dataclass
class Decision:
    action: str  # "serve" | "held" | "block" | "busy" (busy is a 503: the decide cap is full)
    reason: str
    gate_id: str = ""
    # True only for an OSV malicious listing: that block is written to the ledger. An outage is not.
    ledger_block: bool = False


@dataclass
class Facts:
    ecosystem: str
    name: str
    version: str
    file_hash: str
    body: dict
    report: dict
    osv_rows: list[dict] = field(default_factory=list)


def version_facts(ecosystem: str, name: str, version: str, file_hash: str, packument: dict | None = None) -> Facts | Decision:
    """Registry read, OSV and the install checks for one version. A Decision comes back only for a block."""
    from shipgate import registry_live, services
    from shipgate.advisories import OSVError, osv_query
    from shipgate.preinstall import evaluate

    spec = f"{name}@{version}"
    if ecosystem != "npm":
        return Decision("block", f"{ecosystem} packages are not served by this gate yet; fail closed")
    # _live_state starts the OSV read first, so the query below takes that fresh answer (one OSV call).
    body = services._live_state(f"install {spec}", spec, services.DEV_INSTALL_CONTEXT, packument=packument)
    read_at = _stamp()
    try:
        rows = osv_query(ecosystem, name, version)
    except OSVError:
        return Decision("block", f"advisory state for {spec} is unknown; fail closed")
    bad = sorted((row for row in rows if row.get("malicious")), key=lambda row: (not row["id"].startswith("MAL-"), row["id"]))
    if bad:
        return Decision("block", f"OSV marks {spec} as malicious ({bad[0]['id']}). Blocked.", ledger_block=True)
    # An empty hash on either side never matches: a file with no integrity is never served.
    if body.get("registry_failed") or not file_hash or (body.get("lock_integrity") or {}).get(spec) != file_hash:
        return Decision("block", CHANGED)
    body["_osv_live"] = {"rows": rows, "error": "", "read_at": read_at}
    report = evaluate(body, registry_live.now())
    if report["decision"] == "block":
        first = next((item["reason"] for item in report["checks"] if item["decision"] == "block"), "an install check blocked")
        return Decision("block", first)
    return Facts(ecosystem, name, version, file_hash, body, report, rows)


def _stamp() -> str:
    from shipgate import registry_live

    return registry_live.now().astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _decide_max() -> int:
    try:
        return max(1, int(os.environ.get("SHIPGATE_PROXY_DECIDE_MAX", "4")))
    except ValueError:
        return 4


# (cap, semaphore). Policy, not a measurement: SHIPGATE_PROXY_DECIDE_MAX, default 4, bounds memory on Cloud Run.
_slots: tuple[int, threading.BoundedSemaphore] | None = None
_slots_lock = threading.Lock()


def _semaphore() -> threading.BoundedSemaphore:
    global _slots
    cap = _decide_max()
    with _slots_lock:
        if _slots is None or _slots[0] != cap:
            _slots = (cap, threading.BoundedSemaphore(cap))
        return _slots[1]


def clear_caches() -> None:
    global _slots, _stream_slots, _packument_slots
    with _slots_lock:
        _slots = None
        _stream_slots = None
        _packument_slots = None
    with _dist_lock:
        _dist.clear()


LAPTOP_WORD = {"serve": "served", "held": "held", "block": "blocked"}


def decide(team: str, laptop: str, ecosystem: str, name: str, version: str, file_hash: str, packument: dict | None = None) -> Decision:
    """_decide, then the laptop's row on the Laptops panel. A valid token may create that row."""
    from shipgate.store import store

    decision = _decide(team, laptop, ecosystem, name, version, file_hash, packument)
    if decision.action in LAPTOP_WORD:
        store.note_laptop(team, laptop, guard="proxy", create=True,
                          decision={"package": f"{name}@{version}", "decision": LAPTOP_WORD[decision.action], "gate_id": decision.gate_id})
    return decision


def _decide(team: str, laptop: str, ecosystem: str, name: str, version: str, file_hash: str, packument: dict | None = None) -> Decision:
    """serve only a version this team's ledger says a person approved. Fixed order: OSV, blocked rows, approved row, held."""
    from shipgate import bursts, ledger

    slots = _semaphore()
    if not slots.acquire(blocking=False):
        return Decision("busy", BUSY)
    try:
        facts = version_facts(ecosystem, name, version, file_hash, packument)
        if isinstance(facts, Decision):
            if facts.ledger_block:
                row_key = ledger.key(team, ecosystem, name, version, file_hash)
                ledger.put(row_key, {"team": team, "ecosystem": ecosystem, "name": name, "version": version,
                                     "file_hash": file_hash, "state": "blocked", "gate_id": "", "who": "OSV",
                                     "reason": facts.reason, "at": _stamp(), "releases": []})
            bursts.note_blocked(team, laptop, name, version, facts.reason, malicious=facts.ledger_block)
            return facts
        blocked = next((row for row in ledger.by_version(team, ecosystem, name, version) if row.get("state") == "blocked"), None)
        if blocked is not None:
            bursts.note_blocked(team, laptop, name, version, "blocked for this team")
            return Decision("block", f"{name}@{version} is blocked for this team. Blocked.", str(blocked.get("gate_id") or ""))
        row = ledger.get(ledger.key(team, ecosystem, name, version, file_hash))
        if row and row.get("state") == "approved" and row.get("file_hash") == file_hash:
            return Decision("serve", "approved by a person", str(row.get("gate_id") or ""))
        # One gate and one call per laptop install burst.
        return bursts.join(team, laptop, facts)
    finally:
        slots.release()


def gate_allowed(gate) -> bool:
    """The server copy of the CLI's install_allowed: a spoken allow on the identity hash, or a spoken go on it that
    the ship tool re-hashed, after the gate opened."""
    from shipgate.store import store

    identity = gate.identity_sha256 or ""
    if gate.status != "clear" or gate.decision != "allow" or not identity:
        return False
    events = store.events_for(gate.id)
    opened = next((i for i, e in enumerate(events) if e.get("kind") == "gate.opened"), None)
    if opened is None:
        return False
    after = [(e.get("kind"), e.get("payload") or {}) for e in events[opened + 1:]]
    if any(k == "voice.decision" and p.get("intent") == "allow_install" and p.get("accepted") is True
           and p.get("identity_sha256", p.get("artefact_sha256")) == identity for k, p in after):
        return True
    go = any(k == "voice.decision" and p.get("intent") == "go" and p.get("accepted") is True and p.get("artefact_sha256") == identity for k, p in after)
    shipped = any(k == "tool.go" and p.get("artefact_sha256") == identity for k, p in after)
    return gate.announced_sha256 == identity and go and shipped


# ---- npm routes: paths, packuments, the dist cache and the verified stream ----

NPM_UPSTREAM = "https://registry.npmjs.org/"
# Fixed upstream hosts. No upstream URL ever comes from the client. PyPI hosts are for Task 12.
UPSTREAMS = (NPM_UPSTREAM, "https://pypi.org/", "https://files.pythonhosted.org/")
NAMES_MAX = 200  # policy: the dist cache holds at most this many names
BURST_MAX = 1000  # policy: one preflight holds at most this many pairs (one OSV querybatch)


def _env_number(name: str, default: float) -> float:
    try:
        return max(1.0, float(os.environ.get(name, default)))
    except ValueError:
        return default


def parse_npm_path(rest: str) -> tuple[str, str, str]:
    """("packument", name, "") or ("tarball", name, version) for the path after /registry/npm/. ValueError otherwise."""
    from shipgate.registry_live import _NAME, _VERSION

    if not rest or ".." in rest or "\\" in rest:
        raise ValueError("not an npm path")
    if "/-/" not in rest:
        if not _NAME.fullmatch(rest):
            raise ValueError("not an npm package name")
        return "packument", rest, ""
    name, _, filename = rest.partition("/-/")
    base = name.rsplit("/", 1)[-1]
    if not _NAME.fullmatch(name) or "/" in filename or not filename.startswith(base + "-") or not filename.endswith(".tgz"):
        raise ValueError("not an npm tarball path")
    version = filename[len(base) + 1 : -len(".tgz")]
    if not _VERSION.fullmatch(version):
        raise ValueError("not an npm version")
    return "tarball", name, version


# name -> (expires at, {version: (upstream tarball url, integrity)}). Never the whole packument (memory).
# _dist_lock guards every read and write, so a concurrent insert or clear never raises mid-iteration.
_dist: dict[str, tuple[float, dict[str, tuple[str, str]]]] = {}
_dist_lock = threading.Lock()


def _remember(name: str, doc: dict) -> dict[str, tuple[str, str]]:
    """Keep {version: (upstream tarball url, integrity)} for one name, for SHIPGATE_PROXY_DIST_TTL_S (default 300, policy).
    Returns that dict, so a caller never needs to read it back from the shared cache."""
    versions = doc.get("versions") if isinstance(doc.get("versions"), dict) else {}
    found = {str(v): (str(d.get("tarball") or ""), str(d.get("integrity") or ""))
             for v, item in versions.items() if isinstance(item, dict) and isinstance(d := item.get("dist"), dict)}
    now = time.monotonic()
    with _dist_lock:
        for key in [k for k, (expires, _) in _dist.items() if expires <= now]:
            del _dist[key]
        if len(_dist) >= NAMES_MAX:
            # shortcut: drop the whole cache when full; a miss only costs one more packument read.
            _dist.clear()
        _dist[name] = (now + _env_number("SHIPGATE_PROXY_DIST_TTL_S", 300), found)
    return found


def _cached(name: str) -> dict[str, tuple[str, str]] | None:
    with _dist_lock:
        entry = _dist.get(name)
    return entry[1] if entry and entry[0] > time.monotonic() else None


def rewrite_packument(doc: dict, name: str, gate_base: str) -> dict:
    """Every dist.tarball points at the gate; integrity and shasum stay as npm wrote them. Fills the dist cache."""
    from urllib.parse import quote

    _remember(name, doc)
    base = name.rsplit("/", 1)[-1]
    for version, item in (doc.get("versions") if isinstance(doc.get("versions"), dict) else {}).items():
        if isinstance(item, dict) and isinstance(item.get("dist"), dict):
            # Every version is rewritten, even an odd one, so npm never fetches around the gate. An odd one is a 400 later.
            item["dist"]["tarball"] = f"{gate_base}/registry/npm/{name}/-/{base}-{quote(str(version), safe='')}.tgz"
    return doc


class Busy(Exception):
    """A proxy cap is full (packument reads or streams): the route answers 503 "gate busy; try again"."""


_packument_slots: tuple[int, threading.BoundedSemaphore] | None = None


def _packument_semaphore() -> threading.BoundedSemaphore:
    global _packument_slots
    cap = int(_env_number("SHIPGATE_PROXY_PACKUMENTS_MAX", 2))
    with _slots_lock:
        if _packument_slots is None or _packument_slots[0] != cap:
            _packument_slots = (cap, threading.BoundedSemaphore(cap))
        return _packument_slots[1]


@contextmanager
def packument_slot():
    """One of SHIPGATE_PROXY_PACKUMENTS_MAX (default 2, policy) packument reads at a time: a packument is up to
    PACKUMENT_MAX raw and more once parsed, on a 512 MiB instance. Waits SHIPGATE_PROXY_PACKUMENT_WAIT_S (default 2,
    policy) for a slot, then raises Busy. Hold the slot until the parsed packument is dropped."""
    slots = _packument_semaphore()
    try:
        wait = max(0.0, float(os.environ.get("SHIPGATE_PROXY_PACKUMENT_WAIT_S", "2")))
    except ValueError:
        wait = 2.0
    if not slots.acquire(timeout=wait):
        raise Busy(BUSY)
    try:
        yield
    finally:
        slots.release()


def read_packument(name: str) -> dict:
    """The upstream packument for one name, parsed. Fills the dist cache (the tarball URLs are left as npm wrote them).
    Call it inside packument_slot()."""
    import json
    from urllib.parse import quote

    from shipgate import registry_live
    from shipgate.registry_live import _NAME, PACKUMENT_MAX, RegistryError

    if not _NAME.fullmatch(name or ""):
        raise RegistryError("package name is not valid")
    try:
        doc = json.loads(registry_live._fetch(f"{registry_live.REGISTRY}/{quote(name, safe='@')}", PACKUMENT_MAX))
    except RegistryError:
        raise
    except Exception as exc:
        raise RegistryError(type(exc).__name__) from exc
    if not isinstance(doc, dict) or doc.get("name") != name:
        raise RegistryError("registry reply is not the packument asked for")
    return doc


def packument_body(name: str, gate_base: str) -> bytes:
    """The packument the gate serves, as JSON bytes. The parsed copy lives only inside the slot."""
    import json

    with packument_slot():
        return json.dumps(rewrite_packument(read_packument(name), name, gate_base)).encode()


def npm_dist(name: str, version: str) -> tuple[str, str]:
    """(upstream tarball url, integrity) for one version, from the dist cache or a fresh packument read (Busy when the
    packument slots are full)."""
    from shipgate.registry_live import NotFound, RegistryError

    found = _cached(name)
    if found is None:
        with packument_slot():
            found = _remember(name, read_packument(name))
    entry = found.get(version)
    if entry is None:
        raise NotFound(f"{name}@{version} is not on npm")
    url, integrity = entry
    if not url.startswith(NPM_UPSTREAM):
        raise RegistryError("the tarball is outside the public npm registry; fail closed")
    if not integrity:
        raise RegistryError("the registry lists no integrity for this file; fail closed")
    return url, integrity


def _streams_max() -> int:
    return int(_env_number("SHIPGATE_PROXY_STREAMS_MAX", 16))


_stream_slots: tuple[int, threading.BoundedSemaphore] | None = None


def _stream_semaphore() -> threading.BoundedSemaphore:
    global _stream_slots
    cap = _streams_max()
    with _slots_lock:
        if _stream_slots is None or _stream_slots[0] != cap:
            _stream_slots = (cap, threading.BoundedSemaphore(cap))
        return _stream_slots[1]


def file_max() -> int:
    """SHIPGATE_PROXY_FILE_MAX_MB, default 100 (policy)."""
    return int(_env_number("SHIPGATE_PROXY_FILE_MAX_MB", 100) * 1024 * 1024)


def http_stream(url: str, max_bytes: int) -> Iterator[bytes]:
    """Default streamer: the raw bytes as sent (identity encoding, iter_raw), so the hashed bytes are the bytes served."""
    import httpx

    from shipgate.registry_live import NotFound, RegistryError

    slots = _stream_semaphore()
    if not slots.acquire(blocking=False):
        raise Busy(BUSY)
    try:
        read = _env_number("SHIPGATE_PROXY_READ_TIMEOUT_S", 30)
        timeout = httpx.Timeout(connect=5, read=read, write=5, pool=5)
        with httpx.stream("GET", url, headers={"Accept-Encoding": "identity"}, timeout=timeout, follow_redirects=False) as response:
            if response.status_code == 404:
                raise NotFound("404")
            if response.status_code != 200:
                raise RegistryError(f"upstream answered {response.status_code}")
            length = response.headers.get("content-length", "")
            if length.isdigit() and int(length) > max_bytes:
                raise RegistryError(f"file is over the {max_bytes} byte cap")
            yield from response.iter_raw()
    finally:
        slots.release()


Streamer = Callable[[str, int], Iterator[bytes]]
_streamer: Streamer | None = None


def set_streamer(fn: Streamer | None) -> None:
    """Tests install a fake streamer here. None restores the real one."""
    global _streamer
    _streamer = fn


def _expected_digest(expected: str) -> tuple[str, bytes]:
    # Old npm tarballs list only sha1 (or nothing). They are never streamed: the route answers 502 (fail closed).
    from shipgate.registry_live import RegistryError

    for part in str(expected or "").split():
        try:
            if part.startswith("sha512-"):
                return "sha512", base64.b64decode(part[len("sha512-"):], validate=True)
            if part.startswith("sha256="):
                return "sha256", bytes.fromhex(part[len("sha256="):])
        except (binascii.Error, ValueError):
            break
    raise RegistryError("no sha512 or sha256 to check the file against; fail closed")


def stream_verified(url: str, expected: str, max_bytes: int) -> Iterator[bytes]:
    """Yield the file while hashing it. The last chunk is held back until the whole file matches `expected`.

    A mismatch or a file over max_bytes raises RegistryError, so the client gets a cut body. Be clear about what this
    buys: the earlier chunks were already sent, so holding back the last one only truncates the body. The real
    protection is npm's own integrity check (and pip's #sha256), which the proxy keeps unchanged in the packument.
    """
    from shipgate.registry_live import RegistryError

    if not url.startswith(UPSTREAMS):
        raise RegistryError("refusing a URL outside the fixed registry hosts")
    algorithm, want = _expected_digest(expected)
    digest = hashlib.new(algorithm)
    size = 0
    held: bytes | None = None
    source = (_streamer or http_stream)(url, max_bytes)
    try:
        for chunk in source:
            if not chunk:
                continue
            size += len(chunk)
            if size > max_bytes:
                raise RegistryError(f"file is over the {max_bytes} byte cap")
            digest.update(chunk)
            if held is not None:
                yield held
            held = chunk
        if not hmac.compare_digest(digest.digest(), want):
            raise RegistryError("the file does not match its integrity; fail closed")
        if held is not None:
            yield held
    finally:
        close = getattr(source, "close", None)
        if close is not None:
            close()


def preflight(team: str, laptop: str, pairs: list[tuple[str, str]]) -> tuple[int, dict]:
    """The CLI's burst preflight: every pair decided in order, so all new pairs join this laptop's one burst.

    Approved pairs are counted and skipped. A pair that cannot be read is listed as blocked. Busy is 503 for the whole call.
    """
    from shipgate.registry_live import NotFound, RegistryError
    from shipgate.store import store

    held = approved = 0
    blocked: list[dict] = []
    gate_id = ""
    for name, version in pairs:
        try:
            # The dist cache first; a miss reads the packument inside a slot and drops it. The preflight never holds one.
            _url, integrity = npm_dist(name, version)
        except Busy:
            return 503, {"error": BUSY}
        except NotFound:
            blocked.append({"name": name, "version": version, "reason": f"{name}@{version} is not on npm. Blocked."})
            continue
        except RegistryError as exc:
            blocked.append({"name": name, "version": version, "reason": f"registry read failed ({str(exc)[:120]}); fail closed"})
            continue
        # decide reads the packument itself, bounded by the decide cap (SHIPGATE_PROXY_DECIDE_MAX).
        decision = decide(team, laptop, "npm", name, version, integrity)
        if decision.action == "busy":
            return 503, {"error": BUSY}
        if decision.action == "serve":
            approved += 1
        elif decision.action == "held":
            held += 1
            gate_id = gate_id or decision.gate_id
        else:
            blocked.append({"name": name, "version": version, "reason": decision.reason})
    gate = store.get_gate(gate_id) if gate_id else None
    return 200, {"gate_id": gate_id, "session_id": (gate.session_id or "") if gate else "", "held": held, "blocked": blocked, "approved": approved}
