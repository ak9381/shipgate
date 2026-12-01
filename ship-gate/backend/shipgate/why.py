"""Plain-language why for each check. A live model rephrases only when paid calls are on.

This process does not call the model. The template is what the phone and the console speak.
"""

from __future__ import annotations

WHY = {
    "1": "This package was published less than 72 hours ago. A brand-new publish is a common place for a bad release.",
    "2": "This package runs a script or a native build at install time. That code runs before you can review it.",
    "3": "This name is a near miss of a popular package. That is how a lookalike gets installed by mistake.",
    "4": "The publisher changed, or this update adds a dependency that is only days old.",
    "5": "A listed advisory id is on the malicious-package list.",
    "6": "This dependency is not coming from the public registry for its ecosystem.",
    "7": "A file in this package matches a known-malicious file hash.",
    "8": "This package runs code that reads your environment and sends it to a server, or the code is obfuscated.",
    "9": "A check could not decide. The install stays blocked until you say allow or block.",
    "10": "A package added in this merge failed an install check.",
    "11": "A dependency or base image has a known vulnerability in the fixture list.",
    "12": "The blast radius is wider than a limited change.",
    "13": "The signed transaction does not match what is shown.",
    "14": "The local route is to hold, patch, read back, or offer a shield. This sentence is not a live model reply.",
    "15": "A spoken go is not bound to this exact hash.",
    "16": "Rollout errors jumped. Stay quiet to take the safe route.",
    "17": "The reason is saved here. Opening a ticket is off.",
    "e1": "The diff contains a key or a private-key header.",
    "e2": "The lockfile integrity does not match the manifest for the same version.",
    "e3": "A workflow is unpinned, uses a risky trigger, or has broad token permissions.",
    "e4": "Provenance or a signature was missing or failed.",
    "e5": "The image uses a latest tag or runs as root.",
    "e6": "The package licence is outside the allow-list.",
    "e7": "The package is marked deprecated.",
    "e8": "This version is yanked.",
    "e9": "The published metadata differs from the tarball.",
    "e10": "Someone added a new install-script allow-list entry, or the package is younger than the minimum release age.",
}


def spoken_why(checks: list[dict]) -> dict:
    lines = []
    for item in checks:
        if item.get("decision") == "allow":
            continue
        lines.append(WHY.get(item.get("id") or "", item.get("reason") or "A check failed."))
    text = " ".join(lines) or "Every check allowed this install."
    return {"text": text, "live_gemini": False, "rephrased": False, "note": "Template text. A live model was not asked to rephrase."}
