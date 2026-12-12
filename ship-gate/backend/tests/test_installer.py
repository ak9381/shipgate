"""The one-line laptop installer: the gate serves install.sh, install.ps1, the files and a SHA-256 manifest of
exactly those bytes. The CLI's setup, guard and uninstall touch only ~/.shipgate and one PATH line each.
"""

import hashlib
import importlib.util
import json
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FILES = (
    "shipgate.py", "shipgate_connect.py", "guard/package.json", "guard/bin/npm.js", "guard/bin/npx.js",
    "guard/lib/guard.js", "templates/ship-gate-release.yml", "templates/CODEOWNERS",
)


def test_manifest_hashes_match_the_served_bytes(client):
    manifest = client.get("/install/manifest.json").json()
    assert set(FILES) <= set(manifest["files"])
    for name, digest in manifest["files"].items():
        got = client.get(f"/install/{name}")
        assert got.status_code == 200, name
        assert hashlib.sha256(got.content).hexdigest() == digest, name


def test_installers_name_this_gate_and_check_the_manifest(client):
    sh = client.get("/install.sh")
    ps1 = client.get("/install.ps1")
    assert sh.status_code == ps1.status_code == 200
    for text in (sh.text, ps1.text):
        assert "http://testserver" in text and "__SHIPGATE_API_URL__" not in text
        assert "manifest.json" in text
    assert "sudo" not in sh.text and "sha256" in sh.text.lower()
    assert "Get-FileHash" in ps1.text


def test_install_serves_only_listed_files(client):
    for path in ("/install/main.py", "/install/../shipgate/main.py", "/install/guard/../../cli/shipgate.py", "/install/nope"):
        assert client.get(path).status_code == 404, path


# ---------------------------------------------------------------- CLI: setup, guard, uninstall


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("SHELL", "/bin/zsh")
    monkeypatch.delenv("SHIPGATE_API_URL", raising=False)
    return tmp_path


@pytest.fixture()
def cli():
    return _load(ROOT / "cli" / "shipgate.py", "shipgate_cli_installer")


def _fake_install(home: Path) -> None:
    for rel in ("bin/shipgate.py", "guard/bin/npm.js", "guard/bin/npx.js", "guard/lib/guard.js", "guard/package.json"):
        (home / ".shipgate" / rel).parent.mkdir(parents=True, exist_ok=True)
        (home / ".shipgate" / rel).write_text("x\n")


@pytest.mark.skipif(os.name == "nt", reason="the shell profile is POSIX; Windows uses the user PATH")
@pytest.mark.parametrize("original", [b"", b"export A=1\n", b"export A=1", b"# no newline at the end\r\nx=1"])
def test_guard_on_then_off_restores_the_profile_byte_for_byte(cli, home, original, capsys):
    _fake_install(home)
    profile = home / ".zshrc"
    profile.write_bytes(original)
    assert cli.main(["guard", "on", "--yes"]) == 0
    text = profile.read_text()
    assert cli.GUARD_LINE in text.splitlines()
    assert cli.main(["guard", "on", "--yes"]) == 0  # idempotent: no second line
    assert profile.read_text().count(cli.GUARD_LINE) == 1
    assert cli.main(["guard", "off"]) == 0
    assert profile.read_bytes() == original


@pytest.mark.skipif(os.name == "nt", reason="the shell profile is POSIX")
def test_guard_on_without_a_terminal_only_prints_the_line(cli, home, capsys, monkeypatch):
    _fake_install(home)
    monkeypatch.setattr("sys.stdin", open(os.devnull))
    assert cli.main(["guard", "on"]) == 1
    assert not (home / ".zshrc").exists()
    assert cli.GUARD_LINE in capsys.readouterr().out


def test_guard_on_needs_the_installed_guard(cli, home, capsys):
    assert cli.main(["guard", "on", "--yes"]) == 1
    assert "installer" in capsys.readouterr().out


@pytest.mark.skipif(os.name == "nt", reason="POSIX status; Windows asks a new PowerShell (tested with fakes below)")
def test_guard_status_says_whether_npm_is_the_guard(cli, home, capsys, monkeypatch):
    _fake_install(home)
    shim = home / ".shipgate" / "guard" / "bin"
    monkeypatch.setattr(cli.shutil, "which", lambda name: str(shim / name))
    assert cli.main(["guard", "status"]) == 0
    assert "on" in capsys.readouterr().out.splitlines()[0]
    monkeypatch.setattr(cli.shutil, "which", lambda name: "/usr/local/bin/npm")
    assert cli.main(["guard", "status"]) == 0
    assert "off" in capsys.readouterr().out.splitlines()[0]


