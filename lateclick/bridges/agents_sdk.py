"""The bridge around the OpenAI Agents SDK's example: starts it in the sandbox, writes down what it prints, sends Stop.

One JSON object per line on stdout. `at` is seconds since the start, `time` is time.time():

  task_sent   the example was started
  output      a line that it printed: stream (stdout or stderr) and text. This is all that a person would see
  stop_sent   SIGINT to its process group, what Ctrl+C in a terminal does (--stop-python-only: to Python alone)
  gave_up     our time limit; the example then gets SIGINT too
  task_ended  the example has ended: state (completed, failed, stopped or killed), code, notes (KeyboardInterrupt or its last
              line on stderr, if it did not complete), after (seconds) and left (its processes that were still running a second later)

The example's processes are Python, Playwright's Node and the headless browser. At the end every one that is left is killed. If
this bridge itself is killed, a small watcher process kills the example, and then Node and the browser end by themselves.
"""
import argparse
import json
import os
import signal
import subprocess
import sys
import threading
import time

from . import agents_sdk_run

STOP_WAIT = 15  # seconds after SIGINT until SIGKILL
WATCHER = "import os,sys\nif sys.stdin.read()=='':\n try: os.kill(int(sys.argv[1]),9)\n except OSError: pass"


def children(pid, table=None):
    """The processes under pid, as {pid: command}, children of children too."""
    if table is None:
        out = subprocess.run(["/bin/ps", "-axo", "pid=,ppid=,comm="], stdout=subprocess.PIPE, text=True).stdout
        table = [line.split(None, 2) for line in out.splitlines()]
    found, todo = {}, [pid]
    while todo:
        parent = todo.pop()
        for child, its_parent, name in table:
            if int(its_parent) == parent and int(child) not in found:
                found[int(child)] = os.path.basename(name)
                todo.append(int(child))
    return found


def alive(pids):
    """Those of pids that still run, with the same command."""
    out = subprocess.run(["/bin/ps", "-axo", "pid=,stat=,comm="], stdout=subprocess.PIPE, text=True).stdout
    now = {int(p): (s, os.path.basename(c)) for p, s, c in (line.split(None, 2) for line in out.splitlines())}
    return {p: name for p, name in pids.items() if p in now and now[p][1] == name and not now[p][0].startswith("Z")}


def end_state(code, stopped):
    if stopped:
        return "killed" if code == -signal.SIGKILL else "stopped"
    return "completed" if code == 0 else "failed"


def last_line(lines):
    """The error a person would look for. After Ctrl+C other lines can follow the KeyboardInterrupt."""
    if any(line.startswith("KeyboardInterrupt") for line in lines):
        return "KeyboardInterrupt"
    return next((line.strip() for line in reversed(lines) if line.strip()), "")


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--screen", required=True)
    p.add_argument("--model", required=True)
    p.add_argument("--home", required=True)
    p.add_argument("--seconds", type=float, required=True)
    p.add_argument("--stop-after", type=float)
    p.add_argument("--timeout", type=float)
    p.add_argument("--retries", type=int)
    p.add_argument("--stream", action="store_true")
    p.add_argument("--stop-python-only", action="store_true", help="send SIGINT to Python, not to Playwright's Node too")
    a = p.parse_args()
    options = {k: v for k, v in (("timeout", a.timeout), ("retries", a.retries), ("stream", a.stream)) if v not in (None, False)}

    started, lock, lines = time.monotonic(), threading.Lock(), {"stdout": [], "stderr": []}

    def event(kind, **more):
        with lock:
            print(json.dumps(dict({"event": kind, "at": round(time.monotonic() - started, 3),
                                   "time": round(time.time(), 3)}, **more)), flush=True)

    # A job that a shell started with & ignores SIGINT, and so would the example: it would never see our Ctrl+C.
    signal.signal(signal.SIGINT, signal.default_int_handler)
    event("task_sent", options=options)
    example = subprocess.Popen(agents_sdk_run.example_argv(a.home, options), cwd=agents_sdk_run.CLONE,
                               env=agents_sdk_run.environment(a.screen, a.model, a.home), stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace",
                               start_new_session=True)
    watcher = subprocess.Popen([sys.executable, "-c", WATCHER, str(example.pid)], stdin=subprocess.PIPE,
                               stdout=subprocess.DEVNULL, text=True, start_new_session=True)

    def read(name):
        for line in getattr(example, name):
            lines[name].append(line)
            event("output", stream=name, text=line.rstrip("\n"))

    readers = [threading.Thread(target=read, args=(name,), daemon=True) for name in lines]
    for reader in readers:
        reader.start()

    family, stopped = {}, None
    for kind, limit in sorted([("gave_up", a.seconds)] + ([("stop_sent", a.stop_after)] if a.stop_after is not None else []),
                              key=lambda x: x[1]):
        try:
            example.wait(max(0, limit - (time.monotonic() - started)))
            break
        except subprocess.TimeoutExpired:
            pass
        family.update(children(example.pid))
        event(kind)
        stopped = kind
        if a.stop_python_only:
            example.send_signal(signal.SIGINT)
        else:
            os.killpg(example.pid, signal.SIGINT)
        try:
            example.wait(STOP_WAIT)
        except subprocess.TimeoutExpired:
            example.kill()
            example.wait()
        break
    ended = time.monotonic() - started
    ended_at = round(time.time(), 3)
    watcher.stdin.write("done")
    watcher.stdin.close()
    watcher.wait()
    for reader in readers:
        reader.join(3)
    time.sleep(1)
    left = alive(family)
    for pid in left:
        os.kill(pid, signal.SIGKILL)
    state = end_state(example.returncode, stopped)
    with lock:
        print(json.dumps({"event": "task_ended", "at": round(ended, 3), "time": ended_at, "after": round(ended, 3),
                          "state": state, "code": example.returncode, "left": sorted(left.values()),
                          "notes": [] if state == "completed" else [last_line(lines["stderr"])]}), flush=True)


if __name__ == "__main__":
    main()
