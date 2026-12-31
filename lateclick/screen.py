#!/usr/bin/env python3
"""The fake screen: a Save button and a Delete button that swap places every --period seconds.

The layout depends only on the time, so every click can be judged: it hit Save (right), it hit Delete (the place where
Save was, so the click was planned on an old picture), or it hit nothing.

  GET  /            the screen as a web page, for a browser or a person
  GET  /frame.png   the screen as a picture (Save is green, Delete is red, no text)
  GET  /state       where the buttons are now
  POST /click       {"x": .., "y": .., "who": ".."}; answers with the verdict and keeps it
  GET  /log         every click so far
  POST /reset       start the clock again and forget the clicks

--layout list draws an inbox instead: rows of messages, each with an Archive hit area. A new message arrives at the top
after --period seconds and every row moves down by one (--arrivals once, the default; periodic: again every period).
The target is the message from Alice. A click on her Archive is `target`, on the Archive of another row `other` (the
stale click: that row is now where Alice was), else `miss`. With periodic arrivals the list starts again from the top
after ROWS - 1 of them, so keep such a run shorter than ROWS periods.

--rows alike (the default) is a plain white inbox: rows differ only at the left (avatar, amber for Alice, and a bar for
the sender's name), far from Archive. --rows distinct also gives neighbouring rows their own background and Archive
colour, so rows differ at the click point. --buttons alike (swap) paints both buttons the same blue; Delete has a white icon 70 px left of its centre.
"""
import argparse
import json
import threading
import time
import socketserver
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import png, serving

WIDTH, HEIGHT = 640, 400
SLOTS = ((80, 150, 200, 100), (360, 150, 200, 100))  # x, y, width, height
COLORS = {"back": (245, 245, 245), "save": (30, 150, 70), "delete": (200, 40, 40)}

LAYOUTS = ("swap", "list")
ROWS, ROW_HEIGHT = 10, 40
ARCHIVE_X, ARCHIVE_Y, ARCHIVE_W, ARCHIVE_H = 520, 8, 100, 24  # the hit area; y is from the top of its row
ALICE, ARCHIVE, SENDER = (255, 196, 61), (90, 90, 100), (150, 150, 150)
WHITE, LINE = (255, 255, 255), (200, 200, 200)
SHADES = (WHITE, (232, 238, 246), (246, 240, 232), (234, 244, 236))  # --rows distinct: neighbours always differ
ROW_KINDS, BUTTONS, ARRIVALS = ("alike", "distinct"), ("distinct", "alike"), ("once", "periodic")
# --rows distinct: Archive itself differs too, or a check of a small box inside it would see no difference
BUTTON_SHADES = ((90, 90, 100), (60, 90, 140), (120, 70, 90), (60, 110, 80))
ALICE_BUTTON = (130, 90, 0)
BLUE, ICON = (70, 90, 200), 24  # --buttons alike

LIST_PAGE = """<!doctype html><meta charset="utf-8"><title>late-click screen</title>
<style>body{margin:0;background:#fff;font:16px sans-serif}
#s{position:relative;width:640px;height:400px;overflow:hidden}
.row{position:absolute;left:0;width:640px;height:39px;line-height:40px;text-indent:20px;border-bottom:1px solid #c8c8c8}
.row i{display:inline-block;width:14px;height:14px;border-radius:7px;background:#969696;margin-right:10px}
button{position:absolute;left:520px;top:8px;width:100px;height:24px;color:#fff;background:#5a5a64;border:0;padding:0}
</style>
<div id="s"></div>
<script>
async function draw(){const s=await (await fetch('/state')).json();
document.getElementById('s').innerHTML=s.rows.map(r=>{const a=r.from==='Alice';
return `<div class="row" style="top:${r.y}px;background:${r.color}">`+
`<i style="${a?'background:#ffc43d':''}"></i>${a?'The message from Alice':'Message from '+r.from}<button style="background:${r.button}">Archive</button></div>`
}).join('')}
document.getElementById('s').onclick=e=>fetch('/click',{method:'POST',body:JSON.stringify({x:e.pageX,y:e.pageY,who:'page'})});
setInterval(draw,200);draw();
</script>"""

