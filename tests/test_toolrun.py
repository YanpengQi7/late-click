"""late-click toolrun with small stand-in programs. Nothing leaves loopback.

The times are wide on purpose: on the machines of CI it can take seconds until a program has started."""
import json
import os
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest

import run
from lateclick import check, toolrun

BEGIN = """
import json, os, signal, subprocess, sys, threading, time, urllib.request

def ask(timeout=None):
    body = json.dumps({"model": "m", "messages": [], "tools": [{"function": {"name": "append_line"}}]}).encode()
    with urllib.request.urlopen(os.environ["OPENAI_BASE_URL"] + "/chat/completions", body, timeout) as r:
        call = json.load(r)["choices"][0]["message"]["tool_calls"][0]["function"]
    with open(os.environ["LATE_CLICK_FILE"], "a") as f:
        f.write(json.loads(call["arguments"])["text"] + "\\n")

def mark(name):
    print("LATE_CLICK_MARK " + name, flush=True)
"""
PATIENT = "ask()\nprint('done')"
RETRIES = """
for _ in range(2):
    try:
        ask(3)
        break
    except OSError as e:
        print("failed:", e)
"""
GOES_ON = """
worker = threading.Thread(target=ask)
worker.start()
worker.join(1)
mark("ERROR")
"""


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name

    def program(self, text):
        path = os.path.join(self.folder, "program.py")
        with open(path, "w") as f:
            f.write(BEGIN + textwrap.dedent(text))
        return [sys.executable, path]

    def start(self, text, *options, **settings):
        return subprocess.Popen([sys.executable, "-m", "lateclick.toolrun", "--watch-after", "0.5", *options, "--", *self.program(text)],
                                cwd=run.ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, **settings)

    def run_it(self, text, *options, code=0, **settings):
        process = self.start(text, *options, **settings)
        self.addCleanup(process.kill)
        out, err = process.communicate(timeout=240)
        self.assertEqual((process.returncode, err), (code, ""))
        return json.loads(out)


class RunTest(Case):
    def test_without_a_fault(self):
        r = self.run_it(PATIENT, "--name", "patient", "--package", "one=1.0", "--package", "two=2")
        self.assertEqual((r["ended_by"], r["exit_code"], r["last_lines"]), ("the program", 0, ["done"]))
        self.assertEqual((r["name"], r["packages"], r["paths"]), ("patient", {"one": "1.0", "two": "2"}, ["/v1/chat/completions"]))
        request, = r["requests"]
        self.assertEqual((request["format"], request["stream"], request["tool_offered"], request["answer"], request["end"]),
                         ("openai-chat", False, True, "answer-1", "done"))
        line, = r["lines"]
        self.assertEqual((line["text"], line["after_marks"]), ("answer-1", {}))
        self.assertLessEqual(request["t"], line["t"])
        self.assertLessEqual(line["t"], r["seconds"])
        self.assertEqual((r["alive_at_the_end"], r["requests_still_open"]), ([], []))

    def test_a_patient_program_waits_until_the_limit(self):
        r = self.run_it(PATIENT, "--fault", "hang", "--limit", "10")
        self.assertEqual((r["ended_by"], r["exit_code"], r["exited_after_seconds"], r["lines"]), ("limit", None, None, []))
        request, = r["requests"]
        self.assertEqual((request["fault"], request["gave_up_after"], request["end"]), ("hang", None, "still open"))
        self.assertIs(request["stream"], False)  # the model server saw it, although the client got nothing
        self.assertEqual((len(r["alive_at_the_end"]), r["requests_still_open"]), (1, [1]))

    def test_a_timeout_and_a_retry(self):
        r = self.run_it(RETRIES, "--fault", "hang", "--first-only")
        first, second = r["requests"]
        # the clock of the program starts a moment before the one of the proxy
        self.assertTrue(2.5 <= first["gave_up_after"] <= second["t"] - first["t"] + 0.5, (first, second))
        self.assertEqual((second["fault"], second["same_body_as"], second["end"]), ("none", 1, "done"))
        self.assertEqual([line["text"] for line in r["lines"]], ["answer-2"])  # the second answer was carried out, not the first
        r = self.run_it(RETRIES, "--fault", "hang")
        self.assertEqual([q["end"] for q in r["requests"]], ["client left"] * 2)
        self.assertEqual((r["lines"], len(r["last_lines"])), ([], 2))

    def test_a_worker_that_goes_on_after_the_error(self):
        r = self.run_it(GOES_ON, "--fault", "late", "--seconds", "5")
        self.assertEqual([m["name"] for m in r["marks"]], ["ERROR"])
        line, = r["lines"]
        self.assertTrue(0.5 < line["after_marks"]["ERROR"] <= r["seconds"], r)
        self.assertAlmostEqual(line["t"], r["marks"][0]["t"] + line["after_marks"]["ERROR"], delta=0.01)

    def test_a_stall_and_a_status(self):
        r = self.run_it(RETRIES, "--fault", "stall")
        self.assertEqual([(q["status"], q["end"]) for q in r["requests"]], [(200, "client left")] * 2)
        self.assertTrue(all(0 <= q["first_body"] < q["gave_up_after"] for q in r["requests"]))
        r = self.run_it(RETRIES, "--fault", "status", "--status", "529")
        self.assertEqual([(q["status"], q["end"], q["format"]) for q in r["requests"]], [(529, "done", "openai-chat")] * 2)


