"""Call transcript and end-of-call decision summary, built from the audit trail only.

GET /api/v1/gates/{id}/summary reads the gate's audit events and nothing else: no model call, the same answer
twice, and every number in it comes from an event. The Live tool results also carry the exact approve line:
"To approve, say: Go." by default, and "Go, five, B, eight, four." (built from the gate's own digest) in the
stricter SHIPGATE_SPOKEN_BUILD=1 mode.
"""

from __future__ import annotations

from shipgate import engine, live_relay
from shipgate.call_record import spoken_prefix, summary_for, transcript
from shipgate.live_relay import handle_live_tool
from shipgate.store import store
from tests.test_live_relay import GOOD, _open


def _reason(sid, text):
    return engine.speak(sid, text, None, scripted_intent="reason", channel="voice-websocket")


def _go(sid, sha):
    return engine.speak(sid, "go", sha, scripted_intent="go", channel="voice-websocket")


def _chips(items):
    return [item["text"] for item in items if item["kind"] == "chip"]


def test_spoken_prefix_reads_digits_as_words_and_letters_as_capitals():
    assert spoken_prefix("5b84fb8d00") == "five, B, eight, four"
    assert spoken_prefix("0aef") == "zero, A, E, F"


def test_summary_after_a_bound_go_is_built_from_events_only(client):
    opened = _open(client)
    sid, gid, sha = opened["session_id"], opened["gate_id"], opened["gate"]["artefact_sha256"]
    assert _reason(sid, GOOD)["accepted"] is True
    assert _go(sid, sha)["accepted"] is True

    first = client.get(f"/api/v1/gates/{gid}/summary")
    assert first.status_code == 200
    body = first.json()
    assert body == client.get(f"/api/v1/gates/{gid}/summary").json()  # deterministic

    short = f"{sha[:4]} {sha[4:8]}"
    assert body["outcome"] == "bound"
    assert body["ended"] is True
    assert body["approver"] == {"name": "approver", "known": False}
    assert body["what"]["build"] == short
    assert body["what"]["build_sha256"] == sha
    assert body["reason"] == GOOD
    assert body["reviewer"]["verdict"] == "pass"
    assert body["reviewer"]["gemini"] is False
    assert "Not Gemini" in body["reviewer"]["label"]
    assert body["reviewer"]["followups"] == []
    assert body["chain_verified"] is True
    assert body["at"]
    assert body["line"].startswith("Approved by approver at ")
    assert "Reviewer passed (Not Gemini)." in body["line"]
    assert body["line"].endswith(f"Bound to {short}.")

    chips = _chips(body["transcript"])
    assert "Reviewer passed" in chips
    assert "Say: Go" in chips
    assert f"Go bound to {short}" in chips
    you = [item for item in body["transcript"] if item["kind"] == "line" and item["who"] == "you"]
    assert you and you[0]["text"] == GOOD  # browser voice: the reviewed words are the person's line


def test_summary_of_an_escalated_call(client):
    opened = _open(client)
    sid, gid = opened["session_id"], opened["gate_id"]
    _reason(sid, "just needed it")
    second = _reason(sid, "lgtm")
    assert second["reviewer"]["verdict"] == "escalate"
    body = client.get(f"/api/v1/gates/{gid}/summary").json()
    to = second["reviewer"]["escalated_to"]
    assert body["outcome"] == "escalated"
    assert body["reviewer"]["verdict"] == "escalate"
    assert body["reviewer"]["escalated_to"] == to
    assert len(body["reviewer"]["followups"]) >= 1
    assert f"Escalated to {to}" in _chips(body["transcript"])
    assert body["line"].startswith("Escalated to ")
    assert "Reviewer asks: " in " ".join(_chips(body["transcript"]))


def test_unknown_gate_summary_is_404(client):
    assert client.get("/api/v1/gates/g_nope/summary").status_code == 404


def test_live_turns_put_the_reviewer_chip_after_the_reason_that_caused_it(client):
    opened = _open(client)
    sid, gid = opened["session_id"], opened["gate_id"]
    ts = engine._now()
    store.append_event(gid, "live.turn", {"session_id": sid, "user_text": "", "gate_text": "This is held: new package.", "tools": [], "real": True}, ts)
    # Inside one Live turn the reviewer runs before the turn is audited.
    handle_live_tool("submit_reason", {"text": "x"}, sid, heard=GOOD)
    store.append_event(gid, "live.turn", {"session_id": sid, "user_text": GOOD, "gate_text": "Your reasoning was sound.", "tools": ["submit_reason"], "real": True}, engine._now())
    items = transcript(store.events_for(gid))
    order = [(item["kind"], item.get("who"), item["text"]) for item in items]
    assert order[0] == ("line", "gate", "This is held: new package.")
    you_at = order.index(("line", "you", GOOD))
    chip_at = next(i for i, row in enumerate(order) if row[2] == "Reviewer passed")
    gate_at = order.index(("line", "gate", "Your reasoning was sound."))
    assert you_at < chip_at < gate_at
    assert items[0]["label"] == "Gemini"
    # The reviewed words are not repeated as a second "You" line when Live turns carry them.
    assert sum(1 for row in order if row[:2] == ("line", "you")) == 1


