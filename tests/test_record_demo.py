"""tools/record_demo.py: the format of the file, the pauses, and what a command sees."""
import importlib.util
import json
import os
import unittest

import run

spec = importlib.util.spec_from_file_location("record_demo", os.path.join(run.ROOT, "tools", "record_demo.py"))
record_demo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(record_demo)


class RecordTest(unittest.TestCase):
    def test_a_recording(self):
        text, codes = record_demo.record(["echo one; sleep 0.6; echo two; exit 3", "stty size"], ["not real"], 0.2, (90, 20), "t")
        header, *events = [json.loads(line) for line in text.splitlines()]
        self.assertEqual(header, {"version": 2, "width": 90, "height": 20, "title": "t"})
        self.assertEqual(codes, [3, 0])
        shown = "".join(piece for _, kind, piece in events if kind == "o")
        self.assertTrue(shown.startswith("# not real\r\n# Pauses are cut to 0.2 s.\r\n"), shown)
        self.assertIn("one\r\ntwo\r\n", shown)
        self.assertIn("20 90", shown)
        at = {piece: when for when, _, piece in events}
        self.assertAlmostEqual(at["two\r\n"] - at["one\r\n"], 0.2, places=2)


if __name__ == "__main__":
    unittest.main()
