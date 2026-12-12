"""The Cloud Build example: key from Secret Manager only, gate before deploy, a failed gate stops the build."""

import importlib.util
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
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
    assert re.fullmatch(r"projects/\$PROJECT_ID/secrets/shipgate-ci-hmac/versions/latest", secrets[0]["versionName"])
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


FULL = CONFIG.parent / "chai-shop-release.yaml"
TRUSTED = {"gate-open", "sandbox", "gate-wait", "deploy-canary", "follow"}  # only Ship Gate's own code
BRANCH_CODE = {"plan-and-pack", "install-test-build"}  # the released branch's code


def full() -> dict:
    return yaml.safe_load(FULL.read_text(encoding="utf-8"))


def test_full_release_mirrors_every_stage_in_order():
    ids = step_ids(full())
    assert ids == ["checkout", "runner-image", "plan-and-pack", "gate-open", "sandbox", "gate-wait",
                   "install-test-build", "repack-and-check", "image", "deploy-canary", "follow"]


def test_full_release_key_only_in_ship_gate_steps():
    doc = full()
    secrets = doc["availableSecrets"]["secretManager"]
    assert [s["env"] for s in secrets] == ["SHIPGATE_CI_HMAC_SECRET"]
    assert secrets[0]["versionName"] == "projects/$PROJECT_ID/secrets/shipgate-ci-hmac/versions/latest"
    for step in doc["steps"]:
        has_key = step.get("secretEnv") == ["SHIPGATE_CI_HMAC_SECRET"]
        assert has_key == (step["id"] in TRUSTED), step["id"]
        for e in step.get("env", []):
            assert not e.startswith("SHIPGATE_CI_HMAC_SECRET="), step["id"]
    text = FULL.read_text(encoding="utf-8")
    assert not re.search(r"[0-9a-fA-F]{32,}", text) and "set -x" not in text


def test_full_release_branch_code_is_isolated():
    doc = full()
    for step in doc["steps"]:
        if step["id"] in BRANCH_CODE:
            script = step["args"][-1]
            assert "docker run" in script and "--network" not in script, step["id"]
            assert "-v /workspace:" not in script and "/workspace/shipgate" not in script, step["id"]
            assert "/workspace/sg" not in script.split("docker run", 1)[1], step["id"]


def test_full_release_fails_closed_and_waits_long_enough():
    doc = full()
    by_id = {s["id"]: s for s in doc["steps"]}
    for step in doc["steps"]:
        assert "allowFailure" not in step and "allowExitCodes" not in step and "waitFor" not in step
    wait = by_id["gate-wait"]["args"][-1]
    assert "set -euo pipefail" in wait and "--wait-gate" in wait and "test -s /workspace/sg/bound" in wait
    assert "test -s /workspace/sg/bound" in by_id["install-test-build"]["args"][-1]
    repack = by_id["repack-and-check"]["args"][-1]
    assert "pack-artefact.main.js" in repack and "fail closed" in repack
    assert "cloud-run-canary.sh deploy" in by_id["deploy-canary"]["args"][-1]
    assert "cloud-run-canary.sh follow" in by_id["follow"]["args"][-1]
    assert int(doc["timeout"].rstrip("s")) >= 3600
    assert int(by_id["gate-wait"]["timeout"].rstrip("s")) > int(doc["substitutions"]["_WAIT_SECONDS"])


def test_canary_script_keeps_the_fail_safe():
    script = (CONFIG.parent / "cloud-run-canary.sh").read_text(encoding="utf-8")
    for s in ("--no-traffic", '"${NEW}=10,${PREV}=90"', "fleet/report", "rollout/health", "/rollout",
              "back_to_previous", "roll_back) want=0", 'unset SHIPGATE_CI_HMAC_SECRET'):
        assert s in script, s


def test_no_substitution_inside_a_script_body():
    # A substitution pasted into bash is code. Values go in through env: and are read as "$$NAME".
    for doc in (load(), full()):
        for step in doc["steps"]:
            for arg in step.get("args", []):
                assert "${_" not in arg, (step["id"], arg[:80])


def test_full_release_needs_a_pinned_shipgate_ref():
    doc = full()
    assert doc["substitutions"]["_SHIPGATE_REF"] == ""
    checkout = doc["steps"][0]
    assert "SHIPGATE_REF=${_SHIPGATE_REF}" in checkout["env"]
    assert 'if [ -z "$$SHIPGATE_REF" ]' in checkout["args"][-1]
    assert "git clone -q --no-hardlinks /workspace/app /workspace/deploy" in checkout["args"][-1]
    readme = (CONFIG.parent / "README.md").read_text(encoding="utf-8")
    assert "_SHIPGATE_REF=<shipgate commit sha>" in readme


def test_sandbox_container_relaxes_only_what_it_needs():
    sandbox = {s["id"]: s for s in full()["steps"]}["sandbox"]["args"][-1]
    assert "--security-opt seccomp=unconfined --security-opt apparmor=unconfined" in sandbox


