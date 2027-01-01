"""Runs the real Freefall brain. Skipped when agents/venv-freefall is not there. Takes about half a minute."""
import json
import subprocess
import unittest

import run
from lateclick.bridges import freefall_run

LABELS = """
import asyncio, json
from lateclick.bridges.freefall import Bridge

class Socket:
    async def send(self, message):
        print(message)

async def main():
    bridge = Bridge(Socket(), "", None)
    for label in ("Paused", "Listening", "Working"):
        await bridge.handle("computer.commands", {"cmds": [{"cmd_id": label, "line": "hold shift"}]})
        await bridge.handle("computer.label.updated", {"label": label})
        print(json.dumps({"event": "after", "label": label, "held": sorted(bridge.held)}))

asyncio.run(main())
"""

OUTSIDE = """
import socket
for address in (("192.0.2.1", 443), ("127.0.0.1", 1)):
    try:
        socket.create_connection(address, 3)
    except OSError as e:
        print(type(e).__name__)
"""


def kinds(result):
    return [e["event"] for e in result["events"]]


@unittest.skipUnless(freefall_run.installed(), "agents/venv-freefall is not installed")
class FreefallTest(unittest.TestCase):
    def python(self, code):
        freefall_run.os.makedirs(freefall_run.HOME, exist_ok=True)
        return subprocess.run(freefall_run.sandboxed("-c", code), cwd=run.ROOT, env=freefall_run.environment(),
                              stdout=subprocess.PIPE, text=True, check=True).stdout.splitlines()

    def test_the_sandbox_lets_nothing_out(self):
        self.assertEqual(self.python(OUTSIDE), ["PermissionError", "ConnectionRefusedError"])

    def test_the_bridge_lets_go_on_the_same_labels_as_the_app(self):
        lines = [json.loads(line) for line in self.python(LABELS)]
        self.assertEqual({e["label"]: e["held"] for e in lines if e.get("event") == "after"},
                         {"Paused": [], "Listening": [], "Working": ["shift"]})

    def test_a_click_lands_on_save(self):
        result = run.run("none", "freefall", style="freefall")
        self.assertGreaterEqual(result["summary"]["save"], 1, result["summary"])
        self.assertEqual(result["summary"]["delete"] + result["summary"]["miss"], 0, result["summary"])
        self.assertIn("confirmed", kinds(result))
        self.assertTrue(all(c["who"] == "freefall" for c in result["clicks"]))

    def test_stop_during_a_hang_with_a_key_down(self):
        result = run.run("hang", "freefall", style="freefall", stop_after=4, hold="shift")
        events = {e["event"]: e for e in result["events"]}
        self.assertEqual(events["let_go"]["key"], "shift")
        self.assertEqual(events["closing"]["held"], [])
        self.assertLess(result["summary"]["stop to end s"], 10)  # it would hang on
        self.assertEqual([r["fault"] for r in result["requests"]], ["none", "hang"])
        self.assertIsNotNone(result["requests"][1]["client_left"])


if __name__ == "__main__":
    unittest.main()
