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
