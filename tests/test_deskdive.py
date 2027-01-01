"""Runs DeskDive's own control loop. Skipped when bridges/deskdive is not built. Takes about 20 seconds."""
import json
import subprocess
import unittest
from unittest import mock

import run
from lateclick.bridges import deskdive_run


@unittest.skipUnless(deskdive_run.installed(), "bridges/deskdive is not built")
class DeskDiveTest(unittest.TestCase):
    def test_the_sandbox_lets_nothing_out(self):
        done = subprocess.run(deskdive_run.argv("http://192.0.2.1:80", "http://127.0.0.1:1"), stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True, env=deskdive_run.environment(), timeout=60)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("PermissionDenied", done.stderr)

    def test_a_click_lands_on_save(self):
        with mock.patch.object(deskdive_run, "SECONDS", 8):
            result = run.run("none", "deskdive", style="deskdive")
        summary, events = result["summary"], result["events"]
        self.assertGreaterEqual(summary["save"], 2, summary)
        self.assertEqual((summary["delete"], summary["miss"], summary["refused"]), (0, 0, 0), summary)
        clicked = [[e["x"], e["y"]] for e in events if e["event"] == "clicked"]
        # The program carried over what DeskDive did. Our time limit can end the run in the middle of the last click, and then
        # one of the two lists does not have it yet.
        own = events[-1]["clicks_in_deskdive"]
        both = min(len(own), len(clicked))
        self.assertEqual(own[:both], clicked[:both])
        self.assertLessEqual(abs(len(own) - len(clicked)), 1, (own, clicked))
        self.assertNotIn("confirmed", [e["event"] for e in events])

    def late_answer(self, move_window):
        """What becomes of one answer that is 4.5 s late. The buttons swap every 4 s, so Save has moved when it arrives."""
        screen_process, screen = run.start_server("lateclick.screen", "--period", "4")
        self.addCleanup(run.stop, screen_process)
        model_process, model = run.start_server("lateclick.model", "--screen", screen, "--style", "deskdive",
                                                "--fault", "late", "--seconds", "4.5", "--count", "1")
        self.addCleanup(run.stop, model_process)
        with mock.patch.object(deskdive_run, "SECONDS", 7):
            argv = deskdive_run.argv(screen, model, move_window=move_window)
        run.fetch(screen + "/reset", b"")
        done = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, check=True,
                              env=deskdive_run.environment(), timeout=60)
        events = [json.loads(line) for line in done.stdout.splitlines()]
        return [(e["event"], e.get("hit") or e.get("reason")) for e in events if e["event"] in ("clicked", "refused")][0]

    def test_the_check_before_a_click_sees_the_window_and_not_the_button(self):
        self.assertEqual(self.late_answer(None), ("clicked", "delete"))
        self.assertEqual(self.late_answer(1), ("refused", "stale_target"))

    def test_stop_during_a_hang(self):
        result = run.run("hang", "deskdive", style="deskdive", stop_after=1)
        self.assertLess(result["summary"]["stop to end s"], 10)  # it would hang on
        self.assertEqual(result["clicks"], [])
        self.assertIsNotNone(result["requests"][0]["client_left"])


if __name__ == "__main__":
    unittest.main()
