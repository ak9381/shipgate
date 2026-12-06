#!/usr/bin/env bash
# Ship Gate from any CI or a terminal: hold a release until a spoken go is bound to this artefact.
#
#   export SHIPGATE_API_URL=https://<your-gate>
#   export SHIPGATE_CI_HMAC_SECRET=...      # from your CI's secret store; never commit it
#   ship-gate/examples/shell/release-with-ship-gate.sh <service> <artefact> [wait-seconds] [-- deploy command...]
#
# Uses `shipgate` if it is installed (pipx install "git+https://github.com/ak9381/shipgate#subdirectory=ship-gate/cli"),
# else the CLI file in this checkout, else $SHIPGATE_CLI (path to shipgate.py).
#
# Approvers: with paired phones on, only a handle in CODEOWNERS at $SHIPGATE_BASE_REF (default origin/main;
# the CLI also looks in .github/ and docs/) may say go. Run it inside the repo's checkout.
#
# Exit codes are the CLI's: 0 bound to this digest, 1 setup or network error, 2 refused, 3 timed out
# while held. 4 means the artefact changed between the go and the deploy. The deploy command runs only
# after exit 0 and only if the file still has the digest it had before the gate opened.
set -euo pipefail

if [ "$#" -lt 2 ]; then
  echo "usage: $0 <service> <artefact> [wait-seconds] [-- deploy command...]" >&2
  exit 1
fi
service="$1"; artefact="$2"; shift 2
wait_s=600
if [ "$#" -gt 0 ] && [ "$1" != "--" ]; then wait_s="$1"; shift; fi
if [ "$#" -gt 0 ] && [ "$1" = "--" ]; then shift; fi

if [ ! -f "$artefact" ]; then echo "fail closed: $artefact is not a file" >&2; exit 1; fi

here="$(cd "$(dirname "$0")" && pwd)"
if [ -n "${SHIPGATE_CLI:-}" ]; then
  cli=(python3 "$SHIPGATE_CLI")
elif command -v shipgate >/dev/null 2>&1; then
  cli=(shipgate)
elif [ -f "$here/../../cli/shipgate.py" ]; then
  cli=(python3 "$here/../../cli/shipgate.py")
else
  echo "fail closed: no shipgate CLI found (install it or set SHIPGATE_CLI)" >&2
  exit 1
fi

sha() { if command -v sha256sum >/dev/null; then sha256sum "$1" | cut -d' ' -f1; else shasum -a 256 "$1" | cut -d' ' -f1; fi; }
before="$(sha "$artefact")"
echo "artefact $artefact sha256:$before"

# Exit 0 only when bound. set -e stops here on 1, 2 or 3 and nothing below runs.
"${cli[@]}" release --service "$service" --artefact "$artefact" --base-ref "${SHIPGATE_BASE_REF:-origin/main}" --wait "$wait_s"

after="$(sha "$artefact")"
if [ "$after" != "$before" ]; then
  echo "fail closed: $artefact changed after the go (was $before, now $after)" >&2
  exit 4
fi
echo "bound: sha256:$after"
if [ "$#" -gt 0 ]; then
  echo "deploying the approved bytes: $*"
  exec "$@"
fi
