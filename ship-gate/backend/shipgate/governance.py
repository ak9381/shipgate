"""Local audit sink. The Google product slot stays empty.

Deep Research is research only. It does not choose the product.
SLOT: ONE GOOGLE PRODUCT (not chosen).
Product: ______.
What it does for Ship Gate: ______.
Works without GCP? yes/no.
Works without paid calls? yes/no.
Files to touch: governance.py (+ ______).
Test with a fake client only. If it needs GCP, the code stays behind a flag, off, until Akash redeems credits.
"""

from __future__ import annotations

import json
import os
from typing import Protocol

NOT_CHOSEN = "ONE Google product is not chosen. Deep Research does not choose it."


class NotConfigured(RuntimeError):
    pass


class GovernanceSink(Protocol):
    def emit(self, event: dict) -> None: ...

    def status(self) -> dict: ...


class LocalJsonlSink:
    def emit(self, event: dict, broken: bool = False) -> None:
        from shipgate.store import audit_path, unverified_path

        record = dict(event)
        path = audit_path()
        if broken:
            record["unverified"] = True
            path = unverified_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, sort_keys=True) + "\n")

    def status(self) -> dict:
        return {"sink": "local", "configured": True, "product": None}


def binary_authorization_attestation(image_digest: str, principal: str) -> dict:
    """Attestation body in the shape from Google's making-attestations doc.

    https://docs.cloud.google.com/binary-authorization/docs/making-attestations
    The signer is fake. Nothing is posted.
    """
    project = os.environ.get("SHIPGATE_GCP_PROJECT", "").strip()
    note = os.environ.get("SHIPGATE_BINAUTHZ_NOTE", "").strip()
    if os.environ.get("SHIPGATE_BINAUTHZ") == "1":
        return {
            "sent": False,
            "transport": "live-not-called",
            "reason": "Binary Authorization create was not called from this process",
            "resourceUri": image_digest,
            "principal": principal,
        }
    note_name = f"projects/{project}/notes/{note}" if project and note else ""
    return {
        "sent": False,
        "transport": "fake",
        "resourceUri": image_digest,
        "note_name": note_name,
        "attestation": {
            "serialized_payload": "",
            "signatures": [{"public_key_id": "fake", "signature": "fake"}],
        },
        "audit_log": {
            "serviceName": "binaryauthorization.googleapis.com",
            "methodName": "google.cloud.binaryauthorization.v1.BinauthzManagementServiceV1.CreateAttestor",
            "principal": principal,
            "resource": image_digest,
            "note": "Local Cloud Audit Logs field shape. Not written to Cloud Logging.",
        },
        "principal": principal,
    }


class GoogleProductSink:
    def emit(self, event: dict) -> None:
        raise NotConfigured(NOT_CHOSEN)

    def status(self) -> dict:
        return {
            "sink": "google",
            "configured": False,
            "product": None,
            "reason": NOT_CHOSEN,
        }


def current_sink() -> GovernanceSink:
    choice = os.environ.get("SHIPGATE_GOVERNANCE_SINK", "local").strip().lower() or "local"
    if choice == "google":
        return GoogleProductSink()
    return LocalJsonlSink()


ENTERPRISE_REVIEW_FIELDS = {
    "note": "Field map for a human admin review. This code does not call a Gemini Enterprise API or an Agentspace API.",
    "time": "ts",
    "action": "kind",
    "resource": "gate_id",
    "hash": "hash",
    "prev_hash": "prev_hash",
}


def review_record(event: dict) -> dict:
    payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
    return {
        "note": ENTERPRISE_REVIEW_FIELDS["note"],
        "time": event.get("ts"),
        "action": event.get("kind"),
        "resource": event.get("gate_id"),
        "artefact_sha256": payload.get("artefact_sha256"),
        "hash": event.get("hash"),
        "prev_hash": event.get("prev_hash"),
        "gemini_enterprise_api": False,
    }


def cloud_logging_enabled() -> bool:
    return os.environ.get("SHIPGATE_CLOUD_LOGGING") == "1"


def bigquery_enabled() -> bool:
    return os.environ.get("SHIPGATE_BIGQUERY") == "1"


