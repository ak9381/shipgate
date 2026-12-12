#!/usr/bin/env bash
# Cloud Run canary for the Cloud Build release (chai-shop-release.yaml). Two modes:
#
#   deploy  note the revision serving now, deploy a NEW revision with no traffic labelled with the
#           digest, check it serves that digest at /version, give it 10 percent (the canary), then send
#           Ship Gate a signed fleet report.
#   follow  poll GET /api/v1/gates/{id}/rollout and move Cloud Run traffic to match what the person
#           says (serve, freeze, wait, roll_back), probe checkout on the new and the previous revision
#           and send a signed health report each round. Fail safe: an unknown action, a different
#           digest or repeated errors put all traffic on the previous revision.
#
# This is the deploy and follow jobs of the Chai Shop GitHub workflow (.github/workflows/release.yml
# in github.com/ak9381/chai-shop), moved into one file so Cloud Build steps can call it. The logic is
# the same; only GitHub's "::warning::" log syntax and job outputs changed (outputs are files in $SG_DIR).
#
# Needs: gcloud, curl, jq, python3 (HMAC signing), awk; a missing one fails closed. Env: SHIPGATE_API_URL, SHIPGATE_CI_HMAC_SECRET (the signing
# key; never printed, never on a command line), optional SHIPGATE_TEAM_ID, GCP_PROJECT, GCP_REGION,
# RUN_SERVICE, SG_DIR (default /workspace/sg) holding gate_id, bound, image_ref and the hex digest.
set -uo pipefail
mode="${1:-}"
SG_DIR="${SG_DIR:-/workspace/sg}"
SG_URL="${SHIPGATE_API_URL:-}"
SG_KEY="${SHIPGATE_CI_HMAC_SECRET:-}"
unset SHIPGATE_CI_HMAC_SECRET
SG_TEAM="${SHIPGATE_TEAM_ID:-}"
FLEET_REPORT="${SHIPGATE_FLEET_REPORT:-1}"
HEALTH_PROBE="${SHIPGATE_HEALTH_PROBE:-1}"
read_state() { cat "$SG_DIR/$1" 2>/dev/null || true; }
MISSING=""
for tool in gcloud curl jq python3 awk; do command -v "$tool" >/dev/null 2>&1 || MISSING="$MISSING $tool"; done
[ -z "$MISSING" ] || echo "error: missing tools:${MISSING}. Signed reports and health probes cannot run."
# Calls to the service carry an identity token, so a service that needs auth (run.invoker) still answers.
# With no token (a service that allows unauthenticated calls) the header is left out.
AUTH=() AUTH_AT=0
refresh_auth() { # once at start, then every 30 minutes (tokens live an hour)
  local now svc tok
  now="$(date +%s)"
  [ $((now - AUTH_AT)) -lt 1800 ] && return 0
  svc="$(gcloud run services describe "$RUN_SERVICE" --project "$GCP_PROJECT" --region "$GCP_REGION" --format='value(status.url)' 2>/dev/null || true)"
  tok=""
  [ -n "$svc" ] && tok="$(gcloud auth print-identity-token --audiences="$svc" 2>/dev/null || true)"
  if [ -n "$tok" ]; then AUTH=(-H "authorization: Bearer ${tok}"); else AUTH=(); echo "note: no identity token; calling the service without one"; fi
  AUTH_AT="$now"
}
GATE="$(read_state gate_id)"
BOUND="$(read_state bound)"
NEW="$(read_state new_revision)"
NEW_URL="$(read_state new_url)"
SERVED="$(read_state served)"
PREV="$(read_state previous_revision)"
POLL_SECONDS="${POLL_SECONDS:-10}"
gc() { gcloud run services "$@" "$RUN_SERVICE" --project "$GCP_PROJECT" --region "$GCP_REGION" --quiet; }
live_percent() {
  gc describe --format=json | jq -r --arg r "$NEW" '[.status.traffic[]? | select(.revisionName == $r) | (.percent // 0)] | add // 0 | floor'
}
sg_post() { # $1 = path under the gate, $2 = JSON body. Signed; prints the body, then the HTTP code.
  local body="$2" sig resp
  # The key goes to python3 through its environment only: never on a command line, never printed.
  # Same signature as ci_release_gate.sign: "sha256=" + HMAC-SHA256 hex of the raw body, key stripped.
  sig="$(printf '%s' "$body" | SG_KEY="$SG_KEY" python3 -c 'import hashlib, hmac, os, sys; print("sha256=" + hmac.new(os.environ["SG_KEY"].strip().encode(), sys.stdin.buffer.read(), hashlib.sha256).hexdigest())' 2>/dev/null)"
  case "$sig" in sha256=????????????????????????????????????????????????????????????????) ;;
    *) echo "error: could not sign the report (python3 or the key is missing); not sent" >&2; printf '\n000'; return 0 ;; esac
  local headers=(-H "content-type: application/json" -H "x-shipgate-signature: ${sig}")
  if [ -n "${SG_TEAM:-}" ]; then headers+=(-H "x-shipgate-team: ${SG_TEAM}"); fi
  resp="$(curl -sS -m 30 -o - -w '\n%{http_code}' -X POST "${headers[@]}" --data-binary "$body" \
    "${SG_URL%/}/api/v1/gates/${GATE}/$1" 2>/dev/null)" || resp=$'\n000'
  printf '%s' "$resp"
}
report_fleet() { # same signed snapshot as the deploy job; a failure is a warning, never a traffic move
  local percent served body resp code
  [ "${FLEET_REPORT:-1}" = "0" ] && return 0
  if [ -z "${SG_KEY:-}" ]; then echo "warning: fleet report skipped: no signing key"; return 1; fi
  percent="$(live_percent)" || { echo "warning: fleet report skipped: could not read Cloud Run traffic"; return 1; }
  case "$percent" in ''|*[!0-9]*) echo "warning: fleet report skipped: traffic '$percent' is not a number"; return 1 ;; esac
  served="$(curl -fsS -m 15 "${AUTH[@]}" "${NEW_URL}/version" 2>/dev/null | jq -r '.digest // empty' 2>/dev/null || true)"
  if [ -z "$served" ]; then
    served="$SERVED"
    echo "note: ${NEW}/version not readable now; reporting the digest the deploy job read from it"
  fi
  body="$(jq -nc --arg n "$NEW" --arg d "$served" --argjson p "$percent" \
    '{source: "cloud-run", targets: [{name: $n, digest: $d, percent: $p}]}')"
  resp="$(sg_post fleet/report "$body")"
  code="${resp##*$'\n'}"
  resp="${resp%$'\n'*}"
  if [ "$code" != "200" ]; then
    echo "warning: fleet report refused (HTTP ${code}): $(jq -r '.detail // empty' <<<"$resp" 2>/dev/null | head -c 200)"
    return 1
  fi
  echo "fleet report: ${NEW} at ${percent} percent; widen guard: $(jq -r '.widen_refusal // "clear"' <<<"$resp")"
}

