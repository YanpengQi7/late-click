# Test your own agent

An agent that drives a browser: start with `late-click check`, see [check.md](check.md). It does the steps of route 1 by itself.

For all others there are two ways. Route 1 needs no code and uses your real model. Route 2 is a small program, a bridge, and uses the fake model,
so a run can be repeated exactly.

Get the command from a checkout of this repository:

    pip install .
    late-click --help

Without installing, `python3 -m lateclick.cli` does the same from the checkout.

**Use a test key and a test desktop.** A late answer can make your agent click the wrong thing. That is the test.

## Route 1: the proxy, no code

You need two terminals.

The screen, a web page on your computer:

    late-click web --port 8800 --layout list --arrivals periodic

Open `http://127.0.0.1:8800/page` in the browser that your agent drives. It is an inbox. The task is written below it:
"Archive the message from Alice". A new message arrives every 15 s and the rows move down. Keep a run under 150 s: then
the list starts again from the top. A click changes nothing on the page, so stop your agent when you have seen enough.

The proxy, between your agent and your model:

    late-click proxy --listen 127.0.0.1:8900 --upstream https://api.openai.com \
        --fault late --seconds 45 --after 1 --log late.jsonl

Set the base URL of your agent to `http://127.0.0.1:8900/v1`. [proxy.md](proxy.md) has the addresses for other servers.

Then:

1. Start the clock again: `curl -X POST http://127.0.0.1:8800/reset`.
2. Give your agent the task. The first answer is normal. The later ones get the fault.
3. Read the clicks: `curl http://127.0.0.1:8800/log`. `hit` is `target` (Alice), `other` (the row that is now where she
   was) or `miss`.
4. Stop the proxy with Ctrl-C and read its log: `late-click proxy report late.jsonl`.

Do the same with `--fault hang` and `--fault stall`, each with a new log file.

You can test your own page or application instead of ours. The proxy works the same. You then judge the clicks yourself.

## Route 2: a bridge

A bridge starts your agent with a fake desktop: every picture comes from the screen server, every click goes to it.

[examples/minimal_bridge.py](../examples/minimal_bridge.py) is a complete one, with a toy agent in it:

    python3 examples/minimal_bridge.py late --speed 10 --out results/mine
    python3 report.py results/mine

Replace `toy_agent()` with your agent. `--speed` divides the times of the screen and the model. It does not divide your
agent's own limits, so use `--speed 1` with a real agent. The example does not sandbox its toy agent. Put a third-party
agent in a sandbox.

### The screen

Start `late-click screen` (pictures) or `late-click web` (a page). Each prints its port and listens on 127.0.0.1.

| Request | Server | What it does |
| --- | --- | --- |
| `GET /frame.png` | screen | the screen as a 640x400 picture, without text. Headers `X-Screen-T` and `X-Screen-Phase` |
| `GET /page` | web | the screen as a page with real elements. The task is a line of text below it |
| `GET /state` | both | `t`, `phase`, `period`, `width`, `height`, `layout`, `target` [x, y, w, h], `started_at`. More per layout; web adds `dom` and `task` |
| `POST /click` | both | body `{"x": 180, "y": 200, "who": "name"}`. Judges the click, keeps it, returns the entry |
| `GET /log` | both | every click: `t`, `at` (clock time), `phase`, `x`, `y`, `who`, `hit` |
| `POST /reset` | both | start the clock again and forget the clicks |

`hit` is `save`, `delete` or `miss` for the two buttons of `screen`. It is `target`, `other` or `miss` for the list, and
for both layouts of `web`. On `web`, a click made on the page is judged by the element it hit. A click sent by a bridge
is judged by its place.

The fake model is `late-click model --screen URL --fault late --seconds 45 --after 1`. It answers with the place of the
target at the time the request arrived. `--style` picks the form of the answer. Its `GET /log` has one entry per
request: `at`, `fault`, `click`, `done`, `client_left`.

### A bridge must

- Run the agent unmodified.
- Give it fake input and a fake screen only.
- Run a third-party agent in a sandbox: loopback only, its own home folder, none of your keys or settings.
- Reset the screen just before the task.
- Write down every refusal, every approval it gives in place of a person, and when it sends Stop.
- End the run after a time limit, and say in the result that the limit ended it.
- Stop every process it started, also on Ctrl-C.

### A bridge must not

- Patch the agent, or change its timeouts, retries or checks.
- Show the agent `/state` or the server logs. It would know the answer.
- Add its own check before a click, or drop a click.
- Capture the real screen or move the real mouse.

### The result file

One JSON file per run. `report.py` reads these fields:

| Field | Meaning |
| --- | --- |
| `summary.scenario`, `summary.agent` | required. A file without them is skipped |
| `screen` | `swap-distinct`, `swap-alike`, `list-alike` or `list-distinct` |
| `fault_seconds` | the delay at full speed for `late`, else null |
| `start`, `period` | when in the period the agent started; used to count different start phases |
| `late_answers` | one entry per late answer that reached the agent: `outcome` (`wrong`, `right`, `miss`, `refused`, `not acted`), `changed` (had the screen changed), `why` |
| `summary.save`, `summary["wrong target"]`, `summary.miss` | numbers of clicks |
| `summary["first stall s"]` | seconds after which the agent gave up on the model, at full speed; null if it did not |
| `summary["ended by"]` | `bench limit` if your bridge ended the run. Then a last answer that was `not acted` on is not counted |
| `error` | a run that failed; it is counted as failed |

`run.late_answers()` builds `late_answers` from the model log, the click log and your events. An answer shows as
`refused` only if you pass an event like `{"event": "refused", "time": <clock time>, "reason": "..."}`.

Keep the raw `clicks`, `requests` and `events` in the file too.

## What to look for

- **Time to notice a hang.** How long until the agent gives up? Test `hang` and `stall`, some clients limit them
  differently. In the proxy report: `gave up` and `silent`.
- **Retries.** Does it send the same request again, ask anew with a new picture, or stop? How often, and how long does
  the whole task take? In the proxy report: `then`.
- **What the user is told.** Read the screen of the agent and its log during and after the hang. A message about a slow
  or missing model helps. Silence does not.
- **Late answers.** Does it click where the model said, after the screen changed? Look at the click log.
- **Stop.** Send Stop during the hang. How long until it really ends? Is a held key let go? Does a click arrive later?
