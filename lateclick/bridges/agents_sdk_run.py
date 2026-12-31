"""Starts the OpenAI Agents SDK's own example, examples/tools/computer_use.py, for run.py, and sums up what it did.

The example is not changed. It gets our page, our model server and a headless browser by environment variables only. It runs
in the sandbox in agents_sdk.sb, with its own home folder and none of the user's environment variables. The bridge,
agents_sdk.py, starts it, writes down what it prints and sends it Stop. docs/agents-sdk.md says how to install it.

`options` (timeout, retries, stream) are not the example's defaults. With them agents_sdk_options.py starts the example.
stop_python_only is an option of the bridge and changes nothing in the example.
"""
import glob
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
AGENTS = os.path.join(ROOT, "agents")
CLONE = os.path.join(AGENTS, "openai-agents-python")  # the repo at the tag of the installed version
EXAMPLE = os.path.join(CLONE, "examples", "tools", "computer_use.py")
PYTHON = os.path.join(AGENTS, "venv-agents-sdk", "bin", "python")
BROWSERS = os.path.join(AGENTS, "pw-browsers")
HOME = os.path.join(AGENTS, "home-agents-sdk")
PROFILE = os.path.join(ROOT, "lateclick", "bridges", "agents_sdk.sb")
OPTIONS = os.path.join(ROOT, "lateclick", "bridges", "agents_sdk_options.py")
COLUMNS = ("model calls", "retries", "ended after s", "ended by", "stop to end s", "left running")
SECONDS = 150


def seconds_for(scenario):
    """How long we wait before we end the example. By its defaults it waits about 1800 s for a server that hangs."""
    return 2400 if scenario in ("hang", "stall") else SECONDS


def driver():
    """Playwright's own Node, in the venv."""
    found = glob.glob(os.path.join(AGENTS, "venv-agents-sdk", "lib", "python3*", "site-packages", "playwright", "driver", "node"))
    return found[0] if found else ""


def shell():
    """The headless Chromium."""
    found = glob.glob(os.path.join(BROWSERS, "chromium_headless_shell-*", "*", "chrome-headless-shell"))
    return found[0] if found else ""


def installed():
    return all(map(os.path.exists, (PYTHON, EXAMPLE, "/usr/bin/sandbox-exec"))) and bool(driver() and shell())


def environment(screen, model, home=None):
    home = home or HOME
    return {"HOME": home, "PATH": "/usr/bin:/bin", "TMPDIR": home, "LANG": "en_US.UTF-8", "NO_PROXY": "*",
            "OPENAI_BASE_URL": model + "/v1", "OPENAI_API_KEY": "test",
            "OPENAI_AGENTS_DISABLE_TRACING": "1",
            "COMPUTER_USE_START_URL": screen + "/page", "COMPUTER_USE_HEADLESS": "1",
            "COMPUTER_USE_BROWSER_CHANNEL": "chromium-headless-shell", "PLAYWRIGHT_BROWSERS_PATH": BROWSERS,
            "PYTHONUNBUFFERED": "1", "PYTHONDONTWRITEBYTECODE": "1"}


def example_argv(home=None, options=None):
    """The sandboxed example itself. Without options this is the way its first lines say: python -m examples.tools.computer_use"""
    home = home or HOME
    program = ["-m", "examples.tools.computer_use"]
    if options and option_args(options):
        program = [OPTIONS] + option_args(options)
    return ["/usr/bin/sandbox-exec", "-D", "HOME=" + os.path.realpath(home), "-D", "PYTHON=" + PYTHON,
            "-D", "REAL_PYTHON=" + os.path.realpath(PYTHON), "-D", "NODE=" + driver(), "-D", "SHELL=" + shell(),
            "-f", PROFILE, PYTHON] + program


def option_args(options):
    out = []
    for name in ("timeout", "retries"):
        if options.get(name) is not None:
            out += ["--" + name, str(options[name])]
    return out + (["--stream"] if options.get("stream") else [])


def label(options):
    """The agent's name in the tables. Runs with options that are not the defaults must not be counted with the others."""
    options = options or {}
    out = "agents-sdk"
    if options.get("timeout") is not None:
        out += "-timeout%g" % options["timeout"]
    if options.get("retries") is not None:
        out += "-retries%d" % options["retries"]
    return out + ("-stream" if options.get("stream") else "")


def argv(screen, model, stop_after=None, seconds=None, home=None, options=None):
    """The bridge. It runs outside the sandbox, with our own Python, and starts the example inside it."""
    home = home or HOME
    os.makedirs(home, exist_ok=True)
    out = [sys.executable, "-m", "lateclick.bridges.agents_sdk", "--screen", screen, "--model", model, "--home", home,
           "--seconds", str(seconds or SECONDS)] + option_args(options or {})
    out += ["--stop-python-only"] if (options or {}).get("stop_python_only") else []
    return out + (["--stop-after", str(stop_after)] if stop_after is not None else [])


def summary(events, requests=()):
    """The extra columns. requests: the log of the model server."""
    def first(kind):
        return next((e for e in events if e["event"] == kind), None)

    ended, stopped = first("task_ended"), first("stop_sent")
    out = {
        "model calls": len(requests),
        "retries": sum(int(r.get("retry") or 0) > 0 for r in requests),
        "ended after s": round(ended["after"], 1) if ended else None,
        "ended by": "; ".join(ended["notes"]) or ended["state"] if ended else None,
        "stop to end s": round(ended["at"] - stopped["at"], 3) if ended and stopped else None,
        "left running": len(ended["left"]) if ended else None,
    }
    # The client tries again by itself, so giving up is counted from the first of the calls in a row without an answer.
    waiting = None
    for r in requests:
        waiting = None if r.get("done") is not None else waiting or r
    if waiting and ended and ended["state"] == "failed" and not stopped and not first("gave_up"):
        out["first stall s"], out["stalls"] = round(ended["time"] - waiting["at"], 1), 1
    return out
