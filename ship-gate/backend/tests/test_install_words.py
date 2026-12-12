"""An install gate is spoken about as an install, never a release (real call, 13 Dec 2026). Release gates keep release."""

from __future__ import annotations

import json

import pytest

from shipgate import live_relay


def _gate(client, kind):
    from shipgate.store import store

    opened = client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()
    gate = store.get_gate(opened["gate_id"])
    gate.kind = kind
    return gate, store.get_session(opened["session_id"])


def _instructions(gate, session):
    config = live_relay.live_config(gate)
    tools = json.dumps(config["tools"])
    opening = live_relay.kickoff_text(gate, session, "n0nce").split("\n")[0]
    return config["system_instruction"] + tools + opening


@pytest.mark.parametrize("kind", ["preinstall", "install"])
def test_install_gate_words_say_install(client, kind):
    text = _instructions(*_gate(client, kind))
    assert "why this install is held" in text and "release" not in text.lower()


def test_ci_gate_words_keep_release(client):
    text = _instructions(*_gate(client, "ci"))
    assert "why this release is held" in text and "this held release" in text


def test_resume_opening_says_install(client):
    gate, session = _gate(client, "preinstall")
    session.resumed = {"held_by_silence": False}
    opening = live_relay.kickoff_text(gate, session, "n0nce").split("\n")[0]
    assert "same install" in opening and "release" not in opening.split('"')[0].lower()


def test_phone_page_says_install_for_install_gates():
    from pathlib import Path

    static = Path(live_relay.__file__).parent / "static"
    js, html = (static / "phone.js").read_text(encoding="utf-8"), (static / "phone.html").read_text(encoding="utf-8")
    assert 'installGate() ? "An install is held for you." : "A release is held for you."' in js
    assert "No release waiting" not in js + html and ">Nothing waiting<" in html
