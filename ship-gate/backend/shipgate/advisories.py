"""OSV.dev lookups (GHSA ids arrive as OSV aliases) and one local JDK advisory record.

CVE-2026-114938 is High, CVSS 8.1, from NVD, OpenJDK and CERT-EU. Sources:
  https://services.nvd.nist.gov/rest/json/cves/2.0?cveId=CVE-2026-114938
  https://cert.europa.eu/publications/security-advisories/2026-021/
  https://openjdk.org/groups/vulnerability/advisories/2026-11-17
It was not in OSV.dev as of 19 Nov 2026. This module never labels it critical.
The gate reads advisories from OSV.dev only; nvd_note below is not called by any route.
"""

from __future__ import annotations

import logging
import json
import os

import httpx

from shipgate.config import advisory_mode
from shipgate.models import JDK_CVE, Finding

log = logging.getLogger("shipgate.advisories")

VERIFIED_JDK_IMAGE = "eclipse-temurin:21.0.9_10-jdk"

# Local fixture only. The JDK advisory is intentionally absent from this table.
FIXTURE_OSV = {
    ("fixture-hooked", "1.2.3"): {
        "id": "GHSA-fixture-1111-2222",
        "severity": "high",
        "source": "fixture-ghsa",
    }
}

JDK_ADVISORY = {
    "id": JDK_CVE,
    "severity": "High",
    "cvss": 8.1,
    "sources": ["NVD", "OpenJDK", "CERT-EU"],
    "in_osv_dev_as_of": "2026-11-19",
    "in_osv_dev": False,
    "image": VERIFIED_JDK_IMAGE,
    "fixed_in": ["17.0.21.1", "21.0.13.1", "25.0.5.1", "27.0.1.1"],
}

OSV_BATCH = "https://api.osv.dev/v1/querybatch"
NVD_CVE = "https://services.nvd.nist.gov/rest/json/cves/2.0"
_LIVE_CACHE: dict[tuple[str, str], list[Finding]] = {}
LIVE_CACHE_MAX = 5000  # pairs kept; the oldest go first, so callers cannot grow memory without end


def clear_cache() -> None:
    _LIVE_CACHE.clear()


def package_advisories(
    dependencies: list[dict], direct_name: str | None = None, direct_version: str | None = None, *, live: bool = False
) -> list[Finding]:
    found: list[Finding] = []
    pairs: list[tuple[str, str, dict | None]] = []
    if direct_name and direct_version:
        pairs.append((direct_name, direct_version, None))
    for dep in dependencies[:500]:
        name = dep.get("name")
        version = dep.get("version")
        if name and version:
            record = {}
            if "confidence" in dep or dep.get("withdrawn"):
                record = {
                    "id": dep.get("advisory_id"),
                    "confidence": dep.get("confidence"),
                    "withdrawn": dep.get("withdrawn"),
                }
            pairs.append((str(name), str(version), record or None))
    # The requested package also arrives in the dependency list; one lookup per (name, version).
    unique: dict[tuple[str, str], dict | None] = {}
    for name, version, record in pairs:
        if name != JDK_CVE:
            unique[(name, version)] = unique.get((name, version)) or record
    pairs = [(name, version, record) for (name, version), record in unique.items()]
    if live or advisory_mode() == "live":
        return _live_batch([(name, version) for name, version, _record in pairs])
    for name, version, record in pairs:
        found.extend(_fixture_package(name, version, record))
    return found


def _fixture_package(name: str, version: str, record: dict | None = None) -> list[Finding]:
    row = dict(FIXTURE_OSV.get((name, version)) or {})
    if record:
        row.update({key: value for key, value in record.items() if value is not None})
    if not row or row.get("id") == JDK_CVE:
        return []
    if "confidence" in row or row.get("withdrawn"):
        marked = mark_for(row)
        vid = str(row.get("id") or "advisory")
        if vid == JDK_CVE:
            return []
        severity = "high" if marked["decision"] == "block" else "medium"
        return [
            Finding(
                vid,
                severity,
                f"{name}@{version} advisory {vid} is {marked['mark']} and is spoken",
                marked["mark"],
            )
        ]
    return [
        Finding(
            row["id"],
            row["severity"],
            f"{name}@{version} matches fixture advisory {row['id']}",
            row["source"],
        )
    ]


