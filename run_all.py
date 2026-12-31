#!/usr/bin/env python3
"""Runs scenarios for agents on screens, several times each, and writes the results and a table to results/<date-time>/.

    python3 run_all.py                                        all scenarios, naive and careful, once
    python3 run_all.py --scenarios late --agents naive deskdive --screens list-alike swap-alike \\
        --late-seconds 15.2 45 --runs 3

The runs of one row start at different moments of the first period (--starts), so three runs are three timings.
Runs are independent and run side by side, --jobs at most; a real agent's run has a home folder of its own. Real agents
always run at full speed, with their own answer style, and are skipped if their tools are not under agents/.
SIGINT, SIGTERM and SIGHUP stop every process.
"""
import argparse
import datetime
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed

import report
import run

REFERENCE = ("naive", "careful", "careful-wait")
SCREENS = {"list-alike": {"layout": "list", "rows": "alike"}, "list-distinct": {"layout": "list", "rows": "distinct"},
           "swap-distinct": {"layout": "swap", "buttons": "distinct"},
           "swap-alike": {"layout": "swap", "buttons": "alike"}}


def starts_for(runs):
    """Seconds into the period at which the runs of a row start: spread over 1 to 9, so that a first answer and click
    come before the first change of the screen at 15 s, also for an agent that needs a few seconds before it clicks."""
    return [1.0] if runs == 1 else [round(1 + 8 * i / (runs - 1), 1) for i in range(runs)]


def plan(scenarios, agents, screens, delays, starts, available):
    """One job per run. Returns (jobs, skipped agents). delays: for late, None stands for the scenario's own.
    available(agent) says whether a real agent can run."""
    jobs, skipped = [], []
    for agent in agents:
        if agent in run.REAL and not available(agent):
            skipped.append(agent)
            continue
        for screen in screens:
            for scenario in scenarios:
                for delay in delays if scenario == "late" else [None]:
                    jobs += [{"scenario": scenario, "agent": agent, "screen": screen, "delay": delay, "n": n + 1,
                              "start": start} for n, start in enumerate(starts)]
    return jobs, skipped


def file_name(job):
    delay = "" if job["delay"] is None else "-%g" % job["delay"]
    return "%s-%s%s-%s-%d.json" % (job["screen"], job["scenario"], delay, job["agent"], job["n"])


def one(job, folder, speed, more):
    """more: settings of run.run() that only some agents have, by agent."""
    scenario, agent, delay = job["scenario"], job["agent"], job["delay"]
    real = agent in run.REAL
    settings = dict(SCREENS[job["screen"]], start=job["start"], fault_seconds=delay,
                    duration=None if delay is None else max(60, delay + 45), **more.get(agent, {}))
    try:
        result = run.run(scenario, agent, 1 if real else speed, style=getattr(run.REAL[agent], "STYLE", agent) if real else "plain", **settings)
    except Exception as e:  # one broken run must not lose the others
        result = {"summary": {"scenario": scenario, "agent": agent}, "screen": job["screen"], "fault_seconds": delay,
                  "start": job["start"], "error": repr(e)}
    with open(os.path.join(folder, file_name(job)), "w") as f:
        json.dump(result, f, indent=1)
    print("%s: %s" % (file_name(job), result.get("error", "done")), file=sys.stderr, flush=True)
    return result


def new_folder(root):
    os.makedirs(root, exist_ok=True)
    name = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    for i in range(1, 1000):
        folder = os.path.join(root, name if i == 1 else "%s-%d" % (name, i))
        try:
            os.mkdir(folder)
            return folder
        except FileExistsError:
            pass
    raise RuntimeError("no free folder name under " + root)


def positive(text):
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return value


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--scenarios", nargs="+", choices=run.SCENARIOS, default=list(run.SCENARIOS))
    p.add_argument("--agents", nargs="+", choices=REFERENCE + tuple(run.REAL), default=["naive", "careful"])
    p.add_argument("--screens", nargs="+", choices=SCREENS, default=["swap-distinct"])
    p.add_argument("--late-seconds", nargs="+", type=float, default=[None], help="delays for late, instead of 45")
    p.add_argument("--runs", type=positive, default=1, help="runs of each row, each with another start")
    p.add_argument("--starts", nargs="+", type=float, help="seconds into the period, one run each; instead of --runs")
    p.add_argument("--jobs", type=positive, default=4, help="runs side by side at most")
    p.add_argument("--speed", type=float, default=1, help="reference agents only: divide every time by this")
    p.add_argument("--out", default=os.path.join(run.ROOT, "results"), help="where the dated folder is made")
    a = p.parse_args(argv)

    def once(values):
        return list(dict.fromkeys(values))

    jobs, skipped = plan(once(a.scenarios), once(a.agents), once(a.screens), once(a.late_seconds),
                         a.starts or starts_for(a.runs), lambda agent: run.REAL[agent].installed())
    for agent in skipped:
        print("skipped %s: its tools are not under agents/ (or macOS sandbox-exec is missing), see docs/%s.md"
              % (agent, agent), file=sys.stderr)
    if not jobs:
        p.error("nothing to run")
    if a.speed != 1 and any(job["agent"] in run.REAL for job in jobs):
        print("note: real agents run at full speed, --speed is for the reference agents", file=sys.stderr)
    folder = new_folder(a.out)
    more = {}
    run.on_signals()
    pool = ThreadPoolExecutor(a.jobs)
    futures = []
    try:
        futures = [pool.submit(one, job, folder, a.speed, more) for job in jobs]
        results = [future.result() for future in as_completed(futures)]
    except KeyboardInterrupt:
        for future in futures:
            future.cancel()
        pool.shutdown()
        print("stopped; unfinished results in " + folder, file=sys.stderr)
        return 130
    pool.shutdown()
    print(report.write(folder), end="")
    print("written to " + folder)
    return 1 if any("error" in r for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
