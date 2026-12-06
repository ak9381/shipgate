# Go live

> Historical note, written on or before 2 Dec 2026, before the Cloud Run deploy and the first Gemini calls. It is kept as a record and is out of date. Current state: the top-level `README.md` and `SETUP.md`.

These commands are for a person with a billing account. This pass did not run them. No project, budget, service, or phone build was created from here.

Project id: `ship-gate`.

## APIs

```bash
gcloud projects create ship-gate --name="Ship Gate"
gcloud config set project ship-gate
gcloud services enable \
  aiplatform.googleapis.com \
  clouddeploy.googleapis.com \
  binaryauthorization.googleapis.com \
  artifactregistry.googleapis.com \
  logging.googleapis.com \
  pubsub.googleapis.com \
  run.googleapis.com
```

`aiplatform.googleapis.com` is Vertex AI. The others are Cloud Deploy, Binary Authorization, Artifact Registry, Cloud Logging, Pub/Sub, and Cloud Run.

## Budget alert at Rs 2,000

Replace the billing account id. It is not stored in this repo.

```bash
gcloud billing budgets create \
  --billing-account=BILLING_ACCOUNT_ID \
  --display-name="ship-gate Rs 2000" \
  --budget-amount=2000INR \
  --threshold-rule=percent=50 \
  --threshold-rule=percent=90 \
  --threshold-rule=percent=100
```

Source: https://cloud.google.com/sdk/gcloud/reference/billing/budgets/create

## Backend on Cloud Run

`deploy/cloud-run.sh` exits 2 without `--confirm`, and this copy still exits 2 with `--confirm`. It was not run. A later deploy, after the project exists, is:

```bash
gcloud run deploy ship-gate \
  --project=ship-gate \
  --region=us-central1 \
  --source=ship-gate \
  --set-env-vars=SHIPGATE_LLM=fake
```

Leave `SHIPGATE_LLM=fake` until a person turns on paid calls. Do not set `SHIPGATE_ALLOW_PAID_CALLS` in that first deploy.

## Android preview APK

From `ship-gate/packages/mobile-expo`, the `preview` profile in `eas.json` builds an APK. This was not run.

```bash
npx eas-cli build --profile preview --platform android
```

The profile sets `android.buildType` to `apk` and `distribution` to `internal`.
