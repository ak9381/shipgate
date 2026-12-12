"""Fixes from the code review of 6 Dec 2026 (before the live judging).

Each test names the finding it covers: C1 (critical), I1 to I10 (important), M (minor).
"""

from __future__ import annotations

import re
import threading
from pathlib import Path

import pytest

from shipgate import device_auth, engine, limits, setup_checks
from shipgate.store import store
from tests.say import say_reason
from tests.test_gate import ci_body

KEY = "k" * 48


@pytest.fixture()
def paired_mode(monkeypatch):
    monkeypatch.setenv("SHIPGATE_DEVICE_AUTH", "1")
    monkeypatch.setenv("SHIPGATE_DEVICE_KEY", KEY)


def _shipped_ci(client) -> tuple[str, str, str]:
    opened = client.post("/api/v1/ci/webhook", json=ci_body()).json()
    gid, sid, sha = opened["id"], opened["session_id"], opened["artefact_sha256"]
    say_reason(client, sid, sha)
    go = client.post(f"/api/v1/voice/{sid}/utterance", json={"text": "go", "artefact_sha256": sha}).json()
    assert go["accepted"] is True, go
    shipped = client.post(
        f"/api/v1/gates/{gid}/tools/ship",
        headers={"X-Shipgate-Voice-Session": sid, "X-Shipgate-Artefact-Sha256": sha},
    )
    assert shipped.status_code == 200, shipped.text
    assert shipped.json()["status"] == "rolling_out"
    return gid, sid, sha


def _spiking(client) -> tuple[str, str, str]:
    gid, sid, sha = _shipped_ci(client)
    health = client.post(f"/api/v1/gates/{gid}/rollout/health", json={"error_rate": 0.2, "baseline_error_rate": 0.01}).json()
    assert health["spike"] is True
    assert store.get_session(sid).deadline is not None
    return gid, sid, sha


def _status(client, gid: str) -> str:
    return client.get(f"/api/v1/gates/{gid}").json()["status"]


def _action(client, gid: str) -> str:
    return client.get(f"/api/v1/gates/{gid}/rollout").json()["action"]


# C1. A made-up scripted_intent must not cancel the silence rollback.


def test_c1_client_scripted_intent_is_ignored_by_default(client):
    gid, sid, _sha = _spiking(client)
    out = client.post(f"/api/v1/voice/{sid}/utterance", json={"text": "", "scripted_intent": "x"}).json()
    assert out["accepted"] is False
    assert out["intent"] != "x"
    assert store.get_session(sid).deadline is not None
    client.post(f"/api/v1/voice/{sid}/silence")
    assert _status(client, gid) == "rolled_back"


def test_c1_client_scripted_go_does_not_count_when_flag_off(client):
    opened = client.post("/api/v1/ci/webhook", json=ci_body()).json()
    sid, sha = opened["session_id"], opened["artefact_sha256"]
    say_reason(client, sid, sha)
    out = client.post(f"/api/v1/voice/{sid}/utterance", json={"text": "", "artefact_sha256": sha, "scripted_intent": "go"}).json()
    assert out["accepted"] is False
    assert store.get_session(sid).state != "bound"


