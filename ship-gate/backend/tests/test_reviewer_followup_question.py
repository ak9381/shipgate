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
    assert "comes from a file in the repo" in q and "earlier release" in q
    assert "c_284707a4" not in q


def test_followup_without_risks_asks_for_the_change():
    assert reviewer.followup_question({"findings": []}) == "Say the concrete change again."
    assert reviewer.followup_question({"findings": [{"rule_id": "x", "detail": "route"}]}) == "Say the concrete change again."


def test_followup_uses_plain_words_not_rule_ids():
    gate = {"findings": [
        {"rule_id": "preinstall-6", "detail": "", "summary": "Chai-pay-sdk is not from npm; it comes from a file in the repo."},
        {"rule_id": "campaign-memory", "detail": "c_284707a4", "summary": "matches earlier campaign c_284707a4"},
    ]}
    q = reviewer.followup_question(gate)
    assert "preinstall-6" not in q and "campaign-memory" not in q and "c_284707a4" not in q
    assert "comes from a file in the repo" in q
    assert "earlier release" in q


def test_acronyms_keep_their_case():
    q = reviewer.followup_question({"findings": [{"rule_id": "11", "detail": "", "summary": "OSV lists 2 known vulnerabilities"}]})
    assert "OSV lists" in q and "oSV" not in q
