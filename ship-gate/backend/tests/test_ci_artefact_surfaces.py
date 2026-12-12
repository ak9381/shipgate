"""Page scripts (e15) and workflows (e3) read from inside a CI tarball artefact.

The gate action sends a tarball, not a files map. The gate reads every page file (.html, .htm, .tsx,
.jsx) and every .github/workflows/*.yml inside it. Without a baseline, any risky pattern present is a
finding. A `changes` entry of kind page or workflow carries the last good copy from the base branch;
then only what the change adds counts. Unreadable files hold. File text is data, never run.
"""

from __future__ import annotations

import base64
import gzip
import io
import json
import tarfile

from shipgate import change_checks

PAGE = """<!doctype html>
<html><body>
  <main>menu</main>
  <script src="app.js"></script>
</body></html>
"""
WIDGET = PAGE.replace(
    '<script src="app.js"></script>',
    '<script src="app.js"></script>\n  <script src="https://cdn.chat-widget.example/widget.js" async></script>',
)
WIDGET_SRI = PAGE.replace(
    '<script src="app.js"></script>',
    '<script src="app.js"></script>\n  <script src="https://cdn.chat-widget.example/widget@2.4.1/widget.js" '
    'integrity="sha384-oqVuAfXRKap7fdgcCY5uykM6+R9GqQ8K/uxy9rx7HNQlGYl1kPzQho1wx4JwY8wC" crossorigin="anonymous"></script>',
)

RISKY_WORKFLOW = """# pull_request_target named in a comment too
name: Preview build
on:
  pull_request_target:
    types: [opened, synchronize]
permissions: write-all
jobs:
  preview:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          ref: ${{ github.event.pull_request.head.sha }}
      - uses: actions/setup-node@v4
      - run: npm ci && npm run build
"""
CLEAN_WORKFLOW = """name: Test
on:
  push:
    branches: [main]
permissions:
  contents: read
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683 # v4.2.2
      - uses: actions/setup-node@49933ea5288caeca8642d1e84afbd3f7d6820020 # v4.4.0
      - run: npm ci && npm test
"""
# A release workflow that already reads a secret and calls the network on the base branch.
RELEASE_WORKFLOW = CLEAN_WORKFLOW + """      - run: curl -s -H "x: ${{ secrets.TEAM_KEY }}" https://gate.example/api
"""


def _tar(files: dict[str, str]) -> bytes:
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        for name, text in sorted(files.items()):
            data = text.encode("utf-8")
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return gzip.compress(raw.getvalue(), mtime=0)


def _shop(extra: dict[str, str]) -> bytes:
    files = {
        "package/package.json": json.dumps({"name": "chai-shop", "version": "1.0.0"}),
        "package/src/server.js": "module.exports = 1;\n",
    }
    files.update(extra)
    return _tar(files)


def _open(client, blob: bytes, changes=None):
    body = {"repo": "chai-shop", "commit_sha": "c1", "artefact_b64": base64.b64encode(blob).decode()}
    if changes is not None:
        body["changes"] = changes
    return client.post("/api/v1/ci/webhook", content=json.dumps(body).encode(), headers={"content-type": "application/json"})


def _checks(gate: dict, number: str) -> list[dict]:
    return [item for item in gate.get("checks") or [] if item["id"] == number]


def _found(gate: dict, rule: str) -> list[dict]:
    return [item for item in gate["findings"] if item["rule_id"] == rule]


# ---------------------------------------------------------------- e15 page scripts


def test_third_party_script_without_integrity_holds_with_a_plain_sentence(client):
    response = _open(client, _shop({"package/public/index.html": WIDGET}))
    assert response.status_code == 200, response.text
    gate = response.json()
    check = _checks(gate, "e15")[0]
    assert check["decision"] == "hold"
    assert check["file"] == "public/index.html" or check["file"].endswith("public/index.html")
    assert check["reason"] == "It adds a script from a third-party host that is not pinned: cdn.chat-widget.example."
    assert _found(gate, "preinstall-e15")
    assert gate["status"] in {"awaiting", "held"}
    assert gate["change_kind"] == "web-script"
    assert gate["tier"]["reason"] == check["reason"]


def test_third_party_script_with_integrity_and_pinned_version_passes(client):
    gate = _open(client, _shop({"package/public/index.html": WIDGET_SRI})).json()
    assert not _found(gate, "preinstall-e15")
    assert all(item["decision"] == "allow" for item in _checks(gate, "e15"))


def test_own_relative_scripts_are_not_findings(client):
    gate = _open(client, _shop({"package/public/index.html": PAGE, "package/src/App.tsx": "export const A = () => <main/>;\n"})).json()
    assert not _found(gate, "preinstall-e15")


def test_jsx_page_is_read_too(client):
    jsx = 'export const W = () => <script src="https://cdn.chat-widget.example/widget.js"></script>;\n'
    gate = _open(client, _shop({"package/src/Widget.jsx": jsx})).json()
    assert _found(gate, "preinstall-e15")


def test_page_baseline_counts_only_scripts_the_change_adds(client):
    # The base branch already loads the widget; this release only touches the menu text.
    blob = _shop({"package/public/index.html": WIDGET.replace("menu", "new menu")})
    change = [{"path": "public/index.html", "kind": "page", "new": WIDGET.replace("menu", "new menu"), "last_good": WIDGET}]
    gate = _open(client, blob, change).json()
    assert not _found(gate, "preinstall-e15")
    # Against a clean base, the same page holds.
    change[0]["last_good"] = PAGE
    gate = _open(client, blob, change).json()
    assert _found(gate, "preinstall-e15")


