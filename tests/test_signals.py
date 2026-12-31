"""SIGINT, SIGTERM and SIGHUP to run.py and run_all.py stop the screen, the model and the agent."""
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest

import run
from lateclick.bridges import deskdive_run, freefall_run


def descendants(pid):
    lines = subprocess.run(["ps", "-axo", "pid=,ppid="], stdout=subprocess.PIPE, text=True, check=True).stdout
    children = {}
    for child, parent in (map(int, line.split()) for line in lines.splitlines()):
        children.setdefault(parent, []).append(child)
    found = []
    todo = [pid]
    while todo:
        for child in children.get(todo.pop(), []):
            found.append(child)
            todo.append(child)
    return found


def alive(pid):
    done = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], stdout=subprocess.PIPE, text=True)
    return done.stdout.strip()[:1] not in ("", "Z")


class SignalTest(unittest.TestCase):
    def check(self, number, argv, processes):
        program = subprocess.Popen([sys.executable, *argv], cwd=run.ROOT, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL)
        self.addCleanup(program.kill)
        end = time.monotonic() + 30
        while len(descendants(program.pid)) < processes and time.monotonic() < end:
            time.sleep(0.1)
        time.sleep(1)
        started = descendants(program.pid)
        self.assertGreaterEqual(len(started), processes)
        program.send_signal(number)
        self.assertEqual(program.wait(15), 130)
        time.sleep(0.5)
        self.assertEqual([pid for pid in started if alive(pid)], [])

    def test_run(self):
        for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            with self.subTest(signal=number):
                # screen, model, agent
                self.check(number, ["run.py", "hang", "--agent", "naive", "--name", "zz-signal-test"], 3)

    def test_ctrl_c_in_a_terminal_prints_no_traceback(self):
        # Ctrl+C goes to the whole group. At any moment: while the servers start, and while the agent waits.
        for wait in (0.6, 1, 3):
            with self.subTest(wait=wait):
                program = subprocess.Popen([sys.executable, "-m", "lateclick.cli", "run", "hang", "--agent", "careful", "--name",
                                            "zz-signal-test"], cwd=run.ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                           text=True, start_new_session=True)
                self.addCleanup(program.kill)
                time.sleep(wait)
                started = descendants(program.pid)
                os.killpg(program.pid, signal.SIGINT)
                out, err = program.communicate(timeout=15)
                self.assertEqual((program.returncode, out, err), (130, "", ""))
                time.sleep(0.5)
                self.assertEqual([pid for pid in started if alive(pid)], [])

    def test_run_all(self):
        with tempfile.TemporaryDirectory() as out:
            self.check(signal.SIGTERM, ["run_all.py", "--scenarios", "hang", "--runs", "3", "--out", out], 12)

    def test_real_agents(self):
        known = [("freefall", freefall_run, 4), ("deskdive", deskdive_run, 3)]
        agents = [(agent, processes) for agent, module, processes in known if module.installed()]
        if not agents:
            self.skipTest("no desktop agent is installed under agents/")
        for agent, processes in agents:
            with self.subTest(agent=agent):
                self.check(signal.SIGTERM, ["run.py", "hang", "--agent", agent, "--name", "zz-signal-test"], processes)


class SocketPathTest(unittest.TestCase):
    def test_a_home_too_deep_for_the_socket_is_refused_with_a_reason(self):
        with self.assertRaisesRegex(RuntimeError, "socket path is .* bytes"):
            freefall_run.check_socket_path("/tmp/" + "d" * 90)
        freefall_run.check_socket_path("/tmp/short")


if __name__ == "__main__":
    unittest.main()
