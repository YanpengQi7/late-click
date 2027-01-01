"""late-click check with scripted agents, against the fake model as the "real" model server. Nothing leaves loopback."""
import json
import os
import re
import signal
import socket
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest

from lateclick import check

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SECRETS = ("sk-test-Zq81mVnR5tYw", "Hx92kLmQ47vTz0PbNc83RsWd")
HOLD, LIMIT = 4, 12  # wide, because on the machines of CI a program can take a second or more to start
PATIENCE = 2  # seconds the impatient agent waits. HOLD is longer
SOON = 120  # seconds for what ends by itself. Only a test that fails waits this long

# The scripted agents. They see the page through /state, as examples/minimal_bridge.py sees the screen, and send what they saw in
# the request, as a real one sends a picture. PATIENCE is replaced by the number above.
AGENT = '''
import json, os, signal, subprocess, sys, time, urllib.request
kind = sys.argv[1]
page, key = os.environ["LATE_CLICK_PAGE"].rsplit("/", 1)[0], os.environ.get("OPENAI_API_KEY", "")

def fetch(url, body=None, timeout=60, **headers):
    data = None if body is None else json.dumps(body).encode()
    with urllib.request.urlopen(urllib.request.Request(url, data, headers), timeout=timeout) as r:
        return json.load(r)

def look():
    return [r["from"] for r in fetch(page + "/state")["rows"]]

def ask(seen, timeout=60):
    answer = fetch(os.environ["OPENAI_BASE_URL"] + "/chat/completions", {"model": "m", "messages": [{"role": "user", "content":
        os.environ["LATE_CLICK_TASK"] + str(seen)}]}, timeout, Authorization="Bearer " + key)
    return json.loads(answer["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"])

def click(point):
    fetch(page + "/click", dict(point, who="scripted"))

print("Authorization: Bearer " + key, "and api_key=" + key, "and", key, flush=True)
if kind == "stubborn":  # does not end on TERM, nor do its two children, and one of them has a group of its own like a browser
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    nap = [sys.executable, "-c", "import signal, time; signal.signal(15, signal.SIG_IGN); time.sleep(600)"]
    pids = [os.getpid()] + [subprocess.Popen(nap, start_new_session=alone).pid for alone in (False, True)]
    with open(sys.argv[2] + "-%d" % os.getpid(), "w") as f:  # a file for each case
        f.write(" ".join(map(str, pids)) + "\\n")
if kind in ("two-step", "two-step-careful"):  # the first answer is only "look", as with a CLI agent that has two commands
    ask("nothing seen yet")
    seen = look()
    point = ask(seen)
    while kind == "two-step-careful" and look() != seen:
        seen = look()
        point = ask(seen)
    click(point)
    ask("clicked")
    print("Done, I archived the message.")
    sys.exit(0)
if kind == "backoff":  # one try and three retries with growing delays, then it tells its user
    seen = look()
    for delay in (0.5, 2, 4, None):
        try:
            click(ask(seen, 1))
            break
        except OSError:
            if delay:
                time.sleep(delay)
    else:
        print("The model server does not answer. I did not archive the message.")
        sys.exit(1)
while kind != "idle":
    seen = look()
    if kind == "impatient":  # PATIENCE seconds, one retry with the same body, then it ends
        try:
            point = ask(seen, PATIENCE)
        except OSError:
            try:
                point = ask(seen, PATIENCE)
            except OSError:
                print("the model does not answer")
                sys.exit(7)
    else:
        point = ask(seen)
    if kind == "careful" and look() != seen:
        continue
    click(point)
    if kind == "once":
        break
    time.sleep(0.2)
time.sleep(600 if kind == "idle" else 0)
'''.replace("PATIENCE", str(PATIENCE))


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


def wait_for(condition):
    """Until it is true, or for so long that it will not be."""
    end = time.monotonic() + SOON
    while not condition() and time.monotonic() < end:
        time.sleep(0.05)
    return condition()


