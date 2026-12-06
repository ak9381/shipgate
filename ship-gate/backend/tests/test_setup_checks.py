"""Setup checks: phone hello, repo workflow read, CI ping. No real network anywhere."""

import hashlib
import hmac
import json

import pytest

from shipgate import device_auth, setup_checks
from shipgate.store import Gate, store

USES = "      - uses: ak9381/shipgate/ship-gate/gate-action@v1\n"


@pytest.fixture(autouse=True)
def _clean():
    setup_checks.reset()
    yield
    setup_checks.reset()


def _fake(listing_status=200, files=None, calls=None):
    files = files if files is not None else {"ci.yml": "jobs:\n  a:\n    steps:\n" + USES}
    calls = calls if calls is not None else []

    def fetch(url):
        calls.append(url)
        if "api.github.com" in url:
            if listing_status != 200:
                return listing_status, ""
            return 200, json.dumps([{"name": n, "type": "file", "path": f".github/workflows/{n}"} for n in files])
        name = url.rsplit("/", 1)[-1]
        return 200, files.get(name, "")

    return fetch, calls


def _gate(kind, repo, ci):
    return Gate(
        id="g_" + kind + repo, kind=kind, repo=repo, ref="", status="held", announced_sha256="", artefact=b"",
        findings=[], evidence_text="", evidence_nonce="", verdict_text="", provider="fake", provider_label="fake",
        live_gemini=False, fail_closed=True, decision="", ci=ci, created_at="2026-12-05T10:00:00+00:00",
    )


@pytest.mark.parametrize("bad", ["../x", "a b/c", "https://github.com/a/b", "", "a/b\n", "-a/b"])
def test_repo_name_rejected(bad, monkeypatch):
    monkeypatch.setenv("SHIPGATE_SETUP_GITHUB", "1")
    fetch, calls = _fake()
    assert setup_checks.repo_status(bad, fetch)["state"] == "invalid"
    assert calls == []


def test_default_never_dials(monkeypatch):
    monkeypatch.delenv("SHIPGATE_SETUP_GITHUB", raising=False)
    fetch, calls = _fake()
    out = setup_checks.repo_status("ak9381/chai-shop", fetch)
    assert out["state"] == "off" and "off on this server" in out["label"]
    assert calls == []
    # and the default fetcher itself is never built when the flag is off
    assert setup_checks.repo_status("ak9381/chai-shop")["state"] == "off"


def test_repo_green_when_workflow_uses_gate(monkeypatch):
    monkeypatch.setenv("SHIPGATE_SETUP_GITHUB", "1")
    fetch, calls = _fake()
    assert setup_checks.repo_status("ak9381/chai-shop", fetch)["state"] == "ok"
    assert any("raw.githubusercontent.com/ak9381/chai-shop/HEAD/.github/workflows/ci.yml" in c for c in calls)


def test_commented_uses_not_counted(monkeypatch):
    monkeypatch.setenv("SHIPGATE_SETUP_GITHUB", "1")
    fetch, _ = _fake(files={"ci.yml": "steps:\n#   uses: ak9381/shipgate/ship-gate/gate-action@x\n"})
    assert setup_checks.repo_status("ak9381/chai-shop", fetch)["state"] == "missing"


def test_non_yaml_and_oversize_ignored(monkeypatch):
    monkeypatch.setenv("SHIPGATE_SETUP_GITHUB", "1")
    fetch, _ = _fake(files={"notes.txt": USES, "big.yml": "#" * (300 * 1024) + "\n" + USES})
    assert setup_checks.repo_status("ak9381/chai-shop", fetch)["state"] == "missing"


def test_github_rate_limited_is_amber(monkeypatch):
    monkeypatch.setenv("SHIPGATE_SETUP_GITHUB", "1")
    fetch, calls = _fake(listing_status=403)
    assert setup_checks.repo_status("ak9381/chai-shop", fetch, now=1000.0)["state"] == "unknown"
    n = len(calls)
    assert setup_checks.repo_status("ak9381/chai-shop", fetch, now=1030.0)["state"] == "unknown"
    assert len(calls) == n
    setup_checks.repo_status("ak9381/chai-shop", fetch, now=1100.0)
    assert len(calls) > n


def test_fetch_error_is_amber(monkeypatch):
    monkeypatch.setenv("SHIPGATE_SETUP_GITHUB", "1")

    def boom(url):
        raise TimeoutError("slow")

    assert setup_checks.repo_status("ak9381/chai-shop", boom)["state"] == "unknown"


def test_404_listing_is_missing_or_private(monkeypatch):
    monkeypatch.setenv("SHIPGATE_SETUP_GITHUB", "1")
    fetch, _ = _fake(listing_status=404)
    out = setup_checks.repo_status("ak9381/nope", fetch)
    assert out["state"] == "missing" and "publicly" in out["label"]


def test_pass_is_cached_for_an_hour(monkeypatch):
    monkeypatch.setenv("SHIPGATE_SETUP_GITHUB", "1")
    fetch, calls = _fake()
    setup_checks.repo_status("ak9381/chai-shop", fetch, now=1000.0)
    n = len(calls)
    setup_checks.repo_status("AK9381/chai-shop", fetch, now=1000.0 + 3000)
    assert len(calls) == n


