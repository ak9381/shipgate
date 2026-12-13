"""Dated evidence snapshot: export from the live service, load on startup, serve, and re-verify offline.

Nothing here dials the network. The exporter runs on a fake fetch.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from shipgate import evidence_snapshot
from shipgate.chain import GENESIS, event_hash

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


def _script(name: str):
    spec = importlib.util.spec_from_file_location(f"snap_{name}", SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _chain(n: int = 4) -> list[dict]:
    prev = GENESIS
    events = []
    for index in range(n):
        gate_id = "g_a" if index % 2 == 0 else "g_b"
        payload = {"step": index}
        ts = f"2026-12-06T10:00:0{index}+00:00"
        digest = event_hash(prev, gate_id, "test.event", payload, ts)
        events.append({"gate_id": gate_id, "kind": "test.event", "payload": payload, "ts": ts, "prev_hash": prev, "hash": digest})
        prev = digest
    return events


def _write_snapshot(directory: Path, date: str, events: list[dict] | None = None, **extra) -> Path:
    body = {
        "schema": evidence_snapshot.SCHEMA,
        "label": "Recorded snapshot",
        "captured_at": f"{date}T12:00:00+00:00",
        "date": date,
        "voice_latency": {"reply": {"n": 3, "median_ms": 812.0, "p95_ms": 990.0, "definition": "reply"}},
        **extra,
    }
    if events is not None:
        chain_name = f"snapshot-{date}.chain.jsonl"
        (directory / chain_name).write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
        body["chain"] = {"file": chain_name, "count": len(events)}
    path = directory / f"snapshot-{date}.json"
    path.write_text(json.dumps(body), encoding="utf-8")
    return path


# ---------------------------------------------------------------- loader


def test_no_directory_means_no_snapshot(tmp_path):
    assert evidence_snapshot.load_snapshot(tmp_path / "missing") is None


def test_empty_directory_means_no_snapshot(tmp_path):
    assert evidence_snapshot.load_snapshot(tmp_path) is None


def test_newest_dated_snapshot_wins(tmp_path):
    _write_snapshot(tmp_path, "2026-12-05")
    _write_snapshot(tmp_path, "2026-12-06")
    (tmp_path / "snapshot-notes.json").write_text("{}", encoding="utf-8")
    snap = evidence_snapshot.load_snapshot(tmp_path)
    assert snap is not None
    assert snap["date"] == "2026-12-06"
    assert snap["served_from"] == "snapshot-2026-12-06.json"


def test_corrupt_newest_fails_closed(tmp_path):
    _write_snapshot(tmp_path, "2026-12-05")
    (tmp_path / "snapshot-2026-12-06.json").write_text("{not json", encoding="utf-8")
    assert evidence_snapshot.load_snapshot(tmp_path) is None


@pytest.mark.parametrize("body", [[], {"captured_at": "x"}, {"schema": "other/1", "captured_at": "x"}, {"schema": evidence_snapshot.SCHEMA}])
def test_wrong_shape_fails_closed(tmp_path, body):
    (tmp_path / "snapshot-2026-12-06.json").write_text(json.dumps(body), encoding="utf-8")
    assert evidence_snapshot.load_snapshot(tmp_path) is None


def test_loader_re_verifies_bundled_chain(tmp_path):
    _write_snapshot(tmp_path, "2026-12-06", events=_chain())
    snap = evidence_snapshot.load_snapshot(tmp_path)
    assert snap["chain_offline"] == {
        "ok": True, "index": None, "count": 4, "file": "snapshot-2026-12-06.chain.jsonl",
        "break_count": 0, "breaks": [], "verified_since": 0,
    }


def test_loader_reports_tampered_chain(tmp_path):
    events = _chain()
    events[2]["payload"] = {"step": 99}
    _write_snapshot(tmp_path, "2026-12-06", events=events)
    snap = evidence_snapshot.load_snapshot(tmp_path)
    assert snap["chain_offline"]["ok"] is False
    assert snap["chain_offline"]["index"] == 2


def test_loader_missing_chain_file_is_not_verified(tmp_path):
    _write_snapshot(tmp_path, "2026-12-06", events=_chain())
    (tmp_path / "snapshot-2026-12-06.chain.jsonl").unlink()
    snap = evidence_snapshot.load_snapshot(tmp_path)
    assert snap["chain_offline"]["ok"] is False
    assert snap["chain_offline"]["note"] == "chain file missing or unreadable"


# ---------------------------------------------------------------- route


def test_route_404_when_no_snapshot(client, monkeypatch, tmp_path):
    monkeypatch.setenv("SHIPGATE_EVIDENCE_DIR", str(tmp_path))
    evidence_snapshot.reload()
    response = client.get("/api/v1/evidence/snapshot")
    assert response.status_code == 404
    evidence_snapshot.reload()


def test_route_serves_snapshot(client, monkeypatch, tmp_path):
    _write_snapshot(tmp_path, "2026-12-06", events=_chain())
    monkeypatch.setenv("SHIPGATE_EVIDENCE_DIR", str(tmp_path))
    evidence_snapshot.reload()
    response = client.get("/api/v1/evidence/snapshot")
    assert response.status_code == 200
    body = response.json()
    assert body["label"] == "Recorded snapshot"
    assert body["date"] == "2026-12-06"
    assert body["voice_latency"]["reply"]["n"] == 3
    assert body["chain_offline"]["ok"] is True
    monkeypatch.delenv("SHIPGATE_EVIDENCE_DIR")
    evidence_snapshot.reload()


def test_startup_loads_snapshot(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from shipgate.main import app

    _write_snapshot(tmp_path, "2026-12-07")
    monkeypatch.setenv("SHIPGATE_EVIDENCE_DIR", str(tmp_path))
    evidence_snapshot.reload()
    with TestClient(app) as test_client:
        assert test_client.get("/api/v1/evidence/snapshot").json()["date"] == "2026-12-07"
    monkeypatch.delenv("SHIPGATE_EVIDENCE_DIR")
    evidence_snapshot.reload()


# ---------------------------------------------------------------- verify_snapshot.py


def test_verify_script_accepts_synthetic_chain(tmp_path):
    verify = _script("verify_snapshot")
    _write_snapshot(tmp_path, "2026-12-06", events=_chain(6))
    report = verify.verify_path(tmp_path / "snapshot-2026-12-06.json")
    assert report["ok"] is True and report["count"] == 6
    assert verify.main([str(tmp_path / "snapshot-2026-12-06.chain.jsonl")]) == 0


def test_verify_script_rejects_tampered_chain(tmp_path):
    verify = _script("verify_snapshot")
    events = _chain(6)
    events[3]["ts"] = "2026-12-06T11:00:00+00:00"
    _write_snapshot(tmp_path, "2026-12-06", events=events)
    report = verify.verify_path(tmp_path / "snapshot-2026-12-06.chain.jsonl")
    assert report == {"ok": False, "index": 3, "count": 6}
    assert verify.main([str(tmp_path / "snapshot-2026-12-06.json")]) == 1


def test_verify_script_matches_server_hash():
    verify = _script("verify_snapshot")
    assert verify.event_hash(GENESIS, "g", "k", {"a": 1}, "t") == event_hash(GENESIS, "g", "k", {"a": 1}, "t")


# ---------------------------------------------------------------- export_evidence.py


def _fake_service(voice_n: int = 0, cost_rows: list[float] | None = None):
    events = _chain(4)
    gates = [
        {
            "id": "g_a",
            "kind": "ci",
            "repo": "chai-shop",
            "package": "chai-pay-sdk@1.4.1",
            "ref": "feature/x",
            "status": "blocked",
            "decision": "block",
            "created_at": "2026-12-06T10:00:00+00:00",
            "provider_label": "gemini",
            "ci": {"run_url": "https://github.com/example/chai-shop/actions/runs/1"},
        },
        {"id": "g_b", "kind": "preinstall", "repo": "dev-laptop", "package": "esbuild@0.28.2", "status": "shipped", "decision": "pass", "created_at": "2026-12-06T10:01:00+00:00"},
        {"id": "g_c", "kind": "release", "repo": "demo", "status": "shipped"},
    ]
    reply = {"label": "Gemini's reply: end of your voice to its first audio", "n": voice_n, "median_ms": 800.0 if voice_n else None, "p95_ms": 950.0 if voice_n else None}
    cost_rows = cost_rows or []
    per = (
        {"usd": sum(cost_rows) / len(cost_rows), "n": len(cost_rows), "label": "MEASURED", "gates": [{"gate_id": "g_a", "usd": u} for u in cost_rows], "read_on": "2026-12-02", "source": "measured usage x list price read 2026-12-02"}
        if cost_rows
        else {"usd": None, "n": 0, "label": "not measured", "gates": [], "read_on": "2026-12-02", "source": "measured usage x list price read 2026-12-02"}
    )
    export_lines = "".join(
        json.dumps({"insertId": e["hash"], "labels": {"prev_hash": e["prev_hash"]}, "protoPayload": {"request": {k: e[k] for k in ("gate_id", "kind", "payload", "ts")}, "response": {"hash": e["hash"]}}}) + "\n"
        for e in events
    )
    routes = {
        "/api/v1/health": {"ok": True, "llm": "gemini", "provider_label": "gemini", "reviewer_label": "gemini-reviewer", "live_model": "gemini-live-x", "live_voice": "V"},
        "/api/v1/gates": {"gates": gates, "chain": {"ok": True, "count": 4}},
        "/api/v1/gates/g_a/summary": {"line": "Blocked at 10:00 UTC: chai-shop.", "outcome": "blocked", "reviewer": {"verdict": "block", "label": "gemini-reviewer"}, "chain_verified": True, "links": {"cloud_logging_insert_id": "abc", "cloud_logging_log": "projects/p/logs/l"}},
        "/api/v1/gates/g_b/summary": {"line": "Shipped.", "outcome": "shipped", "reviewer": {"verdict": "", "label": ""}, "chain_verified": True, "links": {}},
        "/api/v1/gates/g_a/audit-verify": {"result": "ok", "chain_count": 4, "gate_events": 2},
        "/api/v1/gates/g_b/audit-verify": {"result": "ok", "chain_count": 4, "gate_events": 2},
        "/api/v1/latency/decisions": {"n": 0, "median_ms": None, "p95_ms": None, "live_turns": {"n": voice_n, "reply": reply, "after_check": {"label": "After a check", "n": 0, "median_ms": None, "p95_ms": None}}},
        "/api/v1/metrics/latency": {"cohorts": {}},
        "/api/v1/cost": {"per_decision": per, "prices": {"read_on": "2026-12-02", "sources": ["https://example.test/pricing"], "text_model": "gemini-flash-x"}},
    }

    def fetch(path: str):
        if path == "/api/v1/audit/export":
            return 200, export_lines
        if path in routes:
            return 200, routes[path]
        return 404, {}

    return fetch, events


def test_export_builds_labelled_snapshot_without_inventing(tmp_path):
    export = _script("export_evidence")
    fetch, events = _fake_service(voice_n=0)
    snap, chain = export.build_snapshot(fetch, base_url="https://svc.test", now="2026-12-06T12:00:00+00:00")
    assert snap["schema"] == evidence_snapshot.SCHEMA
    assert snap["date"] == "2026-12-06"
    assert [g["id"] for g in snap["gates"]] == ["g_a", "g_b"]
    ci = snap["gates"][0]
    assert ci["run_url"] == "https://github.com/example/chai-shop/actions/runs/1"
    assert ci["summary"] == "Blocked at 10:00 UTC: chai-shop."
    assert ci["reviewer"] == {"verdict": "block", "label": "gemini-reviewer"}
    assert ci["chain_verified"] is True
    assert ci["cloud_logging_insert_id"] == "abc"
    assert snap["gates"][1]["run_url"] is None
    reply = snap["voice_latency"]["reply"]
    assert reply["n"] == 0 and reply["median_ms"] is None and reply["label"] == "not measured"
    assert snap["cost_per_decision"]["n"] == 0
    assert snap["cost_per_decision"]["median_usd"] is None
    assert snap["cost_per_decision"]["label"] == "not measured"
    assert snap["service"]["revision"] is None
    assert snap["models"]["reviewer_label"] == "gemini-reviewer"
    assert chain == events
    assert snap["chain"]["verified_at_capture"]["ok"] is True


def test_export_carries_measured_numbers(tmp_path):
    export = _script("export_evidence")
    fetch, _ = _fake_service(voice_n=3, cost_rows=[0.001, 0.003, 0.002])
    snap, _ = export.build_snapshot(fetch, base_url="https://svc.test", now="2026-12-06T12:00:00+00:00")
    reply = snap["voice_latency"]["reply"]
    assert reply == {"n": 3, "median_ms": 800.0, "p95_ms": 950.0, "definition": "Gemini's reply: end of your voice to its first audio", "label": "measured"}
    cost = snap["cost_per_decision"]
    assert cost["n"] == 3 and cost["median_usd"] == 0.002 and cost["total_usd"] == pytest.approx(0.006)
    assert cost["prices_read_on"] == "2026-12-02"


def test_export_writes_loadable_files(tmp_path):
    export = _script("export_evidence")
    fetch, _ = _fake_service(voice_n=3)
    snap, chain = export.build_snapshot(fetch, base_url="https://svc.test", now="2026-12-06T12:00:00+00:00")
    path = export.write_snapshot(snap, chain, tmp_path)
    assert path.name == "snapshot-2026-12-06.json"
    loaded = evidence_snapshot.load_snapshot(tmp_path)
    assert loaded["chain_offline"]["ok"] is True
    assert _script("verify_snapshot").main([str(path)]) == 0


def test_export_survives_missing_endpoints():
    export = _script("export_evidence")

    def fetch(path):
        return 503, {}

    snap, chain = export.build_snapshot(fetch, base_url="https://svc.test", now="2026-12-06T12:00:00+00:00")
    assert snap["gates"] == []
    assert snap["voice_latency"]["reply"]["label"] == "not measured"
    assert snap["cost_per_decision"]["label"] == "not measured"
    assert chain == []
    assert snap["chain"]["verified_at_capture"]["ok"] is False
