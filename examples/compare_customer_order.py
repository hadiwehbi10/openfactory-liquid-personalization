"""Replay one completed customer request without dispatching it a second time."""

import asyncio
import json
import sqlite3
import sys
from contextlib import closing
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

from liquid_personalization_app.control_comparison import MODES, verified_rows
from liquid_personalization_app.mes import FillBottle
from liquid_personalization_app.recipe import LiquidRecipe
from liquid_personalization_app.work_order import WorkOrder, RECIPE_VERSION


def load_completed(path: Path, key: str | None) -> FillBottle:
    # Check the actual latest submission. Never substitute an older success.
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        row = db.execute("""
            SELECT w.*, d.station_id, e.evidence_json
            FROM work_orders w
            LEFT JOIN dispatches d USING (order_id)
            LEFT JOIN fill_events e ON e.order_id=w.order_id AND e.station_id=d.station_id
                AND e.status='COMPLETE'
            WHERE (? IS NULL OR w.order_id=?)
            ORDER BY w.received_at DESC, w.rowid DESC LIMIT 1
        """, (key, key)).fetchone()
    if not row:
        raise ValueError("No matching order. Submit a virtual fill first.")
    if row["status"] != "COMPLETE" or not row["evidence_json"]:
        raise ValueError(f"{row['order_id']} is {row['status']}. Select a completed order.")
    order = WorkOrder.from_json(row["order_json"])
    report = json.loads(row["evidence_json"])
    recipe = LiquidRecipe(**json.loads(row["recipe_json"]))
    if (order.order_id != row["order_id"] or row["station_id"] != "VIRTUAL-FILL-1"
            or report["order_id"] != order.order_id or report["station_id"] != row["station_id"]
            or report["volume_ml"] != order.volume_ml or report["at_fill_point"] is not True
            or report["fault"] is not None or report["pump_on"] is not False
            or report["belt_on"] is not False or row["recipe_version"] != RECIPE_VERSION
            or recipe != order.preview_recipe()):
        raise ValueError("Original station record or recipe does not match the request")
    return FillBottle(order, recipe, row["recipe_version"])


async def compare(job: FillBottle, folder: Path):
    from virtual_fill_demo import run_control

    order = job.order
    print(f"Virtual comparison | {order.order_id} | {order.volume_ml} mL", flush=True)
    runs = {}
    for mode in MODES:
        report, remote, local = await run_control(job, supply_bottle=True, mode=mode, compare=True)
        runs[mode] = dict(report=asdict(report), writes=dict(
            app=[list(a) for a in remote], plc=[list(a) for a in local]))
    data = dict(version=1, order=asdict(order), recipe=asdict(job.recipe),
                recipe_version=job.recipe_version, runs=runs,
                recorded_at=datetime.now(timezone.utc).isoformat())
    rows = verified_rows(order, data)
    # Publish a complete set atomically. Never expose a half-written comparison.
    with NamedTemporaryFile("w", dir=folder, delete=False, encoding="utf-8") as out:
        json.dump(data, out, allow_nan=False, indent=2)
    Path(out.name).replace(folder / (order.order_id + ".json"))
    print("Mode     Belt on   Belt off  Pump on   Pump off  Volume")
    for row in rows:
        print(f"{row['mode']:8} " + "".join(f"{x:10}" for x in row["owners"])
              + f"{row['volume']:g} mL  PASS")
    print("PASS | 3 isolated replays | original order register read-only")
    print(f"http://127.0.0.1:14027/orders/{order.order_id}")


if __name__ == "__main__":
    try:
        saved = load_completed(Path("/data/customer/virtual.sqlite3"),
                               sys.argv[1] if len(sys.argv) > 1 else None)
        asyncio.run(compare(saved, Path("/reports/comparisons")))
    except (ValueError, sqlite3.Error) as exc:
        raise SystemExit(str(exc)) from exc
