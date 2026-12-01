#!/usr/bin/env python3
"""Scripted phone. Speaks go on the voice socket, then calls the ship tool.

This is the phone path. The pipeline does not call ship itself.
human_turn_ms includes the printed delay. It is not a person.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from http_json import request_json
from ws_json import Ws

SCRIPTED_DELAY_S = 0.05


def drive(
    api: str,
    gate_id: str,
    session_id: str,
    artefact_sha: str,
    delay: float = SCRIPTED_DELAY_S,
    ship_after_pause: bool = False,
    ship_after_stop: bool = False,
) -> int:
    print(f"scripted delay, not a person: {delay} s")
    ws_url = api.rstrip("/").replace("http://", "ws://").replace("https://", "wss://")
    sock = Ws(ws_url + f"/ws/voice/{session_id}")
    try:
        pongs = 0
        saw_session = False
        acked = False
        deadline = time.time() + 8
        while time.time() < deadline and pongs < 3:
            message = sock.recv_json()
            kind = message.get("type")
            if kind == "session":
                saw_session = True
                continue
            if kind != "clock_ping":
                continue
            sock.send_json(
                {
                    "type": "clock_pong",
                    "seq": message.get("seq"),
                    "client_ts_ns": time.time_ns(),
                    "server_ns": message.get("server_ns"),
                }
            )
            pongs += 1
        if not saw_session or pongs < 3:
            print("fail closed: clock sync did not finish")
            return 1
        if not acked:
            sock.send_json({"type": "alert_ack", "session_id": session_id, "client_ts_ns": time.time_ns()})
            acked = True
        time.sleep(delay)
        _, gate = request_json("GET", api.rstrip("/") + f"/api/v1/gates/{gate_id}")
        rules = " ".join(str(item.get("rule_id") or "") for item in (gate or {}).get("findings") or [])
        name = (gate or {}).get("package") or (gate or {}).get("repo") or "change"
        reason = f"I need this change for {name}. I accept the risk. Findings: {rules}."
        sock.send_json({"type": "utterance", "text": reason, "artefact_sha256": artefact_sha})
        sock.sock.settimeout(2)
        reason_deadline = time.time() + 8
        passed = False
        while time.time() < reason_deadline and not passed:
            try:
                reply = sock.recv_json()
            except TimeoutError:
                continue
            if reply.get("type") == "decision" and (reply.get("reviewer") or {}).get("verdict") == "pass":
                passed = True
        if not passed:
            print("fail closed: reviewer did not pass the reason")
            return 1
        sock.send_json({"type": "utterance", "text": "go", "artefact_sha256": artefact_sha})
        heard = False
        deadline = time.time() + 8
        while time.time() < deadline and not heard:
            try:
                reply = sock.recv_json()
            except TimeoutError:
                continue
            if reply.get("type") == "decision":
                heard = bool(reply.get("accepted"))
                break
        if not heard:
            print("fail closed: spoken go was not accepted")
            return 1
    finally:
        sock.close()
    wait_for = "paused" if ship_after_pause else "stopped" if ship_after_stop else ""
    if wait_for:
        deadline = time.time() + 20
        while time.time() < deadline:
            status, gate = request_json("GET", api.rstrip("/") + f"/api/v1/gates/{gate_id}")
            if status == 200 and gate.get("status") == wait_for:
                break
            time.sleep(0.1)
        else:
            print("fail closed:", wait_for, "did not arrive")
            return 1
    status, body = request_json(
        "POST",
        api.rstrip("/") + f"/api/v1/gates/{gate_id}/tools/ship",
        headers={"X-Shipgate-Voice-Session": session_id},
    )
    if status != 200 or not body.get("accepted"):
        print("fail closed: ship tool rejected the go")
        return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--api", required=True)
    parser.add_argument("--gate", required=True)
    parser.add_argument("--session", required=True)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--ship-after-pause", action="store_true")
    parser.add_argument("--ship-after-stop", action="store_true")
    args = parser.parse_args()
    return drive(
        args.api,
        args.gate,
        args.session,
        args.sha,
        ship_after_pause=args.ship_after_pause,
        ship_after_stop=args.ship_after_stop,
    )


if __name__ == "__main__":
    raise SystemExit(main())
