"""The fake model server without a screen: the shape of each format, and that the proxy knows the end of each stream."""
import http.client
import json
import socket
import unittest
from unittest import mock

from lateclick import proxy, toolmodel

GEMINI = "/v1beta/models/some-model:"
TOOLS = {"openai-chat": [{"type": "function", "function": {"name": toolmodel.TOOL}}],
         "openai-responses": [{"type": "function", "name": toolmodel.TOOL}],
         "anthropic": [{"name": toolmodel.TOOL, "input_schema": {}}],
         "gemini": [{"functionDeclarations": [{"name": toolmodel.TOOL}]}]}


def ask(kind, stream=False, result=False, **more):
    """(path, body) of a request. result: it holds the result of a tool call."""
    body = {"model": "some-model", "tools": TOOLS[kind], "stream": stream}
    if kind == "openai-chat":
        path, body["messages"] = "/v1/chat/completions", [{"role": "user", "content": "x"}]
        if result:
            body["messages"] += [{"role": "assistant", "tool_calls": []}, {"role": "tool", "tool_call_id": "call_1", "content": "ok"}]
    elif kind == "openai-responses":
        path, body["input"] = "/v1/responses", "x"
        if result:
            body["input"] = [{"type": "function_call_output", "call_id": "call_1", "output": "ok"}]
    elif kind == "anthropic":
        path, body["messages"] = "/v1/messages?beta=true", [{"role": "user", "content": "x"}]
        if result:
            body["messages"] += [{"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_1", "content": "ok"}]}]
    else:
        path = GEMINI + ("streamGenerateContent?alt=sse" if stream else "generateContent")
        del body["model"], body["stream"]
        body["contents"] = [{"role": "user", "parts": [{"text": "x"}]}]
        if result:
            body["contents"] += [{"role": "user", "parts": [{"functionResponse": {"name": toolmodel.TOOL, "response": {}}}]}]
    return path, dict(body, **more)


