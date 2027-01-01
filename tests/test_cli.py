"""The late-click command, run from the checkout. The installed package is checked by CI."""
import contextlib
import io
import os
import re
import signal
import socket
import subprocess
import sys
import unittest
from unittest import mock

import run
from lateclick import cli


def late_click(*argv):
    return subprocess.run([sys.executable, "-m", "lateclick.cli", *argv], cwd=run.ROOT, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, timeout=60)


def hear_ctrl_c():
    """For a new process: also when the tests run in the background of a script, where a shell lets everything ignore SIGINT."""
    signal.signal(signal.SIGINT, signal.SIG_DFL)


class CliTest(unittest.TestCase):
    def test_every_command_has_its_own_help(self):
        for command in [*cli.MODULES, *cli.SCRIPTS]:
            with self.subTest(command=command):
                done = late_click(command, "--help")
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertIn("usage: late-click " + command, done.stdout)

    def test_the_proxy_as_a_module_names_the_command_that_was_typed(self):
        for more, usage in ([], "usage: python3 -m lateclick.proxy ["), (["report"], "usage: python3 -m lateclick.proxy report"):
            done = subprocess.run([sys.executable, "-m", "lateclick.proxy", *more, "--help"], cwd=run.ROOT,
                                  stdout=subprocess.PIPE, text=True, timeout=60)
            self.assertIn(usage, done.stdout)
        self.assertIn("usage: late-click proxy report", late_click("proxy", "report", "--help").stdout)

    def test_help_and_an_unknown_command(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main(["--help"]), 0)
        self.assertIn("proxy", out.getvalue())
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(cli.main(["nonsense"]), 2)
        self.assertIn("no command", err.getvalue())

    def test_a_port_in_use_is_one_line_and_exit_code_1(self):
        with socket.socket() as taken:
            taken.bind(("127.0.0.1", 0))
            taken.listen()
            port = str(taken.getsockname()[1])
            for argv in (["web", "--port", port], ["screen", "--port", port],
                         ["model", "--port", port, "--screen", "http://127.0.0.1:1"], ["toolmodel", "--port", port],
                         ["proxy", "--listen", "127.0.0.1:" + port, "--upstream", "http://127.0.0.1:1"]):
                with self.subTest(argv[0]):
                    done = late_click(*argv)
                    self.assertEqual((done.returncode, done.stdout), (1, ""), done.stderr)
                    self.assertRegex(done.stderr, r"^late-click[ a-z]*: cannot listen on 127\.0\.0\.1:%s: .*in use\n$" % port)

    def test_ctrl_c_ends_a_server_without_a_traceback(self):
        for module in ("web", "screen", "toolmodel"):
            with self.subTest(module):
                server = subprocess.Popen([sys.executable, "-m", "lateclick." + module], cwd=run.ROOT, text=True,
                                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, preexec_fn=hear_ctrl_c)
                self.addCleanup(run.stop, server)
                self.assertTrue(server.stdout.readline().strip().isdigit())
                server.send_signal(signal.SIGINT)
                self.assertEqual((server.wait(60), server.stderr.read()), (130, ""))

    def test_ctrl_c_in_the_moment_the_port_is_printed(self):
        """Another process can read the port and send the signal before the server has gone on."""
        program = """
import os, runpy, signal, sys
class Out:
    def write(self, text):
        return sys.__stdout__.write(text)
    def flush(self):
        sys.__stdout__.flush()
        sys.stdout = sys.__stdout__
        os.kill(os.getpid(), signal.SIGINT)
sys.stdout = Out()
sys.argv = ["x"]
runpy.run_module("lateclick.screen", run_name="__main__")
"""
        done = subprocess.run([sys.executable, "-c", program], cwd=run.ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              text=True, timeout=60, preexec_fn=hear_ctrl_c)
        self.assertEqual((done.returncode, done.stderr), (130, ""))
        self.assertTrue(done.stdout.strip().isdigit())

    def test_an_installed_package_says_why_a_real_agent_cannot_run(self):
        for bridge in run.REAL.values():  # adapt() changes all of them, and the other tests need them as they were
            patcher = mock.patch.object(bridge, "installed", bridge.installed)
            patcher.start()
            self.addCleanup(patcher.stop)
        with mock.patch.object(run, "ROOT"), mock.patch.object(run, "spawn"):
            cli.adapt(run)
            self.assertEqual(run.ROOT, os.getcwd())
            with self.assertRaises(SystemExit) as stop:
                run.REAL["freefall"].installed()
        self.assertIn("agents/", str(stop.exception.code))

    def test_the_two_versions_are_the_same(self):
        with open(os.path.join(run.ROOT, "pyproject.toml")) as f:
            self.assertEqual(re.search(r'(?m)^version = "(.*)"', f.read()).group(1), cli.VERSION)


if __name__ == "__main__":
    unittest.main()
