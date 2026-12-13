"""Judge asks: measured cost per decision, Cloud Logging audit sink, chain verify, latency by source.

Every cloud path here uses a fake client. The default never dials Google.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from shipgate import audit_sink
from shipgate.cost_meter import load_prices


@pytest.fixture()
def sink(monkeypatch):
    audit_sink.reset()
    audit_sink.set_client_factory(None)
    yield monkeypatch
    audit_sink.reset()
    audit_sink.set_client_factory(None)


class FakeLogger:
    def __init__(self, fail: bool = False):
        self.rows: list[tuple[dict, dict]] = []
        self.fail = fail

    def log_struct(self, info, **kwargs):
        if self.fail:
            raise RuntimeError("fake outage")
        self.rows.append((info, kwargs))


def _open(client) -> dict:
    opened = client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()
    assert opened["accepted"] is True
    return opened


# 1. Unit economics


def test_cost_per_decision_is_null_without_a_measured_run(client):
    _open(client)
    body = client.get("/api/v1/cost", params={"releases_per_month": 100}).json()
    assert body["usd_per_decision"] is None
    assert body["usd_per_month"] is None
    assert body["per_decision"]["usd"] is None
    assert body["per_decision"]["n"] == 0
    assert body["per_decision"]["reason"] == "no measured run yet"
    assert body["per_decision"]["source"] == "measured usage x list price read 2026-12-02"
    assert body["modelled"]["label"] == "ASSUMPTION"


def test_cost_per_decision_prices_real_live_and_reviewer_usage():
    from shipgate.decision_cost import per_decision

    prices = load_prices()
    gate = SimpleNamespace(
        id="g1",
        live={"usage": {"tokens_in_audio": 1000, "tokens_out_audio": 2000, "tokens_in_text": 500, "tokens_out_text": 100, "tokens_in_other": 7}},
        review_record={"usage": {"tokens_in": 1000, "tokens_out": 200}},
    )
    events = {"g1": [{"kind": "live.turn", "payload": {"real": True}}]}
    body = per_decision([gate], events, prices)
    expected = 1000 / 1e6 * 3.00 + 2000 / 1e6 * 12.00 + 500 / 1e6 * 0.75 + 100 / 1e6 * 4.50 + 1000 / 1e6 * 0.75 + 200 / 1e6 * 3.75
    assert body["n"] == 1
    assert body["label"] == "MEASURED"
    assert body["usd"] == pytest.approx(expected)
    assert body["breakdown"]["live_out_audio"] == pytest.approx(0.024)
    assert body["breakdown"]["reviewer_in"] == pytest.approx(0.00075)
    assert body["unpriced_tokens"] == 7
    assert body["source"] == "measured usage x list price read 2026-12-02"


def test_fake_live_usage_never_counts_as_measured():
    from shipgate.decision_cost import per_decision

    gate = SimpleNamespace(id="g1", live={"usage": {"tokens_in_audio": 1000}}, review_record={})
    fake_turn = {"g1": [{"kind": "live.turn", "payload": {"real": False}}]}
    assert per_decision([gate], fake_turn, load_prices())["usd"] is None
    assert per_decision([gate], {}, load_prices())["usd"] is None


def test_missing_price_gives_no_number():
    from shipgate.decision_cost import per_decision

    gate = SimpleNamespace(id="g1", live={"usage": {"tokens_out_audio": 10}}, review_record={})
    events = {"g1": [{"kind": "live.turn", "payload": {"real": True}}]}
    body = per_decision([gate], events, {"read_on": "2026-12-02", "live": {}})
    assert body["usd"] is None
    assert "output_audio_usd_per_million" in body["reason"]


def test_junk_usage_fields_are_ignored():
    from shipgate.decision_cost import gate_usage

    gate = SimpleNamespace(id="g", live={"usage": {"tokens_in_audio": "lots", "tokens_out_audio": -4, "tokens_in_text": True}}, review_record=None)
    counts = gate_usage(gate, [{"kind": "live.turn", "payload": {"real": True}}])
    assert counts["tokens_in_audio"] == 0 and counts["tokens_out_audio"] == 0 and counts["tokens_in_text"] == 0


# 2. Audit sink


def test_audit_sink_default_never_builds_a_client(client, sink):
    sink.delenv("SHIPGATE_AUDIT_SINK", raising=False)
    built = []
    audit_sink.set_client_factory(lambda: built.append(1) or FakeLogger())
    opened = _open(client)
    audit_sink.flush()
    assert built == []
    exported = client.get(f"/api/v1/gates/{opened['gate_id']}/audit-export").json()
    assert exported["jsonPayload"]["integrated"] is False
    assert exported["sink"]["sink"] == "off"
    assert exported["sink"]["integrated"] is False


def test_audit_sink_unset_does_not_import_google_logging(client, sink):
    import sys

    sink.delenv("SHIPGATE_AUDIT_SINK", raising=False)
    sys.modules.pop("google.cloud.logging", None)
    _open(client)
    audit_sink.flush()
    assert "google.cloud.logging" not in sys.modules


def test_audit_sink_writes_every_chain_event_with_its_hash(client, sink):
    sink.setenv("SHIPGATE_AUDIT_SINK", "cloud-logging")
    sink.setenv("SHIPGATE_GCP_PROJECT", "proj-test")
    fake = FakeLogger()
    audit_sink.set_client_factory(lambda: fake)
    opened = _open(client)
    audit_sink.flush()
    hashes = [event["hash"] for event in client.get(f"/api/v1/gates/{opened['gate_id']}").json()["audit_events"]]
    assert hashes
    written = [kwargs["insert_id"] for _info, kwargs in fake.rows if _info["gate_id"] == opened["gate_id"]]
    assert written == hashes
    info, kwargs = fake.rows[0]
    for key in ("gate_id", "kind", "hash", "prev_hash", "actor", "provider_label", "time"):
        assert key in info
    assert kwargs["severity"] == "NOTICE"
    exported = client.get(f"/api/v1/gates/{opened['gate_id']}/audit-export").json()
    assert exported["jsonPayload"]["integrated"] is True
    assert exported["jsonPayload"]["label"] == "Cloud Logging audit sink"
    assert "Gemini Enterprise governance" not in json.dumps(exported).replace("not a Gemini Enterprise governance", "")
    assert exported["insertIds"] == hashes
    assert exported["logName"] == "projects/proj-test/logs/shipgate-audit"
    lines = [json.loads(line) for line in client.get("/api/v1/audit/export").text.splitlines() if line]
    assert all(line["x_shipgate_sink"]["integrated"] for line in lines)
    assert lines[0]["x_shipgate_sink"]["insertId"] == lines[0]["insertId"]


def test_audit_sink_failure_never_blocks_or_allows_a_gate(client, sink):
    sink.setenv("SHIPGATE_AUDIT_SINK", "cloud-logging")
    audit_sink.set_client_factory(lambda: FakeLogger(fail=True))
    opened = _open(client)
    audit_sink.flush()
    assert opened["status"] in {"awaiting", "held"}
    assert opened["gate"]["decision"] != "allow"
    exported = client.get(f"/api/v1/gates/{opened['gate_id']}/audit-export").json()
    assert exported["jsonPayload"]["integrated"] is False
    assert exported["jsonPayload"]["label"] == "Gemini Enterprise-ready"
    assert exported["sink"]["failed"] >= 1
    assert "RuntimeError" in exported["sink"]["last_error"]


def test_audit_sink_without_the_library_records_an_error(client, sink):
    sink.setenv("SHIPGATE_AUDIT_SINK", "cloud-logging")

    def missing():
        raise ModuleNotFoundError("google.cloud.logging")

    audit_sink.set_client_factory(missing)
    opened = _open(client)
    audit_sink.flush()
    status = client.get(f"/api/v1/gates/{opened['gate_id']}/audit-verify").json()["sink"]
    assert status["integrated"] is False
    assert "ModuleNotFoundError" in status["last_error"]


def test_unknown_sink_value_writes_nothing(client, sink):
    sink.setenv("SHIPGATE_AUDIT_SINK", "bigquery-maybe")
    fake = FakeLogger()
    audit_sink.set_client_factory(lambda: fake)
    _open(client)
    audit_sink.flush()
    assert fake.rows == []
    assert audit_sink.status()["sink"] == "unknown"


# 3. Chain verify


def test_audit_verify_reports_ok_then_broken(client, sink):
    from shipgate.store import store

    opened = _open(client)
    body = client.get(f"/api/v1/gates/{opened['gate_id']}/audit-verify").json()
    assert body["result"] == "ok"
    assert body["read_only"] is True
    assert body["gate_events"] >= 1
    before = [dict(event) for event in store.events]
    store.events[0]["payload"] = {"tampered": True}
    broken = client.get(f"/api/v1/gates/{opened['gate_id']}/audit-verify").json()
    assert broken["result"] == "broken"
    assert broken["broken_at"] == 0
    store.events[:] = before
    assert client.get("/api/v1/gates/nope/audit-verify").status_code == 404


def test_audit_verify_keeps_an_old_fork_on_record_and_says_what_verifies_since(client, sink):
    from shipgate.chain import event_hash
    from shipgate.store import store

    first = _open(client)
    count = len(store.events)
    # A sealed event that points at the wrong predecessor: what a lost write by a second instance leaves.
    fork = dict(store.events[count - 1])
    fork["prev_hash"] = "f" * 64
    fork["hash"] = event_hash(fork["prev_hash"], fork["gate_id"], fork["kind"], fork["payload"], fork["ts"])
    store.events[count - 1] = fork
    second = _open(client)  # appended after the break, linked to the fork's hash
    body = client.get(f"/api/v1/gates/{second['gate_id']}/audit-verify").json()
    assert body["result"] == "broken" and body["ok"] is False
    assert body["broken_at"] == count - 1 and body["broken_gate_id"] == first["gate_id"]
    assert body["break_count"] == 1 and body["breaks"][0]["reason"] == "link"
    assert body["verified_since"] == count - 1
    assert body["gate_in_verified_span"] is True
    assert "stays on record" in body["verified_since_note"]
    older = client.get(f"/api/v1/gates/{first['gate_id']}/audit-verify").json()
    assert older["gate_in_verified_span"] is False


# 4. Latency by source


def _decision_events(gate_id: str, start: str, end: str, real_live: bool) -> list[dict]:
    rows = [
        {"gate_id": gate_id, "kind": "gate.opened", "ts": start, "payload": {}},
        {"gate_id": gate_id, "kind": "page.pushed", "ts": start, "payload": {}},
        {"gate_id": gate_id, "kind": "voice.alerted", "ts": start, "payload": {}},
        {"gate_id": gate_id, "kind": "reviewer.verdict", "ts": end, "payload": {"verdict": "pass"}},
        {"gate_id": gate_id, "kind": "tool.go", "ts": end, "payload": {}},
    ]
    if real_live:
        rows.append({"gate_id": gate_id, "kind": "live.turn", "ts": end, "payload": {"real": True}})
    return rows


def test_latency_sources_keep_scripted_off_the_main_view():
    from shipgate.latency_sources import by_source

    gates = [SimpleNamespace(id="s1", live={}, latency={})]
    events = {"s1": _decision_events("s1", "2026-12-02T10:00:00+00:00", "2026-12-02T10:00:02+00:00", False)}
    body = by_source(gates, events)
    assert body["sources"]["scripted"]["n"] == 1
    assert body["sources"]["gemini-live"]["n"] == 0
    assert body["sources"]["device"]["n"] == 0
    assert body["main"] is None


def test_latency_sources_count_real_live_and_device():
    from shipgate.latency_sources import by_source

    gates = [
        SimpleNamespace(id="l1", live={"turn_latency_ms": [410.0, 520.0]}, latency={}),
        SimpleNamespace(id="d1", live={}, latency={"t0_ci_event_ns": 0, "t4_ship_or_hold_ns": 3_000_000_000}),
    ]
    events = {"l1": _decision_events("l1", "2026-12-02T10:00:00+00:00", "2026-12-02T10:00:05+00:00", True)}
    body = by_source(gates, events)
    assert body["sources"]["gemini-live"]["n"] == 1
    assert body["sources"]["gemini-live"]["median_ms"] == 5000.0
    assert body["sources"]["gemini-live"]["turns"]["n"] == 2
    assert body["sources"]["device"]["n"] == 1
    assert body["sources"]["scripted"]["n"] == 0
    assert body["main"]["source"] == "gemini-live"


def test_latency_route_has_sources(client):
    _open(client)
    body = client.get("/api/v1/latency/decisions").json()
    assert set(body["sources"]) == {"gemini-live", "device", "scripted"}
    assert body["main"] is None


# 5. Release workflow step (scripts/ci_release_gate.py), driven through the test client


def _release_script():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "scripts" / "ci_release_gate.py"
    spec = importlib.util.spec_from_file_location("ci_release_gate", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _route(client, phone):
    def call(method, url, raw=None, headers=None, timeout=20):
        path = url.removeprefix("https://gate.test")
        if method == "GET":
            response = client.get(path)
            if path.startswith("/api/v1/gates/") and response.status_code == 200:
                phone(response.json())
        else:
            response = client.request(method, path, content=raw or b"", headers={"content-type": "application/json", **(headers or {})})
        return response.status_code, response.json()

    return call


def test_release_artefact_is_stable_per_commit():
    script = _release_script()
    assert script.build_artefact("abc") == script.build_artefact("abc")
    assert script.build_artefact("abc") != script.build_artefact("abd")


def test_release_step_binds_only_after_a_spoken_go(client, monkeypatch):
    from tests.say import reason_text

    script = _release_script()
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", "test-only-secret")
    spoke = []

    def phone(gate):
        if spoke or not gate.get("session_id"):
            return
        spoke.append(1)
        session = gate["session_id"]
        client.post(f"/api/v1/voice/{session}/utterance", json={"text": reason_text(gate), "artefact_sha256": gate["artefact_sha256"]})
        client.post(f"/api/v1/voice/{session}/utterance", json={"text": "go", "artefact_sha256": gate["artefact_sha256"]})

    monkeypatch.setattr(script, "call", _route(client, phone))
    monkeypatch.setattr("sys.argv", ["ci_release_gate.py", "--api", "https://gate.test", "--commit-sha", "c1", "--wait-seconds", "5", "--poll-seconds", "0.01"])
    assert script.main() == 0
    gate = client.get("/api/v1/gates").json()["gates"][0]
    assert gate["status"] == "rolling_out"
    assert script.verified_ship(gate, gate["artefact_sha256"])


def test_release_step_fails_closed_without_a_go(client, monkeypatch):
    script = _release_script()
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", "test-only-secret")
    monkeypatch.setattr(script, "call", _route(client, lambda gate: None))
    monkeypatch.setattr("sys.argv", ["ci_release_gate.py", "--api", "https://gate.test", "--wait-seconds", "0.3", "--poll-seconds", "0.01"])
    assert script.main() == 1


def test_release_step_fails_closed_on_a_stop(client, monkeypatch):
    script = _release_script()
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", "test-only-secret")
    monkeypatch.setattr(script, "call", _route(client, lambda gate: client.post(f"/api/v1/gates/{gate['id']}/stop")))
    monkeypatch.setattr("sys.argv", ["ci_release_gate.py", "--api", "https://gate.test", "--wait-seconds", "5", "--poll-seconds", "0.01"])
    assert script.main() == 1


def test_release_step_needs_the_secret_for_a_deployed_gate(monkeypatch):
    script = _release_script()
    monkeypatch.delenv("SHIPGATE_CI_HMAC_SECRET", raising=False)
    monkeypatch.setattr("sys.argv", ["ci_release_gate.py", "--api", "https://gate.test"])
    monkeypatch.setattr(script, "call", lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not dial")))
    assert script.main() == 1


def test_release_workflow_is_pinned_and_fails_closed():
    import re
    from pathlib import Path

    import yaml

    path = Path(__file__).resolve().parents[3] / ".github" / "workflows" / "ship-gate-release.yml"
    text = path.read_text(encoding="utf-8")
    doc = yaml.safe_load(text)
    for step in doc["jobs"]["release"]["steps"]:
        if "uses" in step and not step["uses"].startswith("./"):
            assert re.search(r"@[0-9a-f]{40}$", step["uses"]), step["uses"]
    assert "${{ secrets.SHIPGATE_CI_HMAC_SECRET }}" in text
    assert "${{ vars.SHIPGATE_API_URL }}" in text
    assert "continue-on-error" not in text
    assert "|| true" not in text
    assert "scripts/ci_release_gate.py" in text


def test_release_installs_the_pinned_package_only_after_the_gate():
    from pathlib import Path

    import yaml

    root = Path(__file__).resolve().parents[3]
    package = json.loads((root / "ship-gate" / "demo-release" / "package.json").read_text(encoding="utf-8"))
    assert package["dependencies"] == {"esbuild": "0.28.2"}
    lock = json.loads((root / "ship-gate" / "demo-release" / "package-lock.json").read_text(encoding="utf-8"))
    assert lock["packages"]["node_modules/esbuild"]["version"] == "0.28.2"
    steps = yaml.safe_load((root / ".github" / "workflows" / "ship-gate-release.yml").read_text(encoding="utf-8"))["jobs"]["release"]["steps"]
    runs = [step.get("run", "") for step in steps]
    gate_at = next(i for i, text in enumerate(runs) if "ci_release_gate.py --commit-sha" in text)
    install_at = next(i for i, text in enumerate(runs) if "npm ci" in text)
    assert gate_at < install_at
    assert not any("npm" in text for text in runs[:gate_at + 1])
    assert "BOUND_DIGEST" in runs[install_at]
