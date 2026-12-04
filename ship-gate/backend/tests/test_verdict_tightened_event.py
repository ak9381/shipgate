"""A model verdict that tightens the route leaves an audit event saying why (live gate g_48eee6378f01, 4 Dec 2026).

The sandbox report recorded only the sandbox's own route ("voice"), and the gate went to blocked with no event
naming the cause: the Gemini investigator's re-read of the sandbox evidence. Now a "verdict.tightened" event
carries the source, the routes before and after, the provider, the cited excerpt lines and the verdict's first
line, and sandbox.report carries the final route.
"""

from __future__ import annotations

import re

from shipgate import llm
from tests.test_sandbox import clean_report, demo_gate, post, signed  # noqa: F401 - fixture
from tests.test_verdict_in_background import _land, _model, _open, jobs  # noqa: F401 - fixture


def _blocking_model(monkeypatch):
    def investigate(evidence_text, draft):
        cite = re.search(r"\[E\d+:\d+\]", evidence_text).group(0)
        return {"text": f"Verdict: block {cite}. The install step reads a secret {cite}.", "provider": "gemini",
                "label": "gemini", "live_gemini": True}

    monkeypatch.setattr(llm, "investigate", investigate)


def _events(gate: dict, kind: str) -> list[dict]:
    return [e["payload"] for e in gate["audit_events"] if e["kind"] == kind]


def test_sandbox_model_block_is_recorded(signed, monkeypatch):  # noqa: F811
    gate = demo_gate(signed, sandbox_expected=True)
    _blocking_model(monkeypatch)
    viewed = post(signed, f"/api/v1/gates/{gate['id']}/sandbox-report", clean_report("sbx_tight")).json()
    assert viewed["status"] == "blocked"
    report = _events(viewed, "sandbox.report")[-1]
    assert report["route"] == "clear" and report["final_route"] == "block"
    tightened = _events(viewed, "verdict.tightened")
    assert len(tightened) == 1
    event = tightened[0]
    assert event["source"] == "sandbox"
    # "from" is the gate's route just before the model read the evidence (a release always asks: voice);
    # the sandbox policy's own route is kept beside it.
    assert (event["from"], event["to"], event["sandbox_route"]) == ("voice", "block", "clear")
    assert event["provider"] == "gemini"
    assert event["citations"] and all(re.fullmatch(r"\[E\d+:\d+\]", c) for c in event["citations"])
    assert event["line"].startswith("Verdict: block")


def test_sandbox_without_model_tightening_adds_no_event(signed):  # noqa: F811
    gate = demo_gate(signed, sandbox_expected=True)
    viewed = post(signed, f"/api/v1/gates/{gate['id']}/sandbox-report", clean_report("sbx_plain")).json()
    assert not _events(viewed, "verdict.tightened")
    assert _events(viewed, "sandbox.report")[-1]["final_route"] in {"clear", "voice"}


def test_background_verdict_block_is_recorded(client, jobs, monkeypatch):  # noqa: F811
    _model(monkeypatch)
    gate = _open(client)
    _blocking_model(monkeypatch)
    _land(jobs)
    viewed = client.get(f"/api/v1/gates/{gate['id']}").json()
    assert viewed["status"] == "blocked"
    event = _events(viewed, "verdict.tightened")[-1]
    assert event["source"] == "investigator" and event["to"] == "block" and event["from"] != "block"
    assert event["citations"]


def test_synchronous_verdict_block_is_recorded(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_ASYNC_VERDICT", "0")
    _blocking_model(monkeypatch)
    opened = client.post("/api/v1/talk", json={"text": "ship demo-payments"}).json()
    viewed = client.get(f"/api/v1/gates/{opened['gate_id']}").json()
    assert viewed["status"] == "blocked"
    event = _events(viewed, "verdict.tightened")[-1]
    assert event["source"] == "investigator" and event["to"] == "block"
