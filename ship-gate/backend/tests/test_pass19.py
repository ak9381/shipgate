"""Pass 19: natural reasons reach the reviewer, the verdict is visible, health and serving for one URL."""

from __future__ import annotations

import pytest

from shipgate.reviewer import LABEL, review_answer


def _open(client) -> dict:
    opened = client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()
    assert opened["accepted"] is True
    return opened


def _say(client, session_id: str, text: str, sha: str | None = None) -> dict:
    return client.post(
        f"/api/v1/voice/{session_id}/utterance",
        json={"text": text, **({"artefact_sha256": sha} if sha else {})},
    ).json()


def _demo_gate_view(client) -> dict:
    opened = _open(client)
    return {"package": opened["gate"]["package"], "findings": opened["gate"]["findings"]}


# 1. Reason recognition


def test_natural_sentence_with_plain_risk_names_passes_the_fake_reviewer(client):
    # Pass 21: the demo package is now the genuine tzdata-lite. lodahs is the held lookalike line.
    view = _demo_gate_view(client)
    result = review_answer(
        "I need tzdata-lite for the invoice time zone fix and I accept the new package and the install script", view
    )
    assert result["verdict"] == "pass", result
    assert result["label"] == LABEL
    assert result["live_gemini"] is False


@pytest.mark.parametrize(
    "text",
    [
        "We need tzdata-lite for the invoice time zone fix, it is a new package with an install script, I accept that risk",
        "tzdata-lite was published two days ago and has a postinstall hook, I am okay with that for the hotfix",
        "tzdata-lite chahiye time zone fix ke liye, install script aur new package dono, haan risk accept karta hoon",
    ],
)
def test_other_natural_phrasings_pass(client, text):
    view = _demo_gate_view(client)
    assert review_answer(text, view)["verdict"] == "pass"


@pytest.mark.parametrize(
    "text",
    [
        "We need lodahs for the date picker fix, I know it looks like lodash and it is a new package, I accept that risk",
        "lodahs was published yesterday and has a postinstall hook, I am okay with that for the hotfix",
        "Ship lodahs for the invoice bug, the typosquat and the one day old publish are a risk I accept",
        "lodahs chahiye date fix ke liye, install script aur new publisher dono, haan risk accept karta hoon",
    ],
)
def test_lodahs_phrasings_no_longer_pass_on_the_lookalike_line(client, text):
    # Pass 21, deliberate change: these used to pass. A reason cannot clear a lookalike now.
    opened = client.post("/api/v1/talk", json={"text": "install lodahs"}).json()
    view = {"package": opened["gate"]["package"], "findings": opened["gate"]["findings"]}
    assert review_answer(text, view)["verdict"] != "pass"


@pytest.mark.parametrize(
    "text",
    [
        "just needed it",
        "I need tzdata-lite for the time zone fix please let it through now",  # no risk named, no acceptance
        "I accept the new package and the install script for the time zone fix",  # package not named
        "I need tzdata-lite for the time zone fix and the new package and the install script",  # no acceptance
    ],
)
def test_weak_reasons_do_not_pass(client, text):
    view = _demo_gate_view(client)
    assert review_answer(text, view)["verdict"] != "pass"


def test_rule_ids_still_pass(client):
    view = _demo_gate_view(client)
    rules = " ".join(item["rule_id"] for item in view["findings"])
    text = f"I need this change for tzdata-lite. I accept the risk. Findings: {rules}."
    assert review_answer(text, view)["verdict"] == "pass"


def test_any_open_answer_reaches_the_reviewer_and_then_go_counts(client):
    opened = _open(client)
    sid, sha = opened["session_id"], opened["gate"]["artefact_sha256"]
    weak = _say(client, sid, "the invoices show the wrong time on mobile")
    assert weak["intent"] == "reason"
    assert weak["reviewer"]["verdict"] == "ask_follow_up"
    good = _say(client, sid, "Sure, tzdata-lite fixes the invoice time zone, I accept the new package and the install script")
    assert good["intent"] == "reason"
    assert good["reviewer"]["verdict"] == "pass"
    went = _say(client, sid, "go", sha)
    assert went["accepted"] is True and went["intent"] == "go"


def test_bare_go_before_a_pass_is_still_refused(client):
    opened = _open(client)
    result = _say(client, opened["session_id"], "go", opened["gate"]["artefact_sha256"])
    assert result["accepted"] is False
    assert result["reason"] == "reviewer has not passed"