def test_follow_rolls_back_before_the_step_timeout():
    script = (CONFIG.parent / "cloud-run-canary.sh").read_text(encoding="utf-8")
    cap = int(re.search(r'\[ "\$minutes" -gt (\d+) \] && minutes=(\d+)', script).group(1))
    follow = {s["id"]: s for s in full()["steps"]}["follow"]
    assert int(follow["timeout"].rstrip("s")) - cap * 60 >= 600, "keep 10 minutes for the rollback"
    # A rollback that fails must fail the build, on every path.
    for line in script.splitlines():
        if line.strip().startswith("back_to_previous ") or "; back_to_previous " in line or "then back_to_previous " in line:
            assert "exit 1" in line or "|| exit 1" in line, line


def test_canary_calls_cloud_run_with_an_identity_token_and_a_fresh_revision():
    script = (CONFIG.parent / "cloud-run-canary.sh").read_text(encoding="utf-8")
    assert "gcloud auth print-identity-token" in script
    assert '"${AUTH[@]}"' in script
    assert "--revision-suffix" in script
    assert "BUILD_ID=$BUILD_ID" in {s["id"]: s for s in full()["steps"]}["deploy-canary"]["env"]


CANARY = CONFIG.parent / "cloud-run-canary.sh"


def test_canary_steps_have_python3_for_signing():
    # Build 47b50f44: cloud-sdk:slim had no python3, so every report went unsigned (401) and no health reached the gate.
    by_id = {s["id"]: s for s in full()["steps"]}
    for sid in ("deploy-canary", "follow"):
        script = by_id[sid]["args"][-1]
        assert "python3" in by_id[sid]["name"] or "install -y -qq jq python3" in script, sid
    text = CANARY.read_text(encoding="utf-8")
    assert re.search(r"for tool in [^;]*python3", text), "the script checks for python3 up front"
    assert 'fail closed: missing${MISSING}; nothing deployed' in text


def test_canary_reports_are_signed_like_the_ci_gate():
    text = CANARY.read_text(encoding="utf-8")
    assert '-H "x-shipgate-signature: ${sig}"' in text and '-H "x-shipgate-team: ${SG_TEAM}"' in text
    assert 'SG_KEY="$SG_KEY" python3 -c' in text, "the key reaches python3 through its env, not argv"
    assert 'resp="$(sg_post fleet/report "$body")"' in text and 'resp="$(sg_post rollout/health "$body")"' in text
    # What echo or printf prints, up to the next ; or | (not the env of a command it pipes into).
    for printed in re.findall(r"\b(?:echo|printf)\b[^;|]*", text):
        assert "SG_KEY" not in printed and "HMAC_SECRET" not in printed, printed
    assert "set -x" not in text


def test_canary_health_failure_rolls_back_loudly():
    text = CANARY.read_text(encoding="utf-8")
    assert 'report_health || { back_to_previous "canary health could not be reported 3 rounds in a row"' in text
    assert 'back_to_previous "no health probe, so an error spike could not page the phone"; exit 1' in text
    # A refused report or a dead baseline is a counted failure, never a silent "return 0".
    body = text.split("report_health() {", 1)[1].split("\n}\n", 1)[0]
    assert "return 0" not in body.split("\n", 2)[2]
    assert body.count("health_failed ") == 2
    assert "2??) ok=$((ok + 1)) ;; *) bad=$((bad + 1))" in text, "any non-2xx probe answer is an error"


@pytest.mark.skipif(os.name == "nt" or not shutil.which("bash") or not shutil.which("python3"), reason="needs bash and python3")
def test_canary_signature_matches_ci_release_gate(tmp_path):
    assert subprocess.run(["bash", "-n", str(CANARY)]).returncode == 0
    spec = importlib.util.spec_from_file_location("ci_release_gate_canary", CONFIG.parents[2] / "scripts" / "ci_release_gate.py")
    gate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gate)

    body = '{"error_rate":0.5,"baseline_error_rate":0}'
    seen = tmp_path / "headers"
    harness = (
        'eval "$(sed -n \'/^sg_post()/,/^}/p\' "$1")"\n'
        'SG_KEY="$KEY_IN"; unset KEY_IN; SG_URL=http://127.0.0.1:9; GATE=g; SG_TEAM=t1; SEEN="$2"\n'
        'curl() { for a in "$@"; do case $a in x-shipgate-*) echo "$a" >> "$SEEN";; esac; done; printf \'{}\\n200\'; }\n'
        'sg_post rollout/health "$3"\n'
    )
    out = subprocess.run(["bash", "-c", harness, "_", str(CANARY), str(seen), body],
                         env={**os.environ, "KEY_IN": " k3y\n"}, capture_output=True, text=True)
    assert out.stdout.endswith("200") and "k3y" not in out.stdout + out.stderr
    assert seen.read_text().splitlines() == ["x-shipgate-signature: " + gate.sign(" k3y\n", body.encode()), "x-shipgate-team: t1"]
