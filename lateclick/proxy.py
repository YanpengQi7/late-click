#!/usr/bin/env python3
"""A proxy that injects faults between any agent and any real model endpoint. See docs/proxy.md.

    python3 -m lateclick.proxy --listen 127.0.0.1:8900 --upstream https://api.example.com --fault late --seconds 45 --log run.jsonl
    python3 -m lateclick.proxy report run.jsonl

Faults, with the names of lateclick/model.py. Times count from the arrival of the request:

  none    pass the answer through as it arrives
  hang    take the request, never send a byte, connection open
  stall   the first event (or --events N, or --bytes N) of the real answer, then nothing, connection open
  slow    `seconds` before each event of the real answer
  late    nothing for `seconds`, then the whole real answer at once
  reset   close the connection without an answer (TCP reset), after `seconds` (0)
  status  a chosen HTTP status and body, after `seconds` (0); the upstream is not called

Which requests: `method` (POST; * for any) and `path` (a prefix, or several) say which requests match. The first `after` matching
requests are passed through, then `count` get the fault (0 = all of them).

A request that hangs or is reset is not sent upstream unless `forward` is set: the client cannot tell, and it costs nothing.

Control, on a port of its own that is always on loopback:

  GET  /__lateclick/fault   the fault in force
  POST /__lateclick/fault   {"kind": .., "seconds": .., "after": .., "count": .., "path": ..}; applies to new requests
  GET  /__lateclick/log     one entry per request
  GET  /__lateclick/health  the proxy is up (says nothing about the upstream)

No header value, no query string and no body is ever logged, only a hash of the body. Paths are logged: keep keys out of them.
"""
import argparse
import collections
import errno
import hashlib
import http.client
import ipaddress
import json
import math
import re
import selectors
import signal
import socket
import ssl
import struct
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn
from urllib.parse import urlsplit

from .cli import VERSION

KINDS = ("none", "hang", "stall", "slow", "late", "reset", "status")
SECONDS = {"slow": 1, "late": 45, "reset": 0, "status": 0}  # the kinds that take `seconds`, and the default
# Measured lengths, see docs/durations.md. The same names and numbers as PRESETS in run.py (a test compares them).
PRESETS = {
    "restart-queue": ("late", 13),
    "freeze-15": ("late", 15.2),
    "freeze-load": ("late", 19.7),
    "freeze-long": ("late", 29.8),
    "gpu-slow": ("late", 59.3),
    "cpu-first-token": ("late", 70),
    "no-probe": ("hang", None),
}
OPTIONS = {"bytes": ("stall",), "events": ("stall",), "status": ("status",), "body": ("status",),
           "forward": ("hang", "stall", "reset"), "seconds": tuple(SECONDS)}
SELECTORS = ("after", "count", "path", "method")
MAX_HOLD = 3600
CONNECT_SECONDS = 30
BUFFER = 64 * 1024 * 1024  # how much of an answer is kept while the client gets nothing
HOP_BY_HOP = {"connection", "keep-alive", "proxy-connection", "proxy-authenticate", "proxy-authorization", "te", "trailer",
              "transfer-encoding", "upgrade"}
CONTROL = "/__lateclick/"
NUMBER_HEADER = "X-Late-Click-Request"
# The last event of a streamed answer: OpenAI's Responses API, Anthropic, and an error that ends the stream. Chat completions end
# with "data: [DONE]", Ollama's own API with a line that says "done": true, Gemini with a finishReason for every candidate.
LAST_EVENTS = ("response.completed", "response.incomplete", "response.failed", "message_stop", "error")
FAILED = ("response.failed", "error")
SECRET_PART = re.compile(r"[;?#]|%3[bf]|%23", re.I)  # what comes after one of these can be a key
GONE = {errno.EPROTOTYPE, errno.ENOTCONN, errno.ETIMEDOUT}  # a write to a closed connection on macOS can say EPROTOTYPE
Selector = getattr(selectors, "PollSelector", selectors.SelectSelector)  # select() cannot watch file numbers over 1023


class ClientLeft(Exception):
    pass


class Released(Exception):
    """We end the request: too long, or the proxy stops."""


class UpstreamBroke(Exception):
    pass


class BadRequest(Exception):
    pass


def number(raw, key, default, whole=False):
    value = raw.get(key)
    if value is None:
        return default
    good = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0
    if not good or (whole and value != int(value)):
        raise ValueError("%s must be a %snumber, 0 or more" % (key, "whole " if whole else ""))
    return int(value) if whole else value


