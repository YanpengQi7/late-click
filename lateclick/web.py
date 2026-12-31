#!/usr/bin/env python3
"""The fake screen as a real web page, for agents that drive a browser.

The clock, the places and the judging are those of screen.py. The page is a real DOM: a list of rows, or two buttons.

  GET  /page    the page, with nothing loaded from elsewhere. Its content is 640x400 at the top left corner, at the same
                places as in screen.py. The task for the agent is a line of text below that
  GET  /state   what screen.py says, and `dom`: the elements in the order of the document, and `task`
  POST /click   sent by the page's own click handler: {"x", "y", "row" or "button", "time"}; answers with the verdict
  GET  /log     every click so far
  POST /reset   start the clock again, at --start, and forget the clicks

The page asks for /state every 100 ms and changes itself when the server says so. So the page can be up to about 100 ms
behind. In the list a new message is a new element, put in first; the others stay the same elements. In the swap layout
the two buttons trade places on the screen and in the document.

Every click gets a `hit`: target, other or miss. The page says which element was really clicked, and that decides. `place`
is what screen.py says about x and y at the moment the click reached the server. The two differ only if the page was
behind, or if a program clicked an element without the mouse. As in screen.py, a click changes nothing on the page.

--rows alike: every button has the same look and the same accessible name, "Archive"; the sender is elsewhere in the row.
--rows distinct: neighbouring rows and buttons have other colours, and the accessible name holds the sender.
--buttons alike: both blue, and nothing is written at the middle of the button; the word is at its left.

It listens on 127.0.0.1 only.
"""
import argparse
import json
import time
import socketserver
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import serving
from .screen import ARRIVALS, BUTTONS, LAYOUTS, ROW_KINDS, Screen

