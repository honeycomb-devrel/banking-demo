#!/usr/bin/env bash
# Put the Honeycomb keys into the cluster: the Secret `honeycomb` in namespace `fakeco`. Run it on the machine that has kubectl for the cluster.
#
#   FAKECO_HONEYCOMB_INGEST_KEY=...  FAKECO_HONEYCOMB_CONFIGURATION_KEY=...  demo-system/scripts/set-honeycomb-keys.sh
#   demo-system/scripts/set-honeycomb-keys.sh --from-file /path/to/keys.env     (the same two names, NAME=value lines; the file is deleted after)
#   demo-system/scripts/set-honeycomb-keys.sh --clear                           (no keys: the collector only counts what it gets)
#
# The ingest key sends all telemetry (the collector uses it). The configuration key is optional: concierge-api uses it for the
# "View trace" links and the story markers; it needs the "Manage Markers" permission.
# The script asks Honeycomb which environment each key belongs to and refuses `trading-system-app`. It never prints a key.
set -euo pipefail
KUBECTL=${KUBECTL:-kubectl}
NS=fakeco
FORBIDDEN="trading-system-app"

if [ "${1:-}" = "--from-file" ]; then
  set -a; . "$2"; set +a
  rm -f "$2"
fi
INGEST=${FAKECO_HONEYCOMB_INGEST_KEY:-}
CONFIG=${FAKECO_HONEYCOMB_CONFIGURATION_KEY:-}
API_URL=""

# Sets ENV_NAME (the environment slug of a key) and KEY_URL (the Honeycomb region that knows it). The key goes to curl in a file, not in its arguments.
lookup() {
  local key=$1 url hdr out
  hdr=$(mktemp); chmod 600 "$hdr"; printf 'X-Honeycomb-Team: %s\n' "$key" > "$hdr"
  ENV_NAME=""; KEY_URL=""
  for url in ${HONEYCOMB_API_URL:-https://api.honeycomb.io https://api.eu1.honeycomb.io}; do
    out=$(curl -s -m 15 -H @"$hdr" "$url/1/auth" || true)
    ENV_NAME=$(printf '%s' "$out" | python3 -c 'import json, sys
try:
    print(json.load(sys.stdin)["environment"]["slug"].lower())
except Exception:
    pass')
    if [ -n "$ENV_NAME" ]; then KEY_URL=$url; break; fi
  done
  rm -f "$hdr"
  [ -n "$ENV_NAME" ]
}

check() {   # check NAME KEY: sets ENV_NAME and API_URL, or exits
  local name=$1
  lookup "$2" || { echo "Honeycomb does not accept $name (asked /1/auth in the US and the EU region). Nothing was changed." >&2; exit 1; }
  if [ "$ENV_NAME" = "$FORBIDDEN" ]; then
    echo "$name belongs to the environment $FORBIDDEN, the real application. This demo must not send there. Nothing was changed." >&2; exit 1
  fi
  if [ -n "$API_URL" ] && [ "$API_URL" != "$KEY_URL" ]; then echo "The two keys are in different Honeycomb regions. Nothing was changed." >&2; exit 1; fi
  API_URL=$KEY_URL
  echo "$name: environment '$ENV_NAME' at $KEY_URL"
}

MODE=no-key
if [ "${1:-}" != "--clear" ]; then
  [ -n "$INGEST" ] || { echo "Set FAKECO_HONEYCOMB_INGEST_KEY (and, for trace links and markers, FAKECO_HONEYCOMB_CONFIGURATION_KEY), or pass --clear." >&2; exit 1; }
  check FAKECO_HONEYCOMB_INGEST_KEY "$INGEST"; INGEST_ENV=$ENV_NAME
  if [ -n "$CONFIG" ]; then
    check FAKECO_HONEYCOMB_CONFIGURATION_KEY "$CONFIG"
    [ "$ENV_NAME" = "$INGEST_ENV" ] || { echo "The two keys belong to different environments ($INGEST_ENV and $ENV_NAME): the trace links would point at the wrong one. Nothing was changed." >&2; exit 1; }
  else
    echo "No configuration key: no 'View trace' links and no story markers."
  fi
  MODE=honeycomb
else
  INGEST=""; CONFIG=""
fi

envfile=$(mktemp); chmod 600 "$envfile"; trap 'rm -f "$envfile"' EXIT
{
  echo "COLLECTOR_CONFIG=$MODE"
  echo "HONEYCOMB_API_URL=${API_URL:-https://api.honeycomb.io}"
  echo "HONEYCOMB_INGEST_KEY=$INGEST"
  echo "HONEYCOMB_CONFIGURATION_KEY=$CONFIG"
} > "$envfile"
$KUBECTL -n $NS create secret generic honeycomb --from-env-file="$envfile" --dry-run=client -o yaml | $KUBECTL apply -f - >/dev/null
echo "Secret $NS/honeycomb written (collector configuration: $MODE)."
# the pods read the Secret when they start
if $KUBECTL -n $NS get deploy otel-collector >/dev/null 2>&1; then
  $KUBECTL -n $NS rollout restart deploy/otel-collector deploy/concierge-api >/dev/null
  $KUBECTL -n $NS rollout status deploy/otel-collector --timeout=120s
fi
