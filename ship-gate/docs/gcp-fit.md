# Where Ship Gate sits

> Historical note, written on or before 2 Dec 2026, before the Cloud Run deploy and the first Gemini calls. It is kept as a record and is out of date. Current state: the top-level `README.md` and `SETUP.md`.

Ship Gate is the voice decision on an install and, after that, on a Cloud Deploy rollout. Google Cloud already builds provenance, scans images, vets packages, enforces deploy policy, and rolls out. This tree does not replace those scanners. Cloud Deploy approval is the second gate.

Every install and every release asks the phone. Risk only changes the words: a clean change gets a short summary, a risky change gets the findings. The spoken reason is scored by a reviewer step before go or allow. The default reviewer is a deterministic fake, labelled not Gemini. The record of what changed, why it is needed, the checks, the risk, the approver, and the hash is what a reviewer would read, and it is also the unsent pull-request comment payload.

```mermaid
flowchart LR
  build[Cloud Build provenance]
  registry[Artifact Registry]
  analysis[Artifact Analysis scan]
  assured[Assured OSS input]
  binauth[Binary Authorization]
  deploy[Cloud Deploy canary]
  ship[Ship Gate voice decision]
  run[GKE or Cloud Run]
  build --> registry --> analysis --> binauth --> deploy --> ship --> run
  assured --> ship
```

A spoken go is bound to the digest read from the Release, not from the approval message. `projects.locations.deliveryPipelines.releases.get` is a fake client unless `SHIPGATE_CLOUD_DEPLOY=1` and a project are set, and this tree still does not send the GET or the approve call. The attestation payload follows the Binary Authorization shape and is not posted.

The audit export joins the reviewer record, the Cloud Deploy `ApproveRollout` call, and the Binary Authorization attestation in a Cloud Logging JSON shape. The ids are fake. The label on that export is Gemini Enterprise-ready. It is not integrated.

Model Armor settings in the Gemini Enterprise console do not cover an ADK agent. The registration doc says Model Armor has to be set in the agent's own code. The guard in this tree is that in-agent ceiling: a model suggestion can tighten the route, and it cannot loosen the route below the policy floor. https://docs.cloud.google.com/gemini/enterprise/docs/register-and-manage-an-adk-agent

Silence or stop in the verify step returns failure so Cloud Deploy can roll the canary back. That exit code is local. No rollout was changed here.

## Docs used

- Cloud Deploy notifications, including the approval-required message: https://docs.cloud.google.com/deploy/docs/subscribe-deploy-notifications
- Rollout approve API: https://docs.cloud.google.com/deploy/docs/api/reference/rest/v1/projects.locations.deliveryPipelines.releases.rollouts/approve
- Release resource, including `buildArtifacts`: https://docs.cloud.google.com/deploy/docs/api/reference/rest/v1/projects.locations.deliveryPipelines.releases
- Binary Authorization attestations: https://docs.cloud.google.com/binary-authorization/docs/making-attestations

The approval message has Action, Rollout, ReleaseId, RolloutId, TargetId, Location, and ProjectNumber. It has no image digest. This tree reads `buildArtifacts[].tag` from the Release. A tag with no `@sha256:` fails closed.

## AWS equivalent

AWS CodePipeline has a manual approval action. The same job for Ship Gate would be that approval, not a second scanner beside CodeBuild or ECR scanning. The exact action name and message shape for a live account are to confirm. No AWS call is made here.

## Break-glass

If the cloud control plane cannot be reached, two named people can record a local override. `SHIPGATE_BREAK_GLASS` is off. The override is audited, marked as local, and not sent to Cloud Deploy. It is not a spoken go and it does not change the ship tool.
