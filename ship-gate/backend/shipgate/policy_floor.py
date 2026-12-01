"""The model may tighten a route. It cannot loosen one below the policy floor.

Model Armor settings in the Gemini Enterprise console do not cover an ADK agent.
The guard that applies here runs in this process.
"""

from __future__ import annotations

_RANK = {"clear": 0, "voice": 1, "block": 2}


def suggested_route(verdict: str) -> str | None:
    text = (verdict or "").lower()
    line = ""
    for row in text.splitlines():
        if "verdict:" in row:
            line = row
            break
    if not line:
        return None
    if "block" in line:
        return "block"
    if "hold" in line or "voice" in line:
        return "voice"
    if "allow" in line or "clear" in line:
        return "clear"
    return None


def tighten_route(floor: str, suggested: str | None) -> str:
    """Keep the stricter of the policy floor and the model suggestion."""
    if floor not in _RANK:
        return "block"
    if suggested not in _RANK:
        return floor
    if _RANK[suggested] < _RANK[floor]:
        return floor
    return suggested
