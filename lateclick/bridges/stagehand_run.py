#!/usr/bin/env python3
"""Starts our harness around Stagehand for run.py, sums up what it saw, and runs the measurements that only Stagehand has.

    python3 -m lateclick.bridges.stagehand_run late --screen list-alike --late-seconds 19.7 --act-timeout 10
    python3 -m lateclick.bridges.stagehand_run hang --llm provider --seconds 1800 --name hang-30min

The harness, bridges/stagehand/harness.mjs, runs under the portable Node in agents/node, inside the sandbox in
stagehand.sb, with a home folder of its own and none of the user's environment variables, so it finds no API keys. The
browser is headless and gets its profile in that home folder.

--llm callback (the default) gives Stagehand a model function of ours, without a time limit. --llm provider uses
Stagehand's own OpenAI client. docs/stagehand.md says what each one tests. Python 3.9, standard library only.
"""
import argparse
import glob
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
NODE = os.path.join(ROOT, "agents", "node", "bin", "node")
DEPS = os.path.join(ROOT, "agents", "stagehand-deps")
HOME = os.path.join(ROOT, "agents", "home-stagehand")
BROWSERS = os.path.join(ROOT, "agents", "chrome-stagehand")
CHROME = os.path.join("chrome-mac*", "Google Chrome for Testing.app", "Contents", "MacOS", "Google Chrome for Testing")
HARNESS = os.path.join(ROOT, "bridges", "stagehand", "harness.mjs")
STYLE = "plain"  # the harness uses the model's timing, not the place it answers with
SECONDS = 60
LLMS, STOPS, LINGER = ("callback", "provider"), ("close", "disconnect", "browser", "race"), 2
COLUMNS = ("acts", "requests", "refused", "why refused", "ended after s", "ended by", "stop to end s", "wrong after end")
LOCK_FOLDER = re.compile(r"/T/com\.google\.chrome\.for\.testing\.\w+/SingletonSocket$")


def chrome():
    found = sorted(glob.glob(os.path.join(glob.escape(BROWSERS), "chromium-*", CHROME)))
    return found[-1] if found else None


def installed():
    package = os.path.join(DEPS, "node_modules", "@browserbasehq", "stagehand", "package.json")
    return os.path.exists(NODE) and os.path.exists(package) and bool(chrome()) and os.path.exists("/usr/bin/sandbox-exec")


def environment(home=None):
    home = home or HOME
    return {"HOME": home, "PATH": "/usr/bin:/bin", "TMPDIR": home, "LANG": "en_US.UTF-8"}


