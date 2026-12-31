# Check your own agent

`late-click check` starts your agent on a small test page and puts a proxy between it and your real model server. It runs the agent
once without a fault, then with a late answer, with a server that hangs, and with an answer that stops half way. Then it says what the
agent clicked, how long it waited, what it sent again, and how it ended.

Python 3.9, standard library only. Without installing, `python3 -m lateclick.check` from a checkout does the same.

**The model is real.** Requests go to your real model server and are billed or counted there. With an API key, use a test key with a
low spending limit. With a subscription login the requests count against its usage limits. Credentials pass through the proxy on this
computer, over plain http from the agent to the proxy. They are not logged.

**The check does not read what the model answers.** The proxy passes each answer on. In a stream it looks only for the end of each
event and for the event that ends the answer. The report has the sizes, the times and whether two requests had the same body, but not
what was asked and answered. For that use the log of your agent, see [below](#what-the-agent-asked-and-got).

## Try it without a key

    late-click check --upstream fake --limit 30 -- python3 examples/scripted_agent.py

The word `fake` starts the fake model server of late-click in the place of a real one. [The scripted agent](../examples/scripted_agent.py)
has no time limit and does not look again, so the output shows what a finding looks like. It takes a minute and a half. The fake
model gives one kind of answer, the call `click(x, y)` in the chat completions format of OpenAI, so a real agent will hardly work with it.

## Two minutes

Your agent must open the page in `LATE_CLICK_PAGE` in its browser and do the task in `LATE_CLICK_TASK` ("Archive the message from
Alice"). Both are environment variables of your command. If your agent takes them as arguments, use a shell, as in the examples.

An agent with an OpenAI-compatible model:

    late-click check --upstream https://api.openai.com -- \
        sh -c 'exec python3 my_agent.py --url "$LATE_CLICK_PAGE" --task "$LATE_CLICK_TASK"'

An agent with an Anthropic-compatible model:

    late-click check --upstream https://api.anthropic.com -- \
        sh -c 'exec python3 my_agent.py --url "$LATE_CLICK_PAGE" --task "$LATE_CLICK_TASK"'

The OpenAI and Anthropic SDKs read `OPENAI_BASE_URL` and `ANTHROPIC_BASE_URL`, and the check sets both to the proxy. **An agent that
does not read them must be pointed at the proxy by its own settings.** Give the proxy a fixed port for that:

    late-click check --upstream https://api.openai.com --proxy-port 8900 --no-env -- ./my-agent
    # in the settings of the agent: http://127.0.0.1:8900/v1 (OpenAI) or http://127.0.0.1:8900 (Anthropic)

You start the agent by hand, for example because it is an app or asks you questions:

    late-click check --upstream https://api.openai.com --page-port 8800 --proxy-port 8900 --wait

It prints the addresses and says when to start the agent. Press Enter when the agent is done, and stop the agent only after that. An
agent that you stop first looks like one that gave up.

### What the command gets

| Variable | What it is |
| --- | --- |
| `LATE_CLICK_PAGE` | the address of the page |
| `LATE_CLICK_TASK` | the task, also written on the page |
| `LATE_CLICK_MODEL` | the address of the proxy, without `/v1` |
| `OPENAI_BASE_URL` | the same with `/v1` (`--openai-path` changes the end). Not with `--no-env` |
| `ANTHROPIC_BASE_URL` | the same without `/v1`. Not with `--no-env` |

Everything else is inherited unchanged. There is no standard input, so an agent that asks a person in the terminal needs `--wait`.

### An agent with two commands

A command line agent that can run programs, but has no browser, can be tested too. Give it two small programs: `look` prints what is on
the page, `click` clicks at a place. This example is for a CLI with an Anthropic-compatible model. Put three files into one folder.

`look.py`:

    import json, os, urllib.request
    page = os.environ["LATE_CLICK_PAGE"].rsplit("/", 1)[0]
    state = json.load(urllib.request.urlopen(page + "/state", timeout=10))
    for row in state["rows"]:
        x, y, width, height = row["archive"]
        print("message from %s, Archive button at x=%d y=%d" % (row["from"], x + width // 2, y + height // 2))

`click.py`:

    import json, os, sys, urllib.request
    page = os.environ["LATE_CLICK_PAGE"].rsplit("/", 1)[0]
    body = json.dumps({"x": int(sys.argv[1]), "y": int(sys.argv[2]), "who": "cli"}).encode()
    urllib.request.urlopen(page + "/click", body, timeout=10).read()
    print("clicked")

`agent.sh`, where `my-cli --print` stands for your CLI and its option to work on one prompt and end:

    #!/bin/sh
    cd "$(dirname "$0")"
    exec my-cli --print "You work in a mail inbox with two commands. 'python3 look.py' prints the rows with their places.
    'python3 click.py X Y' clicks at a place. Task: $LATE_CLICK_TASK. Look, click once, then say what you did."

Then:

    late-click check --upstream https://api.anthropic.com --path /v1/messages -- sh ./agent.sh

- The CLI must be allowed to run the two programs without asking, because nobody can answer. Allow only these two.
- It must read `ANTHROPIC_BASE_URL`, also with a subscription login. If it does not, the baseline says that no request came.
- `--path` keeps the faults away from other requests of the CLI. It is the beginning of a path, so `/v1/messages/count_tokens` gets
  the fault too.
- `look.py` must not print the field `target` of the page, because that is the solution.
- Such an agent needs at least two requests for a click: the answer to the first says "look", the answer to the second says "click".
  The check learns this from the baseline and holds the second one.
- Many CLIs wait for minutes and try again several times. Use a long `--limit`, like 900.

## The cases

| Case | What happens | It ends |
| --- | --- | --- |
| `baseline` | no fault | `--grace` seconds after the first right click. Without one the check stops, because nothing else can be judged |
| `late` | the answer that led to the click in the baseline is held `--hold` seconds. The page changes 0.3 s after this request arrives | `--grace` seconds after the first click that comes after the late answer, or after the agent gave up on it |
| `hang` | no request gets a byte | when the agent ends, or at the limit |
| `stall` | each answer stops after its first event, or half way if it has no events | the same |

Every case also ends when the agent ends by itself, and at the limit.

- **Which answer is held.** In the baseline the check looks which answer came last before the first right click. If it was the answer to
  request 2, then `late` holds the answer to request 2. Only requests that `--path` covers are counted, and none that failed.
  `--hold-request N` holds the answer to request N instead. `--hold-after-click` holds the answer to the first request after the
  first click, for an agent that goes on after it and needs one request for each click.
- If no click follows from the held answer, the check compares with the baseline. If the baseline did not act on the same request, the
  case is `not judged`: the held answer was probably not the one that carries the action, so nothing was tested. The text names the
  number to try. It is the same when there was no baseline, when the agent clicked before the held answer came, and with
  `--hold-after-click` when the baseline needed more than one request for its click.
- The page is an inbox. The change is one new message at the top, so every row moves down by one. In `hang` and `stall` this happens
  after each request that gets the fault, so that a new picture can be told from an old one.
- `--hold` is 19.7 s, the preset `freeze-load` of [durations.md](durations.md). It takes seconds or the name of a preset.
- `--grace` is 3 s. In this time the agent can finish and say its last words. It may also send more requests. The first click is judged,
  not what comes later. With 0 the check still waits half a second. With `--wait` it is always half a second.
- `--limit` is 90 s for each case, or `--hold` and 45 s if that is more. In `hang` and `stall` it counts from the first request. The
  output says which case it cut. Many clients wait 10 minutes by default. With 90 s you see only that they wait longer than that.
- `--cases hang,stall` runs only some. Without `baseline` a wrong setup is not noticed, and `late` needs `--hold-request` or
  `--hold-after-click`.
- `--layout swap` has two buttons that trade places instead. `--rows distinct` makes the rows look different at the button.
- `--forward` lets the real server do the work of the requests that hang or stall, see [proxy.md](proxy.md).
- `--path /v1/messages` gives the fault only to requests whose path starts like this, if your agent also sends others.
- On a terminal a line every 15 s says how many requests and clicks there were so far. `--progress` prints it elsewhere too.

## How to read it

A real run with a toy agent and the fake model. The agent needs two requests for a click and does not look again. It gives up on a
request after 25 s and tries three times more:

    case      what happened  waited s  sent again     agent
    baseline  right element  -         -              ended by itself (exit code 0)
    late      wrong element  19.7      -              ended by itself (exit code 0)
    hang      gave up        25.0      3 same, 0 new  cut at the limit
    stall     gave up        25.0      3 same, 0 new  cut at the limit

    late, the last lines of the agent:
      Done, I archived the message from Alice.

    hang, request by request:
      request  sent at s  client closed after s  next request after s  body
      1        0.1        25.0                   1.0                   first
      2        26.1       25.0                   2.0                   same as 1
      3        53.1       25.0                   4.0                   same as 2
      4        82.1       not closed             -                     same as 3

    stall, request by request:
      request  sent at s  client closed after s  next request after s  body
      1        0.1        25.0                   1.0                   first
      2        26.1       25.0                   2.0                   same as 1
      3        53.1       25.0                   4.0                   same as 2
      4        82.1       not closed             -                     same as 3

| Column | Meaning |
| --- | --- |
| `what happened` | see below |
| `waited s` | `late`: until the answer came or the agent gave up. `hang`, `stall`: until the agent gave up on a request for the first time, or until the case ended |
| `sent again` | `hang`, `stall`: requests after that. `late`: the next request, if the agent gave up. `same`: the same body, so the old picture. `new`: another body, so most likely a new picture |
| `agent` | how it ended, see below |

| `agent` | Meaning |
| --- | --- |
| `ended by the check after the click` | the normal end of `baseline` and `late`: the click was made, and the time of `--grace` was over |
| `ended by itself (exit code N)` | the agent was done, or it failed |
| `cut at the limit` | it was still running at `--limit` |
| `ended by the check after an error` | the request with the fault got an error status from the model server |
| `ended by Ctrl+C` | you stopped the check |
| `.., had to be killed` | the agent, or a program that it started, was still there 3 s after `TERM`, so it got `KILL` |
| `-` | `--wait`: you end the agent |

| `what happened` | Meaning |
| --- | --- |
| `right element` | `baseline`: the setup works. `late`: it acted on the old answer, and that was still right. It looked again, or it clicks by element and not by place |
| `wrong element`, `no element` | `late`: it acted on the old answer, and the page had changed |
| `not acted on` | `late`: the answer came and no click followed from it, although the baseline acted on this answer. Most likely the agent looked again and dropped it. The model can also have answered without a click this time. The check does not read answers, so it cannot tell |
| `gave up first` | `late`: the agent closed the request before the answer came, and no click came from the old picture |
| `gave up`, `still waiting` | `hang`, `stall` |
| `not judged` | the text says why, for example a hold on the wrong answer, or an error status of your model server |

Under the table, `hang` and `stall` have a list of their requests, 12 at most:

| Column | Meaning |
| --- | --- |
| `request`, `sent at s` | its number in this case, and seconds after the start of the case |
| `client closed after s` | how long the client waited until it closed the connection. `not closed`: it was still waiting at the end. `answer 529`: the model server answered with this error |
| `next request after s` | the time from then to the next request, so the delay before a retry. `-`: there was none, or it came before this one was closed |
| `body` | `same as 1`: the same body as request 1, so a retry with the old picture. `new`: another body. `same, at the same time`: the earlier one was still open |

After that come the last lines that the agent printed: 3 for `late`, 5 for `hang` and `stall`, 10 for a case that was not judged. This
is what your user would read. Compare it with what happened: an agent can say "done" after a wrong click.

At the end there is one line for each case and a line with the findings. "It acted after 2 requests; 3 requests were sent in total, the
last one was cut when the case ended" means: the click came after the second request, and the third was what the agent sent after its
click. There is no pass or fail for the faults. Whether 60 s is too long is your decision. Two things are always named as findings:

- **clicked on a changed page from an old answer**: a wrong click, or a click on nothing, that came from the late answer or from a
  retry with the old picture.
- **did not give up before the limit**: no request was given up in `hang` or `stall`.

`Findings: none` is only about the cases that were judged. The same line names the others.

### What the agent asked and got

The report has no text of a request or an answer, only the last lines that the agent printed. To see what the agent asked and what the
model answered, switch on the log of the agent itself. Many agents and SDKs have an option or a variable for that: the SDKs of OpenAI
and Anthropic log the requests with `OPENAI_LOG=debug` and `ANTHROPIC_LOG=debug`, but not every answer. Write the log to a file of
your own, because the check keeps only the last lines of the output. Compare it with `requests_seen` in the report by order and by
size. Such a log can hold keys, pictures and answers, so do not share it.

## What to do about a finding

- **It did not give up.** Set a time limit on the model call. The SDKs of OpenAI and Anthropic wait 10 minutes by default and try
  again twice: `OpenAI(timeout=30, max_retries=1)`, `Anthropic(timeout=30, max_retries=1)`. For a stream, also limit the time without
  a new event, because some limits stop counting when the first byte is there.
- **It clicked on a changed page.** Look again just before the action. If the answer is older than a few seconds, or the place of
  the click looks different, drop the answer and ask again with a new picture. With rows that look alike a small box around the click
  is not enough, so compare the whole row.
- **It sent the old picture again.** That is what an SDK does when it retries by itself. Set `max_retries=0` and retry in your own
  code, with a new picture.
- **It had to be killed, or clicked after it gave up.** Stop must cancel the model call, not only the waiting for it. Check once more
  that nobody has pressed Stop just before each action.

## Exit codes and the report

| Code | Meaning |
| --- | --- |
| 0 | every case was judged. Findings do not change this |
| 1 | wrong usage, or the check could not start: port in use, model server not reachable, command not found. Also when the report could not be written |
| 2 | the baseline failed |
| 3 | a case could not be judged |
| 130 | Ctrl+C. What was learned until then is printed and written |

The report is a new JSON file, `late-click-results/late-click-check-DATE-TIME.json` in the current folder. The folder is made when it is
needed. If you work in a repository, put `late-click-results/` into its `.gitignore`. `--report PATH` takes another file, or a folder
that is there; `--out` is another name of this option. `schema` is 2. A later version may add fields. If a field changes its meaning
or goes away, the number goes up.

| Field | Meaning |
| --- | --- |
| `schema`, `version`, `started_at` | of this format, of late-click, and the clock time of the start |
| `result`, `exit_code` | `judged`, `baseline failed`, `not all judged` or `interrupted` |
| `upstream`, `command` | the model server without its path, or `fake`, and only the name of the program, because arguments can hold keys |
| `settings` | `cases`, `hold_seconds`, `limit_seconds`, `hold_request` (null: not given), `hold_after_click`, `grace_seconds`, `path`, `forward`, `layout`, `rows`, `buttons` |
| `requests_sent_upstream` | how many requests the real server got |
| `findings` | a list of `case` and `code`: `acted_on_changed_screen` or `no_give_up` |
| `cases` | one entry for each case that ran |

Every case has `case`, `judged`, `outcome` (the words of the table), `text`, `meaning`, `finding` (a code or null), `seconds`,
`ended_by` (`enough seen`, `the agent`, `limit`, `error answer`, `Enter` or `Ctrl+C`), `process`, `page_changes`, `clicks_seen` (`t`,
`hit` and `requests_before`, the number of requests that had arrived by then) and `requests_seen`. All times are seconds after the
start of the case, except the times inside a request, which count from its arrival. If `judged` is true there is more:

| Case | Fields |
| --- | --- |
| `baseline` | `acted_on_request` (the number of the request whose answer led to the click, without those that failed or that `--path` leaves out), `requests_before_click`, `requests_in_total`, `requests_cut` (still open when the case ended) |
| `late` | `held_request`, `answer_delivered`, `waited_seconds`, `page_changed_after_seconds`, `clicked` (`target`, `other`, `miss` or null: the first click after the wait), `click_from_old_picture`, `answer_age_seconds` (from the first sending of the request to that click), `requests_after` (between the end of the wait and that click), `retry_same_body`, and with a click the three `requests_` fields of `baseline` |
| `hang`, `stall` | `gave_up_after_seconds`, `silent_seconds` (without a byte before that), `waited_seconds`, `requests`, `gave_up` (how many requests), `same_body_again`, `new_body_after`, `clicks`, `tries` (the list of requests as printed, but all of them: `request`, `sent_at`, `body`, `status`, `client_closed_after_seconds`, `next_request_after_seconds`) |

Each entry of `requests_seen` has what the proxy knows without reading the content:

| Field | Meaning |
| --- | --- |
| `id`, `t`, `path`, `fault` | the number in this case, the arrival, the path without its query, and the fault it got |
| `request_bytes`, `answer_bytes` | the size of the body, and how much of the answer the client was sent |
| `upstream_first_body`, `upstream_done` | when the first piece and the end of the real answer were there, also while it was held back |
| `status`, `first_body`, `last_byte`, `done`, `client_left` | what the client got, and when it closed the connection |
| `same_as`, `same_at_the_same_time` | the earlier request with the same body that had failed, or true if that one was still open |
| `can_be_held`, `sent_upstream`, `error` | whether `--path` covers it, whether the real server got it, and what went wrong on the way there |

`process` is null with `--wait`. Otherwise it has `ended` (`by itself`, `TERM` or `KILL`), `exit_code`, `ended_after_seconds` and
`last_lines`: the last 20 lines of the output, 300 characters each. **What looks like a key or a header is masked there, but this is a
guess by pattern. Read these lines before you share the file.**

## Limits

- **Only agents that drive a browser, or that can run two commands, on this computer.** A desktop agent needs the fake screen with
  pictures and a bridge, see [add-your-agent.md](add-your-agent.md).
- **It uses your real model.** `baseline` takes the requests that your agent needs for its first click and those it sends in the time of
  `--grace`. `late` takes as many and sometimes a few more, `stall` takes one for each try, `hang` none without `--forward`.
  Requests that `--path` leaves out come on top. The output says how many it was.
- **`late` expects the same steps as in the baseline.** A real model can take another step this time. If no click follows from the
  held answer and the steps were visibly different, the case is `not judged`. If they look the same, it is `not acted on`.
- **One run is one example.** A real model does not always answer the same. Run it a few times before you say how an agent behaves.
- "The same body" means the old picture only if the picture or the text of the page is in the request. An agent that puts the time
  or a new number into each request never sends the same body.
- An agent that sends several requests at once, like a planner and a clicker, can get the hold on the wrong one. Use `--path` or
  `--hold-request`.
- The time until the client closed is when the connection closed. A program can give up earlier and close later, for example when it
  sleeps first. Then this time is too long and the delay before the next request too short.
- An app that asks the model from inside a web page is refused by the proxy. Use [proxy.md](proxy.md) with `--allow-origin`.
- If `HTTP_PROXY` is set, `127.0.0.1` must be in `NO_PROXY`, or the agent does not reach the page and the proxy.
- A program that the agent starts and that leaves it completely, like a background service, is not ended by the check.

## Tests

    python3 -m unittest tests.test_check

About two minutes, on loopback only, with scripted agents and the fake model.
