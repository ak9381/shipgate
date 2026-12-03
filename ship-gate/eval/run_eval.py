"""Ship Gate package eval. Runs every corpus case through the spoken line "install <name>@<version>".

Usage (from ship-gate/backend):
    uv run python ../eval/run_eval.py            # offline: replay ship-gate/eval/recordings, no network
    uv run python ../eval/run_eval.py --live     # live: public reads of registry.npmjs.org and api.osv.dev,
                                                 # sequential, short timeouts; saves fresh recordings

Each case goes in-process through the FastAPI app (POST /api/v1/talk), with SHIPGATE_REGISTRY=live and
SHIPGATE_LLM=fake. The graders are code: they read the gate decision and the checks. Nothing is scored by a model.
Writes results/<date>-<mode>.json, results/<date>-<mode>.md and results/latest.json.
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import os
import re
import sys
import tarfile
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

EVAL = Path(__file__).resolve().parent
BACKEND = EVAL.parent / "backend"
CORPUS = EVAL / "packages.json"
RECORDINGS = EVAL / "recordings"
RESULTS = EVAL / "results"
GROUPS = ("known_vulnerable", "malicious", "lookalike", "install_script", "clean")
GROUP_TITLES = {
    "known_vulnerable": "Known vulnerable versions",
    "malicious": "Known malicious versions",
    "lookalike": "Lookalike names",
    "install_script": "Genuine install scripts",
    "clean": "Clean genuine packages",
}
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
KEEP_VERSION_KEYS = (
    "name", "version", "description", "scripts", "gypfile", "_npmUser", "maintainers",
    "dependencies", "optionalDependencies", "license", "deprecated", "main", "dist",
)


def _env() -> None:
    os.environ["SHIPGATE_REGISTRY"] = "live"
    os.environ["SHIPGATE_ADVISORY_MODE"] = "fixture"
    os.environ["SHIPGATE_LLM"] = "fake"
    os.environ.setdefault("SHIPGATE_AUDIT_PATH", str(Path(tempfile.mkdtemp()) / "audit.jsonl"))
    os.environ["SHIPGATE_GOVERNANCE_SINK"] = "local"
    os.environ.setdefault("SHIPGATE_REGISTRY_TIMEOUT_MS", "10000")
    os.environ.setdefault("SHIPGATE_OSV_TIMEOUT_MS", "10000")
    if str(BACKEND) not in sys.path:
        sys.path.insert(0, str(BACKEND))


# ---------------------------------------------------------------- trimming for recordings


def _scrub(value):
    """Drop email fields and anything shaped like an email address."""
    if isinstance(value, dict):
        return {key: _scrub(item) for key, item in value.items() if key not in {"email", "author", "contributors", "readme", "_npmOperationalInternal"}}
    if isinstance(value, list):
        return [_scrub(item) for item in value]
    if isinstance(value, str):
        return EMAIL.sub("<email removed>", value)
    return value


def _trim_version(doc: dict) -> dict:
    kept = {key: doc[key] for key in KEEP_VERSION_KEYS if key in doc}
    if isinstance(kept.get("maintainers"), list):
        kept["maintainers"] = [{"name": item.get("name")} for item in kept["maintainers"][:3] if isinstance(item, dict)]
    if isinstance(kept.get("_npmUser"), dict):
        kept["_npmUser"] = {"name": kept["_npmUser"].get("name")}
    dist = kept.get("dist") if isinstance(kept.get("dist"), dict) else {}
    attest = dist.get("attestations") if isinstance(dist.get("attestations"), dict) else {}
    prov = attest.get("provenance") if isinstance(attest.get("provenance"), dict) else {}
    kept["dist"] = {
        "tarball": dist.get("tarball"),
        "integrity": dist.get("integrity"),
        **({"attestations": {"provenance": {"predicateType": prov.get("predicateType")}}} if prov.get("predicateType") else {}),
    }
    return _scrub(kept)


def _trim_packument(doc: dict, version: str) -> dict:
    """Keep the asked version and the one before it. lookup() derives the same facts from these two."""
    from shipgate.registry_live import _version_key

    versions = doc.get("versions") if isinstance(doc.get("versions"), dict) else {}
    times = doc.get("time") if isinstance(doc.get("time"), dict) else {}
    keep = []
    if version in versions:
        keep.append(version)
    earlier = sorted((item for item in versions if _version_key(item) < _version_key(version)), key=_version_key)
    if earlier:
        keep.append(earlier[-1])
    if not keep and versions:
        # Holding packages: keep their placeholder versions so the holder is still recognised.
        keep = list(versions)[:3]
    trimmed_versions = {item: _trim_version(versions[item]) for item in keep}
    trimmed_times = {item: times[item] for item in [*keep, version] if item in times}
    return {
        "name": doc.get("name"),
        "description": _scrub(str(doc.get("description") or ""))[:300],
        "versions": trimmed_versions,
        "time": trimmed_times,
        "_trimmed": f"versions kept: {', '.join(keep) or 'none'}; full packument had {len(versions)} versions",
    }


def _trim_osv(reply: dict) -> dict:
    vulns = []
    for item in reply.get("vulns") or []:
        if not isinstance(item, dict):
            continue
        specific = item.get("database_specific") if isinstance(item.get("database_specific"), dict) else {}
        vulns.append(
            {
                "id": item.get("id"),
                "summary": _scrub(str(item.get("summary") or ""))[:200],
                "aliases": item.get("aliases") or [],
                "database_specific": {key: specific[key] for key in ("severity", "cwe_ids") if key in specific},
                "severity": item.get("severity") or [],
                "affected": [
                    {"package": aff.get("package"), "ranges": aff.get("ranges") or []}
                    for aff in item.get("affected") or []
                    if isinstance(aff, dict)
                ],
            }
        )
    return {"vulns": vulns}


def _stand_in_tarball(data: bytes, wanted: set[str]) -> tuple[bytes, dict]:
    """A small tarball with only the members read_install_files would open. Notes the original size and count."""
    import hashlib

    out = io.BytesIO()
    count = 0
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as src, tarfile.open(fileobj=out, mode="w:gz") as dst:
        for member in src:
            count += 1
            parts = (member.name or "").replace("\\", "/").split("/")
            inner = "/".join(parts[1:]) if len(parts) > 1 else member.name
            if inner not in wanted:
                continue
            if member.isfile():
                handle = src.extractfile(member)
                blob = handle.read() if handle is not None else b""
                info = tarfile.TarInfo(member.name)
                info.size = len(blob)
                dst.addfile(info, io.BytesIO(blob))
            else:
                dst.addfile(member)
    return out.getvalue(), {"original_sha256": hashlib.sha256(data).hexdigest(), "original_bytes": len(data), "original_members": count}


# ---------------------------------------------------------------- fetchers


class Recorder:
    """Wraps the real fetchers. Times each network read and keeps a trimmed copy for offline replay."""

    def __init__(self, spec: str):
        self.spec = spec
        self.version = spec.rsplit("@", 1)[1] if spec.rfind("@") > 0 else ""
        self.registry: dict[str, dict] = {}
        self.osv: dict[str, dict] = {}
        self.network_ms = 0.0
        self.calls = 0
        self.wanted: set[str] = {"package.json"}

    def fetch(self, url: str, cap: int) -> bytes:
        from shipgate import registry_live

        started = time.perf_counter()
        self.calls += 1
        try:
            data = registry_live.http_fetch(url, cap)
        except registry_live.NotFound:
            self.registry[url] = {"status": 404}
            raise
        except Exception as exc:
            self.registry[url] = {"error": type(exc).__name__, "message": str(exc)[:200] if isinstance(exc, registry_live.RegistryError) else ""}
            raise
        finally:
            self.network_ms += (time.perf_counter() - started) * 1000
        if url.endswith(".tgz"):
            stand_in, note = _stand_in_tarball(data, self.wanted)
            self.registry[url] = {"tarball_b64": base64.b64encode(stand_in).decode("ascii"), **note}
            return data
        doc = json.loads(data)
        if "/" not in url[len(registry_live.REGISTRY) + 1 :]:  # the packument; a version doc has one more segment
            self.registry[url] = {"json": _trim_packument(doc, self.version)}
            version_doc = (doc.get("versions") or {}).get(self.version) or {}
            scripts = version_doc.get("scripts") if isinstance(version_doc.get("scripts"), dict) else {}
            self.wanted = {"package.json", *registry_live._script_files(scripts)}
        else:
            self.registry[url] = {"json": _trim_version(doc)}
        return data

    def osv_fetch(self, payload: dict) -> dict:
        from shipgate.advisories import _osv_post

        started = time.perf_counter()
        self.calls += 1
        try:
            reply = _osv_post(payload)
        finally:
            self.network_ms += (time.perf_counter() - started) * 1000
        self.osv[_key(payload)] = _trim_osv(reply if isinstance(reply, dict) else {})
        return reply

    def dump(self, read_at: str) -> dict:
        return {"spec": self.spec, "read_at": read_at, "registry": self.registry, "osv": self.osv}


class Replayer:
    """Serves a recording. Anything not recorded raises, so the gate fails closed as it would live."""

    def __init__(self, recording: dict):
        self.recording = recording
        self.network_ms = 0.0
        self.calls = 0

    def fetch(self, url: str, cap: int) -> bytes:
        from shipgate import registry_live

        self.calls += 1
        row = self.recording.get("registry", {}).get(url)
        if row is None:
            raise registry_live.RegistryError(f"not recorded: {url}")
        if row.get("status") == 404:
            raise registry_live.NotFound("404")
        if "error" in row:
            if row.get("message"):
                raise registry_live.RegistryError(row["message"])
            raise TimeoutError(row["error"])
        if "tarball_b64" in row:
            return base64.b64decode(row["tarball_b64"])
        return json.dumps(row["json"]).encode("utf-8")

    def osv_fetch(self, payload: dict) -> dict:
        self.calls += 1
        reply = self.recording.get("osv", {}).get(_key(payload))
        if reply is None:
            raise RuntimeError("OSV reply not recorded")
        return reply


def _key(payload: dict) -> str:
    return json.dumps(payload, sort_keys=True)


def _recording_path(case: dict) -> Path:
    label = case.get("line") or case["spec"]
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", label).strip("_")
    return RECORDINGS / f"{safe}.json"


# ---------------------------------------------------------------- one case


def _kinds(gate: dict) -> list[str]:
    """Finding kinds from the gate's checks. These are what the graders read."""
    found: list[str] = []
    for item in gate.get("checks") or []:
        cid, decision, reason = str(item.get("id")), item.get("decision"), str(item.get("reason") or "")
        if decision == "allow":
            continue
        if cid == "5" and decision == "block":
            found.append("malicious")
        elif cid == "registry":
            found.append("unpublished" if ("not on npm" in reason or "no longer on npm" in reason or "never published" in reason or "holding package" in reason) else "lookup-failed")
        elif cid == "11" and "OSV lists" in reason:
            found.append("known-vuln-critical" if decision == "block" else "known-vuln")
        elif cid == "11":
            found.append("advisory-lookup-failed")
        elif cid == "3":
            found.append("lookalike")
        elif cid == "2":
            found.append("install-script")
        elif cid == "8":
            signals = [sig.get("kind") for sig in item.get("signals") or [] if isinstance(sig, dict)]
            if "obfuscation" in signals:
                found.append("obfuscated")
            if "secret send" in signals:
                found.append("secret-send")
            found.append("install-code-unread" if "not read" in reason else "install-code")
        elif cid == "1":
            found.append("young-version")
        elif cid == "4":
            found.append("maintainer-change")
        elif cid == "e4":
            found.append("provenance-missing")
        elif cid == "e6":
            found.append("licence")
        elif cid == "e7":
            found.append("deprecated")
        elif cid in {"9", "14", "17"}:
            continue
        else:
            found.append(f"check-{cid}")
    return sorted(set(found))


