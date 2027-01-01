import http.client
import json
import socket
import time
import unittest
import urllib.error
import urllib.request

import run

SOON = 30  # seconds for what happens at once, on a machine that is busy. Only a test that fails waits this long.


class ModelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.screen_process, cls.screen = run.start_server("lateclick.screen", "--period", "600")
        cls.model_process, cls.model = run.start_server("lateclick.model", "--screen", cls.screen,
                                                        "--token-seconds", "0.01")

    @classmethod
    def tearDownClass(cls):
        run.stop(cls.model_process)
        run.stop(cls.screen_process)

    def fault(self, kind, **settings):
        run.fetch(self.model + "/fault", json.dumps({"kind": kind, **settings}).encode())

    def send(self, stream=True, timeout=SOON):
        self.before = len(run.fetch(self.model + "/log"))
        connection = http.client.HTTPConnection("127.0.0.1", int(self.model.rsplit(":", 1)[1]), timeout=timeout)
        self.addCleanup(connection.close)
        connection.request("POST", "/v1/chat/completions", json.dumps({"stream": stream}))
        return connection

    def begin(self, silence):
        """A streamed request and its answer, once the status line is there. From then on `silence` seconds are a silence."""
        connection = self.send()
        sock = connection.sock  # getresponse() gives it away
        response = connection.getresponse()
        self.assertEqual(response.status, 200)
        sock.settimeout(silence)
        return connection, response

    def read_until_silent(self, response):
        """Returns the data lines, and whether the server went silent instead of closing."""
        lines = []
        try:
            while True:
                line = response.readline()
                if not line:
                    return lines, False
                if line.startswith(b"data: "):
                    lines.append(line[6:].strip())
        except socket.timeout:
            return lines, True

    def last_entry(self, field):
        """The log entry of the last request, once this field has a value."""
        end = time.monotonic() + SOON
        while True:
            log = run.fetch(self.model + "/log")[self.before:]
            if log and log[0][field] is not None:
                return log[0]
            self.assertLess(time.monotonic(), end, log)
            time.sleep(0.02)

    def assert_whole_answer(self, lines):
        self.assertEqual(lines[-1], b"[DONE]")
        deltas = [json.loads(line)["choices"][0]["delta"] for line in lines[:-1]]
        call = [c for d in deltas for c in d.get("tool_calls", [])][0]
        self.assertEqual(call["function"]["name"], "click")
        self.assertEqual(json.loads(call["function"]["arguments"]), {"x": 180, "y": 200})

    def test_a_path_with_a_query(self):
        for path, body in (("/v1/chat/completions?api-version=1", b"{}"), ("/v1/models?x=1", None), ("/health?x", None)):
            with self.subTest(path):
                with urllib.request.urlopen(self.model + path, data=body, timeout=SOON) as r:
                    self.assertEqual(r.status, 200)

    def test_none(self):
        self.fault("none")
        lines, silent = self.read_until_silent(self.send().getresponse())
        self.assertFalse(silent)
        self.assert_whole_answer(lines)
        self.assertIsNotNone(self.last_entry("done")["done"])
        answer = json.load(self.send(stream=False).getresponse())
        call = answer["choices"][0]["message"]["tool_calls"][0]["function"]
        self.assertEqual(json.loads(call["arguments"]), {"x": 180, "y": 200})

    def test_hang(self):
        self.fault("hang")
        connection, response = self.begin(0.5)
        self.assertEqual(self.read_until_silent(response), ([], True))
        self.assertIsNone(run.fetch(self.model + "/log")[-1]["client_left"])
        response.close()
        connection.close()
        entry = self.last_entry("client_left")
        self.assertGreaterEqual(entry["client_left"], 0.5)
        self.assertIsNone(entry["done"])

    def test_stall(self):
        self.fault("stall")
        connection, response = self.begin(SOON)
        lines = []
        while len(lines) < run.chunks_before_click("plain") // 2:
            line = response.readline()
            lines += [line] if line.startswith(b"data: ") else []
        response.fp.raw._sock.settimeout(0.5)
        self.assertEqual(self.read_until_silent(response), ([], True))
        self.assertNotIn(b"tool_calls", b"".join(lines))
        response.close()
        connection.close()
        self.assertIsNotNone(self.last_entry("client_left")["client_left"])

    def test_slow(self):
        self.fault("slow", seconds=0.1)
        start = time.monotonic()
        lines, _ = self.read_until_silent(self.send().getresponse())
        self.assert_whole_answer(lines)
        self.assertGreaterEqual(time.monotonic() - start, 0.1 * (len(lines) - 1))

    def test_late(self):
        self.fault("late", seconds=0.5)
        start = time.monotonic()
        response = self.send().getresponse()
        self.assertGreaterEqual(time.monotonic() - start, 0.5)  # not even the status line before that
        self.assert_whole_answer(self.read_until_silent(response)[0])
        self.assertGreaterEqual(self.last_entry("done")["first_byte"], 0.5)

    def test_late_client_leaves_first(self):
        self.fault("late", seconds=600)
        started = time.monotonic()
        connection = self.send(timeout=0.3)
        with self.assertRaises(socket.timeout):
            connection.getresponse()
        connection.close()
        self.assertLessEqual(self.last_entry("client_left")["client_left"], time.monotonic() - started + 0.001)

    def test_after_and_count(self):
        self.fault("hang", after=1, count=1)
        kinds = []
        for silent in (False, True, False):
            connection, response = self.begin(0.3 if silent else SOON)
            self.assertEqual(self.read_until_silent(response)[1], silent)
            response.close()
            connection.close()
            kinds.append(run.fetch(self.model + "/log")[-1]["fault"])
        self.assertEqual(kinds, ["none", "hang", "none"])

    def test_unknown_fault_is_refused(self):
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.fault("melt")
        self.assertEqual(caught.exception.code, 400)
        caught.exception.close()
