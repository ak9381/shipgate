"""The Actions workflow file is present and unrun. Parsing it is not a live run."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
WORKFLOW = ROOT / ".github" / "workflows" / "shipgate-gate.yml"


def test_workflow_file_parses_and_calls_the_local_scripts():
    import yaml

    text = WORKFLOW.read_text(encoding="utf-8")
    assert "This file has not been run on GitHub Actions" in text
    assert "http://127.0.0.1" not in text
    assert "localhost" not in text
    assert "SHIPGATE_ALLOW_PAID_CALLS" not in text
    assert "|| true" not in text
    assert "continue-on-error" not in text
    doc = yaml.safe_load(text)
    assert doc["name"] == "shipgate gate"
    env = doc["jobs"]["gate"]["env"]
    assert env["SHIPGATE_LLM"] == "fake"
    assert env["SHIPGATE_CI_HMAC_SECRET"] == "${{ secrets.SHIPGATE_CI_HMAC_SECRET }}"
    run = doc["jobs"]["gate"]["steps"][-1]["run"]
    assert "scripts/ci_pipeline.py" in run
    assert "scripts/run_ci_locally.py" not in run
    assert "--boot" not in run
    assert "fail closed: SHIPGATE_API_URL is unset" in run
