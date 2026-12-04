#!/usr/bin/env python3
"""Export a dated evidence snapshot from a running Ship Gate. Read only: public GET endpoints, stdlib only.

    python ship-gate/scripts/export_evidence.py --base https://<service>.run.app
    python ship-gate/scripts/export_evidence.py --base http://127.0.0.1:8741 --out /tmp/evidence
    (On macOS, a python.org Python without CA certs fails TLS; run it with `uv run --project ship-gate/backend python ...`.)

Writes snapshot-<YYYY-MM-DD>.json and snapshot-<YYYY-MM-DD>.chain.jsonl (the full audit hash chain, one
event per line) into ship-gate/evidence/ by default. Re-check the chain later with verify_snapshot.py.

Every number is copied from the service. Nothing is computed that the service did not measure, except the
median and total of the per-decision costs the service lists. Missing data stays null with "not measured".
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))

from verify_snapshot import verify_chain  # noqa: E402

SCHEMA = "shipgate.evidence.snapshot/1"
GATE_KINDS = ("ci", "preinstall", "install")
NOT_MEASURED = "not measured"
DEFAULT_OUT = Path(__file__).resolve().parents[1] / "evidence"

Fetch = Callable[[str], tuple[int, object]]


def http_fetch(base_url: str, timeout: float = 20) -> Fetch:
    base = base_url.rstrip("/")

    def fetch(path: str) -> tuple[int, object]:
        req = urllib.request.Request(base + path, headers={"accept": "application/json"}, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                raw = response.read().decode("utf-8")
                if path.startswith("/api/v1/audit/export"):
                    return response.status, raw
                return response.status, json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            return exc.code, {}
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            print(f"GET {path} failed: {exc}", file=sys.stderr)
            return 0, {}

    return fetch


def _get(fetch: Fetch, path: str) -> dict:
    status, body = fetch(path)
    return body if status == 200 and isinstance(body, dict) else {}


def _num(value) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _text(value) -> str | None:
    return value if isinstance(value, str) and value else None


def _latency_group(row) -> dict:
    row = row if isinstance(row, dict) else {}
    n = int(row.get("n") or 0)
    median = _num(row.get("median_ms"))
    measured = n > 0 and median is not None
    return {
        "n": n,
        "median_ms": median if measured else None,
        "p95_ms": _num(row.get("p95_ms")) if measured else None,
        "definition": _text(row.get("label")),
        "label": "measured" if measured else NOT_MEASURED,
    }


def _chain_events(fetch: Fetch) -> list[dict]:
    """The full chain from /api/v1/audit/export, back in the raw {gate_id, kind, payload, ts, prev_hash, hash} form."""
    status, body = fetch("/api/v1/audit/export")
    if status != 200 or not isinstance(body, str):
        return []
    events = []
    for line in body.splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
            request = record["protoPayload"]["request"]
            events.append(
                {
                    "gate_id": request["gate_id"],
                    "kind": request["kind"],
                    "payload": request["payload"],
                    "ts": request["ts"],
                    "prev_hash": record["labels"]["prev_hash"],
                    "hash": record["protoPayload"]["response"]["hash"],
                }
            )
        except (ValueError, KeyError, TypeError):
            return []
    return events


def _gate_record(fetch: Fetch, gate: dict) -> dict:
    gate_id = str(gate.get("id") or "")
    summary = _get(fetch, f"/api/v1/gates/{gate_id}/summary")
    verify = _get(fetch, f"/api/v1/gates/{gate_id}/audit-verify")
    run_url = (gate.get("ci") or {}).get("run_url") if isinstance(gate.get("ci"), dict) else None
    run_url = run_url or gate.get("run_url")
    reviewer = summary.get("reviewer") if isinstance(summary.get("reviewer"), dict) else {}
    links = summary.get("links") if isinstance(summary.get("links"), dict) else {}
    chain_ok = summary.get("chain_verified")
    if not isinstance(chain_ok, bool):
        chain_ok = verify.get("result") == "ok" if verify.get("result") in ("ok", "broken") else None
    return {
        "id": gate_id,
        "kind": gate.get("kind"),
        "repo": gate.get("repo"),
        "package": gate.get("package") or None,
        "ref": gate.get("ref") or None,
        "created_at": gate.get("created_at"),
        "status": gate.get("status"),
        "decision": gate.get("decision"),
        "outcome": summary.get("outcome") or gate.get("status"),
        "provider_label": gate.get("provider_label"),
        "run_url": run_url if isinstance(run_url, str) and run_url.startswith("https://") else None,
        "summary": _text(summary.get("line")),
        "reviewer": {"verdict": _text(reviewer.get("verdict")), "label": _text(reviewer.get("label"))},
        "chain_verified": chain_ok,
        "gate_events": verify.get("gate_events"),
        "cloud_logging_insert_id": _text(links.get("cloud_logging_insert_id")),
        "cloud_logging_log": _text(links.get("cloud_logging_log")),
    }


def _cost(cost: dict) -> dict:
    per = cost.get("per_decision") if isinstance(cost.get("per_decision"), dict) else {}
    prices = cost.get("prices") if isinstance(cost.get("prices"), dict) else {}
    rows = [_num(row.get("usd")) for row in per.get("gates") or [] if isinstance(row, dict)]
    rows = [value for value in rows if value is not None]
    measured = bool(rows) and int(per.get("n") or 0) > 0
    return {
        "n": len(rows) if measured else 0,
        "mean_usd": _num(per.get("usd")) if measured else None,
        "median_usd": statistics.median(rows) if measured else None,
        "total_usd": round(sum(rows), 8) if measured else None,
        "label": "measured" if measured else NOT_MEASURED,
        "price_source": _text(per.get("source")),
        "prices_read_on": _text(prices.get("read_on")) or _text(per.get("read_on")),
        "price_pages": [s for s in prices.get("sources") or [] if isinstance(s, str)],
        "note": "Measured usage x list price on the date above. Not a bill.",
    }


def build_snapshot(fetch: Fetch, base_url: str, now: str | None = None, revision: str | None = None, commit: str | None = None) -> tuple[dict, list[dict]]:
    captured = now or datetime.now(timezone.utc).isoformat(timespec="seconds")
    health = _get(fetch, "/api/v1/health")
    listing = _get(fetch, "/api/v1/gates")
    decisions = _get(fetch, "/api/v1/latency/decisions")
    metrics = _get(fetch, "/api/v1/metrics/latency")
    cost = _get(fetch, "/api/v1/cost")
    prices = cost.get("prices") if isinstance(cost.get("prices"), dict) else {}

    gates = [gate for gate in listing.get("gates") or [] if isinstance(gate, dict) and gate.get("kind") in GATE_KINDS]
    live = decisions.get("live_turns") if isinstance(decisions.get("live_turns"), dict) else {}
    chain = _chain_events(fetch)
    at_capture = verify_chain(chain) if chain else {"ok": False, "index": None, "count": 0, "note": "chain not exported"}

    snapshot = {
        "schema": SCHEMA,
        "label": "Recorded snapshot",
        "captured_at": captured,
        "date": captured[:10],
        "source_url": base_url.rstrip("/"),
        "service": {
            "revision": revision,
            "commit": commit,
            "note": "Given by the operator at export time." if (revision or commit) else "The service does not expose its revision or commit.",
        },
        "models": {
            "llm": health.get("llm"),
            "provider_label": health.get("provider_label"),
            "reviewer_label": health.get("reviewer_label"),
            "live_model": health.get("live_model"),
            "live_voice": health.get("live_voice"),
            "text_model": prices.get("text_model"),
        },
        "gates": [_gate_record(fetch, gate) for gate in gates],
        "voice_latency": {
            "reply": _latency_group(live.get("reply")),
            "after_check": _latency_group(live.get("after_check")),
            "source": "/api/v1/latency/decisions live_turns, server side",
        },
        "held_to_verdict": _latency_group({**decisions, "label": "audit log held to verdict, not voice latency"}),
        "latency_cohorts": metrics.get("cohorts") if isinstance(metrics.get("cohorts"), dict) else None,
        "cost_per_decision": _cost(cost),
        "chain": {
            "file": f"snapshot-{captured[:10]}.chain.jsonl",
            "count": len(chain),
            "service_report": listing.get("chain"),
            "verified_at_capture": at_capture,
        },
    }
    return snapshot, chain


def write_snapshot(snapshot: dict, chain: list[dict], out_dir: Path) -> Path:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / snapshot["chain"]["file"]).write_text("".join(json.dumps(event, sort_keys=True) + "\n" for event in chain), encoding="utf-8")
    path = out_dir / f"snapshot-{snapshot['date']}.json"
    path.write_text(json.dumps(snapshot, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", required=True, help="service base URL")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="output folder (default ship-gate/evidence)")
    parser.add_argument("--revision", default=None, help="Cloud Run revision, if you read it yourself")
    parser.add_argument("--commit", default=None, help="git commit the revision was built from, if known")
    args = parser.parse_args(argv)
    fetch = http_fetch(args.base)
    status, _ = fetch("/api/v1/health")
    if status != 200:
        print(f"health check failed ({status}); nothing written", file=sys.stderr)
        return 1
    snapshot, chain = build_snapshot(fetch, args.base, revision=args.revision, commit=args.commit)
    path = write_snapshot(snapshot, chain, Path(args.out))
    reply = snapshot["voice_latency"]["reply"]
    print(json.dumps({"written": str(path), "gates": len(snapshot["gates"]), "chain": snapshot["chain"]["verified_at_capture"], "voice_reply_n": reply["n"], "cost_n": snapshot["cost_per_decision"]["n"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