def mark_for(record: dict) -> dict:
    """A withdrawn or low-confidence advisory is spoken. It is not a silent allow."""
    confidence = str(record.get("confidence") or "high").lower()
    if record.get("withdrawn") is True or confidence == "withdrawn":
        return {"tier": "withdrawn", "decision": "hold", "mark": "withdrawn", "spoken": True}
    if confidence == "low":
        return {"tier": "low", "decision": "hold", "mark": "low-confidence", "spoken": True}
    if confidence == "medium":
        return {"tier": "medium", "decision": "hold", "mark": "medium", "spoken": True}
    if confidence == "high":
        return {"tier": "high", "decision": "block", "mark": "high", "spoken": True}
    return {"tier": "unknown", "decision": "block", "mark": "unknown", "spoken": True}


def sign_waiver(package: str, version: str, approver: str, expires_at: str) -> str:
    """Local fixture signature. This is not a KMS signature and it is not sent anywhere."""
    from shipgate.chain import canonical, sha256_hex

    return sha256_hex(
        canonical(
            {
                "kind": "shipgate-waiver",
                "package": package,
                "version": version,
                "approver": approver,
                "expires_at": expires_at,
            }
        )
    )


def review_waiver(waiver: dict, package: str, version: str, now) -> dict:
    from datetime import datetime, timezone

    approver = str(waiver.get("approver") or "")
    expires_at = str(waiver.get("expires_at") or "")
    bound_package = str(waiver.get("package") or "")
    bound_version = str(waiver.get("version") or "")
    base = {
        "package": bound_package,
        "version": bound_version,
        "approver": approver,
        "expires_at": expires_at,
        "applied": False,
        "spoken": True,
        "live_gemini": False,
    }
    if bound_package != package or bound_version != version:
        return {**base, "kind": "waiver.refused", "reason": "waiver is not bound to this package and version"}
    if not approver:
        return {**base, "kind": "waiver.refused", "reason": "waiver has no approver"}
    expected = sign_waiver(bound_package, bound_version, approver, expires_at) if expires_at else ""
    if not waiver.get("signature") or waiver.get("signature") != expected:
        return {**base, "kind": "waiver.refused", "reason": "waiver signature does not match"}
    try:
        expires = datetime.fromisoformat(expires_at)
    except ValueError:
        return {**base, "kind": "waiver.refused", "reason": "waiver expiry is not a time"}
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    if now >= expires:
        return {**base, "kind": "waiver.expired", "reason": "waiver expired"}
    return {
        **base,
        "kind": "waiver.applied",
        "applied": True,
        "reason": f"waived until {expires_at} by {approver}; still spoken",
    }


def waiver_events(body: dict, now) -> list[dict]:
    package = str(body.get("package_name") or "")
    version = str(body.get("version") or "")
    return [review_waiver(item, package, version, now) for item in (body.get("waivers") or []) if isinstance(item, dict)]


def _findings_from_osv(name: str, version: str, row: dict) -> list[Finding]:
    """One finding per advisory. Records that alias each other collapse into one. A MAL- id blocks."""
    groups: list[list[str]] = []
    for vuln in row.get("vulns") or []:
        vid = str(vuln.get("id") or "")
        if not vid or vid == JDK_CVE:
            continue
        ids = [vid] + [str(alias) for alias in vuln.get("aliases") or [] if str(alias) != JDK_CVE]
        merged = [group for group in groups if set(group) & set(ids)]
        for group in merged:
            groups.remove(group)
        ids = list(dict.fromkeys(sum(merged, []) + ids))
        groups.append(ids)
    found: list[Finding] = []
    for ids in groups:
        listed = ", ".join(ids)
        mal = next((vid for vid in ids if vid.startswith("MAL-")), None)
        if mal:
            found.append(Finding(mal, "block", f"{name}@{version} is listed as malicious ({listed})", "osv.dev"))
        else:
            found.append(Finding(ids[0], "high", f"OSV lists {listed} for {name}@{version}", "osv.dev"))
    return found


def _unknown(name: str, version: str, reason: str) -> list[Finding]:
    return [
        Finding(
            "advisory-unknown",
            "block",
            f"advisory state for {name}@{version} is unknown; fail closed",
            reason,
        )
    ]


