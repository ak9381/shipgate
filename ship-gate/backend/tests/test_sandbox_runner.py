"""The sandbox runner's parsers and sender, fed recorded tool outputs. No network, no npm, no Node.

Recordings live in ship-gate/sandbox/testdata/ (paths scrubbed). See ship-gate/sandbox/README.md.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

SANDBOX = Path(__file__).resolve().parents[2] / "sandbox"
DATA = SANDBOX / "testdata"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"sandbox_{name}", SANDBOX / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(SANDBOX))
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(SANDBOX))
    return module


P = _load("parsers")


def text(name: str) -> str:
    return (DATA / name).read_text(encoding="utf-8")


def test_npm_ls_finds_the_invalid_react_and_both_react_versions():
    tree = P.parse_npm_ls(text("npm-ls-peer-invalid.json"))
    assert tree["readable"]
    assert any(problem.startswith("invalid: react@18.3.1") for problem in tree["problems"])
    assert any(item.startswith("react@18.3.1") for item in tree["invalid"])
    assert tree["react_versions"]["react"] == ["18.3.1"]
    assert tree["react_versions"]["react-dom"] == ["19.3.1"]


def test_npm_ls_garbage_is_not_trusted():
    assert P.parse_npm_ls("not json")["readable"] is False


def test_eresolve_stderr_names_the_peer_conflict():
    parsed = P.parse_npm_stderr(text("npm-install-eresolve.stderr.txt"))
    assert "ERESOLVE" in parsed["codes"]
    joined = " ".join(parsed["peer_conflict"])
    assert "Found: react@18.3.1" in joined
    assert 'peer react@"^19.3.1" from react-dom@19.3.1' in joined


def test_ebadengine_and_deprecated_lines():
    stderr = (
        "npm warn EBADENGINE Unsupported engine {\n"
        "npm warn EBADENGINE   package: 'old-thing@1.0.0',\n"
        "npm warn EBADENGINE   required: { node: '<=14' },\n"
        "npm warn EBADENGINE   current: { node: 'v22.23.4', npm: '10.9.9' }\n"
        "npm warn EBADENGINE }\n"
        "npm warn deprecated request@2.88.2: request has been deprecated\n"
    )
    parsed = P.parse_npm_stderr(stderr)
    assert parsed["engines"][0]["package"] == "old-thing@1.0.0"
    assert "<=14" in parsed["engines"][0]["required"]
    assert parsed["deprecated"] == [{"package": "request@2.88.2", "note": "request has been deprecated"}]


def test_lockfile_deprecations_and_pairs():
    lock = json.loads(text("package-lock-peer.json"))
    deprecated = {row["package"] for row in P.deprecated_packages(lock)}
    assert "request@2.88.2" in deprecated
    pairs = P.all_pairs(lock)
    assert ("lodash", "4.17.20") in pairs
    assert ("react-dom", "19.3.1") in pairs


def test_lock_diff_names_added_changed_removed():
    before = {"packages": {"": {}, "node_modules/a": {"version": "1.0.0"}, "node_modules/b": {"version": "1.0.0"}}}
    after = {"packages": {"": {}, "node_modules/a": {"version": "1.1.0"}, "node_modules/c": {"version": "2.0.0", "hasInstallScript": True}}}
    diff = P.lock_diff(before, after)
    assert diff == {"added": ["c@2.0.0"], "removed": ["b@1.0.0"], "changed": ["a@1.0.0 -> 1.1.0"], "paths": ["node_modules/a", "node_modules/c"]}
    assert P.install_script_paths(after, diff["paths"]) == ["node_modules/c"]


def test_npm_audit_counts_and_rows():
    audit = P.parse_npm_audit(text("npm-audit-lodash.json"))
    assert audit["readable"]
    assert audit["counts"]["high"] >= 1
    assert any(row["package"] == "lodash" and row["url"].startswith("https://github.com/advisories/GHSA-") for row in audit["advisories"])


def test_npm_audit_error_is_unreadable():
    assert P.parse_npm_audit(json.dumps({"error": {"summary": "ENOLOCK"}}))["readable"] is False


def test_osv_batch_matches_pairs_and_flags_mal():
    pairs = [("lodash", "4.17.20"), ("bad-pkg", "1.0.0"), ("react", "19.3.1")]
    body = {"results": [{"vulns": [{"id": "GHSA-35jh-r3h4-6jhm"}]}, {"vulns": [{"id": "MAL-2025-0001"}]}, {}]}
    rows = P.parse_osv_batch(pairs, body)
    assert rows[0] == {"package": "lodash", "version": "4.17.20", "ids": ["GHSA-35jh-r3h4-6jhm"], "malicious": []}
    assert rows[1]["malicious"] == ["MAL-2025-0001"]
    assert len(rows) == 2


def test_osv_batch_short_reply_fails_closed():
    try:
        P.parse_osv_batch([("a", "1")], {"results": []})
    except ValueError:
        return
    raise AssertionError("short OSV reply was accepted")


def test_strace_connect_writes_execs_and_renames():
    trace = P.parse_strace(text("strace-probe.log"))
    hosts = {(row["addr"], row["port"]) for row in trace["connect"]}
    assert any(port == 53 for _addr, port in hosts)
    assert all(row["result"] != "0" for row in trace["connect"] if not row["addr"].startswith("unix:"))
    assert any(row["path"].endswith(".npmrc-sg-fixture-sh") for row in trace["write"])
    assert any(row["path"].endswith("/node") or row["path"].endswith("/sh") for row in trace["execve"])


def test_hook_log_from_the_probe_package():
    hook = P.parse_hook_log(text("hook-probe.jsonl") + "not json\n")
    assert {"NPM_TOKEN", "GITHUB_TOKEN"} <= set(hook["env"])
    hosts = {row["host"] for row in hook["net"]}
    assert {"collector.example.invalid", "cdn.example.invalid"} <= hosts
    assert all(row["blocked"] for row in hook["net"])
    assert any(row["path"].endswith(".npmrc-sg-fixture") and row["blocked"] for row in hook["fs"])
    assert any(row["cmd"] == "id -un" for row in hook["proc"])
    assert hook["unreadable"] == 1


def test_sandbox_log_keeps_only_our_processes():
    rows = P.parse_sandbox_log(text("sandbox-log.txt"))
    assert [row["proc"] for row in rows] == ["curl", "bash", "node"]
    assert rows[0]["op"] == "network-outbound"
    assert rows[1]["op"] == "file-write-create"


def test_install_summary_names_the_mechanism_for_each_row():
    hook = P.parse_hook_log(text("hook-probe.jsonl"))
    denials = P.parse_sandbox_log(text("sandbox-log.txt"))
    summary = P.install_summary(hook, None, denials, ["/tmp/shipgate-sandbox-x/app/node_modules"], ["/tmp/shipgate-sandbox-x/tmp"])
    by_host = {row["host"]: row["observed_by"] for row in summary["hosts"]}
    assert by_host["collector.example.invalid:443"] == ["Node hook"]
    assert any(key.startswith("DNS lookup by curl") and value == ["sandbox-exec"] for key, value in by_host.items())
    assert summary["secret_keys"] == ["NPM_TOKEN", "GITHUB_TOKEN"] or set(summary["secret_keys"]) == {"NPM_TOKEN", "GITHUB_TOKEN"}
    outside = {row["path"]: row for row in summary["files_outside"]}
    assert outside["/tmp/shipgate-sandbox-x/home/.npmrc-sg-fixture"]["observed_by"] == ["Node hook"]
    assert outside["/tmp/shipgate-sandbox-x/home/.npmrc-sg-fixture-sh"]["observed_by"] == ["sandbox-exec"]
    strace = P.parse_strace(text("strace-probe.log"))
    linux = P.install_summary({"net": [], "fs": [], "proc": [], "env": []}, strace, [], ["/work/app/node_modules"], ["/work/tmp"])
    assert all(row["observed_by"] == ["strace+unshare"] for row in linux["hosts"])


def test_secret_like_keys():
    for key in ("NPM_TOKEN", "GITHUB_TOKEN", "AWS_SECRET_ACCESS_KEY", "AWS_REGION", "MY_API_KEY", "DB_PASSWORD", "NODE_AUTH_TOKEN"):
        assert P.is_secret_key(key), key
    for key in ("PATH", "HOME", "npm_lifecycle_event", "FORCE_COLOR", "TOKENIZER_MODE"):
        assert not P.is_secret_key(key), key


def test_risky_pattern_scan_counts_with_file_and_line():
    files = {
        "src/a.js": "el.innerHTML = html\nif (a.innerHTML == b) {}\nconst x = eval(code)\n",
        "src/b.jsx": "<div dangerouslySetInnerHTML={{ __html: props.html }} />\n<div dangerouslySetInnerHTML={{ __html: 'ok' }} />\n",
        "src/c.js": "const f = new Function('return 1')\nlink.href = 'javascript:void(0)'\nretrieval(x)\n",
    }
    scan = P.scan_risky(files)
    assert scan["counts"] == {"dangerouslySetInnerHTML (non-literal)": 1, "eval or new Function": 2, "innerHTML assignment": 1, "javascript: URL": 1}
    assert scan["hits"]["innerHTML assignment"] == ["src/a.js:1"]
    assert scan["hits"]["dangerouslySetInnerHTML (non-literal)"] == ["src/b.jsx:1"]


def test_worst_status():
    assert P.worst(["pass", "warn"]) == "warn"
    assert P.worst(["pass", "nonsense"]) == "fail"
    assert P.worst([]) == "pass"


def test_sender_batches_retries_and_posts_the_report_last(tmp_path, monkeypatch):
    sender = _load("sender")
    events = tmp_path / "events.jsonl"
    rows = [{"run_id": "sbx_t", "seq": i, "type": "net", "stage": "install", "text": f"e{i}"} for i in range(1, 46)]
    rows.append({"run_id": "sbx_t", "seq": 46, "type": "run.end", "stage": "summary", "text": "done"})
    events.write_text("".join(json.dumps(row) + "\n" for row in rows))
    report = tmp_path / "sandbox_report.json"
    report.write_text(json.dumps({"schema": "shipgate.sandbox/v1", "run_id": "sbx_t"}))
    calls: list[tuple[str, int]] = []
    failures = {"n": 1}

    def fake_post(url, body, key, timeout=15):
        if url.endswith("sandbox-events") and failures["n"]:
            failures["n"] -= 1
            return 503, {}
        calls.append((url.rsplit("/", 1)[-1], len(body.get("events", [])) if "events" in body else -1))
        assert sender.sign(key, b"x").startswith("sha256=")
        return 200, {}

    monkeypatch.setattr(sender, "post", fake_post)
    monkeypatch.setattr(sender.time, "sleep", lambda s: None)
    code = sender.main(["--api", "http://127.0.0.1:1", "--gate-id", "g_1", "--events", str(events), "--report", str(report), "--max-seconds", "30"])
    assert code == 0
    assert [name for name, _n in calls][-1] == "sandbox-report"
    assert sum(n for name, n in calls if name == "sandbox-events") == 46
    assert all(n <= sender.BATCH for name, n in calls if name == "sandbox-events")


def test_sender_refuses_a_remote_gate_without_a_key(monkeypatch):
    sender = _load("sender")
    monkeypatch.delenv("SHIPGATE_CI_HMAC_SECRET", raising=False)
    assert sender.main(["--api", "https://gate.example.invalid", "--gate-id", "g", "--events", "x"]) == 1


def test_release_workflow_runs_the_sandbox_before_the_wait_without_secrets():
    import yaml

    root = Path(__file__).resolve().parents[3]
    doc = yaml.safe_load((root / ".github" / "workflows" / "ship-gate-release.yml").read_text(encoding="utf-8"))
    job = doc["jobs"]["release"]
    assert "SHIPGATE_CI_HMAC_SECRET" not in (job.get("env") or {}), "the secret must not be job-wide"
    steps = job["steps"]
    names = [step.get("uses") or step.get("run", "")[:60] for step in steps]
    sandbox_at = next(i for i, step in enumerate(steps) if step.get("uses") == "./ship-gate/sandbox")
    open_at = next(i for i, step in enumerate(steps) if "--open-only" in step.get("run", ""))
    wait_at = next(i for i, step in enumerate(steps) if "--wait-gate" in step.get("run", ""))
    assert open_at < sandbox_at < wait_at, names
    assert "--sandbox" in steps[open_at]["run"]
    assert not (steps[sandbox_at].get("env") or {})


def test_composite_action_keeps_the_key_out_of_the_sandbox_step():
    import re

    import yaml

    action = yaml.safe_load((SANDBOX / "action.yml").read_text(encoding="utf-8"))
    steps = action["runs"]["steps"]
    for step in steps:
        if "uses" in step:
            assert re.search(r"@[0-9a-f]{40}$", step["uses"]), step["uses"]
    sandbox = next(step for step in steps if "sandbox.py" in step.get("run", ""))
    assert "hmac-key" not in json.dumps(sandbox)
    assert "env -i" in sandbox["run"]
    sender = next(step for step in steps if "sender.py" in step.get("run", ""))
    assert "inputs.hmac-key" in json.dumps(sender)
    assert "--key-stdin" in sender["run"] and "env -u SG_KEY" in sender["run"]
