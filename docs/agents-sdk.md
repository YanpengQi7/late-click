# OpenAI Agents SDK

What the SDK's own shipped example does when the model server hangs, stalls or answers late. Every finding here is about
**the SDK defaults and the shipped example of v0.30.0**, not about every program built with the SDK. OpenAI's own guide shows a safer
sample, see "What OpenAI recommends".

"Measured" means it happened in a run on this bench. "Read in code" gives a file in the installed package.

## Results in short

1. **A hang and a stall end after 30 minutes**, with `openai.APITimeoutError: Request timed out.` That is the documented default
   of the client below the SDK: 600 s, and two more tries. Until then the example prints nothing.
2. **A late answer is clicked without another look at the page.** Wrong clicks: 42 of 42 late answers under which the page had
   changed.
3. **After a timeout the same old picture is sent again**, 600 s old with the defaults.
4. **Ctrl+C works.** The example ended within 0.36 s and left no process, in 546 of 546 runs.
5. **`ModelSettings(timeout=30)` works.** The run failed after 30 s with a clear message.

Reported: [issue 7156](https://github.com/openai/openai-agents-python/issues/7156). **The example is fixed on `main`, not yet in a
release**, see the next part.

## What changed after the report

Looked up on 31 December 2026. A maintainer closed the issue with
[pull request 7159](https://github.com/openai/openai-agents-python/pull/7159) (commit 3263a055).

- The example now sets `ModelSettings(timeout=30, retry=ModelRetrySettings(max_retries=0))`. So a hang ends after 30 s, and an old
  picture is not sent again.
- Right before a click or a double click it checks that the point is still on the one button that the task is about. If not, the run
  ends with an error. The check is made for the example's own page; for another page it must be changed.
- The page about tools in the SDK's documentation now says that the screen can change while the model decides, and to check the
  target before an action that matters.
- The SDK itself did not change: the same default retries, and `ComputerTool` still runs an action without a check.
- v0.30.0 is still the latest release. Everything below was measured on it. We did not run the new example.

**A second source for the late click.** Our model is scripted. The maintainers write that they "Reproduced stale clicks before the change"
with a real model, over the live API, on a page whose rows changed their order. So a real model can point at the old place too, and this
does not rest on our fake one. They give no rate and no delay.

## What was run

- `examples/tools/computer_use.py` of openai-agents-python, tag v0.30.0 (commit 46167fb3), **unmodified**, started the way its
  first lines say: `python -m examples.tools.computer_use`.
- It got our page, our model server and a headless browser by environment variables only: `COMPUTER_USE_START_URL`,
  `OPENAI_BASE_URL`, `OPENAI_API_KEY=test`, `COMPUTER_USE_HEADLESS=1`, `COMPUTER_USE_BROWSER_CHANNEL=chromium-headless-shell`
  and `OPENAI_AGENTS_DISABLE_TRACING=1`.
- The page is `lateclick/web.py`, a real web page with the same places and the same clock as the fake screen. The clicks are
  real mouse events in Chromium, and the page itself says what was hit.
- Not a real model. The example's own prompt asks about a weather page. The fake model ignores it and clicks our target.

The example prints one line when it opens its browser, about 1.3 s after the start ("Creating computer for run context: ..."). Then
nothing until the run ends or fails. So during a hang a person sees nothing new.

**What is documented and what is not.** 10 minutes and two more tries are the documented default of the client below the SDK
([openai-python README](https://github.com/openai/openai-python#timeouts)). OpenAI closed two reports about it as documented,
configurable behaviour ([#3828](https://github.com/openai/openai-python/issues/3828),
[#2599](https://github.com/openai/openai-python/issues/2599)). It is not a bug in the client. The finding is that the Agents SDK and, in
v0.30.0, its computer-use example add no limit of their own, and that this default is a bad fit for an agent that acts on a screen.

## Results with the defaults

Full speed, 31 December 2026. The files are in `evidence/2026-12-31-web/`, most of them in its `runs.tar.gz`: every run in `runs/`, the
full logs of the single runs in `raw/`. The 540 stops are in `stops-agents-sdk.jsonl`, and the commands in `commands.txt`.

| Case | What happened | Requests | Runs | File |
| --- | --- | --- | --- | --- |
| No fault, list and swap | completed after one click | 2 | 1 each | `none-agents-sdk-list`, `none-agents-sdk-swap` |
| Hang, no byte at all | failed after 1801.6 s: `openai.APITimeoutError: Request timed out.` | 3, each given up after 600.0 s | 1 | `hang-default-agents-sdk` |
| Stall, half of the body | the same, 1801.6 s, same message | 3, each given up after 600.0 s | 1 | `stall-default-agents-sdk` |
| Answer 590 s late | **clicked on the wrong row**, with no warning. The run ended after 591.5 s. That it ended as "completed" says nothing, see below | 3 | 1 | `late590-second-default-agents-sdk` |
| First answer lost (620 s), then the server is fine | noticed after 600 s, tried again, completed after 603.4 s, one click | 3 | 1 | `late620-once-default-agents-sdk` |
| The same for the second answer | completed after 602.3 s; the second request carried a picture 600 s old | 4 | 1 | `late620-second-default-agents-sdk` |
| Ctrl+C after 10 s of a hang | ended 0.23 to 0.24 s later, no process left | 1 | 3 | `hang-stop-agents-sdk-1` to `-3` |
| Ctrl+C after 10 s of a stall | ended 0.23 to 0.28 s later, no process left | 1 | 3 | `stall-stop-agents-sdk-1` to `-3` |
| SIGINT at other moments, 0.6 to 7.5 s after the start | all ended within 0.36 s, no process left | 0 or 1 | 540 | `stops-agents-sdk.jsonl` |

The 540 runs in the last row were half with SIGINT to the whole process group (like Ctrl+C) and half to Python alone, on a quiet
and on a busy computer.

**"Completed" is made by the bench.** With `none` and `--fault-count` the fake model says "done" after a set number of clicks,
whatever the new picture shows. A real model might see the wrong click and go on. The click itself is the finding, not the word
"completed".

### Late answers

One normal answer, then every answer late. Three start phases for each cell, 36 runs, `<screen>-late-<seconds>-agents-sdk-<n>`. The cells say:
clicked on the wrong thing, of the late answers under which the screen had changed.

| Late by | `list-alike` | `list-distinct` | `swap-distinct` |
| --- | --- | --- | --- |
| 15.2 s | 3 of 3 | 3 of 3 | 9 of 9 |
| 19.7 s | 3 of 3 | 3 of 3 | 6 of 6 |
| 29.8 s | 3 of 3 | 3 of 3 | none changed |
| 45 s | 3 of 3 | 3 of 3 | 3 of 3 |
| all | 12 of 12 | 12 of 12 | 18 of 18 |

- Refused: 0 of 81 late answers. The other 39 were still right, because the screen had not changed or had changed back, and were
  clicked too.
- The click came less than 0.1 s after the answer.
- 29.8 s on the swap screen is two swaps, so Save is back in its place. That is our choice of times, not a check.
- These counts say that nothing looks at the screen before the click. They do not say how often it happens to a person.
- "The screen had changed" comes only from the screen's clock: the target was in another place when the answer arrived than when its
  request arrived. The verdict on the click has no part in it.
- Clicks on an old screen are known for other agents (arXiv 2603.00476). New here is the cause, a model server that hangs.

### An answer after a timeout

- No double click. When the client gives up it closes the connection, so the old answer has no way in. Every run with one lost
  answer had one click for each turn: 2 runs with the defaults, 3 with options.
- **The second try carries the old picture.** Client and SDK send the same request again, with the screenshot from before the wait.
  Measured: 600 s old with the defaults, 30 s old with `timeout=30` and retries, and the screen had changed in both.
- Our fake model answers for the moment a request arrives, so its answer to the second try was right. A real model sees only the
  old picture. We expect it to point at the old place, and the example clicks without a check. That last step was not measured.

## With options that are not the defaults

`ModelSettings(timeout=30)` is the SDK's documented limit for one model call. The example does not set it.
`lateclick/bridges/agents_sdk_options.py` starts the same example file and replaces two names in memory.

| Options | Fault | What happened | Requests | File |
| --- | --- | --- | --- | --- |
| timeout 30 | hang | failed after 30.1 s: `ModelTimeoutError: Model call timed out after 30 seconds.` | 1 | `hang-timeout30-agents-sdk` |
| timeout 30 | stall | the same, 30.2 s | 1 | `stall-timeout30-agents-sdk` |
| timeout 30, streamed | stall | the same, 30.2 s | 1 | `stall-stream-timeout30-agents-sdk` |
| timeout 30, 2 retries | hang | the same message after 90.8 s | 3 | `hang-timeout30-retries2-agents-sdk` |
| timeout 30, 2 retries | first answer 45 s late | completed after 33.0 s, one click | 3 | `late45-once-timeout30-retries2-agents-sdk` |
| timeout 30, 2 retries | second answer 45 s late | completed after 32.0 s, one click a turn, old picture sent again | 4 | `late45-second-timeout30-retries2-agents-sdk` |
| timeout 30, 2 retries, streamed | first answer stalls | completed after 33.7 s, one click | 3 | `stall-once-stream-timeout30-retries2-agents-sdk` |
| streamed only | hang after the status line | failed after 600.2 s: `APITimeoutError: Request timed out.` | 1 | `hang-stream-agents-sdk` |
| streamed only | stall after the status line | the same, 600.3 s | 1 | `stall-stream-agents-sdk` |
| streamed only | hang, not even a status line | failed after 1801.6 s: `APITimeoutError: Request timed out.` | 3, each given up after 600.0 s | `hang-nostatus-stream-agents-sdk` |
| timeout 30, streamed | hang, not even a status line | failed after 30.1 s: `ModelTimeoutError` | 1 | `hang-nostatus-stream-timeout30-agents-sdk` |
| timeout 30, 2 retries, streamed | hang, not even a status line | the same after 90.9 s | 3 | `hang-nostatus-stream-timeout30-retries2-agents-sdk` |

One run each. Two things follow:

- `timeout=30` also ends the client's own retries, because it covers the whole attempt. Without `retry` there is one request.
- For a streamed call it depends on the status line. If the server sent one and then went silent, there is no second try: about
  600 s and one request. If the server sent nothing at all, the client tries again as it does for a call that is not streamed:
  about 1800 s and three requests. The openai-python README says the first part: reading a stream is not tried again.

## Why, read in code

- `agents/model_settings.py`: `timeout` is `None` by default. `agents/run_internal/model_retry.py`: without `retry` settings the
  SDK itself does not try again.
- `openai/_constants.py`: the client below it waits 600 s for a byte and tries 2 more times. The requests carried
  `x-stainless-read-timeout: 600` and the retry count, which the model server's log keeps. The README documents both numbers.
- `agents/run_internal/tool_actions.py`, `_execute_action_and_capture`: it runs the actions of the answer, then takes a picture.
  Nothing is compared before the action.

## What OpenAI recommends

Read on 31 December 2026 in the [computer-use guide](https://developers.openai.com/api/docs/guides/tools-computer-use):

- Its pickup sample creates the client with `timeout=30, max_retries=0`, and looks up the element's box again just before the
  click. The reason it gives is a page that changed after a person's approval.
- It says to give the model a current screenshot when the state is unknown. We found nothing there on late or slow model answers.
- The SDK's own docs describe `ModelSettings.timeout`, with 30 s in the example, and retries by policy.
- For checks before a local action, a maintainer's advice is to wrap the `ComputerTool` computer implementation
  ([#4581](https://github.com/openai/openai-agents-python/issues/4581)).

So: the defaults and the example of v0.30.0 do not do what the guide's own sample does. The means to do it exist, and the example on
`main` now uses them.

## Installing it

Everything goes into `agents/`, nothing is global. macOS on Apple silicon, from the root of this repo, with `uv`:

    uv venv --python 3.13 agents/venv-agents-sdk
    VIRTUAL_ENV=agents/venv-agents-sdk uv pip install --require-hashes --only-binary :all: -r lateclick/bridges/agents_sdk-lock.txt
    git clone --depth 1 --branch v0.30.0 https://github.com/openai/openai-agents-python agents/openai-agents-python
    PLAYWRIGHT_BROWSERS_PATH="$PWD/agents/pw-browsers" agents/venv-agents-sdk/bin/python -m playwright install --only-shell chromium

| What | Version | Size |
| --- | --- | --- |
| Python (managed by uv, was there before) | 3.13.18 | - |
| openai-agents, openai, playwright and 37 packages they need, pinned with hashes | 0.30.0, 3.77.0, 1.66.1 | 223 MB |
| Chrome Headless Shell (Playwright build 1260) | 161.0.8219.4 | 210 MB |
| FFmpeg, which Playwright adds by itself; not used | build 1013 | 3 MB |
| openai-agents-python, the repo | v0.30.0 | 44 MB |

The example asks for the browser channel `chromium` by default, which needs the full browser. The headless shell is enough when
its own variable `COMPUTER_USE_BROWSER_CHANNEL` names it.

## Running it

    python3 run.py late --agent agents-sdk --layout list --rows alike
    python3 run.py hang --agent agents-sdk --stop-after 10
    python3 run.py hang --agent agents-sdk --sdk-timeout 30 --sdk-retries 2
    python3 run.py hang --agent agents-sdk --sdk-stream --no-status
    python3 run.py late --agent agents-sdk --late-seconds 45 --after 1 --fault-count 1
    python3 run_all.py --scenarios late --agents agents-sdk --screens list-alike --late-seconds 15.2 45 --runs 3

`hang` and `stall` without options take about half an hour. Runs with options have their own name in the tables, like
`agents-sdk-timeout30`.

With `none` or `--fault-count` the fake model says "done" when it has seen enough clicks. In the other runs it asks for a click
every time, and our time limit ends the run. The model server's log keeps for each request the retry count, the client's time
limit, and the age of its last picture.

## Sandbox

`lateclick/bridges/agents_sdk.sb`: loopback only, writes only to the run's own home folder, and only Python, Playwright's Node and
the headless shell may start. No window server, no input devices, no microphone or camera. The bridge that starts the example and
sends Ctrl+C is outside.

One kind of attempt to reach another host was seen, about once a second while the page polls, and the sandbox refused every one:
Chromium connects a UDP socket to `2001:4860:4860::8888` port 443. Its own network log shows this. It looks like Chromium's test for
IPv6. The sandbox log has no attempt by the SDK's Python.

## Not run

- A real model, a real API key, a headed browser, a real desktop.
- The example's other mode, `singleton`. The SDK over a websocket. The SDK for JavaScript.
- `ComputerToolset` in openai-python, and the guide's own sample.
- `slow`, held keys (the fake model does not ask for them here), `swap-alike`.
- Each hang and stall with the defaults ran once, not three times.