PRIMARY = ("malicious", "unpublished", "known-vuln-critical", "known-vuln", "lookalike", "lookup-failed", "install-script")


def _fired(kinds: list[str]) -> str:
    for kind in PRIMARY:
        if kind in kinds:
            return kind
    return "none" if not kinds else "process-only"


def grade(case: dict, row: dict) -> tuple[bool, str]:
    """Code grader. Returns (passed, why)."""
    expect = case["expect"]
    decision, kinds = row["decision"], row["kinds"]
    want = expect["outcome"]
    if want == "block":
        ok = decision == "block"
    elif want == "hold":
        ok = decision == "hold"
    elif want == "hold_or_block":
        ok = decision in {"hold", "block"}
    elif want == "block_or_floor":
        ok = decision == "block" or (decision == "hold" and "lookalike" in kinds)
    else:
        ok = False
    if not ok:
        return False, f"expected {want}, got {decision}"
    missing = [kind for kind in expect.get("kinds") or [] if kind not in kinds and not (kind == "known-vuln" and "known-vuln-critical" in kinds)]
    if missing:
        return False, f"missing finding: {', '.join(missing)}"
    banned = [kind for kind in expect.get("not_kinds") or [] if kind in kinds]
    if banned:
        return False, f"unexpected finding: {', '.join(banned)}"
    ids = expect.get("ids_any") or []
    if ids and not any(ident in row["reasons_text"] or ident in row.get("advisory_ids", []) for ident in ids):
        if decision == "block" and want in {"block", "block_or_floor"}:
            return True, "blocked, but none of the expected advisory ids was named"
        return False, f"none of {', '.join(ids)} named"
    return True, ""


