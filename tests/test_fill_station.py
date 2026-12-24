"""Station lifecycle and failure checks without a server or equipment."""

import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, Mock

from liquid_personalization_app.fill_station import FillReport, FillStationApp
from liquid_personalization_app.mes import Capabilities, FillBottle, dispatch
from liquid_personalization_app.order_register import OrderRegister
from liquid_personalization_app.work_order import RECIPE_VERSION, WorkOrder


class TestFillStation(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "orders.sqlite3"
        self.db = OrderRegister(self.path)
        self.order = WorkOrder.from_json(
            (Path(__file__).resolve().parents[1] / "examples/LAB-001.json").read_text("utf-8")
        )
        self.key = self.order.order_id
        self.record = self.db.register(self.order).record
        self.job = FillBottle(self.order, self.record.recipe, self.record.recipe_version)
        self.caps = Capabilities("F1", frozenset({250}), frozenset({RECIPE_VERSION}))
        self.report = FillReport(self.key, "F1", True, 250.0, False, False, None, [{"step": 1}])
        self.execute = AsyncMock(return_value=self.report)
        self.station = FillStationApp(self.caps, self.execute)

    def send(self):
        saved = dispatch(self.db, self.key, self.station)
        self.assertEqual(saved.status, "ACCEPTED")
        self.execute.assert_not_awaited()

    def test_report_requires_target_position_and_outputs_off(self):
        for changes in (dict(at_fill_point=False), dict(volume_ml=200), dict(volume_ml=300),
                        dict(pump_on=True), dict(belt_on=True), dict(fault="missing")):
            with self.subTest(changes=changes):
                self.assertEqual(replace(self.report, **changes).outcome(250), "FAULT")

    async def test_confirmed_fill_persists_and_duplicate_cannot_execute(self):
        self.send()
        result = await self.station.run(self.db)
        self.assertEqual(result.status, "COMPLETE")
        reopened = OrderRegister(self.path)
        self.assertEqual(reopened.get(self.key), result)
        history = reopened.execution_history(self.key)
        self.assertEqual([e["status"] for e in history], ["RUNNING", "COMPLETE"])
        self.assertEqual(history[-1]["evidence"]["scans"], self.report.scans)
        retry_station = Mock()
        retry_station.capabilities = self.caps
        self.assertEqual(dispatch(reopened, self.key, retry_station), result)
        retry_station.submit.assert_not_called()
        with self.assertRaises(RuntimeError):
            await self.station.run(reopened)
        self.execute.assert_awaited_once_with(self.job)

    async def test_missing_bottle_holds_slot(self):
        self.send()
        self.execute.return_value = replace(self.report, at_fill_point=False, volume_ml=0,
                                            fault="No bottle at I2")
        self.assertEqual((await self.station.run(self.db)).status, "FAULT")
        self.db.register(replace(self.order, order_id="B"))
        self.assertEqual(dispatch(self.db, "B", self.station).status, "RECEIVED")

    async def test_reject_wrong_station_before_execution(self):
        self.send()
        other = FillStationApp(replace(self.caps, station_id="F2"), self.execute)
        other.submit(self.job)
        with self.assertRaises(ValueError):
            await other.run(self.db)
        self.execute.assert_not_awaited()
        self.assertEqual(self.db.get(self.key).status, "ACCEPTED")

    async def test_unacknowledged_request_cannot_execute(self):
        self.station.submit(self.job)
        with self.assertRaises(ValueError):
            await self.station.run(self.db)
        self.execute.assert_not_awaited()

    async def test_altered_recipe_cannot_execute(self):
        self.send()
        impostor = FillStationApp(self.caps, self.execute)
        impostor.submit(replace(self.job, recipe=replace(self.job.recipe, red_ml=0)))
        with self.assertRaises(ValueError):
            await impostor.run(self.db)
        self.execute.assert_not_awaited()

    async def test_bad_feedback_cannot_confirm_completion(self):
        self.send()
        self.execute.return_value = replace(self.report, volume_ml=float("nan"))
        self.assertEqual((await self.station.run(self.db)).status, "UNKNOWN")

    async def test_unmatched_report_is_unknown(self):
        self.send()
        self.execute.return_value = replace(self.report, order_id="other")
        with self.assertRaises(ValueError):
            await self.station.run(self.db)
        self.assertEqual(self.db.get(self.key).status, "UNKNOWN")

    async def test_connection_loss_does_not_replay(self):
        self.send()
        self.execute.side_effect = ConnectionError("Lost feedback")
        with self.assertRaises(ConnectionError):
            await self.station.run(self.db)
        reopened = OrderRegister(self.path)
        self.assertEqual(dispatch(reopened, self.key, self.station).status, "UNKNOWN")
        self.execute.assert_awaited_once()

    async def test_stale_running_record_blocks_another_execution(self):
        self.send()
        self.db.record_execution(self.key, "F1", "RUNNING", {"target_ml": 250})
        reopened = OrderRegister(self.path)
        with self.assertRaises(ValueError):
            await self.station.run(reopened)
        self.execute.assert_not_awaited()
        self.assertEqual(dispatch(reopened, self.key, self.station).status, "RUNNING")

    async def test_final_state_cannot_be_rewritten(self):
        self.send()
        await self.station.run(self.db)
        with self.assertRaises(ValueError):
            self.db.record_execution(self.key, "F1", "FAULT", {})
        self.assertEqual(self.db.get(self.key).status, "COMPLETE")
