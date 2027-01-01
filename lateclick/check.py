#!/usr/bin/env python3
"""One command that shows what your own agent does when its real model server is late, hangs or stalls. See docs/check.md.

    python3 -m lateclick.check --upstream https://api.openai.com -- python3 my_agent.py
    python3 -m lateclick.check --upstream https://api.openai.com --wait
    python3 -m lateclick.check --upstream fake -- python3 examples/scripted_agent.py      no key, nothing real

It starts the test page (web.py) and the fault proxy (proxy.py) in this process, both on 127.0.0.1, and runs the agent once for
each case:

  baseline  no fault. Without a right click here nothing else can be judged, so the check stops
  late      the answer that led to the click in the baseline is held --hold seconds, and the page changes meanwhile
  hang      no request gets a byte
  stall     every answer stops after its first event

The page changes when the proxy has a request in its hands, not by a clock: nobody knows how long a real agent and a real model need
before that. Page and proxy are in one process, so clicks and requests have one clock.

The child gets LATE_CLICK_PAGE, LATE_CLICK_MODEL and LATE_CLICK_TASK, and unless --no-env OPENAI_BASE_URL and ANTHROPIC_BASE_URL.
Keys are not read, printed or stored, and what the model answers is not read either: which answer carries the action is told by the
order of requests and clicks. The last lines of the agent's output are kept, with what looks like a key masked.

Exit code: 0 every case was judged, 1 wrong usage or no start, 2 the baseline failed, 3 a case could not be judged, 130 Ctrl+C.
"""
import argparse
import collections
import json
import math
import os
import re
import select
import signal
import subprocess
import sys
import threading
import time

from . import proxy as fault_proxy
from . import web
from .cli import VERSION
from .screen import BUTTONS, LAYOUTS, ROW_KINDS

SCHEMA = 2
FAKE = "fake"  # --upstream fake: the fake model server of model.py in the place of a real one
CASES = ("baseline", "late", "hang", "stall")
HOLD = "freeze-load"
HOLDS = {name: seconds for name, (kind, seconds) in fault_proxy.PRESETS.items() if kind == "late"}
LIMIT = 90
CHANGE_AFTER = 0.3  # seconds from the arrival of a request to the change of the page: its picture is taken by then
SETTLE = 0.5  # a click or a closed connection can reach us a moment after the thing that caused it
SLACK = 0.05  # two threads write down two ends of one event
GRACE = 3  # --grace: seconds between the judged click and the end of the agent, for its last words
NO_REQUEST = 3  # seconds after a right click in which a first request may still come
KILL_AFTER = 3  # seconds between TERM and KILL
HEARTBEAT = 15  # seconds between the lines that say what was seen so far
RESULTS = "late-click-results"
ROWS = 12  # of the list of requests that is printed for hang and stall
START_LIMIT = 300  # --wait: how long a person has to start the agent
REACH_SECONDS = 10
LINES, LINE_LENGTH, LINE_BUFFER = 20, 300, 4096
MASK = "[masked]"
MASKS = [(re.compile(pattern), new) for pattern, new in (
    (r"(?i)((?:authorization|cookie|api[-_]?key)[\"']?\s*[:=]).*", r"\1 " + MASK),  # a header: all of the rest
    (r"(?i)\b(bearer|basic)\s+[^\s\"',;]{6,}", r"\1 " + MASK),
    (r"(?i)((?:key|token|secret|password|passwd|credential)s?[\"']?\s*[:=]\s*[\"']?)[^\s\"',;&]+", r"\1" + MASK),
    (r"(?i)(--?[\w-]*(?:key|token|secret|password)\s+)\S+", r"\1" + MASK),
    (r"://[^/\s@]+@", "://" + MASK + "@"),
    (r"(?<![A-Za-z0-9])(?:(?:sk|pk|rk|gsk|hf|gh[opsu]|github_pat|xox[a-z]|nvapi|key)[-_]|AIza|AKIA|ASIA|eyJ)[\w.*-]{6,}", MASK),
    (r"(?<![\w/.-])(?=[\w+=-]*\d)(?=[\w+=-]*[A-Za-z])[\w+=-]{24,}", MASK))]
CONTROL = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|[\x00-\x08\x0b-\x1f\x7f]")


class CannotStart(Exception):
    """One line for the user. Exit code 1."""


def mask(text):
    text = CONTROL.sub("", text)
    home = os.path.expanduser("~")
    if len(home) > 1:
        text = text.replace(home, "~")
    for pattern, new in MASKS:
        text = pattern.sub(new, text)
    return text


# the page

class CheckScreen(web.WebScreen):
    """The page of web.py, but it changes when change() is called. The change number is its clock, with a period of 1."""

    def __init__(self, layout, rows, buttons):
        self.on_click, self.requests_so_far = None, lambda: 0
        super().__init__(1, layout=layout, rows=rows, buttons=buttons, arrivals="periodic")

    def reset(self):
        super().reset()
        with self.lock:
            self.changes, self.marks, self.opened = [], [], False

    def state_at(self, t):
        return dict(super().state_at(len(self.changes)), t=round(t, 3))

    def state(self):
        self.opened = True
        return super().state()

    def change(self):
        with self.lock:
            self.changes.append(time.monotonic())

    def click(self, *args, **kwargs):
        now, asked = time.monotonic(), self.requests_so_far()  # the agent waits for our reply, so its next request comes later
        entry = super().click(*args, **kwargs)
        with self.lock:
            self.marks.append((now, entry["hit"], asked))
        if self.on_click:
            self.on_click(entry["hit"])
        return entry


# the agent

def processes():
    """{pid: (parent, start time)} of this computer, or {} where ps cannot say it."""
    try:
        done = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,lstart="], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              text=True, errors="replace", timeout=5)
    except (OSError, subprocess.SubprocessError):
        return {}
    found = {}
    for line in done.stdout.splitlines():
        words = line.split(None, 2)
        if len(words) == 3 and words[0].isdigit() and words[1].isdigit():
            found[int(words[0])] = int(words[1]), words[2]
    return found