if [ "$mode" = "deploy" ]; then
  [ -z "$MISSING" ] || { echo "fail closed: missing${MISSING}; nothing deployed"; exit 1; }
  set -e
  HEX="$(read_state hex)"
  REF="$(read_state image_ref)"
  if [ -z "$HEX" ] || [ -z "$REF" ] || [ "sha256:$HEX" != "sha256:${BOUND#sha256:}" ]; then
    echo "fail closed: no approved image, or it is not the bound digest"; exit 1
  fi
  # Note the revision serving now (the one we fall back to).
  gcloud run services describe "$RUN_SERVICE" --project "$GCP_PROJECT" --region "$GCP_REGION" --format=json > "$SG_DIR/svc.json"
  PREV="$(jq -r '[.status.traffic[] | select(.percent != null and .percent > 0)] | max_by(.percent) | .revisionName // empty' "$SG_DIR/svc.json")"
  if [ -z "$PREV" ]; then
    echo "fail closed: no revision is serving ${RUN_SERVICE} yet. Do the first deploy of main by hand."; exit 1
  fi
  echo "$PREV" > "$SG_DIR/previous_revision"
  echo "Serving now: $PREV"
  refresh_auth
  # Deploy a new revision with no traffic, labelled with the digest.
  tag="c-${HEX:0:12}"
  # A re-run of the same digest: free the tag from the older revision first.
  if jq -e --arg t "$tag" '.status.traffic[] | select(.tag == $t)' "$SG_DIR/svc.json" > /dev/null; then
    gcloud run services update-traffic "$RUN_SERVICE" --project "$GCP_PROJECT" --region "$GCP_REGION" --remove-tags "$tag"
  fi
  # Label values are capped at 63 characters, so the label holds the first 32 hex characters.
  suffix=()
  [ -n "${BUILD_ID:-}" ] && suffix=(--revision-suffix "b-${BUILD_ID:0:8}")
  gcloud run deploy "$RUN_SERVICE" --project "$GCP_PROJECT" --region "$GCP_REGION" \
    --image "$REF" --no-traffic --tag "$tag" "${suffix[@]}" \
    --update-labels "shipgate-digest=${HEX:0:32}" --quiet
  NEW="$(gcloud run services describe "$RUN_SERVICE" --project "$GCP_PROJECT" --region "$GCP_REGION" --format='value(status.latestCreatedRevisionName)')"
  NEW_URL="$(gcloud run services describe "$RUN_SERVICE" --project "$GCP_PROJECT" --region "$GCP_REGION" --format=json | jq -r --arg t "$tag" '.status.traffic[] | select(.tag == $t) | .url')"
  echo "$NEW" > "$SG_DIR/new_revision"
  echo "$NEW_URL" > "$SG_DIR/new_url"
  echo "New revision $NEW at $NEW_URL (0 percent)"
  # Check the new revision serves the approved digest.
  got="$(curl -fsS -m 30 --retry 3 "${AUTH[@]}" "$NEW_URL/version" | jq -r .digest)"
  if [ "$got" != "sha256:${HEX}" ]; then
    echo "fail closed: the new revision reports '$got', not sha256:${HEX}. No traffic moved."; exit 1
  fi
  SERVED="$got"
  echo "$SERVED" > "$SG_DIR/served"
  echo "The new revision serves sha256:${HEX}."
  # Canary: 10 percent to the new revision.
  gcloud run services update-traffic "$RUN_SERVICE" --project "$GCP_PROJECT" --region "$GCP_REGION" \
    --to-revisions "${NEW}=10,${PREV}=90"
  echo "Cloud Run: ${NEW} 10 percent, ${PREV} 90 percent"
  # A failed report does not undo the canary: the gate then has no fleet, and the follow step still decides.
  set +e
  report_fleet || true
  exit 0
