#!/bin/sh
# This script has not been run. It does not create a project, a service, or a secret.
# Secret values do not belong in this file. Names below are Secret Manager ids only.
# Do not pass --confirm unless a person is deploying on purpose.

if [ "${1:-}" != "--confirm" ]; then
  echo "not deployed"
  echo "Cloud Run was not called. Secrets would be read from Secret Manager, not from this file."
  exit 2
fi

if [ -z "${SHIPGATE_GCP_PROJECT:-}" ] || [ -z "${SHIPGATE_GCP_REGION:-}" ]; then
  echo "fail closed: SHIPGATE_GCP_PROJECT and SHIPGATE_GCP_REGION are required"
  exit 1
fi

echo "refusing to deploy from an unattended run"
exit 2
