"""SHIPGATE_STATE=firestore: write-through to a fake Firestore, then rebuild a fresh store from it."""

import json
import os
import threading
import subprocess
import sys
import time
from pathlib import Path

import pytest

from shipgate import state_store
from shipgate.live_relay import handle_live_tool
from shipgate.store import Store, store

GOOD = "Because the payments fix stops double charges, and the canary is ready to roll back."


@pytest.fixture()
def fake(monkeypatch):
    client = state_store.FakeFirestore()
    monkeypatch.setenv("SHIPGATE_STATE", "firestore")
    monkeypatch.setenv("SHIPGATE_STATE_PREFIX", "test")
    state_store.set_client_factory(lambda: client)
    yield client
    state_store.set_client_factory(None)


def _flush() -> None:
    assert store.persist is not None
    assert store.persist.flush(timeout=5.0)


def test_round_trip_rebuilds_gates_sessions_and_chain(fake, client):
    health = client.get("/api/v1/health").json()
    assert health["state_backend"] == "firestore" and health["state_persisted"] is True

    opened = client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()
    gid, sid = opened["gate_id"], opened["session_id"]
    handle_live_tool("submit_reason", {}, sid, heard=GOOD)
    _flush()

    assert set(fake.data) >= {"test_gates", "test_sessions", "test_events", "test_artefacts"}
    before_gate = store.get_gate(gid)
    before_session = store.get_session(sid)
    before_events = list(store.events)
    assert before_events and store.chain_report()["ok"]

    fresh = Store()
    report = fresh.load_state()
    try:
        assert report["backend"] == "firestore" and report["ok"] is True
        gate = fresh.get_gate(gid)
        assert gate is not None
        assert gate.status == before_gate.status
        assert gate.artefact == before_gate.artefact
        assert gate.announced_sha256 == before_gate.announced_sha256
        assert fresh.order == store.order
        session = fresh.get_session(sid)
        assert session is not None and session.gate_id == gid
        assert session.review == before_session.review
        assert session.decisions == before_session.decisions
        assert fresh.events == before_events
        chain = fresh.chain_report()
        assert chain["ok"] is True and chain["count"] == len(before_events)
    finally:
        fresh.persist.stop()


def test_open_session_comes_back_interrupted_and_a_due_deadline_fires(fake, client):
    opened = client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()
    sid = opened["session_id"]
    session = store.get_session(sid)
    session.state = "awaiting_decision"
    session.deadline = time.monotonic() - 1.0  # passed while "down"
    store.persist_session(session)
    _flush()

    fresh = Store()
    fresh.load_state()
    try:
        back = fresh.get_session(sid)
        assert back.state == "awaiting_decision" and back.interrupted is True
        assert back.deadline is not None and back.deadline <= time.monotonic()
    finally:
        fresh.persist.stop()


def test_a_failed_write_does_not_break_the_request(fake, client):
    fake.fail = RuntimeError("firestore down")
    response = client.post("/api/v1/talk", json={"text": "ship demo-payments"})
    assert response.status_code == 200
    gid = response.json()["gate_id"]
    assert client.get(f"/api/v1/gates/{gid}").status_code == 200
    deadline = time.monotonic() + 5
    while store.persist.counts()["state_failed"] == 0 and time.monotonic() < deadline:
        time.sleep(0.02)
    health = client.get("/api/v1/health").json()
    assert health["state_failed"] >= 1 and "write failed" in (health["state_last_error"] or "")
    fake.fail = None
    _flush()
    assert fake.data.get("test_gates", {}).get(gid)


def test_a_failed_load_stays_memory_only_and_writes_nothing(fake):
    fake.fail = RuntimeError("firestore down")
    fresh = Store()
    report = fresh.load_state()
    assert report["backend"] == "memory" and fresh.persist is None
    assert state_store.status()["state_backend"] == "memory"
    assert "load failed" in state_store.status()["state_error"]


def test_unknown_value_is_memory_only_and_says_so(monkeypatch):
    monkeypatch.setenv("SHIPGATE_STATE", "postgres")
    fresh = Store()
    assert fresh.load_state()["backend"] == "memory" and fresh.persist is None
    status = state_store.status()
    assert status["state_backend"] == "memory" and status["state_persisted"] is False
    assert "not known" in status["state_error"]


def test_reset_detaches_and_never_wipes(fake, client):
    client.post("/api/v1/talk", json={"text": "ship demo-payments"})
    _flush()
    saved = len(fake.data["test_events"])
    store.reset()
    assert store.persist is None
    assert len(fake.data["test_events"]) == saved


def test_large_artefact_is_skipped_and_cannot_ship_after_reload(fake, client):
    opened = client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()
    gid = opened["gate_id"]
    gate = store.get_gate(gid)
    gate.artefact = b"x" * (state_store.MAX_DOC_CHARS)  # base64 grows it past the cap
    store.persist_gate(gid)
    _flush()
    assert fake.data["test_artefacts"][gid]["skipped"] is True
    fresh = Store()
    fresh.load_state()
    try:
        assert fresh.get_gate(gid).artefact == b""
    finally:
        fresh.persist.stop()


