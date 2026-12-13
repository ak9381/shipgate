"""chain_report re-hashes the whole audit chain. Every listed gate asks for it, so it is computed once per chain change."""
from shipgate import store as store_mod
from shipgate.store import store


def test_chain_report_verifies_once_until_the_chain_changes(client, monkeypatch):
    assert client.post("/api/v1/talk", json={"text": "ship demo-payments"}).status_code == 200
    calls = []
    real = store_mod.verify_events
    monkeypatch.setattr(store_mod, "verify_events", lambda events: calls.append(len(events)) or real(events))
    monkeypatch.setattr(store, "_chain_cache", None, raising=False)
    first = store.chain_report()
    assert store.chain_report() == first
    client.get("/api/v1/gates")
    assert len(calls) == 1
    gate = store.list_gates()[0]
    store.append_event(gate.id, "test.note", {}, "2026-12-13T00:00:00Z")
    store.chain_report()
    assert len(calls) == 2


def test_chain_report_is_a_copy(client):
    report = store.chain_report()
    report["ok"] = "changed by a caller"
    assert store.chain_report()["ok"] != "changed by a caller"