def test_c1_unknown_scripted_intent_is_unknown_even_with_flag(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_ALLOW_SCRIPTED_INTENT", "1")
    gid, sid, _sha = _spiking(client)
    out = client.post(f"/api/v1/voice/{sid}/utterance", json={"text": "", "scripted_intent": "x"}).json()
    assert out["accepted"] is False
    assert out["intent"] == "unknown"
    assert store.get_session(sid).deadline is not None
    # The engine itself treats an unlisted scripted intent as unknown (live relay calls it directly).
    again = engine.speak(sid, "", None, scripted_intent="anything")
    assert again["accepted"] is False and again["intent"] == "unknown"
    assert store.get_session(sid).deadline is not None
    client.post(f"/api/v1/voice/{sid}/silence")
    assert _status(client, gid) == "rolled_back"


def test_c1_flag_on_scripted_go_still_needs_hash(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_ALLOW_SCRIPTED_INTENT", "1")
    opened = client.post("/api/v1/ci/webhook", json=ci_body()).json()
    sid, sha = opened["session_id"], opened["artefact_sha256"]
    say_reason(client, sid, sha)
    out = client.post(f"/api/v1/voice/{sid}/utterance", json={"text": "", "artefact_sha256": "0" * 64, "scripted_intent": "go"}).json()
    assert out["accepted"] is False


# I1. A paired phone on a demo gate must not lock the laptop out, and may itself answer.


def _demo(client) -> tuple[str, str, str]:
    body = client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()
    return body["gate_id"], body["gate"]["session_id"], body["gate"]["artefact_sha256"]


def test_i1_paired_phone_socket_does_not_claim_a_demo_session(client, paired_mode):
    gid, sid, sha = _demo(client)
    token = device_auth.mint("someone-else")
    with client.websocket_connect(f"/ws/voice/{sid}", headers={device_auth.HEADER: token}) as socket:
        assert socket.receive_json()["type"] == "session"
    assert not store.get_session(sid).principal
    reason = say_reason(client, sid, sha)
    assert reason.status_code == 200, reason.text
    go = client.post(f"/api/v1/voice/{sid}/utterance", json={"text": "go", "artefact_sha256": sha, "channel": "typed"})
    assert go.status_code == 200, go.text
    assert go.json()["accepted"] is True, go.json()


def test_i1_paired_non_owner_can_answer_a_demo_gate(client, paired_mode):
    gid, sid, sha = _demo(client)
    headers = {device_auth.HEADER: device_auth.mint("someone-else")}
    voice = client.get(f"/api/v1/voice/{sid}").json()
    from tests.say import reason_text

    client.post(f"/api/v1/voice/{sid}/utterance", json={"text": reason_text(voice.get("gate") or {}), "artefact_sha256": sha}, headers=headers)
    go = client.post(f"/api/v1/voice/{sid}/utterance", json={"text": "go", "artefact_sha256": sha}, headers=headers).json()
    assert go["accepted"] is True, go
    # And the policy, called with a named speaker on a demo gate, does not refuse it.
    from shipgate.policy import approver_allows

    assert approver_allows(store.get_gate(gid), "someone-else", "go")[0] is True


def test_i1_ci_gate_keeps_the_strict_owner_rule(client, paired_mode):
    opened = client.post("/api/v1/ci/webhook", json=ci_body()).json()
    from shipgate.policy import approver_allows

    assert approver_allows(store.get_gate(opened["id"]), "someone-else", "go")[0] is False
    # A paired socket still claims a CI session.
    token = device_auth.mint("someone-else")
    with client.websocket_connect(f"/ws/voice/{opened['session_id']}", headers={device_auth.HEADER: token}) as socket:
        assert socket.receive_json()["type"] == "session"
    assert store.get_session(opened["session_id"]).principal == "someone-else"


# I2. Pause never loosens a stop or a rollback.


@pytest.mark.parametrize("first", ["stop", "rollback"])
def test_i2_pause_after_stop_or_rollback_keeps_roll_back(client, first):
    gid, sid, _sha = _shipped_ci(client)
    if first == "stop":
        client.post(f"/api/v1/gates/{gid}/stop")
    else:
        engine.rollback(gid, sid)
    before = _status(client, gid)
    assert _action(client, gid) == "roll_back"
    client.post(f"/api/v1/gates/{gid}/pause")
    assert _status(client, gid) == before
    assert _action(client, gid) == "roll_back"


def test_i2_pause_after_unknown_on_shipped_held_gate_keeps_roll_back(client):
    gid, sid, _sha = _shipped_ci(client)
    store.get_gate(gid).status = "held"
    assert _action(client, gid) == "roll_back"
    client.post(f"/api/v1/gates/{gid}/pause")
    assert _action(client, gid) == "roll_back"


def test_i2_pause_still_freezes_a_rolling_out_gate(client):
    gid, _sid, _sha = _shipped_ci(client)
    client.post(f"/api/v1/gates/{gid}/pause")
    assert _status(client, gid) == "paused"
    assert _action(client, gid) == "freeze"


# I3. "roll back" after a pause or stop rolls back on the first try.


def test_i3_roll_back_after_pause_rolls_back(client):
    gid, sid, _sha = _shipped_ci(client)
    client.post(f"/api/v1/gates/{gid}/pause")
    out = client.post(f"/api/v1/voice/{sid}/utterance", json={"text": "roll back"}).json()
    assert out["intent"] == "rollback"
    assert _status(client, gid) == "rolled_back"


# I4. An unrecognised sentence never moves a shipped gate.


def test_i4_unknown_sentence_does_not_move_a_healthy_rollout(client):
    gid, sid, _sha = _shipped_ci(client)
    out = client.post(f"/api/v1/voice/{sid}/utterance", json={"text": "okay thanks"}).json()
    assert out["accepted"] is False
    assert _status(client, gid) == "rolling_out"
    assert _action(client, gid) == "serve"


def test_i4_unknown_sentence_does_not_move_a_clear_gate(client):
    gid, sid, _sha = _shipped_ci(client)
    store.get_gate(gid).status = "clear"
    client.post(f"/api/v1/voice/{sid}/utterance", json={"text": "okay thanks"})
    assert _status(client, gid) == "clear"


# I5. Near-miss phrases are not a go.


@pytest.mark.parametrize(
    "text",
    ["go back", "go no further", "confirm nothing", "go away", "go home", "confirm later", "go back to the old one", "Go back."],
)
def test_i5_near_miss_phrases_are_not_go(text):
    assert engine.parse_intent(text)[0] != "go"


@pytest.mark.parametrize("text", ["go", "Go.", "go ahead", "go for it", "confirm", "confirm it", "go kar do", "go karo", "Go ahead please", "go e3dac0fe", "go 5 b 8 4", "Go, five B eight four", "go five bee eight four"])
def test_i5_real_go_phrases_still_go(text):
    assert engine.parse_intent(text)[0] == "go"


# I6. The demo audit mark is written only for an accepted request (after the rate limiter).


def test_i6_rate_limited_demo_posts_write_no_audit_mark(client, paired_mode, monkeypatch):
    monkeypatch.setenv("SHIPGATE_RL_VOICE_PER_MIN", "2")
    limits.limiter.reset()
    gid, sid, _sha = _demo(client)
    codes = []
    for _ in range(6):
        response = client.post(
            f"/api/v1/voice/{sid}/utterance",
            json={"text": "hmm"},
            headers={"x-forwarded-for": "203.0.113.9"},
        )
        codes.append(response.status_code)
    limits.limiter.reset()
    assert 429 in codes
    events = client.get(f"/api/v1/gates/{gid}").json()["audit_events"]
    marks = [e for e in events if e["kind"] == "voice.unpaired_demo"]
    assert len(marks) == sum(1 for code in codes if code != 429)


# I7. Pairing keys the client on the address Cloud Run sees (the last X-Forwarded-For hop).


def test_i7_forged_leftmost_hop_does_not_spread_failures(client, paired_mode):
    device_auth.reset_codes()
    limits.limiter.reset()
    for i in range(device_auth.MAX_FAILURES + 2):
        client.post("/api/v1/devices/pair", json={"code": "000000"}, headers={"x-forwarded-for": f"10.0.{i}.1, 198.51.100.7"})
    assert set(device_auth._failures) == {"198.51.100.7"}
    # Another real address still pairs.
    import time as _t

    ts = int(_t.time())
    code = device_auth.issue_code("ak9381", ts, device_auth.proof("ak9381", ts))["code"]
    ok = client.post("/api/v1/devices/pair", json={"code": code}, headers={"x-forwarded-for": "10.9.9.9, 198.51.100.8"})
    assert ok.status_code == 200, ok.text
    device_auth.reset_codes()
    limits.limiter.reset()


def test_i7_pair_route_is_rate_limited():
    assert limits.bucket_for("POST", "/api/v1/devices/pair") is not None


# I8. The phone repeats its hello while the page is open.

STATIC = Path(__file__).resolve().parents[1] / "shipgate" / "static"


def test_i8_phone_hello_repeats_inside_the_window():
    js = (STATIC / "phone.js").read_text(encoding="utf-8")
    match = re.search(r"const HELLO_EVERY_MS = ([0-9* ]+);", js)
    assert match, "HELLO_EVERY_MS missing"
    every_ms = eval(match.group(1), {"__builtins__": {}})  # digits and * only
    assert 0 < every_ms < setup_checks.HELLO_WINDOW_S * 1000 / 2
    timer = re.search(r"setInterval\(\(\) => \{([^}]*)\}, HELLO_EVERY_MS\)", js)
    assert timer, "no repeating hello timer"
    assert "sendHello()" in timer.group(1)
    assert "deviceToken" in timer.group(1)
    assert 'document.visibilityState === "visible"' in timer.group(1)


# I9. A person testing their repo a few times is not cut off.


def test_i9_five_checks_a_minute_apart_are_all_answered(monkeypatch):
    monkeypatch.setenv("SHIPGATE_SETUP_GITHUB", "1")
    setup_checks.reset()

    def fetch(url):
        return 404, ""

    states = [setup_checks.repo_status("o/r", fetch, now=100.0 + 61 * i, client="A")["state"] for i in range(5)]
    assert states == ["missing"] * 5
    assert setup_checks.CLIENT_NEW_PER_HOUR >= 20
    assert setup_checks.GITHUB_PER_HOUR == 50
    setup_checks.reset()


# I10. Barge-in, silence, stop and pause take the gate lock.


@pytest.mark.parametrize("name", ["barge_in", "silence_transition", "stop", "pause"])
def test_i10_mutations_wait_for_the_gate_lock(client, name):
    opened = client.post("/api/v1/ci/webhook", json=ci_body()).json()
    gid, sid = opened["id"], opened["session_id"]
    calls = {
        "barge_in": lambda: engine.barge_in(sid, "wait"),
        "silence_transition": lambda: engine.silence_transition(sid, source="explicit"),
        "stop": lambda: engine.stop(gid),
        "pause": lambda: engine.pause(gid),
    }
    held = threading.Event()
    release = threading.Event()

    def holder():
        with engine.gate_lock(gid):
            held.set()
            release.wait(5)

    t1 = threading.Thread(target=holder)
    t1.start()
    assert held.wait(2)
    t2 = threading.Thread(target=calls[name])
    t2.start()
    t2.join(0.3)
    blocked = t2.is_alive()
    release.set()
    t1.join(2)
    t2.join(2)
    assert blocked, f"{name} ran without the gate lock"


# M1. Bad input on decision routes is a 400 or 422, not a 500.


def test_m1_bad_utterance_body_is_a_client_error(client):
    opened = client.post("/api/v1/ci/webhook", json=ci_body()).json()
    sid = opened["session_id"]
    bad_json = client.post(f"/api/v1/voice/{sid}/utterance", content=b"not json", headers={"content-type": "application/json"})
    assert bad_json.status_code in {400, 422}
    wrong_type = client.post(f"/api/v1/voice/{sid}/utterance", json={"text": 5})
    assert wrong_type.status_code in {400, 422}
    not_object = client.post(f"/api/v1/voice/{sid}/utterance", json=["go"])
    assert not_object.status_code in {400, 422}


def test_m1_cloud_deploy_message_that_is_not_an_object_fails_closed(client):
    response = client.post("/api/v1/cloud-deploy/notification", json={"message": "x"})
    assert response.status_code < 500
    assert response.json().get("ok") is not True


# M2. A malformed socket frame does not drop the voice socket.


def test_m2_bad_socket_frame_answers_error_and_keeps_the_socket(client):
    opened = client.post("/api/v1/install/check", json={"package_name": "left-pad", "version": "1.0.0"}).json()
    with client.websocket_connect(f"/ws/voice/{opened['session_id']}") as socket:
        assert socket.receive_json()["type"] == "session"
        for _ in range(3):
            assert socket.receive_json()["type"] == "clock_ping"
        socket.send_text("not json")
        assert socket.receive_json()["type"] == "error"
        socket.send_json(["a", "list"])
        assert socket.receive_json()["type"] == "error"
        socket.send_json({"type": "clock_pong", "seq": 1, "client_ts_ns": "abc", "server_ns": 1})
        assert socket.receive_json()["type"] == "error"
        socket.send_json({"type": "prompt_spoken"})
        assert socket.receive_json()["type"] == "prompt_spoken"


# M3 to M5, M12. Repo check: workflow order, failed fetches, case and quotes, last_checked.


def _listing(*names):
    import json as _json

    return _json.dumps([{"type": "file", "name": name} for name in names])


def test_m3_ship_gate_workflow_is_read_even_after_ten_others(monkeypatch):
    monkeypatch.setenv("SHIPGATE_SETUP_GITHUB", "1")
    setup_checks.reset()
    others = ["build.yml", "ci.yml", "codeql.yml", "deploy.yml", "docs.yml", "e2e.yml", "lint.yml", "nightly.yml", "pages.yml", "publish.yml"]

    def fetch(url):
        if url.endswith("/contents/.github/workflows"):
            return 200, _listing(*others, "ship-gate-release.yml")
        if url.endswith("ship-gate-release.yml"):
            return 200, "jobs:\n  g:\n    steps:\n      - uses: ak9381/shipgate/ship-gate/gate-action@main\n"
        return 200, "name: x\n"

    assert setup_checks.repo_status("o/many", fetch, now=10.0, client="A")["state"] == "ok"
    setup_checks.reset()


def test_m4_failed_file_fetch_is_unknown_not_missing(monkeypatch):
    monkeypatch.setenv("SHIPGATE_SETUP_GITHUB", "1")
    setup_checks.reset()

    def fetch(url):
        if url.endswith("/contents/.github/workflows"):
            return 200, _listing("release.yml")
        return 429, ""

    assert setup_checks.repo_status("o/busy", fetch, now=10.0, client="A")["state"] == "unknown"
    setup_checks.reset()


@pytest.mark.parametrize(
    "line",
    ['- uses: AK9381/shipgate/ship-gate/gate-action@main', '- uses: "ak9381/shipgate/ship-gate/gate-action@main"', "uses: 'ak9381/shipgate/ship-gate/gate-action@v1'"],
)
def test_m5_uses_line_ignores_case_and_quotes(line):
    assert setup_checks.USES_LINE.match(line)


def test_m12_repo_status_carries_last_checked(monkeypatch):
    monkeypatch.setenv("SHIPGATE_SETUP_GITHUB", "1")
    setup_checks.reset()
    out = setup_checks.repo_status("o/r", lambda url: (404, ""), now=1000.0, client="A")
    assert out["last_checked"] == 1000.0
    again = setup_checks.repo_status("o/r", lambda url: (404, ""), now=1010.0, client="A")
    assert again["last_checked"] == 1000.0  # cached answer keeps its own time
    setup_checks.reset()


# M8. Typing pings do not defer an alert rollback.


def test_m8_activity_does_not_push_out_an_alert_rollback(client):
    gid, sid, _sha = _spiking(client)
    before = store.get_session(sid).deadline
    client.post(f"/api/v1/voice/{sid}/activity", json={"kind": "typing"})
    assert store.get_session(sid).deadline == before


# M9. The hello really runs after pairing and on load.


def _js_block(js: str, start_marker: str) -> str:
    start = js.index(start_marker)
    depth = 0
    for index in range(js.index("{", start), len(js)):
        if js[index] == "{":
            depth += 1
        elif js[index] == "}":
            depth -= 1
            if depth == 0:
                return js[start : index + 1]
    return js[start:]


def test_m9_hello_runs_on_load_and_after_pairing():
    js = (STATIC / "phone.js").read_text(encoding="utf-8")
    assert "sendHello()" in _js_block(js, "if (deviceToken) {\n  renderConnection();")
    pair_at = js.index("localStorage.setItem(DEVICE_KEY, deviceToken)")
    window = js[pair_at : js.index("\n}\n", pair_at)]
    assert "sendHello()" in window


# End-to-end review (6 Dec 2026). Phone page source checks and server pieces.


def _phone_js() -> str:
    return (STATIC / "phone.js").read_text(encoding="utf-8")


def _js_function(js: str, name: str) -> str:
    return _js_block(js, f"function {name}(")


def test_e2e_public_gate_says_demo(client):
    demo = client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()
    assert client.get(f"/api/v1/gates/{demo['gate_id']}").json()["demo"] is True
    ci = client.post("/api/v1/ci/webhook", json=ci_body()).json()
    assert client.get(f"/api/v1/gates/{ci['id']}").json()["demo"] is False


def test_e2e_c1_unpaired_page_never_tries_live_and_falls_back_on_refusal():
    js = _phone_js()
    wanted = _js_function(js, "liveWanted")
    # Owner decision 6 Dec 2026 (night): an unpaired page tries Live on a built-in demo gate only.
    assert "liveBlocked()" in wanted
    blocked = _js_function(js, "liveBlocked")
    assert "unpairedHere()" in blocked and "state.gate.demo" in blocked
    helper = _js_function(js, "unpairedHere")
    assert "device_auth" in helper and "deviceToken" in helper
    # A refused Live socket falls back to browser voice and typing over HTTP, never a stuck "Connecting".
    branch = js[js.index('m.code === "unpaired"') : js.index("\n", js.index('m.code === "unpaired"'))]
    assert "fallbackToBrowser(" in branch
    # The voice socket is not opened (and re-opened every 1.5 s) for an unpaired page; the server refuses it.
    assert "unpairedHere()" in _js_function(js, "openSocket")


def test_e2e_i1_demo_gate_shows_a_note_not_the_pair_card():
    js = _phone_js()
    sync = _js_function(js, "syncPairing")
    assert "demo" in sync and "pairCard" in sync and "showPairing(" in sync
    assert "syncPairing()" in _js_function(js, "loadHealth")
    assert "syncPairing()" in _js_block(js, "function lockOn(")
    assert "Only a paired phone can approve" not in sync


def test_e2e_unpinned_phone_skips_demo_gates():
    pick = _js_function(_phone_js(), "pickGate")
    assert "PINNED_GATE" in pick and ".demo" in pick


def test_e2e_i3_refused_unpaired_answer_says_why():
    body = _js_function(_phone_js(), "handleUtterance")
    assert "res.status === 401" in body
    assert 'This ${installGate() ? "install" : "release"} needs the paired phone.' in body


def test_e2e_m3_non_ascii_signature_is_401_not_500(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", "s" * 32)
    response = client.post(
        "/api/v1/ci/webhook",
        content=b'{"repo":"x"}',
        headers={"content-type": "application/json", "x-shipgate-signature": "sha256=é".encode("utf-8")},
    )
    assert response.status_code == 401


def test_trial_phone_rings_only_for_its_own_team():
    js = _phone_js()
    pick = _js_function(js, "pickGate")
    # Unpinned and scoped: only gates of this phone's trial team. Pinned pages are unchanged.
    assert "deviceScope" in pick and "g.team === deviceScope" in pick
    pair = _js_function(js, "showPairing")
    assert "r.body.scope" in pair and "SCOPE_KEY" in pair


def test_phone_labels_trial_gates():
    js = _phone_js()
    assert 'startsWith("trial-")' in _js_function(js, "renderHeader")
    assert "Trial · repo not verified" in js


def test_stale_open_gate_never_steals_the_idle_phone():
    """12 Dec 2026: a gate stuck with an open session kept taking the idle phone, even during a newer gate's alert."""
    import shutil
    import subprocess

    if shutil.which("node") is None:
        pytest.skip("node not installed")
    js = _phone_js()
    stale = js[js.index("const STALE_GATE_MS") : js.index("\n", js.index("const STALE_GATE_MS"))]
    source = "\n".join(
        [
            "let PINNED_GATE = null; const deviceScope = ''; const state = {};",
            js[js.index("const urgent =") : js.index("\n", js.index("const SETTLED_STATUS"))],
            stale,
            _js_function(js, "alertLive"),
            _js_function(js, "personHeld"),
            _js_function(js, "pickGate"),
            """
const ago = (min) => new Date(Date.now() - min * 60000).toISOString();
const stuck = { id: 'old', status: 'held', session_id: 's1', session: { state: 'awaiting_decision' }, created_at: ago(120) };
const fresh = { id: 'new', status: 'awaiting', session_id: 's2', session: { state: 'awaiting_decision' }, created_at: ago(1) };
const alert = { id: 'alert', status: 'rolling_out', session_id: 's3', session: { state: 'awaiting_decision', alert_reason: 'health_spike' }, created_at: ago(90) };
const out = {
  alone: (pickGate([stuck]) || {}).id || null,
  withFresh: pickGate([stuck, fresh]).id,
  withAlert: pickGate([stuck, alert]).id,
};
PINNED_GATE = 'old';
out.pinned = (pickGate([stuck, fresh]) || {}).id || null;
console.log(JSON.stringify(out));
""",
        ]
    )
    done = subprocess.run(["node", "-e", source], capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    import json

    assert json.loads(done.stdout) == {"alone": None, "withFresh": "new", "withAlert": "alert", "pinned": "old"}
