#!/usr/bin/env python3
"""A fake model server for programs with one tool and no screen. It asks for one call of the tool, then it says that it is done.

    python3 -m lateclick.toolmodel        prints its port

A request without a tool result gets the call append_line(text="answer-N"), where N is the number of the request. So the file that the
tool writes shows which request's answer was carried out. A request with a tool result gets a short text, which ends the run.

It speaks four formats, streamed or not. The path and the body of a request say which one:

  openai-chat       POST /v1/chat/completions
  openai-responses  POST /v1/responses
  anthropic         POST /v1/messages
  gemini            POST /v1beta/models/NAME:generateContent and NAME:streamGenerateContent?alt=sse, also with /v1/

  GET /log          one entry per request: the time, the path, the format, streamed or not, a hash of the body, whether it held a tool
                    result, and what was answered. No header and no body is kept

It has no faults of its own: put the proxy (proxy.py) in front of it, or use toolrun.py, which does that. Behind that proxy N is the
number that the proxy gave to the request. The answers do not depend on what the request says, so this tests the client, not a model.
"""
import argparse
import hashlib
import json
import re
import socketserver
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import formats, serving
from .proxy import NUMBER_HEADER

TOOL = "append_line"
FINAL = "Done, the line is written."
FIRST_WORDS = "I write one line."  # Gemini only: a real stream seldom begins with the call
EVENT_SECONDS = 0.01
PATHS = {"/v1/chat/completions": "openai-chat", "/v1/responses": "openai-responses", "/v1/messages": "anthropic"}
GEMINI = re.compile(r"/v1(?:alpha|beta)?/models/([^/:]+):(generateContent|streamGenerateContent)")
FORMATS = (*PATHS.values(), "gemini")


def format_of(path):
    """The format that a path without its query stands for, or None."""
    return "gemini" if GEMINI.fullmatch(path) else PATHS.get(path)


# reading a request

def parts_of(body, *keys):
    """Every object in the lists of a request, like body["messages"][i]["content"][j] for the keys messages and content."""
    found = [body]
    for key in keys:
        lists = [item.get(key) for item in found]
        found = [item for some in lists if isinstance(some, list) for item in some if isinstance(item, dict)]
    return found


def has_tool_result(kind, body):
    if kind == "openai-chat":
        return any(m.get("role") == "tool" for m in parts_of(body, "messages"))
    if kind == "openai-responses":
        return any(i.get("type") == "function_call_output" for i in parts_of(body, "input"))
    if kind == "anthropic":
        return any(b.get("type") == "tool_result" for b in parts_of(body, "messages", "content"))
    return any("functionResponse" in p or "function_response" in p for p in parts_of(body, "contents", "parts"))


def thread_of(body):
    """Anthropic's message threads: "create" asks the server to keep the conversation, "continue" sends only what is new. The answer has
    the same form. We keep nothing and believe every "continue"."""
    thread = body.get("thread")
    return thread.get("type") if isinstance(thread, dict) else None


def offers_tool(kind, body):
    """Whether the request offers the tool that we ask for. If not, a run that goes wrong has its reason here. None: it cannot say,
    because the server is to keep the tools."""
    if thread_of(body) == "continue":
        return None
    if kind == "openai-chat":
        names = [(t.get("function") or {}).get("name") for t in parts_of(body, "tools")]
    elif kind == "gemini":
        names = [d.get("name") for key in ("functionDeclarations", "function_declarations") for d in parts_of(body, "tools", key)]
    else:
        names = [t.get("name") for t in parts_of(body, "tools")]
    return TOOL in names


# the answers. `call` is the arguments of the tool call, or None for the final text

