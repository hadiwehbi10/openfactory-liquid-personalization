"""Consume only the virtual demo queue in a container with networking disabled."""

import asyncio
import logging
import signal
from pathlib import Path

from liquid_personalization_app.fill_station import FillStationApp
from liquid_personalization_app.mes import dispatch
from liquid_personalization_app.order_register import OrderRegister
from virtual_fill_demo import CAPS, execute


async def process_one(register: OrderRegister) -> bool:
    key = register.next_received()
    if key is None:
        return False
    station = FillStationApp(CAPS, lambda job: execute(job, supply_bottle=True))
    decision = dispatch(register, key, station)
    if decision.status == "ACCEPTED":
        result = await station.run(register)
        print(key, result.status, flush=True)
    return True


async def main():
    register = OrderRegister(Path("/data/customer/virtual.sqlite3"))
    stopping = asyncio.Event()
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, stopping.set)
    print("Virtual station ready", flush=True)
    while not stopping.is_set():
        try:
            if not await process_one(register):
                await asyncio.sleep(0.5)
        except Exception:
            # A reservation or an unknown outcome must never be replayed.
            logging.exception("Station paused. Inspect the register before restarting.")
            await stopping.wait()


if __name__ == "__main__":
    asyncio.run(main())
