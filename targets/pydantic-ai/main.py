"""Pydantic AI with one plain tool. The agent runs the tool itself.

From the README at the release tag: https://github.com/pydantic/pydantic-ai/blob/v2.85.0/README.md
Timeouts, run timeout and CancellationToken: https://github.com/pydantic/pydantic-ai/blob/v2.85.0/docs/timeouts.md
Retries: https://github.com/pydantic/pydantic-ai/blob/v2.85.0/docs/retries.md

Every setting is its default. Options select a variant:
  --google            a Gemini model instead of an OpenAI one
  --async             await agent.run() instead of agent.run_sync()
  --stream            async with agent.run_stream()
  --fix               ModelSettings(timeout=30, max_retries=0)
  --timeout N         ModelSettings(timeout=N)
  --retries N         ModelSettings(max_retries=N)
  --request-timeout N ModelSettings(request_timeout=N)
  --run-timeout N     run(..., timeout=N)
  --token N           run_sync with a CancellationToken, cancelled from a thread after N s
  --task-cancel N     the task of agent.run() is cancelled after N s
  --stay N            the process lives N s more after the call, as a server would
See docs/toolrun.md.
"""
import argparse
import asyncio
import os
import threading
import time

from pydantic_ai import Agent, CancellationToken
from pydantic_ai.exceptions import RunCancelled, RunTimedOut

PROMPT = "Append one line to the file."


def mark(name):
    print("LATE_CLICK_MARK", name, flush=True)


def mark_failure(e):
    cancelled = isinstance(e, (KeyboardInterrupt, asyncio.CancelledError, RunCancelled)) and not isinstance(e, RunTimedOut)
    mark("CANCELLED" if cancelled else "ERROR")
    print("error:", type(e).__name__, e, flush=True)


p = argparse.ArgumentParser()
for flag in ("--google", "--async", "--stream", "--fix"):
    p.add_argument(flag, action="store_true")
for flag in ("--timeout", "--request-timeout", "--run-timeout", "--token", "--task-cancel", "--stay"):
    p.add_argument(flag, type=float)
p.add_argument("--retries", type=int)
a = p.parse_args()

settings = {"timeout": 30, "max_retries": 0} if a.fix else {}
for name, value in (("timeout", a.timeout), ("max_retries", a.retries), ("request_timeout", a.request_timeout)):
    if value is not None:
        settings[name] = value

agent = Agent("google:gemini-3.5-flash" if a.google else "openai:gpt-6.1-sol", **({"model_settings": settings} if settings else {}))


@agent.tool_plain
def append_line(text: str) -> str:
    """Append one line of text to the file."""
    with open(os.environ["LATE_CLICK_FILE"], "a") as f:
        f.write(text + "\n")
    return "ok"


run_options = {} if a.run_timeout is None else {"timeout": a.run_timeout}


async def call():
    if a.stream:
        async with agent.run_stream(PROMPT, **run_options) as result:
            return await result.get_output()
    return (await agent.run(PROMPT, **run_options)).output


async def amain():
    try:
        if a.task_cancel is None:
            print("answer:", await call(), flush=True)
        else:
            task = asyncio.create_task(call())
            await asyncio.wait([task], timeout=a.task_cancel)
            if not task.done():
                mark("STOP")
                task.cancel()
            print("answer:", await task, flush=True)
    except BaseException as e:
        mark_failure(e)
        if a.stay:
            await asyncio.sleep(a.stay)
        raise
    if a.stay:
        await asyncio.sleep(a.stay)


def main():
    if getattr(a, "async") or a.stream or a.task_cancel is not None:
        return asyncio.run(amain())
    if a.token is not None:
        token = CancellationToken()
        run_options["cancellation_token"] = token
        timer = threading.Timer(a.token, lambda: (mark("STOP"), token.cancel()))
        timer.daemon = True
        timer.start()
    try:
        print("answer:", agent.run_sync(PROMPT, **run_options).output, flush=True)
    except BaseException as e:
        mark_failure(e)
        if a.stay:
            time.sleep(a.stay)
        raise
    if a.stay:
        time.sleep(a.stay)


main()
