"""The answers in the form of the OpenAI Responses API: formats.py, and the model server with each fault."""
import http.client
import json
import socket
import time
import unittest

import run
from lateclick import formats, screen

SOON = 30  # seconds for what happens at once, on a machine that is busy. Only a test that fails waits this long.
STYLE = "agents-sdk"
CLICK = {"x": 570, "y": 20}
SIZE = (screen.WIDTH, screen.HEIGHT)


def after_clicks(count, picture="data:image/png;base64,AAAA"):
    """A request body in which the agent sends back the pictures of this many clicks."""
    given = [{"role": "user", "content": "x"}]
    for i in range(count):
        given += [{"type": "computer_call", "call_id": "c%d" % i, "actions": []},
                  {"type": "computer_call_output", "call_id": "c%d" % i,
                   "output": {"type": "computer_screenshot", "image_url": picture}}]
    return {"input": given, "tools": [{"type": "computer"}]}


class FormatTest(unittest.TestCase):
    def test_a_click(self):
        item = formats.response(STYLE, CLICK, *SIZE, "call_7")["output"][0]
        self.assertEqual((item["type"], item["call_id"], item["pending_safety_checks"]), ("computer_call", "call_7", []))
        self.assertEqual(item["actions"], [{"type": "click", "button": "left", "x": 570, "y": 20}])

    def test_done_is_a_message(self):
        item = formats.response(STYLE, {"done": True}, *SIZE)["output"][0]
        self.assertEqual((item["type"], item["content"][0]["text"]), ("message", formats.DONE))

    def test_the_events_end_with_the_whole_answer(self):
        for click in (CLICK, {"done": True}):
            whole = formats.response(STYLE, click, *SIZE)
            events = formats.response_events(whole)
            self.assertEqual([e["sequence_number"] for e in events], list(range(len(events))))
            self.assertEqual((events[0]["type"], events[-1]["type"]), ("response.created", "response.completed"))
            self.assertEqual(events[-1]["response"], whole)
        self.assertEqual("".join(e["delta"] for e in events if e["type"] == "response.output_text.delta"), formats.DONE)

    def test_half_an_answer_is_not_a_click(self):
        events = formats.chunks(STYLE, CLICK, *SIZE)
        half = events[:len(events) // 2]
        self.assertTrue(half)
        self.assertFalse(any("item" in e or e["response"]["output"] for e in half))

    def test_it_is_no_chat_completion(self):
        with self.assertRaises(ValueError):
            formats.message(STYLE, CLICK, *SIZE)
        with self.assertRaises(ValueError):
            formats.response(STYLE, {"x": 640, "y": 0}, *SIZE)
        with self.assertRaises(ValueError):
            formats.response(STYLE, {"hold": "a"}, *SIZE)

    def test_clicks_are_counted_from_the_request(self):
        self.assertEqual([formats.clicks_done(b) for b in ({}, {"input": "text"}, after_clicks(0), after_clicks(3))], [0, 0, 0, 3])


class ServerTest(unittest.TestCase):
    def start(self, *args):
        process, address = run.start_server("lateclick.screen", "--period", "600", "--layout", "list")
        self.addCleanup(run.stop, process)
        process, self.model = run.start_server("lateclick.model", "--screen", address, "--style", STYLE,
                                               "--token-seconds", "0.001", *args)
        self.addCleanup(run.stop, process)

    def send(self, body, timeout=SOON, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", int(self.model.rsplit(":", 1)[1]), timeout=timeout)
        self.addCleanup(connection.close)
        connection.request("POST", "/v1/responses", json.dumps(body), headers or {})
        return connection

    def ask(self, body, **more):
        return json.loads(self.send(body, **more).getresponse().read())

    def test_not_streamed(self):
        self.start()
        answer = self.ask(after_clicks(0), headers={"x-stainless-retry-count": "1", "x-stainless-read-timeout": "600"})
        self.assertEqual(answer["output"][0]["actions"][0], dict(CLICK, type="click", button="left"))
        entry = run.fetch(self.model + "/log")[0]
        self.assertEqual((entry["retry"], entry["read_timeout"], entry["stream"], entry["tools"]), ("1", "600", False, ["computer"]))

    def test_streamed(self):
        self.start()
        text = self.send(dict(after_clicks(0), stream=True)).getresponse().read().decode()
        events = [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]
        names = [line[7:] for line in text.splitlines() if line.startswith("event: ")]
        self.assertEqual(names, [e["type"] for e in events])
        self.assertEqual(events[-1]["response"]["output"][0]["actions"][0]["x"], 570)

    def test_done_after_the_clicks(self):
        self.start("--done-after", "2")
        self.assertEqual([self.ask(after_clicks(n))["output"][0]["type"] for n in (0, 1, 2)],
                         ["computer_call", "computer_call", "message"])

    def test_every_answer_has_a_new_id(self):
        self.start()
        self.assertEqual(len({self.ask({})["output"][0]["call_id"] for _ in range(3)}), 3)

    def test_the_other_address_is_not_there(self):
        self.start()
        connection = self.send({})
        connection.getresponse().read()
        connection.request("POST", "/v1/chat/completions", "{}")
        self.assertEqual(connection.getresponse().status, 404)

    def test_hang_sends_nothing(self):
        self.start("--fault", "hang")
        with self.assertRaises(socket.timeout):
            self.send({}, timeout=0.5).getresponse()

    def test_mute_sends_no_status_line_and_hang_does_when_streamed(self):
        self.start("--fault", "hang")
        self.assertEqual(self.send({"stream": True}).getresponse().status, 200)
        self.start("--fault", "mute")
        for stream in (True, False):
            with self.assertRaises(socket.timeout):
                self.send({"stream": stream}, timeout=0.5).getresponse()

    def test_stall_sends_half_of_the_body(self):
        self.start("--fault", "stall")
        response = self.send({}).getresponse()
        size, got = int(response.headers["Content-Length"]), b""
        while len(got) < size // 2:
            got += response.read1(1000)
        self.assertEqual(len(got), size // 2)
        response.fp.raw._sock.settimeout(0.5)
        with self.assertRaises(socket.timeout):
            response.read1(1000)

    def test_late_and_slow_answer_after_the_delay(self):
        for fault, seconds in (("late", 0.5), ("slow", 0.5 / len(formats.chunks(STYLE, CLICK, *SIZE)))):
            self.start("--fault", fault, "--seconds", str(seconds))
            started = time.monotonic()
            self.assertEqual(self.ask({})["output"][0]["type"], "computer_call")
            self.assertGreaterEqual(time.monotonic() - started, 0.499)

    def test_the_log_shows_when_the_client_left(self):
        self.start("--fault", "late", "--seconds", "600")
        connection = self.send({}, timeout=0.3)
        with self.assertRaises(socket.timeout):
            connection.getresponse()
        connection.close()
        end, log = time.monotonic() + SOON, []
        while not (log and log[0]["client_left"]):
            self.assertLess(time.monotonic(), end, log)
            time.sleep(0.02)
            log = run.fetch(self.model + "/log")
        self.assertIsNone(log[0]["done"])

    def test_a_request_that_is_sent_again_has_an_old_picture(self):
        self.start()
        for body in (after_clicks(0), after_clicks(1), after_clicks(1), after_clicks(2)):
            self.ask(body)
            time.sleep(0.2)
        pictures = [e["picture"] for e in run.fetch(self.model + "/log")]
        self.assertIsNone(pictures[0])
        self.assertEqual((pictures[1], pictures[3]), ({"age": 0, "changed": False},) * 2)  # another click, so another picture
        self.assertGreaterEqual(pictures[2]["age"], 0.2)