def descendants(pid):
    known, found, wanted = processes(), {}, {pid}
    while wanted:
        wanted = {p for p, (parent, _) in known.items() if parent in wanted and p not in found and p != pid}
        found.update((p, known[p][1]) for p in wanted)
    return found


class Agent:
    """The user's command in a session of its own, so that its whole group can be ended."""

    def __init__(self, command, env):
        self.started, self.code, self.ended_at, self.how = time.monotonic(), None, None, None
        self.lines, self.rest = collections.deque(maxlen=LINES), b""
        self.process = subprocess.Popen(command, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT, start_new_session=True)
        self.reader = threading.Thread(target=self.read, daemon=True)
        self.reader.start()

    def read(self):
        while True:
            try:
                data = os.read(self.process.stdout.fileno(), 65536)
            except (OSError, ValueError):
                return
            if not data:
                return
            *whole, rest = re.split(rb"[\r\n]+", self.rest + data)
            for line in whole:
                if line.strip():
                    self.heard(line)
            self.rest = rest[:LINE_BUFFER]

    def heard(self, line):
        self.lines.append(line[:LINE_BUFFER])

    def ended(self):
        if self.ended_at is None and self.process.poll() is not None:
            self.ended_at, self.code, self.how = time.monotonic(), self.process.returncode, "by itself"
        return self.ended_at is not None

    def group(self, number):
        """Sends a signal to the group. False when nobody is left in it. macOS says EPERM for a group of zombies."""
        self.process.poll()
        try:
            os.killpg(self.process.pid, number)
            return True
        except (ProcessLookupError, PermissionError):
            return False

    def wait_for_group(self, seconds):
        end = time.monotonic() + seconds
        while self.group(0):
            if time.monotonic() > end:
                return False
            time.sleep(0.02)
        return True

    def end(self):
        """TERM, then KILL for what is left. A browser can be in a group of its own (Playwright does that): the agent gets the
        time to close it, and what then still runs is ended by its number."""
        alone = {} if self.ended() else descendants(self.process.pid)
        self.group(signal.SIGTERM)
        if not self.wait_for_group(KILL_AFTER):
            self.group(signal.SIGKILL)
            self.wait_for_group(KILL_AFTER)
            self.how = self.how or "KILL"
        self.how = self.how or "TERM"
        for number in (signal.SIGTERM, signal.SIGKILL):
            now = processes() if alone else {}
            alone = {p: start for p, start in alone.items() if p in now and now[p][1] == start}
            for pid in alone:
                try:
                    os.kill(pid, number)
                except OSError:
                    pass
            if alone:
                time.sleep(SETTLE)
        self.reader.join(1)

    def report(self, case_start):
        lines = [mask(line.decode("utf-8", "replace")).rstrip()[:LINE_LENGTH] for line in [*self.lines, self.rest]]
        return {"ended": self.how, "exit_code": self.code,
                "ended_after_seconds": None if self.ended_at is None else round(self.ended_at - case_start, 1),
                "last_lines": [line for line in lines if line][-LINES:]}


class Enter:
    """The Enter key, without blocking."""

    def __init__(self):
        try:
            self.fd = sys.stdin.fileno()
        except (AttributeError, OSError, ValueError):
            self.fd = None

    def pressed(self):
        if self.fd is None or not select.select([self.fd], [], [], 0)[0]:
            return False
        data = os.read(self.fd, 4096)
        if not data:
            self.fd = None  # the end of the input: nobody can press Enter any more
        return b"\n" in data


# what the records say. Only plain values in and out, so that tests can feed it anything

def request_records(entries, base, layout, paths=()):
    """The entries of the proxy log of one case. base: the start of the case on the clock of `t`. can_be_held: --path covers it.

    same_as: the earlier request, already over without a good answer, that had the same body. The page changes after every request
    with a fault, so a new picture gives a new body, and the same body means the old picture. Two buttons only trade places, so
    there the third picture is the first one again, and only the request just before counts (or what an SDK says is a retry)."""
    out = []
    for number, e in enumerate(entries, 1):
        record = {"id": number, "t": round(e["t"] - base, 3), "path": mask(e["path"]), "fault": e["fault"], "status": e["status"],
                  "first_body": e["first_body"], "last_byte": e["last_byte"], "done": e["done"], "client_left": e["client_left"],
                  "same_as": None, "same_at_the_same_time": False, "sent_upstream": e["sent_upstream"], "error": e["error"],
                  "can_be_held": not paths or e["path"].startswith(tuple(paths)), "request_bytes": e["body_bytes"],
                  "answer_bytes": e["answer_bytes"], "upstream_first_body": e["upstream_first_body"],
                  "upstream_done": e["upstream_done"]}
        earlier = [(r, o) for r, o in zip(out, entries) if o["path"] == e["path"]]
        if layout == "swap" and not e["sdk_retry"]:
            earlier = earlier[-1:]
        same = [r for r, o in earlier if e["body_sha256"] and o["body_sha256"] == e["body_sha256"]]
        if same and (same[-1]["client_left"] is not None or (same[-1]["status"] or 0) >= 400 or same[-1]["error"]):
            left = same[-1]["client_left"]
            if left is not None and same[-1]["t"] + left > record["t"] + 0.25:
                record["same_at_the_same_time"] = True
            else:
                record["same_as"] = same[-1]["id"]
        elif same and same[-1]["done"] is None:
            record["same_at_the_same_time"] = True
        out.append(record)
    return out


def answered_at(request):
    return None if request["first_body"] is None else request["t"] + request["first_body"]


def answer_before(click, requests):
    """The request whose answer came last before this click. The proxy writes the time of an answer down just after sending it, so a
    fast click can seem to be earlier. A request that arrived after the click is never the reason for it, and times are too
    coarse to say that of a fast agent, so the requests are counted when the click arrives."""
    got = [r for r in requests[:click["requests_before"]] if answered_at(r) is not None and answered_at(r) <= click["t"] + SLACK
           and (r["status"] or 0) < 400]
    return max(got, key=answered_at) if got else None


def first_sending(request, requests):
    while request["same_as"]:
        request = requests[request["same_as"] - 1]
    return request


def released_at(request):
    """When the client was rid of a held request: it got the answer, or it left."""
    if request["first_body"] is not None:
        return answered_at(request)
    return None if request["client_left"] is None else request["t"] + request["client_left"]


