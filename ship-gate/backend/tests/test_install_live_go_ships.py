"""After a bound go the phone's ship call must survive a 429 or 503: those change nothing on the server.

13 Dec 2026: one 429 on the ship call left an install gate awaiting forever (no tool.go, the burst stayed open).
The backend half still holds: a live reason with a voice check, then say_go, then one ship call clears the gate."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from shipgate import live_relay
from shipgate.store import store
from tests import registry_fakes
from tests.registry_fakes import live  # noqa: F401 (fixture)
from tests.test_registry_npm_routes import TGZ, _held_gate, auth, five  # noqa: F401 (fixture)
from tests.test_voice_check import delivery

PHONE = Path(__file__).resolve().parents[1] / "shipgate" / "static" / "phone.js"


def test_live_reason_with_voice_check_then_go_then_ship_clears(client, live, auth):
    from tests.test_registry_live import NATURAL

    registry_fakes.install(five[:1])
    gate = _held_gate(client, auth)
    sid = gate.session_id
    assert live_relay.handle_live_tool("submit_reason", {}, sid, NATURAL, delivery=delivery())["accepted"]
    assert (store.get_session(sid).review or {}).get("voice_check")
    assert live_relay.handle_live_tool("say_go", {}, sid, "go")["accepted"]
    shipped = client.post(f"/api/v1/gates/{gate.id}/tools/ship", headers={"X-Shipgate-Voice-Session": sid})
    assert shipped.status_code == 200, shipped.json()
    assert store.get_gate(gate.id).status == "clear"
    assert client.get(TGZ.format(i=0), headers=auth).status_code == 200


def _run_call_tool(tmp_path, statuses: list[int]) -> dict:
    src = PHONE.read_text(encoding="utf-8")
    start = src.index("const TOOL_RETRY_MS")
    end = src.index("/* ---------- digest readback")
    script = tmp_path / "calltool.js"
    script.write_text(
        "const statuses = " + json.dumps(statuses) + ";\nconst seen = [];\nconst out = {};\n"
        "globalThis.setTimeout = (fn) => fn();\n"
        "const state = { gateId: 'g_1', sessionId: 'v_1', gate: { kind: 'preinstall' } };\n"
        "async function api(path) { const s = statuses.shift(); seen.push(path);"
        " return { ok: s === 200, status: s, body: s === 200 ? { accepted: true, status: 'clear' } : null }; }\n"
        "const noop = () => {};\nconst mark = noop, setPhase = (p) => { out.phase = p; }, flapFromGate = noop, showReceipt = noop,"
        " setSub = noop, speakThenListen = noop, toast = noop, installGate = () => true, copy = () => '';\n"
        "async function refuse(reason) { out.refused = reason; }\n"
        + src[start:end]
        + "\ncallTool('ship').then(() => console.log(JSON.stringify({ calls: seen.length, ...out })));\n",
        encoding="utf-8",
    )
    run = subprocess.run(["node", str(script)], capture_output=True, text=True, encoding="utf-8", check=True)
    return json.loads(run.stdout.strip().splitlines()[-1])


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_phone_ship_call_retries_a_429_and_a_503(tmp_path):
    assert _run_call_tool(tmp_path, [429, 503, 200]) == {"calls": 3, "phase": "done"}


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_phone_ship_call_still_fails_closed(tmp_path):
    assert _run_call_tool(tmp_path, [429] * 6)["refused"] == "status 429"
    out = _run_call_tool(tmp_path, [409])
    assert out["calls"] == 1 and out["refused"] == "status 409", "a real refusal is never retried"


def test_phone_polls_one_at_a_time():
    src = PHONE.read_text(encoding="utf-8")
    body = src[src.index("async function poll()"):src.index("async function pollOnce()")]
    assert "if (polling" in body and "pollPauseUntil" in body
