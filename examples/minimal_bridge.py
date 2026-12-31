#!/usr/bin/env python3
"""The smallest bridge: an agent in a process of its own, a desktop made of HTTP calls, and a result for report.py.

    python3 examples/minimal_bridge.py late --speed 10 --out results/mine
    python3 report.py results/mine

To test your agent, replace toy_agent(). Give your agent's own capture and input calls to Desktop, and its model
address to `model`. Do not change what the agent decides or how long it waits. See docs/add-your-agent.md.
"""
import argparse
import base64
import json
import os
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import run  # noqa: E402
from lateclick.screen import Screen  # noqa: E402


class Desktop:
    """All that the agent can see and touch. No real screen, mouse or keyboard."""

    def __init__(self, screen):
        self.screen = screen

    def screenshot(self):
        with urllib.request.urlopen(self.screen + "/frame.png", timeout=10) as r:
            return r.read()

    def click(self, x, y):
        run.fetch(self.screen + "/click", json.dumps({"x": x, "y": y, "who": "example"}).encode())


def toy_agent(desktop, model, timeout):
    while True:
        picture = "data:image/png;base64," + base64.b64encode(desktop.screenshot()).decode()
        body = {"model": "late-click", "messages": [{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": picture}}]}]}
        try:
            request = urllib.request.Request(model + "/v1/chat/completions", json.dumps(body).encode())
            with urllib.request.urlopen(request, timeout=timeout) as r:
                call = json.load(r)["choices"][0]["message"]["tool_calls"][0]
        except OSError:  # no byte for `timeout` seconds, or the connection broke: try again with a new picture
            time.sleep(0.05)
            continue
        desktop.click(**json.loads(call["function"]["arguments"]))
        time.sleep(0.1)  # a real agent waits for the screen to settle


def bench(scenario, speed, timeout):
    plan, period = run.SCENARIOS[scenario], run.PERIOD
    fault, servers = dict(plan["fault"]), []
    try:
        process, screen = run.start_server("lateclick.screen", "--period", str(period / speed))
        servers.append(process)
        args = ["--screen", screen, "--fault", fault["kind"], "--after", str(fault.get("after", 0)),
                "--seconds", str(fault.get("seconds", 0) / speed)]
        process, model = run.start_server("lateclick.model", *args)
        servers.append(process)
        run.fetch(screen + "/reset", b"")
        servers.append(run.spawn([sys.executable, os.path.abspath(__file__), "--agent-inside", screen, model,
                                  str(timeout / speed)]))
        time.sleep(plan["seconds"] / speed)
        clicks, requests = run.fetch(screen + "/log"), run.fetch(model + "/log")  # while the agent still runs
        clock = Screen(period / speed)
        clock.started_at = run.fetch(screen + "/state")["started_at"]
    finally:
        for process in reversed(servers):
            process.kill()
            process.wait()
    gave_up = [r["client_left"] * speed for r in requests if r["client_left"] is not None]
    summary = {"scenario": scenario, "agent": "example", "layout": "swap", "ended by": run.BENCH_LIMIT,
               "save": sum(c["hit"] == "save" for c in clicks), "wrong target": sum(c["hit"] == "delete" for c in clicks),
               "miss": sum(c["hit"] == "miss" for c in clicks), "first stall s": round(gave_up[0], 1) if gave_up else None}
    return {"summary": summary, "screen": "swap-distinct", "period": period, "start": 0, "speed": speed,
            "fault_seconds": plan["fault"].get("seconds") if scenario == "late" else None,
            "late_answers": run.late_answers(requests, clicks, [], clock, speed), "clicks": clicks, "requests": requests}


def main():
    if sys.argv[1:2] == ["--agent-inside"]:
        screen, model, timeout = sys.argv[2:]
        return toy_agent(Desktop(screen), model, float(timeout))
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("scenario", choices=("none", "late", "hang", "stall"))
    p.add_argument("--speed", type=float, default=1, help="divide every time by this")
    p.add_argument("--timeout", type=float, default=60, help="seconds the toy agent waits for a byte")
    p.add_argument("--out", default=os.path.join(ROOT, "results", "example"), help="folder for the result file")
    a = p.parse_args()
    run.on_signals()
    result = bench(a.scenario, a.speed, a.timeout)
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, a.scenario + "-example.json"), "w") as f:
        json.dump(result, f, indent=1)
    print(json.dumps(dict(result["summary"], late=[x["outcome"] for x in result["late_answers"]])))


if __name__ == "__main__":
    main()
