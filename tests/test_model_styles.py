"""The model server with each --style: what goes over the wire is what formats.py defines."""
import http.client
import json
import time
import unittest

import run
from lateclick import formats, screen

CLICK = {"x": 180, "y": 200}  # the middle of Save while the screen is in its first period


class StylesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        process, address = run.start_server("lateclick.screen", "--period", "600")
        cls.addClassCleanup(run.stop, process)
        cls.models = {}
        for style in formats.STYLES:
            process, cls.models[style] = run.start_server("lateclick.model", "--screen", address, "--style", style,
                                                          "--token-seconds", "0.001")
            cls.addClassCleanup(run.stop, process)

    def post(self, style, stream):
        port = int(self.models[style].rsplit(":", 1)[1])
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        self.addCleanup(connection.close)
        connection.request("POST", "/v1/chat/completions", json.dumps({"stream": stream}))
        return connection.getresponse().read()

    def choices(self, style):
        lines = [line[6:] for line in self.post(style, True).split(b"\n") if line.startswith(b"data: ")]
        self.assertEqual(lines.pop(), b"[DONE]")
        return [json.loads(line)["choices"][0] for line in lines]

    def call_id(self, style):
        calls = [c for choice in self.choices(style) for c in choice["delta"].get("tool_calls", [])]
        return calls[0]["id"]

    def test_streamed_answers(self):
        for style in formats.STYLES[1:]:
            with self.subTest(style=style):
                got = self.choices(style)
                calls = [c for choice in got for c in choice["delta"].get("tool_calls", [])]
                expected = formats.chunks(style, CLICK, screen.WIDTH, screen.HEIGHT,
                                          calls[0]["id"] if calls else "call_1")
                for choice in got:
                    del choice["index"]
                    if choice["finish_reason"] is None:
                        del choice["finish_reason"]
                self.assertEqual(got, expected)

    def test_answers_that_are_not_streamed(self):
        for style in set(formats.STYLES) - {"plain", "freefall"}:  # Freefall refuses a reply that is not a stream
            with self.subTest(style=style):
                choice = json.loads(self.post(style, False))["choices"][0]
                call_id = choice["message"]["tool_calls"][0]["id"]
                self.assertEqual(choice["message"], formats.message(style, CLICK, screen.WIDTH, screen.HEIGHT, call_id))
                self.assertEqual(choice["finish_reason"], "tool_calls")

    def test_every_call_has_a_new_id(self):
        for style in set(formats.STYLES) - {"freefall"}:  # its answers are text
            with self.subTest(style=style):
                ids = [self.call_id(style), self.call_id(style)]
                run.fetch(self.models[style] + "/fault", json.dumps({"kind": "none"}).encode())
                ids.append(self.call_id(style))
                ids.append(json.loads(self.post(style, False))["choices"][0]["message"]["tool_calls"][0]["id"])
                self.assertEqual(len(set(ids)), 4, ids)


class HoldTest(unittest.TestCase):
    def test_only_the_first_answer_holds_the_key(self):
        process, address = run.start_server("lateclick.screen", "--period", "600")
        self.addCleanup(run.stop, process)
        process, model = run.start_server("lateclick.model", "--screen", address, "--style", "freefall", "--hold", "shift")
        self.addCleanup(run.stop, process)
        answers = [run.fetch(model + "/v1/chat/completions", b"{}")["choices"][0]["message"]["content"] for _ in range(2)]
        self.assertEqual(answers, ["hold shift\n", "click 180 200\n"])


class SlowStyleTest(unittest.TestCase):
    def test_the_count_is_the_same_at_both_places_of_save(self):
        for style in formats.STYLES:
            for x, y, w, h in screen.SLOTS:
                click = {"x": x + w // 2, "y": y + h // 2}
                chunks = len(formats.chunks(style, click, screen.WIDTH, screen.HEIGHT))
                self.assertEqual(chunks - (style == "freefall"), run.chunks_before_click(style), (style, click))

    def test_a_slow_answer_takes_one_period_in_another_style(self):
        speed = 5
        result = run.run("slow", "naive", speed, style="deskdive")
        done = [r["done"] * speed for r in result["requests"] if r["done"] is not None]
        self.assertGreaterEqual(len(done), 2)
        self.assert_one_period(done, speed)

    def assert_one_period(self, done, speed):
        """Never shorter. One of them is right on a slow machine too: it adds to a wait, but not the same to each. A piece more or
        less would be a ninth or more."""
        self.assertGreaterEqual(min(done), run.PERIOD - 0.001 * speed, done)
        self.assertLess(min(done), run.PERIOD * 1.1, done)

    def test_the_newline_that_freefall_waits_for_comes_after_one_period(self):
        speed, done = 5, []
        process, address = run.start_server("lateclick.screen", "--period", "600")
        self.addCleanup(run.stop, process)
        process, model = run.start_server("lateclick.model", "--screen", address, "--style", "freefall", "--fault", "slow",
                                          "--seconds", str(run.PERIOD / run.chunks_before_click("freefall") / speed))
        self.addCleanup(run.stop, process)
        for _ in range(3):
            connection = http.client.HTTPConnection("127.0.0.1", int(model.rsplit(":", 1)[1]), timeout=30)
            self.addCleanup(connection.close)
            started = time.monotonic()
            connection.request("POST", "/v1/chat/completions", json.dumps({"stream": True}))
            response = connection.getresponse()
            while True:
                line = response.readline()
                self.assertTrue(line, "no newline in the answer")
                if b'"content": "\\n"' in line:
                    break
            done.append((time.monotonic() - started) * speed)
        self.assert_one_period(done, speed)


class LookTest(unittest.TestCase):
    def test_asking_for_a_picture_gets_no_fault_and_is_not_counted(self):
        process, address = run.start_server("lateclick.screen", "--period", "600")
        self.addCleanup(run.stop, process)
        process, model = run.start_server("lateclick.model", "--screen", address, "--style", "deskdive",
                                          "--fault", "late", "--seconds", "0.3", "--after", "1")
        self.addCleanup(run.stop, process)
        after_click = json.dumps({"messages": [
            {"role": "assistant", "tool_calls": [{"function": {"name": "click"}}]},
            {"role": "tool", "content": "done"}]}).encode()
        names = [run.fetch(model + "/v1/chat/completions", body)["choices"][0]["message"]["tool_calls"][0]["function"]["name"]
                 for body in (b"{}", after_click, b"{}")]
        self.assertEqual(names, ["click", "inspect", "click"])
        log = run.fetch(model + "/log")
        self.assertEqual([e["fault"] for e in log], ["none", "none", "late"])
        self.assertEqual([e.get("told") for e in log], [None, "done", None])


if __name__ == "__main__":
    unittest.main()
