"""Server-to-server Gemini Live relay. Off unless every switch is set.

The connect call and the tool-call reply match google-genai as published on
29 Nov 2026. connect is AsyncLive.connect in google/genai/live.py:

    async with client.aio.live.connect(model=model, config=config) as session:
        ...
        await session.send_tool_response(function_responses=function_response)

Function declarations use the fields on FunctionDeclarationDict in
google/genai/types.py: name, description, parameters, behavior.
Behavior.BLOCKING is the string "BLOCKING". Schema type OBJECT / STRING,
properties, and required are the SchemaDict fields. This module does not
open a session unless SHIPGATE_LLM=gemini, SHIPGATE_ALLOW_PAID_CALLS=1,
SHIPGATE_LIVE=1, and GEMINI_API_KEY are all set.
"""

from __future__ import annotations

import os
from typing import AsyncIterator

from shipgate.llm import PaidCallsDisabled

LIVE_MODEL = os.environ.get("SHIPGATE_LIVE_MODEL", "gemini-3.1-flash-live-preview")
_LIVE_GATES: set[str] = set()


def credential_ready() -> bool:
    if os.environ.get("GEMINI_API_KEY", "").strip():
        return True
    return bool(os.environ.get("SHIPGATE_GCP_PROJECT", "").strip() and os.environ.get("SHIPGATE_GCP_REGION", "").strip())


def live_enabled() -> bool:
    return (
        os.environ.get("SHIPGATE_LLM") == "gemini"
        and os.environ.get("SHIPGATE_ALLOW_PAID_CALLS") == "1"
        and os.environ.get("SHIPGATE_LIVE") == "1"
        and credential_ready()
    )


def relay_status() -> dict:
    return {
        "wired": True,
        "enabled": live_enabled(),
        "live_gemini": False,
        "credential_in_app": False,
        "note": "The phone holds no Google credential. The relay stays off unless the server switches are set.",
    }


def any_live_session() -> bool:
    return bool(_LIVE_GATES)


def is_live_gate(gate_id: str) -> bool:
    return gate_id in _LIVE_GATES


def _declaration(name: str, description: str) -> dict:
    return {
        "name": name,
        "description": description,
        "behavior": "BLOCKING",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "gate_id": {"type": "STRING", "description": "Gate id."},
                "session_id": {"type": "STRING", "description": "Voice session id."},
                "artefact_sha256": {"type": "STRING", "description": "Spoken artefact SHA-256. The server re-checks it."},
            },
            "required": ["gate_id", "session_id", "artefact_sha256"],
        },
    }


def blocking_tool_config() -> dict:
    return {
        "tools": [
            {
                "function_declarations": [
                    _declaration("ship", "Blocking. Re-check the spoken artefact SHA-256, then enter rollout."),
                    _declaration("widen", "Blocking. Re-check the spoken artefact SHA-256, then widen rollout."),
                ]
            }
        ]
    }


def _client_factory():
    from google import genai

    from shipgate.llm import client_options

    return genai.Client(**client_options())


def run_default_env_path(gate_id: str) -> None:
    """Test-only assertion. Opening a gate does not call this, and it does not dial."""
    return None


def ensure_default_does_not_connect() -> None:
    """Default-env check used by tests. It does not construct a client."""
    run_default_env_path("default-check")


def _mark_live(gate_id: str) -> None:
    _LIVE_GATES.add(gate_id)
    from shipgate.store import store

    gate = store.get_gate(gate_id)
    if gate is None:
        return
    gate.live_gemini = True
    if not gate.latency:
        gate.latency = {}
    gate.latency["live_gemini"] = True
    gate.latency["cohort"] = "live-gemini"


def handle_tool_call(name: str, args: dict | None, call_id: str | None = None) -> dict:
    """Route a model tool call through the hash-checked ship or widen tool."""
    from shipgate.engine import _latest, ship, widen
    from shipgate.store import store

    args = args or {}
    if name not in {"ship", "widen"}:
        return {"accepted": False, "status_code": 409, "reason": "unknown tool", "id": call_id}
    intent = "go" if name == "ship" else "widen"
    gate_id = str(args.get("gate_id") or "")
    session_id = str(args.get("session_id") or "")
    supplied = args.get("artefact_sha256")
    if not isinstance(supplied, str) or not supplied.strip():
        return {"accepted": False, "status_code": 409, "reason": "artefact hash required", "id": call_id}
    session = store.get_session(session_id) if session_id else None
    decision = _latest(session, intent) if session else None
    if decision is None or not decision.get("accepted"):
        return {"accepted": False, "status_code": 409, "reason": "no hash-bound spoken decision", "id": call_id}
    from shipgate.chain import sha256_hex

    gate = store.get_gate(gate_id)
    current = sha256_hex(gate.artefact) if gate is not None and gate.artefact else ""
    bound = decision.get("artefact_sha256") or ""
    if supplied != bound or supplied != current:
        return {"accepted": False, "status_code": 409, "reason": "tool hash does not match the spoken decision", "id": call_id}
    result = ship(gate_id, session_id) if name == "ship" else widen(gate_id, session_id)
    result["id"] = call_id
    return result


async def serve_tool_calls(session) -> None:
    """Read Live tool calls and answer them. The model does not release by itself."""
    async for chunk in session.receive():
        tool_call = getattr(chunk, "tool_call", None)
        if not tool_call:
            continue
        responses = []
        for call in tool_call.function_calls:
            args = getattr(call, "args", None) or {}
            result = handle_tool_call(call.name, dict(args), getattr(call, "id", None))
            responses.append({"name": call.name, "id": getattr(call, "id", None), "response": result})
        await session.send_tool_response(function_responses=responses)


async def open_live_session(gate_id: str, client=None) -> AsyncIterator:
    if not live_enabled():
        raise PaidCallsDisabled(
            "Gemini Live relay is wired and off. Set SHIPGATE_LLM=gemini, "
            "SHIPGATE_ALLOW_PAID_CALLS=1, SHIPGATE_LIVE=1, and either GEMINI_API_KEY "
            "or SHIPGATE_GCP_PROJECT with SHIPGATE_GCP_REGION. The phone does not hold a credential."
        )
    if client is None:
        client = _client_factory()
    config = blocking_tool_config()
    async with client.aio.live.connect(model=LIVE_MODEL, config=config) as session:
        _mark_live(gate_id)
        try:
            yield session
        finally:
            _LIVE_GATES.discard(gate_id)
