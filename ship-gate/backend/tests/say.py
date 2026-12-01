"""Helpers so a test can give a reviewer-passing reason before go."""

from __future__ import annotations


def reason_text(gate: dict) -> str:
    rules = " ".join(str(item.get("rule_id") or "") for item in gate.get("findings") or [])
    name = gate.get("package") or gate.get("repo") or "package"
    return f"I need this change for {name}. I accept the risk. Findings: {rules}."


def say_reason(client, session_id: str, artefact_sha: str):
    voice = client.get(f"/api/v1/voice/{session_id}").json()
    gate = voice.get("gate") or {}
    return client.post(
        f"/api/v1/voice/{session_id}/utterance",
        json={"text": reason_text(gate), "artefact_sha256": artefact_sha},
    )
