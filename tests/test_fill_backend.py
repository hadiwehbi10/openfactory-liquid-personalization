"""Check capability selection and durable execution without an OPC UA client."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock

from liquid_personalization_app.fill_station import FillReport, FillStationApp
from liquid_personalization_app.mes import Capabilities, FillBottle, dispatch
from liquid_personalization_app.order_register import OrderRegister
from liquid_personalization_app.station.base import StationUnavailable
from liquid_personalization_app.station.openfactory_station import OpenFactoryStation
from liquid_personalization_app.work_order import WorkOrder


class TestFillBackend(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "orders.sqlite3"
        self.db = OrderRegister(self.path)
        source = Path(__file__).resolve().parents[1] / "examples/LAB-001.json"
        order = WorkOrder.from_json(source.read_text("utf-8"))
        self.key = order.order_id
        record = self.db.register(order).record
        self.job = FillBottle(order, record.recipe, record.recipe_version)
        self.backend = SimpleNamespace(
            capabilities=Capabilities("F1", frozenset({250}), frozenset({record.recipe_version})),
            execute=AsyncMock(return_value=FillReport(
                self.key, "F1", True, 250.0, False, False, None, [{"step": 1}]
            )),
        )

    async def test_completed_job_is_not_replayed(self):
        for db in (self.db, OrderRegister(self.path)):
            station = FillStationApp.from_backend(self.backend)
            result = await station.process_received(db, self.key)
            self.assertEqual(result.status, "COMPLETE")
        self.backend.execute.assert_awaited_once_with(self.job)

    async def test_new_worker_cannot_take_over_accepted_job(self):
        first = FillStationApp.from_backend(self.backend)
        self.assertEqual(dispatch(self.db, self.key, first).status, "ACCEPTED")
        second = FillStationApp.from_backend(self.backend)
        result = await second.process_received(OrderRegister(self.path), self.key)
        self.assertEqual(result.status, "ACCEPTED")
        self.backend.execute.assert_not_awaited()

    async def test_opta_rejects_before_any_io(self):
        backend = OpenFactoryStation(asset=object())
        station = FillStationApp.from_backend(backend)
        result = await station.process_received(self.db, self.key)
        self.assertEqual(result.status, "REJECTED")
        self.assertFalse(self.db.execution_history(self.key))
        self.assertFalse(station.submit(self.job).accepted)

    async def test_direct_opta_execution_also_refused(self):
        backend = OpenFactoryStation(asset=object())
        with self.assertRaises(StationUnavailable):
            await backend.execute(self.job)