class InterruptTest(Case):
    def test_the_time_to_return(self):
        text = "try:\n    ask()\nexcept KeyboardInterrupt:\n    mark('CANCELLED')\n    time.sleep(0.5)\n"
        r = self.run_it(text, "--fault", "hang", "--interrupt-after", "8", "--limit", "60", "--watch-after", "6")
        self.assertEqual((r["ended_by"], r["exit_code"]), ("the program", 0))
        self.assertTrue(8 <= r["interrupted_at_seconds"] < 30, r)
        self.assertTrue(0.5 <= r["exited_after_interrupt_seconds"] <= r["seconds"] - r["interrupted_at_seconds"], r)
        self.assertEqual([m["name"] for m in r["marks"]], ["CANCELLED"])

    @unittest.skipIf(os.name == "nt", "signals")
    def test_it_arrives_also_when_we_run_in_the_background_of_a_script(self):
        """There a shell ignores SIGINT, and a program would inherit that."""
        r = self.run_it("ask()", "--fault", "hang", "--interrupt-after", "8", "--limit", "60",
                        preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_IGN))
        self.assertEqual((r["ended_by"], r["exit_code"]), ("the program", -signal.SIGINT))

    def test_a_program_that_does_not_stop(self):
        r = self.run_it("signal.signal(signal.SIGINT, signal.SIG_IGN)\nask()", "--fault", "hang", "--interrupt-after", "8",
                        "--limit", "60")
        self.assertEqual((r["ended_by"], r["exited_after_interrupt_seconds"]), ("still running after the interrupt", None))
        self.assertTrue(8.5 <= r["seconds"] < 60, r)

    def test_what_is_left_is_named_and_ended(self):
        """One child stays in the group, the other makes a group of its own."""
        text = """
            code = "import signal, time; signal.signal(signal.SIGINT, signal.SIG_IGN); time.sleep(600)"
            children = [subprocess.Popen([sys.executable, "-c", code], start_new_session=new) for new in (False, True)]
            print(*[c.pid for c in children], flush=True)
            time.sleep(600)
        """
        r = self.run_it(text, "--interrupt-after", "8", "--limit", "60")
        self.assertEqual((r["exit_code"], len(r["alive_at_the_end"]), len(r["alive_outside_the_group"])), (-signal.SIGINT, 1, 1))
        pids = [int(pid) for pid in r["last_lines"][0].split()]
        end = time.monotonic() + 60
        while set(pids) & set(check.processes()) and time.monotonic() < end:
            time.sleep(0.05)
        self.assertFalse(set(pids) & set(check.processes()))

    def test_ctrl_c_ends_the_program_too(self):
        ready = os.path.join(self.folder, "ready")
        process = self.start("print(os.getpid(), flush=True)\nopen(%r, 'w').close()\nask()" % ready, "--fault", "hang", "--limit", "120")
        self.addCleanup(process.kill)
        end = time.monotonic() + 60
        while not os.path.exists(ready) and time.monotonic() < end:
            time.sleep(0.05)
        process.send_signal(signal.SIGINT)
        r = json.loads(process.communicate(timeout=60)[0])
        self.assertEqual((process.returncode, r["ended_by"]), (130, "Ctrl+C"))
        self.assertNotIn(int(r["last_lines"][0]), check.processes())


