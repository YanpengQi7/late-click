"""Starts Freefall's brain and our bridge for run.py, and sums up what the bridge saw. Python 3.9, standard library only.

The brain runs from agents/venv-freefall inside the sandbox in freefall.sb, with its own home folder and none of the
user's environment variables, so it finds no API keys and no settings.
"""
import glob
import json
import os
import signal
import socket
import subprocess
import time

SOCKET_LIMIT = 103  # bytes in the path of a unix socket on macOS
# Runs the brain with its comparison of pixels before a click switched off, in memory only. For the ablation.
NO_PIXEL_CHECK = """import runpy, sys
from freefall.server import dispatch
dispatch.stale = lambda cmd, frame, latest, now: False
sys.argv[0] = 'freefall'
runpy.run_module('freefall', run_name='__main__')"""

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
VENV = os.path.join(ROOT, "agents", "venv-freefall")
HOME = os.path.join(ROOT, "agents", "home-freefall")
PYTHON = os.path.join(VENV, "bin", "python")
SECONDS = 150  # how long the bridge waits; Freefall ends every task itself after 120 s
COLUMNS = ("refused", "why refused", "confirmed", "ended after s", "ended by", "stop to end s", "longest hold s",
           "held at end")


def installed():
    return os.path.exists(PYTHON) and os.path.exists("/usr/bin/sandbox-exec")


def sandboxed(*argv, home=None):
    settings = {"HOME": home or HOME, "PYTHON": PYTHON, "REAL_PYTHON": os.path.realpath(PYTHON)}
    out = ["/usr/bin/sandbox-exec"]
    for name, value in settings.items():
        out += ["-D", name + "=" + value]
    return out + ["-f", os.path.join(ROOT, "lateclick", "bridges", "freefall.sb"), PYTHON, *argv]


def environment(model=None, home=None):
    home = home or HOME
    env = {"HOME": home, "PATH": "/usr/bin:/bin", "TMPDIR": home, "LANG": "en_US.UTF-8", "PYTHONDONTWRITEBYTECODE": "1",
           "PYTHONUNBUFFERED": "1", "NO_PROXY": "*"}
    if model:
        env.update({
            "FREEFALL_PROVIDER": "openai-compatible:late-click",
            "FREEFALL_OPENAI_COMPATIBLE_BASE_URL": model + "/v1",
            "FREEFALL_DECIDER": "local",  # the second model: rules instead of a hosted service
            "FREEFALL_STT": "off",
            "FREEFALL_DRIVE_ALLOWED": "true",
            "FREEFALL_DATA_DIR": os.path.join(home, ".freefall"),
        })
    return env


class Brain:
    """`freefall serve` as a process of our own."""

    def __init__(self, model, home=None, pixel_check=True, popen=subprocess.Popen):
        home = home or HOME
        check_socket_path(home)
        os.makedirs(home, exist_ok=True)
        self.output, self.runs = os.path.join(home, "brain.log"), os.path.join(home, "runs")
        self.known = set(glob.glob(os.path.join(self.runs, "*.jsonl")))
        with socket.socket() as s:  # the brain wants a port number; ask the system for a free one
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.address = "ws://127.0.0.1:%d/v1/session" % port
        program = ("-m", "freefall") if pixel_check else ("-c", NO_PIXEL_CHECK)
        with open(self.output, "w") as f:
            self.process = popen(
                sandboxed(*program, "serve", "--port", str(port), "--runs-dir", self.runs, home=home),
                cwd=home, env=environment(model, home), stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT)
        end = time.monotonic() + 60
        while "brain listening" not in read(self.output):
            if self.process.poll() is not None or time.monotonic() > end:
                self.stop()
                raise RuntimeError("Freefall's brain did not start:\n" + read(self.output))
            time.sleep(0.05)

    def stop(self):
        if self.process.poll() is None:
            self.process.send_signal(signal.SIGTERM)
            try:
                self.process.wait(8)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()

    def report(self):
        """What the brain itself wrote about the run: its output and its log."""
        log = []
        for path in sorted(set(glob.glob(os.path.join(self.runs, "*.jsonl"))) - self.known):
            log += [json.loads(line) for line in read(path).splitlines()]
        return {"output": read(self.output).splitlines(), "log": log}


def check_socket_path(home):
    """Freefall puts its control socket in its home folder. Too long a path fails there as "port in use"."""
    path = os.path.join(os.path.realpath(home), ".freefall", "control-65535.sock")
    if len(os.fsencode(path)) > SOCKET_LIMIT:
        raise RuntimeError("Freefall's control socket path is %d bytes, macOS allows %d. Use a shorter home folder "
                           "(set TMPDIR to a short path): %s" % (len(os.fsencode(path)), SOCKET_LIMIT, path))


def bridge_argv(screen, brain, stop_after, seconds=None, home=None):
    argv = sandboxed("-m", "lateclick.bridges.freefall", "--screen", screen, "--brain", brain,
                     "--seconds", str(seconds or SECONDS), home=home)
    return argv + (["--stop-after", str(stop_after)] if stop_after is not None else [])


def reasons_of(events, log):
    """Why the brain refused each line it refused. log: the brain's own log, which has most reasons."""
    reasons = {e["cmd"]: e["reason"] for e in events if e["event"] == "blocked"}
    for entry in log:
        if entry["type"] == "timing" and entry["extra"].get("error"):
            reasons.setdefault(entry["extra"].get("cmd_id"), entry["extra"]["error"])
    return reasons


def summary(events, log):
    """The extra columns. events: from the bridge. log: the brain's own log, which has the reason of a refusal."""
    def first(kind):
        return next((e for e in events if e["event"] == kind), None)

    reasons = reasons_of(events, log)
    refused = [e for e in events if e["event"] == "refused"]
    ended, stopped, closing = first("task_ended"), first("stop_sent"), first("closing")
    return {
        "refused": len(refused),
        "why refused": ", ".join(sorted({reasons.get(e["cmd"], "?") for e in refused})) or None,
        "confirmed": sum(e["event"] == "confirmed" for e in events),
        "ended after s": round(ended["after"], 1) if ended else None,
        "ended by": "; ".join(ended["notes"]) or ended["state"] if ended else None,
        "stop to end s": round(ended["at"] - stopped["at"], 3) if ended and stopped else None,
        "longest hold s": max((round(e["down"], 1) for e in events if e["event"] == "let_go"), default=None),
        "held at end": " ".join(closing["held"]) or None if closing else None,
    }


def read(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()
