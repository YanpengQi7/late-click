# Results

All runs are from 30 and 31 December 2026, on one Mac, at full speed, with a fake model. The versions are in
[README.md](README.md). Each number comes from the files in `evidence/`:

| Folder | What is in it |
| --- | --- |
| [2026-12-30](../evidence/2026-12-30/commands.txt) | the desktop agents: Stop, held keys, slow answers, repeated hangs and stalls |
| [2026-12-31](../evidence/2026-12-31/summary.md) | the desktop agents and the reference agents: the grid of late answers, one hang and one stall each |
| [2026-12-31-web](../evidence/2026-12-31-web/summary.md) | the agents in a browser: the same grid, hangs, stalls, timeouts, Stop |
| [2026-12-31-real](../evidence/2026-12-31-real/summary.md) | a real agent with real models, see [real-model.md](real-model.md). Not in the tables below |
| [2027-01-01-frameworks](../evidence/2027-01-01-frameworks/commands.txt) | client libraries and frameworks with one tool and no screen, see [frameworks.md](frameworks.md). Not in the tables below |

`commands.txt` in each folder has the commands. `python3 report.py evidence/2026-12-31/runs` builds the table again.

**Where the files are.** Each folder has all its runs in `runs.tar.gz`: `runs/` with a short record of each, `raw/` with the full logs
of a part. The runs that a page links to are also there as files. A name like `2026-12-30/runs/hang-deskdive` below is a file in the
archive if it is not next to it. To unpack: `tar -xzf runs.tar.gz`, and `shasum -a 256 -c SHA256SUMS` to check. `report.py` reads the
archive by itself.

## In one table

Full speed, one Mac, a scripted model. Every agent is unmodified and has its defaults, except where a row or a note says so.

| Agent | The server hangs | It stalls half way | Late answer, screen changed: clicked on the wrong thing | Stop during a hang |
| --- | --- | --- | --- | --- |
| [Freefall](freefall.md) 0.6.0, its brain | [ends after 120 s](../evidence/2026-12-30/runs/hang-freefall-1.json), says the model is too slow | [the same](../evidence/2026-12-30/runs/stall-freefall-1.json) | [0 of 31](../evidence/2026-12-31/summary.md) if the new thing looks different at that point, [30 of 31](../evidence/2026-12-31/summary.md) if it looks the same | [5 ms](../evidence/2026-12-30/runs/stop-freefall-1.json) |
| [DeskDive](deskdive.md) main at 68349a83, 21 commits after release 0.5.2, its control loop | [ends after 60 s](../evidence/2026-12-30/runs/hang-deskdive.json), clear message | [ends after 8 s](../evidence/2026-12-30/runs/stall-deskdive.json), clear message | [60 of 60](../evidence/2026-12-31/summary.md) | [under 2 ms](../evidence/2026-12-30/runs/hang-stop-deskdive.json) |
| [OpenAI Agents SDK](agents-sdk.md) 0.30.0, its computer-use example | [fails after 30 min](../evidence/2026-12-31-web/runs/hang-default-agents-sdk.json), 3 requests, silent until then | [the same](../evidence/2026-12-31-web/runs/stall-default-agents-sdk.json) | [42 of 42](../evidence/2026-12-31-web/summary.md) | [0.2 s](../evidence/2026-12-31-web/runs/hang-stop-agents-sdk-1.json) with Ctrl+C |
| the same with `timeout=30` | [fails after 30 s](../evidence/2026-12-31-web/runs/hang-timeout30-agents-sdk.json), clear message | [the same](../evidence/2026-12-31-web/runs/stall-timeout30-agents-sdk.json) | the call ends first, so [no late click](../evidence/2026-12-31-web/runs/late45-second-timeout30-retries2-agents-sdk.json) (2 runs, with 2 retries) | not run |
| [Stagehand](stagehand.md) 4.5.0, `act()` | [still waiting after 30 min](../evidence/2026-12-31-web/runs/hang-30min-provider.json), when we ended the run. That is its built-in OpenAI client; [a model function of ours](../evidence/2026-12-31-web/runs/hang-30min-callback.json) gave the same | [the same](../evidence/2026-12-31-web/runs/stall-30min-provider.json), and [the same](../evidence/2026-12-31-web/runs/stall-30min-callback.json) with our function | [45 of 45](../evidence/2026-12-31-web/summary.md), and 33 of 33 with its built-in OpenAI client | [0.03 s](../evidence/2026-12-31-web/runs/hang-stop-browser-callback-1.json) with `browser.close()`; `stagehand.close()` [had not returned after 10 min](../evidence/2026-12-31-web/runs/hang-stop-close-10min-callback.json) |
| the same with `timeout: 10000` | [throws after 10 s](../evidence/2026-12-31-web/runs/hang-timeout-callback.json), clear message | [the same](../evidence/2026-12-31-web/runs/stall-timeout-callback.json) | [0 of 12](../evidence/2026-12-31-web/runs/late-timeout-callback-45-1.json) | not run |

