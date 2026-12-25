"""Check replay evidence independently from the virtual station runner."""

import json
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from liquid_personalization_app.interruption_evidence import (
    cases, read_interruptions, verify_matrix, verify_run,
)
from liquid_personalization_app.work_order import RECIPE_VERSION, WorkOrder


def fixture(failure, trigger, mode):
    """Hand-built 100 mL traces. The last scan is after nominal completion."""
    a, b = ["relay_2", True], ["relay_2", False]
    c, d = ["pump_enabled", True], ["pump_enabled", False]
    actions = {
        "app": ([a, b, c, d], []),
        "plc": ([["fill_request_ml", 100.0]], [a, b, c, d, ["fill_done", True]]),
        "hybrid": ([a, c, d], [b]),
    }
    remote, local = actions[mode]
    first = ["sensor_1", 0, True, False]
    parked = ["sensor_2", 0, False, False]
    trace = [first, ["sensor_2", 0, False, True], ["sensor_2", 50, False, True],
             ["sensor_2", 100, False, False], ["sensor_2", 100, False, False]]
    if trigger == "I1" and mode == "app":
        remote = [a]
        trace = [first, ["sensor_2", 0, True, False]] + [["empty", 0, True, False]] * 3
    if trigger == "I1" and mode == "hybrid":
        remote = [a]
        trace = [first] + [parked] * 4
    if trigger == "50mL" and mode != "plc":
        remote = remote[:-1]
        trace[-2:] = [["sensor_2", 100, False, True], ["sensor_2", 150, False, True]]
    return dict(failure=failure, trigger=trigger, mode=mode, local=local, remote=remote,
                trace=trace, app_done=failure is None, plc_done=mode == "plc",
                cut_scan={None: None, "I1": 1, "50mL": 3}[trigger])


class TestInterruptions(TestCase):
    def setUp(self):
        self.order = WorkOrder.from_form(order_id="T-1", volume_ml="100",
                                         color="#ff0000", label_text="Trial")
        self.data = dict(version=1, recorded_at="2026-12-24T16:00:00+00:00",
                         order=asdict(self.order), recipe_version=RECIPE_VERSION,
                         recipe=asdict(self.order.preview_recipe()),
                         runs=[fixture(*case) for case in cases(100)])

    def test_triggers_precede_completion_for_all_menu_sizes(self):
        for size, dose in [(100, "50mL"), (250, "100mL"), (500, "100mL")]:
            trials = list(cases(size))
            self.assertEqual(len(set(trials)), 15)
            for failure in ("exit", "disconnect"):
                self.assertEqual({t for f, t, _ in trials if f == failure}, {"I1", dose})

    def test_plc_completion_is_not_app_confirmation(self):
        groups = verify_matrix(self.order, self.data)["groups"]
        self.assertEqual(len(groups), 5)
        for group in groups[1:]:
            app, plc, hybrid = group["rows"]
            self.assertEqual(plc["amount"], 100)
            self.assertFalse(plc["confirmed"])
            if group["trigger"] == "I1":
                self.assertTrue(app["belt"])
                self.assertEqual(hybrid["position"], "sensor_2")
                self.assertEqual(hybrid["amount"], 0)
            else:
                self.assertTrue(hybrid["pump"])
                self.assertEqual(app["amount"], 150)

    def test_reject_wrong_or_missing_cut(self):
        trial = fixture("disconnect", "50mL", "plc")
        for original in (None, 2, 4):
            with self.assertRaises(ValueError):
                verify_run(dict(trial, cut_scan=original), 100)

    def test_reject_missing_trial_or_duplicate_condition(self):
        runs = self.data["runs"]
        for invalid in (runs[:-1], runs + runs[:1], runs[:-1] + runs[:1]):
            with self.assertRaises(ValueError):
                verify_matrix(self.order, dict(self.data, runs=invalid))

    def test_reject_false_confirmation_or_extra_write(self):
        trial = fixture("exit", "I1", "app")
        for edit in (dict(app_done=True), dict(plc_done=True),
                     dict(local=[["relay_2", False]])):
            with self.assertRaises(ValueError):
                verify_run(dict(trial, **edit), 100)

    def test_reject_replacing_last_scan_with_cleanup(self):
        trial = fixture("disconnect", "50mL", "hybrid")
        trial["trace"][-1][-1] = False
        with self.assertRaises(ValueError):
            verify_run(trial, 100)

    def test_operator_rejects_different_or_malformed_evidence(self):
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            path = folder / "T-1.interruptions.json"
            self.assertIsNone(read_interruptions(folder, self.order))
            path.write_text(json.dumps(self.data))
            self.assertEqual(len(read_interruptions(folder, self.order)["groups"]), 5)
            self.data["order"]["label_text"] = "Other"
            for invalid in (json.dumps(self.data), "{"):
                path.write_text(invalid)
                self.assertEqual(read_interruptions(folder, self.order), {})
