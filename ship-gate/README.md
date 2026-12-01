# Ship Gate

Ship Gate is one product. You say "ship <service>". It runs the install checklist, holds the change, and pages the phone with why. A reviewer checks the spoken reason before a confirm counts, and that confirm is bound to the build digest. Google Cloud is the plumbing underneath. The install gate is the headline. Every change is voiced. Nothing auto-passes. This tree is not deployed. Commands below assume your shell is already in `ship-gate/`. Where the plumbing sits is in `docs/gcp-fit.md`. The two-minute words are in `docs/demo-script.md`. Later setup commands are in `docs/go-live.md` and were not run.

`SHIPGATE_LLM` defaults to `fake`. That is an in-process deterministic provider. It is not Gemini and not Gemini Live. `google-genai` can call `gemini-3.8-flash` only when paid calls are enabled; that call is not a Live session. Vertex uses `SHIPGATE_GCP_PROJECT` and `SHIPGATE_GCP_REGION` with Application Default Credentials, or `GEMINI_API_KEY`. Neither is set here. `google-adk` is an optional extra and is not installed by default. The phone Live relay is wired and stays off unless `SHIPGATE_LLM=gemini`, `SHIPGATE_ALLOW_PAID_CALLS=1`, and `SHIPGATE_LIVE=1`. The app does not hold a Google credential. This tree does not call a paid endpoint.

What is real and what is still off is listed in `docs/production.md`, including the GCP project, Vertex API, service account, Cloud Run deploy, GitHub repo and secrets, and an EAS dev build on a phone. A temporary shield is a local request filter. It loads only after a spoken `load it` bound to that shield's hash. Gemini Enterprise registration is ready to send and has not been sent, so the label is Gemini Enterprise-ready, not integrated.

## What is live and what is local

| Piece | State |
| --- | --- |
| CI | Local pipeline (`scripts/ci_pipeline.py`, `scripts/run_ci_locally.py`). Not GitHub Actions. The workflow file at the repository root is waiting on a GitHub repo and has not been run. The job does not boot a runner-local API and does not require an immediate allow before the wait. A later Actions run also needs `SHIPGATE_API_URL` and `SHIPGATE_CI_HMAC_SECRET` set on that repo. Neither is set. The file has still not been run. |
| Live | Wired, off. No Live session has been opened. |
| Governance | Local JSONL chain and an export in Cloud Audit Logs field shape. The one Google product slot is empty. |
| Economics | Modelled from the 26 Nov 2026 price sheet. Volumes are ASSUMPTION. Not a bill. |

No GCP project, no Cloud Run service, and no GitHub repository are created here. The workflow file at the repository root calls `scripts/ci_pipeline.py` without booting an API, and it has not been run on GitHub Actions. The job does not boot a runner-local API and does not require an immediate allow before the wait. A later Actions run also needs `SHIPGATE_API_URL` and `SHIPGATE_CI_HMAC_SECRET` set on that repo. Neither is set. The file has still not been run. Live Actions, live Gemini, and Cloud Run wait on Akash (GCP credits, and an okay to create the GitHub repo).

```bash
cd backend && uv sync && uv run pytest
uv run uvicorn shipgate.main:app --host 127.0.0.1 --port 8741
```

```bash
cd packages/web-console && npm install && npm run dev
```

The console is a local Vite app. It is not deployed. It proxies `/api` to the API port above, so start the API on 8741. `SHIPGATE_API_URL` defaults to the local API on port 8741.

```bash
cd packages/mobile-expo && npm run typecheck
python3 scripts/run_e2e.py
```

The desk console has Stop and Pause only. Decisions are on the phone. Silence holds or rolls back. CVE-2026-114938 stays High, CVSS 8.1, and was not in OSV.dev as of 19 Nov 2026.

## Checklist

Install stays blocked unless every check allows. A missing fact is a block. Live OSV, registry, provenance, and GitHub ticket calls are off. The fixture path is what tests run.

Before install, for npm and PyPI:

1. Package published less than 72 hours ago is held.
2. Install-time scripts and native build steps are inspected. Suspicious ones are held.
3. Typosquat against popular names is held.
4. A publisher change, or an update that adds a days-old dependency, is held.
5. A dependency OSV would list as malicious (MAL- ids) is blocked. The live lookup is not called.
6. A git, URL, tarball, or public resolution of a private scope is blocked.
7. A file hash on the fixture malicious list is blocked.
8. Obfuscated code, or code that reads env values and sends them out, is held.
9. If a check cannot decide, the install is blocked until a spoken decision.

Before merge:

10. Any added package that fails 1–9 is blocked or held with that reason.
11. A known vulnerability id in a dependency or base image is held. The live OSV or NVD call is not made.

Before release:

12. Blast radius above limited is held.
13. A signed transaction that does not match what is shown is blocked.
14. The route is local: hold, patched image, one region first, read back, or offer a shield. It is not a live Gemini reply.
15. A spoken go must match the exact hash. The ship tool still re-checks it.
16. A mid-rollout error spike holds. Silence keeps the safe route.
17. Reasons are saved on the audit chain. Opening a GitHub ticket is off.

The same checks cover Maven, Gradle, Go modules, Cargo, and OCI images: age, typosquat, registry source, malicious advisory ids, known vulns, yanked or deprecated, licence, and a digest pin for images. Live registry lookups stay off.

A spoken reason is scored by the local reviewer before go or allow. The default reviewer is fake and is labelled not Gemini. `SHIPGATE_REVIEWER=gemini` does not dial from this process. Two failed answers escalate to another CODEOWNERS approver. A go before a pass is refused. Silence stays the safe route.

Also, still fail closed: secrets in the diff, lockfile integrity drift, Actions not pinned to a commit SHA, `pull_request_target` or broad token permissions, missing or failed provenance, a Dockerfile that uses `latest` or runs as root, a licence outside the allow-list, a deprecated package, a yanked version, and published metadata that differs from the tarball.