def test_page_sent_must_match_the_copy_inside_the_artefact(client):
    blob = _shop({"package/public/index.html": WIDGET})
    gate = _open(client, blob, [{"path": "public/index.html", "kind": "page", "new": PAGE, "last_good": PAGE}]).json()
    assert gate["status"] == "blocked"
    assert any(item["decision"] == "block" for item in _checks(gate, "e15"))


def test_unreadable_page_holds():
    def reader(path):
        return None, f"{path} is over the cap"

    result = change_checks.artefact_surface_checks(["package/public/index.html"], {}, reader, [])
    assert result["checks"][0]["decision"] == "hold"
    assert result["findings"]


# ---------------------------------------------------------------- e3 workflows


def test_risky_workflow_blocks_with_a_plain_sentence(client):
    gate = _open(client, _shop({"package/.github/workflows/preview.yml": RISKY_WORKFLOW})).json()
    check = _checks(gate, "e3")[0]
    assert check["decision"] == "block"
    assert check["reason"].startswith("It changes workflow preview.yml to run on pull_request_target")
    assert "actions not pinned to a commit" in check["reason"]
    assert "write-all" in check["reason"]
    assert gate["status"] == "blocked"
    assert gate["change_kind"] == "workflow"


def test_clean_workflow_pinned_by_sha_passes(client):
    gate = _open(client, _shop({"package/.github/workflows/test.yml": CLEAN_WORKFLOW})).json()
    assert not _found(gate, "preinstall-e3")
    assert all(item["decision"] == "allow" for item in _checks(gate, "e3"))


def test_unchanged_release_workflow_is_not_a_finding_with_a_baseline(client):
    blob = _shop({"package/.github/workflows/release.yml": RELEASE_WORKFLOW})
    # No baseline: a workflow that reads secrets and calls the network is a finding (fail closed).
    gate = _open(client, blob).json()
    assert _found(gate, "preinstall-e3")
    # With the base branch copy, nothing new is added.
    change = [{"path": ".github/workflows/release.yml", "kind": "workflow", "new": RELEASE_WORKFLOW, "last_good": RELEASE_WORKFLOW}]
    gate = _open(client, blob, change).json()
    assert not _found(gate, "preinstall-e3")


def test_new_workflow_file_holds_when_the_base_has_none(client):
    blob = _shop({"package/.github/workflows/test.yml": CLEAN_WORKFLOW})
    change = [{"path": ".github/workflows/test.yml", "kind": "workflow", "new": CLEAN_WORKFLOW, "last_good": None}]
    gate = _open(client, blob, change).json()
    check = _checks(gate, "e3")[0]
    assert check["decision"] == "hold"
    assert check["reason"] == "It adds a new workflow file, test.yml."


def test_workflow_at_the_artefact_root_is_read(client):
    gate = _open(client, _tar({"package.json": json.dumps({"name": "x"}), ".github/workflows/preview.yml": RISKY_WORKFLOW})).json()
    assert _found(gate, "preinstall-e3")


def test_page_and_workflow_kinds_are_accepted_and_capped(client):
    blob = _shop({})
    many = [{"path": f"public/p{i}.html", "kind": "page", "new": PAGE} for i in range(change_checks.MAX_SURFACE_CHANGES + 1)]
    response = _open(client, blob, many)
    assert response.status_code == 400
    assert response.json()["detail"].startswith("fail closed")


# ---------------------------------------------------------------- the CI script sends base-branch copies


def test_ci_script_sends_base_copies_of_pages_and_workflows(tmp_path):
    import importlib.util
    import subprocess
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location("ci_release_gate_surfaces", root / "scripts" / "ci_release_gate.py")
    ci = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ci)

    def git(*args):
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)

    repo = tmp_path / "repo"
    (repo / "public").mkdir(parents=True)
    (repo / ".github" / "workflows").mkdir(parents=True)
    (repo / "public" / "index.html").write_text(PAGE, newline="")
    (repo / ".github" / "workflows" / "release.yml").write_text(RELEASE_WORKFLOW, newline="")
    git("init", "-q")
    git("add", ".")
    git("-c", "user.email=t@example.test", "-c", "user.name=t", "commit", "-q", "-m", "base")
    base = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    (repo / "public" / "index.html").write_text(WIDGET, newline="")
    (repo / ".github" / "workflows" / "preview.yml").write_text(RISKY_WORKFLOW, newline="")
    blob = _shop(
        {
            "package/public/index.html": WIDGET,
            "package/.github/workflows/release.yml": RELEASE_WORKFLOW,
            "package/.github/workflows/preview.yml": RISKY_WORKFLOW,
        }
    )
    sent = {item["path"]: item for item in ci.surface_baselines(blob, base, str(repo))}
    assert sent["public/index.html"]["kind"] == "page" and sent["public/index.html"]["last_good"] == PAGE
    assert sent[".github/workflows/release.yml"]["last_good"] == RELEASE_WORKFLOW
    assert sent[".github/workflows/preview.yml"]["kind"] == "workflow"
    assert sent[".github/workflows/preview.yml"]["last_good"] is None
    assert sent["public/index.html"]["new"] == WIDGET
    # No base ref: nothing is sent, and the gate counts every risky pattern.
    assert ci.surface_baselines(blob, "", str(repo)) == []
    assert len(sent) <= change_checks.MAX_SURFACE_CHANGES
    assert change_checks.validate_changes(list(sent.values()))