def failed(request):
    """No good answer. A client that leaves in the middle of a good one may just have had enough of it."""
    return (request["status"] or 0) >= 400 or request["error"] is not None or (
        request["client_left"] is not None and request["first_body"] is None)


def position(request, requests):
    """The number of a request as --hold-request counts, but without the ones before it that failed: they are not a step of the
    agent, and the next run may not have them."""
    return sum(r["can_be_held"] and (r is request or (r["id"] < request["id"] and not failed(r))) for r in requests)


def still_open(request):
    return request["done"] is None and request["client_left"] is None and request["error"] is None


def trouble_of(requests):
    """What the model server said, if no request got a good answer."""
    bad = [r for r in requests if (r["status"] or 0) >= 400]
    if not bad or any(200 <= (r["status"] or 0) < 400 for r in requests):
        return None
    if bad[-1]["error"]:
        return "the proxy got no answer from the model server: " + bad[-1]["error"]
    more = {401: ": the key is missing or wrong", 403: ": the key may not do this", 404: ": wrong path or model, see --openai-path",
            429: ": too many requests, or no credit"}.get(bad[-1]["status"], "")
    return "the model server answered %d%s" % (bad[-1]["status"], more)


def count(n, word):
    return "%d %s%s" % (n, word, "" if n == 1 else "s")


ELEMENT = {"target": "the right element", "other": "another element", "miss": "a place with no button"}


def not_judged(text):
    return {"judged": False, "outcome": "not judged", "text": text, "meaning": "", "finding": None}


def totals(f, click):
    """How many requests there were until this click, and how many in all: (fields, sentence)."""
    requests, process, asked = f["requests"], f["process"], click["requests_before"]
    left = [r for r in requests if still_open(r)]
    text = "It acted after %s" % count(asked, "request")
    if len(requests) > asked:
        text += "; %d requests were sent in total" % len(requests)
    if left:
        text += ", %s %s when the case ended" % (
            "the last one was" if left == requests[-1:] else "%d of them %s" % (len(left), "was" if len(left) == 1 else "were"),
            "cut" if process and process["ended"] != "by itself" else "still open")
    return {"requests_before_click": asked, "requests_in_total": len(requests), "requests_cut": len(left)}, text + "."


def judge_baseline(f):
    right = [c for c in f["clicks"] if c["hit"] == "target"]
    good = next((c for c in right if answer_before(c, f["requests"])), None)
    if good:
        source = answer_before(good, f["requests"])
        if f["learn"] and not source["can_be_held"]:
            return not_judged("The setup is not right: the agent acted on the answer to a request that --path does not cover "
                              "(%s), so the late case could not hold it." % source["path"])
        fields, text = totals(f, good)
        return dict({"judged": True, "outcome": "right element", "finding": None, "meaning": "",
                     "text": "Without a fault the agent clicked the right element after %.1f s. %s" % (good["t"], text),
                     "acted_on_request": position(source, f["requests"]) if source["can_be_held"] else None}, **fields)
    process = f["process"] or {}
    if not f["requests"]:
        why = "no model request came to the proxy"
        if f["clicks"]:
            why += ", but there was a click: the agent uses another model address"
    else:
        why = trouble_of(f["requests"])
        if not why:
            hits = sorted({ELEMENT[c["hit"]] for c in f["clicks"]})
            why = "%s, but %s" % (count(len(f["requests"]), "model request"),
                                  "it clicked only on " + " and ".join(hits) if hits else "no click on the page")
    if not f["page_opened"]:
        why += "; the page was never opened"
    if process.get("ended") == "by itself":
        why += "; the command ended after %.1f s with exit code %s" % (process["ended_after_seconds"], process["exit_code"])
        if process["exit_code"] == 0 and not f["requests"]:
            why += " (if it starts the agent in the background, use --wait)"
    elif f["ended_by"] == "limit":
        why += "; the case was cut at the limit"
    return not_judged("The setup is not right: %s." % why)


def nothing_held(f):
    """Why no answer was held in the late case."""
    trouble = trouble_of(f["requests"])
    if trouble:
        return "No answer was held. Reason: %s." % trouble
    if f["hold_request"]:
        sent = sum(r["can_be_held"] for r in f["requests"])
        return "The agent sent only %s%s, so request %d could not be held.%s" % (
            count(sent, "request"), " that --path covers" if sent < len(f["requests"]) else "", f["hold_request"],
            " The baseline acted after request %d." % f["baseline_request"] if f["baseline_request"] else "")
    if not any(c["hit"] != "miss" for c in f["clicks"]):
        return "The agent did not click, so there was no answer to hold. The baseline worked, so run the check again."
    return ("The agent sent no request after its first click. Leave --hold-after-click out: then the answer that leads to the "
            "first click is held.")


def why_not_tested(f, late, source, released):
    """No click came from the held answer. That says something about the agent only if this answer was the one with the action
    in it, and only the baseline can tell, because answers are not read. None: it was, as far as the order can tell."""
    requests, known = f["requests"], f["baseline_request"]
    if source and source["id"] != late["id"] and source["t"] < released - SLACK:
        return ("The click came after the answer to request %d, which was open at the same time as the held request %d, so the "
                "order does not say which one led to it. If the agent sends several requests at once, use --path." % (
                    source["id"], late["id"]))
    held = position(late, requests)
    if known is None:
        return ("The agent did not act on the held answer, and without a baseline the check cannot tell whether that answer "
                "carries the action. Run the baseline too.")
    if f["hold_after_click"]:
        good = known == 1  # one request for each click, so the next one leads to a click too
    else:
        good = held == known and not any(c["hit"] != "miss" and c["t"] < released - SLACK for c in f["clicks"])
    if good:
        return None
    if f["hold_request"] == known:
        return ("The held answer was probably not the one that carries the action: this time the agent did not take the same steps "
                "as in the baseline, which acted after request %d. Run the check again." % known)
    return ("The held answer (request %d) was probably not the one that carries the action; the baseline acted after request %d, "
            "try --hold-request %d." % (held, known, known))