def test_setup_stores_the_url_and_never_a_key(cli, home, monkeypatch):
    _fake_install(home)
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", "s" * 40)
    assert cli.main(["setup", "--api-url", "https://gate.example.test/"]) == 0
    config = json.loads((home / ".shipgate" / "config.json").read_text())
    assert config == {"api_url": "https://gate.example.test"}
    assert "s" * 40 not in "".join(p.read_text(errors="ignore") for p in (home / ".shipgate").rglob("*") if p.is_file())
    # The CLI now finds the gate with no env and no flag.
    args = cli.build_parser().parse_args(["warm"])
    assert cli._api(args) == ("https://gate.example.test", "")
    launcher = home / ".shipgate" / "bin" / ("shipgate.cmd" if os.name == "nt" else "shipgate")
    assert launcher.is_file()


def test_setup_refuses_a_plain_http_gate(cli, home, capsys):
    assert cli.main(["setup", "--api-url", "http://gate.example.test"]) == 1
    assert not (home / ".shipgate" / "config.json").exists()


@pytest.mark.skipif(os.name == "nt", reason="the shell profile is POSIX")
def test_uninstall_removes_only_shipgate_and_its_lines(cli, home):
    _fake_install(home)
    (home / "keep.txt").write_text("mine\n")
    profile = home / ".zshrc"
    profile.write_bytes(b"export A=1\n")
    assert cli.main(["setup", "--api-url", "https://gate.example.test", "--path", "--yes"]) == 0
    assert cli.main(["guard", "on", "--yes"]) == 0
    assert cli.main(["uninstall", "--yes"]) == 0
    assert not (home / ".shipgate").exists()
    assert profile.read_bytes() == b"export A=1\n"
    assert sorted(p.name for p in home.iterdir()) == [".zshrc", "keep.txt"]


# ---------------------------------------------------------------- fix round 1: scheme, unsafe address, caching


def test_install_routes_are_never_cached(client):
    for path in ("/install.sh", "/install.ps1", "/install/manifest.json", "/install/shipgate.py"):
        assert client.get(path).headers.get("cache-control") == "no-cache", path


@pytest.mark.parametrize("bad", ['https://gate.example.test/"; id; "', "https://gate.example.test/$(id)", "https://gate.example.test/`id`"])
def test_an_unsafe_address_serves_a_script_that_only_stops(client, monkeypatch, bad):
    monkeypatch.setenv("SHIPGATE_PUBLIC_URL", bad)
    sh = client.get("/install.sh").text
    ps1 = client.get("/install.ps1").text
    for text in (sh, ps1):
        assert "manifest" not in text and bad not in text and "(id)" not in text and "`id`" not in text
    assert "curl" not in sh and "Invoke-WebRequest" not in ps1
    assert "exit 1" in sh and "throw" in ps1


@pytest.mark.skipif(os.name == "nt", reason="runs the POSIX installer")
@pytest.mark.parametrize("gate", ["http://gate.example.test", "ftp://gate.example.test", "http://127.0.0.1:8741/x", "http://127.0.0.1:87a1", "http://localhost.evil.test"])
def test_installer_refuses_a_gate_that_is_not_https_before_any_download(tmp_path, gate):
    import subprocess
    from shipgate import installer

    script = tmp_path / "install.sh"
    script.write_text(installer.script("install.sh", gate))
    out = subprocess.run(["sh", str(script)], env={"HOME": str(tmp_path), "PATH": os.environ["PATH"]},
                         capture_output=True, text=True, timeout=30)
    assert out.returncode == 1 and "not https" in out.stderr
    assert not (tmp_path / ".shipgate").exists()


def test_ps1_checks_the_scheme_before_any_download():
    from shipgate import installer

    text = installer.script("install.ps1", "http://gate.example.test")
    assert text.index("not https") < text.index("Invoke-RestMethod")


# ---------------------------------------------------------------- fix round 2: Windows guard through the PowerShell profile


