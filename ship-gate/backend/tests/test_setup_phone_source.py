import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "shipgate" / "static"
JS = (STATIC / "phone.js").read_text(encoding="utf-8")


def _function_body(name: str) -> str:
    start = JS.index(f"function {name}(")
    nxt = re.search(r"\n(?:async )?function \w+\(|\n/\* ----------", JS[start + 10:])
    return JS[start : start + 10 + (nxt.start() if nxt else len(JS))]


def test_send_hello_uses_bare_fetch_not_api():
    body = _function_body("sendHello")
    assert "/api/v1/setup/phone-hello" in body
    assert "x-shipgate-device" in body
    assert "fetch(" in body
    assert "api(" not in body.replace("fetch(", "")


def test_hello_runs_after_pair_and_on_load():
    # Review 6 Dec 2026, M9: count the calls where they matter, not the declaration.
    pair_at = JS.index("localStorage.setItem(DEVICE_KEY, deviceToken)")
    assert "sendHello()" in JS[pair_at : JS.index("\n}\n", pair_at)]
    load_at = JS.index("if (deviceToken) {\n  renderConnection();")
    assert "sendHello()" in JS[load_at : JS.index("\n}\n", load_at)]


def test_connection_buttons_and_labels():
    assert "Test connection" in JS
    assert "Forget this phone" in JS
    assert "Connected as @" in JS


def test_forget_removes_the_pair_storage_key():
    body = _function_body("forgetPhone")
    assert "localStorage.removeItem(DEVICE_KEY)" in body
    assert 'deviceToken = ""' in body
    assert "showPairing(" in body
    assert "localStorage.setItem(DEVICE_KEY" in JS


def test_connection_row_is_inside_app_and_forget_confirms():
    body = _function_body("renderConnection")
    assert 'getElementById("app")' in body
    assert "Tap again to forget" in body
    assert "confirm(" not in body
    css = (STATIC / "phone.css").read_text(encoding="utf-8")
    assert "position: fixed" not in css[css.index(".connbox {") :]
