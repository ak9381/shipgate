"""The Cloud Build example: key from Secret Manager only, gate before deploy, a failed gate stops the build."""

import re
from pathlib import Path

import yaml

CONFIG = Path(__file__).resolve().parents[2] / "examples" / "cloud-build" / "cloudbuild.yaml"


def load() -> dict:
    return yaml.safe_load(CONFIG.read_text(encoding="utf-8"))


def step_ids(doc: dict) -> list[str]:
    return [s["id"] for s in doc["steps"]]


def test_key_comes_from_secret_manager_only():
    doc = load()
    secrets = doc["availableSecrets"]["secretManager"]
    assert [s["env"] for s in secrets] == ["SHIPGATE_TEAM_KEY"]
    assert re.fullmatch(r"projects/\$PROJECT_ID/secrets/shipgate-ci-key/versions/latest", secrets[0]["versionName"])
    gate = doc["steps"][step_ids(doc).index("ship-gate")]
    assert gate["secretEnv"] == ["SHIPGATE_TEAM_KEY"]
    for step in doc["steps"]:
        for e in step.get("env", []):
            assert not re.match(r"SHIPGATE_(CI_HMAC_SECRET|TEAM_KEY)=", e), "a key set as a plain env value"


def test_no_secret_literal_or_echo():
    text = CONFIG.read_text(encoding="utf-8")
    assert not re.search(r"[0-9a-fA-F]{32,}", text), "a key-like literal in the file"
    assert "set -x" not in text
    for line in text.splitlines():
        if "echo" in line or "printf" in line:
            assert "KEY" not in line and "SECRET" not in line, line


def test_gate_runs_before_deploy_and_its_failure_stops_the_build():
    doc = load()
    ids = step_ids(doc)
    assert ids.index("build") < ids.index("ship-gate") < ids.index("deploy")
    gate, deploy = doc["steps"][ids.index("ship-gate")], doc["steps"][ids.index("deploy")]
    # Steps run in order and a non-zero exit fails the build, unless a step opts out of that.
    for step in doc["steps"]:
        assert "allowFailure" not in step and "allowExitCodes" not in step
        assert "waitFor" not in step, "waitFor could start deploy without the gate"
    gate_script = gate["args"][-1]
    assert "set -euo pipefail" in gate_script and "release-with-ship-gate.sh" in gate_script
    assert "sha256sum -c dist/artefact.sha256" in deploy["args"][-1]
    assert doc["substitutions"]["_SHIPGATE_API_URL"] == "", "the gate URL is a substitution, not baked in"
    assert "SHIPGATE_API_URL=${_SHIPGATE_API_URL}" in gate["env"]
    assert "SHIPGATE_TEAM_ID=${_SHIPGATE_TEAM_ID}" in gate["env"]
