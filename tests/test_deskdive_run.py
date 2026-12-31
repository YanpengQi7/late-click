"""The parts of the DeskDive set-up that need no DeskDive: the extra columns, and what the program is started with."""
import os
import unittest
from unittest import mock

import run
from lateclick.bridges import deskdive_run


class SummaryTest(unittest.TestCase):
    def test_a_refusal_and_an_error(self):
        events = [{"event": "task_sent", "at": 0}, {"event": "refused", "at": 1, "reason": "stale_target"},
                  {"event": "error", "at": 60, "message": "deadline"},
                  {"event": "task_ended", "at": 60.02, "after": 60.02, "state": "failed"},
                  {"event": "closing", "at": 61, "held": []}]
        log = ["INFO x", "WARN deskdive::control: waiting_on_model elapsed_ms=2001"]
        self.assertEqual(deskdive_run.summary(events, log), {
            "waiting shown after s": 2.0, "refused": 1, "why refused": "stale_target", "ended after s": 60.0, "ended by": "failed; deadline",
            "stop to end s": None, "longest hold s": None, "held at end": None})

    def test_stop_and_a_task_that_never_ends(self):
        stopped = deskdive_run.summary([{"event": "let_go", "at": 1, "key": "a", "down": 9.96},
                                        {"event": "stop_sent", "at": 10},
                                        {"event": "task_ended", "at": 10.005, "after": 10, "state": "cancelled"}])
        self.assertEqual((stopped["stop to end s"], stopped["longest hold s"], stopped["ended by"]), (0.005, 10.0, "cancelled"))
        open_end = deskdive_run.summary([{"event": "gave_up", "at": 150}, {"event": "closing", "at": 150, "held": ["a"]}])
        self.assertEqual((open_end["ended after s"], open_end["ended by"], open_end["held at end"]), (None, None, "a"))
        self.assertIsNone(open_end["waiting shown after s"])
        self.assertEqual(set(open_end), set(deskdive_run.COLUMNS))


class StartTest(unittest.TestCase):
    def test_it_gets_none_of_the_users_environment(self):
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "x"}):
            env = deskdive_run.environment()
        self.assertNotIn("OPENAI_API_KEY", env)
        self.assertEqual(env["HOME"], deskdive_run.HOME)

    def test_it_starts_in_the_sandbox(self):
        argv = deskdive_run.argv("s", "m", 3)
        self.assertEqual(argv[0], "/usr/bin/sandbox-exec")
        self.assertTrue(os.path.exists(argv[argv.index("-f") + 1]))

    def test_run_refuses_options_that_make_no_sense(self):
        for options in (["--speed", "10"], ["--style", "plain"]):
            with self.subTest(options=options), mock.patch("sys.stderr"), \
                    mock.patch("sys.argv", ["run.py", "hang", "--agent", "deskdive"] + options):
                with self.assertRaises(SystemExit) as stop:
                    run.main()
                self.assertEqual(stop.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
