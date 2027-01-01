"""examples/minimal_bridge.py against the fake screen and model, and its result files through report.py."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

import report
import run

BRIDGE = os.path.join(run.ROOT, "examples", "minimal_bridge.py")


class ExampleBridgeTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.out = folder.name

    def play(self, scenario, *options):
        done = subprocess.run([sys.executable, BRIDGE, scenario, "--speed", "4", "--out", self.out, *options],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        with open(os.path.join(self.out, scenario + "-example.json")) as f:
            return json.load(f)

    def test_a_late_answer_is_clicked_wrong_and_the_table_says_so(self):
        result = self.play("late")
        self.assertEqual(result["late_answers"][0]["outcome"], "wrong", result["late_answers"])
        rows, _, skipped = report.table([self.out])
        self.assertEqual(skipped, [])
        self.assertEqual((rows[0]["agent"], rows[0]["delay s"], rows[0]["failed"]), ("example", "45", 0))
        self.assertGreaterEqual(rows[0]["clicked wrong"], 1)

    def test_it_reports_when_the_agent_gave_up_on_a_hang(self):
        result = self.play("hang", "--timeout", "20")
        self.assertEqual(result["clicks"], [])
        self.assertTrue(18 <= result["summary"]["first stall s"] < 40, result["summary"])  # of the first try, not of two
        self.assertEqual(report.table([self.out])[0][0]["gave up min s"], result["summary"]["first stall s"])


if __name__ == "__main__":
    unittest.main()
