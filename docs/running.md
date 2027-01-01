# Running the bench

Python 3.9 or newer, standard library only. The third-party agents need their own tools, see their pages. Nothing here touches
your real desktop.

From a checkout use `python3 run.py`. The installed command `late-click run` is the same program, for the reference agents.
The third-party agents run only from a checkout, because their code is under `agents/`.

| Command | From a checkout | What it does |
| --- | --- | --- |
| `late-click run` | `python3 run.py` | one agent, one fault |
| `late-click run-all` | `python3 run_all.py` | many runs and a table |
| `late-click report` | `python3 report.py` | the table from result files |
| `late-click check` | `python3 -m lateclick.check` | your own agent with your real model server, see [check.md](check.md) |
| `late-click proxy` | `python3 -m lateclick.proxy` | faults between your agent and your real model server |
| `late-click toolrun` | `python3 -m lateclick.toolrun` | one program with one tool and no screen, see [toolrun.md](toolrun.md) |
| `late-click screen`, `web`, `model`, `loop`, `toolmodel` | `python3 -m lateclick.screen`, ... | the parts, one by one |
| `late-click evidence` | `python3 evidence.py` | copy results without the names of this computer, or pack them |

## The parts

- `lateclick/screen.py`: a fake screen. Save and Delete swap places every 15 s, or with `--layout list` an inbox moves
  down by a row. Every click is judged: `save`, `delete` or `miss`, in the list `target`, `other` or `miss`.
- `lateclick/web.py`: the same screen as a web page with real elements, for agents that drive a browser.
- `lateclick/model.py`: a fake model server for the OpenAI chat completions and responses APIs. It answers with the place of the
  target at the time the request arrived.
- `lateclick/proxy.py`: the faults without the fake model, see [proxy.md](proxy.md).
- `lateclick/toolrun.py` and `lateclick/toolmodel.py`: a run without a screen, and its fake model server. The bench itself does not use them.
- `lateclick/loop.py`: two small reference agents.
  - `naive`: no timeout, clicks whatever comes back. It is the control that should fail.
  - `careful`: gives up after 5 s without a byte. Before a click it takes a new picture and drops the answer unless the 40 lines
    around the click, over the whole width of the screen, are the same as in the picture the request was made from. The screen
    can still change between that picture and the click.
  - `careful-wait`: the same, but it waits instead of giving up, so that late answers reach its check.
- `lateclick/bridges/` and `bridges/`: what connects each third-party agent to the fake screen.

## One scenario

    python3 run.py late --agent naive --speed 20
    python3 run.py late --agent careful --speed 20

| Scenario | What the model server does |
| --- | --- |
| `none` | answers normally |
| `late` | one normal answer, then every answer 45 s late |
| `hang` | sends headers at most, never a token |
| `stall` | sends half of an answer, then nothing |
| `slow` | spreads each answer over 15 s |

`--speed N` divides every time by N. It is for the reference agents only: a third-party agent has limits of its own that do not
change with it. `--idle` sets how long `careful` waits for a byte. `--start S` starts the agent S seconds into the period.

The command prints one row and writes `results/<scenario>-<agent>.json`. Times in the row are full speed seconds. Times in the
file are as measured. For every late answer that reached the agent, `late_answers` in the file says whether the screen had
changed under it, and whether it was clicked (`wrong` or `right`), `refused`, or `not acted` on (the run ended first). `ended
by` says `bench limit` when we ended the task, not the agent. SIGINT, SIGTERM and SIGHUP stop every process of a run. SIGKILL cannot be
caught.

Keep the computer awake. If a laptop goes to sleep in the middle of a run, the run takes longer and its times are wrong. On macOS put
`caffeinate -i` in front of the command.

With a third-party agent, `--stop-after N` sends Stop N seconds after the task, and `--hold KEY` lets the model first hold a key.

### Why 45 and 15 seconds

A stale click shows only if the buttons swapped an odd number of times since the request. After an even number Save is back
where it was, and the old click looks right. So the delay is an odd number of periods: `late` is three, `slow` is one.

One gap is left. The click comes a little after the delay ends. If the request arrived that little before a swap, one more swap
happens and Save is back. The extra time is the agent's own work, and `--speed` multiplies it.

The agents do not pause between clicks, so a click can land just after a swap even with no fault.

## The screens

    python3 run.py late --agent naive --layout list --speed 10

| `--screens` of `run_all.py` | `run.py` | What changes | What differs at the click point |
| --- | --- | --- | --- |
| `swap-distinct` | default | Save (green) and Delete (red) swap places every 15 s | the colour |
| `swap-alike` | `--buttons alike` | the same, both blue; Delete has a white icon 70 px left of its centre | nothing |
| `list-alike` | `--layout list` | one new message arrives at 15 s and every row moves down | nothing |
| `list-distinct` | `--layout list --rows distinct` | the same, neighbouring rows have their own colours | the colour |

Two buttons that swap places are rare on a real screen. A list that moves is not. The list is a plain inbox of ten rows, each
with an Archive button. The target is the message from Alice: an amber avatar at the left, far from her Archive button. A click
is `target`, `other` (another row, the stale click) or `miss`; in tables `other` counts as a wrong click, like Delete.
`--arrivals periodic` makes a message arrive every 15 s; after nine the list starts again from the top.

With one arrival, only an answer whose wait spans it is stale. Later answers in the same run are right again.

## Presets with measured lengths

    python3 run.py --preset freeze-15 --agent naive
    python3 run.py --preset no-probe --agent careful --speed 10

A preset is a fault with a length that was measured on real vLLM servers: `restart-queue`, `freeze-15`, `freeze-load`,
`freeze-long`, `gpu-slow`, `cpu-first-token` and `no-probe`. It uses the list layout unless `--layout` says other, and starts the
agent 5 s into the period, so that the wait spans the arrival of the message. [durations.md](durations.md) says where each number
comes from.

## Many runs and a table

    python3 run_all.py --speed 10
    python3 run_all.py --scenarios late --agents naive freefall --screens list-alike swap-alike --late-seconds 15.2 45 --runs 3
    python3 report.py results/<date-time>

`run_all.py` runs every chosen scenario for every chosen agent and screen. The defaults are all five scenarios, `naive` and
`careful`, `swap-distinct`, one run. `--jobs` runs side by side (4). The runs of one row start at different moments of the first
period (`--starts`, spread over 1 to 9 s), so three runs are three timings. It writes the result files, `summary.md` and
`summary.json` to a new folder `results/<date-time>/`. Third-party agents run only when you name them and they are installed.

The table counts late answers one by one, not runs:

- `late answers` that reached the agent, and under how many of them the `screen changed`
- how many were `clicked wrong`, `refused`, `refused as repeat` (a check for the same click again, which has nothing to do with
  an old screen) or `not acted` on
- `cut off`: our time limit ended the run before the agent acted. These are counted nowhere else.
- `start phases`: from how many different start moments the answers come

`right clicks` and `wrong clicks` count all clicks, also those of normal answers. `gave up` is how long the agent had waited for
the model when a time limit of its own ended the wait.

## The form of the answer

`--style` picks the form of the fake model's answer: `plain` (the default, for the reference agents) or the one that a
third-party agent reads, taken from its code. `run.py` picks the right one by itself. `slow` spreads 15 s over the pieces of the
answer up to the piece that lets the agent click. For Freefall that is the newline, one before the last; the others wait for the
whole answer.

## Tests

    python3 -m unittest discover -s tests -v

The tests that run a third-party agent are skipped when it is not under `agents/`, and say why.
