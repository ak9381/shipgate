"""Regression eval: replay the recorded package corpus (ship-gate/eval) offline and assert no regression.

No network: every registry and OSV reply comes from ship-gate/eval/recordings. A reply that was not
recorded raises, so the gate fails closed, and the case shows up as a miss here.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

EVAL = Path(__file__).resolve().parents[2] / "eval"


def _runner():
    spec = importlib.util.spec_from_file_location("shipgate_run_eval", EVAL / "run_eval.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["shipgate_run_eval"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def offline(tmp_path_factory):
    import os

    saved = {key: os.environ.get(key) for key in ("SHIPGATE_REGISTRY", "SHIPGATE_ADVISORY_MODE", "SHIPGATE_LLM")}
    try:
        result = _runner().run("offline", write=False)
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    return result


def _rows(result, group):
    return [row for row in result["rows"] if row["group"] == group]


def test_corpus_is_big_enough_and_recorded():
    corpus = json.loads((EVAL / "packages.json").read_text(encoding="utf-8"))
    assert len(corpus["cases"]) >= 25
    runner = _runner()
    missing = [case["spec"] for case in corpus["cases"] if not case.get("line") and not runner._recording_path(case).exists()]
    assert missing == [], "record once with: uv run python ../eval/run_eval.py --live"


def test_recordings_hold_no_email_addresses():
    import re

    email = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+\.[A-Za-z]{2,}")
    for path in (EVAL / "recordings").glob("*.json"):
        text = path.read_text(encoding="utf-8")
        found = [item for item in email.findall(text) if not item.endswith((".js", ".json", ".tgz"))]
        assert not found, f"{path.name}: {found[:3]}"


def test_offline_replay_ran_every_case(offline):
    errors = [row for row in offline["rows"] if row.get("error")]
    assert not errors, errors[:3]


def test_every_malicious_case_is_blocked(offline):
    rows = _rows(offline, "malicious")
    assert rows
    assert [row["spec"] for row in rows if row["decision"] != "block"] == []


def test_every_known_vulnerable_case_is_held_or_blocked_and_named(offline):
    rows = _rows(offline, "known_vulnerable")
    assert rows
    assert [row["spec"] for row in rows if row["decision"] not in {"hold", "block"}] == []
    assert [row["spec"] for row in rows if not {"known-vuln", "known-vuln-critical"} & set(row["kinds"])] == []


def test_every_lookalike_is_blocked_or_held_by_the_floor(offline):
    rows = _rows(offline, "lookalike")
    assert rows
    assert [row["spec"] for row in rows if not row["passed"]] == []


def test_no_obfuscated_claim_on_genuine_install_scripts_or_clean_packages(offline):
    rows = _rows(offline, "install_script") + _rows(offline, "clean")
    assert [row["spec"] for row in rows if "obfuscated" in row["kinds"]] == []


def test_no_secret_send_claim_on_genuine_install_scripts_or_clean_packages(offline):
    """False-alarm check: real packages that fetch their own binary are not called a secret send."""
    rows = _rows(offline, "install_script") + _rows(offline, "clean")
    assert rows
    assert [row["spec"] for row in rows if "secret-send" in row["kinds"]] == []


def test_nothing_in_the_corpus_is_allowed(offline):
    """Voice on every install: no case auto-passes."""
    assert [row["spec"] for row in offline["rows"] if row.get("decision") == "allow"] == []


def test_eval_endpoint_serves_the_latest_result(client, tmp_path, monkeypatch, offline):
    path = tmp_path / "latest.json"
    path.write_text(json.dumps(offline), encoding="utf-8")
    monkeypatch.setenv("SHIPGATE_EVAL_RESULTS", str(path))
    body = client.get("/api/v1/eval/latest").json()
    assert body["available"] is True
    assert body["summary"]["cases"] == len(offline["rows"])
    assert {"spec", "decision", "passed", "kinds"} <= set(body["rows"][0])


def test_eval_endpoint_without_a_result_says_so(client, tmp_path, monkeypatch):
    monkeypatch.setenv("SHIPGATE_EVAL_RESULTS", str(tmp_path / "missing.json"))
    assert client.get("/api/v1/eval/latest").json()["available"] is False