def _live_batch(pairs: list[tuple[str, str]]) -> list[Finding]:
    """OSV querybatch. Its rows carry only id and modified, so a MAL- or GHSA id is seen as the id
    itself; aliases, when a row has them, are merged into one finding. A failed call fails closed."""
    rows = _live_rows(pairs)
    return [finding for pair in pairs for finding in rows[pair]]


def _live_rows(pairs: list[tuple[str, str]]) -> dict[tuple[str, str], list[Finding]]:
    """Findings per pair, from the cache or one OSV querybatch. A failure is returned, never cached."""
    rows_by_pair = {pair: _LIVE_CACHE[pair] for pair in pairs if pair in _LIVE_CACHE}
    missing = list(dict.fromkeys(pair for pair in pairs if pair not in rows_by_pair))
    if missing:
        try:
            response = httpx.post(
                OSV_BATCH,
                json={
                    "queries": [
                        {"package": {"name": name, "ecosystem": "npm"}, "version": version}
                        for name, version in missing
                    ]
                },
                timeout=3.0,
            )
            response.raise_for_status()
            rows = response.json().get("results") or []
            if len(rows) < len(missing):
                raise RuntimeError("short OSV batch")
            for pair, row in zip(missing, rows):
                rows_by_pair[pair] = _LIVE_CACHE[pair] = _findings_from_osv(pair[0], pair[1], row if isinstance(row, dict) else {})
            while len(_LIVE_CACHE) > LIVE_CACHE_MAX:
                del _LIVE_CACHE[next(iter(_LIVE_CACHE))]
        except Exception as exc:
            log.warning("OSV querybatch failed: %s", exc)
            for name, version in missing:
                rows_by_pair[(name, version)] = _unknown(name, version, type(exc).__name__)
    return rows_by_pair


def jdk_findings(dockerfile: str | None, manifest: dict | None) -> list[Finding]:
    if not dockerfile and not manifest:
        return []
    image = JDK_ADVISORY["image"]
    text = dockerfile or ""
    manifest = manifest or {}
    manifest_image = str(manifest.get("image") or "")
    matched = image in text or (manifest_image and manifest_image in text)
    if not matched:
        return []
    detail = (
        f"CVSS {JDK_ADVISORY['cvss']}. Sources: {', '.join(JDK_ADVISORY['sources'])}. "
        "Not in OSV.dev as of 19 Nov 2026. Severity stays High. "
        f"Docker Hub returned the tag {image} on 29 Nov 2026. The image was not pulled. "
        "Fixed versions named in the design are 17.0.21.1, 21.0.13.1, 25.0.5.1, and 27.0.1.1."
    )
    return [
        Finding(
            JDK_CVE,
            "High",
            "JDK base image matches local advisory CVE-2026-114938 (High, CVSS 8.1)",
            detail,
        )
    ]


# Not called by any route. Kept as the shape of an NVD lookup; the gate reads advisories from OSV.dev only.
def nvd_note() -> dict:
    """Local NVD 2.0 record. Live NVD is contacted only in live advisory mode."""
    record = dict(JDK_ADVISORY)
    record["nvd_endpoint"] = NVD_CVE
    if advisory_mode() != "live":
        record["live_query"] = False
        return record
    try:
        response = httpx.get(NVD_CVE, params={"cveId": JDK_CVE}, timeout=2.0)
        response.raise_for_status()
        record["live_query"] = True
        record["live_status"] = response.status_code
    except Exception as exc:
        record["live_query"] = False
        record["live_error"] = type(exc).__name__
        log.warning("NVD lookup failed; keeping the local High record: %s", exc)
    return record


# ---------------------------------------------------------------- check 11: one exact coordinate on OSV.dev

OSV_QUERY = "https://api.osv.dev/v1/query"
OSV_ECOSYSTEMS = {"npm": "npm", "pypi": "PyPI", "maven": "Maven", "gradle": "Maven", "go": "Go", "cargo": "crates.io"}
OSV_MAX_BYTES = 8 * 1024 * 1024


class OSVError(Exception):
    """OSV lookup failed. Check 11 holds."""


