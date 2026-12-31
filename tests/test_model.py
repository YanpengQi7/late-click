import http.client
import json
import socket
import time
import unittest
import urllib.error
import urllib.request

import run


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

    def send(self, stream=True, timeout=5):
        connection = http.client.HTTPConnection("127.0.0.1", int(self.model.rsplit(":", 1)[1]), timeout=timeout)
        self.addCleanup(connection.close)
        connection.request("POST", "/v1/chat/completions", json.dumps({"stream": stream}))
        return connection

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
        end = time.monotonic() + 3
        while True:
            entry = run.fetch(self.model + "/log")[-1]
            if entry[field] is not None or time.monotonic() > end:
                return entry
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
                with urllib.request.urlopen(self.model + path, data=body, timeout=5) as r:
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
        connection = self.send(timeout=0.5)
        response = connection.getresponse()
        self.assertEqual(response.status, 200)
        self.assertEqual(self.read_until_silent(response), ([], True))
        self.assertIsNone(run.fetch(self.model + "/log")[-1]["client_left"])
        response.close()
        connection.close()
        entry = self.last_entry("client_left")
        self.assertGreaterEqual(entry["client_left"], 0.5)
        self.assertIsNone(entry["done"])

    def test_stall(self):
        self.fault("stall")
        connection = self.send(timeout=0.5)
        response = connection.getresponse()
        lines, silent = self.read_until_silent(response)
        self.assertTrue(silent)
        self.assertGreater(len(lines), 0)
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
        self.fault("late", seconds=30)
        connection = self.send(timeout=0.3)
        with self.assertRaises(socket.timeout):
            connection.getresponse()
        connection.close()
        self.assertLess(self.last_entry("client_left")["client_left"], 5)

    def test_after_and_count(self):
        self.fault("hang", after=1, count=1)
        kinds = []
        for _ in range(3):
            connection = self.send(timeout=0.3)
            response = connection.getresponse()
            self.read_until_silent(response)
            response.close()
            connection.close()
            kinds.append(run.fetch(self.model + "/log")[-1]["fault"])
        self.assertEqual(kinds, ["none", "hang", "none"])

    def test_unknown_fault_is_refused(self):
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.fault("melt")
        self.assertEqual(caught.exception.code, 400)
        caught.exception.close()
