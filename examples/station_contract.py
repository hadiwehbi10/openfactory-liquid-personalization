"""Exercise the same worker with independent disposable order registers."""

import asyncio
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from customer_worker import process_one
from virtual_fill_demo import VirtualFillBackend
from liquid_personalization_app.order_register import OrderRegister
from liquid_personalization_app.station.openfactory_station import OpenFactoryStation
from liquid_personalization_app.work_order import WorkOrder


@dataclass(frozen=True, slots=True)
class FixtureAsset:
    """Immutable input snapshot. No OpenFactory connection or relay writes."""

    avail: str = "AVAILABLE"
    digital_input_i1: bool = True
    digital_input_i2: bool = False
    relay_2: bool = False
    relay_4: bool = False


async def main():
    order = WorkOrder.from_json(Path(__file__).with_name("LAB-001.json").read_text("utf-8"))
    opta = OpenFactoryStation(asset=FixtureAsset())
    state = opta.get_state()
    if state["sensor1_detected"] is not False or state["sensor2_detected"] is not True:
        raise RuntimeError("Unexpected active-low conversion")
    print("Same order | separate temporary registers | no lab connection")
    for label, backend, expected in (
        ("Virtual OPC UA", VirtualFillBackend(), "COMPLETE"),
        ("Virtual, no bottle", VirtualFillBackend(False), "FAULT"),
        ("Opta adapter, fake asset", opta, "REJECTED"),
    ):
        with TemporaryDirectory() as tmp:
            db = OrderRegister(Path(tmp) / "orders.sqlite3")
            db.register(order)
            if not await process_one(db, backend):
                raise RuntimeError("No dispatch attempt")
            saved = db.get(order.order_id)
            events = db.execution_history(order.order_id)
            history = [] if expected == "REJECTED" else ["RUNNING", expected]
            if (saved.status != expected or saved.order != order
                    or saved.station_id != backend.capabilities.station_id
                    or [e["status"] for e in events] != history):
                raise RuntimeError(f"{label}: unexpected receipt or execution")
            if events:
                report = events[-1]["evidence"]
                ok = expected == "COMPLETE"
                if (report["volume_ml"] != (order.volume_ml if ok else 0)
                        or report["at_fill_point"] is not ok
                        or report["belt_on"] is not False or report["pump_on"] is not False
                        or (not ok and (report["fault"] != "No bottle at I2"
                                        or any(s["pump_on"] for s in report["scans"])))):
                    raise RuntimeError(f"{label}: unexpected feedback")
            if await process_one(db, backend):
                raise RuntimeError("Repeated work")
            print(f"{label} | {saved.status} | execution events: {len(events)}")
    print("STATION CONTRACT: PASS | 3 cases | no physical commands")


if __name__ == "__main__":
    asyncio.run(main())
