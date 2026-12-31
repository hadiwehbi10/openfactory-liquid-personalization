"""Offline review of the lab YAML and the unloaded PWM interface."""
import argparse
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
BASE = {
    "digital_input_i1": ("ns=0;i=50069", "DigitalInputI1", "ro"),
    "digital_input_i2": ("ns=0;i=50070", "DigitalInputI2", "ro"),
    "relay_2": ("ns=0;i=50078", "Relay2", "rw"),
    "relay_4": ("ns=0;i=50080", "Relay4", "rw"),
}
BENCH = {
    "pwm_bench_request": ("ns=1;i=61001", "ConveyorBenchRequest", "rw"),
    "pwm_bench_status": ("ns=1;i=61002", "ConveyorBenchStatus", "ro"),
}


class UniqueLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        result = super().construct_mapping(node, deep)
        if len(result) != len(node.value):
            raise ValueError("Duplicate YAML key")
        return result


def review(source, root=ROOT):
    data = yaml.load(source.read_text(), Loader=UniqueLoader)
    device = data["devices"]["opta_lab"]
    connector = device["connector"]
    if (device["uuid"] != "OPTA-LAB-001" or connector["type"] != "opcua"
            or connector["server"]["uri"] != "opc.tcp://192.168.0.50:4840"):
        raise ValueError("Unexpected lab device or endpoint")
    variables = connector["variables"]
    if set(variables) != set(BASE):
        raise ValueError("Expected the original four lab variables only")
    draft = {}
    for key, expected in BASE.items():
        item = variables[key]
        if (item["node_id"], item["tag"], item.get("access_level", "ro")) != expected:
            raise ValueError(f"Review existing mapping for {key}")
        draft[key] = dict(node_id=item["node_id"], tag=item["tag"], access_level="ro")

    header = (root / "firmware/OPCUA_Bidirectional_Test/BenchPwmIO.h").read_text()
    adapter = (root / "src/liquid_personalization_app/station/openfactory_station.py").read_text()
    # Source markers flag interface drift. Only a live browse can verify actual nodes.
    for marker in ('request[] = "ConveyorBenchRequest", status[] = "ConveyorBenchStatus"',
                   "index ? status : request", "UA_NODEID_NUMERIC(1, 61001 + index)",
                   "attr.dataType = UA_TYPES[UA_TYPES_UINT32].typeId",
                   "index ? 0 : UA_ACCESSLEVELMASK_WRITE"):
        if marker not in header:
            raise ValueError("Review BenchPwmIO.h before preparing a mapping")
    for key, (node, tag, access) in BENCH.items():
        if f'"{key}"' not in adapter:
            raise ValueError(f"Missing adapter reference for {key}")
        draft[key] = dict(node_id=node, tag=tag, access_level=access)
    return "# Inspection only. Re-browse all nodes before use. No powered loads.\n" + yaml.safe_dump(
        {"variables": draft}, sort_keys=False)


def save(text, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("x") as f:
            f.write(text)
    except FileExistsError:
        if path.is_symlink() or path.read_text() != text:
            raise ValueError(f"Preserved existing draft with different contents or link at {path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    args = parser.parse_args()
    output = ROOT / "build/scope-variables.yml.draft"
    try:
        save(review(args.source), output)
    except (OSError, KeyError, TypeError, AttributeError, ValueError, yaml.YAMLError) as exc:
        parser.error(str(exc))
    print("OFFLINE PASS | 4 lab mappings | 2 bench source references | no device connection")
    print(f"Review only | {output}")
