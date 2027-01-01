# Quickstart: https://github.com/openai/openai-python/blob/v3.77.0/README.md
"""The OpenAI client with Chat Completions and one tool. The loop is written by hand, because the client runs no tools itself.

Every setting of the client is its default. Options: --stream asks for a stream, --async uses the async client, --fix sets
timeout=30 and max_retries=0, --timeout S and --retries N set one of the two, --cancel-after S (with --async) cancels the task,
--linger S stays alive after an error or a cancel. See docs/toolrun.md.
"""
import asyncio
import json
import os
import sys
import time

from openai import AsyncOpenAI, OpenAI

TOOL = {"type": "function", "function": {
    "name": "append_line", "description": "Append one line of text to the file.",
    "parameters": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}}}


def append_line(text):
    with open(os.environ["LATE_CLICK_FILE"], "a") as f:
        f.write(text + "\n")
    return "ok"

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


def request(messages):
    return {"model": "gpt-4.1", "messages": messages, "tools": [TOOL]}


def handle(messages, message):
    """Runs the tool calls of one answer. True: there were none, so this is the end."""
    if not message.tool_calls:
        print("answer:", message.content, flush=True)
        return True
    messages.append({"role": "assistant", "content": message.content, "tool_calls": [
        {"id": c.id, "type": "function", "function": {"name": c.function.name, "arguments": c.function.arguments}}
        for c in message.tool_calls]})
    for call in message.tool_calls:
        result = append_line(**json.loads(call.function.arguments))
        messages.append({"role": "tool", "tool_call_id": call.id, "content": result})


def ask(client, messages):
    if not STREAM:
        return client.chat.completions.create(**request(messages)).choices[0].message
    with client.chat.completions.stream(**request(messages)) as events:
        return events.get_final_completion().choices[0].message


async def ask_async(client, messages):
    if not STREAM:
        return (await client.chat.completions.create(**request(messages))).choices[0].message
    async with client.chat.completions.stream(**request(messages)) as events:
        return (await events.get_final_completion()).choices[0].message


def main():
    client, messages = OpenAI(**settings()), [{"role": "user", "content": "Append one line to the file."}]
    while not handle(messages, ask(client, messages)):
        pass


async def main_async():
    client, messages = AsyncOpenAI(**settings()), [{"role": "user", "content": "Append one line to the file."}]
    while not handle(messages, await ask_async(client, messages)):
        pass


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