def check_fault(raw, max_hold=MAX_HOLD):
    """The fault with every default filled in. ValueError says what is wrong with it."""
    if not isinstance(raw, dict):
        raise ValueError("a fault is a JSON object")
    unknown = set(raw) - set(OPTIONS) - set(SELECTORS) - {"kind", "preset"}
    if unknown:
        raise ValueError("unknown: " + ", ".join(sorted(unknown)))
    raw = {k: v for k, v in raw.items() if v is not None}
    preset = raw.pop("preset", None)
    if preset is not None:
        if not isinstance(preset, str) or preset not in PRESETS:
            raise ValueError("preset must be one of " + ", ".join(PRESETS))
        kind, seconds = PRESETS[preset]
        if raw.get("kind", kind) != kind or "seconds" in raw:
            raise ValueError("preset %s already says the kind and the seconds" % preset)
        raw["kind"] = kind
        if seconds is not None:
            raw["seconds"] = seconds
    kind = raw.get("kind")
    if kind not in KINDS:
        raise ValueError("kind must be one of " + ", ".join(KINDS))
    for key, kinds in OPTIONS.items():
        if key in raw and kind not in kinds:
            raise ValueError("%s does not work with %s, only with %s" % (key, kind, ", ".join(kinds)))
    fault = {"kind": kind, "after": number(raw, "after", 0, True), "count": number(raw, "count", 0, True)}
    if preset:
        fault["preset"] = preset
    paths = raw.get("path", [])
    paths = [paths] if isinstance(paths, str) else paths
    if not isinstance(paths, list) or not all(isinstance(p, str) and p.startswith("/") for p in paths):
        raise ValueError("path must start with /")
    if any(SECRET_PART.search(p) for p in paths):
        raise ValueError("path is compared up to the first ; ? or #, so it cannot have one")
    method = raw.get("method", "POST")
    if not isinstance(method, str):
        raise ValueError("method must be a name like POST, or *")
    fault.update(path=paths, method=method.upper())
    if kind in SECONDS:
        fault["seconds"] = number(raw, "seconds", SECONDS[kind])
        if fault["seconds"] > max_hold:
            raise ValueError("seconds is more than the maximum hold time of %g s" % max_hold)
    if kind in OPTIONS["forward"]:
        fault["forward"] = raw.get("forward", False)
        if not isinstance(fault["forward"], bool):
            raise ValueError("forward must be true or false")
    if kind == "stall":
        if "bytes" in raw and "events" in raw:
            raise ValueError("give bytes or events, not both")
        fault["bytes"] = number(raw, "bytes", None, True)
        fault["events"] = number(raw, "events", 1, True) if fault["bytes"] is None else None
    if kind == "status":
        fault["status"] = number(raw, "status", 503, True)
        if not 200 <= fault["status"] <= 599 or fault["status"] in (204, 205, 304):
            raise ValueError("status must be from 200 to 599, and one that can have a body")
        body = raw.get("body")
        if body is None:  # read by OpenAI and by Anthropic clients
            kind_of_error = "overloaded_error" if fault["status"] in (503, 529) else "api_error"
            body = {"type": "error", "error": {"type": kind_of_error, "message": "injected by late-click"}}
        fault["body"] = body if isinstance(body, str) else json.dumps(body)
    return fault


def describe(error):
    """An error for the log. Only its type and the text of the system: the message of http.client can quote a header."""
    if isinstance(error, ssl.SSLCertVerificationError):
        return "certificate not accepted: " + str(error.verify_message)
    text = getattr(error, "strerror", None)
    return type(error).__name__ + (": " + text if isinstance(text, str) else "")


def splitter(headers):
    """What ends an event in this answer. None when it has no events that we can see (plain JSON, or compressed)."""
    got = {k.lower(): v.lower() for k, v in headers}
    if got.get("content-encoding", "identity") != "identity":
        return None
    kind = got.get("content-type", "").split(";")[0].strip()
    if kind == "text/event-stream":
        return re.compile(rb"\r\n\r\n|\n\n|\r\r")
    return re.compile(rb"\n") if kind in ("application/x-ndjson", "application/jsonl", "application/x-jsonlines") else None


class Events:
    """Cuts the pieces of an answer into events."""

    def __init__(self, end):
        self.end, self.rest, self.looked = end, bytearray(), 0

    def feed(self, data):
        self.rest += data
        found, start = [], 0
        while True:
            end = self.end.search(self.rest, max(start, self.looked))
            if not end:
                break
            found.append(bytes(self.rest[start:end.end()]))
            start = end.end()
        del self.rest[:start]
        self.looked = max(0, len(self.rest) - 3)  # the mark can be cut in two
        return found


def last_event(event):
    """The name of this event if it is the last one of an answer, or None. Text that the model wrote does not count."""
    name, data = None, []
    if event.lstrip()[:1] == b"{":
        data = [event]
    else:
        for line in re.split(rb"\r\n|\n|\r", event):
            field, _, value = line.partition(b":")
            if field == b"event":
                name = value.strip().decode("latin-1")
            elif field == b"data":
                data.append(value.strip())
    if name in LAST_EVENTS:
        return name
    data = b"\n".join(data)
    if data == b"[DONE]":
        return "[DONE]"
    if b'"done"' not in data and b'"finishReason"' not in data and not any(n.encode() in data for n in LAST_EVENTS):
        return None  # nearly every event: do not parse it
    try:
        data = json.loads(data)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    if data.get("type") in LAST_EVENTS:
        return data["type"]
    if data.get("error") and "choices" not in data and "type" not in data:
        return "error"
    candidates = data.get("candidates")
    if isinstance(candidates, list) and candidates and all(isinstance(c, dict) and c.get("finishReason") for c in candidates):
        return "finishReason"
    return "done" if data.get("done") is True and "type" not in data else None


class Attempt:
    """What is known of one request when the same one comes again. outcome is set before the client can know it: a client that
    asks again at once would otherwise meet a request that looks open."""

    def __init__(self, number, connection):
        self.number, self.connection, self.outcome, self.retry = number, connection, None, 0

    def settled(self):
        """good, bad, or None for a request that is still open. The client may have left without the handler knowing yet."""
        if self.outcome is None and self.connection is not None:
            try:
                if select_now(self.connection) and not self.connection.recv(1, socket.MSG_PEEK | getattr(socket, "MSG_DONTWAIT", 0)):
                    return "bad"
            except BlockingIOError:
                return None
            except (OSError, ValueError):  # closed
                return self.outcome or "bad"
        return self.outcome


def select_now(connection):
    with Selector() as s:
        s.register(connection, selectors.EVENT_READ)
        return bool(s.select(0))


def web_page(origins, allowed):
    """Whether one of these Origin headers is that of a web page from elsewhere. Extensions and desktop apps have a scheme of
    their own, which no page can have; a page can always make itself the origin "null"."""
    for origin in origins:
        origin = origin.strip().lower().rstrip("/")
        if "*" in allowed or origin in allowed:
            continue
        try:
            scheme, host = urlsplit(origin).scheme, urlsplit(origin).hostname or ""
            if scheme not in ("http", "https"):
                if "://" in origin:
                    continue
                return True
            if host != "localhost" and not host.endswith(".localhost") and not ipaddress.ip_address(host).is_loopback:
                return True
        except ValueError:
            return True
    return False