class CloudLoggingSink:
    """Writes one review record. Off unless SHIPGATE_CLOUD_LOGGING=1. The client is injected in tests."""

    def __init__(self, client=None):
        self.client = client

    def emit(self, event: dict) -> None:
        if not cloud_logging_enabled():
            return
        record = review_record(event)
        if self.client is None:
            raise NotConfigured("Cloud Logging is enabled and no client is configured. Nothing was written.")
        self.client.log_struct(record)

    def status(self) -> dict:
        return {"sink": "cloud-logging", "configured": cloud_logging_enabled(), "product": None, "gemini_enterprise_api": False}


class BigQuerySink:
    def __init__(self, client=None):
        self.client = client

    def emit(self, event: dict) -> None:
        if not bigquery_enabled():
            return
        record = review_record(event)
        if self.client is None:
            raise NotConfigured("BigQuery is enabled and no client is configured. Nothing was written.")
        table = os.environ.get("SHIPGATE_BIGQUERY_TABLE", "").strip()
        if not table:
            raise NotConfigured("SHIPGATE_BIGQUERY_TABLE is missing. Nothing was written.")
        self.client.insert_rows_json(table, [record])

    def status(self) -> dict:
        return {"sink": "bigquery", "configured": bigquery_enabled(), "product": None, "gemini_enterprise_api": False}


def decision_export(gate, events: list[dict]) -> dict:
    """One Cloud Logging LogEntry. Fake ids. Nothing is written to Cloud Logging.

    The label is Gemini Enterprise-ready. This is not an integrated registration.
    """
    approve = next((event for event in reversed(events) if event.get("kind") == "clouddeploy.approve"), None)
    payload = (approve or {}).get("payload") or {}
    attestation = dict(getattr(gate, "attestation", None) or {})
    review = dict(getattr(gate, "review_record", None) or {})
    gate_id = getattr(gate, "id", "") or "gate"
    from shipgate import audit_sink

    sink = audit_sink.gate_status(gate_id, [str(event.get("hash") or "") for event in events])
    if sink["integrated"]:
        return {
            "logName": sink["log_name"] or ("logs/" + audit_sink.LOG_NAME),
            "insertId": sink["insert_ids"][-1],
            "insertIds": sink["insert_ids"],
            "timestamp": (events[-1].get("ts") if events else "") or "",
            "severity": "NOTICE",
            "jsonPayload": {
                "label": audit_sink.LABEL,
                "integrated": True,
                "live_gemini": False,
                "sent": True,
                "reviewer": review,
                "note": audit_sink.PLATFORM_NOTE,
            },
            "sink": sink,
        }
    return {
        "sink": sink,
        "logName": "projects/fake/logs/shipgate.googleapis.com%2Fdecision",
        "resource": {"type": "global", "labels": {"project_id": "fake"}},
        "timestamp": (approve or {}).get("ts") or getattr(gate, "created_at", "") or "",
        "severity": "INFO",
        "insertId": "fake-insert-" + gate_id,
        "jsonPayload": {
            "label": "Gemini Enterprise-ready",
            "integrated": False,
            "live_gemini": False,
            "sent": False,
            "reviewer": review,
            "approveRollout": {
                "methodName": "google.cloud.deploy.v1.CloudDeploy.ApproveRollout",
                "id": "fake-approve-" + gate_id,
                "rollout": payload.get("rollout") or getattr(gate, "rollout_name", "") or "",
                "sent": False,
                "transport": payload.get("transport") or "fake",
            },
            "binaryAuthorization": {
                "methodName": "google.cloud.binaryauthorization.v1.BinauthzManagementServiceV1.CreateAttestor",
                "id": "fake-attestation-" + gate_id,
                "resourceUri": attestation.get("resourceUri") or getattr(gate, "image_digest", "") or "",
                "sent": False,
                "transport": attestation.get("transport") or "fake",
            },
        },
    }


def fanout_audit(event: dict) -> None:
    """Optional sinks. The local chain is already written. Defaults do not call Google."""
    if cloud_logging_enabled():
        CloudLoggingSink().emit(event)
    if bigquery_enabled():
        BigQuerySink().emit(event)


def release_blocked() -> tuple[bool, str]:
    sink = current_sink()
    status = sink.status()
    if status.get("sink") == "google" and not status.get("configured"):
        return True, status.get("reason") or "governance sink is not configured"
    return False, ""
