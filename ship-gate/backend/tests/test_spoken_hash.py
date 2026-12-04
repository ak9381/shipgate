"""say_go binds on the person's own "go". The spoken build characters are a stricter, opt-in mode.

Owner decision 4 Dec 2026: approving is just "Go" by default. The go still binds server-side to the gate's
announced digest, and the pipeline re-hashes before deploy. SHIPGATE_SPOKEN_BUILD=1 restores the check below.

Strict mode (review 4 Dec 2026, S3):

Before, the model's digest_prefix argument was the only check, and the model was told the prefix in the
kickoff. Now the person's transcript must hold at least 3 of the first 4 build characters, in order, after
normalising spoken digits and letter names. Real transcripts drop characters: "Go 5.84" for "five B eight
four" and "Go eees." for "E E E F" were seen live.
"""

from __future__ import annotations

import pytest

from shipgate import live_relay
from shipgate.live_relay import handle_live_tool, heard_build_chars, normalise_spoken_hex
from shipgate.store import store

from tests.test_live_relay import GOOD

REFUSAL = "say go and the first four characters of the build again"


def test_normalise_spoken_hex():
    assert normalise_spoken_hex("Go five bee eight four.") == "5b84"
    assert normalise_spoken_hex("go, D 5 4 C!") == "d54c"
    assert normalise_spoken_hex("go zero one two three four five six seven eight nine") == "0123456789"
    assert normalise_spoken_hex("go ay bee see dee ee eff") == "abcdef"


@pytest.mark.parametrize(
    "heard, prefix, ok",
    [
        ("Go d54c.", "d54c", True),
        ("Go 5.84", "5b84", True),  # B dropped by the transcript
        ("Go eees.", "eeef", True),  # F heard as s
        ("go five bee eight four", "5b84", True),
        ("go", "5b84", False),
        ("just ship it", "5b84", False),
        ("go 12", "5b84", False),
        ("go 4 8 b 5", "5b84", False),  # wrong order
    ],
)
def test_heard_build_chars(heard, prefix, ok):
    assert heard_build_chars(heard, prefix) is ok


def _passed(client) -> tuple[str, str, str]:
    opened = client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()
    gid, sid, sha = opened["gate_id"], opened["session_id"], opened["gate"]["artefact_sha256"]
    assert handle_live_tool("submit_reason", {}, sid, heard=GOOD)["accepted"] is True
    return gid, sid, sha


@pytest.fixture()
def strict(monkeypatch):
    monkeypatch.setenv("SHIPGATE_SPOKEN_BUILD", "1")


def test_default_go_binds_on_go_alone_to_the_announced_digest(client):
    gid, sid, sha = _passed(client)
    result = handle_live_tool("say_go", {}, sid, heard="okay go")
    assert result["accepted"] is True, result
    assert store.get_session(sid).state == "bound"
    gate = client.get(f"/api/v1/gates/{gid}").json()
    assert gate["artefact_sha256"] == sha
    go = [e["payload"] for e in gate["audit_events"] if e["kind"] == "voice.decision" and e["payload"].get("accepted")]
    assert go and go[-1]["artefact_sha256"] == sha


def test_default_go_ignores_the_models_digest_prefix(client):
    _gid, sid, sha = _passed(client)
    wrong = "0000" if not sha.startswith("0000") else "ffff"
    assert handle_live_tool("say_go", {"digest_prefix": wrong}, sid, heard="go")["accepted"] is True


def test_default_go_still_needs_the_word_go_and_a_reviewer_pass(client):
    opened = client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()
    sid = opened["session_id"]
    early = handle_live_tool("say_go", {}, sid, heard="go")
    assert early["accepted"] is False and early["reason"] == "reviewer has not passed"
    assert handle_live_tool("submit_reason", {}, sid, heard=GOOD)["accepted"] is True
    bare = handle_live_tool("say_go", {}, sid, heard="just ship it")
    assert bare["accepted"] is False and "did not say go" in bare["reason"]
    assert store.get_session(sid).state != "bound"


def test_say_go_refuses_when_the_person_did_not_say_the_characters(client, strict):
    gid, sid, sha = _passed(client)
    result = handle_live_tool("say_go", {"digest_prefix": sha[:8]}, sid, heard="okay go")
    assert result["accepted"] is False
    assert REFUSAL in result["reason"]
    assert store.get_session(sid).state != "bound"
    assert client.get(f"/api/v1/gates/{gid}").json()["status"] not in {"rejected", "rolling_out"}


def test_say_go_binds_when_the_transcript_drops_one_character(client, strict):
    _gid, sid, sha = _passed(client)
    spoken = sha[0] + " " + sha[2] + " " + sha[3]  # second character dropped
    result = handle_live_tool("say_go", {"digest_prefix": sha[:4]}, sid, heard="go " + spoken)
    assert result["accepted"] is True, result


def test_the_persons_transcript_decides_not_the_models_copy(client, strict):
    """Live 4 Dec 2026 (gate g_6f8c47ef2068): the person said 'five B eight four', Live heard 'Go 5e84.', Gemini
    passed '5e84', and an exact match on the model's argument refused a correct go. The transcript is the check."""
    _gid, sid, sha = _passed(client)
    misheard = sha[0] + ("e" if sha[1] != "e" else "a") + sha[2:4]
    result = handle_live_tool("say_go", {"digest_prefix": misheard}, sid, heard="Go " + misheard + ".")
    assert result["accepted"] is True, result


def test_just_ship_it_is_not_a_go():
    assert live_relay._said_go("just ship it") is False
    assert live_relay._said_go("go ahead") is True
    assert live_relay._said_go("theek hai go kar do") is True
