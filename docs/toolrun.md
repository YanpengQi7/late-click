# One program, one tool, one fault

`late-click toolrun` starts a program that calls a model and has one tool, and puts one fault between it and the model server. There is no
screen. It answers four questions about a client library or an agent framework:

1. How long until the caller gets an error when the model server hangs or a stream stalls?
2. How many requests are sent, and are they the same?
3. Does a stop return quickly, and is anything still running after it?
4. Does a late answer still run the tool?

Python 3.9, standard library only. Without installing, `python3 -m lateclick.toolrun` from a checkout does the same.

**The model is not real.** It is `lateclick/toolmodel.py`, which always asks for the tool once and then says that it is done. So this tests
the client and its settings. It says nothing about what a real model would answer.

## Try it

    late-click toolrun --fault hang --interrupt-after 3 -- python3 my_program.py

Without `--out FILE` the result is printed as JSON. With it, a summary is printed:

    program   ended after 3.1 s with exit code -2, 0.07 s after the interrupt
    mark      CANCELLED at 3.0 s
    requests  1 on /v1/chat/completions
      1       at 0.2 s, fault hang, client gave up after 2.8 s
    line      none
    alive     nothing

An exit code below 0 is the number of the signal that ended the program.

## What the program must do

- Ask the model with any text, and offer one tool, `append_line`, with one argument, `text`.
- When the tool is called, add the text as one line to the file in `LATE_CLICK_FILE`.
- Nothing else. It may print `LATE_CLICK_MARK ERROR` when its call fails and `LATE_CLICK_MARK CANCELLED` when it was stopped, each on a
  line of its own and with `flush=True`. Any name works. Each line of the file then also gets its time from that mark.

The model asks for `append_line(text="answer-N")`, and N is the number of the request it answers. So `answer-2` in the file means that the
answer to the second request was carried out, and two lines mean that the tool ran twice.

| Variable | What the program gets |
| --- | --- |
| `OPENAI_BASE_URL`, `OPENAI_API_BASE` | the proxy, with `/v1` |
| `ANTHROPIC_BASE_URL`, `GOOGLE_GEMINI_BASE_URL` | the proxy |
| `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `GOOGLE_GENERATIVE_AI_API_KEY` | `late-click-not-a-real-key` |
| `HOME` | a new, empty folder, or `--home FOLDER` |
| `LATE_CLICK_FILE`, `TMPDIR` | the file for the tool, and the folder of the run, which is deleted at the end |

Of your own environment it gets only `PATH` and the language. `--env NAME=VALUE` adds more. If a client reads another variable for its
address, give it there. The program must use one of the variables: the result has the path of each request, and no request means that
it talked to something else.

`--sandbox` (macOS) lets it connect to this computer only, and write only to its home folder and the folder of the run. Use it for code that
you did not write.

## The faults

`--fault` is `none`, `hang`, `stall`, `late` or `status`, with the meaning and the options of [proxy.md](proxy.md): `--seconds`, `--events`,
`--bytes`, `--status`. `--first-only` gives the fault to the first request, and the others are answered normally.

A request with `hang` or `stall` still goes to the fake model, so that the result can say whether it asked for a stream. The client cannot
tell.

## When a run ends

- The program ended. Then the run goes on for `--watch-after` seconds (5), because a late answer can still do something.
- `--interrupt-after S` sends SIGINT to the whole process group, as Ctrl+C does. If the program does not end, the run ends `--watch-after`
  seconds later. So this is also the longest time to return that can be measured.
- `--limit S` (90). A program that still waits then did not "hang for ever": say how long the limit was.

After that everything that is still running is ended, by its group and by its number.

## The result

| Field | Meaning |
| --- | --- |
| `exited_after_seconds`, `exit_code` | null if it did not end by itself |
| `exited_after_interrupt_seconds` | the time to return |
| `marks`, `last_lines` | the marks with their times, and the last 20 lines without keys, paths and names |
| `requests` | one entry for each request: `t` is its time from the start, the other times count from there. `gave_up_after` is when the client closed it, `same_body_as` the first request with the same body |
| `requests_still_open` | the client had not closed these at the end |
| `lines` | the lines of the file: `t` from the start, `after_marks` from each mark. Times are good to about 0.02 s |
| `alive_at_the_end` | the names of the processes of the group, the program too |
| `alive_outside_the_group` | the same for children with a group of their own. They are looked for every 2 s and at the interrupt, so one that was started and left alone in between is missed |
| `packages`, `name` | what you gave with `--package NAME=VERSION` and `--name`. It is not checked |

In `requests`, `thread` is about the Anthropic client: its tool runner lets the server keep the conversation. Its second request has only the
result of the tool, and `tool_offered` is null there.

## The formats

`lateclick/toolmodel.py` speaks four formats, each with and without a stream. Each was checked on 31 December 2026 with the real client, without
a fault: the program ended with exit code 0, sent two requests, and the file had the one line `answer-1`. The runs are in
`evidence/2026-12-31-clients/`.

| Format | Path | Checked with | Program |
| --- | --- | --- | --- |
| OpenAI Chat Completions | `/v1/chat/completions` | openai 3.77.0 | [openai-chat](../targets/openai-chat/main.py) |
| OpenAI Responses | `/v1/responses` | openai 3.77.0 | [openai-responses](../targets/openai-responses/main.py) |
| Anthropic Messages | `/v1/messages` | anthropic 2.25.0, its tool runner | [anthropic](../targets/anthropic/main.py) |
| Gemini | `/v1/models/NAME:generateContent`, `:streamGenerateContent?alt=sse` | google-genai 3.12.0 | [google-genai](../targets/google-genai/main.py) |

This shows that these clients accept the answers. It does not show that every other client does. `/v1beta/` and
`/v1/messages?beta=true` work too, but only our own tests used them.

## Run a target again

Each folder in `targets/` has the program, `requirements.txt`, and `requirements-lock.txt` with every package that was installed. For Node it is
`main.mjs`, `package.json` and `package-lock.json`. [frameworks.md](frameworks.md) has the results. Python 3.13:

    python3.13 -m venv agents/fw/venv-openai
    agents/fw/venv-openai/bin/python -m pip install -r targets/openai-chat/requirements-lock.txt
    mkdir -p agents/fw/home-openai
    python3 -m lateclick.toolrun --sandbox --home agents/fw/home-openai --name openai-chat --package openai=3.77.0 \
        -- agents/fw/venv-openai/bin/python targets/openai-chat/main.py

Add `--stream` at the end for a stream.

## Tests

    python3 -m unittest tests.test_toolmodel tests.test_toolrun

About a minute, on loopback only.
