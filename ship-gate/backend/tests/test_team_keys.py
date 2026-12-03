"""Per-team signing keys for the CI webhook.

SHIPGATE_TEAM_KEYS holds {"team-id": "secret", ...}. A client names its team in
X-Shipgate-Team and signs with that team's key. The server checks the
signature with that team's key only, and the gate records the team. Another
team's key, an unknown team, or an unreadable key list is refused with 401.
The single SHIPGATE_CI_HMAC_SECRET keeps working when no team is named.
Secrets are compared without surrounding whitespace, and never appear in a
response or a log line.
"""

import hashlib
import hmac
import json
import logging

import pytest
from fastapi import HTTPException

from shipgate import main

KEY_A = "team-a-key-" + "1" * 40
KEY_B = "team-b-key-" + "2" * 40
LEGACY = "legacy-key-" + "3" * 40
RAW = b'{"x": 1}'
OFF_LOOPBACK = "203.0.113.7"


def _sig(secret: str, raw: bytes = RAW) -> str:
    return "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()


@pytest.fixture()
def teams(monkeypatch):
    monkeypatch.setenv("SHIPGATE_TEAM_KEYS", json.dumps({"team-a": KEY_A + "\n", "team-b": "  " + KEY_B}))
    monkeypatch.delenv("SHIPGATE_CI_HMAC_SECRET", raising=False)


def test_correct_team_key_is_accepted(teams):
    assert main._require_hmac(RAW, _sig(KEY_A), host=OFF_LOOPBACK, team="team-a") == "team-a"
    # Stored with surrounding whitespace on the server; the client signs with the stripped key.
    assert main._require_hmac(RAW, _sig(KEY_B), host=OFF_LOOPBACK, team="team-b") == "team-b"


def test_another_teams_key_is_refused(teams):
    with pytest.raises(HTTPException) as err:
        main._require_hmac(RAW, _sig(KEY_B), host=OFF_LOOPBACK, team="team-a")
    assert err.value.status_code == 401


def test_unknown_team_is_refused_even_on_loopback(teams):
    for host in (OFF_LOOPBACK, "127.0.0.1"):
        with pytest.raises(HTTPException) as err:
            main._require_hmac(RAW, _sig(KEY_A), host=host, team="team-z")
        assert err.value.status_code == 401


def test_named_team_without_any_key_list_is_refused(monkeypatch):
    monkeypatch.delenv("SHIPGATE_TEAM_KEYS", raising=False)
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", LEGACY)
    with pytest.raises(HTTPException) as err:
        main._require_hmac(RAW, _sig(LEGACY), host=OFF_LOOPBACK, team="team-a")
    assert err.value.status_code == 401


def test_unreadable_key_list_refuses_teams_but_legacy_still_works(monkeypatch):
    monkeypatch.setenv("SHIPGATE_TEAM_KEYS", "{not json")
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", LEGACY)
    with pytest.raises(HTTPException) as err:
        main._require_hmac(RAW, _sig(KEY_A), host=OFF_LOOPBACK, team="team-a")
    assert err.value.status_code == 401
    assert main._require_hmac(RAW, _sig(LEGACY), host=OFF_LOOPBACK) is None


def test_empty_team_secret_is_refused(monkeypatch):
    monkeypatch.setenv("SHIPGATE_TEAM_KEYS", json.dumps({"team-a": "  \n"}))
    with pytest.raises(HTTPException) as err:
        main._require_hmac(RAW, _sig(""), host=OFF_LOOPBACK, team="team-a")
    assert err.value.status_code == 401


def test_legacy_single_secret_still_works_alongside_teams(teams, monkeypatch):
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", LEGACY + "\n")
    assert main._require_hmac(RAW, _sig(LEGACY), host=OFF_LOOPBACK) is None
    with pytest.raises(HTTPException):
        main._require_hmac(RAW, _sig(KEY_A), host=OFF_LOOPBACK)  # a team key without the team header


def test_team_keys_only_still_refuse_unsigned_calls_off_loopback(teams):
    with pytest.raises(HTTPException) as err:
        main._require_hmac(RAW, None, host=OFF_LOOPBACK)
    assert err.value.status_code == 401


def _webhook(client, raw: bytes, team: str | None, secret: str):
    headers = {"content-type": "application/json", "x-shipgate-signature": _sig(secret, raw)}
    if team is not None:
        headers["x-shipgate-team"] = team
    return client.post("/api/v1/ci/webhook", content=raw, headers=headers)


BODY = json.dumps({"repo": "demo-payments", "files": {"README.md": "hello\n"}, "commit_sha": "abc", "team": "team-b"}).encode()


def test_webhook_records_the_verified_team_not_the_body(client, teams, caplog):
    caplog.set_level(logging.DEBUG)
    response = _webhook(client, BODY, "team-a", KEY_A)
    assert response.status_code == 200, response.text
    gate = response.json()
    assert gate["team"] == "team-a"
    viewed = client.get(f"/api/v1/gates/{gate['id']}").json()
    assert viewed["team"] == "team-a"
    assert any(event["kind"] == "ci.signed" and event["payload"] == {"team": "team-a"} for event in viewed["audit_events"])
    for text in (response.text, json.dumps(viewed), caplog.text):
        assert KEY_A not in text and KEY_B not in text


def test_webhook_refuses_wrong_and_unknown_team_with_401(client, teams, caplog):
    caplog.set_level(logging.DEBUG)
    wrong = _webhook(client, BODY, "team-a", KEY_B)
    unknown = _webhook(client, BODY, "team-z", KEY_A)
    assert wrong.status_code == 401
    assert unknown.status_code == 401
    for text in (wrong.text, unknown.text, caplog.text):
        assert KEY_A not in text and KEY_B not in text
    assert client.get("/api/v1/gates").json()["gates"] == []


def test_webhook_legacy_secret_records_no_team(client, monkeypatch):
    monkeypatch.delenv("SHIPGATE_TEAM_KEYS", raising=False)
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", LEGACY)
    response = _webhook(client, BODY, None, LEGACY)
    assert response.status_code == 200, response.text
    assert response.json()["team"] == ""
