"""Offline MES tests with SQLite, independent callers and a recording station."""

import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import Mock

from liquid_personalization_app.mes import Capabilities, FillBottle, StationReply, dispatch
from liquid_personalization_app.order_register import OrderRegister
from liquid_personalization_app.work_order import RECIPE_VERSION, WorkOrder


class TestDispatch(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "orders.sqlite3"
        self.db = OrderRegister(self.path)
        sample = Path(__file__).resolve().parents[1] / "examples" / "LAB-001.json"
        self.order = WorkOrder.from_json(sample.read_text("utf-8"))
        self.key = self.order.order_id
        self.receipt = self.db.register(self.order).record
        self.station = Mock()
        self.station.capabilities = Capabilities(
            "F1", frozenset({250}), frozenset({RECIPE_VERSION})
        )
        self.station.submit.side_effect = lambda job: StationReply("F1", job.order.order_id, True)

    def send(self, key=None):
        return dispatch(self.db, key or self.key, self.station)

    def test_one_high_level_request_and_receipt_survive_reopen(self):
        saved = self.send()
        self.assertEqual(saved.status, "ACCEPTED")
        self.assertEqual(saved.station_id, "F1")
        self.assertIsNotNone(saved.dispatch_at)
        retry = dispatch(OrderRegister(self.path), self.key, self.station)
        self.assertEqual(retry, saved)
        self.assertEqual(self.db.register(self.order).record, saved)
        self.station.submit.assert_called_once_with(
            FillBottle(self.order, self.receipt.recipe, self.receipt.recipe_version)
        )

    def test_unregistered_order_never_sent(self):
        with self.assertRaises(KeyError):
            self.send("missing")
        self.station.submit.assert_not_called()

    def test_unsupported_size_and_recipe_are_not_sent(self):
        other = replace(self.order, order_id="B", volume_ml=500)
        self.db.register(other)
        self.assertEqual(self.send("B").status, "REJECTED")
        self.station.capabilities = replace(self.station.capabilities, recipe_versions=frozenset())
        self.assertEqual(self.send().status, "REJECTED")
        self.station.submit.assert_not_called()

    def test_rejected_order_does_not_block_another_order(self):
        self.station.submit.side_effect = None
        self.station.submit.return_value = StationReply("F1", self.key, False)
        self.assertEqual(self.send().status, "REJECTED")
        self.assertEqual(self.send().status, "REJECTED")
        self.station.submit.assert_called_once()
        self.db.register(replace(self.order, order_id="B"))
        self.station.submit.return_value = StationReply("F1", "B", True)
        self.assertEqual(self.send("B").status, "ACCEPTED")

    def test_unmatched_or_invalid_reply_never_confirms_acceptance(self):
        for reply in [None, StationReply("F2", self.key, True),
                      StationReply("F1", "other", False), StationReply("F1", self.key, 1)]:
            with self.subTest(reply=reply), TemporaryDirectory() as folder:
                db = OrderRegister(Path(folder) / "orders.sqlite3")
                db.register(self.order)
                self.station.submit.reset_mock()
                self.station.submit.side_effect = None
                self.station.submit.return_value = reply
                for _ in range(2):
                    self.assertEqual(dispatch(db, self.key, self.station).status, "UNKNOWN")
                self.station.submit.assert_called_once()

    def test_timeout_holds_slot_and_preserves_original_exception(self):
        self.station.submit.side_effect = TimeoutError("reply lost")
        with self.assertRaisesRegex(TimeoutError, "reply lost"):
            self.send()
        self.db = OrderRegister(self.path)
        self.assertEqual(self.send().status, "UNKNOWN")
        self.db.register(replace(self.order, order_id="B"))
        self.assertEqual(self.send("B").status, "RECEIVED")
        self.station.submit.assert_called_once()

    def test_interrupted_handoff_is_never_replayed(self):
        def interrupt(job):
            # A different connection can already see the committed reservation.
            self.assertEqual(OrderRegister(self.path).get(self.key).status, "DISPATCHING")
            raise SystemExit

        self.station.submit.side_effect = interrupt
        with self.assertRaises(SystemExit):
            self.send()
        self.db = OrderRegister(self.path)
        self.assertEqual(self.send().status, "DISPATCHING")
        self.db.register(replace(self.order, order_id="B"))
        self.assertEqual(self.send("B").status, "RECEIVED")
        self.station.submit.assert_called_once()

    def test_unrelated_or_late_acknowledgement_cannot_replace_decision(self):
        accepted = self.send()
        for station_id, status in [("F2", "REJECTED"), ("F1", "UNKNOWN"), ("F1", "COMPLETE")]:
            with self.assertRaises(ValueError):
                self.db.record_reply(self.key, station_id, status)
        self.assertEqual(self.db.get(self.key), accepted)

    def race(self, keys):
        barrier = Barrier(len(keys), timeout=10)

        def attempt(key):
            register = OrderRegister(self.path)
            barrier.wait()
            return dispatch(register, key, self.station)

        with ThreadPoolExecutor(max_workers=len(keys)) as pool:
            return list(pool.map(attempt, keys))

    def test_concurrent_retries_send_one_request(self):
        results = self.race([self.key] * 6)
        self.assertTrue(all(r.status in ("DISPATCHING", "ACCEPTED") for r in results))
        self.assertEqual(self.db.get(self.key).status, "ACCEPTED")
        self.station.submit.assert_called_once()

    def test_different_orders_compete_for_a_single_slot(self):
        self.db.register(replace(self.order, order_id="B"))
        results = self.race([self.key, "B"])
        self.assertCountEqual([r.status for r in results], ["ACCEPTED", "RECEIVED"])
        self.station.submit.assert_called_once()

    def test_upgrade_preserves_existing_receipt(self):
        # Remove only the new, empty table to reproduce the original schema.
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("DROP TABLE dispatches")
        self.db = OrderRegister(self.path)
        self.assertEqual(self.db.get(self.key), self.receipt)
        self.assertEqual(self.send().status, "ACCEPTED")
