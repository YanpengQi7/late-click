"""Starts DeskDive's control loop for run.py, and sums up what it did. Python 3.9, standard library only.

The program is bridges/deskdive, a small Rust crate around DeskDive's own code; docs/deskdive.md says how to build it. It runs
inside the sandbox in deskdive.sb, with its own home folder and none of the user's environment variables.
"""
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HOME = os.path.join(ROOT, "agents", "home-deskdive")
BINARY = os.path.join(ROOT, "agents", "target-deskdive", "debug", "late-click-deskdive")
LOG = os.path.join(HOME, "deskdive.log")
SECONDS = 150  # how long the program waits; DeskDive has no time limit for a whole task
COLUMNS = ("waiting shown after s", "refused", "why refused", "ended after s", "ended by", "stop to end s", "longest hold s",
           "held at end")


def installed():
    return os.path.exists(BINARY) and os.path.exists("/usr/bin/sandbox-exec")


def argv(screen, model, stop_after=None, move_window=None, seconds=None, home=None):
    """move_window: make the window smaller after this many seconds. DeskDive must then refuse an older click."""
    home = home or HOME
    os.makedirs(home, exist_ok=True)
    out = ["/usr/bin/sandbox-exec", "-D", "HOME=" + home, "-D", "BINARY=" + BINARY,
           "-f", os.path.join(ROOT, "lateclick", "bridges", "deskdive.sb"),
           BINARY, "--screen", screen, "--model", model, "--seconds", str(seconds or SECONDS)]
    for name, value in (("--stop-after", stop_after), ("--move-window", move_window)):
        out += [name, str(value)] if value is not None else []
    return out


def environment(home=None):
    home = home or HOME
    return {"HOME": home, "PATH": "/usr/bin:/bin", "TMPDIR": home, "LANG": "en_US.UTF-8", "NO_PROXY": "*"}


def summary(events, log=()):
    """The extra columns. log: DeskDive's own log, which has the moment when it shows "waiting" on its overlay."""
    def first(kind):
        return next((e for e in events if e["event"] == kind), None)

    refused = [e for e in events if e["event"] == "refused"]
    ended, stopped, closing = first("task_ended"), first("stop_sent"), first("closing")
    waits = re.findall(r"waiting_on_model elapsed_ms=(\d+)", "\n".join(log))
    errors = [e["message"] for e in events if e["event"] == "error"]
    return {
        "waiting shown after s": round(int(waits[0]) / 1000, 1) if waits else None,
        "refused": len(refused),
        "why refused": ", ".join(sorted({str(e["reason"]) for e in refused})) or None,
        "ended after s": round(ended["after"], 1) if ended else None,
        "ended by": "; ".join([ended["state"]] + errors) if ended else None,
        "stop to end s": round(ended["at"] - stopped["at"], 3) if ended and stopped else None,
        "longest hold s": max((round(e["down"], 1) for e in events if e["event"] == "let_go"), default=None),
        "held at end": " ".join(closing["held"]) or None if closing else None,
    }