def test_default_mode_never_imports_google_cloud_firestore():
    backend = Path(__file__).resolve().parents[1]
    code = (
        "import sys\n"
        "from fastapi.testclient import TestClient\n"
        "from shipgate.main import app\n"
        "with TestClient(app) as c:\n"
        "    body = c.get('/api/v1/health').json()\n"
        "    assert body['state_backend'] == 'memory', body\n"
        "    c.post('/api/v1/talk', json={'text': 'ship demo-payments'})\n"
        "assert 'google.cloud.firestore' not in sys.modules\n"
        "print('ok')\n"
    )
    env = {key: value for key, value in os.environ.items() if not key.startswith("SHIPGATE_STATE")}
    env["PYTHONPATH"] = str(backend)
    result = subprocess.run([sys.executable, "-c", code], cwd=backend, env=env, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr[-2000:]
    assert result.stdout.strip().endswith("ok")


# --- two instances on one saved chain (a deploy overlap, or more than one instance) -------------------


def _new_container(monkeypatch, tmp_path, name: str) -> Store:
    # Each Cloud Run container starts with an empty local audit file.
    monkeypatch.setenv("SHIPGATE_AUDIT_PATH", str(tmp_path / f"{name}.jsonl"))
    instance = Store()
    instance.load_state()
    return instance


def _two_instances(fake, monkeypatch, tmp_path):
    seed = _new_container(monkeypatch, tmp_path, "seed")
    for n in range(3):
        seed.append_event("g_seed", "seed", {"n": n}, f"2026-12-12T00:00:0{n}Z")
    assert seed.persist.flush(timeout=5.0)
    seed.persist.stop()
    old = _new_container(monkeypatch, tmp_path, "old")
    new = _new_container(monkeypatch, tmp_path, "new")
    return old, new


def _reload_report(monkeypatch, tmp_path) -> dict:
    monkeypatch.setenv("SHIPGATE_AUDIT_PATH", str(tmp_path / "fresh.jsonl"))
    fresh = Store()
    report = fresh.load_state()
    fresh.persist.stop()
    report["events"] = fresh.events
    return report


def test_two_instances_appending_keep_one_unbroken_chain(fake, monkeypatch, tmp_path):
    old, new = _two_instances(fake, monkeypatch, tmp_path)
    try:
        # Both loaded the same tip. Interleave appends the way an old and a new revision would.
        for n in range(4):
            old.append_event("g_old", "old.step", {"n": n}, f"2026-12-12T01:00:0{n}Z")
            new.append_event("g_new", "new.step", {"n": n}, f"2026-12-12T01:00:0{n}Z")
        assert old.persist.flush(timeout=5.0) and new.persist.flush(timeout=5.0)
    finally:
        old.persist.stop()
        new.persist.stop()
    report = _reload_report(monkeypatch, tmp_path)
    assert report["ok"] is True, report
    assert report["count"] == 3 + 8
    kinds = [event["kind"] for event in report["events"]]
    assert kinds.count("old.step") == 4 and kinds.count("new.step") == 4


def test_a_stale_tip_takes_in_the_saved_events_before_it_appends(fake, monkeypatch, tmp_path):
    old, new = _two_instances(fake, monkeypatch, tmp_path)
    try:
        old.append_event("g_old", "old.step", {"n": 0}, "2026-12-12T01:00:00Z")
        old.append_event("g_old", "old.step", {"n": 1}, "2026-12-12T01:00:01Z")
        event = new.append_event("g_new", "new.step", {"n": 0}, "2026-12-12T01:00:02Z")
        assert event["prev_hash"] == old.events[-1]["hash"]
        assert [row["hash"] for row in new.events[:-1]] == [row["hash"] for row in old.events]
        assert new.chain_report()["ok"] is True
    finally:
        old.persist.stop()
        new.persist.stop()


def test_a_fork_resyncs_and_saves_the_same_event_on_the_saved_tip(fake, monkeypatch, tmp_path):
    old, new = _two_instances(fake, monkeypatch, tmp_path)
    try:
        # The new instance holds an event the saved chain never got (its write was lost).
        writer, new.persist = new.persist, None
        lost = new.append_event("g_new", "lost", {}, "2026-12-12T01:00:00Z")
        new.persist = writer
        old.append_event("g_old", "old.step", {"n": 0}, "2026-12-12T01:00:01Z")
        saved = {key: dict(body) for key, body in fake.data["test_events"].items()}
        event = new.append_event("g_new", "new.step", {"n": 0}, "2026-12-12T01:00:02Z")
        # No saved event was changed. The lost event is kept in full, and the same new event is saved on top.
        assert all(fake.data["test_events"][key] == body for key, body in saved.items())
        orphan = fake.data["test_events_orphaned"][lost["hash"]]
        assert state_store.loads(orphan["json"]) == lost
        unverified = [json.loads(line) for line in (tmp_path / "new.jsonl.unverified").read_text().splitlines()]
        assert [row["hash"] for row in unverified] == [lost["hash"]]
        resync = new.events[-2]
        assert resync["kind"] == "chain.resync"
        assert resync["payload"]["lost_count"] == 1 and resync["payload"]["lost_hashes"] == [lost["hash"]]
        assert event["prev_hash"] == resync["hash"] and new.events[-1] == event
        assert [row["hash"] for row in new.events[:-2]] == [row["hash"] for row in old.events]
        assert new.chain_report()["ok"] is True
    finally:
        old.persist.stop()
        new.persist.stop()
    report = _reload_report(monkeypatch, tmp_path)
    assert report["ok"] is True
    assert [row["kind"] for row in report["events"]][-3:] == ["old.step", "chain.resync", "new.step"]


def test_an_event_is_never_dropped_while_firestore_is_down(fake, monkeypatch, tmp_path):
    monkeypatch.setattr(state_store, "MAX_ATTEMPTS", 1)
    one = _new_container(monkeypatch, tmp_path, "one")
    try:
        fake.fail = RuntimeError("firestore down")
        one.append_event("g_1", "step", {}, "2026-12-12T01:00:00Z")
        deadline = time.monotonic() + 5
        while one.persist.counts()["state_failed"] < 2 and time.monotonic() < deadline:
            time.sleep(0.02)
        assert one.persist.counts()["state_failed"] >= 2  # retried past MAX_ATTEMPTS
        assert one.persist.event_backlog() == 1
        fake.fail = None
        assert one.persist.flush(timeout=5.0)
        assert len(fake.data["test_events"]) == 1
    finally:
        one.persist.stop()


def test_decisions_are_refused_while_events_are_not_reaching_firestore(fake, monkeypatch, tmp_path):
    monkeypatch.setattr(state_store, "MAX_EVENT_BACKLOG", 0)
    one = _new_container(monkeypatch, tmp_path, "one")
    try:
        fake.fail = RuntimeError("firestore down")
        one.append_event("g_1", "step", {}, "2026-12-12T01:00:00Z")  # not a decision: queued, not refused
        with pytest.raises(state_store.AuditRefused):
            one.append_event("g_1", "voice.decision", {"intent": "go"}, "2026-12-12T01:00:01Z", decision=True)
        assert [row["kind"] for row in one.events] == ["step"]
        fake.fail = None
        assert one.persist.flush(timeout=5.0)
        one.append_event("g_1", "voice.decision", {"intent": "go"}, "2026-12-12T01:00:02Z", decision=True)
        assert one.chain_report()["ok"] is True and len(fake.data["test_events"]) == 2
    finally:
        one.persist.stop()


def test_a_forked_instance_that_cannot_reach_firestore_queues_events_and_refuses_decisions(fake, monkeypatch, tmp_path):
    one = _new_container(monkeypatch, tmp_path, "one")
    try:
        one.append_event("g_1", "step", {}, "2026-12-12T01:00:00Z")
        one.chain_forked = True
        fake.fail = RuntimeError("firestore down")
        # Gate open, pause, stop and silence have already changed state: their events are kept, never refused.
        event = one.append_event("g_1", "voice.silence", {}, "2026-12-12T01:00:01Z")
        assert one.events[-1] == event and one.persist.event_backlog() >= 1
        with pytest.raises(state_store.AuditRefused):
            one.append_event("g_1", "voice.decision", {"intent": "go"}, "2026-12-12T01:00:02Z", decision=True)
    finally:
        one.persist.stop()


def test_appends_behind_a_backlog_do_not_call_firestore(fake, monkeypatch, tmp_path):
    one = _new_container(monkeypatch, tmp_path, "one")
    try:
        fake.fail = RuntimeError("firestore down")
        one.append_event("g_1", "step", {}, "2026-12-12T01:00:00Z")
        assert one.persist.event_backlog() >= 1

        calls = []

        def no_call(*args, **_kwargs):
            if threading.current_thread() is threading.main_thread():  # the writer thread may retry; requests may not
                calls.append(args)
            raise RuntimeError("Firestore called while events are queued")

        monkeypatch.setattr(one.persist, "append_event", no_call)
        monkeypatch.setattr(one.persist, "read_event", no_call)
        one.append_event("g_1", "step", {"n": 1}, "2026-12-12T01:00:01Z")
        one.append_event("g_1", "voice.decision", {}, "2026-12-12T01:00:02Z", decision=True)
        assert len(one.events) == 3 and calls == []
    finally:
        one.persist.stop()


def test_resync_walk_back_is_capped(fake, monkeypatch, tmp_path):
    monkeypatch.setattr(state_store, "MAX_RESYNC_WALK", 2)
    one = _new_container(monkeypatch, tmp_path, "one")
    try:
        writer, one.persist = one.persist, None
        for n in range(4):
            one.append_event("g_1", "unsaved", {"n": n}, f"2026-12-12T01:00:0{n}Z")
        one.persist = writer
        one.chain_forked = True
        with pytest.raises(state_store.AuditRefused):
            one.append_event("g_1", "voice.decision", {}, "2026-12-12T01:00:09Z", decision=True)
    finally:
        one.persist.stop()
