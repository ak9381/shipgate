#!/bin/sh
# Prints the Gemini Enterprise registration request and does not send it.
# Doc: https://docs.cloud.google.com/gemini/enterprise/docs/register-and-manage-an-adk-agent
# Licensing and trial quota are to confirm. No secret values belong in this file.

if [ "${1:-}" != "--confirm" ]; then
  echo "not registered"
  echo "Gemini Enterprise registration was not called."
  exit 2
fi

if [ -z "${SHIPGATE_GCP_PROJECT:-}" ] || [ -z "${SHIPGATE_GEMINI_ENTERPRISE_APP:-}" ] || [ -z "${SHIPGATE_REASONING_ENGINE:-}" ]; then
  echo "fail closed: project, app, and reasoning engine id are required"
  exit 1
fi

echo "would POST the ADK agent registration. This copy does not send it."
echo "not registered"
exit 2
