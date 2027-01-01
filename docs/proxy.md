# The fault proxy

`lateclick/proxy.py` sits between your agent and your real model server. It passes everything through, and on command it
hangs, stalls, slows down or answers late. So you can test your own agent with your own model. The rest of this bench
uses a fake model with fixed answers. The proxy needs none of it.

It answers three questions: how long until the agent notices, does it retry, and does it act on an answer that comes too
late. The first two are in the log of the proxy. The third you see on the screen of your agent.

Python 3.9, standard library only. Without installing, `python3 -m lateclick.proxy` from a checkout does the same as
`late-click proxy`.

**Use a test key and a test desktop.** Your key passes through this process, and over plain http between the agent and
the proxy. A late answer can make the agent click the wrong thing. That is the point of the test, so do not run it where
a wrong click matters.

**Keep keys out of the path.** The path of a request is logged up to the first `;`, `?` or `#`. A key that is a normal part of
the path, like `/v1/KEY/chat`, would be in the log. Send it in a header.

## Quickstart

    late-click proxy --listen 127.0.0.1:8900 --upstream https://api.openai.com \
        --fault late --seconds 45 --after 1 --log run.jsonl
    # point your agent's base URL at the proxy: http://127.0.0.1:8900/v1
    # run the agent, then stop the proxy with Ctrl-C
    late-click proxy report run.jsonl

The first request is answered normally. Every later one gets its real answer 45 s late.

## Which address goes where

The path of a request is added to the upstream as it is. So `/v1` belongs in one of the two addresses, not in both.

| Server | `--upstream` | Base URL of the client |
| --- | --- | --- |
| OpenAI-compatible | `https://api.openai.com` | `http://127.0.0.1:8900/v1` (`OPENAI_BASE_URL` for the OpenAI SDKs) |
| Anthropic-compatible | `https://api.anthropic.com` | `http://127.0.0.1:8900` (`ANTHROPIC_BASE_URL` for the Anthropic SDKs) |
| Gemini API | `https://generativelanguage.googleapis.com` | `http://127.0.0.1:8900` (`GOOGLE_GEMINI_BASE_URL` for the Google GenAI SDKs) |
| vLLM on this computer | `http://127.0.0.1:8000` | `http://127.0.0.1:8900/v1` |
| Ollama on this computer | `http://127.0.0.1:11434` | `http://127.0.0.1:8900/v1`, or without `/v1` for its own API |

Set it as the base URL, not as an HTTP proxy (`HTTP_PROXY`). An upstream with a path, like `https://gateway.example.com/llm`,
works too: the path goes in front.

## Faults

Names and meaning are those of `lateclick/model.py`. Times count from the arrival of the request.

| `--fault` | What the client sees | Options |
| --- | --- | --- |
| `none` | the real answer, piece by piece as it arrives | |
| `hang` | nothing at all. The connection is open, there is not even a status line | `--forward` |
| `stall` | status, headers and the first event of the real answer, then nothing, connection open. An answer without events stops half way | `--events N`, `--bytes N`, `--forward` |
| `slow` | the real answer, with `--seconds` (1) before each event. An answer without events is one or a few pieces | `--seconds` |
| `late` | nothing for `--seconds` (45), then the whole real answer at once | `--seconds` |
| `reset` | the connection breaks ("connection reset by peer") | `--seconds` (0) before it, `--forward` |
| `status` | an HTTP error, 503 if you do not say. The real server is not asked | `--status 529`, `--body TEXT`, `--seconds` (0) before it |

- If the real server needs longer than `--seconds` for a `late` answer, the client gets it when it is complete.
- `--fault stall --bytes 0` sends the status and the headers and then nothing. A frozen vLLM looks like this to a client
  that streams, and `hang` in `lateclick/model.py` does the same. Some clients have one time limit for the headers and
  another for the rest, so try both this and `hang`.
- `hang` and `reset` do not answer `Expect: 100-continue` either. In a frozen process nobody is left to say `100 Continue`;
  the system only takes the connection. curl sends a large body after 1 s without it. If only the engine behind a living web
  server hangs, the client does get `100 Continue`, and often the headers: that is `--fault stall --bytes 0`.