Please read the table with these notes:

- **"45 of 45" shows that there is no check. It is not a rate.** The fake screen changes when we say so. How often a real page changes
  during a wait is another question, and we did not measure it.
- **A default is often a choice.** The 10 minutes and two retries under the Agents SDK are documented by OpenAI. Stagehand has a list
  of calls without a limit in its code. In both, one option fixes the hang, and the table shows it.
- **One setting is not a default.** Stagehand waits for a quiet page before it looks. Our page is never quiet, so that wait was cut
  from 5 s to 0.5 s. [stagehand.md](stagehand.md#one-setting-that-is-not-the-default) has the control runs.
- **The model was scripted.** It always gave the right place for the moment of the request. [real-model.md](real-model.md) has the runs
  with a real model.
- **Parts of products, not all of them.** Freefall without its Mac app, DeskDive on its own fake desktop, the shipped example of the
  Agents SDK, Stagehand in local mode. Real desktops and hosted services were not run.
- **Few runs.** Three start moments for each delay and screen. The long hangs ran once or twice.

## If you use one of these tools

- Set a time limit on every model call. Stagehand: `act("...", { timeout: 30000 })`. Agents SDK: `ModelSettings(timeout=30)`.
- Use the limit of the tool, not one around it. With `Promise.race` around `act()` the caller stopped waiting, and the late click
  [still happened](../evidence/2026-12-31-web/runs/late-stop-race-callback-1.json), 6 of 6.
- To stop Stagehand during a hang, call `browser.close()`, and do not wait for `stagehand.close()` first.
- Test Stop while the model hangs, not only while it works.
- Check the target in the click tool, right before the click. A prompt to look again did not help, see [real-model.md](real-model.md).
- After a retry, take a new picture. With the Agents SDK the second try carried one that was 600 s old, see
  [agents-sdk.md](agents-sdk.md#an-answer-after-a-timeout).

## Late answers

One normal answer, then every answer 15.2, 19.7, 29.8 or 45 s late, from three start moments each. Each cell says how many
answers were **clicked on the wrong thing, of the late answers under which the screen had changed**.

| Agent | `list-alike` | `list-distinct` | `swap-alike` | `swap-distinct` |
| --- | --- | --- | --- | --- |
| `naive` (reference, no check) | 12 of 12 | 12 of 12 | 18 of 18 | 18 of 18 |
| `careful-wait` (reference, checks before the click) | 0 of 12 | 0 of 12 | 0 of 18 | 0 of 18 |
| Freefall | 12 of 12 | 0 of 12 | 18 of 19 | 0 of 19 |
| DeskDive | 12 of 12 | 12 of 12 | 18 of 18 | 18 of 18 |
| Agents SDK example | 12 of 12 | 12 of 12 | not run | 18 of 18 |
| Stagehand `act()`, own model function | 12 of 12 | 12 of 12 | not run | 21 of 21 |
| Stagehand `act()`, built-in OpenAI client | 12 of 12 | not run | not run | 21 of 21 |

[running.md](running.md#the-screens) describes the screens. In short: in `list` a new message pushes the rows down, in `swap`
two buttons change places; `alike` means that the new thing looks the same at the click point.

How to read this:

- **It shows whether there is a check. It is not a rate.** "45 of 45" for Stagehand (the three cells of its first row) means
  that nothing looked at the page before the click. We chose when the screen changes. How often a real page changes during a
  wait was measured by others, see [related-work.md](related-work.md): 0.4% within 30 s on fully loaded public pages. Lists that keep
  changing, like an inbox, were not measured there or here.
- That a late answer can click the wrong thing is not a new finding, see [related-work.md](related-work.md#stale-clicks).
- "The screen had changed" comes from the clock of the screen only: the target was in another place when the answer arrived
  than when its request arrived. The verdict on the click has no part in it.
- Late answers under which nothing had changed are not in the table. They are in the summaries.
- Freefall compares the pixels near the click point. So it refuses exactly where the new content looks different there. One
  answer of `swap-alike` and one of `swap-distinct` were refused by another check, for the same click again.
- `careful`, the reference agent that gives up after 5 s, got no late answer at all.
- `selfHeal: true` changed nothing for Stagehand. `timeout: 10000` did: 0 of 12 late answers were clicked.

## Hang and stall

"Hang": the server takes the request and sends nothing useful. "Stall": it sends half of an answer, then nothing.

| Agent | Hang | Stall | What the caller is told | Requests in the hang | Files |
| --- | --- | --- | --- | --- | --- |
| Freefall | ends after 120 s, the limit for the whole task (4 runs) | the same (4 runs) | "Task exceeded its time limit The model on this computer is too slow: pick a smaller model." | 1 | `2026-12-30/runs/hang-freefall-*`, `stall-freefall-*`, `2026-12-31/runs/list-alike-hang-freefall-1`, `-stall-` |
| DeskDive | ends after 60 s (4 runs) | ends after 8 s (4 runs) | "Model deadline exceeded" and "model_stalled" | 1 | `2026-12-30/runs/hang-deskdive`, `hang-2-`, `hang-3-`, the same for `stall`, and `2026-12-31` as above |
| Agents SDK example | fails after 1802 s (1 run) | the same (1 run) | "openai.APITimeoutError: Request timed out." | 3 | `2026-12-31-web/runs/hang-default-agents-sdk`, `stall-default-agents-sdk` |
| the same with `timeout=30` | fails after 30 s (1 run) | the same (1 run) | "Model call timed out after 30 seconds." | 1 | `hang-timeout30-agents-sdk`, `stall-timeout30-agents-sdk` |
| Stagehand `act()` | still waiting after 30 min, when we stopped it (2 runs) | the same (2 runs) | nothing | 1 | `hang-30min-*`, `stall-30min-*` |
| the same with `timeout: 10000` | throws after 10 s (2 runs) | the same (2 runs) | "act() timed out after 10000ms while waiting for act inference" | 1 | `hang-timeout-*`, `stall-timeout-*` |

## Stop during a hang or a stall

| Agent | How | Until it ended | Runs | Files |
| --- | --- | --- | --- | --- |
| Freefall | the message its app sends for Stop | 4 to 5 ms | 9 | `2026-12-30/runs/stop-freefall-*`, `stall-stop-freefall-*`, `hold-stop-freefall-*` |
| DeskDive | `stop()` of its control handle | under 2 ms | 6 | `2026-12-30/runs/hang-stop*-deskdive`, `stall-stop*-deskdive` |
| Agents SDK example | Ctrl+C | 0.23 to 0.28 s, at 540 other moments up to 0.36 s | 6 and 540 | `2026-12-31-web/runs/*-stop-agents-sdk-*`, `stops-agents-sdk.jsonl` |
| Stagehand | `browser.close()` | 0.03 to 0.04 s | 6 | `2026-12-31-web/runs/hang-stop-browser-*` |
| Stagehand | `browser.disconnect()` | 10 s | 6 | `hang-stop-disconnect-*` |
| Stagehand | `stagehand.close()` | not in 30 s, not in 610 s | 6 and 2 | `hang-stop-close-*` |

After `stagehand.close()` a late answer was still clicked, 6 of 6 (`late-stop-close-*`). It came 10 s after the call, and the click about
10.5 s after it. After `browser.disconnect()` it was clicked if it came within the 10 s, 6 of 6 (`late-stop-disconnect-*`), and not if
it came later, 0 of 6 (`late-past-bound-disconnect-*`).

## Held keys

Only two of the agents can hold a key. Freefall kept Shift down for 119.7 s, the whole hang, in 3 of 3 runs
(`2026-12-30/runs/hold-freefall-*`). DeskDive holds a key for 10 s at most, and asks the model only after that
(`2026-12-30/runs/hang-hold-deskdive`, 1 run).

## Not in these results

- A real desktop, a page of somebody else. For a real model see [real-model.md](real-model.md).
- The full products of the desktop agents. Each page says which part was run.
- More than one machine, more than one version of each agent.
- The third-party agents on Linux or Windows. They run on macOS only, because their sandbox is `sandbox-exec`. The rest is plain Python.
