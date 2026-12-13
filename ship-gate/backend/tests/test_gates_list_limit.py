"""GET /api/v1/gates returns the newest gates only, so a long-running service keeps the list small."""
from shipgate import main


def _ids(client, query=""):
    r = client.get("/api/v1/gates" + query)
    assert r.status_code == 200
    return [g["id"] for g in r.json()["gates"]]


def test_list_is_newest_first_and_capped(client, monkeypatch):
    monkeypatch.setattr(main, "GATES_LIST_DEFAULT", 3)
    for _ in range(5):
        assert client.post("/api/v1/talk", json={"text": "ship demo-payments"}).status_code == 200
    every = [g.id for g in main.store.list_gates()]
    assert len(every) >= 5
    assert _ids(client) == every[:3]
    assert _ids(client, "?limit=5") == every[:5]


def test_limit_is_bounded(client):
    assert client.get("/api/v1/gates?limit=0").status_code == 422
    assert client.get("/api/v1/gates?limit=100000").status_code == 422