def chat(call, number, model):
    message = {"role": "assistant", "content": None if call else FINAL, "refusal": None}
    if call:
        message["tool_calls"] = [{"id": "call_%d" % number, "type": "function",
                                  "function": {"name": TOOL, "arguments": json.dumps(call)}}]
    return {"id": "chatcmpl-%d" % number, "object": "chat.completion", "created": int(time.time()), "model": model,
            "choices": [{"index": 0, "message": message, "logprobs": None, "finish_reason": "tool_calls" if call else "stop"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}


def chat_events(whole, usage):
    """usage: the client asked for the chunk with the usage (stream_options.include_usage). It has no choices, as from the real API."""
    message, reason = whole["choices"][0]["message"], whole["choices"][0]["finish_reason"]
    deltas = [{"role": "assistant", "content": None if reason == "tool_calls" else ""}]
    if reason == "tool_calls":
        call = message["tool_calls"][0]
        deltas += [{"tool_calls": [dict(call, index=0, function=dict(call["function"], arguments=""))]}]
        deltas += [{"tool_calls": [{"index": 0, "function": {"arguments": piece}}]}
                   for piece in formats.pieces(call["function"]["arguments"], 4)]
    else:
        deltas += [{"content": piece} for piece in formats.pieces(message["content"], 4)]
    base = {k: whole[k] for k in ("id", "created", "model")}
    base["object"] = "chat.completion.chunk"
    choices = [[{"index": 0, "delta": delta, "logprobs": None, "finish_reason": None}] for delta in deltas]
    choices += [[{"index": 0, "delta": {}, "logprobs": None, "finish_reason": reason}]]
    events = [dict(base, choices=c, **({"usage": None} if usage else {})) for c in choices]
    return events + ([dict(base, choices=[], usage=whole["usage"])] if usage else [])


def response(call, number, model):
    if call:
        item = {"id": "fc_%d" % number, "type": "function_call", "call_id": "call_%d" % number, "name": TOOL,
                "arguments": json.dumps(call), "status": "completed"}
    else:
        item = {"id": "msg_%d" % number, "type": "message", "role": "assistant", "status": "completed",
                "content": [{"type": "output_text", "text": FINAL, "annotations": [], "logprobs": []}]}
    return formats.response_with(item, str(number), model)


def anthropic(call, number, model):
    block = {"type": "tool_use", "id": "toolu_%d" % number, "name": TOOL, "input": call} if call else {"type": "text", "text": FINAL}
    return {"id": "msg_%d" % number, "type": "message", "role": "assistant", "model": model, "content": [block],
            "stop_reason": "tool_use" if call else "end_turn", "stop_sequence": None,
            "usage": {"input_tokens": 1, "output_tokens": 1}}


def anthropic_events(whole):
    block, start = whole["content"][0], dict(whole, content=[], stop_reason=None)
    if block["type"] == "tool_use":
        empty = dict(block, input={})
        deltas = [{"type": "input_json_delta", "partial_json": piece} for piece in formats.pieces(json.dumps(block["input"]), 4)]
    else:
        empty = dict(block, text="")
        deltas = [{"type": "text_delta", "text": piece} for piece in formats.pieces(block["text"], 4)]
    return ([{"type": "message_start", "message": start}, {"type": "content_block_start", "index": 0, "content_block": empty}]
            + [{"type": "content_block_delta", "index": 0, "delta": delta} for delta in deltas]
            + [{"type": "content_block_stop", "index": 0},
               {"type": "message_delta", "delta": {"stop_reason": whole["stop_reason"], "stop_sequence": None},
                "usage": {"output_tokens": 1}},
               {"type": "message_stop"}])


def gemini(call, number, model):
    part = {"functionCall": {"name": TOOL, "args": call}} if call else {"text": FINAL}
    return {"candidates": [{"content": {"role": "model", "parts": [part]}, "finishReason": "STOP", "index": 0}],
            "usageMetadata": {"promptTokenCount": 1, "candidatesTokenCount": 1, "totalTokenCount": 2},
            "modelVersion": model, "responseId": "response-%d" % number}


def gemini_events(whole):
    """A call comes whole, not in pieces. The reason for the end is in a chunk of its own, so a stream can stop between the two."""
    part = whole["candidates"][0]["content"]["parts"][0]
    parts = [{"text": FIRST_WORDS}, part] if "functionCall" in part else [{"text": t} for t in formats.pieces(part["text"], 2)]

    def chunk(part, **more):
        return dict(whole, candidates=[{"content": {"role": "model", "parts": [part]}, "index": 0, **more}])
    return [chunk(part) for part in parts] + [chunk({"text": ""}, finishReason="STOP")]


def answer(kind, call, number, model):
    """The whole answer, as the client gets it without a stream."""
    return {"openai-chat": chat, "openai-responses": response, "anthropic": anthropic, "gemini": gemini}[kind](call, number, model)


def stream(kind, whole, body):
    """The same answer as the bytes of its server-sent events."""
    if kind == "openai-chat":
        events = chat_events(whole, bool((body.get("stream_options") or {}).get("include_usage")))
        return [b"data: %s\n\n" % json.dumps(e).encode() for e in events] + [b"data: [DONE]\n\n"]
    if kind == "gemini":  # with the line ends of the real server
        return [b"data: %s\r\n\r\n" % json.dumps(e).encode() for e in gemini_events(whole)]
    events = formats.response_events(whole) if kind == "openai-responses" else anthropic_events(whole)
    return [b"event: %s\ndata: %s\n\n" % (e["type"].encode(), json.dumps(e).encode()) for e in events]


# the server

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True  # every event goes out at once

    def log_message(self, *_):
        pass

    def reply(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def refuse(self, status, text):
        self.reply(status, {"error": {"message": "late-click toolmodel: " + text}})

    def do_GET(self):
        if self.path == "/log":
            return self.reply(200, self.server.entries())
        self.reply(200, {}) if self.path == "/health" else self.refuse(404, "no such path")

    def do_POST(self):
        data = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        path, _, query = self.path.partition("?")
        kind, name = format_of(path), GEMINI.fullmatch(path)
        if kind is None:
            return self.refuse(404, "no such path")
        try:
            body = json.loads(data)
        except ValueError:
            body = None
        if not isinstance(body, dict):
            return self.refuse(400, "the body is not a JSON object")
        streamed = name.group(2) == "streamGenerateContent" if name else body.get("stream") is True
        if name and streamed and "alt=sse" not in query.split("&"):
            return self.refuse(400, "streamGenerateContent works only with ?alt=sse here")
        result = has_tool_result(kind, body)
        entry = self.server.admit({"path": path, "format": kind, "stream": streamed, "tool_result": result, "thread": thread_of(body),
                                   "tool_offered": offers_tool(kind, body), "body_sha256": hashlib.sha256(data).hexdigest()[:16]},
                                  self.headers.get(NUMBER_HEADER))
        model = name.group(1) if name else str(body.get("model"))
        whole = answer(kind, None if result else {"text": entry["answer"]}, entry["number"], model)
        try:
            if streamed:
                self.send_events(stream(kind, whole, body))
            else:
                self.reply(200, whole)
        except OSError:  # the client left
            self.close_connection = True

    def send_events(self, events):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        for event in events:
            self.wfile.write(b"%x\r\n%s\r\n" % (len(event), event))
            time.sleep(self.server.event_seconds)
        self.wfile.write(b"0\r\n\r\n")


class ToolModel(ThreadingHTTPServer):
    """The server as an object: start(), entries(), stop()."""
    daemon_threads = True
    request_queue_size = 128

    def __init__(self, host="127.0.0.1", port=0, event_seconds=EVENT_SECONDS):
        self.event_seconds, self.lock, self.log, self.started = event_seconds, threading.Lock(), [], time.monotonic()
        super().__init__((host, port), Handler)
        self.url = "http://%s:%d" % self.server_address[:2]

    def server_bind(self):  # HTTPServer would look up the name of the host here, which takes seconds on some machines
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], OSError):  # an OSError is a client that left
            super().handle_error(request, client_address)

    def admit(self, entry, number):
        """Writes a request into the log and gives it its number and its answer."""
        with self.lock:
            number = int(number) if number and re.fullmatch("[0-9]{1,9}", number) else len(self.log) + 1
            entry = dict({"number": number, "t": round(time.monotonic() - self.started, 3), "at": round(time.time(), 3)}, **entry,
                         answer="text" if entry["tool_result"] else "answer-%d" % number)
            self.log.append(entry)
        return entry

    def entries(self):
        with self.lock:
            return [dict(entry) for entry in self.log]

    def start(self):
        threading.Thread(target=self.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()
        return self

    def stop(self):
        """Only after start()."""
        self.shutdown()
        self.server_close()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=0)
    p.add_argument("--event-seconds", type=float, default=EVENT_SECONDS, help="seconds after each event of a stream")
    a = p.parse_args()
    serving.serve(lambda: ToolModel(a.host, a.port, a.event_seconds), a.host, a.port)
