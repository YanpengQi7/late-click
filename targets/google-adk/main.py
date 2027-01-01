"""Google ADK: an Agent and a Runner with one function tool. ADK calls the function itself.

The agent and the model name are from the README at the release tag: https://github.com/google/adk-python/blob/v2.17.1/README.md
(the README shows no Runner; Runner with InMemorySessionService is ADK's public API for running an agent from a program).
Retry options: https://adk.dev/agents/models/google-gemini/
Client options (client_kwargs): the docstring of google.adk.models.Gemini at v2.17.1.

Every setting is its default. Options select a variant:
  --async          runner.run_async() instead of runner.run()
  --stream         RunConfig(streaming_mode=StreamingMode.SSE)
  --fix            Gemini(client_kwargs={"http_options": HttpOptions(timeout=30000)})
  --timeout N      the same with N s
  --attempts N     Gemini(retry_options=HttpRetryOptions(attempts=N))
  --agent-timeout N      Agent(timeout=N), the time limit that every ADK node has (google/adk/workflow/_base_node.py)
  --run-http-timeout N   RunConfig(http_options=HttpOptions(timeout=N s))
  --abort N        run_async(abort_signal=...), the signal is set after N s
  --task-cancel N  the task that reads run_async() is cancelled after N s
  --stay N         the process lives N s more after the call, as a server would
See docs/toolrun.md.
"""
import argparse
import asyncio
import os
import time

from google.adk import Agent, Runner
from google.adk.agents.run_config import RunConfig, StreamingMode
from google.adk.models import Gemini
from google.adk.sessions import InMemorySessionService
from google.genai import types

MODEL = "gemini-3.5-flash"


def append_line(text: str) -> str:
    """Append one line of text to the file."""
    with open(os.environ["LATE_CLICK_FILE"], "a") as f:
        f.write(text + "\n")
    return "ok"


def mark(name):
    print("LATE_CLICK_MARK", name, flush=True)


def mark_failure(e):
    mark("CANCELLED" if isinstance(e, (KeyboardInterrupt, asyncio.CancelledError)) else "ERROR")
    print("error:", type(e).__name__, e, flush=True)


p = argparse.ArgumentParser()
for flag in ("--async", "--stream", "--fix"):
    p.add_argument(flag, action="store_true")
for flag in ("--timeout", "--abort", "--task-cancel", "--stay", "--agent-timeout", "--run-http-timeout"):
    p.add_argument(flag, type=float)
p.add_argument("--attempts", type=int)
a = p.parse_args()

timeout = 30 if a.fix else a.timeout
model = MODEL
if timeout is not None or a.attempts is not None:
    options = {}
    if timeout is not None:
        options["client_kwargs"] = {"http_options": types.HttpOptions(timeout=int(timeout * 1000))}  # milliseconds
    if a.attempts is not None:
        options["retry_options"] = types.HttpRetryOptions(attempts=a.attempts)
    model = Gemini(model=MODEL, **options)

node = {} if a.agent_timeout is None else {"timeout": a.agent_timeout}
agent = Agent(name="writer_agent", model=model, instruction="You are a helpful assistant.", tools=[append_line], **node)
sessions = InMemorySessionService()
runner = Runner(app_name="app", agent=agent, session_service=sessions)
MESSAGE = types.Content(role="user", parts=[types.Part(text="Append one line to the file.")])
run_config = {}
if a.stream:
    run_config["streaming_mode"] = StreamingMode.SSE
if a.run_http_timeout is not None:
    run_config["http_options"] = types.HttpOptions(timeout=int(a.run_http_timeout * 1000))
config = {"run_config": RunConfig(**run_config)} if run_config else {}


def show(event):
    for part in (event.content.parts or []) if event.content else []:
        if part.text:
            print("answer:", part.text, flush=True)
    if event.error_code:  # ADK can report a failure as an event instead of an exception
        mark("ERROR")
        print("error event:", event.error_code, event.error_message, flush=True)


async def call(session_id, **more):
    async for event in runner.run_async(user_id="u", session_id=session_id, new_message=MESSAGE, **config, **more):
        show(event)


async def amain():
    session = await sessions.create_session(app_name="app", user_id="u")
    try:
        if a.abort is not None:
            signal = asyncio.Event()
            task = asyncio.create_task(call(session.id, abort_signal=signal))
            await asyncio.wait([task], timeout=a.abort)
            if not task.done():
                mark("STOP")
                signal.set()
            await task
            mark("RETURNED")
        elif a.task_cancel is not None:
            task = asyncio.create_task(call(session.id))
            await asyncio.wait([task], timeout=a.task_cancel)
            if not task.done():
                mark("STOP")
                task.cancel()
            await task
        else:
            await call(session.id)
    except BaseException as e:
        mark_failure(e)
        if a.stay:
            await asyncio.sleep(a.stay)
        raise
    if a.stay:
        await asyncio.sleep(a.stay)


def main():
    if getattr(a, "async") or a.abort is not None or a.task_cancel is not None:
        return asyncio.run(amain())
    session = asyncio.run(sessions.create_session(app_name="app", user_id="u"))
    try:
        for event in runner.run(user_id="u", session_id=session.id, new_message=MESSAGE, **config):
            show(event)
    except BaseException as e:
        mark_failure(e)
        if a.stay:
            time.sleep(a.stay)
        raise
    if a.stay:
        time.sleep(a.stay)


main()
