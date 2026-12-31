# Stagehand `act()` when the model server hangs

Tested on 31 December 2026: the published npm package `@browserbasehq/stagehand` 4.5.0, not changed, in local mode, with a
headless browser and a scripted model. Everything here is about the defaults of that version, unless a row names an option.
Nothing here says how often a real model or a real page gets into these cases.

Every run is in [evidence/2026-12-31-web](../evidence/2026-12-31-web/summary.md), most of them in its `runs.tar.gz`: `runs/` has a
short record of each, `raw/` the full logs of the single runs and of a part of the grid. A few numbers say "separate script"; those have no file there.

Reported: [issue 3799](https://github.com/browserbase/stagehand/issues/3799), about `close()`.

## Results in short

1. **`act()` has no time limit of its own.** With a model server that hangs or stalls, it was still waiting when we ended
   the run after 30 minutes. It sent one request, no retry, and told the caller nothing.
2. **`stagehand.close()` does not cancel a waiting `act()`; it waits for it.** With a hanging server, `close()` was still
   waiting after 10 minutes, when we closed the browser. With a late answer, the click still happened, about 10.5 s after
   `close()` was called.
3. **A late answer is carried out at the old place in the document.** When the page had changed during the wait (a row added
   above, or two buttons that swapped), the wrong button was clicked in 45 of 45 cases, and `act()` said `success: true`. In
   the list the right button was still on the page, one row lower. 45 of 45 shows that there is no check; it is not a rate.
4. **`timeout` works.** With `{ timeout: 10000 }` `act()` threw after 10.0 s, and the late answer was not clicked. In
   two other runs, with `{ timeout: 5000 }`, `close()` after the timeout took 1 and 3 ms (`raw/close-after-timeout.txt`). The request to
   the model is not cancelled.
5. **`browser.close()` works** during a hang: `act()` threw within 0.05 s.
6. **`browser.disconnect()` has a limit of 10 s.** In a hang it returned after 10.0 s, `act()` threw, and the browser stayed
   open. An answer that comes within those 10 s is still clicked.

So the advice for a user of 4.5.0 is: always pass `timeout`. To stop at once, use `browser.close()`. To stop and keep the
browser, use `browser.disconnect()`, and expect up to 10 s in which a late click can still happen. `stagehand.close()` alone
does not stop anything.

## What was run

- `bridges/stagehand/harness.mjs` loads the package, starts the browser with `localBrowser.launch({ headless: true })`,
  opens the page of `lateclick/web.py` and calls `act("archive the message from Alice")` (or `"click Save"`) again and
  again. Everything between that call and the click is Stagehand's.
- The model is scripted. It reads only the accessibility tree that Stagehand sent in that request, and picks the Archive
  button in Alice's row, or Save. So the answer is right for the page at the time of the request.
- `lateclick/model.py` gives the timing: it hangs, stalls, or answers late.
- The page judges every click by the element that was really clicked.

Stagehand 4 is a Chrome extension with a small SDK in Node. The SDK starts Chrome with a debugging port, loads the extension
into it, and sends it commands. The snapshot, the wait for the model and the click all happen in the extension. The small
`chrome-headless-shell` cannot load extensions, so it needs the full Chrome for Testing. That runs without a window and
without any macOS permission.

### Two modes

| | `callback` (default) | `provider` |
| --- | --- | --- |
| Setting | `model: { generate }`, documented for own models | `model: { modelName: "openai/...", apiKey: "test" }` |
| Who calls the server | our function, in Node | Stagehand's built-in OpenAI client, in the browser |
| What a hang tests | Stagehand's own waiting. Our function has no limit | the same, and the limits and retries of that client and of the browser |

Stagehand 4.5.0 has no setting for another server address (`ModelConfigSchema` takes `modelName`, `apiKey` and `headers`
only). So in `provider` mode the browser gets the flag `--host-resolver-rules`, which sends `api.openai.com` to a small
server in the harness. That server has its own certificate and passes the timing of the fake model on. In a hang it sends
nothing at all. In a stall it sends the headers and half of the body. The Stagehand code is the same as for a real user.

All results were the same in both modes.

### One setting that is not the default

Before the snapshot, `act()` waits until the page has made no request for 0.5 s, for 5 s at most. Our page asks the server
for its state every 0.1 s, so it would always wait the full 5 s. The runs use `domSettleTimeoutMs: 500` to keep the start
of the request in the first period. This wait comes before the snapshot only. Two control runs with the default (`--settle
default`) gave the same result: the answer that spanned the change was clicked wrong, the other one right.

## a. No fault

One `act()`, one model call, the right click. It took 0.7 to 0.9 s in both modes, and 5.4 s with the default settle wait.

## b. Late answers

One normal answer first, then every answer late by 15.2, 19.7, 29.8 or 45 s. Three start phases each (1, 5 and 9 s into
the period of 15 s). Counted are the late answers under which the page had changed.

| Mode and options | `list-alike` | `list-distinct` | `swap-distinct` |
| --- | --- | --- | --- |
| `callback`, defaults | 12 of 12 clicked wrong | 12 of 12 | 21 of 21 |
| `provider`, defaults | 12 of 12 | not run | 21 of 21 |
| `callback`, `selfHeal: true` (15.2 and 45 s) | 6 of 6 | not run | 21 of 21 |

- No answer was refused, and no `act()` threw. All wrong clicks were reported as `success: true`, with the message
  `Action [click] performed successfully on selector: xpath=/html[1]/body[1]/div[1]/ul[1]/li[1]/button[1]`.
- Late answers under which nothing had changed were clicked right, all of them.
- In `list-distinct` the button's accessible name holds the sender ("Archive the message from Alice"). The button that was
  clicked had another name. That did not stop it.
- The list changes once, so each run has one stale answer. In the swap layout an answer that spans two swaps is right
  again; that is why 29.8 s shows nothing there.

### Is it the element or the place that decides?

| What changed during the wait | Alice's button | Result |
| --- | --- | --- |
| Nothing | same element, same place | right, 1 of 1 |
| The content moved down by 40 px, by style only | same element, same XPath, other pixels | right, 6 of 6 |
| A row was added above | same element, other XPath, other pixels | wrong, 24 of 24 (both modes) |

So it follows neither the pixels nor the element, but the position in the document. An agent that clicks pixels would fail
in the second row; Stagehand does not. In the third row the page kept the same element for Alice's button. The harness
checked after each run that it was still in the document, now second.

From the code (`packages/extension/services/actService.ts` at 5ef2e6f): the snapshot maps every id to an absolute XPath,
the model answers with an id, and the click goes to that old XPath. The id in the snapshot holds Chrome's own number of the
node (`backendNodeId`), so what a check would need is already there.

## c. `selfHeal` and `timeout`

- `selfHeal` changes nothing here. It starts only when an action fails, and a click on the wrong button does not fail. No
  second model call was seen.
- `timeout` shorter than the delay stops the late click: 0 clicks after the timeout in 12 of 12 runs (15.2 and 45 s, both
  modes). The page was watched until 5 s or more after the late answer had come.

## d. Hang and stall

| Fault | Mode | Defaults | `timeout: 10000` |
| --- | --- | --- | --- |
| hang, no byte | `callback` | still waiting after 30 min, 1 request | threw after 10.0 s |
| hang, no byte | `provider` | still waiting after 30 min, 1 request | threw after 10.0 s |
| stall, half an answer | `callback` | still waiting after 30 min, 1 request | threw after 10.0 s |
| stall, half an answer | `provider` | still waiting after 30 min, 1 request | threw after 10.0 s |

The error is `TimeoutError: act() timed out after 10000ms while waiting for act inference`. It says what it was waiting for.

30 minutes is our limit, not Stagehand's. We saw no end; we did not show that there is none. In `callback` mode a real
function may have a limit of its own (the official OpenAI client: 10 minutes and two more tries).

The documentation shows `timeout` in its examples of `act()`. We did not find a line that says there is no limit without it.

## e. After a timeout, does the action still happen?

- **With `act()`'s own `timeout`: no.** 12 of 12, see c.
- **With a time limit around `act()`, such as `Promise.race`: yes.** The caller stopped waiting at 10 s, the answer came at
  20 s, and the wrong row was clicked in 6 of 6 runs.
- **The request to the model goes on after a timeout.** In all 12 runs the server could still deliver its whole answer 5 or
  35 s later. In a hang the connection stayed open until the browser was closed. A `generate` function is not told either;
  it gets no abort signal.

[PR #2394](https://github.com/browserbase/stagehand/pull/2394) (open, last change in September 2026) says that timed-out
actions and model calls keep running. It is for version 3 (`packages/core`), which is not on `main` any more. For version
4.5.0 the first half is not true any more, the second half is.

## f. Can the caller stop a hanging `act()`?

`act()` takes no abort signal in 4.5.0. [PR #3000](https://github.com/browserbase/stagehand/pull/3000) (open) would add one.
Stop was sent 10 s into a hang, three runs per mode:

| Stop by | Until `act()` ended | Until the call returned | Browser |
| --- | --- | --- | --- |
| `browser.close()` | 0.03 to 0.04 s, throws `CDP connection closed (close code 1006)` | 0.04 to 0.06 s | closed |
| `browser.disconnect()` | 10.0 s, 6 of 6 | 10.0 s | still open |
| `stagehand.close()` | did not end in 30 s, 6 of 6 | did not return, until we closed the browser 42 s later | |

After `disconnect()`, `act()` throws `Stagehand client disconnected` in `callback` mode and `CDP client closed` in `provider`
mode.

One longer run of `stagehand.close()` in each mode: still waiting after 610 s, and it returned at 612 s, because we closed the
browser. That is the longest wait we measured. That there is no limit at all is from the code, see below.

With a late answer instead of a hang. Stop was sent at 10 s and the list had changed before the answer came; three runs per
mode and row:

| Stop by | Answer after the stop | The call returned after | Click after the stop |
| --- | --- | --- | --- |
| `stagehand.close()` | 10 s | 10.5 to 10.6 s | **wrong row, 6 of 6** |
| `browser.disconnect()` | 5 s | 5.5 to 5.6 s | **wrong row, 6 of 6** |
| `browser.disconnect()` | 15 s, so after its limit | 10.0 s | none, 6 of 6 (watched for about 15 s after the answer) |

So `disconnect()` also waits for the running `act()`, and lets it click. But it stops waiting after 10 s
(`DISCONNECT_STAGEHAND_TIMEOUT_MS`), and then the answer has no effect. It came with 4.5.0
([PR #3305](https://github.com/browserbase/stagehand/pull/3305), merged on 29 October 2026).

The documentation closes in this order: `await stagehand.close(); await browser.close();`. With a hanging model and no
`timeout`, the second line is not reached. From the code: `close()` waits for all running requests
(`waitForStagehandInstanceRequests` in `packages/extension/runtime.ts`), without a limit, and does not stop the request it
waits for. The SDK has no limit for the answer either: `stagehandClose` is in `UNBOUNDED_BY_DEFAULT_METHODS`. We found nothing
about this in the reference page of `close()`.

### Seen on the way: a new Stagehand on the same browser

At the end of the 18 `disconnect()` runs the harness connected again and called `Stagehand.create()`. In `callback` mode that
worked in 8 of 9 runs. In `provider` mode it was not ready after 15 s in 9 of 9 runs, also when `act()` had ended before. With
a longer limit, three more runs (two `provider`, one `callback`) ended with Stagehand's own `Stagehand initialization timed out
after 60000ms`; a fourth was cut off by the limit of the bench. In a small separate script that connected again at once, it worked in 6 of 6 runs, once after a wait of 18 s.
We did not find the cause. [PR #3721](https://github.com/browserbase/stagehand/pull/3721) (open) is about connects that time
out after 60 s because of one busy tab; we did not test whether it is the same.

## What the project already knows

Looked up on 31 December 2026, read only.

- [PR #2439](https://github.com/browserbase/stagehand/pull/2439), closed on 20 September 2026, not merged: checks that an
  action from `observe()` still means the same node, with a test for a list that changes its order. It was closed by its
  author. It is about the time between two calls, `observe()` and `act(action)`. Ours is inside one `act()`, but the cause is
  the same.
- [PR #2994](https://github.com/browserbase/stagehand/pull/2994), open, from a collaborator of the project: a check before the click that the
  selector still leads to the picked node. It is part of an experimental option and off by default.
- [#3791](https://github.com/browserbase/stagehand/issues/3791) and
  [PR #3792](https://github.com/browserbase/stagehand/pull/3792), open: `act()` does not say when self-heal used another
  element. Our case never gets to self-heal.
- [PR #3772](https://github.com/browserbase/stagehand/pull/3772), open: self-heal forgets the caller's scope.
- **No limit by default is a choice.** The package has a list with the name `UNBOUNDED_BY_DEFAULT_METHODS`
  (`packages/sdk-ts/src/rpcClient.ts`), and `act`, `extract`, `observe` and `close` are on it.
- [PR #2571](https://github.com/browserbase/stagehand/pull/2571): wanted 180 s as the default for `act()`, `extract()` and
  `observe()`. At that time they had 10 s, which was too short for a model call. Closed on 23 September 2026, not merged, in a
  cleanup of old pull requests after the release of version 4.
- [PR #3000](https://github.com/browserbase/stagehand/pull/3000), open, a copy of
  [#2925](https://github.com/browserbase/stagehand/pull/2925) from outside the project: `rpcTimeouts`, and `getCallOptions()`
  with an `AbortSignal`. It is not in 4.5.0. It ends the caller's wait. It does not say that it stops the work in the browser;
  we did not run it.
- [PR #2495](https://github.com/browserbase/stagehand/pull/2495), merged in August 2026: took out the overlapping time limits.
  It is not where the missing limit comes from: calls without `timeout` still had 10 s there. It says that a time limit in the
  client does not cancel the work, and that "strong cancellation remains a follow-up". #3721 (December 2026) still says so.
- [PR #3071](https://github.com/browserbase/stagehand/pull/3071), open: treats `timeout: 0` as no limit.
- [PR #3305](https://github.com/browserbase/stagehand/pull/3305), merged: `browser.disconnect()`, with its limit of 10 s, see f.
- [PR #2818](https://github.com/browserbase/stagehand/pull/2818), merged in August 2026: made `stagehand.close()` leave the
  browser open. It does not speak about calls that still run.
- We found no issue about `stagehand.close()` waiting for a hanging call. We searched by keywords only.

Clicks on a page that changed are not news in general, see [arXiv 2603.00476](https://arxiv.org/abs/2603.00476).

## Limits

- A scripted model, one small page, one browser build, one Mac. Local mode only, nothing on Browserbase.
- Only `act()` with an instruction. Not `observe()`, `extract()`, the Python or Go SDK, or the caches.
- The page adds a row at the top, which is the worst case for a position in the document. A row added at the end would
  change nothing.
- The browser ran with `chromiumSandbox: false`, because it cannot set up its own sandbox inside ours. We did not vary this,
  so there is no run with Chrome's own sandbox on.
- A run that our time limit ended can still click while the harness watches the page. Those clicks are not in the tables.

## Run it

    python3 run.py late --agent stagehand --layout list --rows alike --start 5
    python3 run_all.py --scenarios late --agents stagehand --screens list-alike list-distinct swap-distinct \
        --late-seconds 15.2 19.7 29.8 45 --runs 3
    python3 -m lateclick.bridges.stagehand_run hang --llm provider --acts 1 --seconds 1800 --name hang-30min-provider
    python3 -m lateclick.bridges.stagehand_run late --first fault --late-seconds 20 --acts 1 --stop-after 10 \
        --stop-how close --seconds 60 --linger 25 --name late-stop-close
    python3 -m lateclick.bridges.stagehand_run hang --acts 1 --stop-after 10 --stop-how disconnect --seconds 40 --linger 5 \
        --name hang-stop-disconnect

`python3 -m lateclick.bridges.stagehand_run --help` lists the options that only Stagehand has. It writes to
`results/stagehand/`. A run with options has another name in the tables, like `stagehand-provider-timeout10`.

## Install

Everything goes under `agents/`. Node is a portable one in `agents/node`: `node-v22.24.0-darwin-arm64.tar.gz`
from nodejs.org, unpacked there, so that `agents/node/bin/node` exists. Stagehand needs 22.18 or newer.

    mkdir -p agents/stagehand-deps agents/home-stagehand
    cp bridges/stagehand/package.json bridges/stagehand/package-lock.json agents/stagehand-deps/
    cd agents/stagehand-deps
    PATH="$PWD/../node/bin:$PATH" HOME="$PWD/../home-stagehand" npm ci --ignore-scripts

45 packages, 33 MB. None of them has an install script. The browser is Chrome for Testing 161.0.8219.4 (Playwright's
chromium 1260), 379 MB, in `agents/chrome-stagehand`, by Playwright 1.66.1:

    PLAYWRIGHT_BROWSERS_PATH=agents/chrome-stagehand playwright install --no-shell chromium

## Sandbox

`lateclick/bridges/stagehand.sb`: this computer only, writes only to the home folder of the run and to the browser's small lock
folder in the system's temp folder, no window server, no screen capture, no microphone. No API key is used; where one is
needed it is the word `test`.

Chrome's network log shows what the browser itself tried. Stagehand tried nothing outside this computer, except
`api.openai.com` in `provider` mode, which went to our server. No telemetry and nothing to Browserbase was seen; tracing is off
unless the caller sets an address for it. Chrome tried three things of its own, and the sandbox refused all of them:

| What | Refused as | Now |
| --- | --- | --- |
| the time, `http://clients2.google.com/time/1/current` | port 53 and mDNSResponder, for the name | not tried any more |
| `https://www.google.com/async/folae` | the same | not tried any more |
| a test whether IPv6 works: a UDP socket to `2001:4860:4860::8888`, Google's public name server | port 443, up to once per second | still there |

Stagehand already starts Chrome with `--disable-background-networking` and `--disable-component-update`; they do not cover
these. The harness adds `--host-resolver-rules=MAP * ~NOTFOUND,EXCLUDE 127.0.0.1,EXCLUDE localhost`, so Chrome asks no name server.
The test for IPv6 comes with the requests of our page, which asks for its state all the time: 61 times in a run of 60 s. In
the long runs that adds up to thousands of refused attempts in the system log. We know no documented flag against it. We do not use `--disable-features` or
`--enable-features`, because Stagehand sets both, and a second one would replace its list. The runs in the tables above were
made before this flag was added. After it, the tests in `tests/test_stagehand.py` give the same results.
