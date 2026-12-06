"""The console signs pairing requests in the browser (packages/web-console/src/pair.ts).
These vectors are pinned in packages/web-console/tests/pair.test.ts too, so a change on either side fails a test."""

from shipgate import device_auth

KEY = "  test-only-dummy-key-0123456789abcdef  "  # dummy test value, never a real key
TS = 1765000000
VECTORS = {
    "octocat": "f92122f134450fbb1b4c869b24dd282b8eb9e77811011b4fa2c4546575df7a5a",
    " @Octo-Cat ": "7b7289741b690e1f26841b7dc84459aad06c00aaaf0c8b1a8b51ba110019b367",
    "@@Mona_Lisa": "24ad1e1c48f498674143c05db76679c44e8006a85bd0e944344040b9a7dd79a4",
}


def test_proof_vectors_match_the_console(monkeypatch):
    monkeypatch.setenv("SHIPGATE_DEVICE_KEY", KEY)
    for handle, expected in VECTORS.items():
        assert device_auth.proof(handle, TS) == expected


def test_console_sends_principal_ts_proof_only():
    from pathlib import Path

    src = (Path(__file__).resolve().parents[2] / "packages" / "web-console" / "src" / "pair.ts").read_text(encoding="utf-8")
    assert "JSON.stringify({ principal, ts, proof })" in src
    assert "pair-code." in src
