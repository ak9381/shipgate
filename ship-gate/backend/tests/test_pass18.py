"""One product flow. Fake model. No network."""

import json
import os
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def test_ship_service_runs_the_checklist_and_pages_the_phone(client):
    opened = client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()
    assert opened["accepted"] is True
    assert opened["live"] is False
    assert opened["live_gemini"] is False
    assert opened["decision"] != "allow"
    gate = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
    assert gate["session"]["state"] == "awaiting_decision"
    assert gate["page"]["sent"] is False
    blob = json.dumps(gate["checks"])
    assert "typosquat" in blob or "near miss" in blob
    assert "postinstall" in blob or "script" in blob
    missing = client.post("/api/v1/talk", json={"text": "ship unknown-service"})
    assert missing.status_code == 400


def test_live_pipeline_and_live_reviewer_are_not_called(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_PIPELINE", "live")
    refused = client.post("/api/v1/talk", json={"text": "ship demo-payments"})
    assert refused.status_code == 400
    assert "not called" in refused.json()["detail"]
    monkeypatch.delenv("SHIPGATE_PIPELINE", raising=False)
    monkeypatch.setenv("SHIPGATE_REVIEWER", "gemini")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "ship-gate")
    monkeypatch.delenv("SHIPGATE_ALLOW_PAID_CALLS", raising=False)
    from shipgate.reviewer import review_answer

    result = review_answer("I need this change for lodahs and I accept the risk of the install script.", {"package": "lodahs", "findings": []})
    assert result["live_gemini"] is False
    assert "not called" in result["question"].lower()
    assert "Not Gemini" in result["label"]


def test_confirm_is_bound_to_the_digest(client):
    from tests.say import reason_text

    opened = client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()
    gate = opened["gate"]
    early = client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={"text": "confirm", "artefact_sha256": gate["artefact_sha256"]},
    ).json()
    assert early["accepted"] is False
    assert early["reason"] == "reviewer has not passed"
    client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={"text": reason_text(gate), "artefact_sha256": gate["artefact_sha256"]},
    )
    spoken = client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={"text": "confirm", "artefact_sha256": gate["artefact_sha256"]},
    ).json()
    assert spoken["accepted"] is True
    assert spoken["intent"] == "go"


def test_latency_and_cost_stay_empty_without_a_real_run(client):
    client.post("/api/v1/talk", json={"text": "ship demo-payments"})
    latency = client.get("/api/v1/latency/decisions").json()
    assert latency["n"] == 0
    assert latency["median_ms"] is None
    assert latency["p95_ms"] is None
    cost = client.get("/api/v1/cost", params={"releases_per_month": 100}).json()
    # Pass 21: prices.json now has cited list prices, so the meter can price. Nothing was measured, though.
    assert cost["tokens_in"] == 0 and cost["tokens_out"] == 0
    assert not cost["usd_per_decision"]
    assert cost["live"]["measured"] is False
    assert cost["live"]["usd_per_decision"] is None


def test_each_unsafe_state_is_refused():
    from shipgate.engine import _advance_refused, _latest
    from types import SimpleNamespace

    session = SimpleNamespace(state="asking_why", decisions=[{"intent": "go", "accepted": True}])
    for status in ("paused", "stopped", "rolled_back"):
        assert _advance_refused(SimpleNamespace(status=status), session)
    closed = SimpleNamespace(state="closed", decisions=[{"intent": "go", "accepted": True}])
    assert _advance_refused(SimpleNamespace(status="awaiting"), closed) == "session closed"
    assert _latest(closed, "go") is None


def test_demo_workflow_waits_and_does_not_run_the_package(tmp_path):
    workflow = Path(__file__).resolve().parents[3] / ".github" / "workflows" / "shipgate-demo.yml"
    text = workflow.read_text(encoding="utf-8")
    doc = yaml.safe_load(text)
    step = doc["jobs"]["install"]["steps"][-1]["run"]
    assert "scripts/shipgate_install.py" in step
    assert "fixtures/demo-lodahs.json" in step
    assert "actions/checkout@11d5960a326750d5838078e36cf38b85af677262" in text
    installer = (ROOT / "scripts" / "shipgate_install.py").read_text(encoding="utf-8")
    assert "subprocess" not in installer
    assert "os.system" not in installer
    fixture = json.loads((ROOT / "fixtures" / "demo-lodahs.json").read_text(encoding="utf-8"))
    assert fixture["package_name"] == "lodahs"
    assert "postinstall" in fixture["scripts"]
    env = os.environ.copy()
    env.pop("SHIPGATE_API_URL", None)
    done = subprocess.run(
        [str(ROOT / "backend" / ".venv" / "bin" / "python"), str(ROOT / "scripts" / "shipgate_install.py"), "--fixture", str(ROOT / "fixtures" / "demo-lodahs.json")],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert done.returncode == 1
    assert "fail closed" in done.stdout
