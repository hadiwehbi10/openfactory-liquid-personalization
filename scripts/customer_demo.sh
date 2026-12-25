#!/usr/bin/env bash
# Local Flask site and a network-isolated station share only a demo SQLite volume.
set -euo pipefail
cd "$(dirname "$0")/.."
site=ofa-customer-web
worker=ofa-customer-twin
operator=ofa-fill-operator
volume=ofa-customer-orders-v1
reports=ofa-fill-comparisons-v1
label=io.openfactory.demo.customer
web_image=liquid-personalization-app:lab-20261102
twin_image=opcua-gateway:latest
url=http://127.0.0.1:14026/
operator_url=http://127.0.0.1:14027/

owned() {
  [[ $(docker inspect --type container -f '{{index .Config.Labels "io.openfactory.demo.customer"}}' "$1" 2>/dev/null) == v1 ]]
}
running() {
  [[ $(docker inspect --type container -f '{{.State.Running}}' "$1" 2>/dev/null) == true ]]
}
ready() {
  running "$worker" && running "$site" && running "$operator" &&
    curl -fsS --max-time 3 "$operator_url" 2>/dev/null | grep -F "Fill station" >/dev/null &&
    curl -fsS --max-time 2 "$url" 2>/dev/null | grep -F "Submit one virtual fill" >/dev/null
}

case "${1:-start}" in
  stop)
    for name in "$site" "$operator" "$worker"; do
      if owned "$name"; then docker stop -t 30 "$name"; fi
    done
    echo "Demo stopped. The order volume is retained."
    exit 0 ;;
  compare|interruptions)
    study=$1
    if (( $# > 2 )); then echo "Usage: bash scripts/customer_demo.sh $study [ORDER_ID]" >&2; exit 2; fi
    if ! owned "$operator" || ! running "$operator"; then
      echo "Start the customer demo first." >&2
      exit 1
    fi
    for name in "$volume" "$reports"; do
      test "$(docker volume inspect -f '{{index .Labels "io.openfactory.demo.customer"}}' "$name")" = v1
    done
    shift
    exec bash scripts/run_virtual_fill.sh "--$study" "$@"
    ;;
  start) ;;
  *) echo "Usage: bash scripts/customer_demo.sh [start|stop|compare|interruptions] [ORDER_ID]" >&2; exit 2 ;;
esac

if owned "$site" && owned "$worker" && owned "$operator" && ready; then
  echo "Customer site already running at $url"
  echo "Read-only operator view at $operator_url"
  exit 0
fi
for name in "$site" "$operator" "$worker"; do
  if docker container inspect "$name" >/dev/null 2>&1; then
    echo "Container $name exists. Inspect its logs before restarting." >&2
    exit 1
  fi
done
twin="$(cd ../openfactory-digital-twin && pwd)"
docker image inspect "$web_image" "$twin_image" >/dev/null
docker volume create --label "$label=v1" "$volume" >/dev/null
test "$(docker volume inspect -f '{{index .Labels "io.openfactory.demo.customer"}}' "$volume")" = v1
docker volume create --label "$label=v1" "$reports" >/dev/null
test "$(docker volume inspect -f '{{index .Labels "io.openfactory.demo.customer"}}' "$reports")" = v1
docker run --rm --pull=never --network none --user 0:0 -v "$volume:/data" -v "$reports:/reports" \
  --entrypoint sh "$web_image" -ec 'mkdir -p /data/customer /reports/comparisons && chown 1000:1000 /data/customer /reports/comparisons'

common=(--rm --pull=never --label "$label=v1" --label traefik.enable=false
        --user 1000:1000 -w /tmp -e PYTHONPATH=/tmp/src:/tmp
        --entrypoint python)
ids=()
cleanup() {
  for id in "${ids[@]}"; do
    docker logs --tail 12 "$id" 2>&1 || true
    docker rm -f "$id" >/dev/null 2>&1 || true
  done
}
trap cleanup EXIT
web_id=$(docker create "${common[@]}" -v "$volume:/data" --name "$site" --network bridge \
  -p 127.0.0.1:14026:4000 "$web_image" -B -u examples/customer_web.py)
ids+=("$web_id")
station_id=$(docker create "${common[@]}" -v "$volume:/data" --name "$worker" --network none \
  "$twin_image" -B -u examples/customer_worker.py)
ids+=("$station_id")
operator_id=$(docker create "${common[@]}" -v "$volume:/data:ro" -v "$reports:/reports:ro" \
  --name "$operator" --network bridge \
  -p 127.0.0.1:14027:4000 "$web_image" -B -u examples/operator_web.py)
ids+=("$operator_id")

pkg=src/liquid_personalization_app
tar --mode='u+rwX,go+rX' -cf - "$pkg"/{__init__,recipe,work_order,operator_view,control_comparison,interruption_evidence}.py \
  "$pkg/templates/operator.html" examples/operator_web.py | docker cp - "$operator_id:/tmp"
shared=("$pkg"/{__init__,recipe,work_order,order_register}.py)
tar --mode='u+rwX,go+rX' -cf - "${shared[@]}" "$pkg/customer.py" examples/customer_web.py \
  "$pkg"/{operator_view,control_comparison,interruption_evidence,mes}.py examples/compare_customer_order.py \
  "$pkg/templates/operator.html" tests/{test_customer_orders,test_operator_view,test_control_comparison,test_interruption_evidence}.py \
  "$pkg"/templates/{index,order_result,order_status}.html | docker cp - "$web_id:/tmp"
tar --mode='u+rwX,go+rX' -cf - "${shared[@]}" "$pkg"/{mes,fill_station}.py \
  examples/{customer_worker,virtual_fill_demo}.py \
  -C "$twin" digital_twin.py mock_values.yml \
  examples/{opta_lab_source,station_extension,sensor_polarity}.yml \
  simulation/{__init__,bottle_line,fill_control,pump,sensor_semantics,station_opcua,virtual_station}.py |
  docker cp - "$station_id:/tmp"

docker start "$station_id" >/dev/null
for attempt in {1..30}; do
  running "$station_id" || exit 1
  if docker logs "$station_id" 2>&1 | grep -F 'Virtual station ready' >/dev/null; then break; fi
  sleep 1
done
docker logs "$station_id" 2>&1 | grep -F 'Virtual station ready' >/dev/null
docker start "$web_id" "$operator_id" >/dev/null
for attempt in {1..30}; do
  if ready; then
    trap - EXIT
    echo "VIRTUAL CUSTOMER SITE READY | $url"
    echo "READ-ONLY OPERATOR VIEW | $operator_url"
    echo "Stop after completion with: bash scripts/customer_demo.sh stop"
    exit 0
  fi
  sleep 1
done
echo "Site failed its readiness check." >&2
exit 1
