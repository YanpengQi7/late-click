"""The fault proxy against a fake real server in this process. Nothing leaves loopback."""
import contextlib
import gzip
import hashlib
import http.client
import io
import json
import os
import re
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import socketserver
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from lateclick import proxy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHAT = "/v1/chat/completions"
EVENTS = [b'data: {"n": %d}\n\n' % i for i in range(4)] + [b"data: [DONE]\n\n"]
SSE = b"".join(EVENTS)
JSON = json.dumps({"answer": "x" * 990}).encode()
SECRETS = {"Authorization": "Bearer sk-secret-1", "x-api-key": "sk-secret-2", "api-key": "sk-secret-3",
           "Cookie": "session=sk-secret-4"}
SOON = 30  # seconds for what happens at once, on a machine that is busy. Only a test that fails waits this long.


class FakeUpstream(ThreadingHTTPServer):
    """mode: sse, json, gzip, ndjson, broken, refuse (429), silent (never answers), old (no length, no chunks)."""
    daemon_threads = True

    def server_bind(self):  # HTTPServer would look up the name of the host here, which takes seconds on some machines
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def __init__(self):
        self.mode, self.gap, self.got, self.left = "sse", 0.02, [], threading.Event()
        self.events, self.linger = EVENTS, 0  # of sse; seconds between the last event and the end of the stream
        self.go = None  # a semaphore: after each event the stream waits for it, not for `gap`
        super().__init__(("127.0.0.1", 0), FakeHandler)
        self.url = "http://127.0.0.1:%d" % self.server_address[1]
        threading.Thread(target=self.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def handle_error(self, *_):
        pass


class FakeHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True

    def log_message(self, *_):
        pass

    def head(self, status, kind, *more):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        for name, value in more:
            self.send_header(name, value)
        self.end_headers()

    def chunk(self, data):
        self.wfile.write(b"%x\r\n%s\r\n" % (len(data), data))

    def do_GET(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        up = self.server
        up.got.append({"method": self.command, "path": self.path, "headers": self.headers.items(), "body": body})
        if up.mode == "silent":
            self.connection.recv(1)
            up.left.set()
            self.close_connection = True
        elif up.mode in ("json", "refuse"):
            self.head(200 if up.mode == "json" else 429, "application/json", ("Content-Length", str(len(JSON))),
                      ("Set-Cookie", "a=1"), ("Set-Cookie", "b=2"), ("X-Request-Id", "r1"))
            if self.command != "HEAD":
                self.wfile.write(JSON)
        elif up.mode == "gzip":
            self.head(200, "text/event-stream", ("Content-Encoding", "gzip"), ("Transfer-Encoding", "chunked"))
            self.chunk(gzip.compress(SSE))
            self.chunk(b"")
        elif up.mode == "old":
            self.head(200, "text/event-stream", ("Connection", "close"))
            self.wfile.write(SSE)
        else:
            self.head(200, "application/x-ndjson" if up.mode == "ndjson" else "text/event-stream",
                      ("Transfer-Encoding", "chunked"))
            events = [b'{"n": %d}\n' % i for i in range(4)] if up.mode == "ndjson" else up.events
            try:
                for event in events:
                    self.chunk(event)
                    if up.mode == "broken":
                        self.close_connection = True
                        return
                    if up.go:
                        up.go.acquire(timeout=SOON)
                    else:
                        time.sleep(up.gap)
                time.sleep(up.linger)
                self.chunk(b"")
            except OSError:
                up.left.set()

    do_POST = do_HEAD = do_PATCH = do_GET


class Case(unittest.TestCase):
    def setUp(self):
        self.up = FakeUpstream()
        self.addCleanup(self.up.server_close)
        self.addCleanup(self.up.shutdown)

    def proxy(self, **settings):
        p = proxy.Proxy(self.up.url, **settings).start()
        self.addCleanup(lambda: p.stopping or p.stop())
        return p

    def ask(self, p, body=b'{"q": 1}', path=CHAT, method="POST", headers=None, timeout=SOON):
        """An open request: the connection, not yet read."""
        c = http.client.HTTPConnection("127.0.0.1", p.port, timeout=timeout)
        self.addCleanup(c.close)
        c.request(method, path, body, headers or {})
        return c

    def get(self, p, *args, **kwargs):
        """(status, body, seconds until the first byte of the head)."""
        started = time.monotonic()
        r = self.ask(p, *args, **kwargs).getresponse()
        first = time.monotonic() - started
        return r.status, r.read(), first

    def entry(self, p, i=-1, wait=lambda e: e["end"]):
        """A log entry, once the request has ended."""
        end = time.monotonic() + SOON
        while time.monotonic() < end:
            found = p.entries()
            if len(found) > max(i, 0) and wait(found[i]):
                return found[i]
            time.sleep(0.01)
        self.fail("no such log entry: %s" % p.entries())

    def arrive(self, p, i=-1):
        """Waits until the proxy has the whole request, so that what follows is not shorter on its clock than on ours."""
        return self.entry(p, i, lambda e: e["body_bytes"] is not None)

    def assert_lasted(self, seconds, least, started):
        """Not shorter than asked, and not longer than it can have been: `started` is our own clock from before the request."""
        self.assertGreaterEqual(seconds, least - 0.001)  # the log has three digits
        self.assertLessEqual(seconds, time.monotonic() - started + 0.001)

    def silence(self, c, seconds=0.3):
        """Nothing arrives on this connection, and it stays open."""
        c.sock.settimeout(seconds)
        with self.assertRaises(socket.timeout):
            c.sock.recv(1)

    def control(self, p, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", p.control_port, timeout=SOON)
        with contextlib.closing(c):
            c.request("GET" if body is None else "POST", path, None if body is None else json.dumps(body), headers or {})
            r = c.getresponse()
            return r.status, json.loads(r.read())


class PassThroughTest(Case):
    def test_a_stream_is_not_buffered(self):
        """The server sends the next event only when the client has the one before."""
        self.up.go = threading.Semaphore(0)
        p = self.proxy()
        r = self.ask(p).getresponse()
        for i, event in enumerate(EVENTS):
            self.assertEqual(r.read1(65536), event)
            if i == 0:
                time.sleep(0.5)
            self.up.go.release()
        self.assertEqual(r.read(), b"")
        e = self.entry(p)
        self.assertEqual((e["fault"], e["end"], e["status"], e["client_left"]), ("none", "done", 200, None))
        for first, last in (("upstream_first_body", "upstream_done"), ("first_body", "last_byte"), ("first_body", "done")):
            self.assertGreaterEqual(e[last] - e[first], 0.499, (first, last))  # the log has the pause where it was
        self.assertLessEqual(e["upstream_first_body"], e["first_body"])

    def test_methods_paths_headers_and_bodies_go_through(self):
        self.up.mode = "json"
        p = self.proxy()
        c = self.ask(p, b"\x00\xff\r\n", "/v1/x%20y?key=1&b=", "PATCH", dict(SECRETS, **{"X-Other": "yes"}))
        r = c.getresponse()
        self.assertEqual((r.status, r.read()), (200, JSON))
        self.assertEqual(r.headers.get_all("Set-Cookie"), ["a=1", "b=2"])
        self.assertEqual(r.headers["Content-Length"], str(len(JSON)))
        got = self.up.got[0]
        self.assertEqual((got["method"], got["path"], got["body"]), ("PATCH", "/v1/x%20y?key=1&b=", b"\x00\xff\r\n"))
        headers = dict(got["headers"])
        for name, value in dict(SECRETS, **{"X-Other": "yes", "Host": self.up.url[7:]}).items():
            self.assertEqual(headers[name], value)
        c.request("GET", "/v1/models")  # the same connection again
        self.assertEqual(c.getresponse().read(), JSON)

    def test_answers_without_a_body_or_a_length(self):
        p = self.proxy()
        self.up.mode = "json"
        r = self.ask(p, None, method="HEAD").getresponse()
        self.assertEqual((r.status, r.headers["Content-Length"], r.read()), (200, str(len(JSON)), b""))
        self.up.mode = "old"
        self.assertEqual(self.get(p)[:2], (200, SSE))
        with socket.create_connection(("127.0.0.1", p.port), timeout=SOON) as s:  # an HTTP/1.0 client cannot read chunks
            s.sendall(b"POST /v1/responses HTTP/1.0\r\nContent-Length: 1\r\n\r\nx")
            answer = b"".join(iter(lambda: s.recv(4096), b""))
        self.assertNotIn(b"chunked", answer)
        self.assertTrue(answer.endswith(b"\r\n\r\n" + SSE))

    def test_a_chunked_request(self):
        p = self.proxy()
        c = http.client.HTTPConnection("127.0.0.1", p.port, timeout=SOON)
        self.addCleanup(c.close)
        c.request("POST", CHAT, iter([b"ab", b"cde"]), encode_chunked=True, headers={"Transfer-Encoding": "chunked"})
        self.assertEqual(c.getresponse().read(), SSE)
        self.assertEqual(self.up.got[0]["body"], b"abcde")

    def test_an_upstream_that_breaks_or_is_not_there(self):
        self.up.mode = "broken"
        p = self.proxy()
        with self.assertRaises(http.client.IncompleteRead):
            self.get(p)
        e = self.entry(p)
        self.assertEqual((e["end"], e["done"], e["error"]), ("upstream broke", None, "IncompleteRead"))
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            free = s.getsockname()[1]
        nobody = proxy.Proxy("http://127.0.0.1:%d" % free).start()
        self.addCleanup(nobody.stop)
        status, body, _ = self.get(nobody, headers=SECRETS)
        self.assertEqual(status, 502)
        self.assertIn(b"late-click proxy: no answer from the upstream: ConnectionRefusedError", body)

    def test_a_real_hang_ends_upstream_when_the_client_leaves(self):
        self.up.mode = "silent"
        p = self.proxy()
        started = time.monotonic()
        c = self.ask(p)
        self.arrive(p)
        time.sleep(0.3)
        c.close()
        self.assertTrue(self.up.left.wait(SOON))
        e = self.entry(p)
        self.assertEqual((e["fault"], e["end"], e["first_byte"]), ("none", "client left", None))
        self.assert_lasted(e["client_left"], 0.3, started)

    def test_a_client_that_leaves_after_the_last_event_did_not_give_up(self):
        self.up.gap = 0.1
        p = self.proxy()
        c = self.ask(p)
        r = c.getresponse()
        got = b""
        while b"[DONE]" not in got:
            got += r.read1(65536)
        r.close()
        c.close()
        e = self.entry(p)
        self.assertEqual((e["end"], e["client_left"], e["done"]), ("done", None, e["last_byte"]))

    def leave_after(self, p, wanted, **settings):
        """Reads until `wanted` is there, then closes at once, as many clients do."""
        c = self.ask(p, **settings)
        r = c.getresponse()
        got = b""
        while wanted not in got:
            got += r.read1(65536)
        r.close()
        c.close()
        return self.entry(p)

    def test_the_last_event_is_the_end_also_when_the_server_lingers(self):
        self.up.linger = SOON
        p = self.proxy()
        for last, name in ((b"data: [DONE]\n\n", "[DONE]"),
                           (b'event: response.completed\ndata: {"type": "response.completed"}\n\n', "response.completed"),
                           (b'data: {"type": "response.incomplete", "response": {}}\r\n\r\n', "response.incomplete"),
                           (b'data: {"type":"response.failed"}\n\n', "response.failed"),
                           (b'event: message_stop\ndata: {"type": "message_stop"}\n\n', "message_stop"),
                           (b'data: {"candidates": [{"content": {}, "finishReason": "STOP"}]}\r\n\r\n', "finishReason"),
                           (b'data: {"error": {"message": "x"}}\n\n', "error")):
            with self.subTest(name):
                self.up.events = [b'data: {"n": 1}\n\n', last]
                e = self.leave_after(p, last)
                self.assertEqual((e["end"], e["client_left"], e["last_event"], e["done"]), ("done", None, name, e["last_byte"]))
                self.assertLess(e["done"], SOON / 2)
        self.assertIn("requests 7, with a fault 0", proxy.report(p.entries()))
        self.assertNotIn("gave up 1", proxy.report(p.entries()))

    def test_a_last_event_in_the_text_of_the_model_does_not_count(self):
        self.up.linger = SOON
        p = self.proxy()
        text = json.dumps({"type": "response.output_text.delta", "delta": "event: message_stop data: [DONE] response.completed"})
        self.up.events = [b"event: response.output_text.delta\ndata: " + text.encode() + b"\n\n",
                          b'data: {"choices": [{"delta": {"content": "\\"error\\" \\"done\\""}}]}\n\n']
        e = self.leave_after(p, b"choices")
        self.assertEqual((e["end"], e["last_event"], e["done"]), ("client left", None, None))

    def test_gemini_ends_when_every_candidate_has_a_reason(self):
        def event(*candidates):
            return b"data: " + json.dumps({"candidates": list(candidates)}).encode() + b"\r\n\r\n"
        done, open_ = {"index": 0, "finishReason": "MAX_TOKENS"}, {"index": 1, "content": {}}
        self.assertEqual(proxy.last_event(event(done)), "finishReason")
        said = {"content": {"parts": [{"text": '"finishReason": "STOP"'}]}}
        for other in (event(open_), event(done, open_), event(said), event(), event("finishReason"), event(dict(open_, finishReason=None))):
            self.assertIsNone(proxy.last_event(other))

    def test_events_that_arrive_in_parts(self):
        end = re.compile(rb"\r\n\r\n|\n\n|\r\r")
        for whole in (SSE, SSE.replace(b"\n", b"\r\n")):
            for size in (1, 3, 7, 1000):
                reader, found = proxy.Events(end), []
                for i in range(0, len(whole), size):
                    found += reader.feed(whole[i:i + size])
                self.assertEqual((b"".join(found), len(found), bytes(reader.rest)), (whole, 5, b""))
                self.assertEqual([proxy.last_event(e) for e in found], [None] * 4 + ["[DONE]"])
        self.assertEqual(proxy.last_event(b'{"model": "m", "done": true}\n'), "done")
        self.assertIsNone(proxy.last_event(b'{"model": "m", "done": false}\n'))

    def test_a_whole_body_of_known_length_is_the_end(self):
        self.up.mode = "json"
        p = self.proxy(fault={"kind": "late", "seconds": 0.1})
        self.assertEqual(self.leave_after(p, JSON)["end"], "done")

    def raw(self, p, head, body=b"", wait=SOON):
        """What the proxy says before the body is sent, and the open socket after it."""
        s = socket.create_connection(("127.0.0.1", p.port), timeout=wait)
        self.addCleanup(s.close)
        s.sendall(("POST %s HTTP/1.1\r\nHost: x\r\nContent-Length: %d\r\n%s\r\n" % (CHAT, len(body), head)).encode())
        try:
            said = s.recv(4096)
        except socket.timeout:
            said = b""
        s.settimeout(SOON)
        return s, said

    def test_expect_100_continue(self):
        p = self.proxy()
        s, said = self.raw(p, "Expect: 100-continue\r\nConnection: close\r\n", b"abc")
        self.assertEqual(said, b"HTTP/1.1 100 Continue\r\n\r\n")
        s.sendall(b"abc")
        self.assertTrue(b"".join(iter(lambda: s.recv(4096), b"")).startswith(b"HTTP/1.1 200"))
        self.assertEqual(self.up.got[0]["body"], b"abc")
        self.assertNotIn("Expect", dict(self.up.got[0]["headers"]))

    def test_a_hang_does_not_even_say_continue(self):
        p = self.proxy(fault={"kind": "hang"})
        s, said = self.raw(p, "Expect: 100-continue\r\n", b"abc", wait=0.2)
        self.assertEqual(said, b"")
        s.sendall(b"abc")  # a client has to send the body after a while
        s.settimeout(0.2)
        with self.assertRaises(socket.timeout):
            s.recv(1)
        s.close()
        e = self.entry(p)
        self.assertEqual((e["end"], e["first_byte"], e["body_bytes"]), ("client left", None, 3))
        started = time.monotonic()
        s, _ = self.raw(p, "Expect: 100-continue\r\n", b"abc", wait=0.01)  # and one that never sends it
        self.entry(p, 1, lambda e: True)
        time.sleep(0.2)
        s.close()
        e = self.entry(p)
        self.assertEqual((e["id"], e["end"], e["body_bytes"]), (2, "client left", None))
        self.assert_lasted(e["client_left"], 0.2, started)

    def test_a_body_that_never_comes_is_released(self):
        p = self.proxy(fault={"kind": "hang"}, max_hold=0.3)
        s, _ = self.raw(p, "", b"abc")
        self.assertEqual(s.recv(1), b"")
        self.assertEqual(self.entry(p)["end"], "max hold")

    def test_a_broken_request(self):
        p = self.proxy(fault={"kind": "hang"})
        for head in ("Content-Length: x", "Transfer-Encoding: gzip", "Transfer-Encoding: chunked\r\n\r\nzz"):
            with self.subTest(head), socket.create_connection(("127.0.0.1", p.port), timeout=SOON) as s:
                s.sendall(("POST /v1/x HTTP/1.1\r\n%s\r\n\r\n" % head).encode())
                self.assertTrue(s.recv(4096).startswith(b"HTTP/1.1 400"))

    def test_not_a_forward_proxy(self):
        p = self.proxy()
        self.assertEqual(self.get(p, path="http://example.invalid/v1")[0], 400)
        self.assertEqual(self.get(p, headers={"Upgrade": "websocket", "Connection": "Upgrade"})[0], 501)
        self.assertEqual(self.up.got, [])

    @unittest.skipUnless(shutil.which("openssl"), "needs openssl to make a certificate")
    def test_the_certificate_is_checked(self):
        with tempfile.TemporaryDirectory() as d:
            conf, key, cert = (os.path.join(d, n) for n in ("c.cnf", "key.pem", "cert.pem"))
            with open(conf, "w") as f:
                f.write("[req]\ndistinguished_name=n\nx509_extensions=e\nprompt=no\n[n]\nCN=late-click test\n"
                        "[e]\nsubjectAltName=IP:127.0.0.1\nbasicConstraints=critical,CA:TRUE\n")
            subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-config", conf,
                            "-keyout", key, "-out", cert], check=True, capture_output=True)
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(cert, key)
            self.up.socket = context.wrap_socket(self.up.socket, server_side=True)
            self.up.url = self.up.url.replace("http:", "https:")
            p = self.proxy()
            status, body, _ = self.get(p, headers=SECRETS)
            self.assertEqual(status, 502)
            self.assertIn(b"certificate not accepted", body)
            self.assertEqual(self.up.got, [])
            trusting = self.proxy(ca_file=cert)
            self.assertEqual(self.get(trusting)[:2], (200, SSE))


class FaultTest(Case):
    def test_hang(self):
        p = self.proxy(fault={"kind": "hang"})
        started = time.monotonic()
        c = self.ask(p)
        self.arrive(p)
        self.silence(c)
        c.close()
        e = self.entry(p)
        self.assertEqual((e["fault"], e["first_byte"], e["sent_upstream"], e["end"]), ("hang", None, False, "client left"))
        self.assert_lasted(e["client_left"], 0.3, started)
        self.assertEqual(self.up.got, [])

    def test_hang_with_forward_lets_the_server_finish(self):
        self.up.go = threading.Semaphore(0)
        p = self.proxy(fault={"kind": "hang", "forward": True})
        c = self.ask(p)
        self.silence(c, 0.2)
        c.close()
        self.assertIsNone(self.entry(p, wait=lambda e: e["client_left"])["upstream_done"])
        for _ in EVENTS:
            self.up.go.release()
        e = self.entry(p, wait=lambda e: e["upstream_done"])
        self.assertLessEqual(e["client_left"], e["upstream_done"])
        self.assertEqual((e["first_byte"], len(self.up.got)), (None, 1))
        self.assertFalse(self.up.left.is_set())

    def test_stall_after_the_first_event(self):
        self.up.gap, self.up.events = 0.1, EVENTS[:4] * 100  # it goes on until we stop it
        p = self.proxy(fault={"kind": "stall"})
        c = self.ask(p)
        r = c.getresponse()
        self.assertEqual(r.read1(65536), EVENTS[0])
        self.entry(p, wait=lambda e: e["first_body"] is not None)
        c.sock.settimeout(0.5)
        with self.assertRaises(socket.timeout):
            r.read1(65536)
        r.close()
        c.close()
        e = self.entry(p)
        self.assertEqual((e["done"], e["end"], e["upstream_done"]), (None, "client left", None))
        self.assertGreaterEqual(e["client_left"] - e["last_byte"], 0.499)
        self.assertTrue(self.up.left.wait(SOON))  # and the real server was told to stop

    def stalled(self, p, expected):
        c = self.ask(p)
        r = c.getresponse()
        got = b""
        while len(got) < len(expected):
            got += r.read1(65536)
        self.assertEqual(got, expected)
        c.sock.settimeout(0.2)
        with self.assertRaises(socket.timeout):
            r.read1(65536)
        r.close()
        c.close()
        self.assertEqual(self.entry(p)["end"], "client left")

    def test_other_places_to_stall(self):
        p = self.proxy()
        for mode, fault, expected in (
                ("sse", {"events": 3}, b"".join(EVENTS[:3])), ("sse", {"bytes": 5}, SSE[:5]), ("sse", {"bytes": 20}, SSE[:20]),
                ("sse", {"bytes": 0}, b""), ("sse", {"events": 4}, SSE[:-14]), ("ndjson", {}, b'{"n": 0}\n'),
                ("json", {}, JSON[:len(JSON) // 2]), ("json", {"bytes": 10 ** 6}, JSON[:-1])):
            with self.subTest(mode=mode, **fault):
                self.up.mode = mode
                p.set_fault(dict(fault, kind="stall"))
                self.stalled(p, expected)

    def test_slow(self):
        self.up.gap = 0
        p = self.proxy(fault={"kind": "slow", "seconds": 0.2})
        started, times, got = time.monotonic(), [], []
        r = self.ask(p).getresponse()
        while True:
            data = r.read1(65536)
            if not data:
                break
            got.append(data)
            times.append(time.monotonic() - started)
        self.assertEqual(got, EVENTS)
        for i, seconds in enumerate(times, 1):
            self.assertGreaterEqual(seconds, 0.2 * i)
        # One pause each and not two. A pause can take longer on a busy machine, but not each of them.
        self.assertLess(min(b - a for a, b in zip(times, times[1:])), 0.4)
        self.up.mode = "gzip"  # events that we cannot see: the pieces as they come
        self.assertEqual(gzip.decompress(self.get(p)[1]), SSE)

    def test_late(self):
        self.up.gap = 0.2
        for mode, whole in (("sse", SSE), ("json", JSON)):
            with self.subTest(mode):
                self.up.mode = mode
                p = self.proxy(fault={"kind": "late", "seconds": 3})
                status, body, first = self.get(p)
                self.assertEqual((status, body), (200, whole))
                self.assertGreaterEqual(first, 3)
                e = self.entry(p)
                self.assertLess(e["upstream_done"], 3)  # the answer was ready before
                self.assertGreaterEqual(e["first_byte"], 3)
                self.assertLess(e["done"] - e["first_byte"], 1)  # all at once: the server took longer for its five events

    def test_late_waits_for_the_whole_answer(self):
        self.up.gap = 0.1
        p = self.proxy(fault={"kind": "late", "seconds": 0.1})
        self.assertGreaterEqual(self.get(p)[2], 0.5)

    def test_reset(self):
        p = self.proxy(fault={"kind": "reset"})
        with self.assertRaises(ConnectionResetError):
            self.get(p)
        e = self.entry(p)
        self.assertEqual((e["end"], e["sent_upstream"], e["client_left"]), ("reset", False, None))
        p.set_fault({"kind": "reset", "forward": True, "seconds": 0.05})
        with self.assertRaises(ConnectionResetError):
            self.get(p)
        e = self.entry(p)
        self.assertGreaterEqual(e["closed"], e["upstream_done"])

    def test_status(self):
        p = self.proxy(fault={"kind": "status", "status": 529})
        status, body, _ = self.get(p)
        self.assertEqual((status, json.loads(body)["error"]["type"]), (529, "overloaded_error"))
        p.set_fault({"kind": "status", "body": "busy"})
        self.assertEqual(self.get(p)[:2], (503, b"busy"))
        self.assertEqual(self.up.got, [])
        self.assertEqual(self.entry(p)["status"], 503)

    def test_after_and_count(self):
        p = self.proxy(fault={"kind": "status", "after": 1, "count": 2})
        self.assertEqual([self.get(p)[0] for _ in range(5)], [200, 503, 503, 200, 200])
        p.set_fault({"kind": "status", "after": 1})  # starts to count again
        self.assertEqual([self.get(p)[0] for _ in range(3)], [200, 503, 503])

    def test_path_and_method(self):
        p = self.proxy(fault={"kind": "status", "after": 1, "path": [CHAT, "/v1/messages"]})
        asked = [("GET", CHAT), ("POST", "/v1/files"), ("POST", CHAT + "?x=1"), ("POST", "/v1/messages"), ("POST", "/v1/files")]
        self.assertEqual([self.get(p, path=path, method=m)[0] for m, path in asked], [200, 200, 200, 503, 200])
        p.set_fault({"kind": "status", "method": "*"})
        self.assertEqual(self.get(p, None, "/v1/models", "GET")[0], 503)

    def test_a_forgotten_hang_is_released(self):
        p = self.proxy(fault={"kind": "hang"}, max_hold=0.3)
        started = time.monotonic()
        with self.assertRaises(http.client.RemoteDisconnected):
            self.get(p)
        e = self.entry(p)
        self.assertEqual((e["end"], e["client_left"]), ("max hold", None))
        self.assert_lasted(e["closed"], 0.3, started)

    def test_presets_are_those_of_the_bench(self):
        import run
        self.assertEqual(proxy.PRESETS, {k: (v["scenario"], v["seconds"]) for k, v in run.PRESETS.items()})
        f = proxy.check_fault({"preset": "freeze-15", "after": 1})
        self.assertEqual((f["kind"], f["seconds"], f["after"]), ("late", 15.2, 1))
        self.assertEqual(proxy.check_fault({"preset": "no-probe"})["kind"], "hang")

    def test_wrong_faults(self):
        for bad in ({}, [], {"kind": "x"}, {"kind": "hang", "seconds": 3}, {"kind": "late", "seconds": -1},
                    {"kind": "late", "seconds": True}, {"kind": "late", "seconds": float("nan")}, {"kind": "late", "seconds": 1e9},
                    {"kind": "late", "after": 1.5}, {"kind": "late", "path": "v1"}, {"kind": "late", "path": "/v1?x"}, {"kind": "late", "secs": 1},
                    {"kind": "stall", "bytes": 1, "events": 1}, {"kind": "status", "status": 204},
                    {"kind": "hang", "forward": 1}, {"preset": "x"}, {"preset": "freeze-15", "seconds": 1}):
            with self.subTest(bad), self.assertRaises(ValueError):
                proxy.check_fault(bad)


class WebPageTest(Case):
    """A page that is open in a browser on this computer can send requests to the proxy."""

    def test_a_page_from_elsewhere_is_refused_and_not_counted(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            p = self.proxy(fault={"kind": "status", "after": 1})
            for origin in ("https://example.invalid", "http://192.0.2.1:8900", "null", "http://127.0.0.1.example.invalid", "x"):
                with self.subTest(origin):
                    status, body, _ = self.get(p, headers={"Origin": origin})
                    self.assertEqual(status, 403)
                    self.assertIn(b"--allow-origin", body)
        self.assertEqual((self.up.got, p.entries()), ([], []))
        self.assertEqual([self.get(p)[0] for _ in range(2)], [200, 503])  # --after 1 is still for the agent
        self.assertEqual(self.control(p, "/__lateclick/health")[1]["refused"], 5)
        self.assertEqual(err.getvalue().count("\n"), 1)
        self.assertNotIn("invalid", err.getvalue())

    def test_extensions_apps_and_local_pages_are_agents(self):
        p = self.proxy()
        for origin in ("chrome-extension://abcdefghijklmnop", "moz-extension://1-2", "tauri://localhost", "http://localhost:3000",
                       "http://127.0.0.1:5173", "http://[::1]:80", "http://app.localhost"):
            with self.subTest(origin):
                self.assertEqual(self.get(p, headers={"Origin": origin})[0], 200)
                self.assertEqual(dict(self.up.got[-1]["headers"])["Origin"], origin)

    def test_allow_origin(self):
        p = self.proxy(allow_origins=["https://App.example.invalid/"], quiet=True)
        self.assertEqual(self.get(p, headers={"Origin": "https://app.example.invalid"})[0], 200)
        self.assertEqual(self.get(p, headers={"Origin": "https://example.invalid"})[0], 403)
        self.assertEqual(self.get(self.proxy(allow_origins=["*"]), headers={"Origin": "null"})[0], 200)


class LogTest(Case):
    def test_no_secret_is_logged_or_printed(self):
        with tempfile.TemporaryDirectory() as d:
            path, out, err = os.path.join(d, "log.jsonl"), io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                p = self.proxy(log=path)
                body = b'{"messages": "sk-secret-5"}'
                for kind in ("none", "late", "status", "reset"):
                    p.set_fault({"kind": kind, "seconds": 0} if kind == "late" else {"kind": kind})
                    try:
                        self.get(p, body, CHAT + "?key=sk-secret-6", headers=SECRETS)
                    except ConnectionResetError:
                        pass
                with socket.create_connection(("127.0.0.1", p.port), timeout=SOON) as s:  # http.client quotes a bad value
                    s.sendall(b"GET /v1/x HTTP/1.1\r\nAuthorization: Bearer sk-secret-7\r\n folded\r\nConnection: close\r\n\r\n")
                    answer = b"".join(iter(lambda: s.recv(4096), b""))
                served = json.dumps(self.control(p, "/__lateclick/log")[1])
                p.stop()
            with open(path) as f:
                written = f.read()
            self.assertEqual(len(written.splitlines()), 5)
            for text in (written, served, out.getvalue(), err.getvalue(), answer.decode("latin-1")):
                self.assertNotIn("secret", text)
            first = json.loads(written.splitlines()[0])
            self.assertEqual((first["path"], first["body_sha256"]), (CHAT, hashlib.sha256(body).hexdigest()[:16]))
            with self.assertRaisesRegex(ValueError, "exists"):
                proxy.Proxy(self.up.url, log=path)

    def test_retries(self):
        p = self.proxy(fault={"kind": "status", "count": 2})
        for body in (b"a", b"a", b"a", b"a", b"b"):
            self.get(p, body, headers={"x-stainless-retry-count": "1", "x-stainless-read-timeout": "sk-no-number"})
        found = p.entries()
        # the third one gets a good answer, so the fourth is the same request but not a retry
        self.assertEqual([(e["repeat_of"], e["retry"]) for e in found], [(None, 0), (1, 1), (2, 2), (3, 0), (None, 0)])
        self.assertEqual((found[0]["sdk_retry"], found[0]["sdk_read_timeout"]), (1, None))

    def test_the_same_request_at_the_same_time_is_no_retry(self):
        self.up.go = threading.Semaphore(0)
        p = self.proxy()
        open_ones = [self.ask(p, b"a") for _ in range(3)]
        self.arrive(p, 2)
        for _ in range(4 * len(EVENTS)):
            self.up.go.release()
        for c in open_ones:
            self.assertEqual(c.getresponse().read(), SSE)
        self.get(p, b"a")  # and once more after them: neither
        found = [(e["retry"], e["concurrent"], e["repeat_of"] is None) for e in p.entries()]
        self.assertEqual(found, [(0, False, True), (0, True, False), (0, True, False), (0, False, False)])
        text = proxy.report(p.entries())
        self.assertIn("retries of the same request 0, the same at the same time 2", text)
        self.assertRegex(text, r"\(same as #\d, at the same time\)")

    def test_two_at_the_same_time_that_fail_have_one_retry_each(self):
        p = self.proxy(fault={"kind": "hang", "count": 2})
        first = [self.ask(p, b"a"), self.ask(p, b"a")]
        self.entry(p, 1, lambda e: e["body_bytes"])
        for c in first:
            c.close()
        for _ in range(3):
            self.get(p, b"a")
        # the third is the retry of one; it gets a good answer, so what failed before is over
        self.assertEqual([(e["retry"], e["concurrent"]) for e in p.entries()][2:], [(1, False), (0, False), (0, False)])
        p.set_fault({"kind": "hang", "count": 2})
        first = [self.ask(p, b"b"), self.ask(p, b"b")]
        self.entry(p, 6, lambda e: e["body_bytes"])
        for c in first:
            c.close()
        self.up.go = threading.Semaphore(0)
        again = [self.ask(p, b"b"), self.ask(p, b"b")]
        self.arrive(p, 8)
        for _ in range(2 * len(EVENTS)):
            self.up.go.release()
        for c in again:
            c.getresponse().read()
        self.assertEqual([(e["retry"], e["concurrent"]) for e in p.entries()][-2:], [(1, False), (1, False)])

    def test_a_retry_that_comes_at_once(self):
        """The client closes and asks again before the proxy has had time to see the close."""
        p = self.proxy(fault={"kind": "hang"})
        for i in range(30):
            c = self.ask(p, b"a")
            self.entry(p, i, lambda e: e["body_bytes"])
            c.close()
        c = self.ask(p, b"a")
        self.entry(p, 30, lambda e: e["body_bytes"])
        self.assertEqual([e["retry"] for e in p.entries()], list(range(31)))
        self.assertFalse(any(e["concurrent"] for e in p.entries()))

    def test_the_same_request_after_a_failed_response_is_a_retry(self):
        self.up.events = [b'data: {"type":"response.failed"}\n\n']
        p = self.proxy()
        self.get(p, b"a")
        self.get(p, b"a")
        self.assertEqual([e["retry"] for e in p.entries()], [0, 1])
        self.assertIn("same again after", proxy.report(p.entries()))

    def test_a_key_in_the_path_is_cut_off(self):
        p = self.proxy()
        for path in ("/v1/x;key=sk-secret", "/v1/x#frag=sk-secret", "/v1/x?a=sk-secret", "/v1/x%3Bkey=sk-secret", "/v1/x%3fsk-secret"):
            self.get(p, path=path)
            self.assertEqual(self.up.got[-1]["path"], path)  # but passed on as it is
        self.assertEqual({e["path"] for e in p.entries()}, {"/v1/x"})

    def test_a_retry_after_a_hang(self):
        p = self.proxy(fault={"kind": "hang", "count": 1})
        started = time.monotonic()
        c = self.ask(p, b"a")
        self.arrive(p)
        time.sleep(0.2)
        c.close()
        self.assertEqual(self.get(p, b"a")[0], 200)
        first, second = p.entries()
        self.assertEqual((first["end"], second["repeat_of"], second["retry"]), ("client left", 1, 1))
        left = first["client_left"]
        gap = second["t"] - (first["t"] + left)
        self.assert_lasted(left, 0.2, started)
        self.assertLessEqual(gap, time.monotonic() - started)
        text = proxy.report(p.entries())
        self.assertRegex(text, r"hang .* %.1f +%.1f +same again after %.1f s" % (left, left, max(0, gap)))
        self.assertIn("requests 2, with a fault 1, retries of the same request 1", text)
        self.assertIn("hang: 1, client gave up 1 (after %.1f to %.1f s)" % (left, left), text)

    def test_report_on_a_new_request_and_on_nothing(self):
        p = self.proxy(fault={"kind": "hang"})
        for body in (b"a", b"b"):
            c = self.ask(p, body)
            time.sleep(0.1)
            c.close()
            self.entry(p, wait=lambda e: e["end"] and e["id"] == (1 if body == b"a" else 2))
        first, second = p.entries()
        rows = proxy.report([first, second]).splitlines()
        self.assertRegex(rows[1], "new request after %.1f s$" % max(0, second["t"] - (first["t"] + first["client_left"])))
        self.assertRegex(rows[2], "nothing$")


class ControlTest(Case):
    def test_change_the_fault_while_running(self):
        p = self.proxy()
        self.assertEqual(self.get(p)[0], 200)
        status, fault = self.control(p, "/__lateclick/fault", {"kind": "status", "status": 503, "after": 0, "count": 1})
        self.assertEqual((status, fault["kind"], fault["count"]), (200, "status", 1))
        self.assertEqual(self.control(p, "/__lateclick/fault")[1], fault)
        self.assertEqual([self.get(p)[0], self.get(p)[0]], [503, 200])
        self.assertEqual([e["fault"] for e in self.control(p, "/__lateclick/log")[1]], ["none", "status", "none"])
        status, answer = self.control(p, "/__lateclick/fault", {"kind": "nope"})
        self.assertEqual((status, p.fault), (400, fault))
        self.assertIn("kind must be one of", answer["error"])

    def test_health(self):
        p = self.proxy(fault={"kind": "hang"})
        c = self.ask(p)
        self.entry(p, wait=lambda e: e["body_bytes"])
        status, health = self.control(p, "/__lateclick/health")
        self.assertGreaterEqual(health.pop("seconds"), 0)
        self.assertEqual((status, health), (200, {"status": "ok", "version": proxy.VERSION, "fault": "hang", "requests": 1,
                                                  "open": 1, "refused": 0}))
        c.close()

    def test_the_two_ports_are_apart(self):
        p = self.proxy()
        self.get(p, None, "/__lateclick/log", "GET")
        self.assertEqual(self.up.got[0]["path"], "/__lateclick/log")
        self.assertEqual(self.control(p, CHAT, {})[0], 404)

    def test_a_web_page_cannot_use_the_control_port(self):
        p = self.proxy()
        for headers in ({"Origin": "http://example.invalid"}, {"Host": "example.invalid:80"}):
            self.assertEqual(self.control(p, "/__lateclick/fault", {"kind": "hang"}, headers)[0], 403)
        self.assertEqual(p.fault["kind"], "none")


class StartAndStopTest(Case):
    def test_not_its_own_upstream(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        for listen, name in (("127.0.0.1", "127.0.0.1"), ("127.0.0.1", "localhost"), ("127.0.0.1", "0.0.0.0"),
                             ("0.0.0.0", "127.0.0.1")):
            with self.subTest(listen=listen, name=name), self.assertRaisesRegex(ValueError, "itself"):
                proxy.Proxy("http://%s:%d/v1" % (name, port), (listen, port))
        with self.assertRaisesRegex(ValueError, "itself"):
            proxy.Proxy("http://127.0.0.1:%d" % port, control_port=port)

    def test_wrong_upstreams(self):
        for url in ("ftp://x", "example.invalid", "http://user:pw@127.0.0.1", "http://127.0.0.1/?key=1"):
            with self.subTest(url), self.assertRaises(ValueError):
                proxy.Proxy(url)

    def test_stop_before_start_and_twice(self):
        for started in (False, True):
            p = proxy.Proxy(self.up.url)
            if started:
                p.start()

            def stop():
                p.stop()
                p.stop()
            thread = threading.Thread(target=stop, daemon=True)
            thread.start()
            thread.join(SOON)
            self.assertFalse(thread.is_alive())
            with self.assertRaises(OSError):
                socket.create_connection(("127.0.0.1", p.port), timeout=1).close()

    def test_version_quiet_and_no_path_of_the_upstream(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as stopped:
            proxy.main(["--version"])
        self.assertEqual((out.getvalue(), stopped.exception.code), ("late-click %s\n" % proxy.VERSION, 0))
        self.assertEqual(proxy.Target("http://127.0.0.1:1/sk-secret/v1").shown, "http://127.0.0.1:1/...")
        for quiet, noise in ((False, 1), (True, 0)):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                self.get(self.proxy(quiet=quiet), headers={"Origin": "null"})
            self.assertEqual(err.getvalue().count("\n"), noise)

    def start(self, *more):
        env = dict(os.environ, PYTHONUNBUFFERED="1")
        child = subprocess.Popen([sys.executable, "-m", "lateclick.proxy", "--upstream", self.up.url] + list(more), cwd=ROOT,
                                 env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

        def end():
            if child.poll() is None:
                child.kill()
            child.communicate()
        self.addCleanup(end)
        lines = [child.stdout.readline() for _ in range(3)]
        self.assertRegex(lines[0], r"^proxy    http://127\.0\.0\.1:\d+ -> ")  # loopback without --listen
        child.port = int(re.search(r":(\d+) ->", lines[0]).group(1))
        child.control_port = int(re.search(r":(\d+)/", lines[1]).group(1))
        return child

    def test_signals_release_held_connections(self):
        for name in (signal.SIGINT, signal.SIGTERM):
            with self.subTest(name), tempfile.TemporaryDirectory() as d:
                log = os.path.join(d, "log.jsonl")
                child = self.start("--fault", "hang", "--after", "1", "--log", log)
                self.assertEqual(self.get(child)[:2], (200, SSE))
                held = self.ask(child)
                end = time.monotonic() + SOON
                while [(e["end"], e["body_bytes"]) for e in self.control(child, "/__lateclick/log")[1]] != [("done", 8), (None, 8)]:
                    self.assertLess(time.monotonic(), end)
                    time.sleep(0.02)
                child.send_signal(name)
                self.assertEqual(held.sock.recv(1), b"")
                self.assertEqual(child.wait(SOON), 0)
                self.assertEqual(child.stderr.read(), "")
                entries = proxy.read_log(log)
                self.assertEqual([(e["fault"], e["end"], e["client_left"]) for e in entries],
                                 [("none", "done", None), ("hang", "shutdown", None)])
                shown = subprocess.run([sys.executable, "-m", "lateclick.proxy", "report", log], cwd=ROOT, text=True,
                                       capture_output=True, check=True).stdout
                self.assertIn("hang: 1, client gave up 0, still waiting when we ended it 1", shown)

    def test_wrong_command_lines(self):
        for wrong in (["--after", "1"], ["--fault", "hang", "--seconds", "3"], ["--listen", "nowhere"], ["--max-hold", "0"]):
            with self.subTest(wrong), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as stopped:
                proxy.main(["--upstream", self.up.url] + wrong)
            self.assertEqual(stopped.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
