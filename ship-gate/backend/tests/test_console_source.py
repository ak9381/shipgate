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


def test_setup_only_on_empty_hash():
    app = (SRC / "App.tsx").read_text(encoding="utf-8")
    # Setup is the front door only for a bare URL: empty hash and no ?gate= link. "#/" stays the canvas.
    assert 'hash === ""' in app
    assert '.has("gate")' in app
    # A ?tour= or ?focus= link without a hash still opens the canvas.
    assert '.has("tour")' in app and '.has("focus")' in app
    assert '"#/setup"' in app and '"#/demo"' in app
    assert re.search(r"\^#\\/node\\/", app), "the #/node/* route must stay"
    # The canvas has no Setup link (a bare URL still opens Setup).
    assert 'href="#/setup"' not in app
    # Redesign (12 Dec 2026): one top bar on every page. Tabs for Releases, Installs and security and Judges'
    # evidence replace "Skip to canvas", and Pair a phone shows on every page, not only on setup.
    assert '<nav className="tabs' in app and 'aria-current={item.id === current ? "page" : undefined}' in app
    assert '"#/installs"' in app and '"#/node/judges"' in app
    assert not re.search(r"\{onSetup \? \(\s*<>\s*<button[^>]*pair-open", app)
    assert "pair-open" in app
    assert "<SetupView" in app and "<InstallsView" in app


def test_demo_prefills_chai_shop():
    text = (SRC / "Setup.tsx").read_text(encoding="utf-8")
    assert 'DEMO_HANDLE = "ak9381"' in text
    assert 'DEMO_REPO = "ak9381/chai-shop"' in text
    assert "readOnly={demo}" in text
    for url in (
        "https://github.com/ak9381/chai-shop",
        "https://github.com/ak9381/chai-shop/blob/main/.github/workflows/release.yml",
        "https://github.com/ak9381/chai-shop/actions/workflows/release.yml",
        "https://github.com/ak9381/chai-shop/actions/runs/47617354468",
    ):
        assert url in text
    assert "Repo and CI go green from real data. The phone goes green only when Akash's paired phone is online." in text
    assert "Open the live canvas" in text
    assert "Try a release now (no phone needed)" in text
    # The redesign (6 Dec 2026) shortened the card honesty lines; they stay visible on every card.
    assert "Needs one signed call from your CI." in text
    assert "Proves this handle's phone is online." in text
    assert "Finds the Ship Gate action in your workflows." in text
    assert "Opens a demo release. Answer it here. CI releases need the phone." in text
    api = (SRC / "setupApi.ts").read_text(encoding="utf-8")
    assert "/api/v1/setup/status" in api


def test_canvas_button_gated_on_three():
    text = (SRC / "Setup.tsx").read_text(encoding="utf-8")
    assert "of 3 connected" in text
    assert "Go to the live canvas" in text
    # A link, not a button (buttons never say go), and it has no target until all three are green.
    assert "aria-disabled={connected < 3}" in text
    assert 'href={connected === 3 ? "#/" : undefined}' in text
    # No polling loop faster than every 10 s; polling stops after about two minutes.
    api = (SRC / "setupApi.ts").read_text(encoding="utf-8")
    assert "POLL_MS = 10_000" in api or "POLL_MS = 15_000" in api
    assert "POLL_FOR_MS = 120_000" in api
    # Chained timeouts, one call at a time; no interval loop.
    assert "setInterval" not in text
    # Commands are built only from a validated repo.
    assert 'const shown = repoValid ? cleanRepo : PLACEHOLDER_REPO' in text
