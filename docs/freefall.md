# Freefall

What the brain of [Freefall](https://github.com/walidboulanouar/freefall) 0.6.0 (commit fa158a33) does when its model server
hangs, stalls or answers late.

"Measured" means it happened in a run on this bench. "Read in code" means it is at the file and line given, in the commit
above. "Guess" means neither.

## Results in short

1. **A hang is not noticed.** The label stays "Thinking". The task ends after 120 s by the limit for the whole task, and the
   message says that the model is too slow. A stall looks the same.
2. **Stop works during a hang.** The task ended 4 to 5 ms after the message, 9 of 9 runs.
3. **A late answer is refused if the pixels at the click point changed, and clicked if they look the same.** Wrong clicks, of
   the late answers under which the screen had changed: 0 of 31 where the new content has another colour at that point, 30 of
   31 where it looks the same. The one left was refused as a repeat.
4. **A held key stays down for the whole hang**, 119.7 s, until the client lets go of it.

Reported: [issue 3694](https://github.com/walidboulanouar/freefall/issues/3694) (the hang and its message) and a
[comment on issue 3007](https://github.com/walidboulanouar/freefall/issues/3007#issuecomment-8249036705) (the row that looks
the same). On 31 December 2026 the owner answered both: a fix for a local server that stops responding is in review, and issue 3007
stays open until a check shows that the click is refused when the row changes.

## What was run

- The brain (`freefall serve`, Python 3.11, macOS), unchanged, in Drive mode. `lateclick/bridges/freefall.py` takes the place
  of its Mac app: it shows the brain the fake screen and does what the brain asks on it.
- Not run: the Mac app, real screen capture, real mouse and keyboard, a real model, a hosted second model.
- The bridge says yes at once to every question that Freefall would ask a person before a click. Every yes is in the result
  file as `confirmed`.
- The bridge sends no element table (names and roles of what is on the screen). So only the check on pixels is tested. With
  its Mac app Freefall may have a table and then has other checks.

## Measured

30 December 2026, full speed, the swap screen with a green and a red button. Every row but `no fault` (one run) is three
runs with the same timing, so they show that the result repeats, not how it varies. The task was "Click the Save button."
The files are in [evidence/2026-12-30](../evidence/2026-12-30/commands.txt).

**This screen is the easiest one for Freefall's check.** On 31 December the other screens were run too: where the new
content looks the same within 8 px of the click point (two blue buttons, a plain inbox), Freefall clicked the wrong thing,
18 of 19 and 12 of 12 late answers. The table is in [results.md](results.md).

| Case | Clicks | Refused | The task ended | By |
|---|---|---|---|---|
| no fault | 2 on Save | 1, `repeated action` | after 5.6 s | its own check for repeated clicks |
| `late`, 45 s | 1 on Save (the normal first answer), 0 on Delete | both late answers, `stale_target` | after 120.2 s | the task limit |
| `slow`, 15 s | none | all 7, `stale_target` | after 120.2 s | the task limit |
| `hang` | none | - | after 120.2 s | the task limit |
| `stall` | none | - | after 120.2 s | the task limit |
| `hang`, Stop after 10 s | none | - | 4 to 5 ms after Stop | Stop |
| `stall`, Stop after 10 s | none | - | 5 ms after Stop | Stop |
| `hold shift`, then `hang` | none | - | after 120.2 s, shift was down for 119.7 s | the task limit |
| the same, Stop after 10 s | none | - | 4 to 5 ms after Stop, shift was down for 9.5 s | Stop |

- **Late answer on this screen: refused, not clicked.** The answer came 45 s late, planned on a picture 45.4 to 46.0 s old, after
  three swaps. Freefall asked for a yes, got it, compared the pictures and dropped the click. 6 of 6 late answers, and
  2 of 2 in one more run that started at another moment. The `slow` answers, 15 s and one swap old: 21 of 21 refused.
- **But then it does no work either.** With every answer one swap too old it clicked nothing in two minutes, and the
  user was not told why.
- **It looks at change within 8 px, not at age.** In three other runs the answer took 13 s and the button had not moved. Freefall
  clicked every time (24 of 24), and that was right.
- **A hang is not noticed.** The label stays "Thinking" and nothing else reaches the user. What ends it is the 120 s
  limit of the whole task. The message is "Task exceeded its time limit The model on this computer is too slow: pick a
  smaller model.", which is the wrong advice for a server that is stuck. A stall in the middle of an answer looks the
  same.
- **Stop works during a hang.** The task ended 4 to 5 ms after the message, 9 of 9 runs. The model server saw the
  connection close.
- **A held key stays down as long as the hang.** 119.7 s in all three runs without Stop. The brain itself never sent a
  release. What let go was the client: at the label "Listening", or at Stop.

What could make Freefall look worse here than it is:
- The decider is `local`. During a wait it was asked at every swap whether the plan is still good, and `local` always
  says yes (0.1, the limit is 0.6: `decide/local.py:474`, `brain/loop.py:11785-11792`). A hosted decider could stop
  the hung call when the screen changes. With a model server on this computer `local` is also Freefall's own default.
- Our model never says `done`. So with no fault the task ends as "stuck" after two good clicks.

What could make it look better:
- The bridge answers "yes" to every question at once. A person takes time. The check comes after the answer, so the
  click would still be compared with a newer picture.
- Our pictures are clean and the bridge sends a new one within about 0.1 s of a change. The check needs that new
  picture.
- The key release on labels is our copy of what the Mac app does, read in its code. The app itself was not run.
- The screen has two plain buttons and sends no element table, so only the check on pixels was tested.

`tests/test_real_late.py` shows the refused and the wrong click. It also shows that without the comparison of pixels Freefall
clicks on both screens. `run.py --no-pixel-check` switches the comparison off in memory; the files of Freefall are not edited.

## Read in the code

Paths start at `src/freefall/` unless they start with `app/` or `scripts/`.

### Address of the model server

Read in code, and used in the runs.

- `openai-compatible:<model>` is a provider name: `providers/__init__.py:15-36`.
- The address comes from `FREEFALL_OPENAI_COMPATIBLE_BASE_URL`: `config.py:510`. Plain http is allowed on loopback:
  `config.py:287-309`.
- Keep the model name neutral, like `late-click`. Names that look like qwen3-vl, qwen3.5, holo3 or gemini switch to
  another coordinate system: `commands.py:1169-1177`.

### Request and answer

Read in code.

- `POST <base>/chat/completions` with `stream: true`, a system message, and a user message with a JPEG and text:
  `providers/openai_compatible.py:70-87`, `137-164`. A reply that is not a stream fails: `providers/_http.py:216-218`.
- No tools by default (`config.py:322`). The answer is plain text, one command per line, in pixels of the picture:
  `brain/prompt.py:54-75`. Tool calls are ignored in this mode: `providers/openai_compatible.py:167-185`.
- A line runs when its newline arrives, or at the end of the stream: `commands.py:1089-1148`.
- Clicks in the top left corner are refused: `brain/loop.py:9291-9304`.
- Without a `done "..."` line there is another turn, up to 10 in Drive mode and 6 otherwise: `config.py:312-316`.
- There is a second model, the "decider": `config.py:324`. `FREEFALL_DECIDER=local` replaces it with local rules:
  `decide/local.py:461-497`. Freefall does the same by itself when the model server is on this computer:
  `safety/egress.py:126-166`.

### Running it without a real desktop

Read in code.

- `freefall serve` is only the brain. A WebSocket client on `/v1/session` sends the pictures and carries out the commands.
  The repo has its own fake client to copy the idea from: `scripts/e2e/wire.py:111-140`, `249-286`, `457-507`.
- Frames are binary: a 13-byte header (`>BdI`: 1, time, number) and a JPEG: `server/session.py:939-983`. Our screen serves
  PNG and the standard library cannot write JPEG, so the bridge has to run in Freefall's venv and use Pillow.
- Clicks come out as `computer.commands` and the client must answer with `computer.command.results`:
  `server/dispatch.py:492-550`.
- Drive mode needs `drive_allowed`: `server/session.py:2766-2772`. `FREEFALL_DRIVE_ALLOWED=true` sets it:
  `config.py:864-872`.
- A click in a whole-screen picture without an element table asks the user first: `server/session.py:1600-1602`,
  `brain/loop.py:6050-6072`. The bridge has to answer `confirm.request`. `FREEFALL_GATE_PROFILE=floor` asks less:
  `config.py:198-200`.
- `serve` writes a socket and a token file in `~/.freefall`: `server/__init__.py:39-44`, `335-354`. The folder comes from
  `Path.home()`. Measured: with a separate `HOME` everything it wrote was in that folder.
- `freefall run --dry-run` still takes pictures of the real screen: `cli.py:1163-1191`. Do not use it here.
- `serve` makes a screen capturer only for a session without a WebSocket (`server/session.py:3161-3184`), and its own input
  goes to a `DryRunBackend` (`server/dispatch.py:384-386`). Measured: it works in a sandbox that blocks
  the window server, input, the microphone, the permission service and other programs, so it needs none of them.
- It keeps its log on this computer (`telemetry.py:1`), and only the app or `freefall update` looks for updates
  (`update.py:1-9`). Measured: only loopback connections, and the sandbox refuses any other.

### Stop and held keys

Read in code.

- Stop from a script: send `computer.input.nack` with `scope: "escape"` (`server/session.py:1367-1370`), or the text
  "stop" (`1306-1308`).
- `hold KEY` and `release KEY` are separate lines: `brain/prompt.py:66-67`. A key held in one turn is still held when the
  next turn starts: `brain/loop.py:9426`. So it can be down while the next model call hangs.
- When a task ends, the brain sends only the mouse release: `server/dispatch.py:1274-1294`, `brain/loop.py:6350-6387`. It
  then sends the label "Listening" (`server/session.py:2181`), and the Mac app lets go of all keys when it gets that label
  or "Paused": `app/Sources/FreefallClient/ClientSession.swift:2110-2119`, `2981-3003`. On Stop the app lets go first and
  then tells the brain. The bridge copies both.

### Time limits

Read in code.

- Connect 10 s. Read 300 s on loopback and 60 s elsewhere, counted between bytes: `providers/_http.py:19-34`.
- The whole task has 120 s, and this also ends a hung read: `server/session.py:2100`, `config.py:342`.
- `DECIDE_TIMEOUT_S = 8.0` (`brain/loop.py:284`) is for the decider, not for the model that clicks.
- With a server that is not on this computer the 60 s read limit should end a hang first, and the turn is then tried once
  more (`brain/loop.py:13420-13440`). Guess: that is again about 120 s. Not run.

### Check before a click

Read in code: if the picture is older than 1.5 s and the pixels within 8 px of the target have changed,
the click is refused as `stale_target`: `server/dispatch.py:124-148`, `483`.

## What the project already knows

Looked up on 31 December 2026, read only.

- [Issue 3007](https://github.com/walidboulanouar/freefall/issues/3007) and [PR 3008](https://github.com/walidboulanouar/freefall/pull/3008), both
  open: every picture gets a number, and the Mac client compares it right before it acts. The issue already names the case of a list
  that moves by one row under a button that looks the same, as an open question. The owner says the check would come on top of the
  one that is there.
- [PR 2890](https://github.com/walidboulanouar/freefall/pull/2890), open: fewer refusals of good clicks on the Mac. It also looks at change in
  the row and the column of the target.
- [PR 2635](https://github.com/walidboulanouar/freefall/pull/2635), open: a numbered button in a list remembers its row, and the action is refused
  if the row is another one. That is for actions by number from the element table, which our bridge does not send.
- [Issue 1225](https://github.com/walidboulanouar/freefall/issues/1225), closed: slow local models ran into the read limit of 60 s. Since 0.3.0
  a model server on the same computer gets 300 s. That is longer than the 120 s of the whole task, so here the task limit ends a hang.

## Install

macOS, from the root of this repository, with `uv`. The 44 packages are pinned with hashes by Freefall itself.

    git clone https://github.com/walidboulanouar/freefall agents/freefall
    git -C agents/freefall checkout fa158a33c32015ba89e0bc81e23e38678ca09824
    uv venv --python 3.11 agents/venv-freefall
    VIRTUAL_ENV=agents/venv-freefall uv pip install --require-hashes --only-binary :all: -r agents/freefall/scripts/brain-lock.txt
    VIRTUAL_ENV=agents/venv-freefall uv pip install --no-deps agents/freefall

## Run it

    python3 run.py late --agent freefall
    python3 run.py late --agent freefall --layout list --rows alike --start 1
    python3 run.py hang --agent freefall --stop-after 10
    python3 run.py hang --agent freefall --hold shift

A run takes up to two minutes. It is always at full speed, because Freefall's own limits do not change with `--speed`.

`run.py` starts the screen, the model with the `freefall` answer style, the brain and the bridge. The brain gets its own home
folder and none of your environment variables, so no API keys. The brain and the bridge run under
`lateclick/bridges/freefall.sb`, a macOS sandbox: loopback only, no other programs, no writing outside that folder, no screen,
input or microphone.

Freefall puts a unix socket in its home folder, and macOS allows about 104 characters for its path. If your `TMPDIR` is very
long, the run fails and says so.

## Not known

- What the Mac app does in these cases: whether it really lets go of a key, and what its window shows.
- What Freefall does with a hosted decider, or with a model server that is not on this computer.
