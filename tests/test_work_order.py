"""Offline product contract tests. No Flask, OpenFactory or Docker required."""

import json
import unittest
from pathlib import Path

from liquid_personalization_app.recipe import LiquidRecipe
from liquid_personalization_app.work_order import WorkOrder

SAMPLE = Path(__file__).resolve().parents[1] / "examples" / "LAB-001.json"


class TestWorkOrder(unittest.TestCase):
    def setUp(self):
        self.text = SAMPLE.read_text(encoding="utf-8")
        self.data = json.loads(self.text)
        self.order = WorkOrder.from_json(self.text)

    def test_form_and_json_have_the_same_product(self):
        form = WorkOrder.from_form(order_id="LAB-001", color="#33aaff",
                                   volume_ml="250", label_text=" Sample 1 ")
        self.assertEqual(form, self.order)
        self.assertEqual(json.loads(form.to_json()), self.data)
        self.assertEqual(WorkOrder.from_json(form.to_json()), form)
        self.assertEqual(form.preview_recipe(), LiquidRecipe(21.43, 71.43, 107.14, 50, 250))

    def test_all_customer_sizes_and_unicode_label(self):
        for ml in (100, 250, 500):
            order = WorkOrder.from_form(order_id="A2", color="#000000",
                                        volume_ml=str(ml), label_text="Échantillon")
            self.assertEqual(order.preview_recipe().base_ml, ml)
            self.assertEqual(WorkOrder.from_json(order.to_json()), order)

    def test_missing_fields(self):
        for name in self.data:
            data = self.data.copy()
            del data[name]
            with self.subTest(name=name), self.assertRaises(ValueError):
                WorkOrder.from_json(json.dumps(data))

    def test_rejects_equipment_and_execution_fields(self):
        for name in ("station_id", "endpoint", "mode", "pump_enabled", "status", "role"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                WorkOrder.from_json(json.dumps({**self.data, name: "unexpected"}))

    def test_rejects_ambiguous_or_invalid_json(self):
        for text in ("[]", "null", "{", '{"volume_ml": 500,' + self.text[1:]):
            with self.subTest(text=text), self.assertRaises(ValueError):
                WorkOrder.from_json(text)

    def test_rejects_invalid_specifications(self):
        invalid = {
            "schema_version": (True, 1.0, 2, "1"),
            "order_id": ("", "bad id", "../A", "A" * 65, None),
            "volume_ml": (0, -1, True, 250.0, "250", 225, float("nan"), float("inf")),
            "color_hex": ("112233", "#000", "#000GGG", "#00000000", None),
            "label_text": ("", "   ", "a\nb", "\x00", "\ud800", 5),
        }
        for name, values in invalid.items():
            for value in values:
                with self.subTest(name=name, value=value), self.assertRaises(ValueError):
                    WorkOrder.from_json(json.dumps({**self.data, name: value}))

    def test_form_rejects_unlisted_or_ambiguous_volumes(self):
        for value in ("300", "250.0", "NaN", "1e2", " 100", "0250", ""):
            with self.subTest(value=value), self.assertRaises(ValueError):
                WorkOrder.from_form(order_id="A", volume_ml=value, color="#123456", label_text="A")

    def test_same_id_different_product_is_distinguishable(self):
        other = WorkOrder.from_json(json.dumps({**self.data, "volume_ml": 500}))
        self.assertEqual(other.order_id, self.order.order_id)
        self.assertNotEqual(other, self.order)
