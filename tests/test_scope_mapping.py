import tempfile
import unittest
from pathlib import Path

import yaml

from scripts.check_scope_mapping import review, save


class ScopeMapping(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "lab.yml"
        self.path.write_text("""devices:
  opta_lab:
    uuid: OPTA-LAB-001
    connector:
      type: opcua
      server:
        uri: opc.tcp://192.168.0.50:4840
      variables:
        digital_input_i1: {node_id: 'ns=0;i=50069', tag: DigitalInputI1}
        digital_input_i2: {node_id: 'ns=0;i=50070', tag: DigitalInputI2}
        relay_2: {node_id: 'ns=0;i=50078', tag: Relay2, access_level: rw}
        relay_4: {node_id: 'ns=0;i=50080', tag: Relay4, access_level: rw}
""")

    def test_fragment(self):
        original = self.path.read_bytes()
        draft = yaml.safe_load(review(self.path))
        self.assertEqual(set(draft), {"variables"})
        nodes = draft["variables"]
        self.assertEqual(len(nodes), 6)
        self.assertEqual([k for k, v in nodes.items() if v["access_level"] == "rw"],
                         ["pwm_bench_request"])
        self.assertEqual(nodes["pwm_bench_request"]["node_id"], "ns=1;i=61001")
        self.assertEqual(nodes["pwm_bench_status"]["node_id"], "ns=1;i=61002")
        self.assertEqual(original, self.path.read_bytes())

    def test_reject_changes(self):
        text = self.path.read_text()
        for old, new in [("50080", "50078"), ("OPTA-LAB-001", "OTHER"),
                         ("rw", "ro"), ("type: opcua", "type: opcua\n      type: opcua"),
                         ("variables:", "variables:\n        extra: {}")]:
            self.path.write_text(text.replace(old, new))
            with self.assertRaises(ValueError):
                review(self.path)

    def test_preserve_existing(self):
        out = self.path.with_suffix(".draft")
        save("first", out)
        save("first", out)
        with self.assertRaises(ValueError):
            save("different", out)
        self.assertEqual(out.read_text(), "first")
