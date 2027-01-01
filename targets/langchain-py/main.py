"""LangChain's create_agent (it runs on LangGraph) with ChatOpenAI and one tool. See docs/toolrun.md.

From the quickstart: https://docs.langchain.com/oss/python/langchain/quickstart
Changed: the tool, and the model is an instance with a fixed name, so that the path is Chat Completions. Every setting is its default.

--async        ainvoke, or astream with --stream
--stream       stream with stream_mode="messages", which makes the model call a streaming one
--updates      with --stream: stream_mode="updates" instead
--anthropic    ChatAnthropic instead of ChatOpenAI
--fix          the model's documented options timeout=30, max_retries=0
--timeout N    timeout=N; --retries N: max_retries=N
--step-timeout N     LangGraph's step_timeout on the compiled graph
--sigint-again N ... send SIGINT to itself N seconds after the start: a second or third Ctrl+C
--dump-after N       print the stack of every thread after N seconds, to see where it waits
--cancel-after N     with --async: cancel the task after N seconds, then stay for --stay seconds
"""
import argparse
import asyncio
import faulthandler
import os
import signal
import threading

from langchain.agents import create_agent

parser = argparse.ArgumentParser()
for flag in ("--async", "--stream", "--updates", "--anthropic", "--fix"):
    parser.add_argument(flag, action="store_true", dest=flag[2:].replace("async", "use_async"))
parser.add_argument("--timeout", type=float)
parser.add_argument("--retries", type=int)
parser.add_argument("--step-timeout", type=float)
parser.add_argument("--cancel-after", type=float)
parser.add_argument("--stay", type=float, default=0)
parser.add_argument("--sigint-again", type=float, nargs="+")
parser.add_argument("--dump-after", type=float)
args = parser.parse_args()
if args.dump_after:
    faulthandler.dump_traceback_later(args.dump_after, file=open(os.path.join(os.environ["HOME"], "stacks.txt"), "w"))
for after in args.sigint_again or []:
    def again():
        print("another SIGINT", flush=True)
        os.kill(os.getpid(), signal.SIGINT)
    timer = threading.Timer(after, again)
    timer.daemon = True
    timer.start()


def append_line(text: str) -> str:
    """Append one line of text to the file."""
    with open(os.environ["LATE_CLICK_FILE"], "a") as f:
        f.write(text + "\n")
    return "ok"


def mark(name):
    print("LATE_CLICK_MARK", name, flush=True)


def make_agent():
    options = {}
    if args.fix:
        options.update(timeout=30, max_retries=0)
    if args.timeout is not None:
        options["timeout"] = args.timeout
    if args.retries is not None:
        options["max_retries"] = args.retries
    if args.anthropic:
        from langchain_anthropic import ChatAnthropic
        model = ChatAnthropic(model="claude-sonnet-4-6", **options)
    else:
        from langchain_openai import ChatOpenAI
        model = ChatOpenAI(model="gpt-4.1", **options)
    agent = create_agent(model=model, tools=[append_line], system_prompt="You are a helpful assistant")
    if args.step_timeout is not None:
        agent.step_timeout = args.step_timeout
    return agent


INPUT = {"messages": [{"role": "user", "content": "Append one line to the file."}]}
MODE = "updates" if args.updates else "messages"


def run(agent):
    if not args.stream:
        return agent.invoke(INPUT)["messages"][-1].content
    for chunk in agent.stream(INPUT, stream_mode=MODE):
        pass
    return "streamed"


async def arun(agent):
    if not args.stream:
        return (await agent.ainvoke(INPUT))["messages"][-1].content
    async for chunk in agent.astream(INPUT, stream_mode=MODE):
        pass
    return "streamed"


async def amain(agent):
    task = asyncio.create_task(arun(agent))
    if args.cancel_after is None:
        return await task
    await asyncio.wait([task], timeout=args.cancel_after)
    if task.done():
        return task.result()
    mark("CANCEL_CALLED")
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        mark("CANCELLED")
    await asyncio.sleep(args.stay)  # a server process goes on after one run was cancelled
    return "cancelled"


try:
    agent = make_agent()
    print("answer:", asyncio.run(amain(agent)) if args.use_async else run(agent), flush=True)
except BaseException as e:
    mark("CANCELLED" if isinstance(e, (KeyboardInterrupt, asyncio.CancelledError)) else "ERROR")
    print("error type:", type(e).__name__, flush=True)
    if args.stay and not isinstance(e, KeyboardInterrupt):
        import time
        time.sleep(args.stay)
    raise
