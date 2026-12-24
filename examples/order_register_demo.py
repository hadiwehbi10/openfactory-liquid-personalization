"""Register LAB-001 in one process and verify it after that process exits."""

from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from multiprocessing import get_context
from pathlib import Path
from tempfile import TemporaryDirectory

from liquid_personalization_app.order_register import OrderConflict, OrderRegister
from liquid_personalization_app.work_order import WorkOrder

SAMPLE = Path(__file__).with_name("LAB-001.json")


def receive(path: Path, order: WorkOrder):
    return OrderRegister(path).register(order)


def main() -> None:
    order = WorkOrder.from_json(SAMPLE.read_text(encoding="utf-8"))
    with TemporaryDirectory() as directory:
        path = Path(directory) / "orders.sqlite3"
        # A separate writer exits before this process opens the register.
        with ProcessPoolExecutor(max_workers=1, mp_context=get_context("spawn")) as pool:
            first = pool.submit(receive, path, order).result()
        if not first.created:
            raise RuntimeError("Expected a new receipt")
        register = OrderRegister(path)
        saved = register.get(order.order_id)
        if saved != first.record or saved.status != "RECEIVED" or saved.order != order:
            raise RuntimeError("Could not recover the original receipt")
        print(f"{order.order_id} | {saved.status} | {saved.recipe.total_ml:g} mL | writer exited")
        retry = register.register(order)
        if retry.created or retry.record != saved:
            raise RuntimeError("Retry changed the receipt")
        print("Same ID and product | original receipt returned")
        try:
            register.register(replace(order, volume_ml=500))
        except OrderConflict:
            print("Same ID with 500 mL | conflict rejected")
        else:
            raise RuntimeError("Unexpected acceptance of changed volume")
        if register.get(order.order_id) != saved:
            raise RuntimeError("Conflict changed the original receipt")
    print("ORDER REGISTER: PASS | 250 mL preserved | no dispatch | temporary database removed")


if __name__ == "__main__":
    main()
