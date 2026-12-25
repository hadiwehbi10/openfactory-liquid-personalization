"""Customer flow tests with a fresh register and no station or network."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from flask import Flask

from examples.customer_web import create_site
from liquid_personalization_app.customer import install_customer_routes
from liquid_personalization_app.order_register import OrderRegister

PRODUCT = dict(color="#33aaff", volume_ml="250", label_text="Sample 1")
COOKIE = "ofa_virtual_customer"


class CustomerOrders(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.app = create_site(self.folder)
        self.app.testing = True
        self.client = self.app.test_client()
        self.register = OrderRegister(self.folder / "virtual.sqlite3")

    def preview(self, **changes):
        result = self.client.post("/order", data={**PRODUCT, **changes})
        self.assertEqual(result.status_code, 303)
        self.assertTrue(result.location.startswith("/preview/V-"))
        return result.location.split("/")[-1]

    def submit(self, key):
        response = self.client.post("/submit/" + key)
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.location, "/orders/" + key)

    def test_default_customer_routes_only_preview(self):
        app = Flask("liquid_personalization_app")
        install_customer_routes(app)
        client = app.test_client()
        result = client.post("/order", data=PRODUCT)
        self.assertEqual(result.status_code, 200)
        self.assertNotIn(b"Submit virtual fill", result.data)
        self.assertEqual(client.post("/submit/V-123").status_code, 404)
        self.assertEqual(client.get("/orders/V-123").status_code, 404)
        self.assertEqual(self.client.get("/playground").status_code, 404)

    def test_preview_refresh_and_get_do_not_queue(self):
        key = self.preview(label_text="<b>Sample</b>")
        for _ in range(2):
            result = self.client.get("/preview/" + key)
            self.assertIn(b"21.43", result.data)
            self.assertIn(b"&lt;b&gt;Sample&lt;/b&gt;", result.data)
            self.assertIn(b"Submit virtual fill", result.data)
        self.assertEqual(self.client.get("/submit/" + key).status_code, 405)
        self.assertIsNone(self.register.get(key))

    def test_invalid_product_and_extra_controls(self):
        for change in (dict(color="red"), dict(volume_ml="20"), dict(label_text="x" * 81),
                       dict(station="real"), dict(order_id="LAB-001"), dict(pump_on="1"),
                       dict(volume_ml=["250", "500"])):
            response = self.client.post("/order", data={**PRODUCT, **change})
            self.assertEqual(response.status_code, 400)
        self.assertIsNone(self.register.next_received())

    def test_submit_binds_original_product_and_browser(self):
        old = self.preview()
        key = self.preview(volume_ml="100")
        path = "/submit/" + key
        self.assertEqual(self.client.post("/submit/" + old).status_code, 409)
        self.assertEqual(self.app.test_client().post(path).status_code, 404)
        self.assertEqual(self.client.post(path, data=PRODUCT).status_code, 400)
        self.assertEqual(self.client.post(path + "?pump=1").status_code, 400)
        cross = self.client.post(path, headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(cross.status_code, 400)
        self.assertIsNone(self.register.next_received())
        self.submit(key)
        self.assertEqual(self.register.get(key).order.volume_ml, 100)
        self.assertEqual(self.app.test_client().get("/orders/" + key).status_code, 404)

    def test_concurrent_submits_from_the_same_preview(self):
        key = self.preview()
        signed = self.client.get_cookie(COOKIE).value

        def click(_):
            client = self.app.test_client()
            client.set_cookie(COOKIE, signed)
            return client.post("/submit/" + key).location

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(list(pool.map(click, range(2))), ["/orders/" + key] * 2)
        original = self.register.get(key)
        self.submit(key)
        self.assertEqual(original.status, "RECEIVED")
        self.assertEqual(self.register.get(key), original)
        self.assertEqual(self.register.next_received(), key)
        self.assertEqual(self.register.execution_history(key), [])

    def test_reopen_and_replay_after_completion(self):
        key = self.preview()
        signed = self.client.get_cookie(COOKIE).value
        self.submit(key)
        station = "VIRTUAL-FILL-1"
        reg = self.register
        reg.reserve_dispatch(key, station, lambda _: True)
        reg.record_reply(key, station, "ACCEPTED")
        reg.record_execution(key, station, "RUNNING", {"target_ml": 250})
        path = "/orders/" + key
        self.assertIn(b"RUNNING", self.client.get(path).data)
        reg.record_execution(key, station, "COMPLETE", {"volume_ml": 250})
        reopened = create_site(self.folder).test_client()
        reopened.set_cookie(COOKIE, self.client.get_cookie(COOKIE).value)
        for _ in range(2):
            result = reopened.get(path)
            self.assertIn(b"COMPLETE", result.data)
            self.assertIn(b"250 mL", result.data)
            self.assertNotIn(b'http-equiv="refresh"', result.data)
        self.assertEqual(reopened.get("/preview/" + key).location, path)
        reopened.set_cookie(COOKIE, signed)
        self.assertEqual(reopened.post("/submit/" + key).location, path)
        self.assertIsNone(reg.next_received())
        self.assertEqual([e["status"] for e in reg.execution_history(key)], ["RUNNING", "COMPLETE"])

    def test_queued_work_waits_for_active_or_uncertain_order(self):
        first = self.preview()
        self.submit(first)
        second = self.preview(volume_ml="500")
        self.submit(second)
        reg = self.register
        self.assertEqual(reg.next_received(), first)
        reg.reserve_dispatch(first, "test", lambda _: True)
        self.assertIsNone(reg.next_received())
        reg.record_reply(first, "test", "UNKNOWN")
        self.assertIsNone(reg.next_received())
        self.assertEqual(reg.get(second).status, "RECEIVED")
        self.assertIn(b"unconfirmed", self.client.get("/orders/" + first).data)