- An event is one server-sent event, or one line of NDJSON (Ollama's own API). A compressed answer has no events that the
  proxy can see.

`--preset NAME` takes a kind and a length that were measured on real servers: `restart-queue`, `freeze-15`, `freeze-load`,
`freeze-long`, `gpu-slow`, `cpu-first-token`, `no-probe`. See [durations.md](durations.md).

### Which requests

- `--after K` passes the first K matching requests, then `--count M` requests get the fault (0: all of them).
- `--path /v1/chat/completions` matches paths that start like this. Give it more than once for several. `/v1/messages`
  also matches `/v1/messages/count_tokens`.
- Only POST requests match, so a look at `/v1/models` does not use up `--after`. `--method '*'` changes this.

### Requests from web pages

An agent that drives a browser opens pages, and a page can send requests to any port of this computer. One such request would
use up `--after 1`. So a request with an `Origin` header of a web page from elsewhere gets a 403. It is not passed on, not
counted and not in the log. `/__lateclick/health` has the number, and the first one gives a note on stderr.

- Let in: no `Origin` (most agents), pages on loopback (`http://localhost:3000`), and origins that no page can have, like
  `chrome-extension://...` or `tauri://localhost`. So agents in a browser extension or a desktop app work.
- Refused: every other `http` or `https` origin, and `null`, because any page can make itself `null`.
- `--allow-origin https://app.example.com` lets one more in, `--allow-origin '*'` all of them. An extension that asks from
  inside a page (a content script) has the origin of that page and needs this.
- A page can load a picture from the proxy without an `Origin`. That is a GET, so it counts only with `--method`.

### Is a hung request sent to the real server?

By default no, for `hang` and `reset`. The client cannot tell the difference, and it costs no tokens. For the same reason
`stall` closes the request to the real server once the client has its part.

With `--forward` the real server does all of the work and the client never hears of it. Use it when that matters: the
server keeps a conversation (`previous_response_id`), or you want to see what the lost requests and the retries cost.

`none`, `slow` and `late` always ask the real server, and so cost what they always cost. If the client leaves, the
request to the real server is closed too, as it would be without a proxy.

## Change the fault while it runs

The control address is printed at the start. It has its own port, always on 127.0.0.1: a free one, or the one
you choose. The examples need `--control-port 8901`. The port of the proxy itself has no extra paths.

    curl -X POST -d '{"kind": "hang", "after": 2, "count": 1}' http://127.0.0.1:8901/__lateclick/fault
    curl http://127.0.0.1:8901/__lateclick/fault
    curl http://127.0.0.1:8901/__lateclick/log
    curl http://127.0.0.1:8901/__lateclick/health

`health` says that the proxy is up, with its version, the fault and the number of requests. It does not ask the real server.

The names in the JSON are those of the options: `kind`, `preset`, `seconds`, `after`, `count`, `path`, `method`, `events`,
`bytes`, `status`, `body`, `forward`. A new fault starts to count from zero. A request that is already held keeps its old
fault. Requests with an `Origin` header are refused, so a web page that your agent opens cannot change the fault.

## The log

`--log FILE` writes one JSON line per request when it ends. The file must be new. Without it the last 10,000 requests are
at `/__lateclick/log`. Times are seconds after the arrival, null if it did not happen.

Ctrl-C and SIGTERM write the requests that are still open to the file too. **SIGKILL cannot be caught: requests that were open
then are missing from the file**, and a hang is usually open. Stop the proxy with Ctrl-C.

`--quiet` turns off notes and warnings on stderr. The addresses are still printed on stdout.

| Field | Meaning |
| --- | --- |
| `at`, `t` | arrival: clock time, and seconds since the start of the proxy |
| `method`, `path`, `fault` | the request without its query, and the fault it got |
| `upstream_first_byte`, `upstream_first_body`, `upstream_done` | headers, first piece and end of the real answer |
| `first_byte`, `first_body`, `last_byte`, `done` | the same on the side of the client |
| `last_event` | the event that ended the answer, if the proxy knows it, see below |
| `client_left` | the client closed the connection before the end: it gave up |
| `closed` | we closed it before the end |
| `end` | `done`, `client left`, `reset`, `max hold`, `shutdown`, `upstream broke`, `bad request` or `proxy error` |
| `body_sha256`, `body_bytes` | the first 16 digits of a hash of the body, and its size |
| `answer_bytes` | how many bytes of the body of the answer were sent to the client, as they came: compressed if they were |
| `repeat_of` | the earlier request with the same method, path and body |
| `retry` | 1, 2, ..: the same request again after one that had already ended badly: the client left, an error status, a broken connection, or a stream that ended with an error. Each failed request is retried once at most |
| `concurrent` | the same request while the earlier one was still open. Not a retry: two agents, or one that asks twice to be faster. Only the later one is marked |
| `sdk_retry`, `sdk_read_timeout` | what the OpenAI and Anthropic SDKs say about themselves, if they do |

Header values, queries and bodies are never logged. Error messages are cut down to their type for the same reason.

`late-click proxy report FILE` prints a table. Here the reference agent `careful --idle 1` and a `hang`:

    #  at s  path                  fault  status  upstream first  client first  done  gave up  silent  then
    4  6.6   /v1/chat/completions  hang   -       -               -             -     1.0      1.0     same again after 0.0 s
    6  8.6   /v1/chat/completions  hang   -       -               -             -     1.0      1.0     new request after 0.7 s

- `gave up` is the time to notice. `silent` is how long nothing had come when the client gave up. For a `stall` this is
  its real idle limit.
- `then` is what the client did next: the same request again, a new one (most desktop agents take a new picture), or nothing.

### When is an answer complete?

Many clients close the connection at the last event and do not wait for the end of the stream. That is not giving up. The
proxy counts an answer as complete when it has sent one of these:

- all bytes of a `Content-Length`, or the end of the stream
- `data: [DONE]`
- `response.completed`, `response.incomplete` or `response.failed` (Responses API)
- `message_stop` (Anthropic)
- a chunk in which every candidate has a `finishReason` (Gemini)
- an `error` event, or data that is only an `error`
- a line with `"done": true` (Ollama's own API)

After `response.failed` or an error the same request again is a retry, although the status was 200.

This stays unclear, and the log may say `client left` for a client that was content:

- A client that closes before the last event, for example as soon as it has the tool call. For the proxy this looks like
  giving up. `silent` helps: near 0 means that data was still coming.
- A stream with another last event, or a compressed one. If the client closes, the proxy waits 0.3 s for the end of the real
  answer. If it comes in that time with nothing more in it, the answer was complete.
- A Gemini server that puts a `finishReason` into every chunk. The first chunk then counts as the last one.
- `"error"` inside a chat completion chunk that also has `choices` is not seen as an error.

## Limits

- It cannot change what a real model answers. A late answer is the real answer, for the old picture. That is exactly the
  realistic case. But the proxy does not know whether the screen has changed or whether the click was right.
- TLS ends at the proxy. Between the agent and the proxy it is plain http on loopback. The certificate of the real server
  is checked, and there is no switch for that. For a private certificate use `--ca-file`.
- It listens on 127.0.0.1 unless `--listen` says otherwise. On another address everybody in the network can use it and can
  read the keys on their way.
- A request with a fault is closed after `--max-hold` seconds (3600), so a forgotten hang ends. A request without one is
  held as long as both sides want.
- `retry` compares bodies. An SDK sends the same body again. An agent that asks anew with an unchanged picture looks the
  same (`sdk_retry` tells them apart). An agent that adds a time stamp to each request never shows a retry.
- A client that asks again before it closes the old connection has a `concurrent` request, not a retry.
- A client that closes only its sending side looks like one that gave up. HTTP clients do not do this.
- No WebSocket (the answer is 501), no HTTP/2, no trailers. `HTTP_PROXY` is not read. Each request opens a new connection
  to the real server, so it takes a little longer than without the proxy. If no connection is possible in 30 s the client
  gets a 502 from the proxy, with "late-click proxy" in the text.
- The last pieces are "sent" when the system has taken them. The proxy cannot know that the agent has read them.

## Tests

    python3 -m unittest tests.test_proxy

About 30 s, on loopback only.