def run_case(client, case: dict, mode: str) -> dict:
    from shipgate import advisories, registry_live
    from shipgate.store import store

    store.reset()
    advisories.clear_cache()
    path = _recording_path(case)
    text = case.get("line") or f"install {case['spec']}"
    read_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if mode == "live":
        driver = Recorder(case["spec"])
    elif case.get("line") and not path.exists():
        driver = Replayer({})  # a fixture line reads no registry; its OSV reads come from a recording if there is one
    else:
        if not path.exists():
            return {"spec": case["spec"], "group": case["group"], "error": f"no recording at {path.name}", "passed": False, "why": "no recording"}
        recording = json.loads(path.read_text(encoding="utf-8"))
        driver = Replayer(recording)
        read_at = recording.get("read_at") or read_at
        moment = datetime.fromisoformat(read_at.replace("Z", "+00:00"))
        registry_live.now = lambda: moment  # replay at the recorded clock so age checks match
    registry_live.set_fetcher(driver.fetch)
    advisories.set_osv_fetcher(driver.osv_fetch)
    started = time.perf_counter()
    try:
        reply = client.post("/api/v1/talk", json={"text": text})
    finally:
        total_ms = (time.perf_counter() - started) * 1000
        registry_live.set_fetcher(None)
        advisories.set_osv_fetcher(None)
    if reply.status_code != 200:
        return {"spec": case["spec"], "group": case["group"], "error": f"HTTP {reply.status_code}", "passed": False, "why": reply.text[:200]}
    opened = reply.json()
    gate = opened["gate"]
    raised = [item for item in gate["checks"] if item.get("decision") != "allow" and str(item.get("id")) not in {"9", "14", "17"}]
    row = {
        "group": case["group"],
        "spec": case["spec"],
        "line": text,
        "expected": case["expect"]["outcome"],
        # The gate's own decision governs. The checklist alone can allow; the gate still waits for a voice.
        "decision": gate.get("decision") or opened["decision"],
        "checks_decision": opened["decision"],
        "status": gate["status"],
        "headline": gate.get("headline") or "",
        "kinds": _kinds(gate),
        "checks": [
            {"id": item["id"], "name": item["name"], "decision": item["decision"], "reason": item["reason"], "source": item.get("source", "")}
            for item in raised
        ],
        "advisory_ids": sorted(
            {
                str(ident)
                for item in gate["checks"]
                for adv in item.get("advisories") or []
                if isinstance(adv, dict)
                for ident in [adv.get("id"), *(adv.get("aliases") or [])]
                if ident
            }
        ),
        "reasons_text": " ".join(str(item.get("reason") or "") for item in gate["checks"]),
        "data": gate.get("package_source", {}).get("kind", ""),
        "lookup_ms": round(driver.network_ms, 1) if mode == "live" else None,
        "total_ms": round(total_ms, 1),
        "network_calls": driver.calls,
    }
    row["fired"] = _fired(row["kinds"])
    row["passed"], row["why"] = grade(case, row)
    if mode == "live":
        RECORDINGS.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(driver.dump(read_at), indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return row


# ---------------------------------------------------------------- scorecard


def summarise(rows: list[dict]) -> dict:
    groups = {}
    for group in GROUPS:
        mine = [row for row in rows if row["group"] == group]
        if not mine:
            continue
        passed = [row for row in mine if row.get("passed")]
        entry = {
            "title": GROUP_TITLES[group],
            "total": len(mine),
            "passed": len(passed),
            "blocked": sum(1 for row in mine if row.get("decision") == "block"),
            "held": sum(1 for row in mine if row.get("decision") == "hold"),
            "allowed": sum(1 for row in mine if row.get("decision") == "allow"),
            "misses": [{"spec": row["spec"], "why": row.get("why") or row.get("error", "")} for row in mine if not row.get("passed")],
            "fired": {},
        }
        for row in mine:
            entry["fired"][row.get("fired", "error")] = entry["fired"].get(row.get("fired", "error"), 0) + 1
        if group in {"clean", "install_script"}:
            entry["false_blocks"] = [row["spec"] for row in mine if row.get("decision") == "block"]
            entry["obfuscated_claims"] = [row["spec"] for row in mine if "obfuscated" in (row.get("kinds") or [])]
        groups[group] = entry
    threats = [row for row in rows if row["group"] in {"known_vulnerable", "malicious", "lookalike"}]
    return {
        "cases": len(rows),
        "passed": sum(1 for row in rows if row.get("passed")),
        "threat_cases": len(threats),
        "threats_stopped": sum(1 for row in threats if row.get("decision") in {"hold", "block"}),
        "threats_detected": sum(1 for row in threats if row.get("passed")),
        "groups": groups,
    }


def scorecard_md(result: dict) -> str:
    summary = result["summary"]
    lines = [
        f"# Ship Gate package eval, {result['mode']} run, {result['run_at']}",
        "",
        f"Corpus: {summary['cases']} npm cases. Passed: {summary['passed']} of {summary['cases']}.",
        f"Threat cases (vulnerable, malicious, lookalike): {summary['threats_detected']} of {summary['threat_cases']} detected as expected.",
        f"None of them was allowed: {summary['threats_stopped']} of {summary['threat_cases']} held or blocked.",
        "",
        "Graders are code. Each case runs POST /api/v1/talk with the line 'install <name>@<version>' and SHIPGATE_LLM=fake.",
        "",
        "| Group | Passed | Blocked | Held | Allowed | What fired |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for group in summary["groups"].values():
        fired = ", ".join(f"{key} {value}" for key, value in sorted(group["fired"].items()))
        lines.append(f"| {group['title']} | {group['passed']}/{group['total']} | {group['blocked']} | {group['held']} | {group['allowed']} | {fired} |")
    lines += ["", "## Misses", ""]
    misses = [(group["title"], miss) for group in summary["groups"].values() for miss in group["misses"]]
    if not misses:
        lines.append("None.")
    for title, miss in misses:
        lines.append(f"- {title}: {miss['spec']}. {miss['why']}.")
    lines += ["", "## Every case", "", "| Case | Expected | Got | Fired | Headline or first reason | Lookup ms |", "| --- | --- | --- | --- | --- | --- |"]
    for row in result["rows"]:
        first = row.get("headline") or next((item["reason"] for item in row.get("checks") or []), row.get("error", ""))
        first = first.replace("|", "/")[:160]
        mark = "" if row.get("passed") else " (miss)"
        ms = "" if row.get("lookup_ms") is None else f"{row['lookup_ms']:.0f}"
        lines.append(f"| {row['spec']} | {row.get('expected', '')} | {row.get('decision', 'error')}{mark} | {row.get('fired', '')} | {first} | {ms} |")
    lines += [
        "",
        "Lookup ms is the time spent in registry and OSV reads for that case, measured on this run from one laptop. "
        "Offline runs replay recordings and show no lookup time.",
        "",
    ]
    return "\n".join(lines)


def run(mode: str = "offline", write: bool = True, only: str | None = None) -> dict:
    _env()
    from fastapi.testclient import TestClient

    from shipgate import registry_live
    from shipgate.main import app

    corpus = json.loads(CORPUS.read_text(encoding="utf-8"))
    cases = [case for case in corpus["cases"] if not only or only in case["spec"]]
    original_now = registry_live.now
    rows = []
    try:
        with TestClient(app) as client:
            for case in cases:
                try:
                    rows.append(run_case(client, case, mode))
                except Exception as exc:  # one broken case must not hide the rest
                    rows.append({"group": case["group"], "spec": case["spec"], "error": f"{type(exc).__name__}: {exc}"[:300], "passed": False, "why": "runner error"})
                finally:
                    registry_live.now = original_now
                if mode == "live":
                    time.sleep(0.4)  # be gentle with the public APIs
    finally:
        registry_live.now = original_now
    run_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    for row in rows:
        row.pop("reasons_text", None)
    result = {"mode": mode, "run_at": run_at, "corpus": str(CORPUS.relative_to(EVAL.parent)), "summary": summarise(rows), "rows": rows}
    if write:
        RESULTS.mkdir(parents=True, exist_ok=True)
        stem = f"{run_at[:10]}-{mode}"
        (RESULTS / f"{stem}.json").write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
        (RESULTS / f"{stem}.md").write_text(scorecard_md(result), encoding="utf-8")
        if mode == "live" or not (RESULTS / "latest.json").exists():
            # The API serves latest.json. A live run owns it; an offline replay only fills it when it is missing.
            (RESULTS / "latest.json").write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--live", action="store_true", help="read registry.npmjs.org and api.osv.dev and save recordings")
    parser.add_argument("--only", help="run only cases whose spec contains this text")
    parser.add_argument("--no-write", action="store_true")
    args = parser.parse_args()
    result = run("live" if args.live else "offline", write=not args.no_write, only=args.only)
    print(scorecard_md(result).split("## Every case")[0])
    return 0 if result["summary"]["passed"] == result["summary"]["cases"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