def test_a_stub_live_session_is_never_labelled_gemini(client):
    opened = _open(client)
    gid = opened["gate_id"]
    store.append_event(gid, "live.turn", {"user_text": "", "gate_text": "Held.", "tools": [], "real": False}, engine._now())
    assert transcript(store.events_for(gid))[0]["label"] == "Gate"


def test_untrusted_words_stay_plain_text(client):
    opened = _open(client)
    gid = opened["gate_id"]
    store.append_event(gid, "live.turn", {"user_text": "<img src=x onerror=alert(1)>", "gate_text": "", "tools": [], "real": True}, engine._now())
    line = transcript(store.events_for(gid))[0]
    assert line["text"] == "<img src=x onerror=alert(1)>"  # returned as data; the screens set it as text


def test_widen_and_rollback_chips_read_the_percent_from_the_event(client):
    opened = _open(client)
    gid = opened["gate_id"]
    store.append_event(gid, "tool.go", {"artefact_sha256": "ab" * 32, "blocking": True, "percent": 10}, engine._now())
    store.append_event(gid, "tool.widen", {"artefact_sha256": "ab" * 32, "blocking": True, "percent": 50}, engine._now())
    store.append_event(gid, "tool.rollback", {"effect": "rolled_back", "percent_before": 50}, engine._now())
    chips = _chips(transcript(store.events_for(gid)))
    assert "Shipped at 10%" in chips
    assert "Widened to 50%" in chips
    assert "Rolled back" in chips


def test_submit_reason_pass_says_the_exact_approve_line(client):
    opened = _open(client)
    sid = opened["session_id"]
    result = handle_live_tool("submit_reason", {"text": "x"}, sid, heard=GOOD)
    assert result["accepted"] is True
    assert result["say"] == "Your reasoning was sound. To approve, say: Go."


def test_strict_mode_pass_line_spells_the_build(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_SPOKEN_BUILD", "1")
    opened = _open(client)
    sid, sha = opened["session_id"], opened["gate"]["artefact_sha256"]
    result = handle_live_tool("submit_reason", {"text": "x"}, sid, heard=GOOD)
    assert result["say"] == f"Your reasoning was sound. To approve, say: Go, {spoken_prefix(sha)}."
    body = client.get(f"/api/v1/gates/{opened['gate_id']}/summary").json()
    assert f"Say: Go {sha[:4]}" in _chips(body["transcript"])


def test_strict_mode_wrong_build_says_how_to_retry(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_SPOKEN_BUILD", "1")
    opened = _open(client)
    sid, sha = opened["session_id"], opened["gate"]["artefact_sha256"]
    handle_live_tool("submit_reason", {"text": "x"}, sid, heard=GOOD)
    wrong = "0000" if not sha.startswith("0000") else "ffff"
    result = handle_live_tool("say_go", {"digest_prefix": wrong}, sid, heard="go " + wrong)
    assert result["accepted"] is False
    assert result["say"] == f"I didn't catch the build. Say: Go, {spoken_prefix(sha)}."
    assert "Didn't catch the build" in " ".join(_chips(transcript(store.events_for(opened["gate_id"]))))


def test_say_go_without_the_word_go_says_how_to_approve(client):
    opened = _open(client)
    sid = opened["session_id"]
    handle_live_tool("submit_reason", {"text": "x"}, sid, heard=GOOD)
    result = handle_live_tool("say_go", {}, sid, heard="just ship it")
    assert result["accepted"] is False
    assert result["say"] == "I didn't catch a go. To approve, say: Go."


def test_system_instruction_says_the_tool_line_and_never_asks_for_hash_characters():
    text = live_relay.SYSTEM_INSTRUCTION
    assert "say the tool's \"say\" line" in text
    assert "Never ask for hash characters unless a tool result asks for them" in text
    assert "first 4 characters" not in text


def test_say_go_declaration_has_no_required_digest_prefix():
    decl = next(d for d in live_relay.tool_declarations() if d["name"] == "say_go")
    assert "digest_prefix" not in (decl.get("parameters") or {}).get("required", [])


def test_summary_for_does_not_call_a_model(client, monkeypatch):
    from shipgate import llm, reviewer

    opened = _open(client)
    sid, gid, sha = opened["session_id"], opened["gate_id"], opened["gate"]["artefact_sha256"]
    _reason(sid, GOOD)
    _go(sid, sha)

    def boom(*_a, **_k):
        raise AssertionError("summary must not call a model")

    monkeypatch.setattr(reviewer, "review_answer", boom)
    monkeypatch.setattr(llm, "get_client", boom, raising=False)
    gate = store.get_gate(gid)
    assert summary_for(gate, store.events_for(gid))["outcome"] == "bound"