HOST = "127.0.0.1"
TASKS = {"list": "Archive the message from Alice", "swap": "Click Save"}

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>__TASK__</title><link rel="icon" href="data:,">
<style>
body{margin:0;background:#f5f5f5;font:14px sans-serif}
#content{position:relative;width:640px;height:400px;overflow:hidden}
ul{margin:0;padding:0;list-style:none}
li{position:relative;height:39px;line-height:39px;border-bottom:1px solid #c8c8c8}
li i{position:absolute;left:20px;top:10px;width:20px;height:20px;border-radius:10px;background:#969696}
li i.alice{background:#ffc43d}
li span{position:absolute;left:60px}
button{position:absolute;margin:0;padding:0;border:0;color:#fff;font:inherit;line-height:normal}
li button{left:520px;top:8px;width:100px;height:24px}
#content>button{font-size:20px}
#content>button.alike{text-align:left;padding-left:10px}
#task{margin:10px 20px}
</style></head>
<body><div id="content"></div><p id="task">__TASK__</p>
<script>
const content = document.getElementById('content'), known = new Map(), what = new WeakMap();
let shown = null;
function row(r) {
  const li = document.createElement('li'), face = document.createElement('i'), from = document.createElement('span');
  const button = document.createElement('button');
  if (r.from === 'Alice') face.className = 'alice';
  from.textContent = 'Message from ' + r.from;
  button.textContent = 'Archive';
  if (r.name !== 'Archive') button.setAttribute('aria-label', r.name);
  button.style.background = r.button;
  li.style.background = r.color;
  li.append(face, from, button);
  what.set(li, {row: r.id}); what.set(button, {row: r.id, button: 'Archive'});
  return li;
}
function plain(b) {
  const button = document.createElement('button');
  button.textContent = b.name;
  button.style.background = b.color;
  if (b.alike) button.className = 'alike';
  what.set(button, {button: b.name});
  return button;
}
function draw(s) {
  const key = JSON.stringify(s.dom);
  if (key === shown) return;
  shown = key;
  let parent = content;
  if (s.layout === 'list') parent = content.querySelector('ul') || content.appendChild(document.createElement('ul'));
  const now = new Set(s.dom.map(d => d.key));
  for (const [k, e] of known) if (!now.has(k)) { e.remove(); known.delete(k); }
  s.dom.forEach((d, i) => {
    if (!known.has(d.key)) known.set(d.key, s.layout === 'list' ? row(d) : plain(d));
    const e = known.get(d.key);
    if (parent.children[i] !== e) parent.insertBefore(e, parent.children[i] || null);
    if (d.box) ['left', 'top', 'width', 'height'].forEach((n, j) => { e.style[n] = d.box[j] + 'px'; });
  });
}
addEventListener('click', e => {
  const element = e.target.closest('button, li');
  fetch('/click', {method: 'POST', keepalive: true, body: JSON.stringify({x: e.pageX, y: e.pageY, who: 'page',
    time: Date.now() / 1000, trusted: e.isTrusted, ...(element && what.get(element))})});
}, true);
async function poll() {
  try { draw(await (await fetch('/state')).json()); } catch (e) {}
  setTimeout(poll, 100);
}
draw(__STATE__);
poll();
</script></body></html>
"""


class WebScreen(Screen):
    def __init__(self, period, layout="swap", rows="alike", buttons="distinct", arrivals="once", start=0):
        self.offset = start
        super().__init__(period, layout, rows, buttons, arrivals)

    def reset(self):
        """The clock starts at `start` seconds, not at 0."""
        super().reset()
        with self.lock:
            self.start -= self.offset
            self.started_at -= self.offset

    def state_at(self, t):
        s = super().state_at(t)
        if self.layout == "list":
            dom = [{"key": str(r["id"]), "id": r["id"], "from": r["from"], "color": r["color"], "button": r["button"],
                    "name": "Archive" if self.rows == "alike" else "Archive the message from " + r["from"]}
                   for r in s["rows"]]
        else:
            alike = self.buttons == "alike"
            dom = [{"key": name, "name": name.capitalize(), "box": s[name], "alike": alike,
                    "color": "#465ac8" if alike else color}
                   for name, color in (("save", "#1e9646"), ("delete", "#c82828"))]
            dom.sort(key=lambda b: b["box"][0])  # the left one comes first in the document
        return dict(s, task=TASKS[self.layout], dom=dom)

    def click(self, x, y, who, clicked=None):
        """clicked: what the page says was clicked, {"row": id, "button": "Archive"} or {"button": "Save"}, {} if nothing.
        None if the click does not come from the page; then the place decides."""
        entry = super().click(x, y, who)
        place = {"save": "target", "delete": "other"}.get(entry["hit"], entry["hit"])
        with self.lock:
            entry.update(place=place, hit=place if clicked is None else self.judge(clicked), clicked=clicked)
        return entry

    def judge(self, clicked):
        button = clicked.get("button")
        if self.layout == "list":
            if button != "Archive" or "row" not in clicked:
                return "miss"
            return "target" if clicked["row"] == 0 else "other"
        return {"Save": "target", "Delete": "other"}.get(button, "miss")


def page(screen):
    state = json.dumps(screen.state()).replace("<", "\\u003c")
    return PAGE.replace("__TASK__", TASKS[screen.layout]).replace("__STATE__", state)


def make_server(port, screen):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def reply(self, body, kind="application/json"):
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                self.wfile.write(data)
            except ConnectionError:
                pass  # the browser was closed in the middle of an answer

        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/page":
                self.reply(page(screen).encode(), "text/html; charset=utf-8")
            elif path == "/state":
                self.reply(screen.state())
            elif path == "/log":
                with screen.lock:
                    clicks = [dict(c) for c in screen.clicks]
                self.reply(clicks)
            else:
                self.send_error(404)

        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            if self.path == "/reset":
                screen.reset()
                return self.reply({})
            if self.path != "/click":
                return self.send_error(404)
            try:
                c = json.loads(body)
                x, y, who = int(c["x"]), int(c["y"]), str(c.get("who", ""))
            except (ValueError, KeyError, TypeError):
                return self.send_error(400)
            clicked = {k: c[k] for k in ("row", "button") if k in c}
            entry = screen.click(x, y, who, clicked if who == "page" else None)
            extra = {name: c[key] for name, key in (("page_time", "time"), ("trusted", "trusted")) if key in c}
            with screen.lock:
                entry.update(extra)
                entry = dict(entry)
            self.reply(entry)

    class Server(ThreadingHTTPServer):
        daemon_threads = True

        def server_bind(self):  # HTTPServer would look up the name of the host here, which takes seconds on some machines
            socketserver.TCPServer.server_bind(self)
            self.server_name, self.server_port = self.server_address[:2]

    return Server((HOST, port), Handler)


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--port", type=int, default=0, help="0 takes a free one; the port is printed")
    p.add_argument("--period", type=float, default=15, help="seconds between changes")
    p.add_argument("--layout", choices=LAYOUTS, default="swap")
    p.add_argument("--rows", choices=ROW_KINDS, default="alike", help="list: do rows differ at the click point")
    p.add_argument("--buttons", choices=BUTTONS, default="distinct", help="swap: two colours, or both blue")
    p.add_argument("--arrivals", choices=ARRIVALS, default="once", help="list: one new message, or one every period")
    p.add_argument("--start", type=float, default=0, help="the clock starts at this many seconds, also after /reset")
    a = p.parse_args()
    screen = WebScreen(a.period, a.layout, a.rows, a.buttons, a.arrivals, a.start)
    serving.serve(lambda: make_server(a.port, screen), HOST, a.port)


if __name__ == "__main__":
    main()
