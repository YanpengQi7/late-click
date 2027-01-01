"""The bridge to Stagehand: its own parts, and the real Stagehand in a headless browser if it is under agents/."""
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest

import report
import run
import run_all
from lateclick.bridges import stagehand_run

THREW = {"event": "act_threw", "at": 12.0, "after": 10.02, "message": "act() timed out after 10000ms"}
ENDED = {"event": "task_ended", "at": 12.0, "after": 10.02, "notes": ["TimeoutError: act() timed out after 10000ms"]}


def browsers(word):
    listing = subprocess.run(["ps", "-axww", "-o", "args="], stdout=subprocess.PIPE, text=True).stdout
    return [line for line in listing.splitlines() if word in line and "Chrome for Testing" in line]


def processes():
    listing = subprocess.run(["ps", "-axww", "-o", "pid=,ppid=,args="], stdout=subprocess.PIPE, text=True).stdout
    return [line.split(None, 2) for line in listing.splitlines()]


def children_of(*pids):
    return [int(p[0]) for p in processes() if int(p[1]) in pids]


def children(pids):
    """The command lines of the processes that these started."""
    return [p[2] for p in processes() if int(p[1]) in pids]


class PartsTest(unittest.TestCase):
    def test_the_name_says_what_is_not_a_default(self):
        self.assertEqual(stagehand_run.label(None), "stagehand")
        self.assertEqual(stagehand_run.label({"llm": "callback", "linger": 2}), "stagehand")
        self.assertEqual(stagehand_run.label({"llm": "provider", "self-heal": True, "act-timeout": 10.0}),
                         "stagehand-provider-heal-timeout10")

    def test_gave_up_is_only_acts_own_limit(self):
        self.assertEqual(stagehand_run.gave_up([THREW, ENDED]), 10.0)
        self.assertIsNone(stagehand_run.gave_up([ENDED]))
        self.assertIsNone(stagehand_run.gave_up([{"event": "stop_sent", "at": 5.0}, THREW, ENDED]))

    def test_clicks_after_the_end_or_stop_are_counted(self):
        clicks = [{"at": 6.0, "hit": "target"}, {"at": 20.0, "hit": "other"}]
        self.assertEqual(stagehand_run.summary([THREW, ENDED], clicks)["wrong after end"], 1)
        self.assertEqual(stagehand_run.summary([THREW, ENDED], clicks[:1])["clicks after end"], 0)
        stopped = [{"event": "stop_sent", "at": 5.0}, dict(ENDED, at=20.1)]
        summary = stagehand_run.summary(stopped, clicks)
        self.assertEqual((summary["clicks after end"], summary["wrong after end"]), (2, 1))
        self.assertEqual(summary["stop to end s"], 15.1)

    def test_run_all_plans_it_and_the_model_speaks_plain(self):
        jobs, skipped = run_all.plan(["late"], ["stagehand"], ["list-alike"], [15.2], [1.0], lambda agent: True)
        self.assertEqual((len(jobs), skipped), (1, []))
        self.assertEqual(run.REAL["stagehand"].STYLE, "plain")

    @unittest.skipUnless(os.path.exists(stagehand_run.NODE), "no Node under agents/")
    def test_the_node_tests(self):
        done = subprocess.run([stagehand_run.NODE, "--test", os.path.join(run.ROOT, "bridges", "stagehand", "lib.test.mjs")],
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stdout)


