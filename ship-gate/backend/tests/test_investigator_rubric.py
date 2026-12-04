"""The investigator needs a rubric (4 Dec 2026, gate g_26082d936b5d: at temperature 0 it blocked a clean vendored
SDK, citing only 'it comes from a file in the repo'). Block is for evidence of harm; unusual is hold."""
from shipgate import llm


def test_investigator_prompt_has_a_block_rubric(monkeypatch):
    seen = {}

    class _Resp:
        text = "Verdict: hold [E1:1]"
        usage_metadata = None

    class _Models:
        def generate_content(self, **kw):
            seen.update(kw)
            return _Resp()

    class _Client:
        models = _Models()

    monkeypatch.setattr(llm, "shared_client", lambda **kw: _Client())
    monkeypatch.setattr(llm, "client_options", lambda: {"vertexai": True})
    llm.call_gemini("<<fence>> [E1:1] x", "Verdict: hold [E1:1]")
    prompt = seen["contents"].lower()
    assert "block only" in prompt
    assert "vendored" in prompt and "hold" in prompt
