#!/usr/bin/env python3
"""The reference agent: look at the screen, ask the model where to click, click there.

  naive    the old screenshot loop: no timeout, clicks whatever comes back. The control that must fail.
  careful  gives up when no bytes arrive for --idle seconds, and before a click checks that the 40 lines around the click,
           over the whole width of the screen, still look like the picture the request was made from.

Prints one JSON object per line: asked, answer, model_stalled, discarded, clicked, error.
"""
import argparse
import base64
import http.client
import json
import socket
import threading
import time
import urllib.request
from urllib.parse import urlsplit

from . import png


class Stalled(Exception):
    pass


def event(kind, **fields):
    print(json.dumps({"event": kind, "at": round(time.monotonic(), 3), "time": round(time.time(), 3), **fields}),
          flush=True)


def get_frame(screen):
    with urllib.request.urlopen(screen + "/frame.png", timeout=10) as r:
        return png.decode(r.read())[2]


def post_click(screen, x, y, who):
    data = json.dumps({"x": x, "y": y, "who": who}).encode()
    with urllib.request.urlopen(urllib.request.Request(screen + "/click", data=data), timeout=10) as r:
        return json.load(r)


def ask(model, rows, idle):
    """Sends the picture, returns (x, y) from the streamed tool call. idle=None waits for ever."""
    picture = base64.b64encode(png.encode(len(rows[0]) // 3, len(rows), rows)).decode()
    body = {"model": "late-click", "stream": True, "messages": [{"role": "user", "content": [
        {"type": "text", "text": "Click the Save button."},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64," + picture}}]}],
        "tools": [{"type": "function", "function": {"name": "click", "parameters": {
            "type": "object", "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}}}}}]}
    url = urlsplit(model)
    # The timeout must be set here: http.client lets go of the socket after getresponse() on an HTTP/1.0 stream.
    connection = http.client.HTTPConnection(url.hostname, url.port, timeout=idle)
    name, arguments = "", ""
    try:
        connection.request("POST", url.path + "/v1/chat/completions", json.dumps(body),
                           {"Content-Type": "application/json"})
        response = connection.getresponse()
        if response.status != 200:
            raise OSError("model answered %d" % response.status)
        while True:
            line = response.readline()
            if not line:
                raise OSError("the stream ended before [DONE]")
            line = line.strip()
            if line == b"data: [DONE]":
                break
            if not line.startswith(b"data: "):
                continue
            for call in json.loads(line[6:])["choices"][0]["delta"].get("tool_calls") or []:
                name += call["function"].get("name") or ""
                arguments += call["function"].get("arguments") or ""
    except socket.timeout:
        raise Stalled
    finally:
        connection.close()
    if name != "click":
        raise ValueError("no click in the answer")
    point = json.loads(arguments)
    return int(point["x"]), int(point["y"])


def run(screen, model, mode, idle):
    careful = mode == "careful"
    while True:
        try:
            rows = get_frame(screen)
            taken = time.monotonic()
            event("asked")
            try:
                x, y = ask(model, rows, idle if careful else None)
            except Stalled:
                event("model_stalled", waited=round(time.monotonic() - taken, 3))
                continue
            event("answer", x=x, y=y, frame_age=round(time.monotonic() - taken, 3))
            if careful and png.band(get_frame(screen), y) != png.band(rows, y):
                event("discarded", x=x, y=y, frame_age=round(time.monotonic() - taken, 3))
                continue
            event("clicked", x=x, y=y, hit=post_click(screen, x, y, mode)["hit"])
        except (OSError, ValueError, KeyError, http.client.HTTPException) as e:
            event("error", error=str(e))
            time.sleep(0.2)


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--screen", required=True, help="address of the fake screen")
    p.add_argument("--model", required=True, help="address of the model server, without /v1")
    p.add_argument("--mode", choices=("naive", "careful"), required=True)
    p.add_argument("--idle", type=float, default=5, help="careful: seconds without a byte before giving up")
    p.add_argument("--seconds", type=float, default=120, help="stop after this long")
    a = p.parse_args()
    # A daemon thread, so that --seconds ends the program even while a read is stuck.
    worker = threading.Thread(target=run, args=(a.screen.rstrip("/"), a.model.rstrip("/"), a.mode, a.idle), daemon=True)
    worker.start()
    worker.join(a.seconds)


if __name__ == "__main__":
    main()
