"""Pages and unversioned static files are revalidated on every load.

Found on 3 Dec 2026: after the light theme deployed, a browser that had opened
the console before still showed the old dark page. "/" and /phone had no
Cache-Control, and /static/phone.css and phone.js have no hash in their names,
so browsers cached them by guesswork. They now send "no-cache" (revalidate
with the ETag). Hashed console assets under /assets/ are left alone.
"""

from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from shipgate import main


def test_phone_page_and_its_files_are_no_cache(client):
    for path in ("/phone", "/static/phone.css", "/static/phone.js"):
        res = client.get(path)
        assert res.status_code == 200, path
        assert res.headers.get("cache-control") == "no-cache", path


def test_console_index_is_no_cache_and_hashed_assets_are_not(tmp_path: Path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<html></html>")
    (tmp_path / "assets" / "index-abc123.js").write_text("1")
    app = FastAPI()
    main.add_cache_headers(app)
    assert main.mount_console(app, tmp_path)
    c = TestClient(app)
    assert c.get("/").headers.get("cache-control") == "no-cache"
    assert c.get("/index.html").headers.get("cache-control") == "no-cache"
    assert c.get("/assets/index-abc123.js").headers.get("cache-control") != "no-cache"


def test_api_responses_are_untouched(client):
    res = client.get("/api/v1/health")
    assert res.headers.get("cache-control") != "no-cache"
