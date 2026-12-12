import os
import tempfile
from pathlib import Path

os.environ["SHIPGATE_ADVISORY_MODE"] = "fixture"
os.environ["SHIPGATE_AUDIT_PATH"] = str(Path(tempfile.mkdtemp()) / "audit.jsonl")
os.environ["SHIPGATE_GOVERNANCE_SINK"] = "local"

import pytest
from fastapi.testclient import TestClient

from shipgate.main import app
from shipgate.store import store


@pytest.fixture()
def client():
    store.reset()
    from shipgate.cloud_deploy import reset_fake_releases

    reset_fake_releases()
    with TestClient(app) as test_client:
        yield test_client
    store.reset()


@pytest.fixture(autouse=True)
def _no_live_osv():
    """Live-registry tests must not reach OSV.dev. A test that wants OSV installs its own fake."""
    from shipgate import advisories

    advisories.set_osv_fetcher(lambda payload: {"vulns": []})
    yield
    advisories.set_osv_fetcher(None)


@pytest.fixture(autouse=True)
def _no_real_osv():
    """Tests never reach the real OSV API: a timeout there turned a hold into a block on CI (12 Dec 2026).
    A test that needs OSV answers sets its own fake on advisories.httpx.post, which replaces this one.
    No shared monkeypatch here, so fixture teardown order (the app's shutdown) stays as it was."""
    from shipgate import advisories

    def refuse(*_args, **_kwargs):
        raise advisories.httpx.ConnectError("tests do not reach the real OSV API")

    real = advisories.httpx.post
    advisories.httpx.post = refuse
    yield
    advisories.httpx.post = real


@pytest.fixture(autouse=True)
def _no_real_registry():
    """Tests never reach the real npm registry. A test that wants registry answers uses registry_live.set_fetcher.
    Same pattern as _no_real_osv: no shared monkeypatch, restored after the test."""
    from shipgate import registry_live

    def refuse(*_args, **_kwargs):
        raise registry_live.RegistryError("tests do not reach the real npm registry")

    real = registry_live.http_fetch
    registry_live.http_fetch = refuse
    yield
    registry_live.http_fetch = real


@pytest.fixture(autouse=True)
def _no_real_registry_stream():
    """Tests never stream from the real npm registry: the proxy's default streamer is swapped for a refuser."""
    from shipgate import registry_live, registry_proxy

    def refuse(*_args, **_kwargs):
        raise registry_live.RegistryError("tests do not stream from the real registry")

    real = registry_proxy.http_stream
    registry_proxy.http_stream = refuse
    yield
    registry_proxy.http_stream = real
    registry_proxy.set_streamer(None)
