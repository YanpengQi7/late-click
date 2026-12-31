import json
import os
import tempfile
import unittest

import report
import run
import run_all
from lateclick import screen


def result(scenario="late", agent="naive", answers=None, **summary):
    out = {"summary": {"scenario": scenario, "agent": agent, **summary}}
    if answers is not None:
        out.update(screen="list-alike", late_answers=[{"outcome": o, "changed": c} for o, c in answers])
    return out


class AggregateTest(unittest.TestCase):
    def folder(self, **files):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        for name, content in files.items():
            with open(os.path.join(temp.name, name + ".json"), "w") as f:
                f.write(content if isinstance(content, str) else json.dumps(content))
        return temp.name

    def test_late_answers_are_counted_one_by_one_and_phases_by_start(self):
        runs = [dict(result(answers=[("wrong", True), ("right", False)]), start=1),
                dict(result(answers=[("refused", True)]), start=16),  # the same phase as 1
                dict(result(answers=[("not acted", True)]), start=5),
                dict(result(answers=[]), start=9)]  # no late answer, so its start proves nothing
        row = report.aggregate(runs)[0]
        self.assertEqual([row[c] for c in ("runs",) + report.LATE], [4, 4, 3, 1, 1, 0, 1, 0, 2])
        self.assertEqual(report.late_lines(runs), [
            "list-alike naive: late answers: 4, clicked wrong: 1, refused: 1, distinct start phases: 2"
            " (screen changed under 3 of them)"])

    def test_a_repeat_refusal_is_not_a_refusal_for_the_screen(self):
        runs = [result(answers=[("refused", False)])]
        runs[0]["late_answers"][0]["why"] = "repeated action"
        row = report.aggregate(runs)[0]
        self.assertEqual((row["refused"], row["refused as repeat"]), (0, 1))
        self.assertIn("refused: 0, distinct start phases: 1 (screen changed under 0 of them; 1 more refused as a repeat)",
                      report.late_lines(runs)[0])

    def test_an_answer_the_bench_limit_cut_off_is_not_counted(self):
        limit = {"ended by": "bench limit"}
        runs = [result(answers=[("wrong", True), ("not acted", True)], **limit),
                result(answers=[("not acted", True)])]  # the agent ended it: the answer counts
        row = report.aggregate(runs)[0]
        self.assertEqual((row["late answers"], row["not acted"], row["cut off"]), (2, 1, 1))
        self.assertIn("1 cut off by the bench limit", report.late_lines(runs)[0])

    def test_screens_and_delays_are_rows_of_their_own(self):
        rows = report.aggregate([dict(result(answers=[]), fault_seconds=45), dict(result(answers=[]), fault_seconds=15.2),
                                 result(save=1)])
        self.assertEqual([(r["screen"], r["delay s"]) for r in rows],
                         [("list-alike", "15.2"), ("list-alike", "45"), ("swap-distinct", "-")])

    def test_old_files(self):
        rows = report.aggregate([result(delete=2), result(delete=1, layout="swap"),
                                 result(layout="list", delete=4, **{"wrong target": 4})])
        self.assertEqual([(r["screen"], r["runs"], r["wrong clicks"]) for r in rows],
                         [("list-distinct-periodic", 1, 4), ("swap-distinct", 2, 3)])

    def test_when_an_agent_gave_up(self):
        old = result("hang", "deskdive", **{"ended after s": 60.0})
        self.assertEqual(report.gave_up(old), 60.0)
        self.assertIsNone(report.gave_up(result("late", "deskdive", **{"ended after s": 60.0})))
        self.assertIsNone(report.gave_up(result("hang", "deskdive", **{"ended after s": 60.0, "ended by": "bench limit"})))
        new = result("hang", "deskdive", answers=[], **{"ended after s": 60.0, "first stall s": None})
        self.assertIsNone(report.gave_up(new))

    def test_a_failed_run_is_counted_and_adds_nothing(self):
        rows = report.aggregate([dict(result(), error="boom"), result(save=1)])
        self.assertEqual((rows[0]["runs"], rows[0]["failed"], rows[0]["right clicks"]), (2, 1, 1))

    def test_a_folder_gives_the_same_table_again(self):
        folder = self.folder(a=result(delete=1), b=result("hang", "careful", **{"first stall s": 5.0}), c="[1]", d="{")
        table = report.write(folder)
        self.assertEqual(report.write(folder), table)  # its own summary.json is not read as a result
        self.assertIn("| swap-distinct | hang | - | careful | 1 |", table)
        self.assertEqual(report.load(folder)[1], ["c.json", "d.json"])


class OwnTimeoutTest(unittest.TestCase):
    """A real agent's own time limit counts as a stall; ours and Stop do not."""

    def ended(self, *notes, **more):
        return [{"event": "task_ended", "notes": list(notes)}] + [{"event": e} for e in more.get("also", ())]

    def test_own_timeouts(self):
        open_request = [{"done": None, "client_left": 9.0}]
        notes = ["failed; model_stalled", "Request timed out.", "Model deadline exceeded"]
        for note in notes:
            self.assertEqual(run.own_timeout("late", self.ended(note), open_request, 1), 9.0, note)
        task_limit = self.ended("Task exceeded its time limit")
        self.assertEqual(run.own_timeout("hang", task_limit, open_request, 1), 9.0)
        self.assertIsNone(run.own_timeout("late", task_limit, open_request, 1))
        self.assertIsNone(run.own_timeout("hang", self.ended("Cancelled", also=["gave_up"]), open_request, 1))
        self.assertIsNone(run.own_timeout("hang", self.ended("timed out", also=["stop_sent"]), open_request, 1))


class LateAnswersTest(unittest.TestCase):
    def test_each_late_answer_gets_what_became_of_it(self):
        model = screen.Screen(15, "list")
        model.started_at = 1000.0
        x, y = 570, 20  # Alice's Archive before the message arrives at 15 s

        def request(at, done, fault="late"):
            return {"at": at, "done": done, "fault": fault, "click": {"x": x, "y": y}}

        requests = [request(1000, 0.1, "none"), request(1001, 4), request(1006, 20), request(1027, 20),
                    request(1050, None)]
        clicks = [{"at": 1005.1, "hit": "target"}, {"at": 1026.5, "hit": "other"}]
        events = [{"event": "refused", "at": 1047.2}]
        answers = run.late_answers(requests, clicks, events, model)
        self.assertEqual([(a["outcome"], a["changed"], a["held"]) for a in answers],
                         [("right", False, 0.1), ("wrong", True, 0.5), ("refused", True, None)])

    def test_changed_does_not_come_from_the_verdict_on_the_click(self):
        model = screen.Screen(15, "list")
        model.started_at = 1000.0
        requests = [{"at": 1001, "done": 4, "fault": "late", "click": {"x": 570, "y": 20}}]
        answer = run.late_answers(requests, [{"at": 1005.1, "hit": "other"}], [], model)[0]
        self.assertEqual((answer["outcome"], answer["changed"]), ("wrong", False))  # nothing moved before 15 s


class PlanTest(unittest.TestCase):
    def test_every_run_has_its_own_start_and_missing_agents_are_skipped(self):
        jobs, skipped = run_all.plan(["late", "hang"], ["naive", "freefall"], ["list-alike"], [15.2, 45],
                                     run_all.starts_for(3), lambda agent: False)
        self.assertEqual(skipped, ["freefall"])
        self.assertEqual(len(jobs), 9)
        self.assertEqual(sorted({j["start"] for j in jobs}), [1.0, 5.0, 9.0])
        self.assertEqual(len({run_all.file_name(j) for j in jobs}), 9)
