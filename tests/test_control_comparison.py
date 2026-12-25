"""Check order selection and integrity of comparison evidence without OPC UA."""

import json
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from examples.compare_customer_order import load_completed
from liquid_personalization_app.control_comparison import verified_rows
from liquid_personalization_app.operator_view import create_operator_site
from liquid_personalization_app.order_register import OrderRegister
from liquid_personalization_app.work_order import RECIPE_VERSION, WorkOrder


class ControlComparison(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.path = self.folder / "orders.sqlite3"
        self.reg = OrderRegister(self.path)
        self.order = WorkOrder.from_form(order_id="V-1", volume_ml="100",
                                         color="#33aaff", label_text="Test")
        self.reg.register(self.order)
        self.station = "VIRTUAL-FILL-1"
        scans = [
            dict(step=i, position=position, i2_present=i > 1, volume_ml=v,
                 belt_on=i == 1, pump_on=i in (2, 3))
            for i, (position, v) in enumerate(
                (("sensor_1", 0), ("sensor_2", 0), ("sensor_2", 50), ("sensor_2", 100)), 1)
        ]
        self.report = dict(order_id="V-1", station_id=self.station, at_fill_point=True,
                           volume_ml=100, belt_on=False, pump_on=False, fault=None, scans=scans)
        start = ["relay_2", True]
        stop = ["relay_2", False]
        pump = [["pump_enabled", True], ["pump_enabled", False]]
        history = {
            "app": dict(app=[start, stop] + pump, plc=[]),
            "plc": dict(app=[["fill_request_ml", 100.0]],
                        plc=[start, stop] + pump + [["fill_done", True]]),
            "hybrid": dict(app=[start] + pump, plc=[stop]),
        }
        self.data = dict(version=1, order=asdict(self.order), recorded_at="2026-12-24T12:00:00Z",
                         recipe_version=RECIPE_VERSION, recipe=asdict(self.order.preview_recipe()),
                         runs={k: dict(writes=v, report=self.report) for k, v in history.items()})

    def finish(self):
        self.reg.reserve_dispatch("V-1", self.station, lambda _: True)
        self.reg.record_reply("V-1", self.station, "ACCEPTED")
        self.reg.record_execution("V-1", self.station, "RUNNING", {"target_ml": 100})
        self.reg.record_execution("V-1", self.station, "COMPLETE", self.report)

    def test_read_only_and_same_saved_product(self):
        self.finish()
        before = self.path.read_bytes()
        job = load_completed(self.path, None)
        self.assertEqual(job.order, self.order)
        self.assertEqual(job.recipe, self.reg.get("V-1").recipe)
        self.assertEqual(before, self.path.read_bytes())

    def test_pending_latest_never_falls_back_silently(self):
        self.finish()
        self.reg.register(WorkOrder.from_form(order_id="V-2", volume_ml="500",
                                              color="#000000", label_text="New"))
        with self.assertRaisesRegex(ValueError, "RECEIVED"):
            load_completed(self.path, None)
        self.assertEqual(load_completed(self.path, "V-1").order, self.order)
        with self.assertRaises(ValueError):
            load_completed(self.path, "missing")

    def test_reject_unconfirmed_origin(self):
        self.report["pump_on"] = True
        self.finish()
        with self.assertRaises(ValueError):
            load_completed(self.path, "V-1")

    def test_actor_table_from_writes(self):
        rows = verified_rows(self.order, self.data)
        self.assertEqual([r["owners"] for r in rows], [
            ["app"] * 4, ["plc"] * 4, ["app", "plc", "app", "app"]])

    def test_reject_extra_commands_wrong_owner_or_missing_handshake(self):
        for mode, role in (("app", "plc"), ("hybrid", "app"), ("plc", "app")):
            data = json.loads(json.dumps(self.data))
            data["runs"][mode]["writes"][role].append(["relay_2", False])
            with self.assertRaises(ValueError):
                verified_rows(self.order, data)
        self.data["runs"]["plc"]["writes"]["plc"].pop()
        with self.assertRaises(ValueError):
            verified_rows(self.order, self.data)

    def test_reject_missing_mode_and_incorrect_intermediate_step(self):
        self.report["scans"][2]["volume_ml"] = 100
        with self.assertRaises(ValueError):
            verified_rows(self.order, self.data)
        self.report["scans"][2]["volume_ml"] = 50
        del self.data["runs"]["plc"]
        with self.assertRaises(ValueError):
            verified_rows(self.order, self.data)

    def test_operator_hides_mismatched_or_incomplete_evidence(self):
        self.finish()
        client = create_operator_site(self.path, self.folder).test_client()
        before = self.path.read_bytes()
        self.assertNotIn(b'id="ownership"', client.get("/").data)
        report = self.folder / "V-1.json"
        report.write_text(json.dumps(self.data))
        self.assertIn(b'id="ownership"', client.get("/orders/V-1").data)
        self.data["order"]["label_text"] = "Other product"
        for content in (json.dumps(self.data), "{"):
            report.write_text(content)
            page = client.get("/")
            self.assertNotIn(b'id="ownership"', page.data)
            self.assertIn(b"Comparison unavailable", page.data)
            self.assertIn(b"COMPLETE", page.data)
        self.assertEqual(before, self.path.read_bytes())
