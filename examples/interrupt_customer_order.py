"""Run the twin's interruption matrix with one immutable customer request."""

import asyncio
import json
import sqlite3
import sys
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

from compare_customer_order import load_completed
from liquid_personalization_app.interruption_evidence import cases, verify_matrix
from liquid_personalization_app.mes import FillBottle


async def replay(job: FillBottle, folder: Path):
    from examples.fill_ownership import FLOW, observe
    from simulation.station_opcua import ENDPOINT, build_station

    if ENDPOINT != "opc.tcp://127.0.0.1:48630/station/" or FLOW != 50:
        raise ValueError("Expected the isolated 50 mL per step station")
    order = job.order
    target = order.volume_ml
    server, config, sources = await build_station(with_order=True)
    device = config["devices"]["virtual_opta_lab"]
    if (device["uuid"] != "VIRTUAL-OPTA-LAB-001"
            or device["connector"]["server"]["uri"] != ENDPOINT):
        raise ValueError("Unexpected virtual device")
    ids = {k: v["node_id"] for k, v in device["connector"]["variables"].items()}
    print(f"Virtual interruption study | {order.order_id} | {target} mL", flush=True)
    runs = []
    async with server:
        for failure, trigger, mode in cases(target):
            if mode == "app":
                print(f"Running {failure or 'connected'} {trigger or 'baseline'}...", flush=True)
            observed = await observe(mode, sources["opta_lab"], ids, interruption=failure,
                                     cut=trigger, target_ml=target, scans=3 + target // 50)
            runs.append(dict(failure=failure, trigger=trigger, mode=mode, **asdict(observed)))
    data = dict(version=1, order=asdict(order), recipe=asdict(job.recipe),
                recipe_version=job.recipe_version, runs=runs,
                recorded_at=datetime.now(timezone.utc).isoformat())
    result = verify_matrix(order, data)
    destination = folder / (order.order_id + ".interruptions.json")
    with NamedTemporaryFile("w", dir=folder, delete=False, encoding="utf-8") as out:
        json.dump(data, out, allow_nan=False, indent=2)
    Path(out.name).replace(destination)
    print("Last observation before reset | App confirmed completion?")
    print("Session     Cut     Mode     Bottle    Belt  Pump   mL   Confirmed")
    for group in result["groups"]:
        for row in group["rows"]:
            print(f"{group['failure'] or 'connected':11} {group['trigger'] or '-':7} "
                  f"{row['mode']:8} {row['position']:9} "
                  f"{'ON' if row['belt'] else 'off':5} {'ON' if row['pump'] else 'off':5} "
                  f"{row['amount']:4g}   {'yes' if row['confirmed'] else 'no'}")
    print("15 traces verified | ON persisted until test cleanup | original register read-only")
    print(f"http://127.0.0.1:14027/orders/{order.order_id}")


if __name__ == "__main__":
    try:
        saved = load_completed(Path("/data/customer/virtual.sqlite3"),
                               sys.argv[1] if len(sys.argv) > 1 else None)
        asyncio.run(replay(saved, Path("/reports/comparisons")))
    except (ValueError, sqlite3.Error) as exc:
        raise SystemExit(str(exc)) from exc
