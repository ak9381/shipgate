"""Gemini Enterprise registration shape. This module does not call Discovery Engine.

Public registration steps:
https://docs.cloud.google.com/gemini/enterprise/docs/register-and-manage-an-adk-agent
Agent Runtime deploy:
https://docs.cloud.google.com/agent-builder/agent-engine/deploy
Licensing and trial terms are to confirm.
"""

from __future__ import annotations

import os

DOC_REGISTER = "https://docs.cloud.google.com/gemini/enterprise/docs/register-and-manage-an-adk-agent"
DOC_DEPLOY = "https://docs.cloud.google.com/agent-builder/agent-engine/deploy"


def enabled() -> bool:
    return os.environ.get("SHIPGATE_GEMINI_ENTERPRISE") == "1"


def status() -> dict:
    return {
        "integrated": False,
        "registered": False,
        "label": "Gemini Enterprise-ready",
        "enabled": enabled(),
        "gemini_enterprise_api": False,
        "doc_register": DOC_REGISTER,
        "doc_deploy": DOC_DEPLOY,
        "licensing": "to confirm",
        "note": "No Discovery Engine call has been made. Registration is not live.",
    }


def registration_body(project: str, location: str, engine_id: str, display_name: str) -> dict:
    return {
        "displayName": display_name,
        "description": "Ship Gate release agent. This body is not sent unless a person confirms a later run.",
        "adkAgentDefinition": {
            "provisionedReasoningEngine": {
                "reasoningEngine": f"projects/{project}/locations/{location}/reasoningEngines/{engine_id}"
            }
        },
    }


def registration_url(project: str, app_id: str, endpoint_location: str = "global") -> str:
    return (
        f"https://{endpoint_location}-discoveryengine.googleapis.com/v1alpha/projects/{project}"
        f"/locations/global/collections/default_collection/engines/{app_id}"
        "/assistants/default_assistant/agents"
    )


def review_release(gate, events: list[dict], chain: dict) -> dict:
    speakers = []
    policy = []
    for event in events:
        payload = event.get("payload") or {}
        if event.get("kind") in {"voice.decision", "shield.loaded", "shield.refused"} and payload.get("speaker"):
            speakers.append(payload.get("speaker"))
        if payload.get("policy"):
            policy.append(payload.get("policy"))
    shields = getattr(gate, "shields", None) or []
    loaded = next((item.get("sha256") for item in shields if item.get("loaded")), None)
    return {
        "gate_id": gate.id,
        "who_spoke": speakers,
        "gemini_found": {
            "provider": gate.provider_label,
            "live_gemini": False,
            "findings": [item.get("rule_id") for item in (gate.findings or [])],
        },
        "artefact_sha256": gate.announced_sha256,
        "shield_sha256": loaded,
        "policy_result": policy[-1] if policy else "policy off",
        "timestamps": [event.get("ts") for event in events],
        "chain_ok": bool(chain.get("ok")),
        "gemini_enterprise_api": False,
    }
