#!/bin/sh
# Prints an Agent Runtime deploy note and does not create a resource.
# Doc: https://docs.cloud.google.com/agent-builder/agent-engine/deploy
# The API resource name remains reasoningEngines. Cost of a running engine is to confirm.

if [ "${1:-}" != "--confirm" ]; then
  echo "not deployed"
  echo "Agent Runtime was not called."
  exit 2
fi

if [ -z "${SHIPGATE_GCP_PROJECT:-}" ] || [ -z "${SHIPGATE_GCP_REGION:-}" ]; then
  echo "fail closed: SHIPGATE_GCP_PROJECT and SHIPGATE_GCP_REGION are required"
  exit 1
fi

echo "would create a reasoning engine for the release agent. This copy does not send it."
echo "not deployed"
exit 2
