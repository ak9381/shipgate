"""The CI script does not call ship while the Gemini verdict is still pending.

With the verdict in the background (test_verdict_in_background.py), the ship
tool refuses with 409 until it lands. The CI script treated any refused ship
as a failed pipeline. It now waits while verdict_pending is true and ships
once it lands. Nothing here touches the network.
"""

import importlib.util
from pathlib import Path


def _module():
    path = Path(__file__).resolve().parents[2] / "scripts" / "ci_release_gate.py"
    spec = importlib.util.spec_from_file_location("ci_release_gate_verdict", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_ci_waits_for_the_verdict_then_ships(monkeypatch):
    ci = _module()
    digest = "a" * 64
    views = [
        {"status": "awaiting", "artefact_sha256": digest, "verdict_pending": True},
        {"status": "awaiting", "artefact_sha256": digest, "verdict_pending": False},
        {"status": "rolling_out", "artefact_sha256": digest, "verdict_pending": False},
    ]
    shipped = []
    current = {}

    def fake_call(method, url, raw=None, headers=None, timeout=20):
        if method == "POST" and url.endswith("/tools/ship"):
            if current.get("verdict_pending"):
                return 409, {"accepted": False, "reason": "Gemini is still checking the evidence; held"}
            shipped.append(len(views))
            return 200, {"accepted": True}
        current.clear()
        current.update(views.pop(0) if len(views) > 1 else views[0])
        return 200, dict(current)

    monkeypatch.setattr(ci, "call", fake_call)
    monkeypatch.setattr(ci, "spoken_go", lambda gate, d: True)
    monkeypatch.setattr(ci, "verified_ship", lambda gate, d: gate["status"] == "rolling_out")
    monkeypatch.setattr(ci, "latency_summary", lambda api: "")
    monkeypatch.setattr(ci.time, "sleep", lambda _s: None)
    assert ci.wait_for_go("http://api", "g_1", "v_1", digest, wait_seconds=5, poll_seconds=0) == 0
    assert len(shipped) == 1, "ship was called once, after the verdict landed (a pending ship gets 409 and fails the run)"
