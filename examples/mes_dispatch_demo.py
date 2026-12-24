"""Exercise the MES handoff against a recording stand-in, with no network access."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from liquid_personalization_app.mes import Capabilities, FillBottle, StationReply, dispatch
from liquid_personalization_app.order_register import OrderRegister
from liquid_personalization_app.work_order import RECIPE_VERSION, WorkOrder


class DemoStation:
    capabilities = Capabilities("DEMO-FILL-1", frozenset({250}), frozenset({RECIPE_VERSION}))

    def __init__(self):
        self.calls = []

    def submit(self, request: FillBottle) -> StationReply:
        self.calls.append(request)
        return StationReply(self.capabilities.station_id, request.order.order_id, True)


def main() -> None:
    order = WorkOrder.from_json(Path(__file__).with_name("LAB-001.json").read_text("utf-8"))
    station = DemoStation()
    with TemporaryDirectory() as folder:
        path = Path(folder) / "orders.sqlite3"
        register = OrderRegister(path)
        receipt = register.register(order).record
        print(f"{order.order_id} | {receipt.status} | {order.volume_ml} mL")
        accepted = dispatch(register, order.order_id, station)
        expected = FillBottle(order, receipt.recipe, receipt.recipe_version)
        if accepted.status != "ACCEPTED" or station.calls != [expected]:
            raise RuntimeError("Expected one matching acknowledgement")
        print(f"{order.order_id} | FillBottle | {accepted.station_id} | {accepted.status}")

        reopened = OrderRegister(path)
        if dispatch(reopened, order.order_id, station) != accepted:
            raise RuntimeError("Retry changed the saved outcome")
        print("Retry after reopening | original decision retained")
        for name, ml, expected_status in [
            ("LAB-002", 500, "REJECTED"), ("LAB-003", 250, "RECEIVED"),
        ]:
            reopened.register(replace(order, order_id=name, volume_ml=ml))
            record = dispatch(reopened, name, station)
            if record.status != expected_status:
                raise RuntimeError(f"Unexpected status for {name}")
            print(f"{name} | {ml} mL | {record.status} | {record.dispatch_note or 'station busy'}")
        if station.calls != [expected]:
            raise RuntimeError("Unexpected additional station request")
    print("MES DISPATCH: PASS | 1 request | test station only | no fill executed")


if __name__ == "__main__":
    main()
