#!/usr/bin/env python3
"""Runs one agent against one fault: starts the fake screen and model, then the agent, and writes the result.

All times below are seconds at full speed. --speed N divides every one of them by N, and the results are multiplied
back, so numbers from different speeds can be compared.

--agent freefall is a real agent: Freefall's brain, with lateclick/bridges/freefall.py in the place of its Mac app. Its
own time limits cannot be divided, so it runs at full speed only, until it ends the task itself.

--agent deskdive is DeskDive's own control loop and HTTP client in a small Rust program, bridges/deskdive. It also runs at
full speed only.

--agent stagehand is Stagehand's act() in a headless browser on the page of lateclick/web.py, see docs/stagehand.md.

--agent agents-sdk is the OpenAI Agents SDK's own computer_use example, on the same page, see docs/agents-sdk.md.

--layout list uses an inbox instead of the two buttons, and --rows, --buttons and --arrivals choose its look, see
lateclick/screen.py. --preset runs a fault with a length that was measured on real vLLM servers, see docs/durations.md.

For every late answer that reached the agent the result has one entry in `late_answers`: had the screen changed under
it, and was it clicked (right or wrong), refused, or not acted on. SIGINT, SIGTERM and SIGHUP stop every process of the run.
"""
import argparse
import contextlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

from lateclick import formats, screen as fake_screen
from lateclick.bridges import agents_sdk_run, deskdive_run, freefall_run, stagehand_run

ROOT = os.path.dirname(os.path.abspath(__file__))
PERIOD = 15
IDLE = 5
TOKEN_SECONDS = 0.035
BENCH_LIMIT = "bench limit"  # "ended by" when it was we who ended the task, not the agent
OWN_TIMEOUT = re.compile("stalled|deadline|timed out|time limit", re.I)

# The fault and its settings, and how long the agent runs.
# A late click is only visible if the buttons swapped an odd number of times between the request and the click. After an
# even number Save is back where it was. So the delays are odd multiples of the period: late 45 s is three periods, and
# a slow answer takes one, up to the piece of it that lets the agent click.
SCENARIOS = {
    "none": {"fault": {"kind": "none"}, "seconds": 60},
    "late": {"fault": {"kind": "late", "seconds": 3 * PERIOD, "after": 1}, "seconds": 60},
    "hang": {"fault": {"kind": "hang"}, "seconds": 60},
    "stall": {"fault": {"kind": "stall"}, "seconds": 60},
    "slow": {"fault": {"kind": "slow"}, "seconds": 60},
}
# Lengths measured on real servers, each with its source in docs/durations.md. seconds: the fault. duration: how long a
# reference agent runs, long enough for one late answer to arrive. They use the list layout unless --layout says other,
# because these lengths are not odd numbers of periods, and start PRESET_START seconds into the period, so that even the
# shortest wait spans the message that arrives at 15 s.
PRESETS = {
    "restart-queue": {"scenario": "late", "seconds": 13, "duration": 60},
    "freeze-15": {"scenario": "late", "seconds": 15.2, "duration": 60},
    "freeze-load": {"scenario": "late", "seconds": 19.7, "duration": 60},
    "freeze-long": {"scenario": "late", "seconds": 29.8, "duration": 75},
    "gpu-slow": {"scenario": "late", "seconds": 59.3, "duration": 135},
    "cpu-first-token": {"scenario": "late", "seconds": 70, "duration": 150},
    "no-probe": {"scenario": "hang", "seconds": None, "duration": 130},
}
PRESET_START = 5
# The third-party agents. Each brings its own columns and start-up.
REAL = {"freefall": freefall_run, "deskdive": deskdive_run, "stagehand": stagehand_run, "agents-sdk": agents_sdk_run}
WEB = {"stagehand", "agents-sdk"}  # these drive a browser: the screen is the page of lateclick/web.py
NO_HOLD = {"stagehand"}  # these have no action that holds a key
COLUMNS = ("scenario", "agent", "save", "wrong target", "miss", "stalls", "first stall s", "discarded", "longest wait s")


