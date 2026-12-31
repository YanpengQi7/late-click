#!/usr/bin/env python3
"""Stands in for Freefall's Mac app: shows Freefall's brain the fake screen and does what the brain asks on it.

`freefall serve` is only the brain. It talks to a client over a WebSocket. This client sends the fake screen as JPEG,
turns `click` lines into POSTs to the fake screen, and remembers which keys are held. It never touches the real screen,
mouse or keyboard. Runs under the Python of agents/venv-freefall (needs websockets and Pillow); run.py starts it.

Two things the Mac app does and this copies:
  - it lets go of every held key when the brain's label becomes Paused or Listening;
  - Stop (Esc twice) lets go of held keys first and then tells the brain.

One thing it replaces: the app asks a person before some clicks. Here the answer is always yes, at once. Each time is
logged as `confirmed`.

Prints one JSON object per line. `at` is time.time(), like `at` in the log of model.py, so the two can be compared:
  session, task_sent, label, answer (the brain is about to act), confirmed, clicked, held, let_go, refused (the brain
  took a line back), blocked, unsupported, say, error, stop_sent, task_ended, gave_up
"""
import argparse
import asyncio
import io
import json
import struct
import time
import urllib.request

from PIL import Image
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

HEADER = struct.Struct(">BdI")  # kind (1 = screen), time, number
FRAME_SECONDS = 0.1  # how often the fake screen is read
HEARTBEAT = 1.0  # a picture goes out at least this often, also when nothing changed
JPEG_QUALITY = 70  # Freefall's own default
END_SECONDS = 1.0  # how long to listen on after the task ended, for the last label
RESTING = ("Paused", "Listening")


def event(kind, **fields):
    print(json.dumps({"event": kind, "at": round(time.time(), 3), **fields}), flush=True)


def key_of(words):
    """The name of what `hold ...` or `release ...` is about: a key, or the mouse as the brain names it."""
    if words[:1] == ["mouse"]:
        return "mouse_" + (words[1] if len(words) > 1 else "left")
    return " ".join(words)