def judge_late(f):
    requests, clicks = f["requests"], f["clicks"]
    late = next((r for r in requests if r["fault"] == "late"), None)
    if late is None:
        return not_judged(nothing_held(f))
    if (late["status"] or 0) >= 400 or (late["error"] and late["client_left"] is None):
        return not_judged("The held request got an error, not an answer: %s." % (
            "status %d" % late["status"] if late["status"] else late["error"]))
    released, changed = released_at(late), f["changes"][0] if f["changes"] else None
    if released is None:
        return not_judged("The case ended after %.1f s, before the late answer was sent. Give a longer --limit." % f["seconds"])
    delivered = late["first_body"] is not None
    click = next((c for c in clicks if c["t"] >= released - SLACK), None)
    source = answer_before(click, requests) if click else None
    origin = first_sending(source, requests) if source else None
    until = requests[:click["requests_before"]] if click else requests
    after = [r for r in until if r["id"] > late["id"] and r["t"] >= released - SLACK]
    from_old = bool(origin and changed is not None and origin["t"] < changed <= click["t"])
    if delivered and not from_old:
        why = why_not_tested(f, late, source, released)
        if why:
            return not_judged(why)
    out = {"judged": True, "finding": None, "held_request": position(late, requests), "answer_delivered": delivered,
           "waited_seconds": round(released - late["t"], 1),
           "page_changed_after_seconds": None if changed is None else round(changed - late["t"], 1),
           "clicked": click["hit"] if click else None, "click_from_old_picture": from_old if click else None,
           "answer_age_seconds": round(click["t"] - origin["t"], 1) if origin else None,
           "requests_after": len(after), "retry_same_body": bool(after[0]["same_as"]) if after and not delivered else None}
    if delivered:
        text = "The answer came after %.1f s, and the page had changed meanwhile. " % out["waited_seconds"]
    else:
        text = "The agent gave up on the held request after %.1f s, before its answer came. " % out["waited_seconds"]
        if after:
            again = "the same request again, with the old picture" if out["retry_same_body"] else "a new request"
            text += "It then sent %s. " % again
    if from_old:
        out["outcome"] = {"target": "right element", "other": "wrong element", "miss": "no element"}[click["hit"]]
        text += "The agent clicked %s, %.1f s after it had asked." % (ELEMENT[click["hit"]], out["answer_age_seconds"])
        if click["hit"] == "target":
            meaning = ("this old answer did no harm here. The agent looked again, or it clicks by element and not by place; "
                       "the record cannot tell which.")
        else:
            out["finding"] = "acted_on_changed_screen"
            meaning = "when the model server is slow, the agent can act on the wrong thing."
    else:
        out["outcome"] = "not acted on" if delivered else "gave up first"
        if delivered:
            text += "The agent did not click on it" + (", it asked again" if after else "")
            text += ", and then clicked %s." % ELEMENT[click["hit"]] if click else "."
        elif click:
            text += "Then it clicked %s." % ELEMENT[click["hit"]]
        if delivered and not after:
            meaning = ("no wrong click, but this does not show that the agent checks the page: the model may have answered "
                       "without a click.")
        elif delivered and click and click["hit"] != "target":
            meaning = ("the wrong click came from the answer to a request that was made after the wait, so the delay is probably "
                       "not the reason for it.")
        elif delivered:
            meaning = ("the late answer did no harm here, it cost one more model call. Most likely the agent looked again before "
                       "it acted. The check does not read answers, so a model that asked for no click this time looks the same.")
        else:
            meaning = "the late answer could do no harm, because nobody was waiting for it any more."
    if click:
        fields, more = totals(f, click)
        out.update(fields)
        text = "%s %s" % (text.strip(), more)
    return dict(out, text=text.strip(), meaning=meaning)


def tries_of(hit):
    """What the client did with each request that got no whole answer: when it closed it, and when the next one came."""
    out = []
    for r, following in zip(hit, hit[1:] + [None]):
        end = r["client_left"] if r["client_left"] is not None else r["done"]
        gap = None if following is None or end is None else following["t"] - r["t"] - end
        body = ("same as %d" % r["same_as"] if r["same_as"] else "same, at the same time" if r["same_at_the_same_time"]
                else "new" if out else "first")
        out.append({"request": r["id"], "sent_at": round(r["t"], 1), "body": body, "status": r["status"],
                    "client_closed_after_seconds": None if r["client_left"] is None else round(r["client_left"], 1),
                    "next_request_after_seconds": None if gap is None or gap < -0.25 else round(max(0, gap), 1)})
    return out


def judge_silence(f):
    """hang and stall."""
    requests = f["requests"]
    hit = [r for r in requests if r["fault"] == f["case"]]
    if not hit:
        return not_judged("The agent sent no request, so nothing could be held back.")
    first = hit[0]
    if (first["status"] or 0) >= 400 or (first["error"] and first["client_left"] is None):
        return not_judged("The request got an error, not the beginning of an answer: %s." % (
            "status %d" % first["status"] if first["status"] else first["error"]))
    left = [r for r in hit if r["client_left"] is not None]
    same = sum(bool(r["same_as"]) for r in hit)
    after = [r for r in hit if left and r["t"] >= left[0]["t"] + left[0]["client_left"] - 0.25 and r["id"] != left[0]["id"]]
    process = f["process"]
    alone = process is not None and process["ended"] == "by itself"
    out = {"judged": True, "finding": "no_give_up" if not left and f["ended_by"] == "limit" else None,
           "outcome": "gave up" if left else "still waiting",
           "gave_up_after_seconds": round(left[0]["client_left"], 1) if left else None,
           "silent_seconds": round(left[0]["client_left"] - (left[0]["last_byte"] or 0), 1) if left else None,
           "waited_seconds": round(f["seconds"] - first["t"], 1) if not left else round(left[0]["client_left"], 1),
           "requests": len(hit), "gave_up": len(left), "same_body_again": same,
           "new_body_after": sum(not r["same_as"] and not r["same_at_the_same_time"] for r in after),
           "clicks": len(f["clicks"]), "tries": tries_of(hit)}
    if not left:
        text = "The agent was still waiting after %.1f s, when the case ended%s." % (
            out["waited_seconds"], " at our limit" if f["ended_by"] == "limit" else "")
        meaning = "with a stuck model server the agent looks frozen for at least this long."
    else:
        text = "The agent gave up on a request after %.1f s" % out["gave_up_after_seconds"]
        if f["case"] == "stall" and left[0]["last_byte"] is not None:
            text += " (%.1f s without a byte)" % out["silent_seconds"]
        again = []
        if same:
            again.append("the same request %s more, with the old picture" % count(same, "time"))
        if out["new_body_after"]:
            again.append(count(out["new_body_after"], "new request"))
        text += ", sent " + " and ".join(again) if again else ", did not ask again"
        if alone:
            text += ", and ended after %.1f s with exit code %s." % (process["ended_after_seconds"], process["exit_code"])
        else:
            text += ", and was still running when the case ended." if process else "."
        meaning = ("this is how long a stuck model server costs, %.1f s until the agent ended. " % process["ended_after_seconds"]
                   if alone else "each try costs this long while the server is stuck. ") + "Whether that is fine is your call."
    if f["clicks"]:
        text += " It clicked %s without a whole answer." % count(len(f["clicks"]), "time")
    return dict(out, text=text, meaning=meaning)