def _osv_post(payload: dict) -> dict:
    """Default OSV call. POST, read only, short timeout, byte cap. Raises on any error."""
    try:
        seconds = max(int(os.environ.get("SHIPGATE_OSV_TIMEOUT_MS", "5000")), 100) / 1000.0
    except ValueError:
        seconds = 5.0
    response = httpx.post(OSV_QUERY, json=payload, timeout=seconds, follow_redirects=False)
    response.raise_for_status()
    if len(response.content) > OSV_MAX_BYTES:
        raise OSVError("reply is over the byte cap")
    return response.json()


_osv_fetcher = None


def set_osv_fetcher(fetcher) -> None:
    """Tests install a fake here: fetcher(payload) -> dict. None restores the real call."""
    global _osv_fetcher
    _osv_fetcher = fetcher


# Prefetch: OSV needs only name and version, so the gate starts the read as soon as the release line is
# known and the npm reads run meanwhile (about 0.55 s saved per release, measured 3 Dec 2026). A prefetch
# is used once and only while fresh; errors surface exactly as a direct call would.
_PREFETCH: dict = {}
_PREFETCH_TTL_S = 20.0
_PREFETCH_LOCK = __import__("threading").Lock()


def _clock() -> float:
    import time as _time

    return _time.monotonic()


def clear_prefetch() -> None:
    with _PREFETCH_LOCK:
        _PREFETCH.clear()


def _payload(ecosystem: str, name: str, version: str) -> dict | None:
    osv_ecosystem = OSV_ECOSYSTEMS.get(str(ecosystem).lower())
    if not osv_ecosystem:
        return None
    return {"package": {"name": name, "ecosystem": osv_ecosystem}, "version": version}


def prefetch_osv(ecosystem: str, name: str, version: str) -> None:
    """Start the first OSV page read in the background. Never raises."""
    payload = _payload(ecosystem, name, version)
    if payload is None or not name or not version:
        return
    from concurrent.futures import Future
    import threading

    future: Future = Future()
    fetcher = _osv_fetcher or _osv_post

    def run():
        try:
            future.set_result(fetcher(payload))
        except BaseException as exc:  # noqa: BLE001 - handed to the caller as-is
            future.set_exception(exc)

    with _PREFETCH_LOCK:
        _PREFETCH[json.dumps(payload, sort_keys=True)] = (_clock(), future)
    threading.Thread(target=run, daemon=True, name="osv-prefetch").start()


def _take_prefetch(payload: dict):
    with _PREFETCH_LOCK:
        item = _PREFETCH.pop(json.dumps(payload, sort_keys=True), None)
    if item is None or _clock() - item[0] > _PREFETCH_TTL_S:
        return None
    return item[1]


def osv_query(ecosystem: str, name: str, version: str) -> list[dict]:
    """Known vulns for one exact version. Raises OSVError on any failure.

    Each row: {id, aliases, summary, malicious, severity, cvss, fixed}. malicious is true for an OSV
    MAL- record or a GHSA malware record (CWE-506, embedded malicious code). severity is the GHSA label
    in lower case, or "critical"/"high"/... from a CVSS 3 vector when there is no label. fixed lists the
    fixed versions OSV gives for this package.
    """
    osv_ecosystem = OSV_ECOSYSTEMS.get(str(ecosystem).lower())
    if not osv_ecosystem:
        raise OSVError(f"ecosystem {ecosystem} is not mapped to OSV")
    payload = {"package": {"name": name, "ecosystem": osv_ecosystem}, "version": version}
    vulns: list = []
    prefetched = _take_prefetch(payload)
    for _page in range(OSV_MAX_PAGES):
        try:
            if prefetched is not None:
                reply, prefetched = prefetched.result(timeout=30), None
            else:
                reply = (_osv_fetcher or _osv_post)(payload)
        except OSVError:
            raise
        except Exception as exc:
            raise OSVError(type(exc).__name__) from exc
        if not isinstance(reply, dict):
            raise OSVError("reply is not an object")
        page = reply.get("vulns") or []
        if not isinstance(page, list):
            raise OSVError("reply has no vulns list")
        vulns.extend(page)
        token = reply.get("next_page_token")
        if not token:
            break
        payload = {**payload, "page_token": str(token)}
    else:
        # More pages than we read: the list is incomplete. Fail closed.
        raise OSVError("reply has more pages than the cap")
    found = []
    for item in vulns:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        aliases = [str(alias)[:40] for alias in (item.get("aliases") or []) if isinstance(alias, str)]
        # OSV text is untrusted data. Only ids, a clipped summary and parsed numbers are kept.
        found.append(
            {
                "id": str(item["id"])[:40],
                "aliases": aliases,
                "summary": str(item.get("summary") or "")[:200],
                **_osv_grade(item, name),
            }
        )
    return found


