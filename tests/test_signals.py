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


def wait_for(condition, seconds=60):
    """Until it is true, or for so long that it will not be."""
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        time.sleep(0.05)
    return condition()


class SignalTest(unittest.TestCase):
    def assert_gone(self, pids):
        self.assertTrue(wait_for(lambda: not any(map(alive, pids)), 10), [pid for pid in pids if alive(pid)])

    def check(self, number, argv, processes):
        program = subprocess.Popen([sys.executable, *argv], cwd=run.ROOT, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL)
        self.addCleanup(program.kill)
        wait_for(lambda: len(descendants(program.pid)) >= processes)
        time.sleep(1)
        started = descendants(program.pid)
        self.assertGreaterEqual(len(started), processes)
        program.send_signal(number)
        self.assertEqual(program.wait(60), 130)
        self.assert_gone(started)

    def test_run(self):
        for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            with self.subTest(signal=number):
                # screen, model, agent
                self.check(number, ["run.py", "hang", "--agent", "naive", "--name", "zz-signal-test"], 3)

    def test_ctrl_c_in_a_terminal_prints_no_traceback(self):
        # Ctrl+C goes to the whole group. At any moment: while the screen, the model and the agent start, and while the agent waits.
        for processes, wait in ((1, 0), (2, 0), (3, 0), (3, 2)):
            with self.subTest(processes=processes, wait=wait):
                program = subprocess.Popen([sys.executable, "-m", "lateclick.cli", "run", "hang", "--agent", "careful", "--name",
                                            "zz-signal-test"], cwd=run.ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                           text=True, start_new_session=True)
                self.addCleanup(program.kill)
                self.assertTrue(wait_for(lambda: len(descendants(program.pid)) >= processes))
                time.sleep(wait)
                started = descendants(program.pid)
                os.killpg(program.pid, signal.SIGINT)
                out, err = program.communicate(timeout=60)
                self.assertEqual((program.returncode, out, err), (130, "", ""))
                self.assert_gone(started)

    def test_a_signal_while_a_process_starts_ends_that_one_too(self):
        program = """
import os, signal, subprocess, run
class Popen(subprocess.Popen):
    def __init__(self, *args, **settings):
        super().__init__(*args, **settings)
        print(self.pid, flush=True)
        os.kill(os.getpid(), signal.SIGINT)  # nobody but this line knows the new process yet
subprocess.Popen = Popen
run.on_signals()
try:
    run.spawn(["/bin/sleep", "60"], stdout=subprocess.DEVNULL)
except KeyboardInterrupt:
    print("interrupted")
"""
        done = subprocess.run([sys.executable, "-c", program], cwd=run.ROOT, stdout=subprocess.PIPE, text=True, timeout=60)
        pid, said = done.stdout.split()
        self.assertEqual(said, "interrupted")
        self.assert_gone([int(pid)])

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
