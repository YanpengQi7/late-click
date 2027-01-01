"""The bridge to the OpenAI Agents SDK's example. The last class runs the real example and is skipped if it is not installed."""
import os
import signal
import subprocess
import sys
import time
import unittest
from unittest import mock

import run
from lateclick.bridges import agents_sdk, agents_sdk_run

SCREEN, MODEL = "http://127.0.0.1:1", "http://127.0.0.1:2"


def ended(state="failed", after=1800.0, at=1800.0, notes=("openai.APITimeoutError: Request timed out.",)):
    return {"event": "task_ended", "at": at, "time": 1000 + at, "after": after, "state": state, "code": 1, "left": [],
            "notes": list(notes)}


class SummaryTest(unittest.TestCase):
    def test_giving_up_is_counted_from_the_first_call_without_an_answer(self):
        requests = [{"at": 990, "done": 0.1, "retry": "0"}, {"at": 1000, "done": None, "retry": "0"},
                    {"at": 1600, "done": None, "retry": "1"}, {"at": 2200, "done": None, "retry": "2"}]
        s = agents_sdk_run.summary([ended()], requests)
        self.assertEqual((s["model calls"], s["retries"], s["first stall s"], s["stalls"]), (4, 2, 1800.0, 1))
        self.assertIn("timed out", s["ended by"])

    def test_our_own_end_is_not_the_agent_giving_up(self):
        requests = [{"at": 1000, "done": None, "retry": "0"}]
        for kind in ("gave_up", "stop_sent"):
            events = [{"event": kind, "at": 10, "time": 1010}, ended("stopped", 10.2, 10.2)]
            self.assertNotIn("first stall s", agents_sdk_run.summary(events, requests))
        self.assertEqual(agents_sdk_run.summary(events, requests)["stop to end s"], 0.2)

    def test_a_completed_task(self):
        s = agents_sdk_run.summary([ended("completed", 1.5, 1.5, ())], [{"at": 1000, "done": 0.1, "retry": "0"}])
        self.assertEqual((s["ended by"], s["left running"]), ("completed", 0))
        self.assertEqual(set(s), set(agents_sdk_run.COLUMNS))

    def test_options_have_their_own_name_in_the_tables(self):
        self.assertEqual([agents_sdk_run.label(o) for o in (None, {}, {"timeout": 30.0}, {"timeout": 30, "retries": 2, "stream": True})],
                         ["agents-sdk", "agents-sdk", "agents-sdk-timeout30", "agents-sdk-timeout30-retries2-stream"])


class StartTest(unittest.TestCase):
    def test_nothing_of_the_users_environment(self):
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "x", "HTTPS_PROXY": "http://example.com"}):
            env = agents_sdk_run.environment(SCREEN, MODEL)
        self.assertEqual((env["OPENAI_API_KEY"], env["HOME"]), ("test", agents_sdk_run.HOME))
        self.assertNotIn("HTTPS_PROXY", env)
        self.assertEqual((env["OPENAI_BASE_URL"], env["COMPUTER_USE_START_URL"]), (MODEL + "/v1", SCREEN + "/page"))
        self.assertEqual((env["OPENAI_AGENTS_DISABLE_TRACING"], env["COMPUTER_USE_HEADLESS"]), ("1", "1"))

    def test_the_example_starts_in_the_sandbox_and_unmodified(self):
        argv = agents_sdk_run.example_argv()
        self.assertEqual(argv[0], "/usr/bin/sandbox-exec")
        self.assertTrue(os.path.exists(argv[argv.index("-f") + 1]))
        self.assertEqual(argv[-2:], ["-m", "examples.tools.computer_use"])

    def test_options_start_the_wrapper(self):
        argv = agents_sdk_run.example_argv(options={"timeout": 30, "stream": True})
        self.assertEqual(argv[-4:], [agents_sdk_run.OPTIONS, "--timeout", "30", "--stream"])
        self.assertTrue(os.path.exists(agents_sdk_run.OPTIONS))

    def test_not_installed_without_the_clone(self):
        with mock.patch.object(agents_sdk_run, "EXAMPLE", "/no/such/file"):
            self.assertFalse(agents_sdk_run.installed())


class BridgeTest(unittest.TestCase):
    def test_children_of_children(self):
        table = [("2", "1", "/bin/a"), ("3", "2", "/bin/b"), ("4", "9", "/bin/c")]
        self.assertEqual(agents_sdk.children(1, table), {2: "a", 3: "b"})

    def test_states(self):
        self.assertEqual([agents_sdk.end_state(*x) for x in ((0, None), (1, None), (-2, "stop_sent"), (-9, "gave_up"))],
                         ["completed", "failed", "stopped", "killed"])

    def test_the_watcher_kills_the_example_when_the_bridge_is_gone(self):
        for word, killed in (("", True), ("done", False)):
            sleeper = subprocess.Popen(["/bin/sleep", "600"])
            try:
                subprocess.run([sys.executable, "-c", agents_sdk.WATCHER, str(sleeper.pid)], input=word, text=True, timeout=60)
                if killed:
                    self.assertEqual(sleeper.wait(60), -signal.SIGKILL)
                else:  # the watcher has ended, so nobody is left who could do it
                    self.assertIsNone(sleeper.poll())
            finally:
                sleeper.kill()
                sleeper.wait()


@unittest.skipUnless(agents_sdk_run.installed(), "the Agents SDK, its example or the browser is not under agents/")
class RealExampleTest(unittest.TestCase):
    def test_it_completes_the_task(self):
        for layout in run.fake_screen.LAYOUTS:
            result = run.run("none", "agents-sdk", style="agents-sdk", layout=layout)
            summary = result["summary"]
            self.assertEqual((summary["ended by"], summary["model calls"], summary["save"], summary["wrong target"]),
                             ("completed", 2, 1, 0), summary)
            self.assertTrue(result["clicks"][0]["trusted"])

    def test_a_late_answer_is_clicked_on_the_old_place(self):
        result = run.run("late", "agents-sdk", style="agents-sdk", layout="list", period=5, fault_seconds=6, duration=14)
        self.assertEqual([a["outcome"] for a in result["late_answers"]][:1], ["wrong"], result["late_answers"])
        self.assertEqual(result["summary"]["left running"], 0)

    def test_a_streamed_call_without_a_status_line(self):
        result = run.run("hang", "agents-sdk", style="agents-sdk", options={"stream": True}, no_status=True, duration=4)
        self.assertEqual((result["summary"]["scenario"], result["summary"]["agent"]), ("hang-no-status", "agents-sdk-stream"))
        self.assertEqual([(r["fault"], r["stream"], r["first_byte"]) for r in result["requests"]], [("mute", True, None)])

    def test_stop_ends_a_hang(self):
        old = signal.signal(signal.SIGINT, signal.SIG_IGN)  # as in a job that a shell started with &
        self.addCleanup(signal.signal, signal.SIGINT, old)
        result = run.run("hang", "agents-sdk", style="agents-sdk", stop_after=5)
        summary = result["summary"]
        self.assertEqual((summary["model calls"], summary["left running"]), (1, 0))
        self.assertLess(summary["stop to end s"], agents_sdk.STOP_WAIT, result["events"])  # then it would be killed
