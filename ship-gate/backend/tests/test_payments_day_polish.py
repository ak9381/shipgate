"""Polish from the live payments-day release (4 Dec 2026, gate g_c3b3fec52f96)."""
from shipgate import ci_deps, live_relay, reviewer


def test_process_notes_are_not_dependency_findings():
    result = ci_deps.DependencyResult() if hasattr(ci_deps, "DependencyResult") else None
    report = {"checks": [
        {"id": "11", "name": "vulnerabilities", "decision": "hold", "reason": "OSV lists 2 known vulnerabilities"},
        {"id": "14", "name": "route", "decision": "hold", "reason": "local route: hold for a spoken decision"},
        {"id": "17", "name": "saved reason", "decision": "hold", "reason": "reason saved locally"},
        {"id": "9", "name": "undecided", "decision": "hold", "reason": "a check held or blocked"},
        {"id": "x", "name": "route", "decision": "block", "reason": "a blocking route stays"},
    ]}
    ci_deps._add_checks(result, "moment@2.29.1", report, lambda item: "live")
    summaries = [f.summary for f in result.findings]
    assert any("OSV lists" in s for s in summaries)
    assert not any("local route" in s or "saved locally" in s or "check held or blocked" in s for s in summaries)
    assert any("blocking route stays" in s for s in summaries), "a process check that blocks is never dropped"
    assert len(result.checks) == 5, "every check is still recorded"


def test_kickoff_names_every_distinct_risk():
    assert "every distinct risk" in live_relay.KICKOFF


def test_a_bare_demand_is_a_followup_not_an_escalation():
    assert "just ship it" in reviewer.REVIEW_RUBRIC.lower()
    assert "no reason" in reviewer.REVIEW_RUBRIC.lower()
    assert "do not call submit_reason" in live_relay.SYSTEM_INSTRUCTION.lower()