@pytest.fixture()
def windows(cli, home, monkeypatch):
    """Windows behaviour on any OS: no registry, no real PowerShell. The fake new shell reads the profile line."""
    docs = home / "Documents"
    monkeypatch.setattr(cli, "IS_WINDOWS", True)
    monkeypatch.setattr(cli, "documents_dir", lambda: docs)
    user_path: list[str] = []

    def win_user_path(folder, add):
        if add is None or add == (folder in user_path):
            return folder in user_path if add is None else False
        user_path.append(folder) if add else user_path.remove(folder)
        return True

    monkeypatch.setattr(cli, "_win_user_path", win_user_path)
    monkeypatch.setattr(cli.shutil, "which", lambda name: f"C:/tools/{name}.exe")
    state = {"policy": "RemoteSigned", "first": "C:/Program Files/nodejs/npm.cmd"}
    guard_npm = str(home / ".shipgate" / "guard" / "bin" / "npm.cmd")

    def run_ps(exe, command, profile=True):
        if "ExecutionPolicy" in command:
            return state["policy"]
        prof = docs / ("PowerShell" if exe == "pwsh" else "WindowsPowerShell") / "profile.ps1"
        loaded = profile and prof.exists() and cli.PS_LINE in prof.read_text().splitlines() and exe not in state.get("skip", ())
        return guard_npm if loaded and state["first"] != "machine-wins" else "C:/Program Files/nodejs/npm.cmd"

    monkeypatch.setattr(cli, "_run_ps", run_ps)
    _fake_install(home)
    return {"docs": docs, "state": state, "user_path": user_path}


@pytest.mark.parametrize("original", [None, b"", b"Set-Alias ll Get-ChildItem\r\n", b"no newline"])
def test_windows_guard_on_adds_a_profile_line_and_off_restores_it(cli, windows, capsys, original):
    profiles = [windows["docs"] / "PowerShell" / "profile.ps1", windows["docs"] / "WindowsPowerShell" / "profile.ps1"]
    for prof in profiles:
        if original is not None:
            prof.parent.mkdir(parents=True, exist_ok=True)
            prof.write_bytes(original)
    assert cli.main(["guard", "on", "--yes"]) == 0
    out = capsys.readouterr().out
    assert out.count("guard on for PowerShell 7 and Windows PowerShell. cmd.exe still runs the real npm.") == 1
    assert all(cli.PS_LINE in p.read_text().splitlines() for p in profiles)
    assert windows["user_path"]  # cmd.exe still gets the user PATH entry
    assert cli.main(["guard", "status"]) == 0
    assert capsys.readouterr().out.startswith("guard on for PowerShell 7 and Windows PowerShell. cmd.exe still runs the real npm.")
    assert cli.main(["guard", "off"]) == 0
    for prof in profiles:
        # A profile guard on created is deleted again; one that was there comes back byte for byte.
        assert (prof.read_bytes() == original) if original is not None else not prof.exists()


def test_windows_guard_on_never_claims_on_when_a_new_shell_still_finds_the_real_npm(cli, windows, capsys):
    windows["state"]["first"] = "machine-wins"
    assert cli.main(["guard", "on", "--yes"]) == 1
    out = capsys.readouterr().out
    assert "now asks the gate" not in out and "guard on" not in out
    assert "C:/Program Files/nodejs comes first" in out
    assert cli.main(["guard", "status"]) == 0
    assert capsys.readouterr().out.startswith("guard off: npm is C:/Program Files/nodejs/npm.cmd")


def test_windows_restricted_policy_profile_is_left_alone(cli, windows, capsys):
    windows["state"]["policy"] = "Restricted"
    assert cli.main(["guard", "on", "--yes"]) == 1
    out = capsys.readouterr().out
    assert "Restricted" in out
    assert not (windows["docs"] / "WindowsPowerShell" / "profile.ps1").exists()


def test_windows_uninstall_removes_the_profile_lines(cli, windows):
    prof = windows["docs"] / "PowerShell" / "profile.ps1"
    prof.parent.mkdir(parents=True)
    prof.write_bytes(b"mine\n")
    assert cli.main(["guard", "on", "--yes"]) == 0
    assert cli.main(["uninstall", "--yes"]) == 0
    assert prof.read_bytes() == b"mine\n"


def test_windows_headline_names_the_shells_that_are_not_guarded(cli, windows, capsys, monkeypatch):
    windows["state"]["skip"] = {"powershell"}  # PowerShell 7 runs the guard; Windows PowerShell 5.1 still finds the real npm
    assert cli.main(["guard", "on", "--yes"]) == 0
    out = capsys.readouterr().out
    assert "guard on for PowerShell 7. Windows PowerShell and cmd.exe still run the real npm." in out
    assert "guard on for PowerShell 7 and" not in out
    assert cli.main(["guard", "status"]) == 0
    assert capsys.readouterr().out.startswith("guard on for PowerShell 7. Windows PowerShell and cmd.exe still run the real npm.")
