import json
import os
import stat
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
GUARD = os.path.join(ROOT, "packages", "install-guard", "bin", "npm.js")


def _osv_reply(vulns_by_name):
    """Fake OSV querybatch: one row per query, in order."""
    import httpx

    def post(url, json=None, **_kwargs):
        rows = [{"vulns": vulns_by_name.get(q["package"]["name"], [])} for q in json["queries"]]
        return httpx.Response(200, json={"results": rows}, request=httpx.Request("POST", url))

    return post


def _body(deps):
    return {
        "package_name": "left-pad",
        "version": "1.3.0",
        "published_at": "2020-01-01T00:00:00Z",
        "publisher": "demo",
        "scripts": {},
        "dependencies": deps,
        "description": "pads strings",
    }


@pytest.mark.skipif(sys.platform == "win32", reason="the fake npm is a POSIX shell script")
def test_shim_reports_the_requested_package_not_the_project(tmp_path):
    (tmp_path / "package.json").write_text(
        json.dumps({"name": "my-project", "version": "9.9.9", "scripts": {"postinstall": "echo project"}})
    )
    stub = tmp_path / "npm-stub"
    # npm 10 prints the add list as text before a JSON summary of counts.
    stub.write_text(
        "#!/bin/sh\n"
        "case \" $* \" in\n"
        "  *' --dry-run '*) printf '%s\\n' 'add lodahs 0.0.1' 'add left-pad 1.3.0' '{\"added\":2}'; exit 0 ;;\n"
        "esac\n"
        "exit 0\n"
    )
    stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append(json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0))))
            raw = json.dumps({"decision": "hold", "reasons": ["stub"]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *_args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        env = os.environ.copy()
        env["SHIPGATE_API_URL"] = f"http://127.0.0.1:{server.server_address[1]}"
        env["SHIPGATE_REAL_NPM"] = str(stub)
        proc = subprocess.run(
            ["node", GUARD, "install", "left-pad@^1.3.0"],
            cwd=tmp_path, env=env, capture_output=True, text=True, timeout=20,
        )
    finally:
        server.shutdown()
    assert proc.returncode != 0
    body = seen[0]
    assert body["package_name"] == "left-pad"
    assert body["version"] == "1.3.0"
    assert body["scripts"] == {}
    names = {dep["name"] for dep in body["dependencies"]}
    assert names == {"left-pad", "lodahs"}
    assert "my-project" not in json.dumps({k: v for k, v in body.items() if k != "command"})


def test_mal_dependency_blocks_and_is_named(client, monkeypatch):
    from shipgate.advisories import clear_cache

    clear_cache()
    monkeypatch.setenv("SHIPGATE_ADVISORY_MODE", "live")
    mal = {"id": "MAL-2025-25502", "aliases": ["GHSA-aaaa-bbbb-cccc"]}
    monkeypatch.setattr("shipgate.advisories.httpx.post", _osv_reply({"lodahs": [mal]}))
    result = client.post("/api/v1/install/check", json=_body([{"name": "lodahs", "version": "0.0.1"}])).json()
    clear_cache()
    assert result["decision"] == "block"
    hits = [item for item in result["findings"] if "MAL-2025-25502" in item["summary"]]
    assert len(hits) == 1
    assert hits[0]["severity"] == "block"
    assert "lodahs" in hits[0]["summary"] and "listed as malicious" in hits[0]["summary"]


def test_ghsa_alias_is_not_a_second_finding(monkeypatch):
    from shipgate import advisories

    advisories.clear_cache()
    monkeypatch.setenv("SHIPGATE_ADVISORY_MODE", "live")
    vulns = [
        {"id": "GHSA-35jh-r3h4-6jhm", "aliases": ["CVE-2021-23337"]},
        {"id": "CVE-2021-23337", "aliases": ["GHSA-35jh-r3h4-6jhm"]},
        {"id": "MAL-2025-0001", "aliases": ["GHSA-mal0-0000-0001"]},
    ]
    monkeypatch.setattr("shipgate.advisories.httpx.post", _osv_reply({"lodash": vulns}))
    found = advisories.package_advisories([{"name": "lodash", "version": "4.17.20"}])
    advisories.clear_cache()
    assert len(found) == 2
    ghsa = [item for item in found if "GHSA-35jh-r3h4-6jhm" in item.summary]
    assert len(ghsa) == 1 and ghsa[0].severity == "high" and "CVE-2021-23337" in ghsa[0].summary
    mal = [item for item in found if item.rule_id == "MAL-2025-0001"]
    assert len(mal) == 1 and "GHSA-mal0-0000-0001" in mal[0].summary