fi
[ "$mode" = "follow" ] || { echo "usage: $0 deploy|follow"; exit 1; }
FOLLOW_MINUTES="${FOLLOW_MINUTES:-20}"
PROBE_ITEMS="masala ginger elaichi kashmiri lemon" # one checkout of each menu item per round
PROBE_ROUNDS=3                                      # error rate over the last 3 rounds (~30 s)
PREV_URL=""
probe_setup() { # tag the previous revision "stable" so it has its own URL; never moves traffic
  [ "$HEALTH_PROBE" = "1" ] || { echo "WARNING: health probe off (SHIPGATE_HEALTH_PROBE=0): an error spike will not page the phone"; return 1; }
  if [ -z "${SG_KEY:-}" ] || [ -z "$NEW_URL" ]; then echo "warning: health probe off: no signing key or no URL for ${NEW}"; return 1; fi
  gc update-traffic --update-tags "stable=${PREV}" >/dev/null 2>&1 || { echo "warning: health probe off: could not tag ${PREV}"; return 1; }
  PREV_URL="$(gc describe --format=json | jq -r '.status.traffic[]? | select(.tag == "stable") | .url // empty' | head -1)"
  [ -n "$PREV_URL" ] || { echo "warning: health probe off: no URL for the stable tag"; return 1; }
  echo "health probe: checkout on ${NEW} (${NEW_URL}) vs ${PREV} (${PREV_URL}), every ${POLL_SECONDS} s"
}
probe_round() { # $1 = base URL. Prints "<ok> <failed>". Any non-2xx or no answer is a failure.
  local ok=0 bad=0 item code
  for item in $PROBE_ITEMS; do
    code="$(curl -sS -o /dev/null -m 10 -w '%{http_code}' -X POST "${AUTH[@]}" -H 'content-type: application/json' \
      --data "{\"lines\":[{\"id\":\"${item}\",\"qty\":1}],\"card\":\"visa\"}" "${1%/}/api/checkout" 2>/dev/null)" || code=000
    case "$code" in 2??) ok=$((ok + 1)) ;; *) bad=$((bad + 1)) ;; esac
  done
  echo "$ok $bad"
}
NEW_ROUNDS=() PREV_ROUNDS=()
sum_rounds() { local ok=0 bad=0 r; for r in "$@"; do set -- $r; ok=$((ok + $1)); bad=$((bad + $2)); done; echo "$ok $bad"; }
HEALTH_FAILS=0
health_failed() { # $1 = why. Loud; returns 1 after 3 rounds in a row (~30 s) so the caller rolls back.
  HEALTH_FAILS=$((HEALTH_FAILS + 1))
  echo "ERROR: health not reported (${HEALTH_FAILS} of 3): $1"
  [ "$HEALTH_FAILS" -lt 3 ]
}
report_health() { # probe both revisions, then a signed report; a probe problem never reports healthy
  [ -n "$PREV_URL" ] || return 0
  NEW_ROUNDS+=("$(probe_round "$NEW_URL")"); PREV_ROUNDS+=("$(probe_round "$PREV_URL")")
  [ "${#NEW_ROUNDS[@]}" -gt "$PROBE_ROUNDS" ] && NEW_ROUNDS=("${NEW_ROUNDS[@]:1}") && PREV_ROUNDS=("${PREV_ROUNDS[@]:1}")
  local n p n_ok n_bad p_ok p_bad body resp code rate base
  read -r n_ok n_bad <<<"$(sum_rounds "${NEW_ROUNDS[@]}")"
  read -r p_ok p_bad <<<"$(sum_rounds "${PREV_ROUNDS[@]}")"
  if [ "$p_ok" -eq 0 ]; then
    health_failed "the previous revision answered no checkout in the window, so the probe itself is broken"
    return
  fi
  rate="$(awk -v b="$n_bad" -v o="$n_ok" 'BEGIN { printf "%.4f", b / (b + o) }')"
  base="$(awk -v b="$p_bad" -v o="$p_ok" 'BEGIN { printf "%.4f", b / (b + o) }')"
  body="$(jq -nc --argjson e "$rate" --argjson b "$base" --argjson w "$(( ${#NEW_ROUNDS[@]} * POLL_SECONDS ))" \
    --argjson no "$n_ok" --argjson nb "$n_bad" --argjson po "$p_ok" --argjson pb "$p_bad" --arg nr "$NEW" --arg pr "$PREV" \
    '{error_rate: $e, baseline_error_rate: $b, source: "chai-shop-checkout-probe", window_s: $w,
      samples: {new: {revision: $nr, ok: $no, failed: $nb}, previous: {revision: $pr, ok: $po, failed: $pb}}}')"
  resp="$(sg_post rollout/health "$body")"
  code="${resp##*$'\n'}"
  resp="${resp%$'\n'*}"
  if [ "$code" != "200" ]; then
    health_failed "report refused (HTTP ${code}): $(jq -r '.detail // empty' <<<"$resp" 2>/dev/null | head -c 200)"
    return
  fi
  HEALTH_FAILS=0
  echo "$(date -u +%H:%M:%S) health: ${NEW} ${n_bad} of $((n_ok + n_bad)) checkouts failed, ${PREV} ${p_bad} of $((p_ok + p_bad)) -> $(jq -r 'if .spike then "error spike: Ship Gate pages the phone (silence rolls back)" else "steady" end' <<<"$resp")"
}
set_new() { # $1 = percent for the new revision; the previous revision gets the rest
  local p="$1"
  if [ "$p" -ge 100 ]; then gc update-traffic --to-revisions "${NEW}=100"
  elif [ "$p" -le 0 ]; then gc update-traffic --to-revisions "${PREV}=100"
  else gc update-traffic --to-revisions "${NEW}=${p},${PREV}=$((100 - p))"; fi
}
back_to_previous() { # fail safe
  echo "fail safe: $1. Cloud Run: ${PREV} 100 percent, ${NEW} 0 percent."
  for _ in 1 2 3; do
    if set_new 0; then report_fleet || true; return 0; fi
    sleep 5
  done
  echo "error: could not move traffic back to ${PREV}; do it by hand: gcloud run services update-traffic ${RUN_SERVICE} --region ${GCP_REGION} --to-revisions ${PREV}=100"
  return 1
}
if [ -z "$GATE" ] || [ -z "$NEW" ] || [ -z "$PREV" ] || [ -z "$SG_URL" ]; then
  back_to_previous "missing gate, revision or gate URL"; exit 1
fi
minutes="${FOLLOW_MINUTES:-20}"
case "$minutes" in ''|*[!0-9]*) minutes=20 ;; esac
[ "$minutes" -gt 35 ] && minutes=35 # leaves 10 minutes of the 45 minute step timeout for a rollback
deadline=$(( $(date +%s) + minutes * 60 ))
applied="$(live_percent)" || applied=""
case "$applied" in ''|*[!0-9]*) back_to_previous "could not read Cloud Run traffic"; exit 1 ;; esac
refresh_auth
if [ "$HEALTH_PROBE" = "1" ] && { [ -n "$MISSING" ] || ! probe_setup; }; then
  back_to_previous "no health probe, so an error spike could not page the phone"; exit 1