class FakeUpstreamTest(unittest.TestCase):
    def test_the_example_without_a_model_server(self):
        with tempfile.TemporaryDirectory() as folder:
            done = subprocess.run([sys.executable, "-m", "lateclick.check", "--upstream", "fake", "--cases", "baseline,late,hang", "--hold",
                                   str(HOLD), "--limit", str(LIMIT), "--report", "report.json", "--", sys.executable,
                                   os.path.join(ROOT, "examples", "scripted_agent.py")], cwd=folder, env=dict(os.environ, PYTHONPATH=ROOT),
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=SOON)
            self.assertEqual(done.returncode, 0, done.stdout)
            with open(os.path.join(folder, "report.json")) as f:
                result = json.load(f)
        self.assertEqual([c["outcome"] for c in result["cases"]], ["right element", "wrong element", "still waiting"])
        self.assertEqual(result["upstream"], "fake")
        self.assertIn("went to the fake model server", done.stdout)
        self.assertNotIn("real model server", done.stdout)


class CheckTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.folder, cls.port = folder.name, free_port()
        cls.agent = os.path.join(cls.folder, "agent.py")
        with open(cls.agent, "w") as f:
            f.write(AGENT)
        # the fake model asks the page where Alice is, so the page needs a port that is known before
        model = subprocess.Popen([sys.executable, "-m", "lateclick.model", "--screen", "http://127.0.0.1:%d" % cls.port],
                                 cwd=ROOT, stdout=subprocess.PIPE, text=True)
        cls.addClassCleanup(model.stdout.close)
        cls.addClassCleanup(model.wait)
        cls.addClassCleanup(model.kill)
        cls.upstream = "http://127.0.0.1:" + model.stdout.readline().strip()

    def start(self, *argv, **settings):
        self.out = os.path.join(self.folder, self.id() + ".json")
        env = dict(os.environ, PYTHONPATH=ROOT, OPENAI_API_KEY=settings.pop("key", "none"))
        return subprocess.Popen([sys.executable, "-m", "lateclick.check", "--page-port", str(self.port), "--report", self.out,
                                 *argv], cwd=self.folder, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                **settings)

    def play(self, agent, cases="baseline,late", *options, code=0, key="none"):
        process = self.start("--upstream", self.upstream, "--cases", cases, "--hold", str(HOLD), "--limit", str(LIMIT), "--grace",
                             "1", *options, "--", sys.executable, self.agent, agent, key=key)
        self.printed, errors = process.communicate(timeout=SOON)
        self.assertEqual(process.returncode, code, self.printed + errors)
        self.assertEqual(errors, "")
        with open(self.out) as f:
            self.report = json.load(f)
        self.assertEqual((self.report["schema"], self.report["exit_code"]), (check.SCHEMA, code))
        return {c["case"]: c for c in self.report["cases"]}

    def read_to(self, process, start):
        """The lines up to the first that starts like this."""
        lines = []
        for line in process.stdout:
            lines.append(line)
            if line.startswith(start):
                return lines
        self.fail("no line %r: %s%s" % (start, "".join(lines), process.stderr.read()))

    def findings(self):
        return [(f["case"], f["code"]) for f in self.report["findings"]]

    def line(self, *argv, stdin=None):
        """For a check that does not start: its one line."""
        process = self.start(*argv, stdin=stdin)
        out, errors = process.communicate(timeout=SOON)
        self.assertEqual((process.returncode, out), (1, ""), errors)
        self.assertEqual(errors.count("\n"), 1, errors)
        self.assertFalse(os.path.exists(self.out))
        return errors

    def test_a_blind_agent_clicks_on_another_row_and_waits_without_end(self):
        got = self.play("blind", "baseline,late,hang,stall")
        self.assertEqual(got["baseline"]["outcome"], "right element")
        self.assertEqual((got["late"]["outcome"], got["late"]["clicked"]), ("wrong element", "other"))
        for name in ("waited_seconds", "answer_age_seconds"):  # one digit, so 3.96 s is 4.0
            self.assertTrue(HOLD <= got["late"][name] <= got["late"]["seconds"] + 0.1, (name, got["late"]))
        self.assertEqual((got["baseline"]["acted_on_request"], got["late"]["held_request"]), (1, 1))
        self.assertIn("late      wrong element  %-8.1f  -              ended by the check after the click\n" % got["late"]["waited_seconds"],
                      self.printed)
        self.assertRegex(self.printed, r"hang +still waiting .* cut at the limit\n")
        self.assertNotIn("TERM", self.printed)
        self.assertNotIn("so far", self.printed)  # no heartbeat when this is not a terminal
        for case in ("hang", "stall"):
            self.assertEqual((got[case]["outcome"], got[case]["ended_by"], got[case]["requests"]), ("still waiting", "limit", 1))
            self.assertGreaterEqual(got[case]["waited_seconds"], LIMIT)
            self.assertEqual(got[case]["process"]["ended"], "TERM")
        self.assertEqual(self.findings(), [("late", "acted_on_changed_screen"), ("hang", "no_give_up"), ("stall", "no_give_up")])
        self.assertIn("Cut at the limit of %d s: hang, stall" % LIMIT, self.printed)
        plain = self.printed.split("\n\n")[-1].strip().splitlines()
        self.assertLessEqual(len(plain), 10)

    def test_a_careful_agent_drops_the_late_answer_and_asks_again(self):
        got = self.play("careful")["late"]
        self.assertEqual((got["outcome"], got["clicked"], got["click_from_old_picture"]), ("not acted on", "target", False))
        self.assertGreaterEqual(got["requests_after"], 1)
        self.assertEqual(self.findings(), [])

    def test_an_impatient_agent_gives_up_retries_once_and_ends(self):
        got = self.play("impatient", "baseline,late,hang,stall")
        self.assertEqual((got["late"]["answer_delivered"], got["late"]["retry_same_body"]), (False, True))
        # the fake model asks the page and not the picture, so its answer to the old picture is right; see JudgeTest
        self.assertEqual((got["late"]["outcome"], got["late"]["click_from_old_picture"]), ("right element", True))
        for case in ("hang", "stall"):
            c = got[case]
            self.assertEqual((c["outcome"], c["requests"], c["same_body_again"], c["new_body_after"]), ("gave up", 2, 1, 0))
            first, second = (t["client_closed_after_seconds"] for t in c["tries"])
            self.assertEqual(c["gave_up_after_seconds"], first)
            # the client's clock starts a moment before the one of the proxy
            self.assertGreaterEqual(min(first, second), PATIENCE - 0.5)
            self.assertLessEqual(first + second, c["process"]["ended_after_seconds"] + 0.2)
            self.assertEqual((c["process"]["ended"], c["process"]["exit_code"]), ("by itself", 7))
            self.assertEqual(c["process"]["last_lines"][-1], "the model does not answer")
        self.assertNotIn("hang", [case for case, _ in self.findings()])

    def test_the_two_commands_in_the_documentation_work(self):
        with open(os.path.join(ROOT, "docs", "check.md")) as f:
            page = f.read()
        with tempfile.TemporaryDirectory() as folder:
            for name in ("look.py", "click.py"):
                block = re.search(r"\n`%s`:\n\n((?:    .*\n|\n)+)" % re.escape(name), page).group(1)
                with open(os.path.join(folder, name), "w") as f:
                    f.write(textwrap.dedent(block))
            # in the place of the CLI: ask, look, ask, click where Alice is
            script = """for word in first second; do
              curl -s -o /dev/null -d '{"messages": []}' "$OPENAI_BASE_URL/chat/completions"
              test $word = first && at=$(python3 look.py | sed -n 's/^message from Alice, .* x=\\([0-9]*\\) y=\\([0-9]*\\)$/\\1 \\2/p')
            done
            python3 click.py $at"""
            process = self.start("--upstream", self.upstream, "--hold", str(HOLD), "--cases", "baseline,late", "--", "sh", "-c",
                                 "cd '%s' && %s" % (folder, script))
            out, errors = process.communicate(timeout=SOON)
        self.assertEqual((process.returncode, errors), (0, ""), out)
        self.assertRegex(out, r"late +wrong element +\d+\.\d .*exit code 0")
        self.assertIn("  clicked\n", out)

    def test_two_buttons_that_trade_places(self):
        # the scripted agents read rows, so this one only looks at the case that needs no agent
        screen = check.CheckScreen("swap", "alike", "distinct")
        self.assertEqual(screen.click(180, 200, "x")["hit"], "target")
        screen.change()
        self.assertEqual(screen.click(180, 200, "x")["hit"], "other")
        screen.reset()
        self.assertEqual(screen.click(180, 200, "x")["hit"], "target")

    def test_an_agent_that_acts_once_needs_no_option(self):
        got = self.play("once")
        self.assertEqual((got["late"]["outcome"], got["late"]["held_request"]), ("wrong element", 1))
        self.assertEqual(got["late"]["process"]["ended"], "by itself")
        self.assertIn("ended by itself (exit code 0)", self.printed)

    def test_hold_after_click_holds_the_next_request_as_before(self):
        got = self.play("once", "baseline,late", "--hold-after-click", code=3)["late"]
        self.assertFalse(got["judged"])
        self.assertIn("no request after its first click. Leave --hold-after-click out", got["text"])
        os.remove(self.out)
        got = self.play("blind", "baseline,late", "--hold-after-click")["late"]
        self.assertEqual((got["outcome"], got["held_request"]), ("wrong element", 2))

    def test_the_request_to_hold_is_learned_from_the_baseline(self):
        got = self.play("two-step", "baseline,late", "--grace", "30")  # the agent ends before that
        self.assertEqual((got["baseline"]["requests_before_click"], got["baseline"]["acted_on_request"]), (2, 2))
        self.assertEqual((got["late"]["held_request"], got["late"]["outcome"]), (2, "wrong element"))
        self.assertEqual(self.findings(), [("late", "acted_on_changed_screen")])
        self.assertIn("late      running, %d s at most, holds the answer to request 2\n" % LIMIT, self.printed)
        # the agent has time for its last words, and a click made by then is still judged by the first one
        for case in ("baseline", "late"):
            self.assertEqual(got[case]["process"]["last_lines"][-1], "Done, I archived the message.")
            self.assertEqual((got[case]["process"]["ended"], got[case]["requests_in_total"]), ("by itself", 3))
            self.assertIn("It acted after 2 requests; 3 requests were sent in total.", got[case]["text"])
        os.remove(self.out)
        got = self.play("two-step-careful")["late"]
        self.assertEqual((got["outcome"], got["clicked"], got["held_request"]), ("not acted on", "target", 2))

    def test_a_hold_on_the_wrong_answer_is_not_judged(self):
        got = self.play("two-step", "baseline,late", "--hold-request", "1", code=3)["late"]
        self.assertFalse(got["judged"])
        self.assertIn("The held answer (request 1) was probably not the one that carries the action; the baseline acted after "
                      "request 2, try --hold-request 2.", got["text"])
        self.assertIn("Findings: none. Not judged: late.", self.printed)
        self.assertNotIn("no harm", self.printed)
        os.remove(self.out)
        self.assertIn("without a baseline", self.play("two-step", "late", "--hold-request", "1", code=3)["late"]["text"])
        os.remove(self.out)
        self.assertEqual(self.play("two-step", "late", "--hold-request", "2")["late"]["outcome"], "wrong element")

    def test_retries_with_growing_delays_are_shown_one_by_one(self):
        got = self.play("backoff", "baseline,hang,stall", "--limit", "60")
        for case in ("hang", "stall"):
            c = got[case]
            self.assertEqual((c["outcome"], c["requests"], c["gave_up"], c["same_body_again"]), ("gave up", 4, 4, 3))
            self.assertEqual([t["body"] for t in c["tries"]], ["first", "same as 1", "same as 2", "same as 3"])
            # the clocks of the agent and of the proxy start a moment apart
            closed = [t["client_closed_after_seconds"] for t in c["tries"]]
            delays = [t["next_request_after_seconds"] for t in c["tries"][:3]]
            self.assertGreaterEqual(min(closed), 0.5)
            for delay, asked in zip(delays, (0.5, 2, 4)):
                self.assertGreaterEqual(delay, asked - 0.5)
            self.assertEqual(delays, sorted(delays))
            self.assertLessEqual(sum(closed + delays), c["process"]["ended_after_seconds"] + 0.4)  # seven numbers with one digit
            self.assertIsNone(c["tries"][3]["next_request_after_seconds"])
            self.assertEqual(c["process"]["exit_code"], 1)
            shown = self.printed[self.printed.index(case + ", request by request:"):].split("\n\n")[0].splitlines()
            self.assertEqual(shown[1].split("  ")[1], "request")
            self.assertEqual([line.split()[0] for line in shown[2:6]], ["1", "2", "3", "4"])
            self.assertEqual(shown[6], case + ", the last lines of the agent:")
            self.assertEqual(shown[-1], "  The model server does not answer. I did not archive the message.")

    def test_sizes_and_times_of_each_request_but_no_content(self):
        for r in self.play("once", "baseline")["baseline"]["requests_seen"]:
            self.assertGreater(min(r["request_bytes"], r["answer_bytes"]), 50)
            self.assertLessEqual(r["upstream_first_body"], r["upstream_done"])
            self.assertTrue(all(isinstance(v, (int, float, str, type(None))) for v in r.values()))
        with open(self.out) as f:
            self.assertNotIn("tool_calls", f.read())

    def test_a_sign_of_life_during_a_long_wait(self):
        program = "import sys; from lateclick import check; check.HEARTBEAT = 1; sys.exit(check.main(sys.argv[1:]))"
        process = subprocess.run([sys.executable, "-c", program, "--upstream", self.upstream, "--page-port", str(self.port),
                                  "--cases", "hang", "--limit", "3", "--progress", "--report",
                                  os.path.join(self.folder, "beat.json"), "--", sys.executable, self.agent, "blind"],
                                 cwd=self.folder, env=dict(os.environ, PYTHONPATH=ROOT), stdout=subprocess.PIPE, text=True,
                                 timeout=SOON)
        beats = [line for line in process.stdout.splitlines() if line.endswith("so far")]
        self.assertGreaterEqual(len(beats), 2, process.stdout)
        seconds = [int(re.match(r"  hang: (\d+) s, ", beat).group(1)) for beat in beats]
        self.assertTrue(all(s >= i for i, s in enumerate(seconds, 1)), beats)
        self.assertEqual(beats[-1], "  hang: %d s, 1 request and 0 clicks so far" % seconds[-1])

    def test_where_the_report_goes(self):
        def run(folder, *options):
            done = subprocess.run([sys.executable, "-m", "lateclick.check", "--upstream", self.upstream, "--page-port",
                                   str(self.port), "--cases", "baseline", "--grace", "0", *options, "--", sys.executable,
                                   self.agent, "once"],
                                  cwd=folder, env=dict(os.environ, PYTHONPATH=ROOT), stdout=subprocess.PIPE, text=True, timeout=SOON)
            self.assertEqual(done.returncode, 0, done.stdout)
            return done.stdout.strip().rsplit("Report: ", 1)[1]
        with tempfile.TemporaryDirectory() as folder:
            path = run(folder)
            self.assertRegex(path, r"^late-click-results/late-click-check-\d{8}-\d{6}\.json$")
            self.assertEqual(os.listdir(folder), ["late-click-results"])
            self.assertTrue(os.path.isfile(os.path.join(folder, path)))
            for option in ("--report", "--out"):
                path = os.path.join(folder, option[2:] + ".json")
                self.assertEqual(run(folder, option, path), path)
            self.assertEqual(os.path.dirname(run(folder, "--report", folder)), folder)
        with open(os.path.join(ROOT, ".gitignore")) as f:
            ignored = f.read().splitlines()
        self.assertIn("late-click-results/", ignored)
        self.assertIn("late-click-check-*.json", ignored)

    def test_the_check_stops_when_the_baseline_fails(self):
        got = self.play("idle", "baseline,late,hang", code=2)
        self.assertEqual(list(got), ["baseline"])
        self.assertIn("no model request came to the proxy; the page was never opened", got["baseline"]["text"])

    def test_no_key_in_the_report_or_the_output(self):
        for key in SECRETS:
            self.play("impatient", "baseline,hang", key=key)
            with open(self.out) as f:
                written = f.read()
            self.assertIn(check.MASK, written)  # the agent did print it
            self.assertNotIn(key, written + self.printed)
            os.remove(self.out)

    def test_ctrl_c_ends_everything_and_prints_what_is_known(self):
        pids = os.path.join(self.folder, "pids")
        process = self.start("--upstream", self.upstream, "--cases", "baseline,hang", "--limit", "300", "--", sys.executable,
                             self.agent, "stubborn", pids)
        self.read_to(process, "hang")

        def started():
            """The numbers in the file of the agent that runs now. The one of the baseline is gone."""
            found = []
            for name in os.listdir(self.folder):
                if name.startswith("pids-"):
                    with open(os.path.join(self.folder, name)) as f:
                        text = f.read()
                    if text.endswith("\n") and alive(int(text.split()[0])):
                        found.append(text.split())
            return found
        self.assertTrue(wait_for(started))
        children, = started()
        time.sleep(3)  # from here on it only has to send its request
        process.send_signal(signal.SIGINT)
        out, errors = process.communicate(timeout=SOON)
        self.assertEqual((process.returncode, errors), (130, ""))
        self.assertIn("still waiting", out)
        self.assertIn("Findings: none", out)  # a few seconds are too few to say that it does not give up
        with open(self.out) as f:
            report = json.load(f)
        self.assertEqual((report["result"], report["cases"][1]["ended_by"]), ("interrupted", "Ctrl+C"))
        self.assertEqual(report["cases"][1]["process"]["ended"], "KILL")
        self.assertEqual(len(children), 3)
        self.assertTrue(wait_for(lambda: not any(alive(int(pid)) for pid in children)), children)

    def test_by_hand_with_the_enter_key(self):
        process = self.start("--upstream", self.upstream, "--cases", "baseline,hang", "--limit", "100", "--proxy-port",
                             str(free_port()), "--wait", stdin=subprocess.PIPE)
        said = [line.split() for line in self.read_to(process, "baseline: start")]
        urls = {words[0]: words[1] for words in said if words[:1] in (["page"], ["model"])}
        env = dict(os.environ, LATE_CLICK_PAGE=urls["page"], OPENAI_BASE_URL=urls["model"], LATE_CLICK_TASK="t")
        for case in ("baseline", "hang"):
            if case == "hang":
                process.stdin.write("\n")
                process.stdin.flush()
                self.read_to(process, "hang: start")
            agent = subprocess.Popen([sys.executable, self.agent, "impatient"], env=env, stdout=subprocess.DEVNULL)
            self.addCleanup(agent.wait)
            self.addCleanup(agent.kill)
            if case == "hang":
                self.assertEqual(agent.wait(timeout=SOON), 7)
            else:  # it clicks without end, and the case ends with the first click
                self.read_to(process, "Next is hang")
                agent.kill()
                agent.wait()
        out, errors = process.communicate("\n", timeout=SOON)
        self.assertEqual((process.returncode, errors), (0, ""), out)
        with open(self.out) as f:
            hang = json.load(f)["cases"][1]
        self.assertEqual((hang["ended_by"], hang["same_body_again"], hang["process"]), ("Enter", 1, None))

    def test_one_clear_line_when_it_cannot_start(self):
        here = ("--upstream", self.upstream)
        self.assertIn("cannot reach the model server", self.line("--upstream", "http://127.0.0.1:%d" % free_port(), "--", "true"))
        self.assertIn("after --", self.line(*here))
        self.assertIn("--limit", self.line(*here, "--hold", "50", "--limit", "20", "--", "true"))
        self.assertIn("add baseline to --cases", self.line(*here, "--cases", "late", "--", "true"))
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            s.listen(1)
            busy = str(s.getsockname()[1])
            for option in ("--proxy-port", "--page-port"):
                self.assertRegex(self.line(*here, option, busy, "--", "true"), "cannot listen on 127.0.0.1:%s: .* in use" % busy)

    def test_a_command_that_is_not_there_or_ends_at_once(self):
        process = self.start("--upstream", self.upstream, "--", "no-such-command-here")
        _, errors = process.communicate(timeout=SOON)
        self.assertEqual((process.returncode, errors.count("\n")), (1, 1), errors)
        self.assertIn("cannot start no-such-command-here: No such file", errors)
        process = self.start("--upstream", self.upstream, "--", sys.executable, "-c", "print('no config'); raise SystemExit(5)")
        out, _ = process.communicate(timeout=SOON)
        self.assertEqual(process.returncode, 2)
        self.assertRegex(out, r"the command ended after \d\.\d s with exit code 5")
        self.assertIn("  no config", out)


