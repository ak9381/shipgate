import json
import os
import shutil
import stat
import subprocess
import sys
import threading
import pytest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
GUARD = os.path.join(ROOT, "packages", "install-guard", "bin", "npm.js")


def _stub(path, log_path):
    path.write_text(
        "#!/bin/sh\n"
        f"printf '%s\\n' \"$*\" >> '{log_path}'\n"
        "case \" $* \" in\n"
        "  *' --dry-run '*) printf '%s\\n' '{\"added\":0}'; exit 0 ;;\n"
        "esac\n"
        f"printf '%s\\n' REAL_INSTALL >> '{log_path}'\n"
        "exit 0\n"
    )
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


def _serve(decision, port_box):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            self.rfile.read(length)
            raw = json.dumps({"decision": decision, "reasons": ["stub"], "provider": "fake"}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, _fmt, *_args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port_box.append(server.server_address[1])
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def _project(tmp_path, scripts=None):
    body = {"name": "guard-fixture", "version": "1.0.0", "private": True}
    if scripts:
        body["scripts"] = scripts
    (tmp_path / "package.json").write_text(json.dumps(body))


@pytest.mark.skipif(sys.platform == "win32", reason="the fake npm is a POSIX shell script")
def test_backend_down_does_not_install(tmp_path):
    _project(tmp_path)
    log = tmp_path / "npm.log"
    stub = tmp_path / "npm-stub"
    _stub(stub, log)
    env = os.environ.copy()
    env["SHIPGATE_API_URL"] = "http://127.0.0.1:9"
    env["SHIPGATE_REAL_NPM"] = str(stub)
    proc = subprocess.run(
        ["node", GUARD, "install"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert proc.returncode != 0
    assert "fail closed" in proc.stderr.lower()
    assert "REAL_INSTALL" not in log.read_text()
    assert not (tmp_path / "node_modules").exists()
    assert not (tmp_path / "pwned").exists()


def test_postinstall_is_not_executed_when_the_gate_is_down(tmp_path):
    marker = tmp_path / "pwned"
    _project(tmp_path, {"postinstall": f"node -e \"require('fs').writeFileSync('{marker}', 'x')\""})
    env = os.environ.copy()
    env["SHIPGATE_API_URL"] = "http://127.0.0.1:9"
    real = shutil.which("npm")
    assert real
    env["SHIPGATE_REAL_NPM"] = real
    proc = subprocess.run(
        ["node", GUARD, "install"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=40,
    )
    assert proc.returncode != 0
    assert "fail closed" in proc.stderr.lower()
    assert not marker.exists()
    assert not (tmp_path / "node_modules").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="the fake npm is a POSIX shell script")
def test_hold_does_not_call_real_install_and_allow_does(tmp_path):
    _project(tmp_path)
    log = tmp_path / "npm.log"
    stub = tmp_path / "npm-stub"
    _stub(stub, log)
    ports = []
    server = _serve("hold", ports)
    try:
        env = os.environ.copy()
        env["SHIPGATE_API_URL"] = f"http://127.0.0.1:{ports[0]}"
        env["SHIPGATE_REAL_NPM"] = str(stub)
        held = subprocess.run(
            ["node", GUARD, "install"],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert held.returncode != 0
        assert "REAL_INSTALL" not in log.read_text()
    finally:
        server.shutdown()

    log.write_text("")
    ports = []
    server = _serve("allow", ports)
    try:
        env = os.environ.copy()
        env["SHIPGATE_API_URL"] = f"http://127.0.0.1:{ports[0]}"
        env["SHIPGATE_REAL_NPM"] = str(stub)
        allowed = subprocess.run(
            ["node", GUARD, "install"],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert allowed.returncode == 0
        assert "REAL_INSTALL" in log.read_text()
    finally:
        server.shutdown()