def tls():
    """A folder with a key and a certificate, made here once, for our stand-in for api.openai.com on this computer."""
    folder = os.path.join(HOME, "tls")
    if not os.path.isdir(folder):
        os.makedirs(HOME, exist_ok=True)
        new = tempfile.mkdtemp(dir=HOME)
        subprocess.run(["/usr/bin/openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "3650", "-subj",
                        "/CN=late-click", "-keyout", os.path.join(new, "key.pem"), "-out", os.path.join(new, "cert.pem")],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            os.rename(new, folder)
        except OSError:  # another run was faster
            shutil.rmtree(new)
    return folder


def argv(screen, model, stop_after=None, seconds=None, home=None, options=None):
    """options: what the harness calls --llm, --act-timeout and so on, as a dict; True is a flag without a value."""
    home = home or HOME
    os.makedirs(home, exist_ok=True)
    options = dict(options or {})
    out = ["/usr/bin/sandbox-exec", "-D", "HOME=" + home, "-D", "BINARY=" + os.path.realpath(NODE),
           "-D", "BROWSER=" + os.path.realpath(BROWSERS), "-f", os.path.join(ROOT, "lateclick", "bridges", "stagehand.sb"),
           os.path.realpath(NODE), HARNESS, "--deps", DEPS, "--chrome", os.path.realpath(chrome()), "--screen", screen,
           "--model", model, "--seconds", str(seconds or SECONDS)]
    if options.get("llm") == "provider":
        out += ["--tls", tls()]
    if stop_after is not None:
        out += ["--stop-after", str(stop_after)]
    for name, value in options.items():
        out += ["--" + name] if value is True else ["--" + name, str(value)]
    return out


def clean(home):
    """Stops what is left of the browser of the run with this home folder, for when the harness was killed. Stagehand
    starts the browser in a process group of its own. The home folder is in the arguments of every one of its processes."""
    listing = subprocess.run(["ps", "-axww", "-o", "pid=,args="], stdout=subprocess.PIPE, text=True).stdout
    for line in listing.splitlines():
        pid, _, args = line.strip().partition(" ")
        if home + "/" in args and "Chrome for Testing" in args:
            try:
                os.kill(int(pid), signal.SIGKILL)
            except ProcessLookupError:
                pass
    for link in glob.glob(os.path.join(glob.escape(home), "*", "SingletonSocket")):  # its lock folder is elsewhere
        target = os.readlink(link)
        if LOCK_FOLDER.search(target):
            shutil.rmtree(os.path.dirname(target), ignore_errors=True)


def label(options):
    """The name of the agent in the tables: "stagehand" is the callback mode with the defaults of act()."""
    options = options or {}
    return "-".join(["stagehand"] + ["provider"] * (options.get("llm") == "provider") + ["heal"] * bool(options.get("self-heal"))
                    + (["timeout%g" % options["act-timeout"]] if "act-timeout" in options else [])
                    + ["settle"] * (options.get("settle") == "default") + ["nudge"] * ("nudge" in options))


def gave_up(events):
    """Seconds after which act() itself gave up, or None. Not when we stopped it or our limit ended the run."""
    threw = next((e for e in events if e["event"] == "act_threw"), None)
    if not threw or any(e["event"] in ("stop_sent", "gave_up") for e in events):
        return None
    return round(threw["after"], 1)


def summary(events, clicks):
    def first(kind):
        return next((e for e in events if e["event"] == kind), None)

    refused = [e for e in events if e["event"] == "refused"]
    ended, stopped = first("task_ended"), first("stop_sent")
    over = min((e["at"] for e in (ended, stopped) if e), default=None)  # from here on the caller expects no more clicks
    after_end = [c for c in clicks if over is not None and c["at"] > over + 0.05]
    return {
        "acts": sum(e["event"] == "act_done" for e in events),
        "requests": sum(e["event"] == "asked" for e in events),
        "refused": len(refused),
        "why refused": ", ".join(sorted({e["reason"] for e in refused})) or None,
        "ended after s": round(ended["after"], 1) if ended else None,
        "ended by": "; ".join(ended["notes"]) if ended else None,
        "stop to end s": round(ended["at"] - stopped["at"], 3) if ended and stopped else None,
        "clicks after end": len(after_end),
        "wrong after end": sum(c["hit"] == "other" for c in after_end),
    }


def main():
    import run  # it imports this module
    import run_all

    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("scenario", choices=run.SCENARIOS)
    p.add_argument("--screen", choices=run_all.SCREENS, default="list-alike")
    p.add_argument("--late-seconds", type=float)
    p.add_argument("--first", choices=("normal", "fault"), help="is the first answer normal (default: only for late)")
    p.add_argument("--period", type=float, default=run.PERIOD)
    p.add_argument("--start", type=float, default=5)
    p.add_argument("--seconds", type=float, help="bench limit")
    p.add_argument("--acts", type=int, help="how many times act() is called at most")
    p.add_argument("--llm", choices=LLMS, default="callback")
    p.add_argument("--self-heal", action="store_true")
    p.add_argument("--act-timeout", type=float, metavar="S", help="act()'s own timeout option")
    p.add_argument("--settle", help="seconds for domSettleTimeoutMs, or default")
    p.add_argument("--nudge", type=float, metavar="S", help="move the content 40 px down by style, S seconds into the second act")
    p.add_argument("--stop-after", type=float, metavar="S")
    p.add_argument("--stop-how", choices=STOPS, default="close")
    p.add_argument("--linger", type=float, default=LINGER, help="seconds to watch the page after the end")
    p.add_argument("--name", required=True, help="name of the result file, without .json")
    p.add_argument("--out", default=os.path.join(ROOT, "results", "stagehand"))
    a = p.parse_args()
    if not installed():
        p.error("Stagehand is not installed under agents/, or macOS sandbox-exec is missing, see docs/stagehand.md")
    options = {"llm": a.llm, "linger": a.linger}
    for name in ("self-heal", "act-timeout", "settle", "nudge", "acts"):
        value = getattr(a, name.replace("-", "_"))
        if value is not None and value is not False:
            options[name] = value
    if a.stop_after is not None:
        options["stop-how"] = a.stop_how
    run.on_signals()
    result = run.run(a.scenario, "stagehand", style=STYLE, start=a.start, stop_after=a.stop_after, period=a.period,
                     fault_seconds=a.late_seconds, duration=a.seconds, after=None if a.first is None else int(a.first == "normal"),
                     options=options, **run_all.SCREENS[a.screen])
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, a.name + ".json"), "w") as f:
        json.dump(result, f, indent=1)
    print(a.name, json.dumps(result["summary"]))


if __name__ == "__main__":
    main()
