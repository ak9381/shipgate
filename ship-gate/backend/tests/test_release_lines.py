"""GET /api/v1/release-lines: the console's replay launcher reads change kind and incident class from here."""

from __future__ import annotations

from shipgate import change_kinds


def test_release_lines_list_each_demo_line_with_kind_and_class(client):
    body = client.get("/api/v1/release-lines").json()
    rows = {row["line"]: row for row in body["lines"]}
    expected = {
        "ship demo-payments": "release",
        "install lodahs": "dependency",
        "push config bot-features": "config",
        "push config bot-features-steady": "config",
        "push content sensor-rules": "content",
        "ship web-checkout": "web-script",
    }
    for line, kind in expected.items():
        assert rows[line]["change_kind"] == kind, line
        assert rows[line]["incident_class"] == change_kinds.incident_class(kind)


def test_release_lines_mark_fixture_data_and_never_open_a_gate(client, monkeypatch):
    monkeypatch.delenv("SHIPGATE_REGISTRY", raising=False)
    before = len(client.get("/api/v1/gates").json()["gates"])
    body = client.get("/api/v1/release-lines").json()
    assert all(row["data"] == "fixture" for row in body["lines"])
    assert all(row["replay"] is True for row in body["lines"] if row["line"] != "ship demo-payments")
    assert len(client.get("/api/v1/gates").json()["gates"]) == before


def test_demo_payments_is_live_npm_only_when_the_registry_flag_is_on(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_REGISTRY", "live")
    rows = {row["line"]: row for row in client.get("/api/v1/release-lines").json()["lines"]}
    assert rows["ship demo-payments"]["data"] == "live npm"
    assert rows["ship demo-payments"]["replay"] is False
    assert rows["push content sensor-rules"]["data"] == "fixture"


def test_release_lines_carry_a_short_title_and_package(client, monkeypatch):
    monkeypatch.delenv("SHIPGATE_REGISTRY", raising=False)
    rows = {row["line"]: row for row in client.get("/api/v1/release-lines").json()["lines"]}
    for row in rows.values():
        words = row["title"].split()
        assert 2 <= len(words) <= 6, row["title"]
    assert rows["ship demo-payments"]["package"].startswith("tzdata-lite@")


def test_demo_line_names_the_live_package_when_the_registry_flag_is_on(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_REGISTRY", "live")
    monkeypatch.delenv("SHIPGATE_DEMO_PACKAGE", raising=False)
    rows = {row["line"]: row for row in client.get("/api/v1/release-lines").json()["lines"]}
    assert rows["ship demo-payments"]["package"] == "esbuild@0.28.2"
    health = client.get("/api/v1/health").json()
    assert health["registry_live"] is True
    assert health["demo_package"] == "esbuild@0.28.2"


def test_health_says_registry_is_fixture_by_default(client, monkeypatch):
    monkeypatch.delenv("SHIPGATE_REGISTRY", raising=False)
    assert client.get("/api/v1/health").json()["registry_live"] is False


def test_each_line_has_its_own_caption_and_a_passing_push_is_not_called_an_overflow(client, monkeypatch):
    monkeypatch.delenv("SHIPGATE_REGISTRY", raising=False)
    rows = {row["line"]: row for row in client.get("/api/v1/release-lines").json()["lines"]}
    steady = rows["push config bot-features-steady"]["caption"]
    assert "grew past" not in steady.lower()
    assert rows["push config bot-features"]["caption"] == change_kinds.incident_class("config")
    captions = [row["caption"] for row in rows.values()]
    assert len(set(captions)) == len(captions)
