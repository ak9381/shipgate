import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "packages" / "web-console" / "src"
BUTTON = re.compile(r"<button\b[^>]*>.*?</button>", re.I | re.S)
FORBIDDEN = re.compile(r"\b(approve|ship|widen|go)\b", re.I)
HANDLER = re.compile(r"\b(onApprove|handleShip|widenRollout|approveGate)\b")


def test_latency_panel_reads_segments_not_stamps():
    text = (SRC / "App.tsx").read_text(encoding="utf-8")
    for key in ("scan_ms", "voice_dispatch_ms", "human_turn_ms", "release_commit_ms", "total_e2e_ms"):
        assert key in text
    assert "scripted delay, not a person" in text
    # QA (3 Dec 2026): the old note said scan_ms "includes npm test and npm pack"; it does not. It is t0 to t1.
    assert "npm test and npm pack" not in text
    assert "scan_ms runs from the trigger" in text
    assert "not voice latency" in text
    assert "latency?.cohort" in text
    assert "latency?.provider_label" in text
    assert "latency?.live_gemini" in text
    assert "Not live Gemini Live latency" in text
    for stamp in ("t0", "t1", "t2", "t3", "t4"):
        assert f"latency?.{stamp}" not in text
        assert f"latency.{stamp}" not in text
        assert f'["{stamp}"' not in text


def test_console_has_no_release_controls():
    files = list(SRC.rglob("*.tsx")) + list(SRC.rglob("*.ts"))
    assert files, SRC
    for path in files:
        text = path.read_text(encoding="utf-8")
        assert not HANDLER.search(text), path.name
        for button in BUTTON.findall(text):
            assert not FORBIDDEN.search(button), button
