#!/usr/bin/env bash
# Copy only the required files into a disposable container with loopback networking.
set -euo pipefail
cd "$(dirname "$0")/.."
twin="$(cd ../openfactory-digital-twin && pwd)"
test -f "$twin/simulation/fill_control.py" || {
  echo "Expected the integrated virtual station in $twin" >&2
  exit 1
}
tar -cf - \
  src/liquid_personalization_app/{__init__,recipe,work_order,order_register,mes,fill_station}.py \
  examples/virtual_fill_demo.py examples/LAB-001.json \
  -C "$twin" digital_twin.py mock_values.yml \
  examples/{opta_lab_source,station_extension,sensor_polarity}.yml \
  simulation/{__init__,bottle_line,fill_control,pump,sensor_semantics,station_opcua,virtual_station}.py |
docker run --rm -i --pull=never --network none \
  --entrypoint sh opcua-gateway:latest -ec '
    workdir=$(mktemp -d /tmp/virtual-fill.XXXXXX)
    cd "$workdir"
    tar -xf -
    export PYTHONPATH="$workdir/src:$workdir"
    python -B -u examples/virtual_fill_demo.py
  '