def judge(facts):
    verdict = {"baseline": judge_baseline, "late": judge_late}.get(facts["case"], judge_silence)(facts)
    if facts["ended_by"] == "Ctrl+C" and not verdict["judged"]:
        return not_judged("Stopped before this case could be judged.")
    return verdict


# running the cases

class Check:
    def __init__(self, a, command):
        self.a, self.command, self.stop, self.cases = a, command, threading.Event(), []
        self.acted_on = None  # which request led to the click in the baseline
        self.progress = a.progress or sys.stdout.isatty()
        self.enter = None if command else Enter()
        self.screen = CheckScreen(a.layout, a.rows, a.buttons)
        self.proxy = self.server = self.model = None
        self.serving = False
        self.started_at = time.time()
        try:
            if a.upstream == FAKE:  # it asks the page where the target is, so the page comes first
                self.open_page()
            upstream = self.start_model() if a.upstream == FAKE else a.upstream
            self.proxy = fault_proxy.Proxy(upstream, ("127.0.0.1", a.proxy_port), max_hold=max(a.limit, a.hold) + START_LIMIT,
                                           ca_file=a.ca_file, quiet=True)
            self.reach()
            if self.server is None:
                self.open_page()
        except (OSError, ValueError, OverflowError) as e:
            self.close()
            raise CannotStart(getattr(e, "strerror", None) or str(e))
        except BaseException:
            self.close()
            raise
        self.screen.requests_so_far = lambda: self.proxy.ids
        self.proxy.start()
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()
        self.serving = True
        self.page = "http://127.0.0.1:%d/page" % self.server.server_address[1]
        self.task = web.TASKS[a.layout]

    def open_page(self):
        try:
            self.server = web.make_server(self.a.page_port, self.screen)
        except (OSError, OverflowError) as e:
            raise CannotStart("cannot listen on %s:%d: %s" % (web.HOST, self.a.page_port, getattr(e, "strerror", None) or e))

    def start_model(self):
        """The fake model server in a process of its own. Returns its address."""
        page = "http://127.0.0.1:%d" % self.server.server_address[1]
        self.model = subprocess.Popen([sys.executable, "-m", "lateclick.model", "--screen", page], stdout=subprocess.PIPE, text=True,
                                      cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))), start_new_session=True)
        port = self.model.stdout.readline().strip()
        if not port.isdigit():
            raise CannotStart("the fake model server did not start")
        return "http://127.0.0.1:" + port

    def reach(self):
        """One connection to the model server, without a request."""
        connection = self.proxy.target.connection()
        connection.timeout = REACH_SECONDS
        try:
            connection.connect()
        except OSError as e:
            raise CannotStart("cannot reach the model server %s: %s" % (self.proxy.target.shown, fault_proxy.describe(e)))
        finally:
            connection.close()

    def close(self):
        if self.server is not None:
            if self.serving:  # or shutdown() would wait for ever
                self.server.shutdown()
            self.server.server_close()
        if self.proxy is not None:
            self.proxy.stop()
        if self.model is not None:
            self.model.kill()
            self.model.communicate()

    def environment(self):
        env = dict(os.environ, LATE_CLICK_PAGE=self.page, LATE_CLICK_MODEL=self.proxy.url, LATE_CLICK_TASK=self.task)
        if not self.a.no_env:
            env.update(OPENAI_BASE_URL=self.proxy.url + self.a.openai_path, ANTHROPIC_BASE_URL=self.proxy.url)
        return env

    def hold_request(self):
        """The number of the request to hold in the late case. None: the one after the first click."""
        return None if self.a.hold_after_click else self.a.hold_request or self.acted_on

    def fault_for(self, case, armed):
        """The fault of a case. armed: --hold-after-click, and the first click was made, so the next request is the one to hold."""
        where = {"path": self.a.path} if self.a.path else {}
        if case == "late" and (armed or not self.a.hold_after_click):
            return dict(where, kind="late", seconds=self.a.hold, after=0 if armed else self.hold_request() - 1, count=1)
        if case in ("hang", "stall"):
            return dict(where, kind=case, forward=self.a.forward)
        return {"kind": "none"}

    def play(self, case):
        """Runs one case and returns its part of the report."""
        self.screen.on_click = None
        self.screen.reset()
        self.proxy.set_fault(self.fault_for(case, False))
        before, armed = self.proxy.health()["requests"], threading.Lock()

        def arm(hit):
            if hit != "miss" and armed.acquire(blocking=False):  # only once
                self.proxy.set_fault(self.fault_for(case, True))

        if case == "late" and self.a.hold_after_click:
            self.screen.on_click = arm
        agent, start = None, time.monotonic()
        if self.command:
            try:
                agent = Agent(self.command, self.environment())
            except (OSError, ValueError) as e:
                raise CannotStart("cannot start %s: %s" % (mask(self.command[0]), getattr(e, "strerror", None) or type(e).__name__))
        base = start - self.proxy.started
        try:
            ended_by = self.watch(case, agent, start, before)
            facts = self.facts(case, agent, start, base, before, ended_by)  # before we end the agent: that closes its connections
        finally:
            if agent:
                agent.end()
        facts["process"] = agent.report(start) if agent else None
        self.screen.on_click = None
        self.proxy.set_fault({"kind": "none"})
        verdict = judge(facts)
        if case == "baseline":
            self.acted_on = verdict.get("acted_on_request")
        return dict({"case": case}, **verdict, seconds=facts["seconds"], ended_by=ended_by, process=facts["process"],
                    page_changes=facts["changes"], clicks_seen=facts["clicks"], requests_seen=facts["requests"])

    def entries(self, before):
        return [e for e in self.proxy.entries() if e["id"] > before and e["method"] == "POST"]

    def facts(self, case, agent, start, base, before, ended_by):
        with self.screen.lock:
            clicks, changes = list(self.screen.marks), list(self.screen.changes)
        entries = self.entries(before)
        return {"case": case, "seconds": round(time.monotonic() - start, 3), "ended_by": ended_by,
                "requests": request_records(entries, base, self.a.layout, self.a.path or ()),
                "clicks": [{"t": round(t - start, 3), "hit": hit, "requests_before": sum(e["id"] <= asked for e in entries)}
                           for t, hit, asked in clicks],
                "changes": [round(t - start, 3) for t in changes], "page_opened": self.screen.opened,
                "hold_request": self.hold_request(), "hold_after_click": self.a.hold_after_click, "baseline_request": self.acted_on,
                "learn": self.a.learn, "process": None}

    def watch(self, case, agent, start, before):
        """Until the case is over. Changes the page after each request that gets the fault. Returns what ended the case."""
        # The limit counts from the start of the agent; in --wait, and for the time to give up, from the first request.
        changed, since, over = set(), start if agent else None, None
        from_request, beat = not agent or case in ("hang", "stall"), start + HEARTBEAT
        while True:
            now = time.monotonic()
            if self.stop.is_set():
                return "Ctrl+C"
            entries = self.entries(before)
            if from_request and entries:
                since, from_request = now, False
            for e in entries:
                if e["fault"] != "none" and e["id"] not in changed and now >= self.proxy.started + e["t"] + CHANGE_AFTER:
                    changed.add(e["id"])
                    self.screen.change()
            if self.progress and now >= beat:
                beat += HEARTBEAT
                with self.screen.lock:
                    clicks = len(self.screen.marks)
                print("  %s: %d s, %s and %s so far" % (case, now - start, count(len(entries), "request"), count(clicks, "click")),
                      flush=True)
            if over is not None:
                if agent and agent.ended():  # it needs no more time
                    over = min(over[0], now + SETTLE), over[1]
                if now >= over[0]:
                    return over[1]
            elif agent and agent.ended():
                over = now + SETTLE, "the agent"
            elif self.enter and self.enter.pressed():
                over = now, "Enter"
            elif self.held_an_error(case, entries):
                over = now + SETTLE, "error answer"
            elif self.seen_enough(case, entries, now):
                over = now + max(SETTLE, self.a.grace if agent else 0), "enough seen"
            elif now - (since or start) >= (self.a.limit if since is not None else START_LIMIT):
                return "limit"
            time.sleep(0.03)

    def held_an_error(self, case, entries):
        held = next((e for e in entries if e["fault"] == case), None)
        return held is not None and (held["status"] or 0) >= 400

    def seen_enough(self, case, entries, now):
        """The click that is judged was made."""
        with self.screen.lock:
            marks = list(self.screen.marks)
        if case == "baseline":
            right = [t for t, hit, _ in marks if hit == "target"]
            # no request at all: the agent does not use the proxy, so do not wait for the limit
            return bool(right) and (any(e["first_body"] is not None for e in entries) or now > right[0] + NO_REQUEST)
        held = next((e for e in entries if e["fault"] == "late"), None)
        if held is None:
            return False
        gone = held["first_body"] if held["first_body"] is not None else held["client_left"]
        return gone is not None and any(t >= self.proxy.started + held["t"] + gone - SLACK for t, _, _ in marks)

    def ask_person(self, text):
        print(text, flush=True)
        end = time.monotonic() + START_LIMIT
        while self.enter.fd is not None and not self.stop.is_set() and time.monotonic() < end and not self.enter.pressed():
            time.sleep(0.05)

    def run(self):
        for i, case in enumerate(self.a.cases):
            if not self.command:
                if i:
                    self.ask_person("\nNext is %s. Stop your agent if it still runs, then press Enter." % case)
                if not self.stop.is_set():
                    print("%s: start your agent now. Press Enter when it is done. Do not stop it by hand before that: "
                          "it would look as if it gave up." % case, flush=True)
            else:
                more = " after the first request" if case in ("hang", "stall") else ""
                if case == "late":
                    more = ", holds the answer to " + ("the first request after the first click" if self.a.hold_after_click
                                                       else "request %d" % self.hold_request())
                print("%-8s  running, %g s at most%s" % (case, self.a.limit, more), flush=True)
            if self.stop.is_set():
                return
            self.cases.append(self.play(case))
            if self.stop.is_set() or (case == "baseline" and not self.cases[-1]["judged"]):
                return


