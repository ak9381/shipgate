# Production paths

> Historical note, written on or before 2 Dec 2026, before the Cloud Run deploy and the first Gemini calls. It is kept as a record and is out of date. Current state: the top-level `README.md` and `SETUP.md`.

These paths are in the tree and were not switched on. Nothing here was deployed, and no paid call was made.

| Path | In this tree | What ran |
| --- | --- | --- |
| Fake provider | Default `SHIPGATE_LLM=fake` | Tests and the local pipeline |
| Gemini `generate_content` | Vertex via `SHIPGATE_GCP_PROJECT` and `SHIPGATE_GCP_REGION`, or `GEMINI_API_KEY` | Not called. Paid calls stay off |
| Gemini Live relay | Phone websocket to the backend. The app has no Google credential | Not opened. `live_gemini` stays false |
| Phone microphone | EAS dev build, `expo-audio`, iOS microphone text, Android `RECORD_AUDIO` | Not captured on a device |
| Cloud Run | `Dockerfile` and `deploy/cloud-run.sh` | Script exits 2 without `--confirm`. Not run |
| GitHub Actions | `.github/workflows/shipgate-gate.yml` and `shipgate-live.yml` | Not run. No GitHub repo |
| Cloud Logging and BigQuery | Off unless `SHIPGATE_CLOUD_LOGGING=1` or `SHIPGATE_BIGQUERY=1` | Not called. Not a Gemini Enterprise API |
| Device latency | `scripts/device_latency_report.py` | n = 0, label not measured |
| Unit economics | 26 Nov 2026 sheet, volumes ASSUMPTION | Measured token log n = 0 |
| Temporary shield | Local request-filter template. Spoken `load it` binds to the shield hash | Not loaded unless that hash is spoken. Gemini does not write the rule |
| Approver policy | CODEOWNERS allow-list when `SHIPGATE_APPROVER_POLICY=1` | Off in this tree |
| Gemini Enterprise | Registration body matches the public ADK registration doc. Not sent | Gemini Enterprise-ready, not integrated |

## What Akash switches on

- A GCP project he names, Application Default Credentials, the Vertex API, and a service account. Set `SHIPGATE_GCP_PROJECT` and `SHIPGATE_GCP_REGION`. Do not put the project id in the repo.
- `SHIPGATE_LLM=gemini` and `SHIPGATE_ALLOW_PAID_CALLS=1` before any Gemini call. Live needs `SHIPGATE_LIVE=gemini`. Flash stays the default model. `SHIPGATE_MAX_CALLS` defaults to 8 and `SHIPGATE_MAX_TOKENS` defaults to 50000.
- A Cloud Run deploy he runs himself: `deploy/cloud-run.sh` refuses without `--confirm`. Secrets are Secret Manager names, not values in the repo.
- A GitHub repo, `SHIPGATE_API_URL` for the deployed HTTPS gate, and `SHIPGATE_CI_HMAC_SECRET` on that repo. Neither is set. The workflow files have not been run.
- An EAS dev build on his iPhone and Android phone. The Listen button and the scripted harness stay for tests. A dev build is what can open the microphone. This tree did not record one.
- `SHIPGATE_APPROVER_POLICY=1` when a spoken go or load-it must match a CODEOWNERS approver. Off, the old voice path is unchanged.
- Agent Runtime and Gemini Enterprise, only when he wants the paid path. `deploy/agent-engine.sh` and `deploy/register-gemini-enterprise.sh` exit 2 without `--confirm` and do not send the request even with `--confirm` in this copy.
- `SHIPGATE_CLOUD_DEPLOY=1` plus `SHIPGATE_GCP_PROJECT` before a live rollout approve or a live `releases.get`. This tree still uses the fake client and does not send either call.
- `SHIPGATE_BINAUTHZ=1` is the live attestation switch. It is not called. The default payload is a fake signature.
- `SHIPGATE_IDENTITY=iap` and `SHIPGATE_IDENTITY_LIVE=1` before a real IAP token is trusted. The default is off. Voice confirms the decision. It is not the identity.
- `SHIPGATE_BREAK_GLASS=1` only for a two-person local override when the control plane cannot be reached. It does not approve a rollout.
- `SHIPGATE_PUSH=1` marks a phone page as live-not-called. The default transport is fake and this process does not send the push.
- `SHIPGATE_REVIEWER=gemini` is the live reviewer switch. This process does not dial it. The default reviewer is the local fake, labelled not Gemini.
- `SHIPGATE_REVIEW_COMMENT=1` marks the pull-request comment payload as live-not-called. The default does not post to GitHub.

## Agent Runtime and Gemini Enterprise

These steps are not a live integration. No Discovery Engine call has been made.

1. Deploy the release agent to Agent Runtime. The public deploy guide is [Deploy an agent](https://docs.cloud.google.com/agent-builder/agent-engine/deploy). The API resource is still `reasoningEngines`. Running an engine costs money. The price for this agent's size is to confirm.
2. In the same project, or with the cross-project permission the doc describes, have a Gemini Enterprise app. Creating the app and its licences is to confirm. The registration quota note is in the public doc: [Register and manage an ADK agent](https://docs.cloud.google.com/gemini/enterprise/docs/register-and-manage-an-adk-agent).
3. Set `SHIPGATE_GCP_PROJECT`, `SHIPGATE_GCP_REGION`, `SHIPGATE_GEMINI_ENTERPRISE_APP`, and `SHIPGATE_REASONING_ENGINE`. Then a person can run the register script with `--confirm`. This copy still prints the request and does not POST it.
4. Until that registration returns, the product label stays Gemini Enterprise-ready, not integrated.