def test_global_hourly_cap_is_amber(monkeypatch):
    monkeypatch.setenv("SHIPGATE_SETUP_GITHUB", "1")
    fetch, calls = _fake(files={})
    for i in range(60):
        setup_checks.repo_status(f"o/r{i}", fetch, now=5000.0)
    assert len(calls) <= setup_checks.GITHUB_PER_HOUR
    assert setup_checks.repo_status("o/other", fetch, now=5000.0)["state"] == "unknown"


def test_talk_gate_does_not_count(client):
    store.add_gate(_gate("talk", "chai-shop", {"run_url": "https://github.com/ak9381/chai-shop/actions/runs/1"}))
    assert setup_checks.ci_status("ak9381/chai-shop")["state"] != "ok"
    assert setup_checks.ci_status("ak9381/chai-shop")["last_signed"] is None


def test_ci_gate_with_run_url_counts(client):
    store.add_gate(_gate("ci", "chai-shop", {"run_url": "https://github.com/ak9381/chai-shop/actions/runs/1"}))
    out = setup_checks.ci_status("AK9381/Chai-Shop")
    assert out["state"] == "ok" and out["last_signed"]


def test_other_owner_same_name_not_counted(client):
    store.add_gate(_gate("ci", "chai-shop", {"run_url": "https://github.com/ak9381/chai-shop/actions/runs/1"}))
    assert setup_checks.ci_status("x/chai-shop")["state"] != "ok"
    assert setup_checks.ci_status("ak9381/chai-shop2")["state"] != "ok"


def test_ci_ping_recorded_turns_green():
    assert setup_checks.ci_status("a/b")["state"] != "ok"
    setup_checks.record_ci_ping("a/b", now=1_800_000_000.0)
    out = setup_checks.ci_status("a/b")
    assert out["state"] == "ok" and out["last_signed"].startswith("2027-")


# Phone hello

KEY = "k" * 32


def _env(monkeypatch):
    monkeypatch.setenv("SHIPGATE_DEVICE_AUTH", "1")
    monkeypatch.setenv("SHIPGATE_DEVICE_KEY", KEY)


def test_hello_pairing_off(client, monkeypatch):
    monkeypatch.delenv("SHIPGATE_DEVICE_AUTH", raising=False)
    r = client.post("/api/v1/setup/phone-hello")
    assert r.status_code == 200 and r.json()["ok"] is False and r.json()["reason"] == "pairing is off"


def test_hello_bad_token_is_200_not_ok(client, monkeypatch):
    _env(monkeypatch)
    r = client.post("/api/v1/setup/phone-hello", headers={"x-shipgate-device": "junk"})
    assert r.status_code == 200 and r.json()["ok"] is False
    assert setup_checks.phone_status("ak9381")["state"] != "ok"


def test_hello_valid_token_turns_green(client, monkeypatch):
    _env(monkeypatch)
    token = device_auth.mint("ak9381")
    r = client.post("/api/v1/setup/phone-hello", headers={"x-shipgate-device": token})
    assert r.json() == {"ok": True, "principal": "ak9381", "reason": "paired"}
    s = client.get("/api/v1/setup/status", params={"principal": "ak9381"}).json()
    assert s["phone"]["state"] == "ok" and s["connected"] == 1
    assert token not in json.dumps(s)
    import time

    assert setup_checks.phone_status("ak9381", now=time.time() + 16 * 60)["state"] == "waiting"


def test_hello_token_via_query(client, monkeypatch):
    _env(monkeypatch)
    token = device_auth.mint("ak9381")
    assert client.post("/api/v1/setup/phone-hello", params={"t": token}).json()["ok"] is True


def test_phone_status_off_when_pairing_off(client, monkeypatch):
    monkeypatch.delenv("SHIPGATE_DEVICE_AUTH", raising=False)
    s = client.get("/api/v1/setup/status", params={"principal": "ak9381"}).json()
    assert s["phone"]["state"] == "off"


def test_status_empty_params_waiting(client):
    s = client.get("/api/v1/setup/status").json()
    assert s["phone"]["state"] == "waiting" and s["repo"]["state"] == "waiting" and s["ci"]["state"] == "waiting"
    assert s["connected"] == 0


def test_status_repo_off_by_default(client, monkeypatch):
    monkeypatch.delenv("SHIPGATE_SETUP_GITHUB", raising=False)
    s = client.get("/api/v1/setup/status", params={"repo": "ak9381/chai-shop"}).json()
    assert s["repo"]["state"] == "off"


def test_status_invalid_repo(client):
    s = client.get("/api/v1/setup/status", params={"repo": "../x"}).json()
    assert s["repo"]["state"] == "invalid" and s["ci"]["state"] != "ok"


# CI ping

SECRET = "s" * 64


def _sig(raw: bytes) -> str:
    return "sha256=" + hmac.new(SECRET.encode(), raw, hashlib.sha256).hexdigest()


