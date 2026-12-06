from tests.say import say_reason
"""Checks the second code pass asked for. No live network."""

import asyncio
import base64
import hashlib
import hmac
import io
import json
import os
import subprocess
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

from ci_pipeline import release_decision, wait_for_release
from shipgate.economics import markdown
from shipgate.scan import COMPRESSED_MAX


def test_wait_loop_fresh_go_and_pause_stop():
    fresh = {
        "status": "rolling_out",
        "artefact_sha256": "abc",
        "decision": "allow",
        "audit_events": [
            {"kind": "gate.opened", "ts": "2026-11-29T10:00:02+00:00", "payload": {}},
            {
                "kind": "voice.decision",
                "ts": "2026-11-29T10:00:03+00:00",
                "payload": {"intent": "go", "accepted": True, "artefact_sha256": "abc"},
            },
            {"kind": "tool.go", "ts": "2026-11-29T10:00:04+00:00", "payload": {"artefact_sha256": "abc"}},
        ],
    }
    assert release_decision(fresh, "abc") == "ready"
    older = json.loads(json.dumps(fresh))
    older["audit_events"][1]["ts"] = "2026-11-29T10:00:01+00:00"
    assert release_decision(older, "abc") == "wait"
    allowed = {"status": "clear", "decision": "allow", "artefact_sha256": "abc", "audit_events": fresh["audit_events"][:1]}
    assert release_decision(allowed, "abc") == "wait"
    for status in ("paused", "stopped", "held", "rejected", "blocked", "rolled_back"):
        paused = dict(fresh, status=status)
        assert release_decision(paused, "abc") == "terminal"
    holed = json.loads(json.dumps(fresh))
    holed["audit_events"].append(
        {"kind": "console.pause", "ts": "2026-11-29T10:00:05+00:00", "payload": {"paused": True, "asks": "why"}}
    )
    assert release_decision(holed, "abc") == "paused"
    holed["audit_events"].append(
        {"kind": "console.stop", "ts": "2026-11-29T10:00:06+00:00", "payload": {"asks": "why"}}
    )
    assert release_decision(holed, "abc") == "stopped"


def test_wait_logs_non_200(monkeypatch, capsys):
    seen = {"n": 0}

    def fake(_method, _url, **_kwargs):
        seen["n"] += 1
        if seen["n"] == 1:
            return 503, {}
        return 200, {"status": "paused", "artefact_sha256": "abc", "audit_events": []}

    monkeypatch.setattr("ci_pipeline.request_json", fake)
    assert wait_for_release("http://localhost", "g", "abc", 1) is None
    assert "poll 503" in capsys.readouterr().out


