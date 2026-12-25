"""Isolated, read-only inspection of the same work orders as the customer site."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from examples.customer_web import create_site
from liquid_personalization_app.operator_view import create_operator_site
from liquid_personalization_app.order_register import OrderRegister

STATION = "VIRTUAL-FILL-1"


class OperatorView(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        directory = Path(folder.name)
        self.path = directory / "virtual.sqlite3"
        self.customer = create_site(directory).test_client()
        self.register = OrderRegister(self.path)
        self.operator = create_operator_site(self.path).test_client()

    def preview(self, volume="250"):
        response = self.customer.post("/order", data={
            "color": "#33aaff", "volume_ml": volume, "label_text": "<Sample>",
        })
        self.assertEqual(response.status_code, 303)
        return response.location.rsplit("/", 1)[-1]

    def submit(self, volume="250"):
        key = self.preview(volume)
        response = self.customer.post("/submit/" + key)
        self.assertEqual(response.status_code, 303)
        return key

    def start(self):
        key = self.submit()
        self.register.reserve_dispatch(key, STATION, lambda _: True)
        self.register.record_reply(key, STATION, "ACCEPTED")
        self.register.record_execution(key, STATION, "RUNNING", {"target_ml": 250})
        return key

    def test_missing_database_is_not_created(self):
        missing = self.path.with_name("missing.sqlite3")
        app = create_operator_site(missing)
        with self.assertLogs(app.logger, "ERROR"):
            self.assertEqual(app.test_client().get("/").status_code, 503)
        self.assertFalse(missing.exists())

    def test_preview_is_private_and_only_submit_appears(self):
        key = self.preview()
        self.assertIn(b"Waiting for the first order", self.operator.get("/").data)
        self.assertEqual(self.operator.get("/orders/" + key).status_code, 404)
        self.customer.post("/submit/" + key)
        page = self.operator.get("/")
        self.assertIn(key.encode(), page.data)
        self.assertIn(b"&lt;Sample&gt;", page.data)
        self.assertIn(b"RECEIVED", page.data)
        self.assertIn(b"Unconfirmed", page.data)
        self.assertIn("no-store", page.headers["Cache-Control"])

    def test_no_command_routes_or_changes_on_reload(self):
        key = self.submit()
        before = self.path.read_bytes()
        for url in ("/", "/orders/" + key):
            self.assertEqual(self.operator.get(url).status_code, 200)
            self.assertEqual(self.operator.post(url).status_code, 405)
        for url in ("/submit/" + key, "/order", "/api/playground/conveyor/start"):
            self.assertEqual(self.operator.post(url).status_code, 404)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.register.next_received(), key)
        self.assertEqual(self.register.execution_history(key), [])

    def test_complete_matches_customer_and_stays_pinned(self):
        key = self.start()
        url = "/orders/" + key
        pending = self.operator.get(url)
        self.assertIn(b'http-equiv="refresh"', pending.data)
        self.assertIn(b'RUNNING', pending.data)
        self.assertIn(b'Unconfirmed', pending.data)
        scan = dict(step=7, position="sensor_2", i2_present=True, volume_ml=250,
                    belt_on=False, pump_on=False)
        report = dict(order_id=key, station_id=STATION, volume_ml=250, scans=[scan],
                      belt_on=False, pump_on=False, fault=None)
        self.register.record_execution(key, STATION, "COMPLETE", report)
        next_key = self.submit("100")
        self.assertIn(f'id="order-id">{next_key}<'.encode(), self.operator.get("/").data)
        page = self.operator.get(url)
        self.assertNotIn(b'http-equiv="refresh"', page.data)
        self.assertIn(f'id="order-id">{key}<'.encode(), page.data)
        self.assertIn(b'id="actual">250 mL', page.data)
        self.assertIn(b"At I2", page.data)
        self.assertIn(b"Belt Off", page.data)
        self.assertIn(b"Pump Off", page.data)
        for client in (self.customer, self.operator):
            self.assertIn(b"COMPLETE", client.get(url).data)
        self.assertEqual(self.register.next_received(), next_key)

    def test_fault_shows_actual_zero_and_distinguishes_last_scan(self):
        key = self.start()
        scan = dict(step=9, position="empty", i2_present=False, volume_ml=0,
                    belt_on=True, pump_on=False)
        self.register.record_execution(key, STATION, "FAULT", dict(
            order_id=key, station_id=STATION, volume_ml=0, belt_on=False, pump_on=False,
            fault="No bottle at I2", scans=[scan]))
        page = self.operator.get("/").data
        self.assertIn(b"No bottle at I2", page)
        self.assertIn(b'id="actual">0 mL', page)
        self.assertIn(b'Belt Off', page)
        self.assertIn(b'class="active">On', page)

    def test_unknown_does_not_imply_zero_or_off(self):
        key = self.start()
        self.register.record_execution(key, STATION, "UNKNOWN", {"error": "TimeoutError"})
        page = self.operator.get("/").data
        self.assertIn(b"UNKNOWN", page)
        self.assertIn(b"Unconfirmed", page)
        self.assertNotIn(b"Final outputs", page)
        self.assertNotIn(b"TimeoutError", page)

    def test_mismatched_report_is_hidden(self):
        key = self.start()
        self.register.record_execution(key, STATION, "FAULT", dict(
            order_id="different", station_id=STATION, volume_ml=170, scans=[]))
        page = self.operator.get("/").data
        self.assertIn(b"No matching station report", page)
        self.assertNotIn(b"170 mL", page)
