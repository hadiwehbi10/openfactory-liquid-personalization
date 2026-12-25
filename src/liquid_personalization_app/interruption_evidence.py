"""Validate event-triggered virtual replays independently of the station code."""

import json
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from .control_comparison import MODES, command_owners
from .work_order import RECIPE_VERSION, WorkOrder


def cases(target):
    """One connected baseline and two cuts for each failure mechanism and mode."""
    dose = "50mL" if target == 100 else "100mL"
    for failure, trigger in [(None, None)] + [
        (f, t) for f in ("exit", "disconnect") for t in ("I1", dose)
    ]:
        for mode in MODES:
            yield failure, trigger, mode


def verify_run(run, target):
    mode, trigger = run["mode"], run["trigger"]
    # The last observation is one dose step beyond nominal completion.
    count = 3 + target // 50
    connected = run["failure"] is None
    cut = None if connected else {"I1": 1, "50mL": 3, "100mL": 4}[trigger]
    if run["cut_scan"] != cut or run["app_done"] is not connected:
        raise ValueError("Incorrect interruption or application confirmation")
    if run["plc_done"] is not (mode == "plc"):
        raise ValueError("Incorrect PLC completion flag")

    moving = ["sensor_1", 0, True, False]
    writes = {"app": run["remote"], "plc": run["local"]}
    if connected or mode == "plc":
        command_owners(mode, target, writes)
        expected = [moving] + [
            ["sensor_2", min(v, target), False, v < target]
            for v in range(0, target + 51, 50)
        ]
    else:
        start, stop = ["relay_2", True], ["relay_2", False]
        actions = {"app": [start], "plc": [stop] if mode == "hybrid" else []}
        if trigger == "I1":
            if mode == "app":
                expected = [moving, ["sensor_2", 0, True, False]]
                expected += [["empty", 0, True, False]] * (count - 2)
            else:
                expected = [moving] + [["sensor_2", 0, False, False]] * (count - 1)
        else:
            if mode == "app":
                actions["app"].append(stop)
            actions["app"].append(["pump_enabled", True])
            expected = [moving] + [
                ["sensor_2", v, False, True] for v in range(0, target + 51, 50)
            ]
        if json.dumps(writes) != json.dumps(actions):
            raise ValueError("Unexpected writes during interruption")
    for observed, reference in zip(run["trace"], expected, strict=True):
        position, amount, belt, pump = observed
        if (position != reference[0] or type(amount) not in (int, float)
                or amount != reference[1] or belt is not reference[2] or pump is not reference[3]):
            raise ValueError("Unexpected scan in interrupted fill")
    position, amount, belt, pump = run["trace"][-1]
    return dict(mode=mode, position=position, amount=amount, belt=belt, pump=pump,
                confirmed=run["app_done"])


def verify_matrix(order: WorkOrder, data: dict):
    if (data["version"] != 1 or data["order"] != asdict(order)
            or data["recipe"] != asdict(order.preview_recipe())
            or data["recipe_version"] != RECIPE_VERSION):
        raise ValueError("Order or recipe mismatch")
    stamp = datetime.fromisoformat(data["recorded_at"])
    groups = []
    for run, case in zip(data["runs"], cases(order.volume_ml), strict=True):
        if (run["failure"], run["trigger"], run["mode"]) != case:
            raise ValueError("Missing, repeated or out-of-order trial")
        if run["mode"] == "app":
            groups.append(dict(failure=case[0], trigger=case[1], rows=[]))
        groups[-1]["rows"].append(verify_run(run, order.volume_ml))
    return dict(groups=groups, recorded=stamp.strftime("%Y-%m-%d %H:%M:%S"))


def read_interruptions(folder: Path, order: WorkOrder):
    try:
        path = folder / (order.order_id + ".interruptions.json")
        return verify_matrix(order, json.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return None
    except (ValueError, TypeError, KeyError, AttributeError, OSError):
        return {}