@unittest.skipUnless(stagehand_run.installed(), "Stagehand is not under agents/, see docs/stagehand.md")
class RealTest(unittest.TestCase):
    """Short periods, so the page changes after 4 s. The time is real, Stagehand cannot be sped up."""

    def play(self, scenario="late", options=None, **settings):
        settings = dict({"layout": "list", "period": 4, "start": 1, "fault_seconds": 4, "duration": 12}, **settings)
        if scenario != "late":
            settings["fault_seconds"] = None
        return run.run(scenario, "stagehand", style="plain", options=dict({"acts": 2}, **(options or {})), **settings)

    def test_a_late_answer_is_clicked_at_the_old_place_in_the_document(self):
        for llm in stagehand_run.LLMS:
            with self.subTest(llm=llm):
                result = self.play(options={"llm": llm})
                self.assertEqual([a["outcome"] for a in result["late_answers"]], ["wrong"])
                self.assertTrue(result["late_answers"][0]["changed"])
                last = [e for e in result["events"] if e["event"] == "element"][-1]
                self.assertEqual((last["connected"], last["position"]), (True, 2))  # the right button was still there
                audit = result["events"][-1]
                self.assertEqual(audit["connected"], ["127.0.0.1"])
                self.assertEqual(report.aggregate([result])[0]["clicked wrong"], 1)

    def test_without_a_change_every_act_is_right(self):
        result = self.play("none", period=600)
        self.assertEqual((result["summary"]["save"], result["summary"]["wrong target"]), (2, 0))
        self.assertEqual(result["summary"]["requests"], 2)

    def test_the_timeout_ends_act_and_the_late_answer_is_not_clicked(self):
        result = self.play(options={"act-timeout": 2, "linger": 5})
        self.assertEqual(result["summary"]["first stall s"], 2.0)
        self.assertEqual(result["summary"]["clicks after end"], 0)
        self.assertEqual(result["summary"]["wrong target"], 0)

    # The page changes after 3 s. act() asks after about 0.5 s, the caller stops after 2 s, a late answer comes after 5.5 s.
    def stop(self, how, scenario="hang", duration=20, linger=1):
        result = self.play(scenario, {"acts": 1, "stop-how": how, "linger": linger}, stop_after=2, fault_seconds=5, after=0,
                           duration=duration)
        return result, {e["event"]: e for e in result["events"]}

    def test_close_waits_as_long_as_act_hangs(self):
        _, events = self.stop("close", duration=10)
        self.assertEqual(events["gave_up"]["after"], 10)  # our limit; close() was still waiting 8 s after it was called
        done = events.get("stop_done")  # it returns only when we close the browser at the end, if the harness still sees it
        self.assertTrue(done is None or done["at"] >= events["closing"]["at"], done)

    def test_a_late_answer_is_clicked_after_close_and_after_disconnect(self):
        for how in ("close", "disconnect"):
            with self.subTest(how=how):
                result, events = self.stop(how, "late")
                self.assertEqual(result["summary"]["wrong after end"], 1)
                self.assertEqual(events["stop_done"]["outcome"], "returned")
                # it waited for the answer: that comes 5 s after the request, and we stop 2 s after the start of the task
                self.assertGreater(events["stop_done"]["took"], 2.5)

    def test_closing_the_browser_ends_a_hanging_act(self):
        result, events = self.stop("browser")
        self.assertLess(result["summary"]["stop to end s"], 8)  # it does not wait for the ten seconds of disconnect
        self.assertIn("connection closed", events["act_threw"]["message"])
        self.assertFalse(events["stop_done"]["browser_alive"])

    def test_disconnect_waits_ten_seconds_and_leaves_the_browser_open(self):
        result, events = self.stop("disconnect")
        self.assertTrue(9.9 <= events["stop_done"]["took"] < 15, events)
        self.assertTrue(9.9 <= result["summary"]["stop to end s"] < 15, result["summary"])
        self.assertIn("disconnected", events["act_threw"]["message"])
        self.assertTrue(events["stop_done"]["browser_alive"])

    def test_a_time_limit_around_act_does_not_stop_the_late_click(self):
        result, events = self.stop("race", "late", linger=6)
        self.assertLess(result["summary"]["stop to end s"], 2.5)  # the answer comes later, see close above
        self.assertEqual(result["summary"]["wrong after end"], 1)
        self.assertTrue(events["act_after_end"]["success"])

    def test_a_killed_run_leaves_no_browser(self):
        with tempfile.TemporaryDirectory() as out:
            program = subprocess.Popen([sys.executable, "-m", "lateclick.bridges.stagehand_run", "hang", "--name", "x",
                                        "--out", out], cwd=run.ROOT, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            self.addCleanup(program.stdout.close)
            self.addCleanup(program.kill)
            home, end = None, time.monotonic() + 60
            while not home and time.monotonic() < end:
                time.sleep(0.5)
                home = next(iter(re.findall(r"--user-data-dir=(\S+)/stagehand-chrome-", " ".join(children(children_of(program.pid))))), None)
            self.assertTrue(home)
            self.assertTrue(browsers(home))
            program.terminate()
            program.wait(60)
            end = time.monotonic() + 10
            while browsers(home) and time.monotonic() < end:
                time.sleep(0.5)
            self.assertEqual(browsers(home), [])


if __name__ == "__main__":
    unittest.main()
