# Quickstart: https://github.com/openai/openai-python/blob/v3.77.0/README.md
"""The OpenAI client with the Responses API and one tool. The loop is written by hand, because the client runs no tools itself.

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

TOOL = {"type": "function", "name": "append_line", "description": "Append one line of text to the file.", "strict": True,
        "parameters": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"],
                       "additionalProperties": False}}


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


def request(items):
    return {"model": "gpt-4.1", "input": items, "tools": [TOOL]}


def handle(items, response):
    """Runs the tool calls of one answer. True: there were none, so this is the end."""
    calls = [item for item in response.output if item.type == "function_call"]
    if not calls:
        print("answer:", response.output_text, flush=True)
        return True
    for call in calls:
        items.append({"type": "function_call", "call_id": call.call_id, "name": call.name, "arguments": call.arguments})
        result = append_line(**json.loads(call.arguments))
        items.append({"type": "function_call_output", "call_id": call.call_id, "output": result})


def ask(client, items):
    if not STREAM:
        return client.responses.create(**request(items))
    with client.responses.stream(**request(items)) as events:
        return events.get_final_response()


async def ask_async(client, items):
    if not STREAM:
        return await client.responses.create(**request(items))
    async with client.responses.stream(**request(items)) as events:
        return await events.get_final_response()


def main():
    client, items = OpenAI(**settings()), [{"role": "user", "content": "Append one line to the file."}]
    while not handle(items, ask(client, items)):
        pass


async def main_async():
    client, items = AsyncOpenAI(**settings()), [{"role": "user", "content": "Append one line to the file."}]
    while not handle(items, await ask_async(client, items)):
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
