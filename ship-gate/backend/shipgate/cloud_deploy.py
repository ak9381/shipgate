"""Cloud Deploy approval adapter. Fake transport unless a later live switch is on.

Message shape from Google Cloud Deploy notifications:
https://docs.cloud.google.com/deploy/docs/subscribe-deploy-notifications
The approval message attributes are Action, Rollout, ReleaseId, RolloutId, TargetId,
Location, and ProjectNumber. There is no image digest on that message.
After the event, this module reads the Release
(projects.locations.deliveryPipelines.releases.get) and takes the digest from
buildArtifacts[].tag. The client is fake unless SHIPGATE_CLOUD_DEPLOY=1 and a
project are set, and the live client does not perform the GET.
Approve call:
https://docs.cloud.google.com/deploy/docs/api/reference/rest/v1/projects.locations.deliveryPipelines.releases.rollouts/approve
Release resource:
https://docs.cloud.google.com/deploy/docs/api/reference/rest/v1/projects.locations.deliveryPipelines.releases
"""

from __future__ import annotations

import os

DOC_NOTIFICATIONS = "https://docs.cloud.google.com/deploy/docs/subscribe-deploy-notifications"
DOC_APPROVE = "https://docs.cloud.google.com/deploy/docs/api/reference/rest/v1/projects.locations.deliveryPipelines.releases.rollouts/approve"
DOC_RELEASE = "https://docs.cloud.google.com/deploy/docs/api/reference/rest/v1/projects.locations.deliveryPipelines.releases"

FAKE_RELEASES: dict[str, dict] = {}


def reset_fake_releases() -> None:
    FAKE_RELEASES.clear()


def remember_release(rollout: str, artifacts: list[dict]) -> str:
    name = release_name_from_rollout(rollout)
    FAKE_RELEASES[name] = {"name": name, "buildArtifacts": artifacts}
    return name


def release_name_from_rollout(rollout: str) -> str:
    marker = "/rollouts/"
    if marker not in rollout:
        return ""
    return rollout.split(marker, 1)[0]


def digest_from_release(release: dict) -> str:
    for artifact in release.get("buildArtifacts") or []:
        tag = str(artifact.get("tag") or "")
        if "@sha256:" in tag:
            return tag.split("@", 1)[1]
        if tag.startswith("sha256:"):
            return tag
    return ""


class FakeReleaseClient:
    def get(self, name: str) -> dict:
        found = FAKE_RELEASES.get(name)
        if found is None:
            return {"name": name, "buildArtifacts": []}
        return found


class LiveReleaseClient:
    def get(self, name: str) -> dict:
        raise RuntimeError("Cloud Deploy releases.get was not called from this process")


def release_client():
    if os.environ.get("SHIPGATE_CLOUD_DEPLOY") == "1" and os.environ.get("SHIPGATE_GCP_PROJECT", "").strip():
        return LiveReleaseClient()
    return FakeReleaseClient()


class FakeTransport:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def approve(self, name: str, approved: bool) -> dict:
        self.calls.append({"name": name, "approved": approved})
        return {"sent": False, "transport": "fake", "name": name, "approved": approved}


class LiveTransport:
    def approve(self, name: str, approved: bool) -> dict:
        raise RuntimeError("Cloud Deploy approve was not called from this process")


def transport():
    if os.environ.get("SHIPGATE_CLOUD_DEPLOY") == "1" and os.environ.get("SHIPGATE_GCP_PROJECT", "").strip():
        return LiveTransport()
    return FakeTransport()


def parse_notification(message: dict) -> dict:
    # Review 6 Dec 2026, M1: a non-object "message" or "attributes" raised a 500. Anything malformed is refused.
    inner = message.get("message") if isinstance(message, dict) else None
    inner = inner if isinstance(inner, dict) else {}
    attributes = inner.get("attributes") or (message.get("attributes") if isinstance(message, dict) else None) or {}
    if not isinstance(attributes, dict):
        return {"ok": False, "reason": "notification attributes are not an object"}
    action = attributes.get("Action") or ""
    rollout = attributes.get("Rollout") or ""
    if action != "Required":
        return {"ok": False, "reason": "notification is not an approval request"}
    if not rollout:
        return {"ok": False, "reason": "rollout name missing; fail closed"}
    release_name = release_name_from_rollout(rollout)
    if not release_name:
        return {"ok": False, "reason": "release name missing; fail closed"}
    try:
        release = release_client().get(release_name)
    except RuntimeError as exc:
        return {"ok": False, "reason": str(exc)}
    digest = digest_from_release(release if isinstance(release, dict) else {})
    if not digest:
        return {"ok": False, "reason": "image digest missing on the release; fail closed"}
    return {
        "ok": True,
        "action": action,
        "rollout": rollout,
        "release": release_name,
        "image_digest": digest,
        "release_id": attributes.get("ReleaseId") or "",
        "target_id": attributes.get("TargetId") or "",
        "location": attributes.get("Location") or "",
        "project_number": attributes.get("ProjectNumber") or "",
    }


def verify_canary(decision: str) -> int:
    """Cloud Deploy treats a non-zero exit as a failed canary and rolls back.

    stop and silence fail. An empty decision fails closed. go is the only success.
    """
    if decision == "go":
        return 0
    return 1


def approve_after_go(gate, principal: str) -> dict:
    from datetime import datetime, timezone

    from shipgate.governance import binary_authorization_attestation
    from shipgate.store import store

    payload = binary_authorization_attestation(gate.image_digest, principal)
    gate.attestation = payload
    result = transport().approve(gate.rollout_name, True)
    store.append_event(
        gate.id,
        "clouddeploy.approve",
        {
            "sent": result.get("sent", False),
            "transport": result.get("transport"),
            "rollout": gate.rollout_name,
            "principal": principal,
            "image_digest": gate.image_digest,
        },
        datetime.now(timezone.utc).isoformat(),
    )
    return result


def open_from_notification(message: dict, signals: dict | None = None) -> dict:
    parsed = parse_notification(message)
    if not parsed.get("ok"):
        return parsed
    from shipgate.chain import sha256_hex
    from shipgate.engine import _finish

    artefact = str(parsed["image_digest"]).encode("utf-8")
    announced = sha256_hex(artefact)
    started = 0.0
    gate = _finish(
        kind="cloud_deploy",
        repo=parsed.get("target_id") or "rollout",
        ref=parsed.get("release_id") or "",
        artefact=artefact,
        announced=announced,
        findings=[],
        meta={"rollout": parsed["rollout"]},
        package="",
        started=started,
        marks={"t0": started, "t1": started},
        signals=signals or {},
    )
    gate.image_digest = parsed["image_digest"]
    gate.rollout_name = parsed["rollout"]
    return {
        "ok": True,
        "gate_id": gate.id,
        "session_id": gate.session_id,
        "artefact_sha256": announced,
        "image_digest": parsed["image_digest"],
        "tier": gate.tier,
        "sent": False,
    }


def break_glass(principals: list[str], reason: str) -> dict:
    if os.environ.get("SHIPGATE_BREAK_GLASS") != "1":
        return {"ok": False, "marked": "break-glass is off", "sent": False}
    unique = {item.strip().lstrip("@").lower() for item in principals if item and item.strip()}
    if len(unique) < 2:
        return {"ok": False, "marked": "two people are required", "sent": False}
    if not reason.strip():
        return {"ok": False, "marked": "a reason is required", "sent": False}
    return {
        "ok": True,
        "marked": "local override, control plane not reached",
        "sent": False,
        "principals": sorted(unique),
        "reason": reason.strip(),
    }