fi
[ "$HEALTH_PROBE" = "1" ] || probe_setup || true
fails=0
last=""
echo "Following gate ${GATE} for up to ${minutes} min. Now: ${NEW} ${applied} percent, ${PREV} $((100 - applied)) percent."
while [ "$(date +%s)" -lt "$deadline" ]; do
  sleep "$POLL_SECONDS"
  refresh_auth
  if ! state="$(curl -fsS -m 20 "${SG_URL%/}/api/v1/gates/${GATE}/rollout")" || ! jq -e 'type == "object"' >/dev/null 2>&1 <<<"$state"; then
    fails=$((fails + 1))
    echo "rollout state not readable (${fails} of 3)"
    if [ "$fails" -ge 3 ]; then back_to_previous "the rollout state could not be read 3 times in a row"; exit 1; fi
    continue
  fi
  fails=0
  action="$(jq -r '.action // ""' <<<"$state")"
  percent="$(jq -r '(.percent // 0) | floor' <<<"$state")"
  digest="$(jq -r '.approved_digest // ""' <<<"$state")"
  refusal="$(jq -r '.widen_refusal // ""' <<<"$state")"
  now="${action} ${percent} ${refusal}"
  if [ "$now" != "$last" ]; then
    echo "$(date -u +%H:%M:%S) gate: action ${action}, ${percent} percent$( [ -n "$refusal" ] && printf '; widen waits: %s' "$refusal")"
    last="$now"
  fi
  if [ "${digest#sha256:}" != "${BOUND#sha256:}" ]; then
    back_to_previous "the gate's approved digest is not the one this run deployed"; exit 1
  fi
  case "$percent" in ''|*[!0-9]*) back_to_previous "the gate sent a percent that is not a number"; exit 1 ;; esac
  case "$action" in
    serve) want="$percent"; [ "$want" -gt 100 ] && want=100 ;;
    freeze) want="$applied" ;;
    wait) want=0 ;;
    roll_back) want=0 ;;
    *) back_to_previous "the gate sent an action this job does not know ('${action}')"; exit 1 ;;
  esac
  if [ "$want" != "$applied" ]; then
    echo "$(date -u +%H:%M:%S) gate ${action} -> Cloud Run: ${NEW} ${want} percent, ${PREV} $((100 - want)) percent"
    if ! set_new "$want"; then back_to_previous "gcloud could not set traffic"; exit 1; fi
    applied="$want"
    report_fleet || true
  fi
  if [ "$action" = "roll_back" ]; then echo "Rolled back by the gate. ${PREV} serves 100 percent. Done."; exit 0; fi
  if [ "$action" = "serve" ] && [ "$applied" -ge 100 ]; then echo "Fully rolled out: ${NEW} 100 percent. Done."; exit 0; fi
  if [ "$action" = "serve" ] || [ "$action" = "freeze" ]; then
    report_health || { back_to_previous "canary health could not be reported 3 rounds in a row" || exit 1; exit 1; }
  fi
done
echo "warning: no widen to 100 percent within ${minutes} min"
back_to_previous "no widen to 100 percent within ${minutes} min" || exit 1
exit 0