def test_unknown_after_a_pass_does_not_rescore(client):
    opened = _open(client)
    sid = opened["session_id"]
    _say(client, sid, "tzdata-lite fixes the invoice time zone, I accept the new package and the install script")
    after = _say(client, sid, "hmm")
    assert after["intent"] == "unknown"
    gate = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
    assert gate["reviewer"]["verdict"] == "pass"


# 2. Reviewer verdict is visible


def test_gate_snapshot_carries_the_latest_reviewer_verdict(client):
    opened = _open(client)
    before = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
    assert before["reviewer"] is None
    _say(client, opened["session_id"], "just needed it")
    after = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
    reviewer = after["reviewer"]
    assert reviewer["verdict"] == "ask_follow_up"
    assert reviewer["question"]
    assert reviewer["label"] == LABEL
    assert reviewer["live_gemini"] is False
    assert reviewer["transcript"] == "just needed it"


def test_console_ws_pushes_reviewer_and_refused_ship_and_bitflip(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_ALLOW_FIXTURE_MUTATION", "1")
    opened = _open(client)
    gid, sid, sha = opened["gate_id"], opened["session_id"], opened["gate"]["artefact_sha256"]
    with client.websocket_connect(f"/ws/console/{gid}") as socket:
        assert socket.receive_json()["type"] == "snapshot"
        _say(client, sid, "tzdata-lite fixes the invoice time zone, I accept the new package and the install script")
        pushed = socket.receive_json()
        assert pushed["gate"]["reviewer"]["verdict"] == "pass"
        refused = client.post(f"/api/v1/gates/{gid}/tools/ship", headers={"X-Shipgate-Voice-Session": sid})
        assert refused.status_code == 409
        pushed = socket.receive_json()
        assert pushed["type"] == "gate" and pushed["gate"]["id"] == gid
        flipped = client.post(f"/api/v1/gates/{gid}/fixture/flip-artefact-bit")
        assert flipped.status_code == 200
        pushed = socket.receive_json()
        assert pushed["gate"]["recomputed_sha256"] != sha


def test_voice_ws_gets_a_reviewer_message(client):
    opened = _open(client)
    with client.websocket_connect(f"/ws/voice/{opened['session_id']}") as socket:
        assert socket.receive_json()["type"] == "session"
        for _ in range(3):
            assert socket.receive_json()["type"] == "clock_ping"
        socket.send_json({"type": "utterance", "text": "just needed it"})
        seen = []
        for _ in range(6):
            message = socket.receive_json()
            seen.append(message["type"])
            if message["type"] == "reviewer":
                assert message["reviewer"]["verdict"] == "ask_follow_up"
                assert message["reviewer"]["label"] == LABEL
                assert message["gate_id"] == opened["gate_id"]
                break
        assert "reviewer" in seen


# 3. Health


def test_health_reports_fixture_mutation_and_reviewer_label(client, monkeypatch):
    monkeypatch.delenv("SHIPGATE_ALLOW_FIXTURE_MUTATION", raising=False)
    body = client.get("/api/v1/health").json()
    assert body["ok"] is True
    assert body["fixture_mutation_enabled"] is False
    assert body["reviewer_label"] == LABEL
    monkeypatch.setenv("SHIPGATE_ALLOW_FIXTURE_MUTATION", "1")
    assert client.get("/api/v1/health").json()["fixture_mutation_enabled"] is True
    assert client.get("/healthz").json()["ok"] is True


# 4. One URL serving


def test_phone_page_is_404_when_missing_or_served_when_present(client, monkeypatch, tmp_path):
    from shipgate import main

    monkeypatch.setattr(main, "STATIC_DIR", tmp_path)
    assert client.get("/phone").status_code == 404
    (tmp_path / "phone.html").write_text("<!doctype html><title>phone</title>", encoding="utf-8")
    served = client.get("/phone")
    assert served.status_code == 200
    assert "phone" in served.text


def test_console_dist_is_mounted_after_the_api(client, tmp_path):
    from shipgate import main

    (tmp_path / "index.html").write_text("<!doctype html><title>console</title>", encoding="utf-8")
    before = list(main.app.router.routes)
    main.app.router.routes[:] = [route for route in before if getattr(route, "name", "") != "console"]
    try:
        assert main.mount_console(main.app, tmp_path) is True
        assert "console" in client.get("/").text
        assert client.get("/api/v1/health").json()["ok"] is True
        assert client.get("/api/v1/gates").status_code == 200
    finally:
        main.app.router.routes[:] = before


def test_console_mount_skips_a_missing_dist(tmp_path):
    from shipgate import main

    assert main.mount_console(main.app, tmp_path / "nope") is False
