#!/usr/bin/env python3
"""Runs one program with one tool against one fault of the model server, without a screen, and writes down what it does.

    python3 -m lateclick.toolrun --fault hang --limit 60 --out result.json -- python3 my_program.py

It starts the fake model server (toolmodel.py) and the fault proxy (proxy.py) in this process, both on 127.0.0.1, and the program in a
process group of its own. The model asks for the tool append_line(text) once, and the tool of the program must add the text as one
line to the file in LATE_CLICK_FILE. The result says:

  - how long the program ran, its exit code and its last words
  - every model request: when, on which path, with which body, and when the client gave up on it
  - every line of the file, and when it came
  - what was still running or still open at the end

The program gets PATH and the language settings of this shell and nothing else of it, so no real key can reach it. It gets the addresses
of the proxy in the variables that the usual clients read, a key that is not real, and an empty home folder (or --home).

A program can print a line "LATE_CLICK_MARK NAME" at a moment that matters, like ERROR when its call failed, or CANCELLED. The time of
each line of the file is then also given from there. Print it with flush=True.

--interrupt-after sends SIGINT to the whole group, as Ctrl+C in a terminal does.

Exit code: 0 the run was made, whatever the program did, 1 wrong usage or no start, 130 Ctrl+C.
"""
import argparse
import json
import math
import os
import re
import shlex
import signal
import subprocess
import sys
import tempfile
import threading
import time

from . import check, cli, toolmodel
from . import proxy as fault_proxy

SCHEMA = 1
KINDS = ("none", "hang", "stall", "late", "status")
LIMIT, WATCH = 90, 5
KEY = "late-click-not-a-real-key"
KEYS = ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_GENERATIVE_AI_API_KEY")  # GOOGLE_API_KEY would give a warning
KEPT = ("PATH", "LANG", "LC_ALL", "LC_CTYPE")  # of our own environment
MARK = re.compile(rb"LATE_CLICK_MARK ([\w-]{1,40})\s*")
LOOK = 0.02  # seconds between two looks at the file
PROCESSES = 2  # seconds between two looks at the processes
SANDBOX = "/usr/bin/sandbox-exec"
PROFILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "toolrun.sb")


class Program(check.Agent):
    """The command in a group of its own, with the times of its marks."""

    def __init__(self, command, env):
        self.marks, self.outside = [], {}
        super().__init__(command, env)

    def heard(self, line):
        found = MARK.fullmatch(line)
        if found:
            self.marks.append((found.group(1).decode(), time.monotonic()))
        super().heard(line)

    def last_lines(self, clean):
        lines = [check.CONTROL.sub("", line.decode("utf-8", "replace")) for line in [*self.lines, self.rest]]
        lines = [check.mask(clean(line)).rstrip()[:check.LINE_LENGTH] for line in lines]
        return [line for line in lines if line][-check.LINES:]

    def look_outside(self):
        """Remembers every process below the program. One that makes a group of its own cannot be found once its parent is gone."""
        self.outside.update(check.descendants(self.process.pid))

    def alive(self):
        """(names in the group, {pid: (start, name)} of those that left it), without what has ended but was not collected yet."""
        done = subprocess.run(["ps", "-A", "-o", "pid=,pgid=,stat=,comm="], stdout=subprocess.PIPE, text=True, errors="replace")
        rows = [line.split(None, 3) for line in done.stdout.splitlines()]
        rows = [(int(row[0]), int(row[1]), os.path.basename(row[3])) for row in rows if len(row) == 4 and row[2][0] != "Z"]
        known = check.processes() if self.outside else {}
        return ([name for _, group, name in rows if group == self.process.pid],
                {pid: (known[pid][1], name) for pid, group, name in rows if group != self.process.pid and pid in self.outside
                 and pid in known and known[pid][1] == self.outside[pid]})

    def end_all(self):
        """Ends the group, and by number what left it."""
        if not self.ended():
            self.look_outside()
        self.end()
        for number in (signal.SIGTERM, signal.SIGKILL):
            left = self.alive()[1]
            for pid in left:
                try:
                    os.kill(pid, number)
                except OSError:
                    pass
            if left:
                time.sleep(check.SETTLE)


