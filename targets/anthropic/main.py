# Quickstart: https://github.com/anthropics/anthropic-sdk-python/blob/v2.25.0/tools.md
"""The Anthropic client with its own tool runner and one tool.

Every setting of the client is its default. Options: --stream asks for a stream, --async uses the async client, --fix sets
timeout=30 and max_retries=0, --timeout S and --retries N set one of the two, --cancel-after S (with --async) cancels the task,
--linger S stays alive after an error or a cancel. See docs/toolrun.md.
"""
import asyncio
import os
import sys
import time

from anthropic import Anthropic, AsyncAnthropic, beta_async_tool, beta_tool


@beta_tool
def append_line(text: str) -> str:
    """Append one line of text to the file.

    Args:
        text: The line.
    """
    with open(os.environ["LATE_CLICK_FILE"], "a") as f:
        f.write(text + "\n")
    return "ok"


@beta_async_tool(name="append_line")
async def append_line_async(text: str) -> str:
    """Append one line of text to the file.

    Args:
        text: The line.
    """
    return append_line.func(text)

def option(name, kind=float):
    return kind(sys.argv[sys.argv.index(name) + 1]) if name in sys.argv else None


STREAM, ASYNC, LINGER = "--stream" in sys.argv, "--async" in sys.argv, option("--linger") or 0


def settings():
    """Nothing, so every default, unless an option asks for the documented settings."""
    out = {}
    if "--fix" in sys.argv:
        out.update(timeout=30, max_retries=0)
    if "--timeout" in sys.argv:
        out["timeout"] = option("--timeout")
    if "--retries" in sys.argv:
        out["max_retries"] = option("--retries", int)
    return out


def request(tool):
    return {"model": "claude-haiku-5-5", "max_tokens": 1000, "tools": [tool],
            "messages": [{"role": "user", "content": "Append one line to the file."}]}


def answer(message):
    print("answer:", "".join(block.text for block in message.content if block.type == "text"), flush=True)


def main():
    client = Anthropic(**settings())
    if STREAM:
        for stream in client.beta.messages.tool_runner(stream=True, **request(append_line)):
            message = stream.get_final_message()
    else:
        for message in client.beta.messages.tool_runner(**request(append_line)):
            pass
    answer(message)


async def main_async():
    client = AsyncAnthropic(**settings())
    if STREAM:
        async for stream in client.beta.messages.tool_runner(stream=True, **request(append_line_async)):
            message = await stream.get_final_message()
    else:
        async for message in client.beta.messages.tool_runner(**request(append_line_async)):
            pass
    answer(message)


def mark(name):
    print("LATE_CLICK_MARK", name, flush=True)


async def run_async():
    """The call in a task. --cancel-after S cancels the task; --linger S keeps the event loop alive after an error or a cancel."""
    task = asyncio.create_task(main_async())
    done, _ = await asyncio.wait({task}, timeout=option("--cancel-after"))
    if not done:
        mark("CANCEL_CALLED")
        task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        mark("CANCELLED")
    except Exception as e:
        print("error:", type(e).__name__, e, flush=True)
        mark("ERROR")
    else:
        return
    await asyncio.sleep(LINGER)
    sys.exit(1)


if ASYNC:
    try:
        asyncio.run(run_async())
    except KeyboardInterrupt:
        mark("CANCELLED")
        raise
else:
    try:
        main()
    except BaseException as e:
        print("error:", type(e).__name__, e, flush=True)
        mark("CANCELLED" if isinstance(e, KeyboardInterrupt) else "ERROR")
        time.sleep(LINGER)
        raise
