"""Run real MES code against a generated, isolated OPC UA twin. One bottle per trial."""

import asyncio
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory

from asyncua import Client
from digital_twin import read_yaml
from simulation.fill_control import FillController
from simulation.pump import Pump
from simulation.sensor_semantics import PresenceSensor
from simulation.station_opcua import ENDPOINT, ROOT, build_station, tick
from simulation.virtual_station import VirtualStation

from liquid_personalization_app.fill_station import FillReport, FillStationApp
from liquid_personalization_app.mes import Capabilities, FillBottle, dispatch
from liquid_personalization_app.order_register import OrderRegister
from liquid_personalization_app.work_order import RECIPE_VERSION, WorkOrder

CAPS = Capabilities("VIRTUAL-FILL-1", frozenset({100, 250, 500}), frozenset({RECIPE_VERSION}))
FLOW = 50
LOOPBACK = "opc.tcp://127.0.0.1:48630/station/"


@dataclass(frozen=True)
class VirtualFillBackend:
    """The isolated customer path always uses the app-led controller."""

    supply_bottle: bool = True
    capabilities = CAPS

    async def execute(self, job: FillBottle) -> FillReport:
        return await execute(job, supply_bottle=self.supply_bottle)


async def execute(job: FillBottle, *, supply_bottle: bool) -> FillReport:
    """The ordinary customer worker continues to execute exactly one app-led fill."""
    report, _, _ = await run_control(job, supply_bottle=supply_bottle, mode="app")
    return report


