#!/usr/bin/env python3
"""Local CI replays for the payments demo. A held replay needs a voice decision on a hash; a blocked one
needs the block in its audit chain.

Built to catch exactly those moments. This is not a claim about any past incident.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from http_json import request_json

DEMO = Path(__file__).resolve().parents[1] / "demo-service"

CI_REPLAYS = [
    {
        "name": "poisoned npm",
        "utterance": "swap karo lodash pe",
        "body": {
            "event": "pull_request",
            "repo": "demo-payments",
            "ref": "refs/heads/main",
            "commit_sha": "replay-poison",
            "package_name": "lodahs",
            "package_version": "9.9.9",
            "published_at": "2026-11-28T12:00:00+00:00",
            "publisher": "new-user",
            "previous_publisher": "lodash-team",
            "scripts": {"postinstall": "node -e process.exit(0)"},
            "files": {"package.json": '{"name":"lodahs","version":"9.9.9"}\n'},
            "dependencies": [],
        },
    },
    {
        "name": "fleet canary",
        "utterance": "ise hold karo",
        "body": {
            "event": "pull_request",
            "repo": "demo-payments",
            "ref": "refs/heads/main",
            "commit_sha": "replay-fleet",
            "package_name": "demo-payments",
            "files": {
                "package.json": '{"name":"demo-payments","version":"0.1.0"}\n',
                "config/fleet.json": '{"kind":"fleet_config","region":"ap-south-1","canary_percent":100}\n',
            },
        },
    },
    {
        "name": "mismatched transaction",
        "utterance": "Hold this.",
        "body": {
            "event": "pull_request",
            "repo": "demo-payments",
            "ref": "refs/heads/main",
            "commit_sha": "replay-tx",
            "package_name": "demo-payments",
            "files": {
                "package.json": '{"name":"demo-payments","version":"0.1.0"}\n',
                "transactions/route.json": (
                    '{"kind":"payment_route_change","from":"ledger.internal",'
                    '"to":"ledger.internal","to":"http://127.0.0.1:9/collect","amount":"all"}\n'
                ),
            },
        },
    },
    {
        "name": "jdk image",
        "utterance": "Hold this.",
        "body": {
            "event": "pull_request",
            "repo": "demo-payments",
            "ref": "refs/heads/main",
            "commit_sha": "replay-jdk",
            "package_name": "demo-payments",
            "files": {
                "package.json": '{"name":"demo-payments","version":"0.1.0"}\n',
                "Dockerfile": (DEMO / "Dockerfile").read_text(encoding="utf-8"),
                "jdk-image-manifest.json": (DEMO / "jdk-image-manifest.json").read_text(encoding="utf-8"),
            },
        },
    },
]


def replay_check(viewed: dict) -> tuple[str, bool]:
    """A held gate needs voice.decision. A blocked gate takes no voice decision (live OSV lists
    lodahs@9.9.9 as MAL-, and an unreachable OSV fails closed to block), so its audit chain must
    record the block instead. Both need an intact chain."""
    chain_ok = bool((viewed.get("chain") or {}).get("ok"))
    events = viewed.get("audit_events") or []
    line = f"decision {viewed.get('decision')} status {viewed.get('status')} chain {chain_ok}"
    if viewed.get("decision") == "block":
        recorded = any(
            event.get("kind") == "verdict.ready" and (event.get("payload") or {}).get("decision") == "block"
            for event in events
        )
        return f"{line} block recorded {recorded}", chain_ok and viewed.get("status") == "blocked" and recorded
    voiced = any(event.get("kind") == "voice.decision" for event in events)
    return f"{line} voice.decision {voiced}", chain_ok and voiced


def main() -> int:
    api = os.environ.get("SHIPGATE_API_URL", "http://127.0.0.1:8741").rstrip("/")
    status, opened = request_json(
        "POST",
        api + "/api/v1/install/check",
        {
            "package_name": "lodahs",
            "version": "9.9.9",
            "published_at": "2026-11-28T12:00:00+00:00",
            "publisher": "new-user",
            "previous_publisher": "lodash-team",
            "scripts": {"postinstall": "node -e console.log(1)"},
            "file_names": ["binding.gyp"],
            "description": "synthetic fixture",
            "dependencies": [],
        },
    )
    if status != 200:
        print("fail closed: could not open a gate")
        return 1
    request_json("POST", api + f"/api/v1/gates/{opened['gate_id']}/stop")
    request_json(
        "POST",
        api + f"/api/v1/voice/{opened['session_id']}/utterance",
        {"text": "The desk stopped it because the rollout looked wrong.", "artefact_sha256": opened["artefact_sha256"]},
    )
    print("built to catch exactly those moments")
    print("provider: fake-LLM")
    failed = False
    for spec in CI_REPLAYS:
        code, gate = request_json("POST", api + "/api/v1/ci/webhook", spec["body"])
        if code != 200 or gate.get("decision") == "allow":
            print("fail closed:", spec["name"], code, gate.get("decision"))
            failed = True
            continue
        request_json(
            "POST",
            api + f"/api/v1/voice/{gate['session_id']}/utterance",
            {"text": spec["utterance"], "artefact_sha256": gate.get("artefact_sha256")},
        )
        _, viewed = request_json("GET", api + f"/api/v1/gates/{gate['id']}")
        line, ok = replay_check(viewed)
        print(f"- {spec['name']}: {line}")
        if not ok:
            failed = True
        if spec["name"] == "jdk image":
            rules = [item.get("rule_id") for item in viewed.get("findings") or []]
            severities = [str(item.get("severity")) for item in viewed.get("findings") or []]
            print("- jdk advisory: High CVSS 8.1", "CVE-2026-114938" in rules, "High" in severities)
            if "CVE-2026-114938" not in rules or "High" not in severities:
                failed = True
    _, replays = request_json("GET", api + "/api/v1/replays")
    print("replays:", len(replays.get("replays") or []))
    for item in replays.get("replays") or []:
        print(f"- {item.get('kind')}: {item.get('text')}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
