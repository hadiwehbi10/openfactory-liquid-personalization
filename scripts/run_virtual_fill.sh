#!/usr/bin/env bash
# Copy only the required files into a disposable container with loopback networking.
set -euo pipefail
cd "$(dirname "$0")/.."
twin="$(cd ../openfactory-digital-twin && pwd)"
test -f "$twin/simulation/fill_control.py" || {
  echo "Expected the integrated virtual station in $twin" >&2
  exit 1
}
options=()
entry=examples/virtual_fill_demo.py
extra=()
if [[ ${1:-} == --compare || ${1:-} == --interruptions ]]; then
  study=$1
  shift
  options=(--user 1000:1000 -v ofa-customer-orders-v1:/data:ro -v ofa-fill-comparisons-v1:/reports)
  entry=examples/compare_customer_order.py
  extra=(examples/fill_request.yml)
  if [[ $study == --interruptions ]]; then
    entry=examples/interrupt_customer_order.py
    extra+=(examples/fill_ownership.py)
    grep -q 'target_ml=TARGET' "$twin/examples/fill_ownership.py" || {
      echo "Apply the matching digital twin update first." >&2
      exit 1
    }
  fi
fi
tar -cf - \
  src/liquid_personalization_app/{__init__,recipe,work_order,order_register,mes,fill_station,control_comparison,interruption_evidence}.py \
  examples/{virtual_fill_demo,compare_customer_order,interrupt_customer_order}.py examples/LAB-001.json \
  -C "$twin" digital_twin.py mock_values.yml "${extra[@]}" \
  examples/{opta_lab_source,station_extension,sensor_polarity}.yml \
  simulation/{__init__,bottle_line,fill_control,pump,sensor_semantics,station_opcua,virtual_station}.py |
docker run --rm -i --pull=never --network none \
  "${options[@]}" --entrypoint sh opcua-gateway:latest -ec '
    workdir=$(mktemp -d /tmp/virtual-fill.XXXXXX)
    cd "$workdir"
    tar -xf -
    touch examples/__init__.py
    export PYTHONPATH="$workdir/src:$workdir"
    exec python -B -u "$@"
  ' sh "$entry" "$@"