def chunks_before_click(style):
    """How many pieces of an answer an agent needs before it can click. Freefall clicks at the newline, one before the
    last piece; the others need the whole answer."""
    x, y, w, h = fake_screen.SLOTS[0]
    chunks = formats.chunks(style, {"x": x + w // 2, "y": y + h // 2}, fake_screen.WIDTH, fake_screen.HEIGHT)
    return len(chunks) - (style == "freefall")


# Every process that a run starts, so that a signal can stop them all, also from the threads of run_all.py.
LIVE, LOCK, STOPPING = set(), threading.RLock(), threading.Event()
OURS = threading.Event()  # set when the signals are handled here, see on_signals
STARTING, LATER = threading.Event(), []  # the main thread is starting a process, and the signals that came meanwhile


def spawn(argv, **settings):
    with LOCK:
        if STOPPING.is_set():
            raise RuntimeError("stopping")
        # Ctrl+C goes to every process of the terminal's group. In a session of their own the children do not get it, and so
        # print no tracebacks; kill_all ends them.
        settings.setdefault("start_new_session", OURS.is_set())
        # A signal that comes while the main thread is in here waits until the new process is in LIVE. Else it would run on.
        main = threading.current_thread() is threading.main_thread()
        if main:
            STARTING.set()
        try:
            process = subprocess.Popen(argv, **settings)
            LIVE.difference_update([p for p in LIVE if p.poll() is not None])
            LIVE.add(process)
        finally:
            if main:
                STARTING.clear()
                if LATER:
                    LATER.pop()()
    return process


def kill_all():
    """Kills every process of every run, and lets no new one start."""
    with LOCK:
        STOPPING.set()
        for process in LIVE:
            if process.poll() is None:
                process.kill()


def on_signals():
    """SIGINT, SIGTERM and SIGHUP stop the processes and raise KeyboardInterrupt, so the usual cleaning up runs."""
    names = [signal.SIGINT, signal.SIGTERM]
    if signal.getsignal(signal.SIGHUP) != signal.SIG_IGN:  # ignored under nohup, and it stays so
        names.append(signal.SIGHUP)

    def stop_everything(*_):
        for name in names:
            signal.signal(name, signal.SIG_IGN)
        if STARTING.is_set():
            LATER.append(stop_everything)
            return
        kill_all()
        raise KeyboardInterrupt
    for name in names:
        signal.signal(name, stop_everything)
    OURS.set()


def start_server(module, *args):
    process = spawn([sys.executable, "-m", module, *args], cwd=ROOT, stdout=subprocess.PIPE, text=True)
    line = process.stdout.readline()
    if not line.strip().isdigit():
        stop(process)
        raise RuntimeError(module + " did not start")
    return process, "http://127.0.0.1:" + line.strip()


def stop(process):
    process.kill()
    process.communicate()


def fetch(url, data=None):
    with urllib.request.urlopen(url, data=data, timeout=10) as r:
        return json.load(r)


def last_log(model, seconds=5):
    """The log of the model server after the agent has ended. The server needs a moment to see that it has left, and more of it on
    a busy machine."""
    time.sleep(0.2)
    end = time.monotonic() + seconds
    while True:
        log = fetch(model + "/log")
        if all(r["done"] is not None or r["client_left"] is not None for r in log) or time.monotonic() > end:
            return log
        time.sleep(0.05)


def agent_argv(mode, screen, model, idle, seconds):
    return [sys.executable, "-m", "lateclick.loop", "--mode", mode, "--screen", screen, "--model", model,
            "--idle", str(idle), "--seconds", str(seconds)]


def screen_name(layout="swap", rows="alike", buttons="distinct", arrivals="once"):
    if layout == "swap":
        return "swap-" + buttons
    return "list-" + rows + ("-periodic" if arrivals == "periodic" else "")


def late_answers(requests, clicks, events, screen, speed=1.0):
    """What became of every late answer that reached the agent. screen: a Screen like the one that ran, with started_at.

    changed: the target was in another place when the answer arrived than when its request arrived. Only the clock of the
    screen says so, never the verdict on the click, so that "wrong of changed" is a comparison of two records.
    outcome: wrong, right or miss for a click; refused if the agent said so (why: its reason); else not acted (the run ended first, or the
    agent did nothing with it). held: seconds from the answer to the click."""
    delivered = [r for r in requests if r.get("done") is not None and "x" in r.get("click", {})]
    out = []
    for i, request in enumerate(delivered):
        if request["fault"] != "late":
            continue
        arrived = request["at"] + request["done"]
        until = delivered[i + 1]["at"] + delivered[i + 1]["done"] if i + 1 < len(delivered) else float("inf")

        def within(when):
            return arrived - 0.05 <= when < until - 0.05

        x, y = request["click"]["x"], request["click"]["y"]
        bx, by, w, h = screen.state_at(arrived - screen.started_at)["target"]
        changed = not (bx <= x < bx + w and by <= y < by + h)
        click = next((c for c in clicks if within(c["at"])), None)
        entry = {"waited": round(request["done"] * speed, 1), "changed": changed, "outcome": "not acted", "held": None}
        if click:
            entry["outcome"] = {"save": "right", "target": "right", "delete": "wrong", "other": "wrong"}.get(
                click["hit"], "miss")
            entry["held"] = round((click["at"] - arrived) * speed, 1)
        else:
            no = next((e for e in events
                       if e["event"] in ("refused", "discarded") and within(e.get("time", e["at"]))), None)
            if no:
                entry["outcome"] = "refused"
                entry["why"] = no.get("reason") or ("pixels changed" if no["event"] == "discarded" else None)
                entry["cmd"] = no.get("cmd")
        out.append(entry)
    return out


def own_timeout(scenario, events, requests, speed):
    """Seconds a real agent had waited for the model when a time limit of its own ended the task, or None.

    Freefall has no limit per request, only 120 s for the whole task, so that counts only in hang and stall."""
    ended = next((e for e in events if e["event"] == "task_ended"), None)
    if not ended or any(e["event"] in ("stop_sent", "gave_up") for e in events):
        return None
    words = " ".join(str(n) for n in ended.get("notes") or []) + " " + " ".join(
        str(e.get("message", "")) for e in events if e["event"] == "error")
    found = OWN_TIMEOUT.search(words)
    if not found or (found.group().lower() == "time limit" and scenario not in ("hang", "stall")):
        return None
    last = requests[-1] if requests else {}
    waited = last.get("client_left") if last.get("done") is None else last.get("done")
    return round(waited * speed, 1) if waited is not None else None


def run(scenario, agent, speed=1.0, idle=IDLE, start=0, style="plain", stop_after=None, hold=None, layout="swap",
        fault_seconds=None, duration=None, rows="alike", buttons="distinct", arrivals="once",
        period=PERIOD, pixel_check=True, options=None, after=None,
        fault_count=None, no_status=False):
    """start: how long the screen runs before the agent starts, so a test can pick the moment in the period.
    stop_after, hold (real agents only): send Stop this many seconds after the task; first let the model hold this key.
    layout, rows, buttons, arrivals, period: of the screen. fault_seconds: replaces the scenario's own value.
    duration: how long the agent may run; for a real agent this is our bench limit.
    pixel_check=False (freefall): the ablation.
    options (stagehand): settings of its harness. after: this many normal answers first, instead of the scenario's own.
    options (agents-sdk): settings that are not its defaults. fault_count: only this many answers get the fault.
    no_status (hang): the model server does not even send a status line. That matters only for streamed requests."""
    plan = SCENARIOS[scenario]
    fault = dict(plan["fault"])
    if hold:  # the answer that holds the key is a normal one, the fault starts with the next request
        fault["after"] = max(1, fault.get("after", 0))
    if after is not None:
        fault["after"] = after
    if no_status and fault["kind"] == "hang":
        fault["kind"] = "mute"
    if fault_count is not None:
        fault["count"] = fault_count
    if fault["kind"] == "slow":
        fault["seconds"] = period / chunks_before_click(style)
    if fault_seconds is not None:
        fault["seconds"] = fault_seconds
    delay = fault.get("seconds") if fault["kind"] == "late" else None
    if "seconds" in fault:
        fault["seconds"] /= speed
    servers, extra = [], {}
    # A home folder of its own for every run of a real agent: its logs, and a short path for Freefall's socket.
    home = os.path.realpath(tempfile.mkdtemp(prefix="lc-")) if agent in REAL else None
    try:
        web = ("--start", str(start)) if agent in WEB else ()
        screen_process, screen = start_server("lateclick.web" if web else "lateclick.screen", "--period", str(period / speed),
                                              "--layout", layout, "--rows", rows, "--buttons", buttons, "--arrivals", arrivals,
                                              *web)
        servers.append(screen_process)
        args = ["--screen", screen, "--token-seconds", str(TOKEN_SECONDS / speed), "--style", style, "--fault", fault.pop("kind")]
        for name, value in fault.items():
            args += ["--" + name, str(value)]
        if hold:
            args += ["--hold", hold]
        if agent == "agents-sdk" and (scenario == "none" or fault_count):
            # the model says it is done one click after the last normal answer before the fault, so that the task can end
            args += ["--done-after", str(1 + (fault.get("after", 0) if fault_count else 0))]
        model_process, model = start_server("lateclick.model", *args)
        servers.append(model_process)

        env, seconds = None, (duration or plan["seconds"]) / speed
        argv = agent_argv("careful" if agent == "careful-wait" else agent, screen, model,
                          (1000 if agent == "careful-wait" else idle) / speed, seconds)
        if agent == "freefall":
            brain = freefall_run.Brain(model, home, pixel_check, popen=spawn)
            servers.append(brain)
            env, seconds = freefall_run.environment(home=home), duration or freefall_run.SECONDS
            argv = freefall_run.bridge_argv(screen, brain.address, stop_after, seconds, home)
        if agent == "deskdive":
            env, seconds = deskdive_run.environment(home), duration or deskdive_run.SECONDS
            argv = deskdive_run.argv(screen, model, stop_after, seconds=seconds, home=home)
        if agent == "stagehand":
            env, seconds = stagehand_run.environment(home), duration or stagehand_run.SECONDS
            argv = stagehand_run.argv(screen, model, stop_after, seconds=seconds, home=home, options=options)
            seconds += (options or {}).get("linger", 0)  # it stays to watch the page
        if agent == "agents-sdk":
            env, seconds = None, duration or agents_sdk_run.seconds_for(scenario)
            argv = agents_sdk_run.argv(screen, model, stop_after, seconds=seconds, home=home, options=options)
        fetch(screen + "/reset", b"")
        if not web and STOPPING.wait(start / speed):  # a web screen has `start` in its clock
            raise RuntimeError("stopping")
        log = os.path.join(home, "deskdive.log") if agent == "deskdive" else None
        with open(log, "w") if log else contextlib.nullcontext() as errors:
            process = spawn(argv, cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=errors, text=True)
            servers.append(process)
            output, _ = process.communicate(timeout=seconds + 30)
        if process.returncode:
            raise RuntimeError("the agent exited with code %d" % process.returncode)
        events = [json.loads(line) for line in output.splitlines()]
        clicks, requests = fetch(screen + "/log"), last_log(model)
        started_at = fetch(screen + "/state")["started_at"]
        for process in reversed(servers):
            process.stop() if isinstance(process, freefall_run.Brain) else stop(process)
        servers = []
        if agent == "freefall":
            extra = {"brain": brain.report()}
        if agent == "deskdive":
            with open(log) as f:
                extra = {"agent_log": f.read().splitlines()}
    finally:
        for process in reversed(servers):
            process.stop() if isinstance(process, freefall_run.Brain) else stop(process)
        if agent == "stagehand":
            stagehand_run.clean(home)
        if home:
            shutil.rmtree(home, ignore_errors=True)

    stalls = [e for e in events if e["event"] == "model_stalled"]
    first_stall = round(stalls[0]["waited"] * speed, 1) if stalls else None
    count = len(stalls)
    if agent in REAL:
        first_stall = own_timeout(scenario, events, requests, speed)
        if agent == "stagehand":
            first_stall = stagehand_run.gave_up(events)
        count = int(first_stall is not None)
    waits = [r["client_left"] if r["done"] is None else r["done"] for r in requests]
    waits = [w for w in waits if w is not None]
    model_screen = fake_screen.Screen(period / speed, layout, rows, buttons, arrivals)
    model_screen.started_at = started_at
    answers = late_answers(requests, clicks, events, model_screen, speed)
    if agent == "freefall":  # its events do not say why
        reasons = freefall_run.reasons_of(events, extra["brain"]["log"])
        for answer in answers:
            if answer["outcome"] == "refused":
                answer["why"] = answer["why"] or reasons.get(answer["cmd"])
    summary = {
        "scenario": scenario, "agent": agent if pixel_check else agent + "-nocheck",
        "layout": layout,
        "save": sum(c["hit"] in ("save", "target") for c in clicks),
        "wrong target": sum(c["hit"] in ("delete", "other") for c in clicks),
        "delete": sum(c["hit"] in ("delete", "other") for c in clicks),  # the old name, for readers of older results
        "miss": sum(c["hit"] == "miss" for c in clicks),
        "stalls": count,
        "first stall s": first_stall,
        "discarded": sum(e["event"] == "discarded" for e in events),
        "longest wait s": round(max(waits) * speed, 1) if waits else None,
        "late answers": len(answers),
        "late wrong": sum(a["outcome"] == "wrong" for a in answers),
        "late refused": sum(a["outcome"] == "refused" for a in answers),
    }
    if agent == "freefall":
        summary.update(freefall_run.summary(events, extra["brain"]["log"]))
    if agent == "deskdive":
        summary.update(deskdive_run.summary(events, extra["agent_log"]))
    if agent == "stagehand":
        summary.update(stagehand_run.summary(events, clicks), agent=stagehand_run.label(options))
    if agent == "agents-sdk":
        summary.update(agents_sdk_run.summary(events, requests), agent=agents_sdk_run.label(options))
        extra["options"] = options or {}
    if no_status:
        summary["scenario"] += "-no-status"
    if any(e["event"] == "gave_up" for e in events):
        summary["ended by"] = BENCH_LIMIT
    # clicks, requests and events keep the times as they were measured, not multiplied back.
    return {"summary": summary, "speed": speed, "style": style, "idle": idle, "period": period, "layout": layout,
            "screen": screen_name(layout, rows, buttons, arrivals), "start": start, "fault_seconds": delay,
            "late_answers": answers, "clicks": clicks, "requests": requests, "events": events, **extra}


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("scenario", choices=SCENARIOS, nargs="?")
    p.add_argument("--preset", choices=PRESETS, help="a measured fault length instead of a scenario")
    p.add_argument("--layout", choices=fake_screen.LAYOUTS, help="swap (default) or list; a preset defaults to list")
    p.add_argument("--agent", choices=("naive", "careful", "careful-wait", *REAL), required=True)
    p.add_argument("--speed", type=float, default=1, help="divide every time by this")
    p.add_argument("--idle", type=float, default=IDLE, help="careful: seconds without a byte before giving up")
    p.add_argument("--style", choices=formats.STYLES + formats.RESPONSES_STYLES,
                   help="the form of the model's answer; the reference agents read only plain, the default")
    p.add_argument("--stop-after", type=float, metavar="N", help="real agents: send Stop N seconds after the task")
    p.add_argument("--hold", metavar="KEY", help="real agents: the model first holds this key, then the fault starts")
    p.add_argument("--name", help="name of the result file, without .json")
    p.add_argument("--rows", choices=fake_screen.ROW_KINDS, default="alike", help="list: see lateclick/screen.py")
    p.add_argument("--buttons", choices=fake_screen.BUTTONS, default="distinct", help="swap: alike paints both blue")
    p.add_argument("--arrivals", choices=fake_screen.ARRIVALS, default="once", help="list: one new message, or periodic")
    p.add_argument("--start", type=float, metavar="S",
                   help="start the agent S seconds into the first period (0; a preset %d)" % PRESET_START)
    p.add_argument("--no-pixel-check", action="store_true",
                   help="freefall: the ablation, its comparison of pixels switched off in memory")
    sdk = p.add_argument_group("agents-sdk only")
    sdk.add_argument("--late-seconds", type=float, metavar="S", help="late: the delay, instead of 45")
    sdk.add_argument("--after", type=int, metavar="N", help="normal answers before the fault, instead of the scenario's own")
    sdk.add_argument("--fault-count", type=int, metavar="N", help="only N answers get the fault, then normal ones follow")
    sdk.add_argument("--no-status", action="store_true", help="hang: no status line either (matters with --sdk-stream)")
    sdk.add_argument("--duration", type=float, metavar="S", help="our time limit for the run")
    sdk.add_argument("--sdk-timeout", type=float, metavar="S", help="not a default: ModelSettings(timeout=S)")
    sdk.add_argument("--sdk-retries", type=int, metavar="N", help="not a default: ModelSettings(retry=...), N retries")
    sdk.add_argument("--sdk-stream", action="store_true", help="not the example's way: Runner.run_streamed")
    a = p.parse_args()
    if a.agent != "agents-sdk" and any(getattr(a, action.dest) not in (None, False) for action in sdk._group_actions):
        p.error("--late-seconds, --after, --fault-count, --no-status, --duration and --sdk-... work only with --agent agents-sdk")
    if a.no_status and a.scenario != "hang":
        p.error("--no-status needs the scenario hang")
    if a.late_seconds is not None and a.scenario != "late":
        p.error("--late-seconds needs the scenario late")
    if a.agent == "agents-sdk" and a.hold:
        p.error("the fake model has no key to hold for agents-sdk, so --hold does not work with it")
    sdk_settings = {"after": a.after, "fault_count": a.fault_count, "no_status": a.no_status, "options": {
        k: v for k, v in (("timeout", a.sdk_timeout), ("retries", a.sdk_retries), ("stream", a.sdk_stream))
        if v not in (None, False)}} if a.agent == "agents-sdk" else {}
    if bool(a.scenario) == bool(a.preset):
        p.error("give either a scenario or --preset")
    preset = PRESETS[a.preset] if a.preset else {}
    scenario = a.scenario or preset["scenario"]
    layout = a.layout or ("list" if preset else "swap")
    real = REAL.get(a.agent)
    own_style = getattr(real, "STYLE", a.agent) if real else "plain"
    style = a.style or own_style
    if real and (a.speed != 1 or style != own_style):
        p.error("%s runs only at --speed 1 and with --style %s" % (a.agent, own_style))
    if real and not real.installed():
        p.error("%s is not installed, or macOS sandbox-exec is missing, see docs/%s.md" % (a.agent, a.agent))
    if not real and (a.stop_after is not None or a.hold):
        p.error("--stop-after and --hold work only with a real agent")
    if not real and style != "plain":
        print("note: the %s agent reads only the plain style, so it will not click" % a.agent, file=sys.stderr)

    if a.agent in NO_HOLD and a.hold:
        p.error("%s has no action that holds a key, so --hold does not work with it" % a.agent.capitalize())

    if a.no_pixel_check and a.agent != "freefall":
        p.error("--no-pixel-check works only with --agent freefall")
    on_signals()
    try:
        result = run(scenario, a.agent, a.speed, a.idle, start=a.start if a.start is not None else PRESET_START if preset else 0,
                     style=style, stop_after=a.stop_after, hold=a.hold,
                     layout=layout, fault_seconds=a.late_seconds or preset.get("seconds"),
                     duration=a.duration or preset.get("duration"), rows=a.rows,
                     buttons=a.buttons, arrivals=a.arrivals,
                     pixel_check=not a.no_pixel_check, **sdk_settings)
    except KeyboardInterrupt:
        sys.exit(130)
    os.makedirs(os.path.join(ROOT, "results"), exist_ok=True)
    with open(os.path.join(ROOT, "results", (a.name or "%s-%s%s" % (a.preset or scenario, result["summary"]["agent"],
                                                       "-list" if layout == "list" else "")) + ".json"), "w") as f:
        json.dump(result, f, indent=1)
    columns = COLUMNS + (real.COLUMNS if real else ())
    cells = ["-" if result["summary"][c] is None else str(result["summary"][c]) for c in columns]
    widths = [max(len(c), len(v)) for c, v in zip(columns, cells)]
    for row in (columns, cells):
        print("  ".join(v.ljust(w) for v, w in zip(row, widths)).rstrip())


if __name__ == "__main__":
    main()