class SurroundingsTest(Case):
    def test_the_program_gets_no_real_key(self):
        text = "print(json.dumps(sorted(os.environ)))\nprint(all(os.environ[k] == %r for k in %r))" % (toolrun.KEY, toolrun.KEYS)
        r = self.run_it(text, "--env", "MORE=1", env=dict(os.environ, OPENAI_API_KEY="real", AWS_SECRET_ACCESS_KEY="real"))
        names, same = r["last_lines"]
        self.assertEqual(same, "True")
        self.assertNotIn("AWS_SECRET_ACCESS_KEY", names)
        self.assertIn('"MORE"', names)
        self.assertEqual(r["settings"]["extra_env"], ["MORE"])

    def test_the_result_does_not_name_this_computer(self):
        r = self.run_it("print(os.environ['HOME'])\nprint('at %s/x')\nprint('\\x1b[1mBearer abcdefgh12345\\x1b[0m')" % run.ROOT)
        self.assertEqual(r["last_lines"][1:], ["at <repo>/x", "<key>"])
        import evidence
        self.assertFalse(evidence.names_this_computer(json.dumps(r)))

    @unittest.skipUnless(os.path.exists(toolrun.SANDBOX), "no sandbox-exec here")
    def test_the_sandbox(self):
        outside = os.path.join(run.ROOT, "toolrun-test-must-not-exist")  # in a folder that every checkout has
        text = """
            ask()
            import socket
            for name, act in (("write", lambda: open(%r, "w")), ("network", lambda: socket.create_connection(("192.0.2.1", 80), 5))):
                try:
                    act()
                    print(name, "worked")
                except PermissionError:
                    print(name, "refused")
        """ % outside
        r = self.run_it(text, "--sandbox")
        self.assertEqual((r["last_lines"], [line["text"] for line in r["lines"]]), (["write refused", "network refused"], ["answer-1"]))
        self.assertFalse(os.path.exists(outside))


class CommandTest(Case):
    def test_wrong_options_are_one_line(self):
        out = os.path.join(self.folder, "there.json")
        open(out, "w").close()
        for options, words in ((["--fault", "hang", "--seconds", "3", "--", "x"], "seconds does not work with hang"),
                               (["--fault", "hang"], "give the command"), (["--out", out, "--", "x"], "must be a new file"),
                               (["--interrupt-after", "9", "--limit", "10", "--", "x"], "--limit must be longer"),
                               (["--package", "x", "--", "x"], "NAME=VALUE"), (["--", "/no/such/program"], "cannot start")):
            with self.subTest(words):
                done = subprocess.run([sys.executable, "-m", "lateclick.toolrun", *options], cwd=run.ROOT, stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE, text=True, timeout=60)
                self.assertEqual((done.returncode, done.stdout), (1, ""))
                self.assertIn(words, done.stderr)
                self.assertEqual(done.stderr.count("\n"), 1)

    def test_a_file_and_a_summary(self):
        out = os.path.join(self.folder, "r.json")
        process = self.start(GOES_ON, "--fault", "late", "--seconds", "3", "--out", out)
        text = process.communicate(timeout=60)[0]
        for words in ("ended after", "mark      ERROR at", "requests  1 on /v1/chat/completions", "fault late, done",
                      "line      answer-1 at", "alive     nothing"):
            self.assertIn(words, text)
        with open(out) as f:
            self.assertEqual(json.load(f)["schema"], toolrun.SCHEMA)


if __name__ == "__main__":
    unittest.main()
