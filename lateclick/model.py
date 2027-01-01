#!/usr/bin/env python3
"""The fake model server: an OpenAI-compatible endpoint that always knows where Save is, and can be made to hang.

When a request arrives it asks the fake screen where the target is at that moment (Save, or Alice's Archive in the list
layout) and answers "click there", however late the answer is sent. It never looks at the picture itself. So if the screen
changed between the agent's picture and the arrival of the request, the answer is for the newer screen.

Faults, set with --fault or POST /fault {"kind": .., "seconds": .., "after": .., "count": ..}:

  none    answer at once
  hang    status 200, then no tokens, connection open (what a frozen vLLM engine looks like)
  mute    not even a status line, connection open. The same as hang for a request that is not streamed
  stall   half of the answer, then nothing, connection open
  slow    `seconds` between tokens
  late    nothing for `seconds`, then the whole answer at once

`after` requests are answered normally first; then `count` requests get the fault (0 = all of them).

--hold KEY makes the first answer "hold KEY" instead of a click (freefall and deskdive styles). With --fault hang --after 1 the
key is down while the next request hangs.

--done-after N (Responses API only): once the agent has carried out N clicks, the answer is "done" instead of a click.

  POST /v1/chat/completions   stream or not; --style picks the form of the answer (see formats.py). The default, plain,
                              is a tool call click(x, y) in pixels
  POST /v1/responses          the OpenAI Responses API, stream or not, for the styles in formats.RESPONSES_STYLES. Not streamed,
                              hang sends no byte at all, and stall sends the headers and half of the body
  GET  /log                   one entry per request: when it arrived (`at` is time.time()) and how long the client stayed
"""
import argparse
import itertools
import json
import select
import socket
import threading
import time
import urllib.request
import socketserver
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import formats, serving

TOKEN_SECONDS = 0.035
CATCH_UP = 1  # seconds that the pauses of one answer can be behind and still end on time
KINDS = ("none", "hang", "stall", "slow", "late", "mute")


class ClientLeft(Exception):
    pass


