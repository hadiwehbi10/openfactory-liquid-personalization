#!/usr/bin/env bash
# Existing connectors dev container only. No deployment, database initialization,
# command requests or gateway lifecycle changes on workspace open.
set -euo pipefail
app=liquid-personalization-app
base="http://localhost/$app"
fail() { echo "Lab websites unavailable. $*" >&2; exit 1; }

for attempt in {1..30}; do
  if docker info >/dev/null 2>&1; then break; fi
  [[ $attempt != 30 ]] || fail "Docker is not ready."
  sleep 2
done

# Do not start a legacy container with writable routes on workspace open.
label=$(docker inspect -f '{{index .Config.Labels "io.openfactory.liquid.monitoring-default"}}' "$app") ||
  fail "Existing lab deployment required."
[[ $label == 1 ]] || fail "Legacy build. Deploy the reviewed monitoring build first."
settings=$(docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$app")
grep -Fxq 'STATION_MODE=real' <<< "$settings" || fail "Expected real mode."
grep -Fxq 'STATION_COMMANDS_ENABLED=false' <<< "$settings" || fail "Not configured for monitoring only."

start_existing() {
  local service
  for service in "$@"; do
    case "$(docker inspect -f '{{.State.Status}}' "$service")" in
      running) ;;
      exited|created) docker start "$service" ;;
      *) fail "Check $service." ;;
    esac
  done
}

start_existing broker fan-out-layer-nats-1 traefik-traefik-1 prometheus ksqldb-server
for service in broker ksqldb-server; do
  for attempt in {1..90}; do
    if [[ $(docker inspect -f '{{.State.Health.Status}}' "$service") == healthy ]]; then break; fi
    [[ $attempt != 90 ]] || fail "$service did not become healthy."
    sleep 2
  done
done

# Use the installed SDK in a short-lived Python process. Never start the
# gateway entrypoint. Only query asset state, using the same keys as startup.
echo "Waiting for OpenFactory queries..."
docker run --rm -i --pull=never --network factory-net --entrypoint python \
  opcua-gateway:latest -B -u - <<'PY'
import signal
import time
from openfactory.kafka import KSQLDBClient

signal.alarm(210)
db = KSQLDBClient("http://ksqldb-server:8088")
streak = 0
for attempt in range(90):
    try:
        for asset in ("ASSET_FORWARDER", "PROMETHEUS-METRICS-REGISTRY",
                      "OPCUA-COORDINATOR", "LIQUID-PERSONALIZATION-APP", "OPTA-LAB-001"):
            db.query("SELECT ID, VALUE, TYPE, TAG, TIMESTAMP FROM assets "
                     f"WHERE asset_uuid='{asset}' AND TYPE != 'Method';")
    except Exception as error:
        if attempt % 10 == 0:
            print(f"Waiting for {asset}: {str(error)[:180]}")
        streak = 0
    else:
        streak += 1
        if streak == 3:
            break
    time.sleep(2)
else:
    raise SystemExit("OpenFactory queries still unavailable. Check ksqlDB logs.")
PY

start_existing fan-out-layer-asset-router-1 asset_forwarder prometheus-metrics-registry opcua-coordinator "$app"
for attempt in {1..30}; do
  if curl -fs --max-time 3 "$base/health" >/dev/null &&
     curl -fs --max-time 3 "$base/" | grep -i 'Create product order' >/dev/null &&
     curl -fs --max-time 3 "$base/playground" | grep 'data-station-mode="real"' >/dev/null &&
     curl -fs --max-time 3 "$base/api/playground/state" | python -c '
import json, sys
state = json.load(sys.stdin)
if state.get("commands_enabled") is not False or state.get("station_mode") != "real":
    sys.exit(1)
print("Monitoring only. Reported OPTA status:", state.get("opta_availability", "UNKNOWN"))'; then
    echo "$base/"
    echo "$base/playground"
    echo "Gateways unchanged. Web readiness does not verify live equipment."
    exit 0
  fi
  sleep 2
done
fail "Check Traefik, the application and its dependencies. No gateway was started."