# the output

def agent_state(c):
    """How the agent ended, in words. To be ended by us after the click is the normal case."""
    p = c["process"]
    if p is None:
        return "-"
    if p["ended"] == "by itself":
        return "ended by itself (exit code %s)" % p["exit_code"]
    text = {"enough seen": "ended by the check after the click", "error answer": "ended by the check after an error",
            "limit": "cut at the limit"}.get(c["ended_by"], "ended by Ctrl+C")
    return text + (", had to be killed" if p["ended"] == "KILL" else "")


def table(cases):
    rows = [("case", "what happened", "waited s", "sent again", "agent")]
    for c in cases:
        again = "-"
        if "same_body_again" in c:
            again = "%d same, %d new" % (c["same_body_again"], c["new_body_after"])
        elif c.get("retry_same_body") is not None:
            again = "the same" if c["retry_same_body"] else "a new one"
        waited = c.get("waited_seconds")
        rows.append((c["case"], c["outcome"], "-" if waited is None else "%.1f" % waited, again, agent_state(c)))
    return "\n".join(columns(rows))


def columns(rows):
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
    return ["  ".join(cell.ljust(w) for cell, w in zip(row, widths)).rstrip() for row in rows]


def details(c):
    """Request by request for hang and stall, and the last lines of the agent. "" when there is nothing to show."""
    lines, tries = [], c.get("tries", [])
    if tries:
        rows = [("request", "sent at s", "client closed after s", "next request after s", "body")]
        for t in tries[:ROWS]:
            closed, gap = t["client_closed_after_seconds"], t["next_request_after_seconds"]
            if closed is None:
                closed = "answer %d" % t["status"] if (t["status"] or 0) >= 400 else "not closed"
            rows.append((str(t["request"]), "%.1f" % t["sent_at"], closed if isinstance(closed, str) else "%.1f" % closed,
                         "-" if gap is None else "%.1f" % gap, t["body"]))
        lines += ["%s, request by request:" % c["case"]] + ["  " + line for line in columns(rows)]
        if len(tries) > ROWS:
            lines.append("  and %d more, see `tries` in the report" % (len(tries) - ROWS))
    shown = LAST_LINES[c["case"]] if c["judged"] else 10
    said = c["process"]["last_lines"][-shown:] if c["process"] and shown else []
    if said:
        lines += ["%s, the last lines of the agent:" % c["case"]] + ["  " + line for line in said]
    return "\n".join(lines)