def test_ci_ping_unsigned_is_401(client, monkeypatch):
    monkeypatch.delenv("SHIPGATE_CI_HMAC_SECRET", raising=False)
    import shipgate.main as m

    monkeypatch.setattr(m, "_loopback", lambda host: False)
    r = client.post("/api/v1/setup/ci-ping", content=b'{"repo":"a/b"}')
    assert r.status_code == 401
    assert setup_checks.ci_status("a/b")["state"] != "ok"


def test_ci_ping_signed_records(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", SECRET)
    raw = b'{"repo":"ak9381/chai-shop"}'
    r = client.post("/api/v1/setup/ci-ping", content=raw, headers={"x-shipgate-signature": _sig(raw)})
    assert r.status_code == 200 and r.json() == {"ok": True}
    s = client.get("/api/v1/setup/status", params={"repo": "ak9381/chai-shop"}).json()
    assert s["ci"]["state"] == "ok" and s["ci"]["last_signed"]


def test_ci_ping_bad_repo_is_400(client, monkeypatch):
    monkeypatch.setenv("SHIPGATE_CI_HMAC_SECRET", SECRET)
    for bad in ('{"repo":"../x"}', '{"repo":5}', '{}', '[]'):
        raw = bad.encode()
        r = client.post("/api/v1/setup/ci-ping", content=raw, headers={"x-shipgate-signature": _sig(raw)})
        assert r.status_code == 400, bad


def test_ci_ping_has_a_rate_bucket():
    from shipgate import limits

    assert limits.bucket_for("POST", "/api/v1/setup/ci-ping") == "setup"
    assert limits.bucket_for("POST", "/api/v1/setup/phone-hello") == "setup"
    assert limits.bucket_for("GET", "/api/v1/setup/status") == "setup"
    assert limits.bucket_for("GET", "/api/v1/setup/other") is None


# Fix round 1

def test_run_echo_uses_is_missing(monkeypatch):
    monkeypatch.setenv("SHIPGATE_SETUP_GITHUB", "1")
    body = 'steps:\n  - run: echo "uses: ak9381/shipgate/ship-gate/gate-action@v1"\n  - name: x # uses: ak9381/shipgate/ship-gate/gate-action@v1\n'
    fetch, _ = _fake(files={"ci.yml": body})
    assert setup_checks.repo_status("ak9381/chai-shop", fetch)["state"] == "missing"


def test_run_url_without_run_id_not_ok(client):
    for url in ("https://github.com/ak9381/chai-shop/actions/runs/", "https://github.com/ak9381/chai-shop/actions/runs/1/../x", "https://github.com/ak9381/chai-shop/actions/runs/abc"):
        store.reset()
        store.add_gate(_gate("ci", "chai-shop", {"run_url": url}))
        assert setup_checks.ci_status("ak9381/chai-shop")["state"] != "ok", url


def test_per_client_budget_then_other_client_still_checked(monkeypatch):
    monkeypatch.setenv("SHIPGATE_SETUP_GITHUB", "1")
    fetch, calls = _fake()
    for i in range(setup_checks.CLIENT_NEW_PER_HOUR):
        assert setup_checks.repo_status(f"o/r{i}", fetch, now=100.0, client="A")["state"] == "ok"
    out = setup_checks.repo_status("o/r98", fetch, now=100.0, client="A")
    assert out["state"] == "unknown" and "too many repo checks" in out["label"]
    n = len(calls)
    assert setup_checks.repo_status("o/r98", fetch, now=100.0, client="B")["state"] == "ok"
    assert len(calls) > n
    # cached repos stay free for the exhausted client
    assert setup_checks.repo_status("o/r0", fetch, now=101.0, client="A")["state"] == "ok"
    # budget refills after an hour
    assert setup_checks.repo_status("o/r99", fetch, now=100.0 + 3700, client="A")["state"] == "ok"


def test_total_time_cap_is_unknown(monkeypatch):
    monkeypatch.setenv("SHIPGATE_SETUP_GITHUB", "1")
    ticks = iter(range(0, 1000, 5))
    monkeypatch.setattr(setup_checks, "_clock", lambda: float(next(ticks)))
    fetch, calls = _fake(files={f"w{i}.yml": "a: b\n" for i in range(10)})
    assert setup_checks.repo_status("o/slow", fetch)["state"] == "unknown"
    assert len(calls) < 11


def test_cache_key_is_lowercase(monkeypatch):
    monkeypatch.setenv("SHIPGATE_SETUP_GITHUB", "1")
    fetch, calls = _fake()
    setup_checks.repo_status("Ak9381/Chai-Shop", fetch, now=10.0, client="A")
    n = len(calls)
    setup_checks.repo_status("ak9381/chai-shop", fetch, now=11.0, client="A")
    assert len(calls) == n


def test_status_get_is_rate_limited(client, monkeypatch):
    from shipgate import limits

    monkeypatch.setenv("SHIPGATE_RL_SETUP_PER_MIN", "2")
    limits.limiter.reset()
    h = {"x-forwarded-for": "203.0.113.9"}
    codes = [client.get("/api/v1/setup/status", headers=h).status_code for _ in range(4)]
    limits.limiter.reset()
    assert codes[:2] == [200, 200] and codes[-1] == 429
