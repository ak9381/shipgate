"""Text and Live models are served in different regions on Vertex.

gemini-3.8-flash lists global, us and eu (not us-central1); gemini-3.8-live
lists us, eu, us-central1 and asia-south1 (docs read 2 Dec 2026). Each client
must use its own location. Nothing here dials Google.
"""

from shipgate import llm


def _env(monkeypatch, **values):
    for key in (
        "SHIPGATE_GCP_PROJECT",
        "SHIPGATE_GCP_REGION",
        "SHIPGATE_GEMINI_LOCATION",
        "SHIPGATE_LIVE_REGION",
        "GEMINI_API_KEY",
    ):
        monkeypatch.delenv(key, raising=False)
    for key, value in values.items():
        monkeypatch.setenv(key, value)


def test_text_model_defaults_to_global_location(monkeypatch):
    _env(monkeypatch, SHIPGATE_GCP_PROJECT="p", SHIPGATE_GCP_REGION="us-central1")
    assert llm.client_options("text")["location"] == "global"


def test_text_location_can_be_set(monkeypatch):
    _env(monkeypatch, SHIPGATE_GCP_PROJECT="p", SHIPGATE_GCP_REGION="us-central1", SHIPGATE_GEMINI_LOCATION="us")
    assert llm.client_options("text")["location"] == "us"


def test_live_uses_live_region_then_gcp_region(monkeypatch):
    _env(monkeypatch, SHIPGATE_GCP_PROJECT="p", SHIPGATE_GCP_REGION="us-central1")
    assert llm.client_options("live")["location"] == "us-central1"
    monkeypatch.setenv("SHIPGATE_LIVE_REGION", "asia-south1")
    assert llm.client_options("live")["location"] == "asia-south1"


def test_default_call_shape_is_text(monkeypatch):
    _env(monkeypatch, SHIPGATE_GCP_PROJECT="p", SHIPGATE_GCP_REGION="us-central1")
    assert llm.client_options() == llm.client_options("text")


def test_reviewer_location_is_the_text_location(monkeypatch):
    _env(monkeypatch, SHIPGATE_GCP_PROJECT="p", SHIPGATE_GCP_REGION="us-central1")
    from shipgate import reviewer

    assert reviewer.text_location() == "global"
