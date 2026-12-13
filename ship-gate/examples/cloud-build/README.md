# Ship Gate in Google Cloud Build

`cloudbuild.yaml` builds an artefact, holds it at Ship Gate until a person's spoken go is bound to its
sha256 digest, and only then runs the deploy step. Held, refused, blocked, timed out or unreachable
fails the build.

Status: untested on a real Cloud Build run. It calls the same shell example and CLI that were run against a local gate.
<!-- REAL RUN STATUS: the maintainer updates the line above after the first real Cloud Build run. -->

## One time setup

1. Put the signing key in Secret Manager as `shipgate-ci-hmac`. Use the value the server holds in
   `SHIPGATE_CI_HMAC_SECRET`, or your team's key from `SHIPGATE_TEAM_KEYS`. Type it at the prompt, never in a file:
   `gcloud secrets create shipgate-ci-hmac --data-file=-`
2. Let the Cloud Build service account read that one secret:
   `gcloud secrets add-iam-policy-binding shipgate-ci-hmac --member=serviceAccount:<CLOUD_BUILD_SERVICE_ACCOUNT> --role=roles/secretmanager.secretAccessor`
3. Open `/phone` on the gate URL on the approver's phone. The phone rings only while that page is open.

## Run it once

From the root of a checkout:

```bash
gcloud builds submit --config ship-gate/examples/cloud-build/cloudbuild.yaml \
  --substitutions=_SHIPGATE_API_URL=https://<your-gate>,_SERVICE=demo-payments
```

Add `_SHIPGATE_TEAM_ID=<team>` to sign with a team key. `_BUILD_DIR` picks the folder to pack
(default `ship-gate/demo-release`) and `_WAIT_SECONDS` how long to wait (default 600). The log prints the
phone and console links. Answer on the phone: say why, then go.

## Run it on every push

```bash
gcloud builds triggers create github --repo-owner=<owner> --repo-name=<repo> --branch-pattern='^main$' \
  --build-config=ship-gate/examples/cloud-build/cloudbuild.yaml \
  --substitutions=_SHIPGATE_API_URL=https://<your-gate>,_SERVICE=<service>
```

## The full Chai Shop release

`chai-shop-release.yaml` is the Chai Shop GitHub release workflow as Cloud Build steps: checkout, sandbox plan
and pack, open the gate (config shape check), sandbox, wait for the spoken go, npm ci with test and build, re-pack
with main's packer and check the digest, build and push the image, deploy a new revision with no traffic and give it
10 percent, then follow the gate (widen, freeze, roll back) and report canary health each round.
`cloud-run-canary.sh` holds the deploy and follow logic, moved from that workflow.

Status: real runs on Cloud Build, project ship-gate, 12 and 13 Dec 2026.
- Build d0106678 (12 Dec): checkout, runner image, plan and pack, gate open and the sandbox passed; the gate held the release, nobody answered, and the build failed closed after the 180 s wait with nothing deployed.
- Go and 409 run (13 Dec IST): the Gemini reviewer passed the spoken reason, the go was bound to build 5b84fb8d, the pipeline sent a different digest and got HTTP 409, and the gate was rejected. Nothing deployed.
- Canary rehearsal (13 Dec IST): deploy, canary and follow ran. The new revision took 10 percent, a test fault gave 20 percent errors against 0 on stable, and the gate rolled the canary back to 0 percent. Build 47b50f44 found unsigned health reports, fixed in PR #13. The phone alert during a moving rollout was fixed on 13 Dec (PR #14).
<!-- REAL RUN STATUS (chai-shop-release.yaml): the maintainer updates the line above after the first real run. -->

```bash
gcloud builds submit --no-source --config ship-gate/examples/cloud-build/chai-shop-release.yaml \
  --substitutions=_SHIPGATE_API_URL=https://<your-gate>,_RELEASE_REF=<branch or commit>,_SHIPGATE_REF=<shipgate commit sha>
```

For a demo, add `,_FOLLOW_MINUTES=5` so a canary nobody widens rolls back after 5 minutes instead of 20 (capped at 35).
The follow step probes checkout on the canary and on the stable revision every 10 s and sends a signed health report,
so an error spike pages the phone; a spoken "roll back" or silence puts all traffic back on stable. If the probe cannot
be set up, or 3 health reports in a row cannot be made or are refused, the step rolls back and fails the build.

`_SHIPGATE_REF` has no default: the build fails closed until you set it to a pushed Ship Gate commit.
It needs the same secret `shipgate-ci-hmac`, and the Cloud Build service account also needs `roles/run.developer` on
the service, `roles/iam.serviceAccountUser` on its runtime account and `roles/artifactregistry.writer` on the image
repository, and `roles/run.invoker` so the /version check and the health probe can call the service with an
identity token (a service that allows unauthenticated calls works without it). The build timeout is 2 hours because a held gate waits for a person and the follow step watches for
up to 35 minutes. Code from the released branch runs in its own container with no key and, per the Cloud Build
docs, no access to the build's credentials.

## Limits

- `gcloud builds submit` uploads the source without `.git`, so the CLI sends no commit and no CODEOWNERS.
  With paired phones on, a gate with no CODEOWNERS refuses every go. A trigger build from a connected repo
  has the same limit unless you fetch the base branch in an earlier step.
- Replace the build and deploy steps with your own. Keep the deploy step after the gate step and keep its
  `sha256sum -c` check.