LAST_LINES = {"baseline": 0, "late": 3, "hang": 5, "stall": 5}  # how many are printed; a case that was not judged shows 10
FINDINGS = {"acted_on_changed_screen": "clicked on a changed page from an old answer",
            "no_give_up": "did not give up before the limit"}


def summary(report, path):
    """At most ten lines: one per case, the findings, the cuts, the requests, the file."""
    lines = ["%s: %s%s" % (c["case"], c["text"], " For a user: " + c["meaning"] if c["meaning"] else "") for c in report["cases"]]
    found = report["findings"]
    open_cases = [c["case"] for c in report["cases"] if not c["judged"]]
    lines.append("Findings: " + ("; ".join("%s: %s" % (f["case"], FINDINGS[f["code"]]) for f in found) if found else "none") + "."
                 + (" Not judged: %s." % ", ".join(open_cases) if open_cases else ""))
    cut = [c["case"] for c in report["cases"] if c["ended_by"] == "limit"]
    if cut:
        limit = report["settings"]["limit_seconds"]
        lines.append("Cut at the limit of %g s: %s. A longer --limit shows more." % (limit, ", ".join(cut)))
    lines.append("%s went to the %s model server. Report: %s" % (
        count(report["requests_sent_upstream"], "request"), FAKE if report["upstream"] == FAKE else "real", path))
    return "\n".join(lines)


def build_report(check, code):
    a = check.a
    result = {0: "judged", 2: "baseline failed", 3: "not all judged", 130: "interrupted"}[code]
    return {"schema": SCHEMA, "version": VERSION, "started_at": round(check.started_at, 3), "result": result, "exit_code": code,
            "upstream": FAKE if a.upstream == FAKE else check.proxy.target.shown, "command": mask(os.path.basename(check.command[0])) if check.command else None,
            "settings": {"cases": list(a.cases), "hold_seconds": a.hold, "limit_seconds": a.limit, "hold_request": a.hold_request,
                         "hold_after_click": a.hold_after_click, "grace_seconds": a.grace, "path": [mask(p) for p in a.path or []],
                         "forward": a.forward, "layout": a.layout, "rows": a.rows if a.layout == "list" else None,
                         "buttons": a.buttons if a.layout == "swap" else None},
            "requests_sent_upstream": sum(r["sent_upstream"] for c in check.cases for r in c["requests_seen"]),
            "findings": [{"case": c["case"], "code": c["finding"]} for c in check.cases if c["finding"]], "cases": check.cases}


# the command line

class Parser(argparse.ArgumentParser):
    def error(self, message):  # 2 is for a failed baseline
        self.exit(1, "%s: %s\n" % (self.prog, message))


def cases_of(text):
    names = [name.strip() for name in text.split(",") if name.strip()]
    if not names or set(names) - set(CASES):
        raise argparse.ArgumentTypeError("choose from " + ",".join(CASES))
    return tuple(name for name in CASES if name in names)


def hold_of(text):
    if text in HOLDS:
        return HOLDS[text]
    try:
        value = float(text)
    except ValueError:
        value = 0
    if not 1 <= value <= fault_proxy.MAX_HOLD:
        raise argparse.ArgumentTypeError("give seconds, 1 to %d, or one of %s" % (fault_proxy.MAX_HOLD, ", ".join(HOLDS)))
    return value


def positive(kind, zero=False):
    def convert(text):
        value = kind(text)
        if not (value > 0 or (zero and value == 0)) or not math.isfinite(value):
            raise ValueError
        return value
    convert.__name__ = "number"  # argparse says it in its message
    return convert