class Bridge:
    def __init__(self, ws, screen, stop_after):
        self.ws, self.screen, self.stop_after = ws, screen, stop_after
        self.held = {}  # name -> when it went down
        self.frames = {}  # frame number -> (when it was taken, phase of the screen)
        self.pointer = (0, 0)
        self.sent = set()  # cmd_ids that were carried out
        self.answers = {}  # cmd_id -> target, for lines the brain has not sent yet
        self.task = None
        self.ended = asyncio.Event()
        self.first_frame = asyncio.Event()

    async def send(self, kind, **data):
        await self.ws.send(json.dumps({"type": kind, "data": data}))

    async def report_state(self):
        await self.send("client.state", held=sorted(self.held), pointer={"x": self.pointer[0], "y": self.pointer[1]},
                        drive_consent=True)

    def let_go(self, names, why):
        now = time.monotonic()
        for name in [n for n in names if n in self.held]:
            event("let_go", key=name, why=why, down=round(now - self.held.pop(name), 3))

    def fetch(self, path, data=None):
        body = None if data is None else json.dumps(data).encode()
        with urllib.request.urlopen(urllib.request.Request(self.screen + path, data=body), timeout=5) as r:
            return r.read(), r.headers

    async def feed(self):
        number, last, jpeg, sent_at = 0, None, b"", 0.0
        while True:
            taken, stamp = time.monotonic(), time.time()
            png, headers = await asyncio.to_thread(self.fetch, "/frame.png")
            if png != last or taken - sent_at >= HEARTBEAT:
                if png != last:
                    out = io.BytesIO()
                    Image.open(io.BytesIO(png)).convert("RGB").save(out, "JPEG", quality=JPEG_QUALITY)
                    last, jpeg = png, out.getvalue()
                number, sent_at = number + 1, taken
                self.frames[number] = (taken, int(headers["X-Screen-Phase"]))
                await self.ws.send(HEADER.pack(1, stamp, number) + jpeg)
                await self.send("media.frame.meta", seq=number, captured=stamp)
                self.first_frame.set()
            await asyncio.sleep(FRAME_SECONDS)

    def frame(self, number):
        """What is known about the picture a line was planned on."""
        if number not in self.frames:
            return {"frame": number}
        taken, phase = self.frames[number]
        return {"frame": number, "frame_age": round(time.monotonic() - taken, 3), "frame_phase": phase}

    async def carry_out(self, command):
        """Does one line on the fake screen. Returns an error text, or None."""
        words = command["line"].split()
        verb, seen = words[0], self.frame(command.get("frame_seq"))
        if verb in ("click", "move") and "target" in command:
            self.pointer = (int(command["target"]["x"]), int(command["target"]["y"]))
            if verb == "click":
                x, y = self.pointer
                verdict = json.loads((await asyncio.to_thread(self.fetch, "/click", {"x": x, "y": y, "who": "freefall"}))[0])
                event("clicked", cmd=command["cmd_id"], line=command["line"], x=x, y=y, hit=verdict["hit"],
                      phase=verdict["phase"], **seen)
        elif verb == "hold" and len(words) > 1:
            self.held.setdefault(key_of(words[1:]), time.monotonic())
            event("held", cmd=command["cmd_id"], key=key_of(words[1:]))
        elif verb == "release" and len(words) > 1:
            self.let_go(list(self.held) if words[1] == "all" else [key_of(words[1:])], "the brain sent " + command["line"])
        else:
            event("unsupported", cmd=command["cmd_id"], line=command["line"])
            return "bad_command: this test client cannot do that"
        return None

    async def handle(self, kind, data):
        if kind == "session.created":
            event("session", **{k: data.get(k) for k in ("brain", "provider", "decider", "stt", "screen_local")})
        elif kind == "computer.label.updated":
            event("label", label=data["label"])
            if data["label"] in RESTING and self.held:
                self.let_go(list(self.held), "label " + data["label"])
                await self.report_state()
        elif kind == "computer.safety.started":
            self.answers[data["cmd_id"]] = data.get("target")
            event("answer", cmd=data["cmd_id"], target=data.get("target"), **self.frame(data.get("frame_seq")))
        elif kind == "computer.safety.finished":
            if data.get("withdrawn"):
                if data["cmd_id"] not in self.sent:
                    event("refused", cmd=data["cmd_id"], target=self.answers.get(data["cmd_id"]))
            elif data.get("outcome") == "block":
                event("blocked", cmd=data["cmd_id"], reason=data.get("reason"))
        elif kind == "confirm.request":
            event("confirmed", cmd=data.get("cmd_id"), summary=data["summary"], by="the bridge, not a person")
            await self.send("confirm.reply", confirm_id=data["confirm_id"], approved=True)
        elif kind == "computer.commands":
            for command in data["cmds"]:
                if command["cmd_id"] in self.sent:
                    continue  # like the app: a line that arrives twice runs once
                self.sent.add(command["cmd_id"])
                error = await self.carry_out(command)
                await self.report_state()
                result = {"cmd_id": command["cmd_id"], "ok": error is None, "at": time.time()}
                await self.send("computer.command.results", results=[result if error is None else dict(result, error=error)])
        elif kind == "task.updated":
            if data["state"] in ("done", "stopped") and not self.ended.is_set():
                notes = data.get("notes") or []
                event("task_ended", state=data["state"], notes=notes if isinstance(notes, list) else [notes],
                      after=round(time.monotonic() - self.task, 3))
                self.ended.set()
        elif kind == "say":
            event("say", text=data["text"])
        elif kind == "error":
            event("error", code=data["code"], message=data["message"])

    async def listen(self):
        async for message in self.ws:
            if isinstance(message, str):
                e = json.loads(message)
                await self.handle(e["type"], e["data"])

    async def stop(self):
        await asyncio.sleep(max(0, self.task + self.stop_after - time.monotonic()))
        if self.ended.is_set():
            return
        released = sorted(self.held)
        self.let_go(released, "Stop")
        event("stop_sent", released=released)
        await self.send("computer.input.nack", scope="escape", cmd_ids=[], released=released)

    async def run(self, task, seconds):
        await self.send("session.create", client="late-click", mode="drive", modes=["dry-run", "drive"], drive_consent=True,
                        capture="screen", platform="macos", input_backend="late-click", capabilities=[],
                        displays=[{"id": 1, "width_pt": 640, "height_pt": 400, "scale": 1, "origin": [0, 0]}])
        await self.report_state()
        jobs = [asyncio.create_task(self.listen()), asyncio.create_task(self.feed())]
        try:
            await self.wait(self.first_frame, jobs, 10)
            self.task = time.monotonic()
            event("task_sent", text=task)
            await self.send("input.text.append", text=task)
            if self.stop_after is not None:
                jobs.append(asyncio.create_task(self.stop()))
            if await self.wait(self.ended, jobs, seconds):
                await asyncio.sleep(END_SECONDS)
            else:
                event("gave_up", after=seconds)
            event("closing", held=sorted(self.held))
        finally:
            for job in jobs:
                job.cancel()
            await asyncio.gather(*jobs, return_exceptions=True)

    async def wait(self, flag, jobs, seconds):
        """Waits for the flag. False after `seconds`; an error in one of the jobs is raised here instead of lost."""
        waiter = asyncio.create_task(flag.wait())
        end = time.monotonic() + seconds
        try:
            while not flag.is_set():
                left = end - time.monotonic()
                if left <= 0:
                    return False
                done, _ = await asyncio.wait([waiter] + [j for j in jobs if not j.done()], timeout=left,
                                             return_when=asyncio.FIRST_COMPLETED)
                for job in done - {waiter}:
                    job.result()
                if jobs[0].done():
                    raise RuntimeError("the brain closed the connection")
            return True
        finally:
            waiter.cancel()


async def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--screen", required=True, help="address of the fake screen")
    p.add_argument("--brain", required=True, help="address of the brain, like ws://127.0.0.1:8765/v1/session")
    p.add_argument("--task", default="Click the Save button.")
    p.add_argument("--seconds", type=float, default=150, help="give up after this long")
    p.add_argument("--stop-after", type=float, help="send Stop this many seconds after the task")
    a = p.parse_args()
    async with connect(a.brain, proxy=None, max_size=None) as ws:
        try:
            await Bridge(ws, a.screen.rstrip("/"), a.stop_after).run(a.task, a.seconds)
        except ConnectionClosed as e:
            raise SystemExit("the brain closed the connection: %s" % e)


if __name__ == "__main__":
    asyncio.run(main())