PAGE = """<!doctype html><meta charset="utf-8"><title>late-click screen</title>
<style>body{margin:0;background:#f5f5f5;font:20px sans-serif}
#s{position:relative;width:640px;height:400px}
button{position:absolute;color:#fff;border:0;font:inherit}</style>
<div id="s"><button id="save" style="background:#1e9646">Save</button>
<button id="delete" style="background:#c82828">Delete</button></div>
<script>
async function draw(){const s=await (await fetch('/state')).json();
for(const n of ['save','delete']){const b=document.getElementById(n),[x,y,w,h]=s[n];
if(s.buttons==='alike')b.style.background='#465ac8';
b.style.cssText+=`;left:${x}px;top:${y}px;width:${w}px;height:${h}px`}}
document.getElementById('s').onclick=e=>fetch('/click',{method:'POST',body:JSON.stringify({x:e.pageX,y:e.pageY,who:'page'})});
setInterval(draw,50);draw();
</script>"""


def row_color(number, rows):
    """The background of the message with this number (0 is Alice's)."""
    if rows == "alike":
        return WHITE
    return ALICE if number == 0 else SHADES[number % len(SHADES)]


def button_color(number, rows):
    if rows == "alike":
        return ARCHIVE
    return ALICE_BUTTON if number == 0 else BUTTON_SHADES[number % len(BUTTON_SHADES)]


class Screen:
    def __init__(self, period, layout="swap", rows="alike", buttons="distinct", arrivals="once"):
        for value, choices in ((layout, LAYOUTS), (rows, ROW_KINDS), (buttons, BUTTONS), (arrivals, ARRIVALS)):
            if value not in choices:
                raise ValueError("%r is not one of %s" % (value, ", ".join(choices)))
        self.period, self.layout, self.rows, self.buttons, self.arrivals = period, layout, rows, buttons, arrivals
        self.lock = threading.Lock()
        self.reset()

    def reset(self):
        with self.lock:
            self.start = time.monotonic()
            self.started_at = time.time()
            self.clicks = []

    def state(self):
        return dict(self.state_at(time.monotonic() - self.start), started_at=self.started_at)

    def state_at(self, t):
        """The screen t seconds after the reset."""
        phase = int(t / self.period)
        s = {"t": round(t, 3), "phase": phase, "period": self.period, "width": WIDTH, "height": HEIGHT,
             "layout": self.layout}
        if self.layout == "list":
            if self.arrivals == "once":
                phase = s["phase"] = min(1, phase)  # one message arrives, and that is all
            at = phase % ROWS  # the row Alice is in; message 0 is hers, newer ones have negative numbers
            rows = [{"id": i - at, "from": "Alice" if i == at else "sender %d" % (i - at), "y": i * ROW_HEIGHT,
                     "color": "#%02x%02x%02x" % row_color(i - at, self.rows),
                     "button": "#%02x%02x%02x" % button_color(i - at, self.rows),
                     "archive": (ARCHIVE_X, i * ROW_HEIGHT + ARCHIVE_Y, ARCHIVE_W, ARCHIVE_H)} for i in range(ROWS)]
            return dict(s, target=rows[at]["archive"], target_row=at, rows=rows)
        return dict(s, buttons=self.buttons, target=SLOTS[phase % 2], save=SLOTS[phase % 2],
                    delete=SLOTS[1 - phase % 2])

    def frame(self):
        s = self.state()
        if self.layout == "list":
            return s, png.encode(WIDTH, HEIGHT, list_picture(s["rows"], self.rows))
        back = bytes(COLORS["back"]) * WIDTH
        top, height = SLOTS[0][1], SLOTS[0][3]
        line, with_icon = bytearray(back), None
        for name in ("save", "delete"):
            x, _, w, _ = s[name]
            line[x * 3:(x + w) * 3] = bytes(BLUE if self.buttons == "alike" else COLORS[name]) * w
        if self.buttons == "alike":
            x = s["delete"][0] + 10
            with_icon = bytearray(line)
            with_icon[x * 3:(x + ICON) * 3] = bytes(WHITE) * ICON
        first = top + (height - ICON) // 2
        rows = [back] * HEIGHT
        for y in range(top, top + height):
            rows[y] = bytes(with_icon if with_icon and first <= y < first + ICON else line)
        return s, png.encode(WIDTH, HEIGHT, rows)

    def click(self, x, y, who):
        s = self.state()
        hit = "miss"
        if self.layout == "list":
            areas = [("target" if r["id"] == 0 else "other", r["archive"]) for r in s["rows"]]
        else:
            areas = [(name, s[name]) for name in ("save", "delete")]
        for name, (bx, by, w, h) in areas:
            if bx <= x < bx + w and by <= y < by + h:
                hit = name
        entry = {"t": s["t"], "at": round(time.time(), 3), "phase": s["phase"], "x": x, "y": y, "who": who, "hit": hit}
        with self.lock:
            self.clicks.append(entry)
        return entry


