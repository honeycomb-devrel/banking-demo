#!/usr/bin/env bash
# The backend half of the Android end-to-end check, on a Linux orb (no Docker, no Kubernetes):
#
#   Postgres 17 (127.0.0.1:5432, seeded)  <-  the demo services (run-local.sh layout, ports 9000-9030, exporting)
#   otelcol-contrib (127.0.0.1:4318)      ->  $E2E_DIR/out/{traces,logs,metrics}.json   (nothing to Honeycomb)
#   nginx (0.0.0.0:30080)                 =   the web pod: /api/ -> 9000 (path kept), /otlp/ -> 4318 (prefix removed)
#
#   stack.sh setup    install postgresql, nginx, jq, otelcol-contrib and the services' venv (once per orb)
#   stack.sh up       start the four supervised services (amp orb service start) and wait until they answer
#   stack.sh clear    restart the collector with empty output files (before each check run)
#   stack.sh status   one line per part
#   stack.sh down     stop them
#
# E2E_DIR (default ~/fakeco-e2e) holds the database, the collector output and the logs.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
ANDROID_DIR=$(cd "$HERE/../.." && pwd)
SERVICES_DIR=$(cd "$ANDROID_DIR/../services" && pwd)
export E2E_DIR=${E2E_DIR:-$HOME/fakeco-e2e}
PG_BIN=${PG_BIN:-$( (ls -d /usr/lib/postgresql/*/bin 2>/dev/null || true) | sort -V | tail -1)}
OTELCOL_VERSION=0.165.0
OTELCOL=$E2E_DIR/bin/otelcol-contrib
APK=$ANDROID_DIR/app/build/outputs/apk/debug/app-debug.apk
PY=$SERVICES_DIR/.venv/bin/python
SELF=$HERE/stack.sh
NAMES=(fakeco-e2e-postgres fakeco-e2e-collector fakeco-e2e-backend fakeco-e2e-proxy)
mkdir -p "$E2E_DIR"/{out,run,bin}

wait_for() {  # wait_for <what> <seconds> <command...>
  local what=$1 secs=$2; shift 2
  for _ in $(seq "$secs"); do "$@" >/dev/null 2>&1 && { echo "$what up"; return 0; }; sleep 1; done
  echo "$what did not come up in ${secs}s"; return 1
}
pg_up() { "$PG_BIN/pg_isready" -q -h 127.0.0.1 -p 5432; }
collector_up() { [ "$(curl -s -o /dev/null -w '%{http_code}' -X POST -H 'content-type: application/json' -d '{}' http://127.0.0.1:4318/v1/traces)" = 200 ]; }
api_up() { curl -sf http://127.0.0.1:9000/healthz; }
proxy_up() { curl -sf http://127.0.0.1:30080/healthz && [ "$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:30080/api/config)" = 200 ]; }
svc() { amp orb service start "$1" --cwd "$E2E_DIR" --command "$SELF $2" >/dev/null; }

case ${1:-} in
setup)
  need=()
  [ -n "$PG_BIN" ] || need+=(postgresql)
  [ -x /usr/sbin/nginx ] || need+=(nginx-light)
  command -v jq >/dev/null || need+=(jq)
  if [ ${#need[@]} -gt 0 ]; then
    sudo apt-get update -qq
    sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "${need[@]}" >/dev/null
  fi
  PG_BIN=$(ls -d /usr/lib/postgresql/*/bin | sort -V | tail -1)
  if [ ! -x "$OTELCOL" ]; then
    curl -sSLf "https://github.com/open-telemetry/opentelemetry-collector-releases/releases/download/v$OTELCOL_VERSION/otelcol-contrib_${OTELCOL_VERSION}_linux_amd64.tar.gz" \
      | tar -xz -C "$E2E_DIR/bin" otelcol-contrib
  fi
  if [ ! -x "$PY" ]; then python3 -m venv "$SERVICES_DIR/.venv"; fi
  "$PY" -m pip install -q -r "$SERVICES_DIR/requirements.txt"
  echo "setup done: $("$OTELCOL" --version), $("$PG_BIN/postgres" --version), $(/usr/sbin/nginx -v 2>&1)"
  ;;
up)
  svc fakeco-e2e-collector run-collector
  svc fakeco-e2e-postgres run-postgres
  wait_for postgres 60 pg_up
  "$PG_BIN/psql" -h 127.0.0.1 -U fakeco -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname='fakeco'" | grep -q 1 \
    || "$PG_BIN/createdb" -h 127.0.0.1 -U fakeco fakeco
  (cd "$SERVICES_DIR" && "$PY" -m fakeco.seed)
  svc fakeco-e2e-backend run-backend
  svc fakeco-e2e-proxy run-proxy
  wait_for collector 60 collector_up
  wait_for concierge-api 120 api_up
  wait_for proxy 30 proxy_up
  ;;
clear)
  amp orb service stop fakeco-e2e-collector >/dev/null 2>&1 || true
  rm -f "$E2E_DIR"/out/{traces,logs,metrics}.json
  : > "$E2E_DIR/out/nginx-access.log"
  svc fakeco-e2e-collector run-collector
  wait_for collector 60 collector_up
  ;;
status)
  for n in "${NAMES[@]}"; do printf '%-22s ' "$n"; amp orb service status "$n" 2>&1 | grep -m1 -iE 'state|status|running|stopped' || echo '?'; done
  pg_up && echo "postgres: ready" || echo "postgres: down"
  collector_up && echo "collector: ready" || echo "collector: down"
  api_up >/dev/null && echo "concierge-api: ready" || echo "concierge-api: down"
  proxy_up >/dev/null && echo "proxy :30080: ready" || echo "proxy :30080: down"
  ;;
down)
  for n in "${NAMES[@]}"; do amp orb service stop "$n" >/dev/null 2>&1 || true; done
  echo stopped
  ;;

# ---- the service commands (run by amp orb service start, in the foreground)
run-postgres)
  if [ ! -s "$E2E_DIR/pg/PG_VERSION" ]; then
    "$PG_BIN/initdb" -D "$E2E_DIR/pg" -U fakeco --auth=trust >/dev/null
  fi
  mkdir -p "$E2E_DIR/run/pg"
  exec "$PG_BIN/postgres" -D "$E2E_DIR/pg" -h 127.0.0.1 -p 5432 -k "$E2E_DIR/run/pg"
  ;;
run-collector)
  exec "$OTELCOL" --config "$HERE/collector.yaml"
  ;;
run-backend)
  # demo-system/scripts/run-local.sh, but exporting: it unsets FAKECO_EXPORT, which turns the exporters off.
  cd "$SERVICES_DIR"
  export FAKECO_LOCAL=1 FAKECO_EXPORT=1 OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318
  export DATABASE_URL=postgresql://fakeco:fakeco@127.0.0.1:5432/fakeco
  trap 'kill 0' EXIT
  for s in $("$PY" -c "from fakeco import config; print(' '.join(config.SERVICES))"); do
    "$PY" -m fakeco.run "$s" 2>&1 | sed -u "s/^/[$s] /" &
  done
  wait
  ;;
run-proxy)
  mkdir -p "$E2E_DIR/run"
  sed -e "s|@E2E_DIR@|$E2E_DIR|g" -e "s|@APK@|$APK|g" "$HERE/nginx.conf" > "$E2E_DIR/run/nginx.conf"
  exec /usr/sbin/nginx -e "$E2E_DIR/out/nginx-error.log" -c "$E2E_DIR/run/nginx.conf" -p "$E2E_DIR/run"
  ;;
*)
  sed -n '2,15p' "$0"; exit 2 ;;
esac
