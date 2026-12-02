"""OSV, NVD 2.0, GHSA, and the local JDK advisory.

CVE-2026-114938 is High, CVSS 8.1, sourced from NVD, OpenJDK, and CERT-EU.
It was not in OSV.dev as of 19 Nov 2026. This module never labels it critical.
"""

from __future__ import annotations

import logging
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


def clear_cache() -> None:
    _LIVE_CACHE.clear()


def package_advisories(dependencies: list[dict], direct_name: str | None = None, direct_version: str | None = None) -> list[Finding]:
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
    pairs = [item for item in pairs if item[0] != JDK_CVE]
    if advisory_mode() == "live":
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
    found: list[Finding] = []
    for vuln in row.get("vulns") or []:
        vid = str(vuln.get("id") or "")
        if not vid or vid == JDK_CVE:
            continue
        found.append(Finding(vid, "high", f"OSV lists {vid} for {name}@{version}", "osv.dev"))
        for alias in vuln.get("aliases") or []:
            alias_id = str(alias)
            if alias_id.startswith("GHSA-") and alias_id != JDK_CVE:
                found.append(Finding(alias_id, "high", f"GHSA alias {alias_id} for {name}@{version}", "ghsa-via-osv"))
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
    """OSV querybatch. GHSA ids are the aliases in that response. A failed call fails closed."""
    missing = [pair for pair in pairs if pair not in _LIVE_CACHE]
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
                _LIVE_CACHE[pair] = _findings_from_osv(pair[0], pair[1], row if isinstance(row, dict) else {})
        except Exception as exc:
            log.warning("OSV querybatch failed: %s", exc)
            for name, version in missing:
                _LIVE_CACHE[(name, version)] = _unknown(name, version, type(exc).__name__)
    found: list[Finding] = []
    for pair in pairs:
        found.extend(_LIVE_CACHE[pair])
    return found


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


def osv_query(ecosystem: str, name: str, version: str) -> list[dict]:
    """Known vulns for one exact version: [{id, aliases, summary}]. Raises OSVError on any failure."""
    osv_ecosystem = OSV_ECOSYSTEMS.get(str(ecosystem).lower())
    if not osv_ecosystem:
        raise OSVError(f"ecosystem {ecosystem} is not mapped to OSV")
    payload = {"package": {"name": name, "ecosystem": osv_ecosystem}, "version": version}
    try:
        reply = (_osv_fetcher or _osv_post)(payload)
    except OSVError:
        raise
    except Exception as exc:
        raise OSVError(type(exc).__name__) from exc
    if not isinstance(reply, dict):
        raise OSVError("reply is not an object")
    vulns = reply.get("vulns") or []
    if not isinstance(vulns, list):
        raise OSVError("reply has no vulns list")
    found = []
    for item in vulns:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        aliases = [str(alias)[:40] for alias in (item.get("aliases") or []) if isinstance(alias, str)]
        # OSV text is untrusted data. Only ids and a clipped summary are kept.
        found.append({"id": str(item["id"])[:40], "aliases": aliases, "summary": str(item.get("summary") or "")[:200]})
    return found