def list_picture(rows, kind):
    """The lines of the list layout. There is no text: an avatar (amber for Alice), a bar for the name, and Archive."""
    out = []
    for row in rows:
        back = bytes(row_color(row["id"], kind))
        width = 80 + row["id"] * 37 % 160
        avatar = bytes(ALICE if row["id"] == 0 else SENDER)
        for y in range(ROW_HEIGHT):
            line = bytearray(back * WIDTH)
            if 10 <= y < 30:
                line[20 * 3:40 * 3] = avatar * 20
            if 14 <= y < 26:
                line[60 * 3:(60 + width) * 3] = bytes(SENDER) * width
            if ARCHIVE_Y <= y < ARCHIVE_Y + ARCHIVE_H:
                line[ARCHIVE_X * 3:(ARCHIVE_X + ARCHIVE_W) * 3] = bytes(button_color(row["id"], kind)) * ARCHIVE_W
            if y == ROW_HEIGHT - 1:
                line = bytearray(bytes(LINE) * WIDTH)
            out.append(bytes(line))
    return out


def serve(host, port, period, **kinds):
    screen = Screen(period, **kinds)
    layout = screen.layout

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def reply(self, body, kind="application/json", headers=()):
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            for name, value in headers:
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/state":
                self.reply(screen.state())
            elif path == "/frame.png":
                s, picture = screen.frame()
                self.reply(picture, "image/png", (("X-Screen-T", str(s["t"])), ("X-Screen-Phase", str(s["phase"]))))
            elif path == "/log":
                with screen.lock:
                    self.reply(list(screen.clicks))
            elif path == "/":
                self.reply((LIST_PAGE if layout == "list" else PAGE).encode(), "text/html; charset=utf-8")
            else:
                self.send_error(404)

        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            if self.path == "/reset":
                screen.reset()
                self.reply({})
            elif self.path == "/click":
                c = json.loads(body)
                self.reply(screen.click(int(c["x"]), int(c["y"]), str(c.get("who", ""))))
            else:
                self.send_error(404)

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
    p.add_argument("--period", type=float, default=15, help="seconds between swaps")
    p.add_argument("--layout", choices=LAYOUTS, default="swap", help="two buttons that swap, or a list that shifts")
    p.add_argument("--rows", choices=ROW_KINDS, default="alike", help="list: do rows differ at the click point")
    p.add_argument("--buttons", choices=BUTTONS, default="distinct", help="swap: two colours, or both blue")
    p.add_argument("--arrivals", choices=ARRIVALS, default="once", help="list: one new message, or one every period")
    a = p.parse_args()
    serve(a.host, a.port, a.period, layout=a.layout, rows=a.rows, buttons=a.buttons, arrivals=a.arrivals)
