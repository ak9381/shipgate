"""Production paths stay off. Fakes stand in for Vertex, Live, Logging, and BigQuery."""

import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def test_paid_off_does_not_build_a_client(monkeypatch):
    from shipgate.llm import GeminiProvider, PaidCallsDisabled

    called = []
    monkeypatch.setattr("shipgate.llm.client_options", lambda: called.append("options") or {})
    monkeypatch.delenv("SHIPGATE_ALLOW_PAID_CALLS", raising=False)
    with pytest.raises(PaidCallsDisabled):
        GeminiProvider().complete("evidence", "draft")
    assert called == []


def test_vertex_project_comes_from_the_environment(monkeypatch):
    from shipgate.llm import client_options

    monkeypatch.setenv("SHIPGATE_GCP_PROJECT", "proj-from-env")
    monkeypatch.setenv("SHIPGATE_GCP_REGION", "asia-south1")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("SHIPGATE_GEMINI_LOCATION", raising=False)
    monkeypatch.delenv("SHIPGATE_LIVE_REGION", raising=False)
    # Text models use their own location (gemini-3.8-flash is not served in a single region); Live uses the region.
    assert client_options() == {"vertexai": True, "project": "proj-from-env", "location": "global"}
    assert client_options("live") == {"vertexai": True, "project": "proj-from-env", "location": "asia-south1"}
    text = (ROOT / "backend" / "shipgate" / "llm.py").read_text(encoding="utf-8")
    assert "proj-from-env" not in text


def test_call_cap_stops_before_another_dial(monkeypatch):
    from shipgate.llm import GeminiProvider, PaidCallsDisabled, reset_budget

    reset_budget()
    dials = []
    monkeypatch.setenv("SHIPGATE_ALLOW_PAID_CALLS", "1")
    monkeypatch.setenv("SHIPGATE_MAX_CALLS", "1")
    monkeypatch.setenv("GEMINI_API_KEY", "not-a-real-key")
    monkeypatch.setattr("shipgate.llm.call_gemini", lambda evidence, draft: dials.append(1) or draft)
    GeminiProvider().complete("evidence", "draft")
    with pytest.raises(PaidCallsDisabled):
        GeminiProvider().complete("evidence", "draft")
    assert dials == [1]
    reset_budget()


def test_live_socket_stays_off(client):
    with client.websocket_connect("/ws/live/missing") as socket:
        message = socket.receive_json()
    assert message["type"] == "relay_off"
    assert message["live_gemini"] is False
    assert message["credential_in_app"] is False


def test_cloud_sinks_are_off_until_a_fake_client_is_injected(monkeypatch):
    from shipgate.governance import BigQuerySink, CloudLoggingSink, review_record

    event = {
        "ts": "2026-11-30T00:00:00Z",
        "kind": "voice.decision",
        "gate_id": "g1",
        "hash": "abc",
        "prev_hash": "0" * 64,
        "payload": {"artefact_sha256": "f" * 64},
    }
    record = review_record(event)
    assert record["gemini_enterprise_api"] is False
    monkeypatch.delenv("SHIPGATE_CLOUD_LOGGING", raising=False)
    monkeypatch.delenv("SHIPGATE_BIGQUERY", raising=False)
    logs = []
    CloudLoggingSink(client=type("C", (), {"log_struct": lambda self, row: logs.append(row)})()).emit(event)
    assert logs == []
    monkeypatch.setenv("SHIPGATE_CLOUD_LOGGING", "1")
    monkeypatch.setenv("SHIPGATE_BIGQUERY", "1")
    monkeypatch.setenv("SHIPGATE_BIGQUERY_TABLE", "audit.events")
    rows = []
    CloudLoggingSink(client=type("C", (), {"log_struct": staticmethod(lambda row: logs.append(row))})()).emit(event)
    BigQuerySink(client=type("B", (), {"insert_rows_json": staticmethod(lambda table, batch: rows.append((table, batch)))})()).emit(event)
    assert logs[0]["action"] == "voice.decision"
    assert rows[0][0] == "audit.events"