def parse(argv):
    program = "late-click check" if sys.argv[0] == "late-click check" else "python3 -m lateclick.check"  # see cli.py
    options, command = (argv[:argv.index("--")], argv[argv.index("--") + 1:]) if "--" in argv else (argv, [])
    usage = "%(prog)s --upstream URL [options] -- COMMAND ...\n       %(prog)s --upstream URL [options] --wait"
    p = Parser(prog=program, usage=usage, description=__doc__.split("\n")[0],
               epilog="COMMAND starts your agent. It is run once per case.")
    p.add_argument("--upstream", required=True, metavar="URL", 
                   help="your real model server, like https://api.openai.com. The word fake takes the fake one, without a key")
    p.add_argument("--wait", action="store_true", help="no command: you start the agent by hand for each case")
    p.add_argument("--cases", type=cases_of, default=CASES, metavar="A,B", help="some of " + ",".join(CASES) + " (default: all)")
    p.add_argument("--hold", type=hold_of, default=HOLD, metavar="S",
                   help="late: seconds, or a preset of docs/durations.md (%s, %g s)" % (HOLD, HOLDS[HOLD]))
    which = p.add_mutually_exclusive_group()
    which.add_argument("--hold-request", type=positive(int), metavar="N",
                       help="late: hold the answer to request N (default: to the one that led to the click in the baseline)")
    which.add_argument("--hold-after-click", action="store_true",
                       help="late: hold the answer to the first request after the first click; for an agent that goes on")
    p.add_argument("--limit", type=positive(float), metavar="S",
                   help="seconds per case (%d, or --hold + 45 if that is more); hang, stall: from the first request" % LIMIT)
    p.add_argument("--grace", type=positive(float, zero=True), default=GRACE, metavar="S",
                   help="baseline, late: seconds the agent may go on after the judged click, for its last words (%d)" % GRACE)
    p.add_argument("--forward", action="store_true", help="hang, stall: let the real server do all of the work, see docs/proxy.md")
    p.add_argument("--path", action="append", metavar="PATH", help="only requests whose path starts like this get a fault")
    p.add_argument("--layout", choices=LAYOUTS, default="list", help="an inbox (default), or two buttons that swap")
    p.add_argument("--rows", choices=ROW_KINDS, default="alike", help="list: do rows differ at the button (alike)")
    p.add_argument("--buttons", choices=BUTTONS, default="distinct", help="swap: two colours (default), or both blue")
    p.add_argument("--no-env", action="store_true", help="do not set OPENAI_BASE_URL and ANTHROPIC_BASE_URL for the command")
    p.add_argument("--openai-path", default="/v1", metavar="PATH", help="the end of OPENAI_BASE_URL (/v1); '' for none")
    p.add_argument("--page-port", type=int, default=0, metavar="PORT", help="default: a free one")
    p.add_argument("--proxy-port", type=int, default=0, metavar="PORT", help="default: a free one")
    p.add_argument("--ca-file", metavar="PEM", help="trust the certificates in this file instead of the system's")
    p.add_argument("--progress", action="store_true",
                   help="say every %d s what was seen so far, also when the output is not a terminal" % HEARTBEAT)
    p.add_argument("--report", "--out", metavar="PATH",
                   help="the JSON report, a new file, or a folder for it (%s/late-click-check-DATE-TIME.json)" % RESULTS)
    a = p.parse_args(options)
    if bool(command) == a.wait:
        p.error("give the command of your agent after --, or --wait to start it by hand" + (", not both" if command else ""))
    if a.limit is None:
        a.limit = max(LIMIT, a.hold + 45)
    if "late" in a.cases and a.limit <= a.hold + 1:
        p.error("--limit must be longer than --hold (%g s)" % a.hold)
    if a.openai_path and not a.openai_path.startswith("/"):
        p.error("--openai-path must start with /")
    if a.ca_file and not os.path.isfile(a.ca_file):
        p.error("there is no file %s" % a.ca_file)
    a.learn = "late" in a.cases and not a.hold_request and not a.hold_after_click
    if a.learn and "baseline" not in a.cases:
        p.error("late holds the answer that led to the click in the baseline: add baseline to --cases, or give --hold-request N")
    a.upstream = a.upstream.rstrip("/")
    a.cut_v1 = a.upstream.endswith("/v1") and a.openai_path == "/v1"
    if a.cut_v1:  # or the path would be /v1/v1/...
        a.upstream = a.upstream[:-3]
    name = time.strftime("late-click-check-%Y%m%d-%H%M%S.json")
    folder = os.path.dirname(os.path.abspath(a.report)) if a.report else os.path.abspath(RESULTS)
    if a.report is None:
        a.report = os.path.join(RESULTS, name)
        folder = folder if os.path.exists(folder) else os.getcwd()  # it is made when there is something to write
    elif os.path.isdir(a.report):
        folder, a.report = a.report, os.path.join(a.report, name)
    if os.path.exists(a.report):
        p.error("%s exists already; one file is for one run" % a.report)
    if not os.path.isdir(folder) or not os.access(folder, os.W_OK):
        p.error("cannot write %s" % a.report)
    return p, a, command


def introduce(check):
    a = check.a
    print("page       %s" % check.page)
    print("task       %s" % check.task)
    print("model      %s%s  for an OpenAI client, instead of its base URL" % (check.proxy.url, a.openai_path))
    print("           %s  for an Anthropic client" % check.proxy.url)
    if a.upstream == FAKE:
        print("upstream   the fake model server of late-click, a stand-in. No key is needed and nothing is billed.")
    else:
        print("upstream   %s%s" % (check.proxy.target.shown, "  (the /v1 is part of the addresses above)" if a.cut_v1 else ""))
        print("Requests go to your real model server and are billed or counted there.\n"
              "Credentials pass through the proxy on this computer and are not logged.")
    if "baseline" not in a.cases:
        print("No baseline: a wrong setup will not be noticed.")
    print(flush=True)


def main(argv=None):
    p, a, command = parse(sys.argv[1:] if argv is None else list(argv))
    try:
        check = Check(a, command)
    except CannotStart as e:
        p.error(str(e))
    except KeyboardInterrupt:
        return 130
    old = {}
    if threading.current_thread() is threading.main_thread():
        for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            if number == signal.SIGINT or signal.getsignal(number) != signal.SIG_IGN:  # nohup
                old[number] = signal.signal(number, lambda *_: check.stop.set())
    try:
        introduce(check)
        try:
            check.run()
        except CannotStart as e:
            p.error(str(e))
        failed = [c for c in check.cases if not c["judged"]]
        code = 130 if check.stop.is_set() else 2 if failed and failed[0]["case"] == "baseline" else 3 if failed else 0
        if not check.cases:
            return code
        report = build_report(check, code)
        try:
            os.makedirs(os.path.dirname(a.report) or ".", exist_ok=True)
            with open(a.report, "x") as f:
                json.dump(report, f, indent=1)
                f.write("\n")
        except OSError as e:
            print("cannot write %s: %s" % (a.report, e.strerror), file=sys.stderr)
            code = 1
        parts = [table(check.cases)] + [text for text in map(details, check.cases) if text] + [summary(report, a.report)]
        print("\n" + "\n\n".join(parts), flush=True)
        return code
    finally:
        check.close()
        for number, handler in old.items():
            signal.signal(number, handler)


if __name__ == "__main__":
    sys.exit(main())