def test_hmac_wrong_missing_and_matching(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", "test-secret")
    raw = json.dumps({"repo": "demo-payments", "files": {"package.json": '{"name":"demo-payments"}'}}).encode()
    digest = hmac.new(b"test-secret", raw, hashlib.sha256).hexdigest()
    missing = client.post("/api/v1/ci/webhook", content=raw, headers={"content-type": "application/json"})
    assert missing.status_code == 401
    wrong = client.post(
        "/api/v1/ci/webhook",
        content=raw,
        headers={"content-type": "application/json", "x-shipgate-signature": "sha256=" + ("0" * 64)},
    )
    assert wrong.status_code == 401
    ok = client.post(
        "/api/v1/ci/webhook",
        content=raw,
        headers={"content-type": "application/json", "x-shipgate-signature": "sha256=" + digest},
    )
    assert ok.status_code == 200


def test_tarball_capped_before_decode(client, monkeypatch):
    calls = []
    import shipgate.engine as engine

    def boom(*_args, **_kwargs):
        calls.append(1)
        raise AssertionError("decoded")

    monkeypatch.setattr(engine.base64, "b64decode", boom)
    payload = "A" * ((COMPRESSED_MAX // 3) * 4 + 8)
    response = client.post("/api/v1/ci/webhook", json={"repo": "demo", "artefact_b64": payload})
    assert response.status_code == 400
    assert calls == []
    assert "fail closed" in response.text


def test_t3_not_on_silence_or_widen(client):
    opened = client.post(
        "/api/v1/install/check",
        json={
            "package_name": "lodahs",
            "version": "9.9.9",
            "published_at": "2026-11-28T12:00:00+00:00",
            "publisher": "new-user",
            "previous_publisher": "lodash-team",
            "scripts": {"postinstall": "node -e console.log(1)"},
            "file_names": ["binding.gyp"],
            "dependencies": [],
        },
    ).json()
    client.post(f"/api/v1/voice/{opened['session_id']}/silence")
    quiet = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
    assert quiet["latency"]["t3_owner_speech_done_ns"] is None
    assert quiet["latency"]["silence_recorded_ns"]
    refused = client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={"text": "widen", "artefact_sha256": opened["artefact_sha256"]},
    ).json()
    assert refused["accepted"] is False
    assert refused["reason"] == "session closed"
    stayed = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
    assert stayed["latency"]["t3_owner_speech_done_ns"] is None
    assert "widen_spoken_ns" not in stayed["latency"]
    fresh = client.post(
        "/api/v1/install/check",
        json={
            "package_name": "lodahs",
            "version": "9.9.9",
            "published_at": "2026-11-28T12:00:00+00:00",
            "publisher": "new-user",
            "previous_publisher": "lodash-team",
            "scripts": {"postinstall": "node -e console.log(1)"},
            "file_names": ["binding.gyp"],
            "dependencies": [],
        },
    ).json()
    client.post(
        f"/api/v1/voice/{fresh['session_id']}/utterance",
        json={"text": "widen", "artefact_sha256": fresh["artefact_sha256"]},
    )
    widened = client.get(f"/api/v1/gates/{fresh['gate_id']}").json()
    assert widened["latency"]["t3_owner_speech_done_ns"] is None
    assert widened["latency"]["widen_spoken_ns"]
    say_reason(client, fresh['session_id'], fresh["artefact_sha256"])
    client.post(
        f"/api/v1/voice/{fresh['session_id']}/utterance",
        json={"text": "go", "artefact_sha256": fresh["artefact_sha256"]},
    )
    spoken = client.get(f"/api/v1/gates/{fresh['gate_id']}").json()
    assert spoken["latency"]["t3_owner_speech_done_ns"]
    assert spoken["latency"]["human_turn_channel"] == "http"


def test_t2_is_not_overwritten(client):
    from shipgate.engine import alert_ack

    opened = client.post(
        "/api/v1/install/check",
        json={
            "package_name": "lodahs",
            "version": "9.9.9",
            "published_at": "2026-11-28T12:00:00+00:00",
            "publisher": "new-user",
            "previous_publisher": "lodash-team",
            "scripts": {"postinstall": "node -e console.log(1)"},
            "file_names": ["binding.gyp"],
            "dependencies": [],
        },
    ).json()
    first = alert_ack(opened["session_id"], 10)
    second = alert_ack(opened["session_id"], 99)
    assert second.get("ignored") is True
    assert second["t2_server_ns"] == first["t2_server_ns"]
    client.post(f"/api/v1/gates/{opened['gate_id']}/pause")
    third = alert_ack(opened["session_id"], 100)
    assert third["t2_server_ns"] == first["t2_server_ns"]


def test_run_bench_does_not_pass_on_empty_records(client):
    from shipgate.engine import run_bench

    report = run_bench(10)
    assert report["result"] == "fail"
    assert report["cohorts"]["local-scripted-fake"]["complete_runs"] == 0
    assert report["cohorts"]["live-gemini"]["note"] == "No run in this cohort. This older panel counts pipeline stage timings only; Gemini Live turn latency is in /api/v1/latency/decisions."


def test_default_env_dials_no_google_host(client, monkeypatch):
    import socket
    import ssl

    from shipgate.live_relay import ensure_default_does_not_connect, open_live_session

    dials = []

    def hosts(args):
        found = []
        for arg in args:
            if isinstance(arg, tuple) and arg:
                found.append(str(arg[0]).lower())
            elif isinstance(arg, str):
                found.append(arg.lower())
        return found

    def guard(original):
        def wrapped(*args, **kwargs):
            for host in hosts(args):
                if "google" in host or "generativelanguage" in host:
                    dials.append(host)
                    raise AssertionError(host)
            return original(*args, **kwargs)

        return wrapped

    monkeypatch.setattr(socket, "create_connection", guard(socket.create_connection))
    monkeypatch.setattr(socket.socket, "connect", guard(socket.socket.connect))
    monkeypatch.setattr(socket, "getaddrinfo", guard(socket.getaddrinfo))
    monkeypatch.setattr(ssl.SSLContext, "wrap_socket", guard(ssl.SSLContext.wrap_socket))
    constructed = []
    monkeypatch.setattr("shipgate.live_relay._client_factory", lambda: constructed.append("client") or None)
    opened = []

    def spy(*args, **kwargs):
        opened.append(args)
        raise AssertionError("open_live_session on the default path")

    monkeypatch.setattr("shipgate.live_relay.open_live_session", spy)
    client.post(
        "/api/v1/install/check",
        json={"package_name": "demo-payments", "version": "0.1.0", "scripts": {}, "dependencies": [], "file_names": []},
    )
    ensure_default_does_not_connect()
    assert dials == []
    assert constructed == []
    assert opened == []
    assert open_live_session  # the real name stays importable for the spy target


def test_live_model_has_no_ship_tool_and_ship_still_rehashes(client, monkeypatch):
    # Pass 21 removed ship and widen from the model. B5 (demo plan v6, 3 Dec 2026) brings back a guarded
    # widen (spoken widen heard, active rollout, every target on the approved digest, re-hash) and a
    # rollback that only tightens. There is still no ship tool. The HTTP ship tool still re-hashes.
    from shipgate.live_relay import tool_declarations

    names = {item["name"] for item in tool_declarations()}
    assert names == {"get_hold_reasons", "submit_reason", "say_go", "hold", "stop", "widen", "rollback"}
    assert "ship" not in names
    monkeypatch.setenv("SHIPGATE_ALLOW_FIXTURE_MUTATION", "1")
    opened = client.post(
        "/api/v1/install/check",
        json={
            "package_name": "lodahs",
            "version": "9.9.9",
            "published_at": "2026-11-28T12:00:00+00:00",
            "publisher": "new-user",
            "previous_publisher": "lodash-team",
            "scripts": {"postinstall": "node -e console.log(1)"},
            "file_names": ["binding.gyp"],
            "dependencies": [],
        },
    ).json()
    gate_id = opened["gate_id"]
    say_reason(client, opened["session_id"], opened["artefact_sha256"])
    client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={"text": "go", "artefact_sha256": opened["artefact_sha256"]},
    )
    client.post(f"/api/v1/gates/{gate_id}/fixture/flip-artefact-bit")
    shipped = client.post(f"/api/v1/gates/{gate_id}/tools/ship", headers={"X-Shipgate-Voice-Session": opened["session_id"]})
    assert shipped.status_code == 409
    assert client.get(f"/api/v1/gates/{gate_id}").json()["status"] != "rolling_out"


def test_audit_persists_across_a_new_process(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIPGATE_AUDIT_PATH", str(tmp_path / "audit.jsonl"))
    from shipgate.store import Store

    fresh = Store()
    fresh.append_event("g_persist", "gate.opened", {"decision": "allow"}, "2026-11-29T10:00:00+00:00")
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "backend")
    env["SHIPGATE_AUDIT_PATH"] = str(tmp_path / "audit.jsonl")
    env["SHIPGATE_ADVISORY_MODE"] = "fixture"
    env["SHIPGATE_LLM"] = "fake"
    done = subprocess.run(
        [
            sys.executable,
            "-c",
            "from shipgate.store import Store; report = Store().load_audit(); print(report['ok']); print(report['count'])",
        ],
        cwd=str(ROOT / "backend"),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.splitlines()[-2:] == ["True", "1"]


def test_broken_chain_stays_visible(tmp_path, monkeypatch):
    path = tmp_path / "audit.jsonl"
    monkeypatch.setenv("SHIPGATE_AUDIT_PATH", str(path))
    from shipgate.store import Store, unverified_path

    first = Store()
    first.append_event("g_break", "gate.opened", {"decision": "allow"}, "2026-11-29T10:00:00+00:00")
    first.append_event("g_break", "scan.completed", {"findings": 0}, "2026-11-29T10:00:01+00:00")
    lines = path.read_text(encoding="utf-8").splitlines()
    broken = json.loads(lines[1])
    broken["hash"] = "0" * 64
    lines[1] = json.dumps(broken, sort_keys=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    before = path.read_text(encoding="utf-8")
    second = Store()
    report = second.load_audit()
    assert report["ok"] is False
    looked = second.chain_report()
    assert looked["ok"] is False
    assert looked["note"] == "Chain needs a look"
    second.append_event("g_break", "voice.decision", {"intent": "go", "accepted": True}, "2026-11-29T10:00:02+00:00")
    assert path.read_text(encoding="utf-8") == before
    side = unverified_path()
    text = side.read_text(encoding="utf-8")
    assert "unverified" in text
    assert second.chain_report()["unverified_count"] >= 1


def test_economics_doc_matches_the_api():
    doc = (ROOT / "docs" / "unit-economics.md").read_text(encoding="utf-8")
    assert doc == markdown()
    blob = markdown()
    import re

    assert re.search(r"roi|saving|seat|payback", blob, re.I) is None
    assert "1.6021875" in doc and "0.16021875" in doc and "1.741875" in doc and "0.04066875" in doc


def _gz(files: dict[str, bytes]) -> bytes:
    bio = io.BytesIO()
    with tarfile.open(fileobj=bio, mode="w:gz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return bio.getvalue()


def _open_tar(client, files: dict[str, bytes]) -> dict:
    raw = _gz(files)
    response = client.post(
        "/api/v1/ci/webhook",
        json={"repo": "demo-payments", "commit_sha": "pass3", "artefact_b64": base64.b64encode(raw).decode()},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_pause_then_ship_is_refused(client):
    opened = _open_tar(client, {"package.json": b'{"name":"demo-payments","version":"1.0.0"}\n'})
    sha = opened["artefact_sha256"]
    say_reason(client, opened['session_id'], sha)
    spoken = client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={"text": "go", "artefact_sha256": sha},
    ).json()
    assert spoken["accepted"] is True
    assert client.post(f"/api/v1/gates/{opened['id']}/pause").status_code == 200
    shipped = client.post(
        f"/api/v1/gates/{opened['id']}/tools/ship",
        headers={"x-shipgate-voice-session": opened["session_id"]},
    )
    assert shipped.status_code == 409
    viewed = client.get(f"/api/v1/gates/{opened['id']}").json()
    assert viewed["status"] == "paused"
    assert release_decision(viewed, sha) == "paused"


def test_stop_then_ship_is_refused(client):
    opened = _open_tar(client, {"package.json": b'{"name":"demo-payments","version":"1.0.1"}\n'})
    sha = opened["artefact_sha256"]
    say_reason(client, opened['session_id'], sha)
    client.post(
        f"/api/v1/voice/{opened['session_id']}/utterance",
        json={"text": "go", "artefact_sha256": sha},
    )
    assert client.post(f"/api/v1/gates/{opened['id']}/stop").status_code == 200
    shipped = client.post(
        f"/api/v1/gates/{opened['id']}/tools/ship",
        headers={"x-shipgate-voice-session": opened["session_id"]},
    )
    assert shipped.status_code == 409
    viewed = client.get(f"/api/v1/gates/{opened['id']}").json()
    assert viewed["status"] == "stopped"
    assert release_decision(viewed, sha) == "stopped"


def test_live_switches_still_open_a_gate(client, monkeypatch):
    import socket
    import ssl

    monkeypatch.setenv("SHIPGATE_LLM", "gemini")
    monkeypatch.setenv("SHIPGATE_ALLOW_PAID_CALLS", "1")
    monkeypatch.setenv("SHIPGATE_LIVE", "1")
    monkeypatch.setenv("GEMINI_API_KEY", "not-a-real-key")
    dials = []

    def hosts(args):
        found = []
        for arg in args:
            if isinstance(arg, tuple) and arg:
                found.append(str(arg[0]).lower())
            elif isinstance(arg, str):
                found.append(arg.lower())
        return found

    def guard(original):
        def wrapped(*args, **kwargs):
            for host in hosts(args):
                if "google" in host or "generativelanguage" in host:
                    dials.append(host)
                    raise AssertionError(host)
            return original(*args, **kwargs)

        return wrapped

    monkeypatch.setattr(socket, "create_connection", guard(socket.create_connection))
    monkeypatch.setattr(socket.socket, "connect", guard(socket.socket.connect))
    monkeypatch.setattr(socket, "getaddrinfo", guard(socket.getaddrinfo))
    monkeypatch.setattr(ssl.SSLContext, "wrap_socket", guard(ssl.SSLContext.wrap_socket))
    constructed = []
    monkeypatch.setattr("shipgate.live_relay._client_factory", lambda: constructed.append("client") or None)
    opened_live = []

    def spy(*_args, **_kwargs):
        opened_live.append(1)
        raise AssertionError("open_live_session")

    monkeypatch.setattr("shipgate.live_relay.open_live_session", spy)
    monkeypatch.setattr("shipgate.llm.call_gemini", lambda evidence, draft: draft)
    response = client.post(
        "/api/v1/ci/webhook",
        json={"repo": "demo-payments", "files": {"package.json": '{"name":"demo-payments","version":"1.0.0"}'}},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"]
    assert body["live_gemini"] is False
    assert body["latency"]["cohort"] != "live-gemini"
    assert dials == []
    assert constructed == []
    assert opened_live == []


def test_phone_acks_only_after_clock_pongs():
    text = (ROOT / "packages" / "mobile-expo" / "legacy" / "ScriptedPrototype.tsx").read_text(encoding="utf-8")
    assert text.index("pongs >= 3") < text.index('type: "alert_ack"')
    ask = text.split('message.type === "ask_why"')[1].split("return () => socket.close()")[0]
    assert "alert_ack" not in ask


def test_tarball_member_and_size_caps_fail_closed(client):
    from shipgate.scan import DECOMPRESSED_MAX, MAX_MEMBERS, PER_FILE_MAX, scan_tarball

    many = {f"f{i}.txt": b"x" for i in range(MAX_MEMBERS + 1)}
    crowded = scan_tarball(_gz(many))
    assert any(item.rule_id == "tarball-too-many" for item in crowded.findings)
    wide = scan_tarball(_gz({"big.bin": b"a" * (PER_FILE_MAX + 1)}))
    assert any(item.rule_id == "tarball-oversize" for item in wide.findings)
    parts = {f"p{i}.bin": b"\0" * (1024 * 1024) for i in range(21)}
    assert sum(len(blob) for blob in parts.values()) > DECOMPRESSED_MAX
    bulky = scan_tarball(_gz(parts))
    assert any("decompressed" in item.summary for item in bulky.findings)
    opened = _open_tar(client, many)
    assert opened["decision"] != "allow"


def test_audit_export_note_is_on_the_response(client):
    client.post(
        "/api/v1/install/check",
        json={"package_name": "demo-payments", "version": "0.1.0", "scripts": {}, "dependencies": [], "file_names": []},
    )
    response = client.get("/api/v1/audit/export?format=cloud-audit-log-shape")
    assert response.headers["x-shipgate-note"].startswith("Local export")
    assert "shipgate.local" in response.text
