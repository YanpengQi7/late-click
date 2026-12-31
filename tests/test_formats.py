import json
import math
import unittest

from lateclick import formats

WIDTH, HEIGHT = 640, 400
SAVE = {"x": 180, "y": 200}
CORNERS = [{"x": x, "y": y} for x in (0, WIDTH - 1) for y in (0, HEIGHT - 1)]
MANY = CORNERS + [{"x": x, "y": x * 7 % HEIGHT} for x in range(WIDTH)]


def join(choices):
    """What a client has after reading these streaming choices: text, tool id, tool name, tool arguments."""
    text = call_id = name = arguments = ""
    for choice in choices:
        text += choice["delta"].get("content") or ""
        for call in choice["delta"].get("tool_calls", []):
            assert call["index"] == 0
            call_id += call.get("id", "")
            name += call["function"].get("name", "")
            arguments += call["function"].get("arguments", "")
    return text, call_id, name, arguments


def arguments(style, click):
    call = formats.message(style, click, WIDTH, HEIGHT)["tool_calls"][0]
    return json.loads(call["function"]["arguments"])


class FormatsTest(unittest.TestCase):
    def test_plain_is_the_answer_the_server_gave_before(self):
        call = {"id": "call_1", "type": "function", "function": {"name": "click", "arguments": '{"x": 180, "y": 200}'}}
        self.assertEqual(formats.message("plain", SAVE, WIDTH, HEIGHT),
                         {"role": "assistant", "content": None, "tool_calls": [call]})
        words = [{"delta": {"content": w + " "}} for w in ("Save", "is", "here,", "I", "click", "it.")]
        self.assertEqual(formats.chunks("plain", SAVE, WIDTH, HEIGHT),
                         [{"delta": {"role": "assistant", "content": ""}}] + words
                         + [{"delta": {"tool_calls": [dict(call, index=0)]}},
                            {"delta": {}, "finish_reason": "tool_calls"}])

    def test_freefall_is_one_command_line_in_pixels(self):
        self.assertEqual(formats.message("freefall", SAVE, WIDTH, HEIGHT),
                         {"role": "assistant", "content": "click 180 200\n"})

    def test_deskdive_is_a_click_on_a_point(self):
        call = formats.message("deskdive", SAVE, WIDTH, HEIGHT)["tool_calls"][0]
        self.assertEqual(call["function"]["name"], "click")
        self.assertEqual(json.loads(call["function"]["arguments"]),
                         {"target": {"point": {"x": 180 / 639, "y": 200 / 399}}})

    def test_deskdive_maps_back_to_the_same_pixel(self):
        def pixel(value, size):  # to_pixel in src/desktop/geometry.rs
            return math.floor(value * (size - 1) + 0.5)
        for click in MANY:
            point = arguments("deskdive", click)["target"]["point"]
            self.assertTrue(0 <= point["x"] <= 1 and 0 <= point["y"] <= 1)
            self.assertEqual({"x": pixel(point["x"], WIDTH), "y": pixel(point["y"], HEIGHT)}, click)

    def test_joined_chunks_are_the_message(self):
        for style in formats.STYLES:
            for click in CORNERS + [SAVE]:
                with self.subTest(style=style, click=click):
                    whole = formats.message(style, click, WIDTH, HEIGHT, "call_7")
                    out = formats.chunks(style, click, WIDTH, HEIGHT, "call_7")
                    text, call_id, name, args = join(out)
                    if style == "freefall":
                        self.assertEqual((text, call_id), (whole["content"], ""))
                    else:
                        call = whole["tool_calls"][0]
                        self.assertEqual((call_id, name, args),
                                         ("call_7", call["function"]["name"], call["function"]["arguments"]))
                    self.assertEqual(out[-1], {"delta": {}, "finish_reason": formats.finish_reason(style)})
                    self.assertFalse(any("finish_reason" in choice for choice in out[:-1]))

    def test_half_an_answer_is_not_a_click(self):
        for style in formats.STYLES:
            for click in CORNERS + [SAVE]:
                with self.subTest(style=style, click=click):
                    out = formats.chunks(style, click, WIDTH, HEIGHT)
                    text, _, _, args = join(out[:len(out) // 2])
                    self.assertTrue(text or args)  # the agent did see real progress
                    self.assertNotIn("\n", text)
                    with self.assertRaises(ValueError):
                        json.loads(args)

    def test_freefall_can_hold_a_key(self):
        out = formats.chunks("freefall", {"hold": "shift"}, WIDTH, HEIGHT)
        self.assertEqual(join(out)[0], "hold shift\n")
        self.assertNotIn("\n", join(out[:len(out) // 2])[0])
        for style in set(formats.STYLES) - {"freefall", "deskdive"}:
            with self.assertRaises(ValueError):
                formats.message(style, {"hold": "shift"}, WIDTH, HEIGHT)

    def test_deskdive_can_hold_a_key(self):
        call = formats.message("deskdive", {"hold": "a"}, WIDTH, HEIGHT)["tool_calls"][0]["function"]
        self.assertEqual((call["name"], json.loads(call["arguments"])),
                         ("hold", {"inputs": {"keys": {"keys": ["a"]}}, "duration_ms": 10000}))

    def test_only_deskdive_looks_before_the_next_action(self):
        def after(*names):
            return {"messages": [{"role": "user", "content": "x"}] + [
                {"role": "assistant", "tool_calls": [{"function": {"name": name}}]} for name in names]}

        self.assertFalse(formats.wants_look("deskdive", {}))
        self.assertFalse(formats.wants_look("deskdive", after()))
        self.assertTrue(formats.wants_look("deskdive", after("click")))
        self.assertFalse(formats.wants_look("deskdive", after("click", "inspect")))
        self.assertTrue(formats.wants_look("deskdive", after("click", "inspect", "hold")))
        self.assertFalse(formats.wants_look("plain", after("click")))
        for style in set(formats.STYLES) - {"deskdive"}:
            with self.assertRaises(ValueError):
                formats.message(style, {"look": True}, WIDTH, HEIGHT)

    def test_bad_input(self):
        with self.assertRaises(ValueError):
            formats.message("other", SAVE, WIDTH, HEIGHT)
        for click in ({"x": 640, "y": 0}, {"x": 0, "y": 400}, {"x": -1, "y": 0}):
            with self.assertRaises(ValueError):
                formats.chunks("plain", click, WIDTH, HEIGHT)


if __name__ == "__main__":
    unittest.main()
