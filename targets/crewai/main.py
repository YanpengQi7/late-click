"""CrewAI with one agent, one task and one tool. Every setting is the default, unless an option below changes it.

From https://docs.crewai.com/v1.15.56/en/concepts/crews ("Kicking Off a Crew"), .../concepts/agents ("Direct Code Definition", "Direct Agent
Interaction with kickoff()") and .../concepts/tools ("Utilizing the tool Decorator"). The quickstart page builds a whole project with files
and a web search, so the program uses the plain Agent, Task and Crew of these pages instead. See docs/toolrun.md.

  (nothing)           crew.kickoff()
  --akickoff          await crew.akickoff(), "native async"
  --kickoff-async     await crew.kickoff_async(), "thread-based"
  --agent             agent.kickoff(), no crew and no task
  --agent-async       await agent.kickoff_async()
  --stream            Crew(stream=True)
  --max-time N        Agent(max_execution_time=N). Off by default
  --timeout N         LLM(timeout=N)
  --retries N         LLM(max_retries=N)
  --task-retries N    Agent(max_retry_limit=N)
  --cancel-after N    with --akickoff or --kickoff-async: cancel the asyncio task. With --stream: streaming.close(), or aclose() with --akickoff
  --again             when the first crew failed, build a new one and start it, as a job queue would
  --collector         send CrewAI's telemetry to a small server in this program, for a sandbox without other connections
  --stay N            stay alive for N seconds after the end, as a server or a worker process would
"""
import argparse
import asyncio
import os
import threading
import time

from crewai import LLM, Agent, Crew, Task
from crewai.tools import tool

MODEL = "gpt-6-luna"  # CrewAI's own default. Only needed by name when LLM() gets an option
ASK = "Append one line to the file."

p = argparse.ArgumentParser()
for name in ("akickoff", "kickoff-async", "agent", "agent-async", "stream", "again", "collector"):
    p.add_argument("--" + name, action="store_true")
for name in ("max-time", "timeout", "retries", "task-retries", "cancel-after", "stay"):
    p.add_argument("--" + name, type=int)
a = p.parse_args()


@tool("append_line")
def append_line(text: str) -> str:
    """Append one line of text to the file."""
    with open(os.environ["LATE_CLICK_FILE"], "a") as f:
        f.write(text + "\n")
    return "ok"


def mark(name):
    print("LATE_CLICK_MARK " + name, flush=True)


def local_collector():
    """The telemetry of CrewAI as it is, but its exporter has the address of a server in this process, which answers 200."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from crewai.telemetry.telemetry import Telemetry

    class Collector(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.end_headers()
            print("the collector got", self.path, flush=True)

        def log_message(self, *args):
            pass
    server = ThreadingHTTPServer(("127.0.0.1", 0), Collector)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    Telemetry()._exporter._endpoint = "http://127.0.0.1:%d/v1/traces" % server.server_port


def new_agent():
    options = {}
    if a.timeout is not None or a.retries is not None:
        given = {"timeout": a.timeout, "max_retries": a.retries}
        options["llm"] = LLM(model=MODEL, **{k: v for k, v in given.items() if v is not None})
    if a.max_time is not None:
        options["max_execution_time"] = a.max_time
    if a.task_retries is not None:
        options["max_retry_limit"] = a.task_retries
    return Agent(role="Writer", goal="Append lines to the file", backstory="You write lines to a file.", tools=[append_line], **options)


def new_crew():
    agent = new_agent()
    task = Task(description=ASK, expected_output="A short confirmation.", agent=agent)
    return Crew(agents=[agent], tasks=[task], **({"stream": True} if a.stream else {}))


def read(streaming):
    """Reads the stream to its end. --cancel-after closes it from another thread, because this one waits in the loop."""
    if a.cancel_after is not None:
        def close():
            time.sleep(a.cancel_after)
            mark("CANCEL_SENT")
            try:
                streaming.close()
                mark("CLOSE_RETURNED")
            except BaseException as e:
                print("close() raised", type(e).__name__, e, flush=True)
                mark("CLOSE_FAILED")
        threading.Thread(target=close, daemon=True).start()
    for _ in streaming:
        pass
    return streaming.result


async def aread(streaming):
    async def loop():
        async for _ in streaming:
            pass
    if a.cancel_after is None:
        await loop()
        return streaming.result
    # The documented form has aclose() in a finally block: it runs when the reader is cancelled.
    try:
        await asyncio.wait_for(loop(), a.cancel_after)
    finally:
        mark("CANCEL_SENT")
        await streaming.aclose()
        mark("CLOSE_RETURNED")


def failed(e):
    stopped = isinstance(e, (KeyboardInterrupt, asyncio.CancelledError)) or (a.stream and a.cancel_after is not None)
    mark("CANCELLED" if stopped else "ERROR")
    print("%s: %s" % (type(e).__name__, str(e)[:300]), flush=True)


def done(result):
    print("answer:", result, flush=True)
    mark("DONE")


async def start_async():
    if a.agent_async:
        return await new_agent().kickoff_async(ASK)
    crew = new_crew()
    call = crew.akickoff() if a.akickoff else crew.kickoff_async()
    if a.stream:
        return await aread(await call)
    if a.cancel_after is None:
        return await call
    running = asyncio.create_task(call)
    await asyncio.sleep(a.cancel_after)
    mark("CANCEL_SENT")
    running.cancel()
    return await running


async def main_async():
    """The caller is inside the loop, so the mark is the moment when the await returns, not the later end of asyncio.run()."""
    for last in (False, True) if a.again else (True,):
        try:
            return done(await start_async())
        except BaseException as e:
            failed(e)
            if last:
                raise
        finally:
            if last and a.stay:
                await asyncio.sleep(a.stay)


def start():
    if a.agent:
        return new_agent().kickoff(ASK)
    result = new_crew().kickoff()
    return read(result) if a.stream else result


def main():
    for last in (False, True) if a.again else (True,):
        try:
            return done(start())
        except BaseException as e:
            failed(e)
            if last:
                raise
        finally:
            if a.stay and last:
                time.sleep(a.stay)


if a.collector:
    local_collector()
if a.akickoff or a.kickoff_async or a.agent_async:
    asyncio.run(main_async())
else:
    main()
mark("END_OF_PROGRAM")