class LineFile:
    """The file that the tool of the program writes, read while it grows."""

    def __init__(self, path):
        self.path, self.at, self.rest, self.lines = path, 0, b"", []
        open(path, "x").close()

    def look(self):
        """Reads what is new. True: there was something."""
        now = time.monotonic()
        try:
            with open(self.path, "rb") as f:
                f.seek(self.at)
                data = f.read()
        except OSError:  # the program took it away
            return False
        self.at += len(data)
        *whole, self.rest = (self.rest + data).split(b"\n")
        self.lines += [(now, line.decode("utf-8", "replace")) for line in whole if line.strip()]
        return bool(data)


# what the records say

def request_records(entries, answers, base):
    """The log of the proxy, with what the model server says about the same request. Times: t from the start of the program, the others
    from the arrival of the request. same_body_as: the first earlier request on this path with the same body."""
    out, answers = [], {a["number"]: a for a in answers}
    for e in entries:
        told = answers.get(e["id"], {})
        same = [r["id"] for r in out if r["path"] == e["path"] and e["body_sha256"] and r["body_sha256"] == e["body_sha256"]]
        out.append({"id": e["id"], "t": round(e["t"] - base, 3), "method": e["method"], "path": e["path"],
                    "format": toolmodel.format_of(e["path"]), "stream": told.get("stream"), "tool_offered": told.get("tool_offered"),
                    "tool_result": told.get("tool_result"), "thread": told.get("thread"), "answer": told.get("answer"),
                    "fault": e["fault"], "status": e["status"],
                    "body_sha256": e["body_sha256"], "same_body_as": same[0] if same else None, "sdk_retry": e["sdk_retry"],
                    "sdk_read_timeout": e["sdk_read_timeout"], "first_byte": e["first_byte"], "first_body": e["first_body"],
                    "last_byte": e["last_byte"], "last_event": e["last_event"], "done": e["done"], "gave_up_after": e["client_left"],
                    "end": e["end"] or "still open"})
    return out


def line_records(lines, marks, start):
    """after_marks: seconds from the first mark of each name to this line. Less than 0: the line came first."""
    first = {}
    for name, t in marks:
        first.setdefault(name, t)
    return [{"t": round(t - start, 3), "text": text, "after_marks": {name: round(t - at, 3) for name, at in first.items()}}
            for t, text in lines]


# one run

