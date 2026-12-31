"""The parts of the Freefall set-up that need no Freefall: the extra columns, and what the brain is started with."""
import os
import unittest
from unittest import mock

import run
from lateclick.bridges import freefall_run


def timing(cmd, error):
    return {"type": "timing", "extra": {"cmd_id": cmd, "error": error}}


class SummaryTest(unittest.TestCase):
    def test_a_late_answer_that_was_refused(self):
        events = [{"event": "task_sent", "at": 0}, {"event": "confirmed", "at": 45, "cmd": "c2"},
                  {"event": "refused", "at": 45, "cmd": "c2"},
                  {"event": "task_ended", "at": 120.2, "after": 120.2, "state": "stopped", "notes": ["time limit"]},
                  {"event": "closing", "at": 121, "held": []}]
        log = [timing("c1", None), timing("c2", "stale_target"), {"type": "run_done"}]
        self.assertEqual(freefall_run.summary(events, log), {
            "refused": 1, "why refused": "stale_target", "confirmed": 1, "ended after s": 120.2, "ended by": "time limit",
            "stop to end s": None, "longest hold s": None, "held at end": None})

    def test_stop_while_a_key_is_held(self):
        events = [{"event": "held", "at": 1, "key": "shift"}, {"event": "let_go", "at": 10, "key": "shift", "down": 9.04},
                  {"event": "stop_sent", "at": 10}, {"event": "task_ended", "at": 10.005, "after": 10, "state": "stopped", "notes": []},
                  {"event": "closing", "at": 11, "held": []}]
        summary = freefall_run.summary(events, [])
        self.assertEqual((summary["stop to end s"], summary["longest hold s"], summary["held at end"], summary["ended by"]),
                         (0.005, 9.0, None, "stopped"))

    def test_a_task_that_never_ends(self):
        events = [{"event": "blocked", "at": 1, "cmd": "c3", "reason": "repeated action"},
                  {"event": "refused", "at": 1, "cmd": "c3"}, {"event": "refused", "at": 2, "cmd": "c4"},
                  {"event": "gave_up", "at": 150}, {"event": "closing", "at": 150, "held": ["shift"]}]
        summary = freefall_run.summary(events, [])
        self.assertEqual((summary["why refused"], summary["ended after s"], summary["ended by"], summary["held at end"]),
                         ("?, repeated action", None, None, "shift"))
        self.assertEqual(set(summary), set(freefall_run.COLUMNS))


class StartTest(unittest.TestCase):
    def test_the_brain_gets_none_of_the_users_environment(self):
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "x", "FREEFALL_DECIDER": "openai:other"}):
            env = freefall_run.environment("http://127.0.0.1:1")
        self.assertNotIn("OPENAI_API_KEY", env)
        self.assertEqual(env["FREEFALL_DECIDER"], "local")
        self.assertEqual(env["HOME"], freefall_run.HOME)

    def test_everything_starts_in_the_sandbox(self):
        for argv in (freefall_run.sandboxed("-m", "freefall"), freefall_run.bridge_argv("s", "b", 3)):
            self.assertEqual(argv[0], "/usr/bin/sandbox-exec")
            self.assertTrue(os.path.exists(argv[argv.index("-f") + 1]))

    def test_run_refuses_options_that_make_no_sense(self):
        for argv in (["hang", "--agent", "freefall", "--speed", "10"], ["hang", "--agent", "freefall", "--style", "plain"],
                     ["hang", "--agent", "naive", "--stop-after", "3"], ["hang", "--agent", "naive", "--hold", "shift"]):
            with self.subTest(argv=argv), mock.patch("sys.argv", ["run.py"] + argv), mock.patch("sys.stderr"):
                with self.assertRaises(SystemExit) as stop:
                    run.main()
                self.assertEqual(stop.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
