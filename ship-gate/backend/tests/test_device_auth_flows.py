"""Pairing on the paths the recording uses, from the independent review of 4 Dec 2026.

- An install gate (shipgate install) has no CODEOWNERS. With pairing on, any paired approver may decide it;
  an unpaired caller still cannot. Before, the owner's spoken go was refused as "not on the approver list".
- Gemini is only handed a "your go is bound" line when the go was accepted.
- Pause, like stop, stays open. An unpaired widen is refused.
- The 'Reason passed' line does not say "This is not Gemini" when the Gemini reviewer judged it.
"""

from __future__ import annotations

import pytest

from shipgate import device_auth, reviewer
from shipgate.live_relay import handle_live_tool
from shipgate.store import store

from tests.test_dev_install import BARE, live  # noqa: F401 (fixture)
from tests.test_live_relay import GOOD

KEY = "k" * 48


@pytest.fixture()
def paired_mode(monkeypatch):
    monkeypatch.setenv("SHIPGATE_DEVICE_AUTH", "1")
    monkeypatch.setenv("SHIPGATE_DEVICE_KEY", KEY)


def test_paired_owner_can_allow_an_install_by_voice(client, live, paired_mode):  # noqa: F811
    report = client.post("/api/v1/preinstall", json=BARE).json()
    gid = report["gate_id"]
    sid = client.get(f"/api/v1/gates/{gid}").json()["session_id"]
    store.get_session(sid).principal = "ak9381"
    store.get_session(sid).review = {"verdict": "pass", "label": "forced"}
    out = handle_live_tool("say_go", {}, sid, heard="okay go")
    assert out["accepted"] is True, out
    assert store.get_gate(gid).status not in {"held", "rejected"}


def test_install_gate_still_needs_a_paired_speaker(client, live, paired_mode):  # noqa: F811
    report = client.post("/api/v1/preinstall", json=BARE).json()
    sid = client.get(f"/api/v1/gates/{report['gate_id']}").json()["session_id"]
    store.get_session(sid).review = {"verdict": "pass", "label": "forced"}
    out = handle_live_tool("say_go", {}, sid, heard="go")
    assert out["accepted"] is False


def test_refused_go_carries_no_bound_line(client, paired_mode):
    from tests.test_gate import ci_body

    # A CI gate: a demo gate takes any paired phone (review 6 Dec 2026, I1).
    opened = client.post("/api/v1/ci/webhook", json=ci_body()).json()
    sid = opened["session_id"]
    store.get_session(sid).principal = "mallory"
    handle_live_tool("submit_reason", {}, sid, heard=GOOD)
    out = handle_live_tool("say_go", {}, sid, heard="go")
    assert out["accepted"] is False
    assert "bound" not in str(out.get("say", "")) and "bound" not in str(out.get("note", ""))


def test_pause_stays_open_and_unpaired_widen_is_refused(client, paired_mode):
    opened = client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()
    gid, sid = opened["gate_id"], opened["session_id"]
    assert client.post(f"/api/v1/gates/{gid}/pause").status_code == 200
    # A demo gate (talk) may be answered unpaired, but a paused gate still refuses widen and nothing moves.
    refused = client.post(f"/api/v1/gates/{gid}/tools/widen", headers={"x-shipgate-voice-session": sid})
    assert refused.status_code == 409
    assert client.get(f"/api/v1/gates/{gid}").json()["status"] == "paused"
    # A CI gate still needs the paired phone for widen.
    ci = client.post("/api/v1/ci/webhook", json={"repo": "demo-payments", "files": {"README.md": "x"}}).json()
    assert client.post(f"/api/v1/gates/{ci['id']}/tools/widen", headers={"x-shipgate-voice-session": ci["session_id"]}).status_code == 401


def test_lockout_is_per_client(client, paired_mode):
    import time as _t

    device_auth.reset_codes()
    for _ in range(device_auth.MAX_FAILURES):
        device_auth.redeem_code("000000", client="attacker")
    ts = int(_t.time())
    code = device_auth.issue_code("ak9381", ts, device_auth.proof("ak9381", ts))["code"]
    assert device_auth.redeem_code(code, client="owner")["ok"] is True
    assert device_auth.redeem_code("000001", client="attacker")["reason"].startswith("too many")
    device_auth.reset_codes()


def test_verify_never_raises_on_odd_input(monkeypatch):
    monkeypatch.setenv("SHIPGATE_DEVICE_KEY", KEY)
    assert device_auth.verify("é.é")["ok"] is False
    assert device_auth.issue_code("ak", 0, "é")["ok"] is False


def test_pass_line_names_gemini_honestly(client, monkeypatch):
    monkeypatch.setattr(reviewer, "review_answer", lambda text, view: {"verdict": "pass", "scores": {}, "reasons": [], "question": "", "label": "gemini-reviewer", "live_gemini": True, "followups": 0})
    opened = client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()
    handle_live_tool("submit_reason", {}, opened["session_id"], heard=GOOD)
    assert "not Gemini" not in store.get_session(opened["session_id"]).prompt


def test_paid_cap_refusal_does_not_count_as_a_failed_answer(client, monkeypatch):
    capped = {**reviewer._reviewer_failed("daily cap"), "model_failed": True}
    monkeypatch.setattr(reviewer, "review_answer", lambda text, view: capped)
    opened = client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()
    for _ in range(3):
        handle_live_tool("submit_reason", {}, opened["session_id"], heard=GOOD)
    assert store.get_session(opened["session_id"]).review["verdict"] != "escalate"


def test_socket_takes_the_token_as_a_subprotocol(client, paired_mode):
    from tests.test_gate import ci_body

    # A CI gate: a paired phone does not claim a demo gate (review 6 Dec 2026, I1).
    opened = client.post("/api/v1/ci/webhook", json=ci_body()).json()
    sid = opened["session_id"]
    token = device_auth.mint("payments-reviewers")
    with client.websocket_connect(f"/ws/voice/{sid}", subprotocols=["shipgate", "sgt." + token]) as ws:
        assert ws.accepted_subprotocol == "shipgate"
        assert ws.receive_json()["type"] == "session"
    assert store.get_session(sid).principal == "payments-reviewers"