def test_verify_chain_file(tmp_path):
    import importlib.util

    from shipgate.chain import event_hash

    spec = importlib.util.spec_from_file_location("verify_chain", ROOT / "scripts" / "verify_chain.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    path = tmp_path / "audit.jsonl"
    prev = "0" * 64
    payload = {"ok": True}
    ts = "2026-11-30T00:00:00Z"
    digest = event_hash(prev, "g1", "gate.opened", payload, ts)
    path.write_text(
        json.dumps({"gate_id": "g1", "kind": "gate.opened", "payload": payload, "ts": ts, "prev_hash": prev, "hash": digest})
        + "\n",
        encoding="utf-8",
    )
    report = module.verify_file(path)
    assert report["ok"] is True
    assert "Gemini Enterprise API" in report["note"]


def test_device_mark_and_unmeasured_report(client, tmp_path):
    from shipgate.device_latency import percentiles

    opened = client.post(
        "/api/v1/install/check",
        json={"package_name": "demo-payments", "version": "0.1.0", "scripts": {}, "dependencies": [], "file_names": []},
    ).json()
    marked = client.post(
        f"/api/v1/voice/{opened['session_id']}/device-mark",
        json={"mark": "t1_alert_spoken_on_phone_ns", "ns": 10},
    ).json()
    assert marked["ok"] is True
    viewed = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
    assert viewed["latency"]["t1_alert_spoken_on_phone_ns"] == 10
    empty = percentiles([])
    assert empty["n"] == 0
    assert empty["label"] == "not measured"
    assert empty["p50_ms"] is None
    measured = percentiles(
        [
            {"t0_ci_event_ns": 0, "t4_ship_or_hold_ns": 2_000_000},
            {"t0_ci_event_ns": 0, "t4_ship_or_hold_ns": 4_000_000},
        ]
    )
    assert measured["label"] == "MEASURED"
    assert measured["n"] == 2
    assert measured["live_gemini"] is False


def test_measured_economics_stay_empty_and_modelled_totals_stay(client):
    body = client.get("/api/v1/economics").json()
    assert body["result"]["monthly_total_usd"] == 1.6021875
    assert body["result"]["per_dev_usd"] == 0.16021875
    assert body["per_decision"]["usd"] == 0.04066875
    assert body["measured"]["n"] == 0
    assert body["measured"]["label"] == "not measured"
    assert body["measured"]["usd"] is None


def test_demo_plan_is_ninety_seconds_and_not_live():
    import importlib.util

    spec = importlib.util.spec_from_file_location("demo_story", ROOT / "scripts" / "demo_story.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.PACE_SECONDS == 90
    beats = module.plan()
    assert [item["beat"] for item in beats] == [
        "npm",
        "maven",
        "clean",
        "reviewer",
        "deploy",
        "listen",
        "go",
        "ship",
        "alert",
        "barge",
        "hold",
    ]
    assert all(item["live_gemini"] is False for item in beats)


def test_deploy_script_does_not_deploy():
    done = subprocess.run(["sh", str(ROOT / "deploy" / "cloud-run.sh")], capture_output=True, text=True, check=False)
    assert done.returncode == 2
    assert "not deployed" in done.stdout
    text = (ROOT / "deploy" / "cloud-run.sh").read_text(encoding="utf-8")
    assert "Secret Manager" in text
    assert "AKIA" not in text


def test_live_workflow_is_unrun_and_uses_hmac():
    import yaml

    text = (ROOT.parents[0] / ".github" / "workflows" / "shipgate-live.yml").read_text(encoding="utf-8")
    assert "This file has not been run on GitHub Actions" in text
    assert "http://127.0.0.1" not in text
    assert "localhost" not in text
    assert "--boot" not in text
    doc = yaml.safe_load(text)
    env = doc["jobs"]["gate"]["env"]
    assert env["SHIPGATE_LLM"] == "fake"
    assert env["SHIPGATE_CI_HMAC_SECRET"] == "${{ secrets.SHIPGATE_CI_HMAC_SECRET }}"
    run = doc["jobs"]["gate"]["steps"][-1]["run"]
    assert "scripts/ci_pipeline.py" in run
    assert "device_latency_report.py" in run


def test_phone_relay_source_has_no_google_credential():
    app = (ROOT / "packages" / "mobile-expo" / "app.json").read_text(encoding="utf-8")
    voice = (ROOT / "packages" / "mobile-expo" / "src" / "deviceVoice.ts").read_text(encoding="utf-8")
    assert "NSMicrophoneUsageDescription" in app
    assert "RECORD_AUDIO" in app
    assert "GEMINI_API_KEY" not in voice
    done = subprocess.run(
        ["node", "--experimental-strip-types", "checks/deviceVoice.check.ts"],
        cwd=str(ROOT / "packages" / "mobile-expo"),
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert "deviceVoice ok" in done.stdout


def test_product_slot_stays_empty():
    from shipgate.governance import GoogleProductSink

    assert GoogleProductSink().status()["product"] is None
    assert GoogleProductSink().status()["configured"] is False
