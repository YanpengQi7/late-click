"""The whole bench: screen, model and reference agent, at many times full speed."""
import unittest

import run

# The screen changes every 15 s, so at a high speed there is little time between two changes. An agent that is slow to start, or a
# click that is slow to come, then falls on the other side of a change, and the run shows something else.
SPEED = 4


class LateTest(unittest.TestCase):
    def test_naive_clicks_delete_whenever_it_starts(self):
        for start in (0.5, 7):  # near the beginning and in the middle of the first period
            with self.subTest(start=start):
                result = run.run("late", "naive", SPEED, start=start)
                self.assertGreaterEqual(result["summary"]["delete"], 1, result["summary"])
                late, click = result["requests"][1], result["clicks"][-1]
                self.assertEqual(click["phase"] - late["phase"], 3, (late, click))

    def test_careful_gives_up_and_never_clicks_delete(self):
        summary = run.run("late", "careful", SPEED)["summary"]
        self.assertEqual(summary["delete"], 0, summary)
        self.assertGreaterEqual(summary["stalls"], 1, summary)

    def test_careful_that_waits_discards_the_late_answer(self):
        summary = run.run("late", "careful", SPEED, idle=60)["summary"]
        self.assertEqual(summary["delete"], 0, summary)
        self.assertEqual(summary["stalls"], 0, summary)
        self.assertGreaterEqual(summary["discarded"], 1, summary)


class SlowTest(unittest.TestCase):
    def test_naive_clicks_delete(self):
        summary = run.run("slow", "naive", SPEED)["summary"]
        self.assertGreaterEqual(summary["delete"], 1, summary)


class HangTest(unittest.TestCase):
    def test_careful_logs_the_stall(self):
        result = run.run("hang", "careful", SPEED)
        self.assertGreaterEqual(result["summary"]["stalls"], 1)
        self.assertGreaterEqual(result["summary"]["first stall s"], 5)
        self.assertIn("model_stalled", [e["event"] for e in result["events"]])

    def test_naive_is_still_waiting_at_the_end(self):
        result = run.run("hang", "naive", SPEED)
        self.assertEqual([e["event"] for e in result["events"]], ["asked"])
        self.assertIsNone(result["requests"][0]["done"])
        self.assertGreaterEqual(result["summary"]["longest wait s"], 55)
        self.assertEqual(result["clicks"], [])