OSV_MAX_PAGES = 5
MALWARE_CWES = {"CWE-506"}
_CVSS3 = {
    "AV": {"N": 0.85, "A": 0.62, "L": 0.55, "P": 0.2},
    "AC": {"L": 0.77, "H": 0.44},
    "UI": {"N": 0.85, "R": 0.62},
    "CIA": {"H": 0.56, "L": 0.22, "N": 0.0},
}


def _roundup(value: float) -> float:
    """CVSS 3.1 Roundup: the smallest number with one decimal that is >= value."""
    whole = round(value * 100000)
    if whole % 10000 == 0:
        return whole / 100000.0
    return (whole // 10000 + 1) / 10.0


def cvss3_base_score(vector: str) -> float | None:
    """Base score from a CVSS 3.0 or 3.1 vector, per the FIRST spec. None for any other vector."""
    text = str(vector or "")
    if not text.startswith(("CVSS:3.0/", "CVSS:3.1/")):
        return None
    try:
        parts = dict(part.split(":", 1) for part in text.split("/")[1:])
        scope = parts["S"]
        av, ac, ui = _CVSS3["AV"][parts["AV"]], _CVSS3["AC"][parts["AC"]], _CVSS3["UI"][parts["UI"]]
        pr = {"N": 0.85, "L": 0.68 if scope == "C" else 0.62, "H": 0.5 if scope == "C" else 0.27}[parts["PR"]]
        c, i, a = (_CVSS3["CIA"][parts[key]] for key in ("C", "I", "A"))
    except (KeyError, ValueError):
        return None
    if scope not in {"U", "C"}:
        return None
    iss = 1 - (1 - c) * (1 - i) * (1 - a)
    impact = 6.42 * iss if scope == "U" else 7.52 * (iss - 0.029) - 3.25 * (iss - 0.02) ** 15
    exploit = 8.22 * av * ac * pr * ui
    if impact <= 0:
        return 0.0
    total = impact + exploit if scope == "U" else 1.08 * (impact + exploit)
    return _roundup(min(total, 10.0))


def _band(score: float) -> str:
    if score >= 9.0:
        return "critical"
    if score >= 7.0:
        return "high"
    if score >= 4.0:
        return "moderate"
    return "low" if score > 0 else ""


def _osv_grade(item: dict, name: str) -> dict:
    """malicious, severity, cvss and fixed versions for one OSV record. Missing fields stay empty."""
    specific = item.get("database_specific") if isinstance(item.get("database_specific"), dict) else {}
    cwes = {str(cwe) for cwe in (specific.get("cwe_ids") or []) if isinstance(cwe, str)}
    malicious = str(item.get("id") or "").startswith("MAL-") or bool(cwes & MALWARE_CWES)
    scores = [
        score
        for entry in (item.get("severity") or [])
        if isinstance(entry, dict)
        for score in [cvss3_base_score(str(entry.get("score") or ""))]
        if score is not None
    ]
    cvss = max(scores) if scores else None
    label = str(specific.get("severity") or "").strip().lower()
    severity = label if label in {"critical", "high", "moderate", "medium", "low"} else (_band(cvss) if cvss is not None else "")
    fixed: list[str] = []
    for affected in item.get("affected") or []:
        if not isinstance(affected, dict):
            continue
        package = affected.get("package") if isinstance(affected.get("package"), dict) else {}
        if package and str(package.get("name") or "").lower() != str(name).lower():
            continue
        for rng in affected.get("ranges") or []:
            for event in (rng.get("events") or []) if isinstance(rng, dict) else []:
                if isinstance(event, dict) and event.get("fixed"):
                    value = str(event["fixed"])[:40]
                    if value not in fixed:
                        fixed.append(value)
    return {"malicious": malicious, "severity": severity, "cvss": cvss, "fixed": fixed}
