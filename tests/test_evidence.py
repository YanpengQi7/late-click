"""evidence.py: what it copies, and that nothing which names this computer gets through."""
import contextlib
import getpass
import io
import json
import os
import socket
import tempfile
import unittest
from unittest import mock

import evidence
import report

USERS, TMP = "/" + "Users", "/private" + "/tmp"  # in two parts, so that a search for real paths does not find this file
TRACEBACK = 'File "%s/agents/venv/lib/x.py", line 3, in run'


class CleanTest(unittest.TestCase):
    def test_paths_and_names_are_replaced(self):
        home, host = os.path.expanduser("~"), socket.gethostname()
        dirty = {"events": [{"text": TRACEBACK % evidence.ROOT}, {"text": home + "/.local/share/python"},
                            "at %s as %s" % (host, getpass.getuser().upper()), TMP + "/lc-1/x /var/folders/a/b/T/lc-2"]}
        self.assertTrue(evidence.names_this_computer(json.dumps(dirty)))
        text = json.dumps(evidence.clean(dirty))
        self.assertFalse(evidence.names_this_computer(text), text)
        self.assertIn("<repo>/agents/venv/lib/x.py", text)
        self.assertIn("~/.local/share/python", text)

    def test_what_counts_as_left(self):
        for text in (USERS + "/someone/x", "/home/someone/x", "/tmp/x", "/private/var/folders/x/y", socket.gethostname().lower()):
            self.assertTrue(evidence.names_this_computer("a " + text), text)
        self.assertFalse(evidence.names_this_computer("<repo>/a ~/b <tmp> /usr/bin/python3 http://127.0.0.1:1/v1"))


    def test_what_an_agent_prints_about_an_account(self):
        # in parts, so that a search for real ones does not find this file
        address, session, request = "some.one" + "@" + "mail.org", "0f8fad5b-d9cb-469f-" + "a165-70867728950e", "req_" + "011CTabc9XyZ12345678"
        for text, new in ((address, "<e-mail>"), (session, "<id>"), (request, "<id>"), ("sk-" + "ant-REDACTED", "<key>"),
                          ("Bearer " + "abcdefgh12345678", "<key>")):
            with self.subTest(text):
                self.assertTrue(evidence.names_this_computer("x %s y" % text))
                self.assertEqual(evidence.clean("x %s y" % text), "x %s y" % new)
        for text in ('"session' + '_id":"[masked]"', '{"type":"rate' + '_limit_event"'):  # nothing replaces these, so the copy fails
            self.assertTrue(evidence.names_this_computer(evidence.clean(text)), text)
        self.assertFalse(evidence.names_this_computer("req_1 msg_size 1798748702.300 image/png;base64 actions@v4 sk-learn"))

    def test_the_log_of_an_agent_is_cut_to_what_it_said_and_ran(self):
        def line(kind, content):
            return '{"type":"%s","session' % kind + '_id":"x","message":{"content":[%s' % content
        lines = ["Done.", line("system", '"cwd":"/x"'), line("assistant", '{"type":"text","text":"I \\"see\\" it."}]}}'),
                 line("assistant", '{"type":"tool_use","name":"Bash","input":{"command":"python3 look.py","desc'),
                 line("user", '{"type":"text","text":"secret"}')]
        self.assertEqual(evidence.own_words(lines), ["Done.", 'said: I "see" it.', "ran: python3 look.py",
                                                     "(2 more lines of the agent's own log are left out)"])
        case = {"case": "late", "process": {"last_lines": lines}}
        result = evidence.clean_check({"schema": 2, "cases": [case, {"case": "hang", "process": None}]})
        self.assertFalse(evidence.names_this_computer(json.dumps(result)))
        self.assertIsNone(result["cases"][1]["process"])
        self.assertEqual(case["process"]["last_lines"], lines)  # the original is as it was


class CopyTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.top = folder.name
        os.makedirs(os.path.join(self.top, "a"))
        os.makedirs(os.path.join(self.top, "stops"))
        self.out = os.path.join(self.top, "out")
        run = {"summary": {"scenario": "hang", "agent": "x"}, "events": [{"text": TRACEBACK % evidence.ROOT}], "secret": 1}
        for name in ("a/one.json", "a/two.json", "three.json", "stops/s1.json", "stops/s2.json"):
            self.write(name, json.dumps(run))
        self.write("a/note.txt", "in " + evidence.ROOT)
        self.write("a/summary.json", "{}")

    def write(self, name, text):
        with open(os.path.join(self.top, name), "w") as f:
            f.write(text)

    def run_it(self):
        with contextlib.redirect_stdout(io.StringIO()):
            evidence.main([self.out, "--from", os.path.join(self.top, "a"), os.path.join(self.top, "three.json"),
                           "--lines", os.path.join(self.top, "stops"), "--raw", "one*"])

    def files(self):
        return sorted(os.path.relpath(os.path.join(top, n), self.out) for top, _, names in os.walk(self.out) for n in names)

    def test_it_copies_and_can_run_again(self):
        expected = ["raw/note.txt", "raw/one.json", "runs/one.json", "runs/three.json", "runs/two.json", "stops.jsonl",
                    "summary.json", "summary.md"]
        for _ in range(2):
            self.run_it()
            self.assertEqual(self.files(), expected)
        with open(os.path.join(self.out, "raw", "one.json")) as f:
            raw = json.load(f)
        self.assertEqual(raw["events"][0]["text"], TRACEBACK % "<repo>")
        self.assertNotIn("secret", raw)
        os.remove(os.path.join(self.top, "a", "two.json"))
        self.run_it()
        self.assertNotIn("runs/two.json", self.files())

    def test_results_of_toolrun_are_copied_whole(self):
        """And without a table, because report.py has none for them."""
        result = {"schema": 1, "marks": [], "requests": [{"id": 1, "t": 0.1}], "last_lines": [
            TRACEBACK % evidence.ROOT, "    for event in runner.run(session_id=session.id):"]}
        self.write("one-run.json", json.dumps(result))
        evidence.main([self.out, "--from", os.path.join(self.top, "one-run.json")])
        self.assertEqual(self.files(), ["runs/one-run.json"])
        with open(os.path.join(self.out, "runs", "one-run.json")) as f:
            self.assertEqual(json.load(f), dict(result, last_lines=[TRACEBACK % "<repo>", "(a line is left out)"]))

    def test_it_fails_when_something_is_left(self):
        with mock.patch.object(evidence, "clean", lambda value: value), self.assertRaises(SystemExit) as e:
            self.run_it()
        self.assertIn("still names this computer", str(e.exception))
        self.assertIn("one.json", str(e.exception))

    def test_pack(self):
        self.run_it()
        runs = os.path.join(self.out, "runs")
        before, files = report.summary_of([runs]), report.files_in(runs) + report.files_in(os.path.join(self.out, "raw"))
        evidence.main([self.out, "--pack", "--keep", "runs/two.json"])
        packed = ["SHA256SUMS", "runs.tar.gz", "runs/two.json", "stops.jsonl", "summary.json", "summary.md"]
        self.assertEqual(self.files(), packed)
        self.assertEqual(evidence.problems(self.out), [])
        self.assertEqual(report.summary_of([runs]), before)  # all runs, not only the one that is a file
        self.assertEqual(report.files_in(runs) + report.files_in(os.path.join(self.out, "raw")), files)
        with open(os.path.join(self.out, "runs.tar.gz"), "rb") as f:
            first = f.read()
        evidence.main([self.out, "--pack", "--keep", "runs/two.json"])  # again, from the archive: the same bytes
        with open(os.path.join(self.out, "runs.tar.gz"), "rb") as f:
            self.assertEqual(f.read(), first)
        evidence.main([self.out, "--pack"])
        self.assertFalse(os.path.exists(runs))
        for folder in (runs, self.out):  # the command of docs/results.md, and the shorter one
            with mock.patch("sys.argv", ["report.py", folder]), contextlib.redirect_stdout(io.StringIO()) as printed:
                report.main()
            self.assertEqual(printed.getvalue(), before[0])
        evidence.main([self.out, "--pack", "--keep", "runs/two.json"])
        self.write("out/runs/two.json", "{}")
        self.assertEqual(evidence.problems(self.out), ["runs/two.json is not the one in the archive"])
        with self.assertRaises(SystemExit):
            evidence.main([self.out, "--pack", "--keep", "runs/nine.json"])
        self.run_it()  # new runs: the old archive goes
        self.assertNotIn("runs.tar.gz", self.files())

    def test_a_file_that_was_there_before_is_checked_too(self):
        os.makedirs(self.out)
        self.write("out/commands.txt", "cd " + evidence.ROOT)
        with self.assertRaises(SystemExit):
            self.run_it()


if __name__ == "__main__":
    unittest.main()
