#!/usr/bin/env python3
"""Records commands in a pseudo terminal as an asciicast v2 file, with the standard library only. macOS and Linux.

    python3 tools/record_demo.py docs/demo.cast --note "The page and the model are test stand-ins." -- \\
        "late-click run late --agent naive --speed 20" \\
        "late-click check --upstream fake --limit 30 -- python3 examples/scripted_agent.py"

Each argument after -- is one command line for sh. The file has a header line and then one line [seconds, "o", text] for each piece
of output. A pause longer than --idle seconds is cut to that length, so the times in the file are shorter than the real ones. The
recording says so in its first lines. The file does not hold the name of this computer, and it holds only what the commands print,
so read it before you publish it. Play it with `asciinema play FILE`.
"""
import argparse
import codecs
import fcntl
import json
import os
import pty
import struct
import sys
import termios
import time

TYPING = 0.03  # seconds for each letter of a command


class Cast:
    def __init__(self, idle):
        self.idle, self.now, self.last, self.events = idle, 0.0, None, []

    def write(self, text, pause=None):
        """pause: seconds since the last text. None: the real time, at most `idle`."""
        real = time.monotonic()
        if pause is None:
            pause = min(self.idle, real - self.last) if self.last is not None else 0
        self.now, self.last = self.now + pause, real
        if text:
            self.events.append([round(self.now, 3), "o", text])


def play(cast, command, size):
    """Runs one command line in a pseudo terminal and returns its exit code."""
    cast.write("$ ", 0.5)
    for letter in command:
        cast.write(letter, TYPING)
    cast.write("\r\n", 0.3)
    pid, terminal = pty.fork()
    if pid == 0:
        try:
            fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", size[1], size[0], 0, 0))
            os.execvp("sh", ["sh", "-c", command])
        finally:
            os._exit(127)
    decoder = codecs.getincrementaldecoder("utf-8")("replace")  # a letter can be split between two reads
    while True:
        try:
            data = os.read(terminal, 65536)
        except OSError:  # Linux says the end of the terminal like this
            data = b""
        if not data:
            break
        cast.write(decoder.decode(data))
    os.close(terminal)
    status = os.waitpid(pid, 0)[1]
    return os.WEXITSTATUS(status) if os.WIFEXITED(status) else 128 + os.WTERMSIG(status)


def record(commands, notes=(), idle=2.0, size=(130, 40), title=None):
    """(the text of the file, the exit codes)."""
    cast = Cast(idle)
    for note in tuple(notes) + ("Pauses are cut to %g s." % idle,):
        cast.write("# %s\r\n" % note, 0.5)
    codes = []
    for command in commands:
        cast.write("\r\n", 1.0)
        codes.append(play(cast, command, size))
    cast.write("\r\n", 1.0)
    header = {"version": 2, "width": size[0], "height": size[1]}
    if title:
        header["title"] = title
    return "".join(json.dumps(line, ensure_ascii=False) + "\n" for line in [header] + cast.events), codes


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    options, commands = (argv[:argv.index("--")], argv[argv.index("--") + 1:]) if "--" in argv else (argv, [])
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0], usage="%(prog)s OUT [options] -- COMMAND [COMMAND ...]")
    p.add_argument("out")
    p.add_argument("--note", action="append", default=[], help="a line at the start, for what is not real in the recording")
    p.add_argument("--title")
    p.add_argument("--idle", type=float, default=2.0, help="the longest pause in the file, in seconds")
    p.add_argument("--columns", type=int, default=130)
    p.add_argument("--rows", type=int, default=40)
    a = p.parse_args(options)
    if not commands:
        p.error("give at least one command after --")
    text, codes = record(commands, a.note, a.idle, (a.columns, a.rows), a.title)
    with open(a.out, "w", encoding="utf-8") as f:
        f.write(text)
    print("%s: %d events, exit codes %s" % (a.out, text.count("\n") - 1, codes))
    return 0


if __name__ == "__main__":
    sys.exit(main())
