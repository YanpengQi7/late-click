"""OpenAI Agents SDK with one plain function tool: Runner.run, or Runner.run_streamed with --stream.

Quickstart: https://github.com/openai/openai-agents-python/blob/v0.30.0/docs/quickstart.md
Timeout: https://github.com/openai/openai-agents-python/blob/v0.30.0/docs/models/index.md#model-call-timeouts
Cancel: https://github.com/openai/openai-agents-python/blob/v0.30.0/docs/streaming.md

Every setting of the SDK is its default. Options of this program:
  --stream            Runner.run_streamed
  --fix               the documented option ModelSettings(timeout=30)
  --timeout N         ModelSettings(timeout=N)
  --client-timeout N  set_default_openai_client(AsyncOpenAI(timeout=N)); the retries of the client stay
  --cancel-after N    after N seconds: result.cancel() with --stream, else cancel the task of Runner.run
  --after-turn        with --stream and --cancel-after: result.cancel(mode="after_turn")
"""
import asyncio
import os
import sys

from openai import AsyncOpenAI

from agents import Agent, ModelSettings, Runner, function_tool, set_default_openai_client


def value(name):
    return float(sys.argv[sys.argv.index(name) + 1]) if name in sys.argv else None


def mark(name):
    print("LATE_CLICK_MARK", name, flush=True)


@function_tool
def append_line(text: str) -> str:
    """Append one line of text to the file."""
    with open(os.environ["LATE_CLICK_FILE"], "a") as f:
        f.write(text + "\n")
    return "ok"


async def main():
    if value("--client-timeout") is not None:
        set_default_openai_client(AsyncOpenAI(timeout=value("--client-timeout")))
    more = {}
    timeout = value("--timeout") or (30 if "--fix" in sys.argv else None)
    if timeout:
        more["model_settings"] = ModelSettings(timeout=timeout)
    agent = Agent(name="Assistant", instructions="You are a helpful assistant", tools=[append_line], **more)
    text, cancel_after = "Append one line to the file.", value("--cancel-after")

    if "--stream" in sys.argv:
        result = Runner.run_streamed(agent, text)
        if cancel_after is not None:
            mode = "after_turn" if "--after-turn" in sys.argv else "immediate"
            asyncio.get_running_loop().call_later(cancel_after, lambda: (mark("CANCELLED"), result.cancel(mode=mode)))
        async for _event in result.stream_events():
            pass
        print("stream ended, final output:", result.final_output, flush=True)
        mark("RETURNED")
        return

    task = asyncio.create_task(Runner.run(agent, text))
    if cancel_after is not None:
        asyncio.get_running_loop().call_later(cancel_after, lambda: (mark("CANCELLED"), task.cancel()))
    try:
        result = await task
    except asyncio.CancelledError:
        if cancel_after is None or not task.cancelled():
            raise
        mark("RETURNED")
        return
    print("answer:", result.final_output, flush=True)


try:
    asyncio.run(main())
except BaseException as e:
    mark("CANCELLED" if isinstance(e, KeyboardInterrupt) else "ERROR")
    raise