class Upstream(threading.Thread):
    """One request to the real server, in a thread of its own, so that the handler can watch the client all the time and the
    log has the true upstream times also while the answer is held back."""

    def __init__(self, target, method, path, headers, body, entry, arrived, discard, limit):
        super().__init__(daemon=True)
        self.target, self.method, self.path, self.headers, self.body = target, method, path, headers, body
        self.entry, self.arrived, self.discard, self.limit = entry, arrived, discard, limit
        self.lock = threading.Condition()
        self.head = self.error = self.sock = None
        self.items, self.waiting, self.received = [], 0, 0
        self.ended = self.closed = False
        self.wake_read, self.wake_write = socket.socketpair()
        self.wake_read.setblocking(False)
        self.wake_write.setblocking(False)

    def mark(self, name):
        if self.entry[name] is None:
            self.entry[name] = round(time.monotonic() - self.arrived, 3)

    def wake(self):
        try:
            self.wake_write.send(b"x")
        except OSError:
            pass  # full, so the handler wakes up anyway; or closed

    def drain_wake(self):
        try:
            self.wake_read.recv(4096)
        except OSError:
            pass

    def full(self):
        return self.waiting >= BUFFER

    def take(self):
        with self.lock:
            items, self.items, self.waiting = self.items, [], 0
            self.lock.notify_all()
        return items

    def close(self):
        """Ends the request to the real server, also in the middle of a read."""
        with self.lock:
            self.closed = True
            self.lock.notify_all()
            if self.sock is not None:
                try:
                    socket.socket.shutdown(self.sock, socket.SHUT_RDWR)
                except OSError:
                    pass

    def run(self):
        connection = answer = None
        try:
            connection = self.target.connection()
            connection.connect()
            with self.lock:
                self.sock = connection.sock
                if self.closed:
                    return
            self.sock.settimeout(self.limit)
            connection.putrequest(self.method, self.path, skip_host=True, skip_accept_encoding=True)
            for name, value in self.headers:
                connection.putheader(name, value)
            try:
                connection.endheaders(self.body or None)
            except (BrokenPipeError, ConnectionResetError):
                pass  # a server can refuse a large request before it has read all of it; its answer may be there
            answer = connection.getresponse()
            self.mark("upstream_first_byte")
            length = answer.length if not answer.chunked else None
            self.head = answer.status, answer.reason, answer.headers.items(), length
            self.wake()
            while True:
                data = answer.read1(65536)
                if not data:
                    break
                self.mark("upstream_first_body")
                self.received += len(data)
                with self.lock:
                    if not self.discard:
                        self.items.append(data)
                        self.waiting += len(data)
                self.wake()
                with self.lock:
                    self.lock.wait_for(lambda: self.closed or not self.full())
                    if self.closed:
                        return
            if length is not None and self.received < length and self.method != "HEAD":
                raise http.client.IncompleteRead(b"")
            self.mark("upstream_done")
        except Exception as e:
            if not self.closed:
                self.error = describe(e)
        finally:
            with self.lock:
                self.sock = None
            for thing in (answer, connection):
                if thing is not None:
                    try:
                        thing.close()
                    except Exception:
                        pass
            self.ended = True
            self.wake()


class Target:
    """The real server."""

    def __init__(self, url, ca_file=None):
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("the upstream must be an address like https://api.example.com")
        if parts.username is not None or parts.password is not None or parts.query or parts.fragment:
            raise ValueError("the upstream must not have a user, a password, a query or a fragment")
        self.https, self.host = parts.scheme == "https", parts.hostname
        self.port = parts.port or (443 if self.https else 80)
        self.host_header, self.prefix = parts.netloc, parts.path.rstrip("/")
        self.shown = "%s://%s%s" % (parts.scheme, parts.netloc, "/..." if self.prefix else "")  # a path can hold a key
        self.context = ssl.create_default_context(cafile=ca_file) if self.https else None  # checks certificate and name

    def connection(self):
        if self.https:
            return http.client.HTTPSConnection(self.host, self.port, timeout=CONNECT_SECONDS, context=self.context)
        return http.client.HTTPConnection(self.host, self.port, timeout=CONNECT_SECONDS)

    def is_at(self, host, port):
        """Whether this address leads to a server of this computer that listens on host and port."""
        if self.port != port:
            return False
        try:
            found = {info[4][0].split("%")[0] for info in socket.getaddrinfo(self.host, port, type=socket.SOCK_STREAM)}
        except OSError:
            return False
        found = {str(getattr(ipaddress.ip_address(a), "ipv4_mapped", None) or a) for a in found}
        if found & {"0.0.0.0", "::"}:  # connecting to "any address" leads to this computer
            found |= {"127.0.0.1", "::1"}
        if not ipaddress.ip_address(host).is_unspecified:
            return host in found
        return any(is_local(address) for address in found)


