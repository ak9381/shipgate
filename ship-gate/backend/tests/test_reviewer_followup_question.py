"""The follow-up question names what is still missing (rehearsal, 4 Dec 2026: every follow-up said
"Say the concrete change again." even when the gap was a flagged risk, so the person could not tell what to add)."""
from shipgate import reviewer


def test_followup_names_the_flagged_risks():
    gate = {"findings": [
        {"rule_id": "registry-source", "detail": "", "summary": "comes from a file in the repo"},
        {"rule_id": "campaign-memory", "detail": "c_284707a4", "summary": "matches earlier campaign c_284707a4"},
    ]}
    q = reviewer.followup_question(gate)
    assert q.startswith("Say why you need it, and speak to")
    assert "registry-source" in q and "campaign-memory" in q
    assert "c_284707a4" not in q  # plain names only, no check detail text


def test_followup_without_risks_asks_for_the_change():
    assert reviewer.followup_question({"findings": []}) == "Say the concrete change again."
    assert reviewer.followup_question({"findings": [{"rule_id": "x", "detail": "route"}]}) == "Say the concrete change again."