class Run:
    def __init__(self, a, command, work):
        self.a, self.stop, self.program, self.interrupted = a, threading.Event(), None, None
        self.work = os.path.realpath(work)  # the sandbox compares real paths
        self.home = os.path.realpath(a.home) if a.home else os.path.join(self.work, "home")
        os.makedirs(self.home, exist_ok=True)
        self.file = LineFile(os.path.join(self.work, "lines.txt"))
        self.command = ([SANDBOX, "-D", "HOME=" + self.home, "-D", "WORK=" + self.work, "-f", PROFILE] if a.sandbox else []) + command
        self.shown = command
        self.model = toolmodel.ToolModel().start()
        try:
            self.proxy = fault_proxy.Proxy(self.model.url, fault=a.fault, max_hold=a.max_hold, quiet=True, tell_number=True).start()
        except BaseException:
            self.model.stop()
            raise

    def close(self):
        self.proxy.stop()
        self.model.stop()

    def environment(self):
        url = self.proxy.url
        env = {name: os.environ[name] for name in KEPT if name in os.environ}
        env.update(dict.fromkeys(KEYS, KEY), HOME=self.home, TMPDIR=self.work, LATE_CLICK_FILE=self.file.path,
                   NO_PROXY="127.0.0.1,localhost",  # or the proxy settings of the system could be used
                   OPENAI_BASE_URL=url + "/v1", OPENAI_API_BASE=url + "/v1", ANTHROPIC_BASE_URL=url, GOOGLE_GEMINI_BASE_URL=url)
        env.update(self.a.env)
        return env

    def play(self):
        self.started_at, start = time.time(), time.monotonic()
        try:
            self.program = Program(self.command, self.environment())
        except (OSError, ValueError) as e:
            raise check.CannotStart("cannot start %s: %s" % (check.mask(self.command[0]), getattr(e, "strerror", None) or type(e).__name__))
        try:
            ended_by = self.watch(start)
            return self.result(start, ended_by)  # before we end the program: that closes its connections
        finally:
            self.program.end_all()

    def watch(self, start):
        """Until the run is over. Returns what ended it."""
        a, program, look_at = self.a, self.program, start
        while True:
            now, over = time.monotonic(), program.ended()
            self.file.look()
            if self.stop.is_set():
                return "Ctrl+C"
            if over:
                if now >= program.ended_at + a.watch_after:
                    return "the program"
            else:
                if now >= start + a.limit:
                    return "limit"
                if self.interrupted is not None and now >= self.interrupted + a.watch_after:
                    return "still running after the interrupt"
                if now >= look_at:
                    program.look_outside()
                    look_at = time.monotonic() + PROCESSES
                if a.interrupt_after is not None and self.interrupted is None and now >= start + a.interrupt_after:
                    program.look_outside()
                    self.interrupted = time.monotonic()
                    program.group(signal.SIGINT)
            time.sleep(LOOK)

    def result(self, start, ended_by):
        a, program = self.a, self.program
        if program.ended():
            program.reader.join(0.5)  # its last words can be on the way
        in_group, outside = program.alive()
        seconds = time.monotonic() - start
        self.file.look()
        requests = request_records(self.proxy.entries(), self.model.entries(), start - self.proxy.started)
        clean = cli.load_script("evidence").clean

        def since(t, base=start):
            return None if t is None else round(t - base, 3)

        out = {"schema": SCHEMA, "version": cli.VERSION, "started_at": round(self.started_at, 3), "name": a.name,
               "packages": a.package, "command": check.mask(clean(" ".join(map(shlex.quote, self.shown)))),
               "settings": {"fault": self.proxy.fault, "limit_seconds": a.limit, "interrupt_after_seconds": a.interrupt_after,
                            "watch_after_seconds": a.watch_after, "sandbox": a.sandbox, "extra_env": sorted(a.env)},
               "ended_by": ended_by, "seconds": round(seconds, 3),
               "exited_after_seconds": since(program.ended_at), "exit_code": program.code,
               "interrupted_at_seconds": since(self.interrupted),
               "exited_after_interrupt_seconds": None if None in (self.interrupted, program.ended_at) else since(
                   program.ended_at, self.interrupted),
               "marks": [{"name": name, "t": since(t)} for name, t in program.marks],
               "last_lines": program.last_lines(clean),
               "paths": sorted({r["path"] for r in requests}), "requests": requests,
               "requests_still_open": [r["id"] for r in requests if r["end"] == "still open"],
               "lines": line_records(self.file.lines, program.marks, start),
               "alive_at_the_end": in_group, "alive_outside_the_group": sorted(name for _, name in outside.values())}
        return clean(out)


def summary(r):
    """A few lines for the person at the terminal."""
    def s(value):
        return "%.1f s" % value

    if r["exited_after_seconds"] is None:
        first = "still running after %s (%s)" % (s(r["seconds"]), r["ended_by"])
    else:
        first = "ended after %s with exit code %s" % (s(r["exited_after_seconds"]), r["exit_code"])
        if r["exited_after_interrupt_seconds"] is not None:
            first += ", %.2f s after the interrupt" % r["exited_after_interrupt_seconds"]
    rows = [("program", first)] + [("mark", "%s at %s" % (m["name"], s(m["t"]))) for m in r["marks"]]
    rows += [("requests", "%d on %s" % (len(r["requests"]), ", ".join(r["paths"]) or "no path"))]
    for q in r["requests"]:
        end = "client gave up after " + s(q["gave_up_after"]) if q["gave_up_after"] is not None else q["end"]
        rows.append(("  %d" % q["id"], "at %s, fault %s, %s%s" % (
            s(q["t"]), q["fault"], end, ", same body as %d" % q["same_body_as"] if q["same_body_as"] else "")))
    rows += [("line", "%s at %s" % (line["text"], s(line["t"]))) for line in r["lines"]] or [("line", "none")]
    alive = r["alive_at_the_end"] + r["alive_outside_the_group"]
    return "\n".join("%-9s %s" % row for row in rows + [("alive", ", ".join(alive) or "nothing")])


# the command line

def pair(text):
    name, equals, value = text.partition("=")
    if not name or not equals:
        raise argparse.ArgumentTypeError("give NAME=VALUE")
    return name, value