async def run_control(job: FillBottle, *, supply_bottle: bool, mode: str,
                      compare: bool = False) -> tuple[FillReport, list, list]:
    """App writes cross loopback OPC UA. Simulated PLC writes use station-side nodes."""
    if mode not in ("app", "plc", "hybrid"):
        raise ValueError("Unknown control mode")
    if ENDPOINT != LOOPBACK:
        raise ValueError("Expected the isolated twin endpoint")
    server, config, sources = await build_station(with_order=compare or mode == "plc")
    device = config["devices"]["virtual_opta_lab"]
    connector = device["connector"]
    if device["uuid"] != "VIRTUAL-OPTA-LAB-001" or connector["server"]["uri"] != LOOPBACK:
        raise ValueError("Unexpected virtual device")
    plant = VirtualStation(Pump(FLOW))
    if supply_bottle:
        plant.line.insert_bottle()
    profile = read_yaml(ROOT / "examples/sensor_polarity.yml")
    sensor = PresenceSensor(**profile["opta_lab"]["digital_input_i2"])
    target = job.order.volume_ml
    scans = []
    client = Client(LOOPBACK, timeout=5)
    client.session_timeout = 600_000
    async with server, client:
        nodes = {k: client.get_node(v["node_id"]) for k, v in connector["variables"].items()}
        for name in ("relay_2", "relay_4", "pump_enabled"):
            if await nodes[name].read_value() is not False:
                raise RuntimeError("Unexpected initial output")
        if await nodes["bottle_ml"].read_value() != 0.0:
            raise RuntimeError("Expected an empty bottle")
        if "fill_done" in nodes and (await nodes["fill_done"].read_value() is not False
                                     or await nodes["fill_request_ml"].read_value() != 0.0):
            raise RuntimeError("Expected an idle order interface")
        controller = FillController(mode, "app", nodes, sensor)
        local = FillController(mode, "plc", sources["opta_lab"], sensor)
        await controller.submit(target)
        # Let the local controller accept a PLC-led order before movement begins.
        await local.scan()
        fault = None
        # Two movement steps, one step per dose and two extra observation steps.
        for step in range(1, 5 + target // FLOW):
            await tick(plant, sources["opta_lab"])
            await local.scan()
            await controller.scan()
            present = sensor.is_detected(await nodes["digital_input_i2"].read_value())
            amount = await nodes["bottle_ml"].read_value()
            belt = await nodes["relay_2"].read_value()
            pump = await nodes["pump_enabled"].read_value()
            position = plant.line.position.value
            scans.append(dict(step=step, position=position, i2_present=present,
                              volume_ml=amount, belt_on=belt, pump_on=pump))
            # Independent plant state is an oracle for this demo, never a controller input.
            if present is not (position == "sensor_2") or amount != plant.bottle_ml:
                raise RuntimeError("OPC UA feedback disagrees with model")
            if controller.fault or local.fault:
                fault = "Controller fault"
                break
            if controller.done:
                if local.done != (mode == "plc"):
                    raise RuntimeError("Inconsistent PLC completion feedback")
                break
        else:
            fault = "No bottle at I2" if not any(s["i2_present"] for s in scans) else "Fill limit"
        if fault:
            # Preserve the trace before commanding the isolated outputs off.
            await nodes["pump_enabled"].write_value(False)
            await nodes["relay_2"].write_value(False)
            belt = await nodes["relay_2"].read_value()
            pump = await nodes["pump_enabled"].read_value()
        if not supply_bottle and ("pump_enabled", True) in controller.actions + local.actions:
            raise RuntimeError("Unexpected pump command in the missing-bottle case")
        report = FillReport(job.order.order_id, CAPS.station_id, present, amount,
                            belt, pump, fault, scans)
        return report, controller.actions, local.actions


async def trial(path: Path, order: WorkOrder, supply_bottle: bool) -> None:
    key = order.order_id
    register = OrderRegister(path)
    station = FillStationApp.from_backend(VirtualFillBackend(supply_bottle))
    initial = register.register(order)
    accepted = dispatch(register, key, station)
    if not initial.created or accepted.status != "ACCEPTED":
        raise RuntimeError("Expected a new accepted order")
    result = await station.run(register)
    reopened = OrderRegister(path)
    events = reopened.execution_history(key)
    expected = "COMPLETE" if supply_bottle else "FAULT"
    if ([e["status"] for e in events] != ["RUNNING", expected]
            or result.status != expected or result.order != order
            or any(e["station_id"] != CAPS.station_id or e["order_id"] != key for e in events)):
        raise RuntimeError(f"{key} incorrect execution history")
    report = events[-1]["evidence"]
    scans = report["scans"]
    if report["belt_on"] is not False or report["pump_on"] is not False:
        raise RuntimeError("Outputs left on")
    if supply_bottle:
        expected_trace = [("sensor_1", 0, True, False)]
        expected_trace += [("sensor_2", v, False, v < order.volume_ml)
                           for v in range(0, order.volume_ml + 1, FLOW)]
        trace = [(s["position"], s["volume_ml"], s["belt_on"], s["pump_on"]) for s in scans]
        if trace != expected_trace:
            raise RuntimeError(f"Unexpected movement or dispensing: {trace}")
    elif report["fault"] != "No bottle at I2" or any(
        s["position"] != "empty" or s["i2_present"] or s["pump_on"] or s["volume_ml"] != 0
        for s in scans
    ):
        raise RuntimeError("Missing bottle check failed")
    if reopened.register(order).created or dispatch(reopened, key, station) != result:
        raise RuntimeError("Repeated request changed the order")
    print(f"{key} | {initial.record.status} > {accepted.status} > "
          f"{events[0]['status']} > {result.status}")
    if supply_bottle:
        volumes = [str(int(s["volume_ml"])) for s in scans if s["volume_ml"] > 0]
        print(f"{key} | I1 then I2 | belt stopped | {' > '.join(volumes)} mL | pump off")
    else:
        print(f"{key} | {report['fault']} | pump never started | 0 mL | outputs off")


async def main() -> None:
    sample = Path(__file__).with_name("LAB-001.json")
    order = WorkOrder.from_json(sample.read_text(encoding="utf-8"))
    with TemporaryDirectory() as folder:
        path = Path(folder) / "orders.sqlite3"
        await trial(path, order, True)
        await trial(path, replace(order, order_id="LAB-002"), False)
    print("VIRTUAL FILL: PASS | 1 completed | 1 missing bottle | no repeat dispatch")


if __name__ == "__main__":
    asyncio.run(main())
