# With a real agent and a real model

Everything else in this repository uses a scripted model. On 31 December 2026 we also ran `late-click check` with a real agent and
real models, to see whether the results hold there: 34 runs of the check, on one computer.

## What was run

- **The agent:** the Claude Code CLI 2.1.358 in print mode (`claude -p`). It is a coding agent, not a product for driving a screen. It
  got two small commands and nothing else: `look.py` prints the rows of the inbox with the pixel place of each Archive button, and
  `click.py X Y` clicks at a place. We wrote both for this test.
- **The models:** `claude-haiku-5-5`, and `claude-sonnet-5-6` in one series. The names are from the logs of the CLI. The three single
  runs named below have no such log; they were started with the same option, `--model haiku`.
- **The way:** the CLI talked to the real API through the proxy of `late-click check`. The proxy held one answer back, or sent nothing.
- **The page:** our test inbox. While the answer was held, one new message came in at the top and every row moved down by one. We
  decide when that happens, so the counts below are no rate of anything in daily use.

All reports, the scripts and the prompts are in [evidence/2026-12-31-real](../evidence/2026-12-31-real/summary.md).

## A late answer

Without a fault the right row was clicked in every run. With the answer held:

| Click tool | Prompt | Model | Held | Wrong click | Right click |
| --- | --- | --- | --- | --- | --- |
| by place, `click.py X Y` | look once, click once | haiku | 5 s | 3 of 3 | 0 |
| the same | the same | haiku | 19.7 s | 7 of 7 (a series of 5, and 2 single runs) | 0 |
| the same | the same | haiku | 45 s | 3 of 3 | 0 |
| the same | the same | sonnet | 19.7 s | 5 of 5 | 0 |
| the same, two buttons that swap | the same | haiku | 19.7 s | 1 of 1 | 0 |
| the same | **look again before every click** | haiku | 19.7 s | 5 of 6, see below | 1 |
| **by sender**, `click_from.py NAME` | look once, click once | haiku | 19.7 s | 0 of 5 | 5 of 5 |

### How to read it

**The wrong click comes from our click tool. It is not a fault of the CLI or of the model.** The model gave the right place for what
it had seen. `click.py` then clicked there, 19.7 s later, without looking. Any agent with a tool like that does the same, with any model.

**A prompt did not fix it.** We told the agent to look again before every click, and it did. But the second look also happens
before the model writes the click. The wait is on the answer that holds the click, so nothing can look after it any more. That is the
order of the steps, not a mistake of the model.

**A check at the moment of the click did fix it.** `click_from.py` finds the row by its sender when it clicks. The same late answer
then did no harm, 5 of 5.

**The sixth run with "look again" does not test this.** The CLI refused two commands that the model tried first, because our rules
allowed only the exact command `python3 look.py`. So the held answer, the third one, was a look and not a click. The agent then
looked at the new page and clicked the right row. The report says `not acted on`. We know the reason from the log of the CLI, not
from the report.

The agent cannot know that the click went wrong, because `click.py` prints only "clicked at". One run ended with these words: "Done. I
archived Alice's message by clicking its Archive button at (570, 20), the first row in the inbox. I didn't re-check the inbox
afterward, so the archive hasn't been confirmed on screen."

## A server that hangs or stalls

One run of each, with a limit of 900 s from us:

| Fault | What happened |
| --- | --- |
| hang, no byte at all | The CLI gave up on the request after 303.8 s and sent the same one again. It gave up on that after 303.5 s. The third was still open when our limit ended the run. Nothing was printed until then |
| stall, the answer stops after its first event | It gave up after 300.0 s without a byte and sent one new request. That one stalled too. The CLI ended after 604.5 s with exit code 1 and the line `API Error: The operation timed out.` |

These are measured values of one version in print mode, not a defect. They fit what
[its documentation](https://code.claude.com/docs/en/network-config#streaming-idle-watchdogs) says, read on the same day:

- With another address in `ANTHROPIC_BASE_URL`, as here, a stream without a byte is given up after 300 s. **Directly at the API the
  documented value is 180 s**, also for the first byte. So without our proxy the first wait should be shorter. We did not measure that.
- A request without any answer ends "after 5 to 6 minutes" on such a connection, and failed requests are tried again up to 10 times. A
  stream that stalls is tried again once.
- The settings are `API_TIMEOUT_MS` (the wait for the headers), `CLAUDE_STREAM_FIRST_BYTE_TIMEOUT_MS`,
  `CLAUDE_BYTE_STREAM_IDLE_TIMEOUT_MS`, `CLAUDE_STREAM_IDLE_TIMEOUT_MS` and `CLAUDE_CODE_MAX_RETRIES`. For a connection like ours the
  documentation says to set `API_TIMEOUT_MS` below 300000 to give up sooner. We did not test any of them.

We set no time limit. But the program that started the runs sets `API_TIMEOUT_MS=900000`, and the CLI most likely got it from there.
The default is 600000. Both are longer than the 300 s above, so this should not change the two rows. The reports do not hold it.

## What this does not show

- How often a real screen changes while an agent waits.
- How an agent behaves that sees pictures and has a tool of its own maker. This one read text.
- Any other CLI, version, model or mode. The hang and the stall ran once.