class Case(unittest.TestCase):
    def setUp(self):
        self.model = toolmodel.ToolModel(event_seconds=0).start()
        self.addCleanup(self.model.stop)
        self.port = self.model.server_address[1]

    def post(self, path, body, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        self.addCleanup(c.close)
        c.request("POST", path, body if isinstance(body, bytes) else json.dumps(body), headers or {})
        r = c.getresponse()
        return r.status, r.headers, r.read()

    def whole(self, *args, **more):
        status, headers, data = self.post(*ask(*args, **more))
        self.assertEqual((status, headers["Content-Type"]), (200, "application/json"))
        return json.loads(data)

    def events(self, kind, **more):
        """[(event name or None, data)] of a stream."""
        status, headers, data = self.post(*ask(kind, stream=True, **more))
        self.assertEqual((status, headers["Content-Type"]), (200, "text/event-stream"))
        end = b"\r\n\r\n" if kind == "gemini" else b"\n\n"
        self.assertTrue(data.endswith(end))
        out = []
        for event in data.split(end)[:-1]:
            fields = dict(line.split(": ", 1) for line in event.decode().splitlines())
            out.append((fields.get("event"), fields["data"] if fields["data"] == "[DONE]" else json.loads(fields["data"])))
        return out


class ChatTest(Case):
    def test_whole(self):
        choice = self.whole("openai-chat")["choices"][0]
        call = choice["message"]["tool_calls"][0]
        self.assertEqual((choice["finish_reason"], call["type"], call["function"]["name"]), ("tool_calls", "function", "append_line"))
        self.assertEqual(json.loads(call["function"]["arguments"]), {"text": "answer-1"})
        last = self.whole("openai-chat", result=True)
        self.assertEqual((last["choices"][0]["finish_reason"], last["choices"][0]["message"]["content"]), ("stop", toolmodel.FINAL))
        self.assertNotIn("tool_calls", last["choices"][0]["message"])
        self.assertEqual(last["usage"]["total_tokens"], 2)

    def test_stream(self):
        events = [data for _, data in self.events("openai-chat")]
        self.assertEqual(events.pop(), "[DONE]")
        choices = [e["choices"][0] for e in events]
        pieces = [c["delta"]["tool_calls"][0] for c in choices if "tool_calls" in c["delta"]]
        self.assertEqual((pieces[0]["id"], pieces[0]["function"]["name"], pieces[0]["index"]), ("call_1", "append_line", 0))
        self.assertEqual("".join(p["function"]["arguments"] for p in pieces), '{"text": "answer-1"}')
        self.assertEqual([c["finish_reason"] for c in choices], [None] * (len(choices) - 1) + ["tool_calls"])
        self.assertNotIn("usage", events[-1])
        text = [e["choices"][0]["delta"].get("content") or "" for _, e in self.events("openai-chat", result=True)[:-1]]
        self.assertEqual("".join(text), toolmodel.FINAL)

    def test_the_usage_comes_only_when_asked_for(self):
        events = [data for _, data in self.events("openai-chat", stream_options={"include_usage": True})]
        self.assertEqual((events[-2]["choices"], events[-2]["usage"]["total_tokens"]), ([], 2))
        self.assertEqual({e["usage"] for e in events[:-2]}, {None})


class ResponsesTest(Case):
    def test_whole(self):
        item, = self.whole("openai-responses")["output"]
        self.assertEqual((item["type"], item["call_id"], item["name"]), ("function_call", "call_1", "append_line"))
        self.assertEqual(json.loads(item["arguments"]), {"text": "answer-1"})
        item, = self.whole("openai-responses", result=True)["output"]
        self.assertEqual((item["type"], item["content"][0]["text"]), ("message", toolmodel.FINAL))

    def test_stream(self):
        events = self.events("openai-responses")
        self.assertTrue(all(name == data["type"] for name, data in events))
        names = list(dict.fromkeys(name for name, _ in events))
        self.assertEqual(names, ["response.created", "response.in_progress", "response.output_item.added",
                                 "response.function_call_arguments.delta", "response.function_call_arguments.done",
                                 "response.output_item.done", "response.completed"])
        found = {name: data for name, data in events}
        self.assertEqual(found["response.output_item.added"]["item"]["arguments"], "")
        arguments = "".join(d["delta"] for name, d in events if name.endswith("arguments.delta"))
        self.assertEqual(arguments, found["response.function_call_arguments.done"]["arguments"])
        self.assertEqual([found["response.output_item.done"]["item"]], found["response.completed"]["response"]["output"])
        self.assertEqual([d["sequence_number"] for _, d in events], list(range(len(events))))


class AnthropicTest(Case):
    def test_whole(self):
        message = self.whole("anthropic")
        self.assertEqual((message["stop_reason"], message["content"]), ("tool_use", [
            {"type": "tool_use", "id": "toolu_1", "name": "append_line", "input": {"text": "answer-1"}}]))
        message = self.whole("anthropic", result=True)
        self.assertEqual((message["stop_reason"], message["content"][0]["text"]), ("end_turn", toolmodel.FINAL))

    def test_stream(self):
        events = self.events("anthropic")
        self.assertTrue(all(name == data["type"] for name, data in events))
        self.assertEqual(list(dict.fromkeys(name for name, _ in events)), [
            "message_start", "content_block_start", "content_block_delta", "content_block_stop", "message_delta", "message_stop"])
        self.assertEqual((events[0][1]["message"]["content"], events[1][1]["content_block"]["input"]), ([], {}))
        deltas = [data["delta"] for name, data in events if name == "content_block_delta"]
        self.assertEqual({d["type"] for d in deltas}, {"input_json_delta"})
        self.assertEqual(json.loads("".join(d["partial_json"] for d in deltas)), {"text": "answer-1"})
        self.assertEqual(events[-2][1]["delta"]["stop_reason"], "tool_use")

    def test_a_thread_that_goes_on_has_no_tools(self):
        path, body = ask("anthropic", result=True, thread={"type": "continue", "previous_message_id": "msg_1"})
        del body["tools"]
        self.assertEqual(json.loads(self.post(path, body)[2])["stop_reason"], "end_turn")
        entry, = self.model.entries()
        self.assertEqual((entry["thread"], entry["tool_offered"]), ("continue", None))


class GeminiTest(Case):
    def test_whole(self):
        answer = self.whole("gemini")
        candidate, = answer["candidates"]
        self.assertEqual(candidate["content"]["parts"], [{"functionCall": {"name": "append_line", "args": {"text": "answer-1"}}}])
        self.assertEqual((candidate["finishReason"], answer["modelVersion"]), ("STOP", "some-model"))
        candidate, = self.whole("gemini", result=True)["candidates"]
        self.assertEqual(candidate["content"]["parts"], [{"text": toolmodel.FINAL}])

    def test_stream(self):
        candidates = [data["candidates"][0] for _, data in self.events("gemini")]
        self.assertEqual([c.get("finishReason") for c in candidates], [None, None, "STOP"])
        self.assertEqual([list(c["content"]["parts"][0]) for c in candidates], [["text"], ["functionCall"], ["text"]])

    def test_paths(self):
        for path, kind in ((GEMINI + "generateContent", "gemini"), ("/v1/models/m:streamGenerateContent", "gemini"),
                           (GEMINI + "countTokens", None), ("/v1beta/models/a/b:generateContent", None), ("/v1/models", None),
                           ("/v1/messages/count_tokens", None), ("/v1/messages", "anthropic")):
            self.assertEqual(toolmodel.format_of(path), kind, path)
        self.assertEqual(self.post(GEMINI + "streamGenerateContent", {})[0], 400)


class ServerTest(Case):
    def test_the_log(self):
        for kind in toolmodel.FORMATS:
            for stream in (False, True):
                self.post(*ask(kind, stream))
                self.post(*ask(kind, stream, result=True))
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        self.addCleanup(c.close)
        c.request("GET", "/log")
        log = json.loads(c.getresponse().read())
        self.assertEqual([e["number"] for e in log], list(range(1, 17)))
        self.assertEqual([e["format"] for e in log], [kind for kind in toolmodel.FORMATS for _ in range(4)])
        self.assertEqual([e["stream"] for e in log], [False, False, True, True] * 4)
        self.assertEqual([e["tool_result"] for e in log], [False, True] * 8)
        self.assertEqual([e["answer"] for e in log[:3]], ["answer-1", "text", "answer-3"])
        self.assertTrue(all(e["tool_offered"] for e in log))
        self.assertEqual(log[8]["path"], "/v1/messages")  # without the query, which can hold a key
        self.assertEqual(len({e["body_sha256"] for e in log if e["format"] == "openai-chat"}), 4)

    def test_what_it_refuses(self):
        for path, body, status in (("/v1/other", {}, 404), ("/v1/messages", b"[]", 400), ("/v1/messages", b"{", 400)):
            self.assertEqual(self.post(path, body)[0], status)
        self.assertEqual(self.model.entries(), [])

    def test_an_unusual_body_is_no_crash(self):
        for body in ({}, {"messages": "x", "tools": None}, {"messages": [1, {"content": "x"}], "tools": [1]}):
            for path in toolmodel.PATHS:
                self.assertEqual(self.post(path, body)[0], 200)

    def test_it_starts_without_looking_up_a_name(self):
        with mock.patch.object(socket, "getfqdn", side_effect=AssertionError):
            toolmodel.ToolModel().server_close()


class BehindTheProxyTest(Case):
    def proxy(self, **settings):
        p = proxy.Proxy(self.model.url, **settings).start()
        self.addCleanup(p.stop)
        self.port = p.port
        return p

    def test_the_proxy_knows_the_end_of_each_stream(self):
        p = self.proxy()
        for kind, last in (("openai-chat", "[DONE]"), ("openai-responses", "response.completed"), ("anthropic", "message_stop"),
                           ("gemini", "finishReason")):
            for result in (False, True):
                self.events(kind, result=result)
                self.assertEqual(p.entries()[-1]["last_event"], last)

    def test_the_answer_has_the_number_that_the_proxy_gave(self):
        for tell, number in ((True, 2), (False, 1)):
            with self.subTest(tell_number=tell):
                self.model.log.clear()
                self.port = self.model.server_address[1]
                self.proxy(tell_number=tell, fault={"kind": "status", "count": 1})
                self.assertEqual(self.post(*ask("anthropic"))[0], 503)
                self.assertEqual(self.whole("anthropic")["content"][0]["input"], {"text": "answer-%d" % number})


if __name__ == "__main__":
    unittest.main()
