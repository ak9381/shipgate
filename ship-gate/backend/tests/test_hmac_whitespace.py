"""The CI signing secret is compared without surrounding whitespace.

The first real GitHub Actions run (3 Dec 2026) was refused with "bad
signature": the Secret Manager value was created by piping `openssl rand -hex
32` into gcloud, which stores a trailing newline, while the GitHub secret held
the same 64 characters without it. Both sides now strip surrounding
whitespace. A secret that is only whitespace counts as unset (fail closed off
loopback). A different secret is still refused.
"""

import hashlib
import hmac
import importlib.util
from pathlib import Path

import pytest
from fastapi import HTTPException

from shipgate import main

KEY = "a" * 64
RAW = b'{"x": 1}'


def _sig(secret: str) -> str:
    return "sha256=" + hmac.new(secret.encode(), RAW, hashlib.sha256).hexdigest()


def test_server_secret_with_trailing_newline_matches_stripped_client(monkeypatch):
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", KEY + "\n")
    main._require_hmac(RAW, _sig(KEY), host="203.0.113.7")


def test_client_secret_with_newline_is_stripped_too():
    path = Path(__file__).resolve().parents[2] / "scripts" / "ci_release_gate.py"
    spec = importlib.util.spec_from_file_location("ci_release_gate_ws", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.sign(KEY + "\n", RAW) == _sig(KEY)


def test_wrong_secret_still_refused(monkeypatch):
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", KEY + "\n")
    with pytest.raises(HTTPException) as err:
        main._require_hmac(RAW, _sig("b" * 64), host="203.0.113.7")
    assert err.value.status_code == 401


def test_whitespace_only_secret_counts_as_unset(monkeypatch):
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", "  \n")
    with pytest.raises(HTTPException) as err:
        main._require_hmac(RAW, _sig(""), host="203.0.113.7")
    assert err.value.status_code == 401
