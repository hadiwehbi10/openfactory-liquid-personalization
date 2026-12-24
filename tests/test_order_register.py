"""Exercise the real SQLite register with temporary database files."""

import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch

from liquid_personalization_app.order_register import OrderConflict, OrderRegister
from liquid_personalization_app.work_order import RECIPE_VERSION, WorkOrder


class TestOrderRegister(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "orders with spaces.sqlite3"
        self.register = OrderRegister(self.path)
        sample = Path(__file__).resolve().parents[1] / "examples" / "LAB-001.json"
        self.order = WorkOrder.from_json(sample.read_text(encoding="utf-8"))

    def count(self):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute("SELECT COUNT(*) FROM work_orders").fetchone()[0]

    def test_receipt_survives_reopen(self):
        result = self.register.register(self.order)
        self.assertTrue(result.created)
        record = OrderRegister(self.path).get(self.order.order_id)
        self.assertEqual(record, result.record)
        self.assertEqual(record.status, "RECEIVED")
        self.assertEqual(record.recipe_version, RECIPE_VERSION)
        self.assertEqual(record.recipe, self.order.preview_recipe())
        self.assertEqual(datetime.fromisoformat(record.received_at).utcoffset(), timedelta(0))

    def test_unknown_id_does_not_create_an_order(self):
        self.assertIsNone(self.register.get("MISSING"))
        self.assertEqual(self.count(), 0)

    def test_invalid_input_creates_nothing(self):
        with self.assertRaises(TypeError):
            self.register.register(self.order.to_json())
        self.assertEqual(self.count(), 0)

    def test_normalized_retry_keeps_original_recipe_and_time(self):
        original = self.register.register(self.order)
        retry = replace(self.order, color_hex="#33aaff", label_text=" Sample 1 ")
        with patch.object(WorkOrder, "preview_recipe", side_effect=AssertionError):
            result = OrderRegister(self.path).register(retry)
        self.assertFalse(result.created)
        self.assertEqual(result.record, original.record)
        self.assertEqual(self.count(), 1)

    def test_retry_preserves_later_status(self):
        self.register.register(self.order)
        # Stand in for a future dispatcher. Registration must never reset progress.
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE work_orders SET status = 'RUNNING'")
        result = self.register.register(self.order)
        self.assertFalse(result.created)
        self.assertEqual(result.record.status, "RUNNING")

    def test_different_product_cannot_overwrite_order(self):
        saved = self.register.register(self.order).record
        for change in (dict(volume_ml=500), dict(label_text="Changed"), dict(color_hex="#123456")):
            with self.subTest(change=change), self.assertRaises(OrderConflict):
                self.register.register(replace(self.order, **change))
        self.assertEqual(self.register.get(self.order.order_id), saved)
        self.assertEqual(self.count(), 1)

    def test_different_ids_may_request_identical_products(self):
        self.register.register(self.order)
        self.assertTrue(self.register.register(replace(self.order, order_id="LAB-002")).created)
        self.assertEqual(self.count(), 2)

    def race(self, orders):
        barrier = Barrier(len(orders), timeout=10)

        def submit(order):
            barrier.wait()
            try:
                return self.register.register(order)
            except OrderConflict:
                return None

        with ThreadPoolExecutor(max_workers=len(orders)) as pool:
            return list(pool.map(submit, orders))

    def test_concurrent_retries_create_one_receipt(self):
        results = self.race([self.order] * 6)
        self.assertEqual(sum(result.created for result in results), 1)
        self.assertEqual(len({result.record for result in results}), 1)
        self.assertEqual(self.count(), 1)

    def test_concurrent_conflict_keeps_one_product(self):
        results = self.race([self.order, replace(self.order, volume_ml=500)])
        self.assertEqual(results.count(None), 1)
        winner = next(result for result in results if result is not None)
        self.assertTrue(winner.created)
        self.assertEqual(self.register.get(self.order.order_id), winner.record)
        self.assertEqual(self.count(), 1)

    def test_failed_preview_rolls_back_and_releases_lock(self):
        with patch.object(WorkOrder, "preview_recipe", side_effect=ValueError):
            with self.assertRaises(ValueError):
                self.register.register(self.order)
        self.assertEqual(self.count(), 0)
        self.assertTrue(self.register.register(self.order).created)

    def test_missing_database_surfaces_error_during_request(self):
        self.path.unlink()
        with self.assertRaises(sqlite3.OperationalError):
            self.register.register(self.order)
        self.assertFalse(self.path.exists())