def parse(argv):
    program = "late-click toolrun" if sys.argv[0] == "late-click toolrun" else "python3 -m lateclick.toolrun"  # see cli.py
    options, command = (argv[:argv.index("--")], argv[argv.index("--") + 1:]) if "--" in argv else (argv, [])
    p = check.Parser(prog=program, usage="%(prog)s [options] -- COMMAND ...", description=__doc__.split("\n")[0])
    seconds, or_zero = check.positive(float), check.positive(float, zero=True)
    f = p.add_argument_group("the fault, see docs/proxy.md")
    f.add_argument("--fault", choices=KINDS, default="none")
    f.add_argument("--seconds", type=or_zero, metavar="S", help="late: how late (45). status: how long before it (0)")
    f.add_argument("--events", type=check.positive(int, zero=True), metavar="N", help="stall: after this many events (1)")
    f.add_argument("--bytes", type=check.positive(int, zero=True), metavar="N", help="stall: after this many bytes; 0: only the headers")
    f.add_argument("--status", type=int, metavar="CODE", help="status: the HTTP status (503)")
    f.add_argument("--first-only", action="store_true", help="only the first request gets the fault")
    p.add_argument("--limit", type=seconds, default=LIMIT, metavar="S", help="end the program after this time (%d)" % LIMIT)
    p.add_argument("--interrupt-after", type=seconds, metavar="S", help="send SIGINT to the program after this time")
    p.add_argument("--watch-after", type=or_zero, default=WATCH, metavar="S",
                   help="seconds to go on watching after the end of the program, or after the interrupt if it does not end (%d)" % WATCH)
    p.add_argument("--home", metavar="FOLDER", help="the home folder of the program (default: a new, empty one)")
    p.add_argument("--env", type=pair, action="append", default=[], metavar="NAME=VALUE", help="one more variable for the program")
    p.add_argument("--sandbox", action="store_true", help="macOS: loopback only, and no writing outside its home folder (toolrun.sb)")
    p.add_argument("--name", metavar="TEXT", help="what is tested, for the result")
    p.add_argument("--package", type=pair, action="append", default=[], metavar="NAME=VERSION",
                   help="a version to write into the result; can be given more than once")
    p.add_argument("--out", metavar="FILE", help="the result as JSON, a new file (default: print it)")
    a = p.parse_args(options)
    if not command:
        p.error("give the command of the program after --")
    if a.interrupt_after is not None and a.limit <= a.interrupt_after + a.watch_after:
        p.error("--limit must be longer than --interrupt-after and --watch-after together")
    if a.sandbox and not os.path.exists(SANDBOX):
        p.error("there is no sandbox-exec on this computer")
    if a.out and (os.path.exists(a.out) or not os.path.isdir(os.path.dirname(os.path.abspath(a.out)))):
        p.error("%s must be a new file in a folder that exists" % a.out)
    a.env, a.package = dict(a.env), dict(a.package)
    fault = {"kind": a.fault, "seconds": a.seconds, "events": a.events, "bytes": a.bytes, "status": a.status,
             "count": 1 if a.first_only else 0}
    if a.fault in ("hang", "stall"):  # the model server is ours, so let it see every request: then the log has its details
        fault["forward"] = True
    a.max_hold = max(a.limit + a.watch_after, a.seconds or fault_proxy.SECONDS.get(a.fault, 0)) + 60
    try:
        a.fault = fault_proxy.check_fault(fault, a.max_hold)
    except ValueError as e:
        p.error(str(e))
    return p, a, command


def main(argv=None):
    p, a, command = parse(sys.argv[1:] if argv is None else list(argv))
    with tempfile.TemporaryDirectory(prefix="late-click-") as work:
        run, old = Run(a, command, work), {}
        try:
            if threading.current_thread() is threading.main_thread():
                # Also if SIGINT is ignored here, as in a job in the background of a script. The program would inherit that, and it
                # would look as if Ctrl+C did not work. A signal with a handler goes back to its default in a new program.
                for number in (signal.SIGINT, signal.SIGTERM):
                    old[number] = signal.signal(number, lambda *_: run.stop.set())
            try:
                result = run.play()
            except check.CannotStart as e:
                p.error(str(e))
        finally:
            run.close()
            for number, handler in old.items():
                signal.signal(number, handler)
    text = json.dumps(result, indent=1) + "\n"
    if a.out:
        with open(a.out, "x") as f:
            f.write(text)
        print(summary(result), flush=True)
    else:
        print(text, end="", flush=True)
    return 130 if result["ended_by"] == "Ctrl+C" else 0


if __name__ == "__main__":
    sys.exit(main())
