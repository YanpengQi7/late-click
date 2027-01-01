# Quickstart: https://github.com/googleapis/python-genai/blob/v3.12.0/README.md
"""The Google GenAI client with a Python function as its tool. The client calls the function itself.

Every setting of the client is its default. Options: --stream asks for a stream, --async uses client.aio, --fix sets
HttpOptions(timeout=30000), --timeout S sets it to S seconds, --retry-options sets the documented retry_options=HttpRetryOptions(),
--retries N sets attempts=N+1, --chat (without --async) makes the same call through client.chats, --cancel-after S (with --async)
cancels the task, --linger S stays alive after an error or a cancel.
See docs/toolrun.md.
"""
import asyncio
import os
import sys
import time

from google import genai
from google.genai import types



def append_line(text: str) -> str:
    """Append one line of text to the file."""
    with open(os.environ["LATE_CLICK_FILE"], "a") as f:
        f.write(text + "\n")
    return "ok"

def option(name, kind=float):
    return kind(sys.argv[sys.argv.index(name) + 1]) if name in sys.argv else None


STREAM, ASYNC, LINGER = "--stream" in sys.argv, "--async" in sys.argv, option("--linger") or 0


def client_settings():
    """Nothing, so every default, unless an option asks for the documented settings."""
    http = {}
    if "--fix" in sys.argv:
        http["timeout"] = 30000  # milliseconds
    if "--timeout" in sys.argv:
        http["timeout"] = int(option("--timeout") * 1000)
    if "--retry-options" in sys.argv:
        http["retry_options"] = types.HttpRetryOptions()  # the documented retries, with their own defaults
    if "--retries" in sys.argv:
        http["retry_options"] = types.HttpRetryOptions(attempts=option("--retries", int) + 1)
    return {"http_options": types.HttpOptions(**http)} if http else {}


def request():
    return {"model": "gemini-2.5-flash", "contents": "Append one line to the file.",
            "config": types.GenerateContentConfig(tools=[append_line])}


def main():
    client = genai.Client(**client_settings())
    if "--chat" in sys.argv:
        chat, ask = client.chats.create(model=request()["model"], config=request()["config"]), request()["contents"]
        text = "".join(chunk.text or "" for chunk in chat.send_message_stream(ask)) if STREAM else chat.send_message(ask).text
    elif STREAM:
        text = "".join(chunk.text or "" for chunk in client.models.generate_content_stream(**request()))
    else:
        text = client.models.generate_content(**request()).text
    print("answer:", text, flush=True)


async def main_async():
    client = genai.Client(**client_settings())
    if STREAM:
        text = ""
        async for chunk in await client.aio.models.generate_content_stream(**request()):
            text += chunk.text or ""
    else:
        text = (await client.aio.models.generate_content(**request())).text
    print("answer:", text, flush=True)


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