def is_local(address):
    """Only an address of this computer can be bound."""
    ip = ipaddress.ip_address(address)
    if ip.is_loopback or ip.is_unspecified:
        return True
    with socket.socket(socket.AF_INET6 if ip.version == 6 else socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((address, 0))
            return True
        except OSError:
            return False


class Server(ThreadingMixIn, HTTPServer):
    daemon_threads = True
    request_queue_size = 128

    def __init__(self, host, port, handler, proxy):
        if ":" in host:
            self.address_family = socket.AF_INET6
        self.proxy, self.connections, self.guard = proxy, set(), threading.Lock()
        super().__init__((host, port), handler)
        self.port = self.server_address[1]

    def server_bind(self):  # HTTPServer would look up the name of the host here, which can ask the network
        if self.allow_reuse_address:
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            self.socket.bind(self.server_address)
        except OSError as e:
            raise OSError(e.errno, "cannot listen on %s:%d: %s" % (*self.server_address[:2], e.strerror)) from None
        self.server_address = self.socket.getsockname()
        self.server_name, self.server_port = self.server_address[:2]

    def process_request(self, request, client_address):
        with self.guard:
            self.connections.add(request)
        super().process_request(request, client_address)

    def shutdown_request(self, request):
        with self.guard:
            self.connections.discard(request)
        super().shutdown_request(request)

    def handle_error(self, request, client_address):  # no traceback: it can quote a header
        error = sys.exc_info()[1]
        if not isinstance(error, OSError):
            self.proxy.note(describe(error))

    def hang_up(self):
        with self.guard:
            for connection in self.connections:
                try:
                    connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True  # every piece goes out at once

    def log_message(self, *_):
        pass

    def __getattr__(self, name):
        if name.startswith("do_"):  # any method
            return self.forward
        raise AttributeError(name)

    # reading the request

    expects = False

    def handle_expect_100(self):  # "100 Continue" is sent in receive(), when the fault is known
        self.expects = True
        return True

    def problem(self):
        """(status, message) for a request that is neither passed on nor counted."""
        coding, length = self.headers.get("Transfer-Encoding"), self.headers.get("Content-Length")
        if coding is not None and (coding.strip().lower() != "chunked" or length is not None):
            return 400, "bad Transfer-Encoding"
        if length is not None and not re.fullmatch("[0-9]+", length):
            return 400, "bad Content-Length"
        if not self.path.startswith("/"):
            return 400, "set this address as the base URL of the client, not as its HTTP proxy"
        if self.server.proxy.from_web_page(self.headers):
            return 403, "not for web pages; see --allow-origin"
        if self.headers.get("Upgrade"):
            return 501, "no WebSocket here"
        return None

    def receive(self, kind):
        """The body. A server that hangs or breaks says nothing at all, so then there is no "100 Continue" either."""
        if self.expects and kind not in ("hang", "reset"):
            self.send_response_only(100)
            self.end_headers()
        if self.deadline is not None:
            self.connection.settimeout(max(0.001, self.deadline - time.monotonic()))
        try:
            return self.read_body()
        except socket.timeout:
            raise Released("max hold")
        finally:
            self.connection.settimeout(None)

    def read_body(self):
        length = self.headers.get("Content-Length")
        if self.headers.get("Transfer-Encoding") is None:
            if length is None:
                return b""
            data = self.rfile.read(int(length))
            if len(data) < int(length):
                raise ClientLeft
            return data
        data = bytearray()
        while True:
            size = self.rfile.readline(1024).split(b";")[0].strip()
            if not size:
                raise ClientLeft
            if not re.fullmatch(b"[0-9a-fA-F]+", size):
                raise BadRequest("bad chunk")
            size = int(size, 16)
            if size == 0:
                while self.rfile.readline(65537).strip():
                    pass
                return bytes(data)
            chunk = self.rfile.read(size)
            if len(chunk) < size:
                raise ClientLeft
            data += chunk
            self.rfile.readline(1024)

    def forward(self):
        self.arrived, self.entry, self.up = time.monotonic(), None, None
        self.chunked = self.more = False
        self.sent, self.complete_at, self.reader = 0, None, None
        problem = self.problem()
        if problem:
            self.close_connection = True
            if not self.expects and not problem[1].startswith("bad"):  # unread bytes would break the connection too early
                try:
                    self.read_body()
                except (BadRequest, ClientLeft, OSError):
                    pass
            self.expects = False
            return self.canned(problem[0], self.trouble(problem[1]))
        proxy = self.server.proxy
        self.entry, fault, self.attempt = proxy.admit(self.command, self.path, self.headers, self.arrived, self.connection)
        kind = self.entry["fault"]
        self.deadline = None if kind == "none" else self.arrived + proxy.max_hold
        reset = False
        try:
            try:
                body = self.receive(kind)
            finally:
                self.expects = False
            proxy.identify(self.entry, self.attempt, self.path, body)
            reset = self.answer(kind, fault, body)
            self.entry["end"] = "reset" if reset else "done"
        except BadRequest as e:
            self.close_connection = True
            self.entry["end"] = "bad request"
            self.canned(400, self.trouble(str(e)))
        except ClientLeft:
            self.client_left(kind)
        except Released as e:
            self.entry["end"] = str(e)
            if self.complete_at is not None:  # the client had the whole answer, only the end of the stream was missing
                self.entry["done"], self.entry["end"] = self.complete_at, "done"
                self.close_connection = True
        except UpstreamBroke:
            self.entry["end"] = "upstream broke"
        except Exception as e:
            if isinstance(e, ConnectionError) or getattr(e, "errno", None) in GONE:
                self.client_left(kind)
            else:  # our own trouble, like too many open files, must not look like a client that gave up
                self.entry["end"], self.entry["error"] = "proxy error", describe(e)
        if self.entry["end"] != "done":
            self.close_connection = True
            self.settle(False)
            if self.entry["client_left"] is None:
                self.entry["closed"] = self.now()
        self.attempt.connection = None
        if reset:
            self.reset()
        if self.up is not None:
            if fault.get("forward"):  # the real server does all of the work, whatever became of the client
                if self.close_connection and not reset:
                    self.hang_up()
                self.up.join(max(0, self.arrived + proxy.max_hold - time.monotonic()))
            self.up.close()
            self.up.wake_read.close()
            self.up.wake_write.close()
        proxy.finished(self.entry, self.up)

    def trouble(self, message):
        return json.dumps({"type": "error", "error": {"type": "late_click_proxy", "message": "late-click proxy: " + message}})

    def settle(self, good):
        """Notes how this request ends, before the client can know it. Bad stays bad."""
        if self.attempt.outcome != "bad":
            self.attempt.outcome = "good" if good else "bad"

    # watching the client

    def now(self):
        return round(time.monotonic() - self.arrived, 3)

    def pause(self, until=None, ready=None):
        """Waits for the time `until` or until ready() is true, with neither for ever. Notices at once when the client
        closes the connection."""
        while True:
            if self.server.proxy.stopping:
                raise Released("shutdown")
            if ready is not None and ready():
                return
            now = time.monotonic()
            if until is not None and now >= until:
                return
            if self.deadline is not None and now >= self.deadline:
                raise Released("max hold")
            timeout = min([1.0] + [t - now for t in (until, self.deadline) if t is not None])
            with Selector() as s:
                if not self.more:
                    s.register(self.connection, selectors.EVENT_READ)
                if self.up is not None:
                    s.register(self.up.wake_read, selectors.EVENT_READ)
                if not s.get_map():
                    time.sleep(min(timeout, 0.05))
                    continue
                events = s.select(timeout)
            for key, _ in events:
                if key.fileobj is not self.connection:
                    self.up.drain_wake()
                elif not self.connection.recv(1, socket.MSG_PEEK):
                    raise ClientLeft
                else:
                    self.more = True  # the next request is here already, so the end of the connection cannot be seen

    def client_left(self, kind):
        """The client closed the connection. Many clients do that right after the last event, which is not giving up."""
        left = self.now()
        stopping = self.server.proxy.stopping
        if self.complete_at is None and not stopping and self.sent and kind in ("none", "slow", "late") and self.up is not None:
            self.up.join(0.3)  # an answer with no last event that we know
            if self.up.ended and not self.up.error and self.sent == self.up.received:
                self.complete_at = self.entry["last_byte"]
        if self.complete_at is not None:
            self.entry["done"], self.entry["end"] = self.complete_at, "done"
            self.close_connection = True
        elif stopping:
            self.entry["end"] = "shutdown"
        else:
            self.entry["client_left"], self.entry["end"] = left, "client left"

    def hang_up(self):
        try:
            self.connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def reset(self):
        """Closes with a TCP reset: no time to linger, and the reader has to go first or the socket stays open."""
        try:
            self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
            self.rfile.close()
            self.connection.close()
        except OSError:
            pass

    # answering

    def canned(self, status, text):
        data = text.encode()
        if self.entry is not None:
            self.settle(status < 400)
        self.send_response_only(status)
        self.send_header("Content-Type", "application/json" if text.lstrip()[:1] in ("{", "[") else "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        if self.close_connection:
            self.send_header("Connection", "close")
        now = self.now() if self.entry is not None else None  # before the client can have it, see send()
        try:
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)
        except OSError:
            if self.entry is not None:
                raise
        if self.entry is not None:
            self.entry.update(status=status, first_byte=now, first_body=now, last_byte=now, done=now, answer_bytes=len(data))

    def send_head(self):
        status, reason, headers, length = self.up.head
        dropped = HOP_BY_HOP | {n.strip().lower() for k, v in headers if k.lower() == "connection" for n in v.split(",")}
        self.send_response_only(status, reason)
        for name, value in headers:
            if name.lower() not in dropped:
                self.send_header(name, " ".join(value.splitlines()))
        if length is None and not self.empty():
            if self.request_version == "HTTP/1.0":
                self.close_connection = True
            else:
                self.chunked = True
                self.send_header("Transfer-Encoding", "chunked")
        if self.close_connection:
            self.send_header("Connection", "close")
        end = splitter(headers)
        self.reader = Events(end) if end else None
        if status >= 400 or self.empty():
            self.settle(status < 400)
        now = self.now()
        self.end_headers()
        self.entry.update(status=status, first_byte=now, last_byte=now)

    def empty(self):
        """Whether this answer has no body by the rules of HTTP."""
        return self.command == "HEAD" or self.up.head[0] in (204, 304) or self.up.head[3] == 0

    def send(self, data):
        if not data:
            return
        complete = self.sent + len(data) == self.up.head[3]
        for event in self.reader.feed(data) if self.reader else ():
            name = last_event(event)
            if name and not self.entry["last_event"]:
                self.entry["last_event"], complete = name, True
        if complete:
            self.settle(self.entry["last_event"] not in FAILED)
        now = self.now()  # Before it is sent: on a busy machine the client can act on it before this thread goes on.
        self.wfile.write(b"%x\r\n%s\r\n" % (len(data), data) if self.chunked else data)
        self.sent += len(data)
        self.entry["last_byte"], self.entry["answer_bytes"] = now, self.sent
        if self.entry["first_body"] is None:
            self.entry["first_body"] = self.entry["last_byte"]
        if complete:
            self.complete_at = self.entry["last_byte"]

    def answer(self, kind, fault, body):
        """Carries out one request. True: the connection is to be reset."""
        proxy = self.server.proxy
        if kind == "status":
            self.pause(self.arrived + fault["seconds"])
            self.canned(fault["status"], fault["body"])
            return False
        held = kind in ("hang", "reset")
        if not held or fault["forward"]:
            self.up = proxy.call(self.command, self.path, self.headers, body, self.entry, self.arrived, held,
                                 proxy.max_hold if kind != "none" else None)
        if kind == "hang":
            self.pause()
        if kind == "reset":
            self.pause(self.arrived + fault["seconds"])
            if self.up is not None:  # the real server has done the work, and then the connection breaks
                self.pause(ready=lambda: self.up.ended)
            return True
        up = self.up
        if kind == "late":
            self.pause(self.arrived + fault["seconds"])
            self.pause(ready=lambda: up.ended or up.full())
        self.pause(ready=lambda: up.head or up.ended)
        if not up.head:
            self.entry["error"] = up.error
            self.canned(502, self.trouble("no answer from the upstream: %s" % up.error))
            return False
        if kind == "stall":
            self.stall(fault)
        self.send_head()
        for piece in self.events() if kind == "slow" else self.pieces():
            if kind == "slow":
                self.pause(time.monotonic() + fault["seconds"])
            self.send(piece)
        if up.error:
            raise UpstreamBroke
        self.settle(True)
        now = self.now()
        if self.chunked:
            self.wfile.write(b"0\r\n\r\n")
        self.entry["done"] = now
        return False

    def pieces(self):
        """The answer in the pieces in which it arrives."""
        while True:
            self.pause(ready=lambda: self.up.items or self.up.ended)
            items = self.up.take()
            yield from items
            if not items and self.up.ended:
                return

    def events(self):
        """The answer event by event, or in the pieces in which it arrives if it has no events."""
        end = splitter(self.up.head[2])
        if end is None:
            yield from self.pieces()
            return
        reader = Events(end)
        for piece in self.pieces():
            yield from reader.feed(piece)
        if reader.rest:
            yield bytes(reader.rest)

    def stall(self, fault):
        """The beginning of the answer, then nothing. Does not return."""
        up, length = self.up, self.up.head[3]
        if self.empty():
            self.pause()
        self.send_head()
        # With a known length the last byte is always kept back, or the client would have the whole answer.
        left = math.inf if length is None else length - 1
        if fault["bytes"] is None and splitter(up.head[2]):
            wanted = fault["events"]
            if wanted:
                for event in self.events():
                    self.send(event[:min(len(event), left)])
                    left -= min(len(event), left)
                    wanted -= bool(re.search(rb"(?m)^(data|event|\{)", event))  # comments and empty lines do not count
                    if not wanted:
                        break
        else:
            if fault["bytes"] is not None:
                left = min(left, fault["bytes"])
            elif length is not None:
                left = length // 2
            else:  # half of an answer of unknown length: wait for the end of it
                self.pause(ready=lambda: up.ended or up.full())
                left = up.waiting // 2
            if left:
                for piece in self.pieces():
                    self.send(piece[:left])
                    left -= min(left, len(piece))
                    if not left:
                        break
        if up.error:
            raise UpstreamBroke
        if fault["forward"]:
            up.discard = True
            up.take()
        else:
            up.close()  # nobody will read the rest, so do not pay for it
        self.pause()


class ControlHandler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def refused(self):
        """A web page in a browser on this computer can reach this port too. It sends an Origin, or a Host of its own."""
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
        if self.headers.get("Origin") is None and host in ("127.0.0.1", "localhost"):
            return False
        self.reply(403, {"error": "not for web pages"})
        return True

    def do_GET(self):
        if self.refused():
            return
        proxy = self.server.proxy
        if self.path == CONTROL + "log":
            self.reply(200, proxy.entries())
        elif self.path == CONTROL + "fault":
            self.reply(200, proxy.fault)
        elif self.path == CONTROL + "health":
            self.reply(200, proxy.health())
        else:
            self.reply(404, {"error": "try %sfault, %slog or %shealth" % (CONTROL, CONTROL, CONTROL)})

    def do_POST(self):
        if self.refused():
            return
        if self.path != CONTROL + "fault":
            return self.reply(404, {"error": "try %sfault" % CONTROL})
        try:
            raw = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
            self.reply(200, self.server.proxy.set_fault(raw))
        except ValueError as e:
            self.reply(400, {"error": str(e)})


class Proxy:
    """The proxy as an object: start(), set_fault(), entries(), stop()."""

    def __init__(self, upstream, listen=("127.0.0.1", 0), control_port=0, fault=None, log=None, max_hold=MAX_HOLD, ca_file=None,
                 allow_origins=(), quiet=False, tell_number=False):
        if not max_hold > 0 or not math.isfinite(max_hold):
            raise ValueError("the maximum hold time must be more than 0")
        self.max_hold, self.target = max_hold, Target(upstream, ca_file)
        self.lock, self.running, self.stopping, self.file = threading.Lock(), False, False, None
        self.allow_origins = {o.strip().lower().rstrip("/") for o in allow_origins}
        self.quiet, self.refused = quiet, 0
        self.tell_number = tell_number  # tells the upstream the id of each request, for our own fake model (toolrun.py)
        self.set_fault(fault or {"kind": "none"})
        self.started, self.ids = time.monotonic(), 0
        self.log, self.same, self.open, self.calls = collections.deque(maxlen=10000), {}, {}, set()
        self.server = Server(listen[0], listen[1], Handler, self)
        self.control = None
        try:
            self.control = Server("127.0.0.1", control_port, ControlHandler, self)
            self.host, self.port, self.control_port = self.server.server_name, self.server.port, self.control.port
            if self.target.is_at(self.host, self.port) or self.target.is_at("127.0.0.1", self.control_port):
                raise ValueError("the upstream is this proxy itself")
            if log:
                try:
                    self.file = open(log, "x")
                except FileExistsError:
                    raise ValueError("the log file exists already; one file is for one run")
        except BaseException:
            for server in (self.server, self.control):
                if server is not None:
                    server.server_close()
            raise
        name = "[%s]" % self.host if ":" in self.host else self.host
        self.url = "http://%s:%d" % (name, self.port)
        self.control_url = "http://127.0.0.1:%d%s" % (self.control_port, CONTROL)

    def note(self, text):
        if not self.quiet:
            print("late-click proxy: " + text, file=sys.stderr, flush=True)

    def from_web_page(self, headers):
        """A web page can send a request to any port of this computer. It must not use up --after or get into the log."""
        if not web_page(headers.get_all("Origin") or [], self.allow_origins):
            return False
        with self.lock:
            self.refused += 1
            first = self.refused == 1
        if first:
            self.note("refused a request from a web page (it has an Origin header); --allow-origin lets it in. Said only once")
        return True

    def health(self):
        with self.lock:
            return {"status": "ok", "version": VERSION, "seconds": round(time.monotonic() - self.started, 3),
                    "fault": self.fault["kind"], "requests": self.ids, "open": len(self.open), "refused": self.refused}

    def start(self):
        self.running = True
        for server in (self.server, self.control):
            threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()
        return self

    def stop(self, wait=3):
        """Closes every connection, held ones too, and writes what is open to the log. Also before start(), or twice."""
        if self.stopping:
            return
        self.stopping = True
        for server in (self.server, self.control):
            if self.running:  # shutdown() waits for the end of serve_forever(), so without it for ever
                server.shutdown()
            server.server_close()
        self.server.hang_up()
        end = time.monotonic() + wait
        while time.monotonic() < end:
            with self.lock:
                for call in self.calls:
                    call.close()
                if not self.open:
                    break
            time.sleep(0.01)
        with self.lock:
            for entry in list(self.open.values()):
                entry["end"] = entry["end"] or "shutdown"
                self.write(entry)
            if self.file:
                self.file.close()
                self.file = None

    def set_fault(self, raw):
        fault = check_fault(raw, self.max_hold)
        with self.lock:
            self.fault, self.seen = fault, 0
        return fault

    def entries(self):
        with self.lock:
            return [dict(entry) for entry in self.log]

    def admit(self, method, path, headers, arrived, connection):
        """Gives the request its log entry and its fault, before its body is here."""
        bare = SECRET_PART.split(path)[0]

        def told(name):  # what the OpenAI and Anthropic SDKs say about themselves
            value = headers.get(name) or ""
            return float(value) if re.fullmatch(r"[0-9]{1,9}(\.[0-9]{1,9})?", value) else None

        with self.lock:
            fault = self.fault
            kind = "none"
            if fault["method"] in ("*", method) and (not fault["path"] or bare.startswith(tuple(fault["path"]))):
                self.seen += 1
                n = self.seen - fault["after"]
                if n > 0 and (not fault["count"] or n <= fault["count"]):
                    kind = fault["kind"]
            self.ids += 1
            entry = {"id": self.ids, "at": round(time.time() - (time.monotonic() - arrived), 3),
                     "t": round(arrived - self.started, 3), "method": method, "path": bare, "fault": kind,
                     "body_sha256": None, "body_bytes": None, "repeat_of": None, "retry": 0, "concurrent": False,
                     "sdk_retry": told("x-stainless-retry-count"), "sdk_read_timeout": told("x-stainless-read-timeout"),
                     "sent_upstream": False, "upstream_first_byte": None, "upstream_first_body": None, "upstream_done": None,
                     "status": None, "first_byte": None, "first_body": None, "last_byte": None, "last_event": None,
                     "answer_bytes": None,
                     "done": None, "client_left": None, "closed": None, "end": None, "error": None}
            self.open[entry["id"]] = entry
            self.log.append(entry)
        return entry, fault if kind != "none" else {}, Attempt(entry["id"], connection)

    def identify(self, entry, attempt, path, body):
        """Compares the request with the earlier ones. A retry follows a request that has ended badly, and each of those is
        retried once. The same request while the other is still open is something else, like two agents or a hedge."""
        entry["body_bytes"] = len(body)
        if not body:
            return
        entry["body_sha256"] = hashlib.sha256(body).hexdigest()[:16]
        key = hashlib.sha256(("%s %s\n" % (entry["method"], path)).encode("latin-1", "replace") + body).digest()
        with self.lock:
            before = [(a, a.settled()) for a in self.same.get(key, [])]
            good = [i for i, (_, outcome) in enumerate(before) if outcome == "good"]
            before = before[good[-1]:] if good else before  # what failed before a good answer is over
            failed = [a for a, outcome in before if outcome == "bad"]
            waiting = [a for a, outcome in before if outcome is None]
            if failed:
                entry["repeat_of"], entry["retry"] = failed[-1].number, failed[-1].retry + 1
            elif waiting:
                entry["repeat_of"], entry["concurrent"] = waiting[-1].number, True
            elif before:
                entry["repeat_of"] = before[-1][0].number
            attempt.retry = entry["retry"]
            self.same[key] = [a for a, _ in before if not failed or a is not failed[-1]] + [attempt]

    def call(self, method, path, headers, body, entry, arrived, discard, limit):
        """Starts the request to the real server. Every header goes along unchanged but Host and those of one connection."""
        dropped = HOP_BY_HOP | {"host", "content-length", "expect"}
        dropped |= {n.strip().lower() for v in headers.get_all("Connection") or [] for n in v.split(",")}
        sent = [("Host", self.target.host_header)] + [(k, v) for k, v in headers.items() if k.lower() not in dropped]
        if body or method in ("POST", "PUT", "PATCH"):
            sent.append(("Content-Length", str(len(body))))
        if self.tell_number:
            sent.append((NUMBER_HEADER, str(entry["id"])))
        up = Upstream(self.target, method, self.target.prefix + path, sent, body, entry, arrived, discard, limit)
        entry["sent_upstream"] = True
        with self.lock:
            self.calls.add(up)
        up.start()
        return up

    def finished(self, entry, up):
        if up is not None and up.error:
            entry["error"] = up.error
        with self.lock:
            self.calls.discard(up)
            self.write(entry)

    def write(self, entry):
        if self.open.pop(entry["id"], None) is not None and self.file:
            self.file.write(json.dumps(entry) + "\n")
            self.file.flush()


# the report

def read_log(path):
    """A file of --log (one JSON object a line) or a saved answer of GET /__lateclick/log (one JSON list)."""
    with open(path) as f:
        text = f.read()
    found = json.loads(text) if text.lstrip().startswith("[") else [json.loads(line) for line in text.splitlines() if line.strip()]
    return sorted(found, key=lambda e: e["id"])


def ended_at(entry):
    """Seconds after its arrival when the client was rid of this request. None: no one knows."""
    return next((entry[k] for k in ("client_left", "done", "closed") if entry[k] is not None), None)


def after(entry, entries):
    """What the client asked next, for a request that got no good answer: the same again, or something new."""
    if entry["done"] is not None and (entry["status"] or 0) < 400 and entry["last_event"] not in FAILED:
        return ""
    base = entry["t"] + (ended_at(entry) or 0)
    known = ended_at(entry) is not None
    for later in entries:
        if later["repeat_of"] == entry["id"] and later["retry"]:
            return "same again" + (" after %.1f s" % max(0, later["t"] - base) if known else "")
    for later in entries:
        if later["id"] > entry["id"] and known and later["t"] >= base - 0.05 and later["path"] == entry["path"]:
            return "new request after %.1f s" % max(0, later["t"] - base)
    return "nothing"


def report(entries):
    def s(value):
        return "-" if value is None else "%.1f" % value

    rows = [("#", "at s", "path", "fault", "status", "upstream first", "client first", "done", "gave up", "silent", "then")]
    for e in entries:
        silent = None if e["client_left"] is None else e["client_left"] - (e["last_byte"] or 0)
        first = e["upstream_first_body"] if e["upstream_first_body"] is not None else e["upstream_first_byte"]
        ours = e["first_body"] if e["first_body"] is not None else e["first_byte"]
        same = "(same as #%s, at the same time) " % e["repeat_of"] if e["concurrent"] else ""
        end = "" if e["end"] in ("done", "client left", "reset") else " (%s)" % (e["end"] or "still open")
        rows.append((str(e["id"]), s(e["t"]), e["path"], e["fault"], str(e["status"] or "-"), s(first), s(ours), s(e["done"]),
                     s(e["client_left"]), s(silent), (same + after(e, entries) + end).strip()))
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
    lines = ["  ".join(cell.ljust(w) for cell, w in zip(row, widths)).rstrip() for row in rows]
    lines += ["", "requests %d, with a fault %d, retries of the same request %d, the same at the same time %d" % (
        len(entries), sum(e["fault"] != "none" for e in entries), sum(e["retry"] > 0 for e in entries),
        sum(e["concurrent"] for e in entries))]
    for kind in KINDS:
        hit = [e for e in entries if e["fault"] == kind]
        left = sorted(e["client_left"] for e in hit if e["client_left"] is not None)
        if not hit or (kind == "none" and not left):
            continue
        line = "%s: %d, client gave up %d" % (kind, len(hit), len(left))
        if left:
            line += " (after %.1f to %.1f s)" % (left[0], left[-1])
        waited = [e for e in hit if e["end"] in ("max hold", "shutdown", None)]
        if waited:
            line += ", still waiting when we ended it %d" % len(waited)
        if kind == "late":
            line += ", waited for the late answer and got it %d" % sum(e["done"] is not None for e in hit)
        lines.append(line)
    return "\n".join(lines)


# the command line

def address(text):
    """HOST:PORT, [IPv6]:PORT or PORT."""
    host, _, port = text.rpartition(":")
    host = host.strip("[]") or "127.0.0.1"
    try:
        host = "127.0.0.1" if host == "localhost" else str(ipaddress.ip_address(host))
        port = int(port)
        if not 0 <= port <= 65535:
            raise ValueError
    except ValueError:
        raise argparse.ArgumentTypeError("give an IP address and a port, like 127.0.0.1:8900")
    return host, port


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    program = "late-click proxy" if sys.argv[0] == "late-click proxy" else "python3 -m lateclick.proxy"  # see cli.py
    if argv[:1] == ["report"]:
        p = argparse.ArgumentParser(prog=program + " report", description="Prints a table of a log of the proxy.")
        p.add_argument("logfile")
        a = p.parse_args(argv[1:])
        try:
            print(report(read_log(a.logfile)))
        except (OSError, ValueError, KeyError, TypeError) as e:
            p.error("cannot read this log: %s" % describe(e))
        return 0
    p = argparse.ArgumentParser(prog=program, description=__doc__.split("\n")[0],
                                epilog="report LOGFILE prints a table of a log.")
    p.add_argument("--version", action="version", version="late-click " + VERSION)
    p.add_argument("--listen", type=address, default=("127.0.0.1", 0), metavar="HOST:PORT",
                   help="where the agent connects (default: a free port on 127.0.0.1)")
    p.add_argument("--upstream", required=True, metavar="URL", help="the real server, usually without /v1")
    p.add_argument("--control-port", type=int, default=0, metavar="PORT", help="on 127.0.0.1 (default: a free port)")
    p.add_argument("--log", metavar="FILE", help="write one JSON line per request to this new file")
    p.add_argument("--max-hold", type=float, default=MAX_HOLD, metavar="S",
                   help="close a request with a fault after S seconds (%d)" % MAX_HOLD)
    p.add_argument("--ca-file", metavar="PEM", help="trust the certificates in this file instead of the system's")
    p.add_argument("--allow-origin", action="append", default=[], metavar="ORIGIN",
                   help="let in requests of this web page, like https://app.example.com; * for any page")
    p.add_argument("--quiet", action="store_true", help="no notes and warnings on stderr")
    f = p.add_argument_group("the fault")
    f.add_argument("--fault", choices=KINDS, dest="kind")
    f.add_argument("--preset", choices=PRESETS, help="a measured fault, see docs/durations.md")
    f.add_argument("--seconds", type=float, help="late 45, slow 1, reset 0, status 0")
    f.add_argument("--after", type=int, help="pass this many matching requests first")
    f.add_argument("--count", type=int, help="then this many get the fault (0: all)")
    f.add_argument("--path", action="append", help="only paths that start like this; can be given more than once")
    f.add_argument("--method", help="only this method (POST); * for any")
    f.add_argument("--events", type=int, help="stall: after this many events (1)")
    f.add_argument("--bytes", type=int, help="stall: after this many bytes of the body; 0: only the headers")
    f.add_argument("--status", type=int, help="status: the HTTP status (503)")
    f.add_argument("--body", help="status: the body")
    f.add_argument("--forward", action="store_const", const=True,
                   help="hang, reset, stall: let the real server do all of the work")
    a = p.parse_args(argv)
    raw = {k: getattr(a, k) for k in ("kind", "preset") + SELECTORS + tuple(OPTIONS) if getattr(a, k) is not None}
    if raw and not (a.kind or a.preset):
        p.error("give --fault or --preset too")
    stop = threading.Event()
    for name in (signal.SIGINT, signal.SIGTERM):
        signal.signal(name, lambda *_: stop.set())
    try:
        proxy = Proxy(a.upstream, a.listen, a.control_port, raw, a.log, a.max_hold, a.ca_file, a.allow_origin, a.quiet)
    except OSError as e:  # a port in use, a log file that cannot be made
        sys.exit("%s: %s%s" % (program, e.strerror or e, ": " + e.filename if e.filename else ""))
    except (ValueError, OverflowError) as e:
        p.error(str(e))
    proxy.start()
    print("proxy    %s -> %s" % (proxy.url, proxy.target.shown))
    print("control  %s" % proxy.control_url)
    print("fault    %s" % json.dumps(proxy.fault), flush=True)
    if not ipaddress.ip_address(proxy.host).is_loopback:
        proxy.note("warning: other computers can reach this proxy, and keys travel to it without encryption")
    stop.wait()
    proxy.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