def serve(host, port, screen, fault, token_seconds=TOKEN_SECONDS, style="plain", hold=None, done_after=0):
    lock = threading.Lock()
    state = {"fault": dict(fault), "seen": 0, "log": [], "pictures": {}}
    started = time.monotonic()
    calls = itertools.count(1)  # never reset: an agent may reject a tool call id that it has seen before

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def reply(self, status, body):
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.write(data)

        def write(self, data):
            """`sent`, the time of the last piece, is taken before it goes out: on a busy machine the client can act on it before
            this thread goes on, and a click must not seem to come before its answer."""
            self.sent = time.monotonic()
            self.wfile.write(data)
            self.wfile.flush()

        def picture_seen(self, body, arrived, phase):
            """How old the picture in this request is: a client that tries again sends the old one again. The age counts from
            the first request with it. changed: the screen has changed since. Called with the lock."""
            key = formats.picture_key(body)
            if key is None:
                return None
            first, old = state["pictures"].setdefault(key, (arrived, phase))
            return {"age": round(arrived - first, 3), "changed": old != phase}

        def client_left(self):
            if not select.select([self.connection], [], [], 0)[0]:
                return False
            try:
                return not self.connection.recv(1, socket.MSG_PEEK)
            except OSError:
                return True

        def wait(self, seconds):
            """Sleeps, but notices when the client closes the connection. None means for ever."""
            now = time.monotonic()
            end = None if seconds is None else now + seconds
            if end is not None:
                # The pauses of one answer are counted from the end of the one before, when that was a moment ago. A
                # sleep that takes longer than asked, as on a busy machine, then does not add up over the chunks. It can
                # take longer than a whole pause when --speed makes those short, so the moment does not depend on `seconds`.
                due = getattr(self, "due", None)
                if due is not None and 0 <= now - due < CATCH_UP:
                    end = due + seconds
                self.due = end
            while end is None or time.monotonic() < end:
                if self.client_left():
                    raise ClientLeft
                time.sleep(0.02 if end is None else max(0, min(0.02, end - time.monotonic())))

        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/log":
                with lock:
                    self.reply(200, list(state["log"]))
            elif path == "/fault":
                with lock:
                    self.reply(200, state["fault"])
            elif path == "/v1/models":
                self.reply(200, {"object": "list", "data": [{"id": "late-click", "object": "model"}]})
            else:
                self.reply(200 if path == "/health" else 404, {})

        def do_POST(self):
            self.due = None
            path = self.path.split("?")[0]  # some clients add a query, like ?api-version=...
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            if path == "/fault":
                if body.get("kind") not in KINDS:
                    return self.reply(400, {"error": "kind must be one of " + ", ".join(KINDS)})
                with lock:
                    state["fault"], state["seen"] = body, 0
                return self.reply(200, body)
            responses = style in formats.RESPONSES_STYLES
            if path != ("/v1/responses" if responses else "/v1/chat/completions"):
                return self.reply(404, {"detail": "Not Found"})
            arrived = time.monotonic()
            with urllib.request.urlopen(screen + "/state", timeout=5) as r:
                seen = json.load(r)
            x, y, w, h = seen["target"] if seen.get("layout") == "list" else seen["save"]
            click = {"x": x + w // 2, "y": y + h // 2}
            look = formats.wants_look(style, body)
            with lock:
                state["seen"] += not look  # asking for a picture gets no fault and is not counted
                f, n = state["fault"], state["seen"] - state["fault"].get("after", 0)
                kind = f["kind"] if not look and n > 0 and (not f.get("count") or n <= f["count"]) else "none"
                action = {"look": True} if look else {"hold": hold} if hold and state["seen"] == 1 else click
                if responses and done_after and formats.clicks_done(body) >= done_after:
                    action = {"done": True}
                answer = (style, action, seen["width"], seen["height"], "call_%d" % next(calls))
                entry = {"t": round(arrived - started, 3), "at": round(time.time(), 3), "fault": kind, "screen_t": seen["t"],
                         "phase": seen["phase"], "click": action, "first_byte": None, "done": None, "client_left": None}
                told = [m.get("content") for m in body.get("messages") or [] if m.get("role") == "tool"]
                if told:  # what the agent says became of the last answer
                    entry["told"] = str(told[-1])[:500]
                if responses:  # what the client says about itself: is this a retry, and how long will it wait
                    entry.update(stream=bool(body.get("stream")), clicks_done=formats.clicks_done(body),
                                 tools=[t.get("type") for t in body.get("tools") or []],
                                 picture=self.picture_seen(body, arrived, seen["phase"]),
                                 retry=self.headers.get("x-stainless-retry-count"),
                                 read_timeout=self.headers.get("x-stainless-read-timeout"))
                state["log"].append(entry)
            try:
                if kind == "late":
                    self.wait(f.get("seconds", 45))
                if body.get("stream"):
                    self.stream(answer, kind, f.get("seconds", 1), entry, arrived)
                elif responses:
                    self.respond(answer, kind, f.get("seconds", 1), entry, arrived)
                else:
                    if kind in ("hang", "stall", "mute"):
                        self.wait(None)
                    if kind == "slow":
                        self.wait(f.get("seconds", 1) * len(formats.chunks(*answer)))
                    entry["first_byte"] = round(time.monotonic() - arrived, 3)
                    self.reply(200, {"id": "late-click", "object": "chat.completion", "created": int(time.time()),
                                     "model": "late-click",
                                     "choices": [{"index": 0, "finish_reason": formats.finish_reason(style),
                                                  "message": formats.message(*answer)}]})
                entry["done"] = round(self.sent - arrived, 3)
            except (ClientLeft, OSError):
                entry["client_left"] = round(time.monotonic() - arrived, 3)

        def respond(self, answer, kind, seconds, entry, arrived):
            """A reply of the Responses API that is not streamed."""
            if kind in ("hang", "mute"):
                self.wait(None)
            if kind == "slow":
                self.wait(seconds * len(formats.chunks(*answer)))
            data = json.dumps(formats.response(*answer)).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            entry["first_byte"] = round(time.monotonic() - arrived, 3)
            if kind == "stall":
                self.write(data[:len(data) // 2])
                self.wait(None)
            self.write(data)

        def stream(self, answer, kind, seconds, entry, arrived):
            if kind == "mute":
                self.wait(None)
            self.send_response(200)  # like vLLM: the status goes out before the first token exists
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()  # HTTP/1.0, so the end of the connection is the end of the answer
            self.wfile.flush()
            if kind == "hang":
                self.wait(None)
            chunks = formats.chunks(*answer)
            for i, choice in enumerate(chunks):
                if kind == "stall" and i == len(chunks) // 2:
                    self.wait(None)
                self.wait(seconds if kind == "slow" else 0 if kind == "late" else token_seconds)
                event = {"id": "late-click", "object": "chat.completion.chunk", "created": int(time.time()),
                         "model": "late-click", "choices": [{"index": 0, "finish_reason": None, **choice}]}
                name = ""
                if answer[0] in formats.RESPONSES_STYLES:
                    event, name = choice, "event: %s\n" % choice["type"]
                self.write(f"{name}data: {json.dumps(event)}\n\n".encode())
                if entry["first_byte"] is None:
                    entry["first_byte"] = round(self.sent - arrived, 3)
            if answer[0] not in formats.RESPONSES_STYLES:
                self.write(b"data: [DONE]\n\n")

    class Server(ThreadingHTTPServer):
        daemon_threads = True

        def server_bind(self):  # HTTPServer would look up the name of the host here, which takes seconds on some machines
            socketserver.TCPServer.server_bind(self)
            self.server_name, self.server_port = self.server_address[:2]

    serving.serve(lambda: Server((host, port), Handler), host, port)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=0)
    p.add_argument("--screen", required=True, help="address of the fake screen, like http://127.0.0.1:8100")
    p.add_argument("--fault", choices=KINDS, default="none")
    p.add_argument("--seconds", type=float, default=45)
    p.add_argument("--after", type=int, default=0)
    p.add_argument("--count", type=int, default=0)
    p.add_argument("--token-seconds", type=float, default=TOKEN_SECONDS, help="seconds between tokens with no fault")
    p.add_argument("--style", choices=formats.STYLES + formats.RESPONSES_STYLES, default="plain", help="the form of the answer")
    p.add_argument("--hold", metavar="KEY", help="the first answer holds this key down")
    p.add_argument("--done-after", type=int, default=0, metavar="N", help="Responses API: say done after N clicks (0: never)")
    a = p.parse_args()
    if a.done_after and a.style not in formats.RESPONSES_STYLES:
        p.error("--done-after needs --style " + " or ".join(formats.RESPONSES_STYLES))
    if a.hold and a.style not in ("freefall", "deskdive"):
        p.error("--hold needs --style freefall or deskdive")
    serve(a.host, a.port, a.screen.rstrip("/"), {"kind": a.fault, "seconds": a.seconds, "after": a.after, "count": a.count},
          a.token_seconds, a.style, a.hold, a.done_after)
