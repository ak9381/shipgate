"""A CI gate is shipped by the pipeline, not the phone (review 4 Dec 2026, S2).

The pipeline re-hashes the artefact it is about to deploy and sends X-Shipgate-Artefact-Sha256. A ship call
without that header on a gate opened by the CI webhook is refused (409) and changes nothing, so the phone can
never beat the pipeline's own re-hash or its one-bit tamper test. Install gates keep their flow.
"""

from __future__ import annotations

import hashlib
import importlib.util
from pathlib import Path

import pytest

from tests.say import say_reason

ROOT = Path(__file__).resolve().parents[2]
PHONE = Path(__file__).resolve().parents[1] / "shipgate" / "static" / "phone.js"


def _ci_bound(client) -> tuple[str, str, str]:
    opened = client.post("/api/v1/ci/webhook", json={"repo": "demo-payments", "files": {"README.md": "x"}})
    assert opened.status_code == 200, opened.text
    body = opened.json()
    gid, sid, sha = body["id"], body["session_id"], body["artefact_sha256"]
    assert body["kind"] == "ci"
    assert say_reason(client, sid, sha).json()["accepted"] is True
    go = client.post(f"/api/v1/voice/{sid}/utterance", json={"text": "go", "artefact_sha256": sha}).json()
    assert go["accepted"] is True, go
    return gid, sid, sha


def test_headerless_ship_on_a_ci_gate_is_refused_and_changes_nothing(client):
    gid, sid, sha = _ci_bound(client)
    before = client.get(f"/api/v1/gates/{gid}").json()["status"]
    refused = client.post(f"/api/v1/gates/{gid}/tools/ship", headers={"X-Shipgate-Voice-Session": sid})
    assert refused.status_code == 409
    assert "pipeline" in refused.json()["reason"]
    gate = client.get(f"/api/v1/gates/{gid}").json()
    assert gate["status"] == before
    assert gate["session"]["state"] == "bound"
    # The pipeline's own call with its re-hash then ships.
    shipped = client.post(
        f"/api/v1/gates/{gid}/tools/ship",
        headers={"X-Shipgate-Voice-Session": sid, "X-Shipgate-Artefact-Sha256": "sha256:" + sha},
    )
    assert shipped.status_code == 200, shipped.text
    assert shipped.json()["status"] == "rolling_out"


def test_a_repeat_pipeline_ship_does_not_reset_a_widened_rollout(client):
    gid, sid, sha = _ci_bound(client)
    headers = {"X-Shipgate-Voice-Session": sid, "X-Shipgate-Artefact-Sha256": "sha256:" + sha}
    assert client.post(f"/api/v1/gates/{gid}/tools/ship", headers=headers).status_code == 200
    from shipgate.store import store

    store.get_gate(gid).rollout["percent"] = 50
    again = client.post(f"/api/v1/gates/{gid}/tools/ship", headers=headers)
    assert again.status_code == 200
    assert client.get(f"/api/v1/gates/{gid}").json()["rollout"]["percent"] == 50


def test_phone_does_not_call_ship_for_ci_gates():
    source = PHONE.read_text(encoding="utf-8")
    assert "Bound. The pipeline re-checks the bytes, then deploys." in source
    # Every place that used to ship after a bound go goes through shipOrWait, and only shipOrWait calls ship.
    assert source.count('callTool("ship")') == 1
    assert source.count("shipOrWait()") >= 3
    body = source.split("function shipOrWait()")[1].split("\n}\n")[0]
    assert 'if (!ciGate()) return callTool("ship");' in body
    assert 'g.kind === "ci"' in source.split("function ciGate()")[1].split("\n}\n")[0]


@pytest.fixture()
def ci():
    spec = importlib.util.spec_from_file_location("ci_release_gate_pipeline", ROOT / "scripts" / "ci_release_gate.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _already_bound_gate(digest: str, ships: list):
    view = {"status": "rolling_out", "artefact_sha256": digest, "verdict_pending": False}

    def fake_call(method, url, raw=None, headers=None, timeout=20):
        if method == "POST" and url.endswith("/tools/ship"):
            sent = (headers or {}).get("x-shipgate-artefact-sha256", "")
            ships.append(sent)
            if sent.removeprefix("sha256:") != digest:
                view["status"] = "rejected"
                return 409, {"accepted": False, "reason": "The artefact the pipeline is about to deploy is not the approved build."}
            return 200, {"accepted": True}
        return 200, dict(view)

    return fake_call


def _patch(ci, monkeypatch, fake):
    monkeypatch.setattr(ci, "call", fake)
    monkeypatch.setattr(ci, "spoken_go", lambda gate, d: True)
    monkeypatch.setattr(ci, "verified_ship", lambda gate, d: gate["status"] == "rolling_out")
    monkeypatch.setattr(ci, "latency_summary", lambda api: "")
    monkeypatch.setattr(ci.time, "sleep", lambda s: None)


def test_ci_script_rehashes_and_ships_even_when_already_bound(ci, monkeypatch, tmp_path):
    artefact = tmp_path / "app.tgz"
    artefact.write_bytes(b"release bytes")
    digest = hashlib.sha256(artefact.read_bytes()).hexdigest()
    ships: list = []
    _patch(ci, monkeypatch, _already_bound_gate(digest, ships))
    rehash = ci.rehasher(str(artefact), "", "svc", "c1")
    assert ci.wait_for_go("http://api", "g_1", "v_1", digest, 5, 0, rehash=rehash) == 0
    assert ships == ["sha256:" + digest]


def test_ci_script_tamper_test_runs_even_when_already_bound(ci, monkeypatch, tmp_path):
    artefact = tmp_path / "app.tgz"
    artefact.write_bytes(b"release bytes")
    digest = hashlib.sha256(artefact.read_bytes()).hexdigest()
    ships: list = []
    _patch(ci, monkeypatch, _already_bound_gate(digest, ships))
    rehash = ci.rehasher(str(artefact), "", "svc", "c1")
    code = ci.wait_for_go("http://api", "g_1", "v_1", digest, 5, 0, rehash=rehash, tamper=ci.tamper_flip(str(artefact)))
    assert code == 1
    assert ships and ships[0] != "sha256:" + digest
