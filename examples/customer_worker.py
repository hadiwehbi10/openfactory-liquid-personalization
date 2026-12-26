"""Consume only the virtual demo queue in a container with networking disabled."""

import asyncio
import logging
import signal
from pathlib import Path

from liquid_personalization_app.fill_station import FillBackend, FillStationApp
from liquid_personalization_app.order_register import OrderRegister
from virtual_fill_demo import VirtualFillBackend


async def process_one(register: OrderRegister, backend: FillBackend | None = None) -> bool:
    key = register.next_received()
    if key is None:
        return False
    if backend is None:
        backend = VirtualFillBackend()
    station = FillStationApp.from_backend(backend)
    result = await station.process_received(register, key)
    if result.status == "RECEIVED":
        return False
    print(key, result.status, flush=True)
    return True


async def main():
    register = OrderRegister(Path("/data/customer/virtual.sqlite3"))
    # Explicitly virtual even if the host uses a real Playground.
    backend = VirtualFillBackend()
    stopping = asyncio.Event()
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, stopping.set)
    print("Virtual station ready", flush=True)
    while not stopping.is_set():
        try:
            if not await process_one(register, backend):
                await asyncio.sleep(0.5)
        except Exception:
            # A reservation or an unknown outcome must never be replayed.
            logging.exception("Station paused. Inspect the register before restarting.")
            await stopping.wait()


if __name__ == "__main__":
    asyncio.run(main())
