"""The phone speaks plain reasons, not rule ids.

On the real phone (2 Dec 2026) the esbuild gate said "checks need a person:
preinstall-2, preinstall-8, preinstall-14, preinstall-17". A person cannot act
on that. The spoken reason must name what was found, and process checks that
only say "a person must decide" must not crowd it out.
"""

from shipgate.models import Finding
from shipgate.risk import tier_from_signals


def _findings():
    return [
        Finding("preinstall-2", "high", "install-time script or native build step needs a person: postinstall", "install scripts"),
        Finding("preinstall-8", "high", "Install script can download its platform binary from npm. No obfuscation found.", "install code"),
        Finding("preinstall-14", "high", "local route: hold for a spoken decision. Not a live Gemini reply", "route"),
        Finding("preinstall-17", "high", "reason saved locally. GitHub ticket creation is off", "saved reason"),
        Finding("preinstall-9", "high", "a check held or blocked; nothing installs until a spoken decision allows it", "undecided"),
    ]


def test_spoken_reason_has_no_rule_ids():
    tier = tier_from_signals(_findings(), {})
    assert "preinstall-" not in tier["reason"]
    assert tier["phone"] is True and tier["level"] == "risky"


def test_spoken_reason_names_what_was_found():
    reason = tier_from_signals(_findings(), {})["reason"]
    assert "platform binary" in reason
    assert "install" in reason.lower()


def test_process_checks_do_not_fill_the_reason():
    reason = tier_from_signals(_findings(), {})["reason"]
    assert "ticket" not in reason and "local route" not in reason


def test_only_process_checks_still_hold_with_plain_words():
    only_process = [f for f in _findings() if f.rule_id in {"preinstall-14", "preinstall-17", "preinstall-9"}]
    tier = tier_from_signals(only_process, {})
    assert tier["level"] == "risky" and tier["phone"] is True
    assert "preinstall-" not in tier["reason"]


def test_headline_still_wins():
    tier = tier_from_signals(_findings(), {"headline": "Feature file doubled: 260 entries, limit 200. Last good had 130."})
    assert tier["reason"].startswith("Feature file doubled")