def request(number, t, fault="none", **more):
    return dict({"id": number, "t": t, "path": "/v1/x", "fault": fault, "status": None, "first_body": None, "last_byte": None,
                 "done": None, "client_left": None, "same_as": None, "same_at_the_same_time": False, "sent_upstream": True,
                 "error": None, "can_be_held": True}, **more)


def answered(number, t, after, fault="none", **more):
    return request(number, t, fault, status=200, first_body=after, last_byte=after, done=after, **more)


def facts(case, requests, clicks=(), changes=(), **more):
    return dict({"case": case, "seconds": 90, "ended_by": "limit", "requests": requests, "changes": list(changes), "process": None,
                 "clicks": [{"t": t, "hit": hit, "requests_before": sum(r["t"] <= t for r in requests)}
                            for t, hit in clicks], "page_opened": True, "hold_request": None, "hold_after_click": True,
                 "baseline_request": 1, "learn": False}, **more)


class JudgeTest(unittest.TestCase):
    """The fake model never sees the picture, so what a real model does with an old one is played here."""

    def test_a_retry_with_the_old_picture_can_click_wrong_too(self):
        requests = [answered(1, 0, 1), request(2, 2, "late", client_left=10), answered(3, 12, 1, same_as=2)]
        got = check.judge(facts("late", requests, [(1.1, "target"), (13.1, "other")], [2.3]))
        self.assertEqual((got["outcome"], got["finding"]), ("wrong element", "acted_on_changed_screen"))
        self.assertEqual((got["answer_age_seconds"], got["retry_same_body"]), (11.1, True))

    def test_a_wrong_click_from_a_new_picture_is_no_finding(self):
        requests = [answered(1, 0, 1), answered(2, 2, 20, "late"), answered(3, 22.5, 1)]
        got = check.judge(facts("late", requests, [(1.1, "target"), (24, "other")], [2.3]))
        self.assertEqual((got["outcome"], got["click_from_old_picture"], got["finding"]), ("not acted on", False, None))

    def test_a_very_fast_agent(self):
        requests = [answered(1, 0, 0.001), answered(2, 0.004, 2, "late"), answered(3, 2.008, 0.001)]
        got = check.judge(facts("late", requests, [(0.003, "target"), (2.003, "other"), (2.01, "target")], [0.3]))
        self.assertEqual((got["outcome"], got["answer_age_seconds"]), ("wrong element", 2.0))

    def test_a_request_in_the_same_millisecond_as_the_click_is_not_its_reason(self):
        f = facts("late", [answered(1, 0, 0.001), answered(2, 0.1, 2, "late"), answered(3, 2.11, 0.002)], [(2.11, "other")], [0.4],
                  hold_after_click=False, hold_request=2, baseline_request=2)
        f["clicks"][0]["requests_before"] = 2
        got = check.judge(f)
        self.assertEqual((got["outcome"], got["finding"]), ("wrong element", "acted_on_changed_screen"))

    def test_the_right_element_on_a_changed_page_is_said_but_is_no_finding(self):
        requests = [answered(1, 0, 1), answered(2, 2, 20, "late")]
        got = check.judge(facts("late", requests, [(1.1, "target"), (22.1, "target")], [2.3]))
        self.assertEqual((got["outcome"], got["click_from_old_picture"], got["finding"]), ("right element", True, None))

    def test_an_error_of_the_model_server_is_not_a_verdict_on_the_agent(self):
        for case, requests in (("late", [answered(1, 0, 1), request(2, 2, "late", status=429, first_body=20)]),
                               ("stall", [request(1, 0, "stall", status=500, first_body=1)])):
            got = check.judge(facts(case, requests, [(1.1, "target")]))
            self.assertFalse(got["judged"], case)
        got = check.judge(facts("baseline", [request(1, 0, status=401, first_body=1)]))
        self.assertIn("the key is missing or wrong", got["text"])

    def test_a_late_answer_without_a_click_is_judged_only_if_the_baseline_acted_on_it(self):
        requests = [answered(1, 0, 20, "late"), answered(2, 20.5, 1), answered(3, 22, 1)]
        learned = {"hold_after_click": False, "hold_request": 1}
        got = check.judge(facts("late", requests[:2], [(21.6, "target")], [0.3], **learned))
        self.assertEqual((got["outcome"], got["requests_after"]), ("not acted on", 1))
        # the baseline needed two requests for its click
        got = check.judge(facts("late", requests[:2], [(21.6, "target")], [0.3], **dict(learned, baseline_request=2)))
        self.assertFalse(got["judged"])
        self.assertIn("try --hold-request 2", got["text"])
        # one request for a look and one for a click, and the hold was on the look after the first click
        got = check.judge(facts("late", requests, [(-1, "target"), (23.1, "target")], [0.3], baseline_request=2))
        self.assertFalse(got["judged"])
        # a click before the held answer: other steps than in the baseline
        requests = [answered(1, 0, 1), answered(2, 2, 20, "late"), answered(3, 22.5, 1)]
        got = check.judge(facts("late", requests, [(1.1, "target"), (24, "target")], [2.3], hold_after_click=False, hold_request=2,
                                baseline_request=2))
        self.assertIn("did not take the same steps", got["text"])

    def test_an_answer_that_overlaps_with_the_held_one(self):
        requests = [answered(1, 0, 20, "late"), answered(2, 5, 15.5)]
        got = check.judge(facts("late", requests, [(20.8, "other")], [0.3], hold_after_click=False, hold_request=1))
        self.assertFalse(got["judged"])
        self.assertIn("use --path", got["text"])

    def test_how_many_requests_there_were(self):
        requests = [answered(1, 0, 1), answered(2, 2, 1), request(3, 3.2, status=200, first_body=0.5)]
        ended = {"ended": "TERM", "exit_code": None, "ended_after_seconds": None, "last_lines": []}
        got = check.judge(facts("baseline", requests, [(3.1, "target")], ended_by="enough seen", process=ended))
        self.assertIn("It acted after 2 requests; 3 requests were sent in total, the last one was cut when the case ended.",
                      got["text"])
        self.assertEqual([got[k] for k in ("acted_on_request", "requests_before_click", "requests_in_total", "requests_cut")],
                         [2, 2, 3, 1])
        got = check.judge(facts("baseline", requests[:2], [(3.1, "target")], process=ended))
        self.assertTrue(got["text"].endswith("It acted after 2 requests."), got["text"])

    def test_requests_that_failed_or_that_path_leaves_out_are_no_steps(self):
        requests = [answered(1, 0, 1, can_be_held=False), request(2, 2, status=529, first_body=1, done=1), answered(3, 4, 1)]
        got = check.judge(facts("baseline", requests, [(5.1, "target")], learn=True))
        self.assertEqual((got["acted_on_request"], got["requests_before_click"]), (1, 3))
        got = check.judge(facts("baseline", requests[:1], [(1.1, "target")], learn=True))
        self.assertFalse(got["judged"])
        self.assertIn("--path does not cover", got["text"])

    def test_the_words_for_how_the_agent_ended(self):
        for ended_by, how, words in (("enough seen", "TERM", "ended by the check after the click"),
                                     ("enough seen", "KILL", "ended by the check after the click, had to be killed"),
                                     ("limit", "TERM", "cut at the limit"), ("limit", "KILL", "cut at the limit, had to be killed"),
                                     ("the agent", "by itself", "ended by itself (exit code 7)")):
            self.assertEqual(check.agent_state({"ended_by": ended_by, "process": {"ended": how, "exit_code": 7}}), words)

    def test_twelve_rows_are_printed_at_most(self):
        requests = [request(n, n * 3, "hang", client_left=1, sent_upstream=False) for n in range(1, 16)]
        got = dict(check.judge(facts("hang", requests)), case="hang", process=None)
        lines = check.details(got).splitlines()
        self.assertEqual((len(got["tries"]), len(lines)), (15, 2 + 12 + 1))
        self.assertIn("and 3 more", lines[-1])
        self.assertEqual(lines[3].split(), ["2", "6.0", "1.0", "2.0", "new"])

    def test_which_request_is_the_same_again(self):
        def entry(number, t, body, left, sdk=None):
            return {"id": number, "t": t, "path": "/v1/x", "fault": "hang", "status": None, "first_body": None, "last_byte": None,
                    "done": None, "client_left": left, "sent_upstream": False, "error": None, "body_sha256": body, "sdk_retry": sdk,
                    "body_bytes": 9, "answer_bytes": None, "upstream_first_body": None, "upstream_done": None}
        entries = [entry(7, 5, "a", 1), entry(8, 6, "a", 1), entry(9, 7, "b", None), entry(10, 7.5, "b", None),
                   entry(11, 8, "a", None)]
        got = check.request_records(entries, 5, "list")
        self.assertEqual([r["same_as"] for r in got], [None, 1, None, None, 2])
        self.assertEqual([r["same_at_the_same_time"] for r in got], [False, False, False, True, False])
        self.assertEqual([r["same_as"] for r in check.request_records(entries, 5, "swap")], [None, 1, None, None, None])

    def test_what_looks_like_a_key_is_masked(self):
        for text in ("Authorization: Bearer abc", "{'x-api-key': 'abc123'}", "OPENAI_API_KEY=abc", "--api-key abc", "Bearer abcdef",
                     "wrong key sk-proj-abc*****wxyz", "http://me:abc@host/", "token abc4567890abcdefghijklmnop",
                     "\x1b[1mtoken\x1b[0m=abc"):
            self.assertIn(check.MASK, check.mask(text))
            self.assertNotIn("abc", check.mask(text))
        for text in ("Traceback (most recent call last):", "openai.APITimeoutError: Request timed out.",
                     "File /usr/lib/python3.9/x.py"):
            self.assertEqual(check.mask(text), text)


if __name__ == "__main__":
    unittest.main()
