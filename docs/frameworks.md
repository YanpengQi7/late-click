# What client libraries and agent frameworks do when the model server hangs

We put one fault between a small program and its model server, and measured how long the caller waits, what is sent again, what a stop leaves
behind, and whether a late answer still runs the tool. Each program in [targets/](../targets/) is one library or framework with its default
settings and one tool, except for the [telemetry](#default-settings-with-two-exceptions) of CrewAI and of the Agents SDK. The model is fake, so
this is about the client code. It does not say how often a real server hangs.

The versions are the newest ones from the last days before the runs, which were made on 1 January 2027 (UTC). Python is CPython 3.13.18, Node is
Node.js 22.24.0.

### Default settings, with two exceptions

The sandbox of these runs allows no connection to the outside. So all runs of the OpenAI Agents SDK had its tracing switched off, and all runs of
CrewAI, except where the page says so, had its telemetry and its tracing switched off. For CrewAI that changes what Ctrl+C does, [see
below](#crewai-with-its-telemetry-on).

## In one table

- **Hang**: the server accepts the request and never answers. **Stall**: a stream starts and then stops. Both times are from the first request to
  the error, in min:s or in seconds.
- **Still waiting**: no error when we ended the run, 45 min after the program started.
- **Requests**: for a hang / for a stall. All requests of one run had the same body.
- **Stop**: a stop during a hang. For Ctrl+C, the time until the process is gone. For a cancel from code, "at once" means that the caller is back
  in less than 0.05 s. "Clean" means that no request and no process was left.
- **Late answer**: in how many runs the tool ran when the answer came after the caller's timeout, and after the stop.
- **Fix**: the documented option, and the time to the error with it, for a hang and for a stall.
- ¹ One run for each call style in the row, sometimes one more. Where a cell has no ¹, each call style ran 5 times and n is the total. In the
  column Fix, where there is an n, it ran 2 or 3 times.
- ² The client has no time limit by default, and Google [says in its
  source](https://github.com/googleapis/js-genai/blob/v3.12.0/src/_api_client.ts#L62-L72) that its server has one: 10 min, and 20 min for a
  stream. Our fake server has none. So these cells are about a server, a gateway or a network path that never ends the request.

| Library and call | Hang | Stall | Requests | Stop | Late answer ran the tool: after timeout, after stop | Fix | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **openai** 3.77.0, Python: Chat Completions and Responses, sync and async | 30:01 ¹ | 10:00 ¹ | 3 / 1 | Ctrl+C 0.06–0.11 s (n = 20), task cancel at once (n = 20), clean | 0 of 40, 0 of 40 | `timeout=30, max_retries=0`: 30.0 s ¹ | `documented default` ([10 min, 2 retries](https://github.com/openai/openai-python/blob/v3.77.0/README.md#timeouts)) |
| **anthropic** 2.25.0, Python: tool runner, sync and async | 30:01 ¹ | 5:00 ¹ | 3 / 1 | Ctrl+C 0.14–0.21 s (n = 10), task cancel at once (n = 10), clean | 0 of 20, 0 of 20 | `timeout=30, max_retries=0`: 30.0–30.1 s ¹ | `documented default` ([10 min, 5 min in a stream](https://platform.claude.com/docs/en/cli-sdks-libraries/sdks/python#timeouts)) |
| **google-genai** 3.12.0, Python: automatic function calling, sync and async, with and without aiohttp 3.14.5 | still waiting after 45 min ¹ ² | still waiting after 45 min ¹ ² | 1 / 1 | Ctrl+C 0.04–0.10 s (n = 10), task cancel at once (n = 20), clean | 0 of 30, 0 of 30 | `HttpOptions(timeout=30000)`: 30.0–30.6 s ¹ | `known, open` ([#2705](https://github.com/googleapis/python-genai/issues/2705): "With no timeout set the read hangs forever") |
| **openai** 7.83.0, Node: Responses | 15:05 ¹ | 5:01 ¹ | 3 / 1 | Ctrl+C 0.02–0.03 s (n = 10), `AbortSignal` at once (n = 10), clean | 0 of 10, 0 of 10 | `timeout: 30000, maxRetries: 0`: 30.0 s ¹ for a hang, but 5:01 ¹ for a stall, [see below](#node-has-its-own-limit-of-5-minutes) | `documented default` ([10 min, 2 retries](https://github.com/openai/openai-node/blob/v7.83.0/README.md#timeouts)), but Node's limit comes first |
| **@anthropic-ai/sdk** 1.25.0, Node: tool runner | 15:05 ¹ | 5:00 ¹ | 3 / 1 | Ctrl+C 0.02–0.03 s (n = 10), `AbortSignal` at once (n = 10), clean | 0 of 10, 0 of 10 | `timeout: 30000, maxRetries: 0`: 30.0 s ¹ for a hang. With `streamIdleTimeout: 30000` also 30.0 s ¹ for a stall | `documented default` ([10 min, 5 min in a stream, and Node's limit](https://platform.claude.com/docs/en/cli-sdks-libraries/sdks/typescript#timeouts)) |
| **@google/genai** 3.12.0, Node | still waiting after 45 min ¹ ² | still waiting after 45 min ¹ ² | 1 / 1 | Ctrl+C 0.02–0.03 s (n = 10), `AbortSignal` at once (n = 10), clean | 0 of 10, 0 of 10 | `httpOptions: { timeout: 30000 }`: 30.0 s ¹ | `documented default` ([no limit, in a comment in the source](https://github.com/googleapis/js-genai/blob/v3.12.0/src/_api_client.ts#L62-L72)) |
| **LangChain** 1.7.1, Python, on LangGraph 1.3.6: `ChatOpenAI` (langchain-openai 1.8.11) with `invoke` and `ainvoke` | still waiting after 45 min ¹ | no stream | 1 / – | Ctrl+C 0.18–0.32 s (n = 10), task cancel of `ainvoke` at once (n = 5), clean | 0 of 10, 0 of 10 | `timeout=30, max_retries=0`: 30.0 s ¹ | `known, open` ([#35597](https://github.com/langchain-ai/langchain/issues/35597)) |
| the same with sync `stream(stream_mode="messages")` | still waiting after 45 min ¹ | still waiting after 45 min ¹ | 1 / 1 | **Ctrl+C: not back after 60 s** (n = 5), process and request go on, [see below](#langgraph-ctrlc-in-a-sync-stream) | 0 of 5, 0 of 5 | the same: 30.0 s ¹ | `known, open` ([#35597](https://github.com/langchain-ai/langchain/issues/35597)). Ctrl+C: `not found in the tracker` (searched 2027-01-01) |
| the same with `astream(stream_mode="messages")`, `ChatOpenAI` and `ChatAnthropic` | 2:00 ¹ | 2:00 ¹ | 1 / 1 | `ChatOpenAI`: Ctrl+C 0.18–2.04 s (n = 5), task cancel at once (n = 5), clean | `ChatOpenAI`: 0 of 5, 0 of 5 | `ChatOpenAI`, the same: 30.0 s ¹ | `documented default` ([120 s, async streams only](https://github.com/langchain-ai/langchain/blob/langchain-openai==1.8.11/libs/partners/openai/langchain_openai/chat_models/base.py#L1183-L1230)) |
| the same: `ChatAnthropic` (langchain-anthropic 1.9.3) with `invoke`, `ainvoke` and sync `stream` | still waiting after 45 min ¹ | still waiting after 45 min ¹ | 1 / 1 | `invoke`: Ctrl+C 0.21–0.90 s (n = 5), clean. `stream`: not back after 60 s ¹ | `invoke`: 0 of 5, stop not run | `invoke`, the same: 30.0 s ¹ | `known, open` ([#35597](https://github.com/langchain-ai/langchain/issues/35597)) |
| **LangChain JS** 1.6.16, Node, `ChatOpenAI` (@langchain/openai 1.9.1): `invoke` and `stream` | 36:24–36:46 ¹ | 5:01 ¹ | 7 / 1 | Ctrl+C 0.02–0.03 s (n = 10), `signal` at once (n = 10), clean | 0 of 10, 0 of 10 | `timeout: 30000, maxRetries: 0`: 30.0 s ¹ for a hang, but 5:01 ¹ for a stall. `timeout: 30000` in the options of the call: 30.0 s (n = 6) for a stall, [see below](#node-has-its-own-limit-of-5-minutes) | `documented default` ([6 retries](https://docs.langchain.com/oss/javascript/langchain/models)), each with Node's limit. What that adds up to: `not found in the tracker` (searched 2027-01-01). The stall: known, [#9088](https://github.com/langchain-ai/langchainjs/issues/9088) |
| **Vercel AI SDK** 7.1.23, Node, OpenAI and Anthropic providers: `generateText` and `streamText` | 15:09–15:10 ¹ | 5:01 ¹, and 15:09–15:10 ¹ with OpenAI when only the first event came | 3 / 1, or 3 | Ctrl+C 0.02–0.03 s (n = 20), `abortSignal` at once (n = 20), clean | 0 of 20, 0 of 40 | `timeout: { totalMs: 30000 }, maxRetries: 0`: 30.0 s ¹ | `known, open` ([#17314](https://github.com/vercel/ai/issues/17314) asks for an option, which stays unset by default). More requests when only one event came: see [what `maxRetries` retries](https://github.com/vercel/ai/blob/ai@7.1.23/content/docs/03-ai-sdk-core/50-error-handling.mdx) |
| **OpenAI Agents SDK** 0.30.0, Python: `Runner.run` and `run_streamed` | 30:01–30:02 ¹ | 10:00 ¹ | 3 / 1 | Ctrl+C 0.10–0.15 s (n = 10), cancel at once (n = 10), clean | 0 of 10, 0 of 20 | `ModelSettings(timeout=30)`: 30.0 s ¹ | `inherited from openai` 3.77.0 |
| **OpenAI Agents SDK** 0.25.0, Node: `run`, with and without `stream` | 15:05 ¹ | 5:01 ¹ | 3 / 1 | Ctrl+C 0.02–0.03 s (n = 10), `signal` at once (n = 10), clean | 0 of 10, 0 of 20 | `modelSettings: { timeoutMs: 30000 }`: 30.0 s ¹ | `inherited from openai` 7.83.0 and Node |
| **Pydantic AI** 2.85.0, Python, OpenAI: `run_sync`, `run`, `run_stream` | 30:01 ¹ | 10:00 ¹ | 3 / 1 | Ctrl+C 0.24–0.31 s (n = 15), cancel at once (n = 15), clean | 0 of 25, 0 of 20 | `ModelSettings(timeout=30, max_retries=0)`: 30.0 s (`run_sync` and `run_stream`, n = 6) | `inherited from openai` 3.77.0 |
| the same with Google | 20:00 ¹ | 20:00 ¹ | 1 / 1 | `run_sync`: Ctrl+C 0.24–0.25 s (n = 5), cancel at once (n = 5), clean | `run_sync`: 0 of 10, 0 of 5 | the same: 30.0 s (n = 4) | `documented default` ([20 min](https://github.com/pydantic/pydantic-ai/blob/v2.85.0/docs/models/google.md)) |
| **Google ADK** 2.17.1, Python: `Runner.run` and `run_async`, with and without aiohttp 3.14.5 | still waiting after 45 min ¹ ² | still waiting after 45 min ¹ ² | 1 / 1 | Ctrl+C 0.20–0.25 s (n = 20), cancel at once (n = 20), clean | 0 of 30, 0 of 25 | `HttpOptions(timeout=30000)` in `client_kwargs`: 30.0–30.9 s (n = 10) | `inherited from google-genai` 3.12.0 |
| **CrewAI** 1.15.56, Python, on openai 2.54.0: `crew.kickoff()`, with and without `stream` | still waiting after 45 min ¹ | 30:00 ¹ | 5 / 3 | **Ctrl+C: not back after 60 s** (n = 10), process and request go on | 0 of 10, and without `stream` 0 of 5. **With `max_execution_time`, off by default, and without `stream`: 5 of 5**, [see below](#crewai-max_execution_time-and-a-late-answer) | `LLM(timeout=30, max_retries=0)`: 90.0 s ¹. With `Agent(max_retry_limit=0)`: 30.0 s ¹ | `inherited from openai` 2.54.0, times [3 attempts of its own](https://docs.crewai.com/v1.15.56/en/concepts/agents) |
| the same with `akickoff()` | still waiting after 45 min ¹ | 30:00 ¹ | 5 / 3 | Ctrl+C, cancel, and `aclose()` of a stream: caller told at once ([with telemetry off, or its server in reach](#crewai-with-its-telemetry-on)), but the request and the process were still there 60 s later (n = 15) | 0 of 5, 0 of 10 | `LLM(timeout=30, max_retries=0)`: 90.0 s ¹ | the same |
| the same with `kickoff_async()` | not run | not run | – | cancel: the same (n = 5) | not run, **5 of 5** | not run | `documented default` ([it runs in a thread](https://docs.crewai.com/v1.15.56/en/concepts/crews)). The late tool call: `not found in the tracker` (searched 2027-01-01) |
| the same with `agent.kickoff()`, no crew | 30:01 ¹ | not run | 3 / – | not run | 0 of 5, stop not run | `LLM(timeout=30, max_retries=0)`: 30.0 s ¹ | `inherited from openai` 2.54.0 |

The runs are in [evidence/2027-01-01-frameworks](../evidence/2027-01-01-frameworks/commands.txt), with the
[versions](../evidence/2027-01-01-frameworks/setups.json). `not found in the tracker` means that we searched the project's issues and found none.
It does not mean that the project does not know. Some issues that are near it are linked below.

## Two more faults

The first is an answer whose headers arrive, and then nothing. The second is a server that answers every request with status 503. Time to the
error, and requests. All ¹.

| Library | Headers only, no stream | Headers only, stream | 503 |
| --- | --- | --- | --- |
| openai, Python | 30:01, 3 | 10:00, 1 | 1.3–1.5 s, 3 |
| anthropic, Python | 30:01, 3 | 5:00, 1 | 1.3–1.5 s, 3 |
| google-genai, Python | still waiting after 45 min ², 1 | still waiting after 45 min ², 1 | 0.0–0.1 s, 1 |
| openai, Node | **5:01, 1** | 5:01, 1 | 1.3 s, 3 |
| @anthropic-ai/sdk, Node | 15:05, 3 | 5:00, 1 | 1.3–1.4 s, 3 |
| @google/genai, Node | still waiting after 45 min ², 1 | still waiting after 45 min ², 1 | 0.0 s, 1 |
| LangChain, Python, `ChatOpenAI` | still waiting after 45 min, 1 | `stream` the same, `astream` 2:00, 1 | 1.3–1.4 s, 3 |
| LangChain JS | 36:45, 7 | 5:01, 1 | 80.1–89.2 s, 7 |
| Vercel AI SDK | 15:10, 3 | 15:10, 3 | 6.0 s, 3 |
| OpenAI Agents SDK, Python | 30:01, 3 | 10:00, 1 | 1.4 s, 3 |
| OpenAI Agents SDK, Node | **5:01, 1** | 5:01, 1 | 1.3–1.4 s, 3 |
| Pydantic AI, OpenAI | 30:01, 3 | 10:00, 1 | 1.3–1.4 s, 3 |
| Pydantic AI, Google | not run | 20:00, 1 | 0.0 s, 1 |
| Google ADK | still waiting after 45 min ², 1 | still waiting after 45 min ², 1 | 0.0 s, 1 |
| CrewAI, `crew.kickoff()` | still waiting after 45 min, 5 | 30:00, 3 | 3.8–3.9 s, 9 |

## What works well

- **A stop is fast almost everywhere.** Each library and framework has at least one way to stop that ends the request at once and leaves nothing
  behind, except the CrewAI calls that we stopped (`agent.kickoff()` was not stopped). The other case that did not stop is the sync stream of
  LangGraph.
- **No late answer ran a tool twice**, in any of the 984 runs with a late answer. But if the caller starts again after an error, the work can
  still be done two times: see the new crew [below](#crewai-max_execution_time-and-a-late-answer), where the file had 2 lines.
- **After a timeout, a late answer did not run the tool**: 0 of 320 runs. The client had closed the request, except with LangGraph's
  `step_timeout` in a sync call. The one exception is CrewAI's `max_execution_time`, which is not in this number.
- **A retry after a timeout ran the tool once.** When only the first answer was late and the client sent the request again, the tool ran once,
  with the answer to the second request, in 205 of 205 runs.
- **The documented fix works** wherever we ran it, with two limits. In Node, the `timeout` option of the client does not end a stream that has
  started, in openai, LangChain JS and the Anthropic SDK. The Anthropic SDK has a second option for that, and in LangChain JS `timeout` in the
  options of the call does it. And CrewAI needs a second option.
- **The Agents SDK can stop late on purpose.** `result.cancel(mode="after_turn")` lets the turn finish and ran the tool, 5 of 5, as [its page
  says](https://github.com/openai/openai-agents-python/blob/v0.30.0/docs/streaming.md).

## Cases to know about

### CrewAI: `max_execution_time` and a late answer

`max_execution_time` is an option of `Agent` and is off by default. We set it to 20 s, and the answer came 40 s after the request.

- With `crew.kickoff()` the caller got `TimeoutError` after 18.5–19.7 s. That is less than 20 s because our times count from the first request,
  and CrewAI's clock starts earlier. If the process was still alive when the answer came, as a server or a worker is, CrewAI **ran the tool after
  the caller had been told that the task timed out**: 20.3–21.6 s later, 5 of 5. It then sent one more request to the model.
  `crew.kickoff_async()` did the same, 5 of 5, and a streaming crew in the one run we made.
- If the program ended after the error, the tool did not run, 0 of 5. The process stayed until 40.3–40.9 s, when the answer came.
- `agent.kickoff()`, `agent.kickoff_async()` and `crew.akickoff()` did not run the tool, 0 of 15.
- If the caller starts a new crew after the error, as a job queue does, the work can be done two times. The file had 2 lines in 5 of 5 runs: one
  from the new crew, and then one from the crew that had timed out. With `akickoff()`, or when the process ended, it had 1 line, 10 of 10.
- In a full hang, `max_execution_time=20` gives the error after 19.7–19.8 s, but the process stayed for 30:02 ¹.
- What helped: a timeout of the client that is shorter. With `LLM(timeout=15, max_retries=0)` and `Agent(max_retry_limit=0)` the error came after
  15.0 s and the tool did not run ¹.

The docs describe the option as the [maximum time for task execution](https://docs.crewai.com/v1.15.56/en/concepts/agents). We found no sentence
there that says the work goes on. Since [#9324](https://github.com/crewAIInc/crewAI/pull/9324) the caller does not wait for the worker thread any
more, which is why it is told in time. Its description says that the thread may go on, and in the description of a closed, unmerged PR
([#9523](https://github.com/crewAIInc/crewAI/pull/9523)), a maintainer called this behaviour intended.
[#4135](https://github.com/crewAIInc/crewAI/issues/4135), closed as stale, already said that tasks continue after the timeout.
[#5802](https://github.com/crewAIInc/crewAI/issues/5802), open, is about tools that run again on a retry. We found no issue that says a tool can
start after the timeout: `not found in the tracker` (searched 2027-01-01).
We reported it as [#11825](https://github.com/crewAIInc/crewAI/issues/11825).

### CrewAI: cancel of `kickoff_async()`

This one needs no option. We cancelled the asyncio task 10 s after the start, and the caller was back at once. The answer came 20 s after the
request, and the tool ran, 5 of 5, with one more request to the model. `akickoff()` did not run the tool, 0 of 5, but its request also stayed
open. `close()` of a streaming crew from another thread raised an error, and the crew went on, 5 of 5.

After Ctrl+C in `crew.kickoff()` we waited longer in one run ¹: the program got `KeyboardInterrupt` after 300.0 s, and the process ended 29:53
after Ctrl+C.

### CrewAI: with its telemetry on

CrewAI sends telemetry by default, and then also has its own handler for Ctrl+C, which waits [up to 10
s](https://github.com/crewAIInc/crewAI/blob/1.15.56/lib/crewai/src/crewai/telemetry/telemetry.py#L64-L66) for its event handlers. With telemetry
and tracing at their defaults, in a hang:

- `crew.kickoff()` was not back 60 s after Ctrl+C, 3 of 3 when the telemetry server was out of reach, and 3 of 3 when a small server on the same
  computer took its place.
- `akickoff()` told the caller at once with the server in reach, 3 of 3. With the server out of reach it took 8.9–10.0 s, 3 of 3.
- `max_execution_time` and the cancel of `kickoff_async()` still ran the tool after the caller was told, 3 of 3 and 3 of 3. Here the answer was
  late, and the server out of reach.

### CrewAI: 9 attempts

The client tries 3 times and CrewAI starts a failed task 3 times. In a hang we saw 5 requests in 45 min, and did not wait for the end. With
`LLM(timeout=10)` the same crew sent 9 requests and failed after 93.9–94.0 s ¹. With the default of 10 min for each this would be about 90 min,
which is calculated and not measured.

### google-genai for Python runs the tool before the stream ends

When the function call has arrived and the stream then stalls, the tool runs at once, 0.05–0.07 s after the request, and the caller is still
waiting after 45 min ¹ ². With `timeout=30000` the tool runs too, and then the caller gets an error after 30.0–30.8 s ¹. So an error does not mean
that nothing was done. All other libraries that run the tool themselves waited for the end of the stream, also Google ADK and Pydantic AI on top
of google-genai, and CrewAI in the one run we made. Status: `not found in the tracker` (searched 2027-01-01). Other trouble with calls in a stream
that is not complete is open in [#3603](https://github.com/googleapis/python-genai/issues/3603) and, for ADK,
[#8801](https://github.com/google/adk-python/issues/8801).

These runs call `generate_content_stream` directly. Version 3.12.0 logs a warning that this "is not recommended" with automatic function calling,
and points to `Chat.send_message_stream`. Its
[README](https://github.com/googleapis/python-genai/blob/v3.12.0/README.md#automatic-python-function-support) shows the direct call, there with
`generate_content`. The chat call did the same: with `timeout=30000` the tool ran at once and the error came after 30.0 s, 3 of 3.

The result depends on how the answer is cut into pieces. Our fake server sends the reason for the end (`finishReason`) in a chunk of its own,
after the function call. We did not test a server that sends both in one chunk.

### LangGraph: Ctrl+C in a sync stream

With `stream(stream_mode="messages")`, Ctrl+C did not reach the program for 60 s, 5 of 5. The
[stack](../evidence/2027-01-01-frameworks/raw/langchain-py-S6-stacks.txt) shows the main thread waiting for the thread that makes the request. A
second Ctrl+C reached the program, but the process stayed, 5 of 5. A third one ended it, 3 of 3. When the late answer came, 20 s after the
request, the program got the first Ctrl+C and did not run the tool, 5 of 5. What helped: with `timeout=30` in the model, the program got the
Ctrl+C at 30.0 s and ended ¹. `stream_mode="updates"` ended 0.26–0.27 s after Ctrl+C, 5 of 5, and `invoke` after 0.30–0.32 s, 5 of 5. Status: `not
found in the tracker` (searched 2027-01-01). The nearest is [#9738](https://github.com/langchain-ai/langgraph/issues/9738), open: the same wait,
but there it starts when a stream is dropped.

LangGraph's `step_timeout=10` ended `ainvoke` and `astream` after 10.0 s, 10 of 10. `invoke` and sync `stream` raised only when the answer came,
after 20.0–20.1 s, 10 of 10, and in a hang they were still waiting after 90 s ¹. Its
[docstring](https://github.com/langchain-ai/langgraph/blob/1.3.6/libs/langgraph/langgraph/pregel/main.py#L753-L763) says so, and also that this
use with `invoke()` and `stream()` is deprecated and will raise an error in LangGraph 1.4.

The 120 s limit of `astream` is for streaming model calls. `astream(stream_mode="updates")` was still waiting after 200 s, when we ended the run
¹.

### Node has its own limit of 5 minutes

`fetch` in Node.js gives up after 300 s without headers or without data.

- In openai and LangChain JS this limit comes before the documented 10 min, so a hang ends after 15:05 ¹ with 3 requests, and not after 30 min.
- The README of openai does not say so, but the [comment of its `timeout`
  option](https://github.com/openai/openai-node/blob/v7.83.0/src/client.ts#L399-L401) does.
- The `timeout` option of the client does not end a stream that has started. With `timeout: 30000`, openai and LangChain JS ended a stalled stream
  after 5:01 ¹. The Anthropic SDK is the same, but documents it and has `streamIdleTimeout`. An `AbortSignal` at 30 s ended openai after 30.0 s ¹.
  For openai we found no open issue (searched 2027-01-01). The project knows the behaviour: the description of a closed change
  ([#1862](https://github.com/openai/openai-node/pull/1862)) says that with a stream the timeout covers headers and connection only.
- LangChain JS has a second `timeout`, in the options of the call, and that one does end a stream: `agent.stream(input, { streamMode: "messages",
  timeout: 30000 })` and `model.stream(text, { timeout: 30000 })` gave `TimeoutError` after 30.0 s, 6 of 6. It counts the whole call, also while
  data still arrives. That is known: [#9088](https://github.com/langchain-ai/langchainjs/issues/9088) asked for a limit on the silence between two
  pieces, and the pull request for it ([#9643](https://github.com/langchain-ai/langchainjs/pull/9643)) was closed and not merged.
- openai for Node and the Agents SDK for Node do not retry when only the headers came. They send 1 request and give up after 5:01 ¹ with
  `TypeError: terminated`. [#1825](https://github.com/openai/openai-node/issues/1825) reported this case, and it was fixed for `timeout`: with
  `timeout: 30000` openai ended it after 30.0 s ¹. With the defaults, Node's limit of 300 s comes first, and there is still no retry. The
  Anthropic SDK sends 3, which its [changelog](https://github.com/anthropics/anthropic-sdk-typescript/blob/sdk-v1.25.0/CHANGELOG.md) says since
  1.17.0.
- LangChain JS has 6 retries of its own, so a hang is 7 requests and about 36 min.
- @google/genai switches Node's limit off.

### Vercel AI SDK: `streamText` can end without a word

With `timeout: { totalMs: 30000 }` and no callback, the loop over `textStream` ended after 30.0 s like a normal end, the SDK printed nothing, and
the exit code was 0, 3 of 3. For errors this is
[documented](https://github.com/vercel/ai/blob/ai@7.1.23/content/docs/03-ai-sdk-core/05-generating-text.mdx): they become part of the stream and
are not thrown. They also describe a timeout as [an
abort](https://github.com/vercel/ai/blob/ai@7.1.23/content/docs/03-ai-sdk-core/25-settings.mdx), and aborts go to `onAbort` ([stopping
streams](https://github.com/vercel/ai/blob/ai@7.1.23/content/docs/06-advanced/02-stopping-streams.mdx), [error
handling](https://github.com/vercel/ai/blob/ai@7.1.23/content/docs/03-ai-sdk-core/50-error-handling.mdx)). No page says plainly that the loop over
`textStream` then ends normally. Use `onAbort` and `onError`, or `await result.text`, which did throw ¹. With status 503 the error was printed,
and the exit code was 0 too, 3 of 3. When a stream broke in the middle, the loop did throw ¹.

### No limit and no retry

google-genai, @google/genai and Google ADK have no time limit and send 1 request by default. With `retry_options` google-genai sent 5 requests for
status 503 and failed after 16.1–17.6 s ¹, and @google/genai after 22.6–23.8 s ¹.

A [comment in the source](https://github.com/googleapis/js-genai/blob/v3.12.0/src/_api_client.ts#L62-L72) of @google/genai says that there is none
in the client, as in the other SDKs, because the server bounds the requests: 10 min, and 20 min for a stream. Our fake server has no such bound.
So "still waiting after 45 min" is about a server, a gateway or a network path that never enforces one, and not about what Google's own server
does. Users report such paths: in [#2705](https://github.com/googleapis/python-genai/issues/2705), open, a NAT gateway dropped silent connections
and the call did not return. [#1893](https://github.com/googleapis/python-genai/issues/1893), closed, reported hangs too, but its reporter later
blamed their own network.

The [Gemini docs](https://aistudio.google.com/docs/troubleshooting#retry-strategy) say that the SDKs retry by default. For `generate_content` of
google-genai with its defaults we saw no retry. That the two differ: `not found in the tracker` (searched 2027-01-01). The [Gemini
page](https://adk.dev/agents/models/google-gemini/) of Google ADK tells users to "Enable client-side retries" and shows `retry_options`, which
implies that they are off. We found nothing in its docs about the missing limit.

## How the targets were chosen

We took the client libraries of three large model companies, and frameworks that many people download, for Python and for Node. CrewAI is here
because it is widely used, and also because reading its code suggested that we would find something. So the list is not a random sample. Left out,
though widely used: LiteLLM, the Claude Agent SDK, Strands, Mastra, LlamaIndex, smolagents, Agno, DSPy and AutoGen. Several of them, such as the
first four, had more downloads than CrewAI in the week before the runs.

## How it was measured

[`late-click toolrun`](toolrun.md) starts the program, a fake model and a fault proxy on one computer, in a sandbox that allows no other
connection. That is why the tracing of the Agents SDK (`OPENAI_AGENTS_DISABLE_TRACING`) and the telemetry and tracing of CrewAI
(`CREWAI_DISABLE_TELEMETRY`, `CREWAI_TRACING_ENABLED`) were off. The fake model asks for the tool once and then says that it is done. The tool
appends one line to a file, so each run shows when the tool ran and for which answer. Hangs ran in real time, up to 45 min.

- For a stop, the program was stopped 10 s after its start, and the late answer came 20 s after the request. For a timeout, the program had a
  limit of 10 s.
- In the rows "after timeout" and "after stop", most programs stayed alive until the late answer was due. The Agents SDK and Vercel programs, and
  many programs ended with Ctrl+C, were gone by then, so there "0" only shows that nothing was left.
- Each of the 79 runs without a fault ran the tool once.
- 1873 of the 1915 runs started within 64 min, and up to 255 ran at the same time. The other 42 were made more than an hour later. So times below
  a second, for a stop or a start, include that load.

What this cannot show: how often real servers hang, or how a real model, a real network or a load balancer behaves. A real load balancer can close
a silent connection much earlier.

## What was not measured

- Most of the long runs were made once.
- openai for Node with Chat Completions, LangChain with the Responses API, LangChain JS with Anthropic, CrewAI with other providers.
- Ctrl+C in async programs of openai, anthropic and google-genai. CrewAI for the whole hang, and with the same crew started again.
- Websocket transports, the retry settings of the Agents SDK, limits for tools, handoffs, MCP, hierarchical crews, flows, Vertex AI and live
  sessions.
- The other time limits of Vercel (`stepMs`, `firstChunkMs`, `chunkMs`) and of Pydantic AI (`first_event_timeout`, `tool_timeout`).
- Other versions of Node.js and Python, and a connection that is reset.

## Where we were wrong

We read the code first and wrote down what we expected. These did not come true:

- CrewAI would fail after about 30 min in a hang. It was still waiting after 45 min.
- `LLM(timeout=30)` would be enough for CrewAI. It took 90.0 s ¹.
- A cancel of `kickoff_async()` would stop it. The tool ran.
- Ctrl+C would not end a sync `invoke` of LangGraph. It did, and the sync stream is the problem.
- `timeout` would end a started stream in openai for Node. It did not.
- A timeout with aiohttp would not be retried by google-genai. It was, 10 of 10.