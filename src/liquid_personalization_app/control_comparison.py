"""Validate the evidence for three isolated, connected virtual station trials."""

import json
from dataclasses import asdict
from pathlib import Path

from .work_order import RECIPE_VERSION, WorkOrder

MODES = ("app", "plc", "hybrid")
# Independent acceptance criteria, never used to command the station.
EXPECTED = {
    "app": ("app", "app", "app", "app"),
    "plc": ("plc", "plc", "plc", "plc"),
    "hybrid": ("app", "plc", "app", "app"),
}
COMMANDS = (("relay_2", True), ("relay_2", False),
            ("pump_enabled", True), ("pump_enabled", False))


def command_owners(mode, target, writes):
    """Recover owners from successful writes. Reject missing, extra or reordered actions."""
    expected = {role: [] for role in ("app", "plc")}
    for owner, command in zip(EXPECTED[mode], COMMANDS, strict=True):
        expected[owner].append(list(command))
    if mode == "plc":
        expected["app"].append(["fill_request_ml", float(target)])
        expected["plc"].append(["fill_done", True])
    # JSON preserves the distinction between booleans and integer values.
    if json.dumps(writes, sort_keys=True) != json.dumps(expected, sort_keys=True):
        raise ValueError(f"{mode} controller writes do not match the expected split")
    return ["app" if list(command) in writes["app"] else "plc" for command in COMMANDS]


def verified_rows(order: WorkOrder, comparison: dict) -> list[dict]:
    """Use the same checks when publishing a comparison and displaying it."""
    if (comparison["order"] != asdict(order) or comparison["version"] != 1
            or comparison["recipe_version"] != RECIPE_VERSION
            or comparison["recipe"] != asdict(order.preview_recipe())):
        raise ValueError("Different work order or comparison format")
    runs = comparison["runs"]
    if set(runs) != set(MODES):
        raise ValueError("Expected exactly three runs")
    rows = []
    for mode in MODES:
        run = runs[mode]
        report = run["report"]
        target = order.volume_ml
        if (report["order_id"] != order.order_id or report["station_id"] != "VIRTUAL-FILL-1"
                or report["fault"] is not None or report["at_fill_point"] is not True
                or report["volume_ml"] != target or report["belt_on"] is not False
                or report["pump_on"] is not False):
            raise ValueError(f"{mode} final station report mismatch")
        expected = [("sensor_1", 0, True, False)]
        expected += [("sensor_2", v, False, v < target) for v in range(0, target + 1, 50)]
        for i, (scan, state) in enumerate(zip(report["scans"], expected, strict=True), 1):
            position, amount, belt, pump = state
            if (scan["step"] != i or scan["position"] != position
                    or scan["i2_present"] is not (position == "sensor_2")
                    or scan["volume_ml"] != amount or scan["belt_on"] is not belt
                    or scan["pump_on"] is not pump):
                raise ValueError(f"{mode} unexpected station scan {i}")
        owners = command_owners(mode, target, run["writes"])
        rows.append(dict(mode=mode, owners=owners, volume=report["volume_ml"]))
    return rows


def comparison_rows(folder: Path, order: WorkOrder):
    """Missing evidence is normal. A malformed report must never display as a pass."""
    try:
        data = json.loads((folder / (order.order_id + ".json")).read_text(encoding="utf-8"))
        return dict(rows=verified_rows(order, data), recorded=data["recorded_at"][:19])
    except FileNotFoundError:
        return None
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return []
