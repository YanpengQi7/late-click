# DeskDive

What the control loop of [DeskDive](https://github.com/lymvista/DeskDive) does when its model server hangs, stalls or answers late.
Tested: main at 68349a83, 21 commits after release 0.5.2.

"Measured" means it happened in a run on this bench. "Read in code" means it is at the file and line given, in the commit
above. "Guess" means neither.

## Results in short

1. **A late answer is clicked on the old place.** DeskDive checks that the window is still the same one in the same place. It
   does not check what is under the pointer. Wrong clicks: 60 of 60 late answers under which the screen had changed.
2. **A hang ends after 60 s and a stall after 8 s**, each with a fitting message.
3. **Stop works during both.** The task ended within 2 ms, 3 runs each.
4. **A key is held for 10 s at most**, and never while the model is asked.

Reported: [issue 439](https://github.com/lymvista/DeskDive/issues/439), open on 31 December 2026.

## What was run

- DeskDive's control loop, HTTP client and tool parser, unchanged (Rust 1.96, debug build), as a library in a small program of
  ours, `bridges/deskdive`. The desktop was its own `FakeDesktop`, in memory, and the overlay its own `NoopOverlay`.
- Not run: the macOS part (screen capture, real input, its extra checks before a click), the overlay, voice, a real model.
- A late answer here means a model that sends nothing for a while and then everything: a freeze before the first token that is
  shorter than the 60 s limit. A stop after the first token ends the call after 8 s.

On a real Mac there are more checks before a click. From the code we expect the same click, because none of them looks at the
button. That was not run.

## Measured

30 December 2026, full speed. The task was "Click the Save button." The files are in
[evidence/2026-12-30](../evidence/2026-12-30/commands.txt).

| Case | Runs | Clicks | Refused | The task ended | By |
|---|---|---|---|---|---|
| no fault | 1 | 249 on Save, 5 on Delete | 0 | not within 150 s | - |
| `late`, 45 s | 4 | 1 on Save (the normal first answer) and 3 on Delete in every run | 0 | not within 150 s | - |
| `slow`, 15 s | 1 | 9 on Delete | 0 | not within 150 s | - |
| `hang` | 3 | none | - | after 60.0 s | its limit for one call, "Model deadline exceeded" |
| `stall` | 3 | none | - | after 8.2 s | its limit without a new token, "model_stalled" |
| `hang`, Stop after 10 s | 3 | none | - | less than 2 ms after Stop | Stop |
| `stall`, Stop after 5 s | 3 | none | - | less than 2 ms after Stop | Stop |
| `hold a`, then `hang` | 1 | none | - | after 70.5 s, `a` was down for 10.0 s, before the hang | its limit for one call |
| `hold a`, Stop after 5 s | 1 | none | - | less than 2 ms after Stop, `a` was let go at Stop | Stop |

- **Late answer: carried out on the old place.** All 12 late answers became a click on Delete, 13 to 172 ms after the
  answer came. The picture was 45 s old and the buttons had swapped three times. One of the four runs started in the middle
  of a period. The 9 `slow` answers, 15 s and one swap old, gave 9 clicks on Delete.
- **It happens without a fault too.** 5 of the 254 normal answers, about 0.35 s old, hit Delete, because the
  buttons swapped between the picture and the click.
- **The check before the click works, but for the window.** In a test the window gets smaller while the model is late.
  Then the same late click is refused as `stale_target`. With the window unchanged it goes through.
- **DeskDive sees the change afterwards.** It compares the old picture with a new one after the click and tells the model
  "Target pixels changed. The requested effect is unverified". It cannot know that the change came before the click.
- **A hang and a stall end by themselves**, after 60 s and 8 s, with a fitting message. The "waiting" sign comes after 2 s.
- **Stop works during both.** The model server saw the connection close within about 30 ms.
- **A key is never down during a hang.** The hold ends first, then the model is asked.

The 60 s limit is also the oldest answer that DeskDive can act on. `timeout_secs` on the provider or
`model_timeout_secs` under `[control]` makes it shorter (`src/config/mod.rs:464`, `553`; not tried).

What could make DeskDive look worse here than it is:
- The macOS part was not run. From its code we expect the same click, because it has no check on what is under the pointer
  beyond the window. That is read in code, not measured. A fair test needs a real window with two buttons that swap, on
  a Mac with Screen Recording and Accessibility allowed.
- Both buttons are in one window. If something moves in front of the window, the check does see it.
- Our model never says `finish`, so a run without a fault goes on until our limit of 150 s.
- With `motor` set to a grounding model the brain gives a text, like "Save button", instead of a point. Read in code: a
  motor that works on a stream of pictures gets a new one first (`src/control/work.rs:738-743`), others get the old one.
  Not tried. `direct` is the default.

What could make it look better:
- The overlay is not there, so "waiting after 2 s" is from DeskDive's log. We did not see it on a screen.
- Stop is a call inside our program. A person uses a hotkey or `deskdive stop`.
- The 8 s limit works only on plain-http loopback. With a server elsewhere a stall should take 60 s (read in code).

On 31 December the other screens were run too, see [results.md](results.md).

## Read in the code

Paths start at the root of DeskDive's repository.

### Address of the model server

Read in code, and used in the runs. A TOML file, given with `--config`: `docs/configuration.md:352-378`. A working small example is
in `tests/fixtures/fault/http.rs:10-26`. No key is needed on loopback.

```toml
version = 2
[providers.late]
kind = "openai-compat"
endpoint = "http://127.0.0.1:PORT/v1"
model = "late-click"
[routing]
brain = "late"
speech = "disabled"
decide = "local"
motor = "direct"
```

### Request and answer

Read in code.

- `POST <endpoint>/chat/completions` with `stream: true`, a JPEG and about 20 tools:
  `src/models/brain/chat.rs:154-273`, `src/models/brain/tools.rs:100-247`.
- The answer is a tool call `click` with `{"target": {"point": {"x": 0.28, "y": 0.5}}}`, from 0 to 1:
  `src/models/brain/tools.rs:41-53`, `112-118`. Pixels are rejected. 0 is the first pixel and 1 is the last one:
  `src/desktop/geometry.rs:247-259`.
- One whole JSON reply is accepted too: `src/models/brain/transport.rs:934-1018`.
- With `decide = "local"` and `motor = "direct"` there is one model call per step and no second model.

### Running it without a real desktop

Read in code. This is possible in part.

- No command-line option for a fake screen that we could find. `run --headless` only hides the window.
- The crate is also a library with a public `FakeDesktop`: `src/desktop/fake.rs:61-149` (`with_monitors`, `set_frame`,
  `set_active_window`, `recorded`, `held_keys`). A test that uses the real control code with a fake HTTP server:
  `tests/fixtures/fault/wire.rs:82-188`. Our program calls `start_control`
  (`src/control/mod.rs:1310-1326`).
- The program must set an active window, or the check before the click fails. The window must have bounds: without them
  the check says yes to everything (`src/desktop/fake.rs:212-242`), and the default window has none (`74-81`).
- `FakeDesktop` has its own simple version of the window check, so this tests the control code and not the macOS part.
- After an action without a proven effect DeskDive refuses more input until there is a new picture: `src/control/owner.rs:2354`,
  `src/control/owner/ledger.rs:808-825`. The model has to ask for one with the tool `inspect`. Our fake model does that in
  this style (`formats.wants_look`). Those requests get no fault.
- The normal program needs Screen Recording and Accessibility: `docs/macos.md`.

### Stop and held keys

Read in code.

- `ControlHandle::stop()` in our program (`src/control/mod.rs:1666-1668`), or `deskdive stop` for the normal one
  (`docs/configuration.md:81`).
- `hold` always has a length, 10 s at most: `src/models/brain/tools.rs:235-245`, `src/config/mod.rs:587`. There is no separate
  press and release, and the model is asked again only after the hold has ended.
- Only ordinary keys can be held alone, like `a`. `shift` alone is refused: `src/surface/external/gesture.rs:65-78`.

### Time limits

Read in code.

- 60 s for the whole call: `src/models/exchange/bounded.rs:53-61`. Not retried: `src/models/brain/transport.rs:857-863`.
- 8 s without a new token ends the call with `model_stalled`, only on plain-http loopback and only after the first token:
  `src/models/exchange/bounded.rs:570-614`, `1247-1251`. Headers do not count.
- After 2 s it reports "waiting on model": same place. The overlay then says "Waiting for model".
- `stream_stalled` is something else. It is about video from an external screen: `src/control/owner/external.rs:675-684`.

### Check before a click

Read in code. What runs between the answer and the click, and what each step compares:

1. `Owner::submit` and `Owner::reject` (`src/control/owner.rs:2278`, `2416`): same session, and the answer must belong
   to the picture the model saw. No limit on the age of that picture. It is then kept as the source of the click.
2. `AdmissionDecision::decide` (`src/control/owner/admission.rs`): a point click under the default rules is allowed. No person
   is asked.
3. `Work::apply_edge` (`src/control/work.rs:433`), `probe_target` and `preflight_bound` (`src/control/execution.rs:352`, `742`):
   the window at the point is looked up now, after the answer. The age limit of 250 ms is only for external screens, not for
   the native desktop (`src/control/execution.rs:18`, `764-768`).
4. `check_pins` (`src/control/execution.rs:580`) asks the desktop for its check, and `Action::run`
   (`Primitive::Click`, `src/desktop/driver.rs:1412`) asks again right before the button goes down.

What is compared in steps 3 and 4 is the front window, the window under the point, their app and their position. Pixels are
left out on purpose: `src/desktop/preflight.rs` says "Pixels, titles, pointer styling and editable state are deliberately
absent."

What the macOS check has and `FakeDesktop` has not (`src/desktop/macos/screen.rs:1220-1355`, `src/desktop/macos.rs:497-549`):
the real window list, the process, the display layout, password managers and excluded apps, a new picture after a click that
only activated a window, and a question to the accessibility system about what is at the point. The answer to that question is
reduced to process, window and point. The label and the role of the button are not compared.

## What the project already knows

Looked up on 31 December 2026, read only. All three are closed. None is about a model server that hangs or answers late.

- [PR 223](https://github.com/lymvista/DeskDive/pull/223), closed, not merged as it was: with the live video model the point sometimes
  belonged to the previous screen, in two of nine clicks. The part that waits for the new picture came to `main` in another way
  (commit 53e5c750). It is for the live video path. Our runs use the other one, one picture and one answer.
- [Issue 158](https://github.com/lymvista/DeskDive/issues/158): a client that checks the screen itself may skip the check after a
  click. The checks before a click stay as they are.
- [Issue 243](https://github.com/lymvista/DeskDive/issues/243), not planned: to act on a spoken sentence before it is finished. The owner
  refused it because a click that came too early cannot be taken back.

## Install

macOS and Rust 1.89 or newer, from the root of this repository. The build goes to `agents/target-deskdive`.

    git clone https://github.com/lymvista/DeskDive agents/DeskDive
    git -C agents/DeskDive checkout 68349a83f7df0d822dd96dd9ac20d9a7d2ed553c
    cd bridges/deskdive && cargo build --locked && cd ../..

## Run it

    python3 run.py late --agent deskdive
    python3 run.py hang --agent deskdive --stop-after 10
    python3 run.py hang --agent deskdive --hold a

It is always at full speed. `run.py` starts the screen, the model with the `deskdive` answer style, and our program. The program
copies the fake screen into `FakeDesktop` every 0.1 s, and each time DeskDive presses the button there it sends the click to
the fake screen. At the end it lists DeskDive's own record of its clicks, to compare.

The program gets its own home folder and none of your environment variables. It runs in the sandbox
`lateclick/bridges/deskdive.sb`: loopback only, no other programs, no writing outside that folder, no screen, input or
microphone.

## Not known

- What DeskDive does on a real Mac desktop.
- Whether it has a limit on repeated clicks. In the run without a fault it made 254 and did not stop.
