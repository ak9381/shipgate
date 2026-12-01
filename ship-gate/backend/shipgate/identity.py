"""Approver identity. Voice confirms a decision. It does not prove who spoke.

The request body name is ignored. A principal comes from a verifier.
SHIPGATE_IDENTITY=off is the default. fake is for tests. iap checks header shape only
unless SHIPGATE_IDENTITY_LIVE=1, and this process does not verify a live token.
"""

from __future__ import annotations

import os
from collections.abc import Mapping


def principal_from(headers: Mapping[str, str]) -> dict:
    mode = os.environ.get("SHIPGATE_IDENTITY", "off").strip().lower() or "off"
    lowered = {str(key).lower(): value for key, value in headers.items()}
    if mode == "fake":
        name = str(lowered.get("x-shipgate-test-principal") or "").strip()
        if not name:
            return {"ok": False, "principal": "", "source": "fake", "reason": "test principal missing"}
        return {"ok": True, "principal": name, "source": "fake"}
    if mode == "iap":
        token = str(lowered.get("x-goog-iap-jwt-assertion") or "").strip()
        if not token:
            return {"ok": False, "principal": "", "source": "iap", "reason": "IAP assertion missing"}
        if os.environ.get("SHIPGATE_IDENTITY_LIVE") != "1":
            return {
                "ok": False,
                "principal": "",
                "source": "iap",
                "reason": "IAP assertion is present and its signature was not verified",
            }
        return {"ok": False, "principal": "", "source": "iap", "reason": "live IAP verification is not called from this process"}
    return {"ok": False, "principal": "", "source": "off", "reason": "identity verifier is off"}
