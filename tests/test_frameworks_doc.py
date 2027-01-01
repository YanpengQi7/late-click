"""Every number of docs/frameworks.md, counted again from evidence/2027-01-01-frameworks.

The page is cut into blocks: a row of a table, a list item, a paragraph. For each block that has a number, a test below says which numbers it must
have, in their order, and gets them from the runs. A number that changes, and a block with a number that no test knows, both fail.
"""
import collections
import json
import math
import os
import re
import unittest

import run
from tests.test_docs import flat, read, runs_of

FOLDER = "2027-01-01-frameworks"
PAGE = os.path.join(run.ROOT, "docs", "frameworks.md")
EVIDENCE = os.path.join(run.ROOT, "evidence", FOLDER)
NUMBER = re.compile(r"\d+(?:[.:]\d+)*")
RUNS = runs_of(FOLDER, "*")
ONCE = "¹"
SEARCHED = " (searched 2027-01-01)"  # a date, and no number of ours
LIMIT = 45 * 60
LATE = [r for r in RUNS.values() if r["settings"]["fault"]["kind"] == "late"]
GOOGLES_LIMITS = ["10", "20"]  # minutes, from the linked comment in the source of @google/genai
GOOGLES = "²"  # the rows that this comment is about
CHAT = "google-genai-R9toolrun-events2-chat-stream-#"


def some(*patterns):
    """The runs with these names. In a pattern, {a,b} is either of the two and # a number."""
    found = {}
    for pattern in patterns:
        parts = re.split(r"(\{[^}]*\}|#|\*)", pattern)
        regex = "".join("(?:%s)" % "|".join(map(re.escape, part[1:-1].split(","))) if part.startswith("{") else
                        {"#": r"\d+", "*": ".*"}.get(part, re.escape(part)) for part in parts)
        new = {name: r for name, r in RUNS.items() if re.fullmatch(regex, name)}
        assert new, "no run is called " + pattern
        found.update(new)
    return [found[name] for name in sorted(found)]


def first(r):
    return r["requests"][0]["t"]


def marked(r, *names):
    """Seconds from the first request to the first of these marks."""
    return next(m["t"] for m in r["marks"] if m["name"] in names) - first(r)


def text_of(seconds):
    """As on the page: 30:01 from 100 s on, and 30.0 below."""
    return "%d:%02d" % divmod(round(seconds), 60) if seconds >= 99.95 else "%.1f" % seconds


def span(values, form=text_of):
    """The lowest and the highest value, or one if the page would show the same for both."""
    low, high = form(min(values)), form(max(values))
    return [low] if low == high else [low, high]


def told(*patterns):
    """When the caller got the error. ABORTED is how a stream of the Vercel AI SDK says it."""
    return span([marked(r, "ERROR", "ABORTED") for r in some(*patterns)])


def waiting(*patterns):
    """Nobody was told anything until the run was ended after 45 minutes."""
    for r in some(*patterns):
        assert (r["ended_by"], r["marks"], r["settings"]["limit_seconds"]) == ("limit", [], LIMIT), r["name"]
        assert LIMIT - 5 < r["seconds"] - first(r), r["name"]
    return ["45"]


def sent(*patterns):
    """How many requests, all with the same body."""
    found = some(*patterns)
    for r in found:
        assert len({q["body_sha256"] for q in r["requests"]}) == 1, r["name"]
    (count,) = {len(r["requests"]) for r in found}
    return [str(count)]


def left(r):
    return r["requests_still_open"] or r["alive_at_the_end"] or r["alive_outside_the_group"]


def interrupted(*patterns):
    """Ctrl+C: seconds until the process was gone, and the number of runs. Nothing is left."""
    found = some(*patterns)
    assert not any(left(r) for r in found)
    return span([r["exited_after_interrupt_seconds"] for r in found], "{:.2f}".format) + [str(len(found))]


def cancelled(*patterns, clean=True):
    """A cancel from code: the caller was back in less than 0.05 s. The number of runs."""
    found = some(*patterns)
    for r in found:
        before, *_, after_it = r["marks"]  # one right before the cancel, and one when the caller was back
        if before["name"] == "CANCELLED":  # the programs for the Agents SDK and Vercel print this one before the cancel
            assert after_it["name"] in ("RETURNED", "STREAM_ENDED"), r["name"]
        else:
            assert before["name"] in ("CANCEL_CALLED", "CANCEL_SENT", "STOP", "ABORT"), r["name"]
            assert after_it["name"] in ("CANCELLED", "RETURNED"), r["name"]
        back = after_it["t"] - first(r)
        assert 0 <= after_it["t"] - before["t"] < 0.05, r["name"]
        if clean:
            assert not left(r), r["name"]
            (request,) = r["requests"]
            assert request["t"] + request["gave_up_after"] - first(r) - back < 0.1, r["name"]
        else:
            assert r["requests_still_open"] and r["alive_at_the_end"], r["name"]
    return [str(len(found))]


def stuck(*patterns):
    """Ctrl+C, and 60 s later the process and the request were still there. Without the mark of a caller who was told."""
    found = some(*patterns)
    for r in found:
        assert r["settings"]["watch_after_seconds"] == 60 and r["ended_by"] == "still running after the interrupt", r["name"]
        assert r["requests_still_open"] and r["alive_at_the_end"] and not r["marks"], r["name"]
    return ["60", str(len(found))]


def ran(*patterns):
    """In how many runs the tool ran, and of how many."""
    found = some(*patterns)
    assert all(len(r["lines"]) < 2 for r in found)
    return [str(sum(len(r["lines"]) for r in found)), str(len(found))]


def blocks():
    """The blocks of the page, without the targets of links and with single spaces."""
    page, found = read(PAGE), []
    page = re.sub(r"\[#(\d+)\]\([^)]*/\1\)", "", page)  # an issue, when its number is the one of the link
    for part in re.split(r"\n\s*\n", page):
        for block in re.split(r"\n(?=\||- |#)", part):
            found.append(re.sub(r"\]\([^)]*\)", "]", " ".join(block.split()).replace(SEARCHED, "")))
    return found


def numbers(text):
    return NUMBER.findall(text)


OPENAI = "openai-{chat,responses}"
TIMEOUT = ["30", "0"]
MS = ["30000", "0"]


with open(os.path.join(EVIDENCE, "setups.json")) as f:
    SETUPS = json.load(f)


def version(target, package):
    return SETUPS[target]["packages"][package]


VERSIONS = {  # the packages that the first cell of a row names, in their order
    "| **openai** 3": [("openai-chat", "openai")], "| **anthropic** 2": [("anthropic", "anthropic")],
    "| **google-genai** 3": [("google-genai", "google-genai"), ("google-genai", "aiohttp")],
    "| **openai** 7": [("openai-node", "openai")], "| **@anthropic-ai/sdk** 1": [("anthropic-node", "@anthropic-ai/sdk")],
    "| **@google/genai** 3": [("google-genai-node", "@google/genai")],
    "| **LangChain** 1": [("langchain-py", "langchain"), ("langchain-py", "langgraph"), ("langchain-py", "langchain-openai")],
    "| the same: `ChatAnthropic`": [("langchain-py", "langchain-anthropic")],
    "| **LangChain JS** 1": [("langchain-js", "langchain"), ("langchain-js", "@langchain/openai")],
    "| **Vercel AI SDK** 7": [("vercel-ai", "ai")], "| **OpenAI Agents SDK** 0.30": [("agents-sdk-tool-py", "openai-agents")],
    "| **OpenAI Agents SDK** 0.25": [("agents-sdk-tool-js", "@openai/agents")], "| **Pydantic AI** 2": [("pydantic-ai", "pydantic-ai")],
    "| **Google ADK** 2": [("google-adk", "google-adk"), ("google-adk", "aiohttp")],
    "| **CrewAI** 1": [("crewai", "crewai"), ("crewai", "openai")]}


def rows():
    """The main table: the start of a row, and the numbers of its cells from Hang to Fix, and of the status."""
    return {
        "| **openai** 3.77.0, Python": [
            told(OPENAI + "-R{1,2}-*"), told(OPENAI + "-R{3,3b,3c}-*"), sent(OPENAI + "-R{1,2}-*") + sent(OPENAI + "-R{3,3b,3c}-*"),
            interrupted(OPENAI + "-R5-sync*") + cancelled(OPENAI + "-R5-async*"), ran(OPENAI + "-R6-*") + ran(OPENAI + "-R8-*"),
            TIMEOUT + told(OPENAI + "-R9*"), ["10", "2"]],
        "| **anthropic** 2.25.0": [
            told("anthropic-R{1,2}-*"), told("anthropic-R{3,3b,3c}-*"), sent("anthropic-R{1,2}-*") + sent("anthropic-R{3,3b,3c}-*"),
            interrupted("anthropic-R5-sync*") + cancelled("anthropic-R5-async*"), ran("anthropic-R6-*") + ran("anthropic-R8-*"),
            TIMEOUT + told("anthropic-R9*"), ["10", "5"]],
        "| **google-genai** 3.12.0": [
            waiting("google-genai-R{1,2}-*"), waiting("google-genai-R{3,3b}-*"),
            sent("google-genai-R{1,2}-{a,s}*") + sent("google-genai-R{3,3b}-{a,s}*"),
            interrupted("google-genai-R5-sync*") + cancelled("google-genai-R5-a*"),
            ran("google-genai-R6-{a,s}*") + ran("google-genai-R8-{a,s}*"),
            MS[:1] + told("google-genai-R9{hang,stall,headers}-{a,s}*"), []],
        "| **openai** 7.83.0": [
            told("openai-node-R{1,2}-*"), told("openai-node-R{3,3b,3c}-*"), sent("openai-node-R{1,2}-*") + sent("openai-node-R{3,3b,3c}-*"),
            interrupted("openai-node-R5sigint-*") + cancelled("openai-node-R5-*"), ran("openai-node-R6-*") + ran("openai-node-R8-*"),
            MS + told("openai-node-R9hang-*") + told("openai-node-R9stall-repeat400-stream"), ["10", "2"]],
        "| **@anthropic-ai/sdk** 1.25.0": [
            told("anthropic-node-R{1,2}-*"), told("anthropic-node-R{3,3b,3c}-*"),
            sent("anthropic-node-R{1,2}-*") + sent("anthropic-node-R{3,3b,3c}-*"),
            interrupted("anthropic-node-R5sigint-*") + cancelled("anthropic-node-R5-*"),
            ran("anthropic-node-R6-*") + ran("anthropic-node-R8-*"),
            MS + told("anthropic-node-R9hang-*") + MS[:1] + told("anthropic-node-R9stall-idle-*"), ["10", "5"]],
        "| **@google/genai** 3.12.0": [
            waiting("google-genai-node-R{1,2}-*"), waiting("google-genai-node-R{3,3b}-*"),
            sent("google-genai-node-R{1,2}-*") + sent("google-genai-node-R{3,3b}-*"),
            interrupted("google-genai-node-R5sigint-*") + cancelled("google-genai-node-R5-*"),
            ran("google-genai-node-R6-*") + ran("google-genai-node-R8-*"), MS[:1] + told("google-genai-node-R9*"), []],
        "| **LangChain** 1.7.1": [
            waiting("langchain-py-R1-{a,}invoke"), [], sent("langchain-py-R1-{a,}invoke"),
            interrupted("langchain-py-R5-sigint-{a,}invoke-#") + cancelled("langchain-py-R5-cancel-ainvoke-#"),
            ran("langchain-py-R6-{a,}invoke-#") + ran("langchain-py-R8-sigint-invoke-#", "langchain-py-R8-cancel-ainvoke-#"),
            TIMEOUT + told("langchain-py-R9-{a,}invoke-1"), []],
        "| the same with sync `stream(": [
            waiting("langchain-py-R2-stream"), waiting("langchain-py-R{3,3b,3c}-stream"),
            sent("langchain-py-R2-stream") + sent("langchain-py-R{3,3b,3c}-stream"), stuck("langchain-py-R5-sigint-stream-#"),
            ran("langchain-py-R6-stream-#") + ran("langchain-py-R8-sigint-stream-#"),
            told("langchain-py-R9-stream-1", "langchain-py-R9b-stall-stream"), []],
        "| the same with `astream(": [
            told("langchain-py-R2-{,anthropic-}astream"), told("langchain-py-R{3,3b,3c}-astream", "langchain-py-R3-anthropic-astream"),
            sent("langchain-py-R2-{,anthropic-}astream") + sent("langchain-py-R{3,3b,3c}-{,anthropic-}astream"),
            interrupted("langchain-py-R5-sigint-astream-#") + cancelled("langchain-py-R5-cancel-astream-#"),
            ran("langchain-py-R6-astream-#") + ran("langchain-py-R8-cancel-astream-#"),
            told("langchain-py-R9-astream-1", "langchain-py-R9b-stall-astream"), ["120"]],
        "| the same: `ChatAnthropic`": [
            waiting("langchain-py-R1-anthropic-*", "langchain-py-R2-anthropic-stream"), waiting("langchain-py-R3-anthropic-stream"),
            sent("langchain-py-R1-anthropic-*", "langchain-py-R2-anthropic-stream") + sent("langchain-py-R3-anthropic-stream"),
            interrupted("langchain-py-R5-sigint-anthropic-invoke-#") + stuck("langchain-py-S5-sigint-anthropic-stream-1")[:1],
            ran("langchain-py-R6-anthropic-invoke-#"), told("langchain-py-R9-anthropic-invoke-1"), []],
        "| **LangChain JS** 1.6.16": [
            told("langchain-js-R{1,2}-*"), told("langchain-js-R{3,3b,3c}-*"), sent("langchain-js-R{1,2}-*") + sent("langchain-js-R{3,3b,3c}-*"),
            interrupted("langchain-js-R5-sigint-*") + cancelled("langchain-js-R5-cancel-*"),
            ran("langchain-js-R6-*") + ran("langchain-js-R8-*"),
            MS + told("langchain-js-R9-*") + told("langchain-js-R9b-stall-stream*") + MS[:1] + per_call()[:1] + per_call()[2:], ["6"]],
        "| **Vercel AI SDK** 7.1.23": [
            told("vercel-ai-R1{,-rep,-anthropic}", "vercel-ai-R2{,-anthropic}"),
            told("vercel-ai-R3{b,c}{,-anthropic}", "vercel-ai-R3b-rep", "vercel-ai-R3-anthropic") + told("vercel-ai-R3{,-rep}"),
            sent("vercel-ai-R1{,-rep,-anthropic}", "vercel-ai-R2{,-anthropic}")
            + sent("vercel-ai-R3{b,c}{,-anthropic}", "vercel-ai-R3b-rep", "vercel-ai-R3-anthropic") + sent("vercel-ai-R3{,-rep}"),
            interrupted("vercel-ai-R5-sigint-*") + cancelled("vercel-ai-R5-cancel-*"), ran("vercel-ai-R6-*") + ran("vercel-ai-R8-*"),
            MS + told("vercel-ai-R9-*"), []],
        "| **OpenAI Agents SDK** 0.30.0": [
            told("agents-sdk-tool-py-R{1,2}"), told("agents-sdk-tool-py-R{3,3b,3c}"),
            sent("agents-sdk-tool-py-R{1,2}") + sent("agents-sdk-tool-py-R{3,3b,3c}"),
            interrupted("agents-sdk-tool-py-R5-sigint-*") + cancelled("agents-sdk-tool-py-R5-cancel-*"),
            ran("agents-sdk-tool-py-R6-#", "agents-sdk-tool-py-R6-stream-#") + ran("agents-sdk-tool-py-R8-{sigint,cancel}-*"),
            TIMEOUT[:1] + told("agents-sdk-tool-py-R9-*"), [version("agents-sdk-tool-py", "openai")]],
        "| **OpenAI Agents SDK** 0.25.0": [
            told("agents-sdk-tool-js-R{1,1-rep,2}"), told("agents-sdk-tool-js-R{3,3-rep,3b,3c}"),
            sent("agents-sdk-tool-js-R{1,1-rep,2}") + sent("agents-sdk-tool-js-R{3,3-rep,3b,3c}"),
            interrupted("agents-sdk-tool-js-R5-sigint-*") + cancelled("agents-sdk-tool-js-R5-cancel-*"),
            ran("agents-sdk-tool-js-R6-#", "agents-sdk-tool-js-R6-stream-#") + ran("agents-sdk-tool-js-R8-*"),
            MS[:1] + told("agents-sdk-tool-js-R9-*"), [version("agents-sdk-tool-js", "openai")]],
        "| **Pydantic AI** 2.85.0": [
            told("pydantic-ai-R1-{sync,async,repeat-sync}", "pydantic-ai-R2-stream"), told("pydantic-ai-R3-stream", "pydantic-ai-R3b-stream-events9"),
            sent("pydantic-ai-R1-{sync,async,repeat-sync}", "pydantic-ai-R2-stream") + sent("pydantic-ai-R3-stream", "pydantic-ai-R3b-stream-events9"),
            interrupted("pydantic-ai-R5-sigint-{sync,async,stream}-#") + cancelled("pydantic-ai-R5-{token-sync,taskcancel-async,taskcancel-stream}-#"),
            ran("pydantic-ai-R6-late-{sync,stream,runtimeout-sync,runtimeout-async,requesttimeout-async}-#")
            + ran("pydantic-ai-R8-{sigint-sync,token-sync,taskcancel-async,taskcancel-stream}-#"),
            TIMEOUT + told("pydantic-ai-R9-fix-{sync,stream-hang,stream-stall}-#")
            + [str(len(some("pydantic-ai-R9-fix-{sync,stream-hang,stream-stall}-#")))], [version("pydantic-ai", "openai")]],
        "| the same with Google |": [
            told("pydantic-ai-R1-{,repeat-}g-sync", "pydantic-ai-R2-g-stream"), told("pydantic-ai-R{3,3b}-g-stream"),
            sent("pydantic-ai-R1-{,repeat-}g-sync", "pydantic-ai-R2-g-stream") + sent("pydantic-ai-R{3,3b}-g-stream"),
            interrupted("pydantic-ai-R5-sigint-g-sync-#") + cancelled("pydantic-ai-R5-token-g-sync-#"),
            ran("pydantic-ai-R6-late-g-*") + ran("pydantic-ai-R8-token-g-sync-#"),
            told("pydantic-ai-R9-fix-g-*") + [str(len(some("pydantic-ai-R9-fix-g-*")))], ["20"]],
        "| **Google ADK** 2.17.1": [
            waiting("google-adk-R{1,2}-*"), waiting("google-adk-R{3,3b}-*"), sent("google-adk-R{1,2}-*") + sent("google-adk-R{3,3b}-*"),
            interrupted("google-adk-R5-*sigint*") + cancelled("google-adk-R5-{abort,abort-stream,aiohttp-abort,taskcancel}-#"),
            ran("google-adk-R6-*") + ran("google-adk-R8-*"),
            MS[:1] + told("google-adk-R9-{,aiohttp-}fix-{sync,async,stream-stall,astream-stall}-#")
            + [str(len(some("google-adk-R9-{,aiohttp-}fix-{sync,async,stream-stall,astream-stall}-#")))], [version("google-adk", "google-genai")]],
        "| **CrewAI** 1.15.56": [
            waiting("crewai-R{1,2}"), told("crewai-R{3,3b}"), sent("crewai-R{1,2}") + sent("crewai-R{3,3b}"),
            stuck("crewai-R5-sigint-{crew,stream}-#"),
            ran("crewai-R6-{crew,stream}-#") + ran("crewai-R8-sigint-crew-#") + ran("crewai-D7-1-crew-stay-#"),
            TIMEOUT + told("crewai-R9-timeout30") + ["0"] + told("crewai-R9-timeout30-task0"), [version("crewai", "openai"), "3"]],
        "| the same with `akickoff()`": [
            waiting("crewai-R1-akickoff", "crewai-R2-akickoff"), told("crewai-R3-akickoff"),
            sent("crewai-R1-akickoff", "crewai-R2-akickoff") + sent("crewai-R3-akickoff"),
            told_but_running("crewai-R5-{sigint-akickoff,cancel-akickoff,aclose-akickoff-stream}-#"),
            ran("crewai-R6-akickoff-#") + ran("crewai-R8-{cancel-akickoff,aclose-akickoff-stream}-#"),
            TIMEOUT + told("crewai-R9-timeout30-akickoff"), []],
        "| the same with `kickoff_async()`": [
            [], [], [], cancelled("crewai-R5-cancel-kickoff-async-#", clean=False), ran("crewai-R8-cancel-kickoff-async-#"), [], []],
        "| the same with `agent.kickoff()`": [
            told("crewai-R1-agent"), [], sent("crewai-R1-agent"), [], ran("crewai-R6-agent-#"),
            TIMEOUT + told("crewai-R9-timeout30-agent"), [version("crewai", "openai")]],
    }


def per_call():
    """LangChain JS with timeout in the options of the call: the error, and how many runs had this one."""
    runs = "langchain-js-R9c-stall-calltimeout-{stream,model}-#"
    assert asked("--call-timeout", runs) == ["30"]
    return told(runs) + count(runs, of=lambda r: r["last_lines"][-1].startswith("error type: TimeoutError "))


def told_but_running(*patterns):
    """The caller was told, and 60 s later the request and the process were still there."""
    found = some(*patterns)
    for r in found:
        assert r["requests_still_open"] and r["alive_at_the_end"], r["name"]
        assert r["seconds"] - first(r) - marked(r, "CANCELLED") >= 59.9, r["name"]
    return ["60", str(len(found))]


def faults():
    """The second table: headers only without and with a stream, and status 503."""
    def cell(time, *patterns):
        return time(*patterns) + sent(*patterns)

    def quick(*patterns):
        return told(*patterns) + sent(*patterns)
    return {
        "| openai, Python |": [
            cell(told, OPENAI + "-R4-{a,}sync"), cell(told, OPENAI + "-R4-{a,}sync-stream"), quick(OPENAI + "-R503-*")],
        "| anthropic, Python |": [
            cell(told, "anthropic-R4-{a,}sync"), cell(told, "anthropic-R4-{a,}sync-stream"), quick("anthropic-R503-*")],
        "| google-genai, Python |": [
            cell(waiting, "google-genai-R4-{sync,async,aiohttp-async}"), cell(waiting, "google-genai-R4-{sync,async,aiohttp-async}-stream"),
            quick("google-genai-R503-*")],
        "| openai, Node |": [
            cell(told, "openai-node-R4-{,repeat-}plain"), cell(told, "openai-node-R4-stream"), quick("openai-node-R503-*")],
        "| @anthropic-ai/sdk, Node |": [
            cell(told, "anthropic-node-R4-{,repeat-}plain"), cell(told, "anthropic-node-R4-stream"), quick("anthropic-node-R503-*")],
        "| @google/genai, Node |": [
            cell(waiting, "google-genai-node-R4-plain"), cell(waiting, "google-genai-node-R4-stream"), quick("google-genai-node-R503-*")],
        "| LangChain, Python, `ChatOpenAI` |": [
            cell(waiting, "langchain-py-R4-{a,}invoke"), cell(told, "langchain-py-R4-astream"), quick("langchain-py-X503-*")],
        "| LangChain JS |": [cell(told, "langchain-js-R4-invoke"), cell(told, "langchain-js-R4-stream"), quick("langchain-js-X503-*")],
        "| Vercel AI SDK |": [
            cell(told, "vercel-ai-R4-ns{,-anthropic}"), cell(told, "vercel-ai-R4{,-anthropic}"), quick("vercel-ai-X503*")],
        "| OpenAI Agents SDK, Python |": [
            cell(told, "agents-sdk-tool-py-R4-ns"), cell(told, "agents-sdk-tool-py-R4"), quick("agents-sdk-tool-py-X503*")],
        "| OpenAI Agents SDK, Node |": [
            cell(told, "agents-sdk-tool-js-R4-ns"), cell(told, "agents-sdk-tool-js-R4"), quick("agents-sdk-tool-js-X503*")],
        "| Pydantic AI, OpenAI |": [
            cell(told, "pydantic-ai-R4-sync"), cell(told, "pydantic-ai-R4-stream"), quick("pydantic-ai-X503-{sync,stream}-#")],
        "| Pydantic AI, Google |": [[], cell(told, "pydantic-ai-R4-g-stream"), quick("pydantic-ai-X503-g-sync-#")],
        "| Google ADK |": [
            cell(waiting, "google-adk-R4-sync"), cell(waiting, "google-adk-R4-{stream,aiohttp-astream}"), quick("google-adk-X503-*")],
        "| CrewAI, `crew.kickoff()` |": [
            cell(waiting, "crewai-R4"), cell(told, "crewai-R4-stream"), quick("crewai-X503-{crew,stream}")],
    }


def after(names, *patterns):
    """Seconds from the error of the caller to the line of the tool."""
    return span([r["lines"][0]["t"] - first(r) - marked(r, *names) for r in some(*patterns)])


def tool(*patterns, form="{:.2f}".format):
    """Seconds from the first request to the line of the tool."""
    return span([r["lines"][0]["t"] - first(r) for r in some(*patterns)], form)


def gone(*patterns):
    """Seconds from the first request to the end of the process."""
    return span([r["exited_after_seconds"] - first(r) for r in some(*patterns)])


def count(*patterns, of=lambda r: True):
    """How many of these runs are like that, and how many there are. "5 of 5" on the page."""
    found = some(*patterns)
    return [str(sum(1 for r in found if of(r))), str(len(found))]


def lines(*texts):
    return lambda r: [line["text"] for line in r["lines"]] == list(texts)


RETRIED = (  # only the first answer was late, and the client sends the request again
    "openai-{chat,responses,node}-R7-*", "anthropic-R7-*", "anthropic-node-R7-*", "google-genai-R7retry-*",
    "google-genai-node-R7retry-*", "langchain-{py,js}-R7-*", "agents-sdk-tool-{py,js}-R7-client-*", "pydantic-ai-R7-first-late-{sync,stream}-#",
    "google-adk-R7-*attempts2*", "crewai-R7-*")


def asked(option, *patterns):
    """A number in the command of these runs, like 20 in --max-time 20."""
    (value,) = {re.search(r" %s (\d+)" % option, r["command"]).group(1) for r in some(*patterns)}
    return [value]


def late(*patterns):
    """After how many seconds the answer came."""
    (value,) = {r["settings"]["fault"]["seconds"] for r in some(*patterns)}
    return ["%.0f" % value]


def told_late(r, mark="ERROR"):
    """The tool ran after the caller had the error, and one more request was sent."""
    return lines("answer-1")(r) and r["lines"][0]["t"] - first(r) > marked(r, mark) and len(r["requests"]) == 2


def told_after(r):
    """Seconds from Ctrl+C to the mark of a caller who was told."""
    return marked(r, "CANCELLED") + first(r) - r["interrupted_at_seconds"]


def collected(r):
    """The telemetry of CrewAI reached the small server in the program."""
    return any(line.startswith("the collector got ") for line in r["last_lines"])


def no_tool(r):
    return not r["lines"]


def prose():
    """The start of every other block with a number, and its numbers."""
    stay, short, scaled = "crewai-D7-1-crew-stay-#", "langchain-py-R6-step-", "crewai-R1-scaled-{crew,stream,akickoff}"
    return {
        "The versions are": ["1", "2027", SETUPS["crewai"]["runtime"].split()[1], SETUPS["vercel-ai"]["runtime"].split()[1]],
        "- **Still waiting**": ["%d" % (LIMIT / 60)],
        "- **Stop**": ["0.05"],  # cancelled() has the same number
        "- " + ONCE + " One run": ["5"] + sorted({str(len(some(p))) for p in (
            "pydantic-ai-R9-fix-sync-#", "google-adk-R9-fix-sync-#", "langchain-js-R9c-stall-calltimeout-stream-#")}),
        "- ² The client has": GOOGLES_LIMITS,
        "The runs are in [evidence": ["2027", "01", "01"],
        "The first is an answer": ["503"],
        "| Library | Headers only": ["503"],
        "- **No late answer ran a tool twice**": [str(len(LATE)), "2"],
        "- **After a timeout, a late": count("*-R6-*", of=lambda r: r["lines"]),
        "- **A retry after a timeout": count(*RETRIED, of=lines("answer-2")),
        "- **The Agents SDK can stop late": count("agents-sdk-tool-py-R8-afterturn-stream-#", of=lines("answer-1")),
        "`max_execution_time` is an option": asked("--max-time", "crewai-D7-{1,2,3}-*") + late("crewai-D7-{1,2,3}-*"),
        "- With `crew.kickoff()` the caller": told(stay) + asked("--max-time", stay) + after(("ERROR",), stay) + count(stay, of=told_late)
        + count("crewai-D7-2-kickoff-async-stay-#", of=told_late),
        "- If the program ended after the error": ran("crewai-D7-1-crew-exit-#") + gone("crewai-D7-1-crew-exit-#"),
        "- `agent.kickoff()`, `agent.kickoff_async()`": ran("crewai-D7-2-{agent,agent-async,akickoff}-stay-#"),
        "- If the caller starts a new crew": ["2"] + count("crewai-D7-3-again-stay-#", of=lines("answer-2", "answer-1"))
        + ["1"] + count("crewai-D7-3-again-{exit,akickoff-stay}-#", of=lines("answer-2")),
        "- In a full hang, `max": asked("--max-time", "crewai-D7-4-*") + told("crewai-D7-4-*") + gone("crewai-D7-4-*"),
        "- What helped": asked("--timeout", "crewai-D7-fix-late-maxtime20-timeout15-task0") + ["0", "0"]
        + told("crewai-D7-fix-late-maxtime20-timeout15-task0"),
        "This one needs no option": asked("--cancel-after", "crewai-R8-cancel-*") + late("crewai-R8-cancel-*")
        + count("crewai-R8-cancel-kickoff-async-#", of=lambda r: lines("answer-1")(r) and len(r["requests"]) == 2)
        + ran("crewai-R8-cancel-akickoff-#") + count("crewai-R8-close-stream-#", of=lambda r: r["marks"][1]["name"] == "CLOSE_FAILED"
                                                     and lines("answer-1")(r)),
        "After Ctrl+C in `crew.kickoff()`": ["%.1f" % (r["marks"][0]["t"] - r["interrupted_at_seconds"])
                                             for r in some("crewai-R5-sigint-long")]
        + [text_of(r["exited_after_interrupt_seconds"]) for r in some("crewai-R5-sigint-long")],
        "CrewAI sends telemetry by default": ["10"],  # SIGNAL_FLUSH_SECONDS, in the linked source
        "- `crew.kickoff()` was not back": stuck("crewai-R5-sigint-{telemetry,collector}-crew-#")[:1]
        + count("crewai-R5-sigint-telemetry-crew-#") + count("crewai-R5-sigint-collector-crew-#", of=collected),
        "- `akickoff()` told the caller": count("crewai-R5-sigint-collector-akickoff-#", of=lambda r: collected(r) and told_after(r) < 0.05)
        + span([told_after(r) for r in some("crewai-R5-sigint-telemetry-akickoff-#")]) + count("crewai-R5-sigint-telemetry-akickoff-#"),
        "- `max_execution_time` and the cancel of": count("crewai-D7-1-telemetry-crew-stay-#", of=told_late)
        + count("crewai-R8-telemetry-cancel-kickoff-async-#", of=lambda r: told_late(r, "CANCELLED")),
        "### CrewAI: 9 attempts": sent(scaled),
        "The client tries 3 times": ["3", "3"] + sent("crewai-R1") + ["45"] + asked("--timeout", scaled) + sent(scaled) + told(scaled)
        + ["10", "90"],
        "When the function call has arrived": tool("google-genai-R3b-*") + waiting("google-genai-R3b-*") + ["30000"]
        + told("google-genai-R9toolrun-events2-{sync,async,aiohttp-async}-stream"),
        "These runs call `generate_content_stream`": [version("google-genai", "google-genai"), "30000"] + told(CHAT)
        + count(CHAT, of=lambda r: lines("answer-1")(r) and r["lines"][0]["t"] - first(r) < 0.1),
        "With `stream(stream_mode": stuck("langchain-py-R5-sigint-stream-#")[:1]
        + count("langchain-py-R5-sigint-stream-#", of=lambda r: not r["marks"])
        + count("langchain-py-S2-*", of=lambda r: r["marks"][0]["name"] == "CANCELLED" and r["alive_at_the_end"])
        + count("langchain-py-S9-*", of=lambda r: r["ended_by"] == "the program" and not left(r)) + late("langchain-py-R8-sigint-stream-#")
        + count("langchain-py-R8-sigint-stream-#", of=lambda r: no_tool(r) and marked(r, "CANCELLED") > 19.9)
        + asked_fix("langchain-py-S8-sigint-stream-fix-1") + interrupted("langchain-py-S3-*")[:2] + count("langchain-py-S3-*")
        + interrupted("langchain-py-R5-sigint-invoke-#")[:2] + count("langchain-py-R5-sigint-invoke-#"),
        "LangGraph's `step_timeout=10`": asked("--step-timeout", short + "*") + told(short + "{ainvoke,astream}-#")
        + count(short + "{ainvoke,astream}-#", of=no_tool) + told(short + "{invoke,stream}-#") + count(short + "{invoke,stream}-#", of=no_tool)
        + ["%d" % r["settings"]["limit_seconds"] for r in some("langchain-py-S1-step-hang-invoke-1") if r["ended_by"] == "limit"] + ["1.4"],
        "The 120 s limit of `astream`": told_in_seconds("langchain-py-R2-astream")
        + ["%d" % r["settings"]["limit_seconds"] for r in some("langchain-py-R1b-astream-updates") if r["ended_by"] == "limit"],
        "### Node has its own limit": ["5"],
        "`fetch` in Node.js gives up": ["300"],
        "- In openai and LangChain JS": ["10"] + told("openai-node-R{1,2}-*") + sent("openai-node-R{1,2}-*") + ["30"],
        "- The `timeout` option of the client": ["30000"] + told("openai-node-R9stall-repeat400-stream", "langchain-js-R9b-stall-stream*")
        + asked("--cancel-after", "openai-node-R9stall-signal30-stream")
        + [text_of(marked(r, "CANCELLED")) for r in some("openai-node-R9stall-signal30-stream")],
        "- LangChain JS has a second `timeout`": ["30000", "30000"] + per_call(),
        "- openai for Node and the Agents SDK": sent("openai-node-R4-plain", "agents-sdk-tool-js-R4-ns")
        + told("openai-node-R4-{,repeat-}plain", "agents-sdk-tool-js-R4-ns") + ["30000"] + told("openai-node-R9headers-plain") + ["300"]
        + sent("anthropic-node-R4-{,repeat-}plain") + ["1.17.0"],
        "- LangChain JS has 6 retries": ["6"] + sent("langchain-js-R{1,2}-*") + [told("langchain-js-R{1,2}-*")[0].split(":")[0]],
        "With `timeout: { totalMs: 30000 }` and": ["30000"] + [text_of(marked(r, "STREAM_ENDED")) for r in some("vercel-ai-N-fix-hang-nocallbacks-1")]
        + ["0"] + count("vercel-ai-N-fix-hang-nocallbacks-#", of=silent) + ["503", "0"]
        + count("vercel-ai-N-503-nocallbacks-#", of=lambda r: r["exit_code"] == 0 and not silent(r)),
        "google-genai, @google/genai and Google ADK": sent("google-genai-R503-*", "google-genai-node-R503-*", "google-adk-X503-*")
        + sent("google-genai-R503retry-*") + ["503"] + told("google-genai-R503retry-*") + told("google-genai-node-R503retry-*"),
        "A [comment in the source] of @google/genai": GOOGLES_LIMITS + ["45"],
        "[`late-click toolrun`] starts": ["45"],
        "- For a stop, the program": ["%.0f" % s for s in {r["settings"]["interrupt_after_seconds"] for r in some("*-R8-sigint-*")}]
        + late("*-R8-*", "openai-chat-R6-*", "crewai-R8-*") + ["10"],
        "- In the rows": ["0"],
        "- Each of the": count("*-R0*", of=lambda r: lines("answer-1")(r) and r["exit_code"] == 0)[:1],
        "- 1873 of the": started_together(),
        "- CrewAI would fail after": ["30"] + waiting("crewai-R1"),
        "- `LLM(timeout=30)` would": asked("--timeout", "crewai-R9-timeout30") + told("crewai-R9-timeout30"),
        "- A timeout with aiohttp": count("google-genai-R7retry-aiohttp-*", of=lambda r: len(r["requests"]) == 3),
    }


def asked_fix(name):
    """timeout=30 in a sync stream of LangGraph: the program got the Ctrl+C when the request failed, and ended by itself."""
    (r,) = some(name)
    assert " --fix" in r["command"] and r["ended_by"] == "the program" and not left(r)
    return ["30", "%.1f" % marked(r, "CANCELLED")]


def started_together():
    """The first runs, until there was a pause of more than an hour, and the most that ran at one time."""
    starts = sorted(r["started_at"] for r in RUNS.values())
    pause = next(i for i, (a, b) in enumerate(zip(starts, starts[1:]), 1) if b - a > 3600)
    minutes = math.ceil((starts[pause - 1] - starts[0]) / 60)
    now = most = 0
    for _, step in sorted([(r["started_at"], 1) for r in RUNS.values()] + [(r["started_at"] + r["seconds"], -1) for r in RUNS.values()]):
        now += step
        most = max(most, now)
    return [str(pause), str(len(starts)), str(minutes), str(most), str(len(starts) - pause)]


def told_in_seconds(*patterns):
    return span([marked(r, "ERROR") for r in some(*patterns)], "{:.0f}".format)


def silent(r):
    """The SDK printed nothing: the lines are all from the program."""
    return r["exit_code"] == 0 and all(line.startswith(("LATE_CLICK_MARK", "textStream ended")) for line in r["last_lines"])


class FrameworksTest(unittest.TestCase):
    def setUp(self):
        self.blocks = blocks()

    def block(self, start):
        found = [b for b in self.blocks if b.startswith(start)]
        self.assertEqual(len(found), 1, start)
        return found[0]

    def cells(self, start):
        return [cell.strip() for cell in self.block(start).strip("|").split("|")]

    def test_the_tables(self):
        for start, expected in list(rows().items()) + list(faults().items()):
            with self.subTest(start):
                self.assertEqual([numbers(cell) for cell in self.cells(start)[1:]], expected)

    def test_what_a_cell_says_in_words(self):
        """Still waiting, or a time. And the one run that is behind most times."""
        for start, expected in rows().items():
            for cell, found in zip(self.cells(start)[1:3], expected):
                with self.subTest(start, cell=cell):
                    self.assertEqual("still waiting" in cell, found == ["45"])
                    self.assertEqual(ONCE in cell, bool(found))
                    self.assertEqual(GOOGLES in cell, found == ["45"] and bool(re.search(r"google|Google", start)))
            status = self.cells(start)[7]
            self.assertRegex(status, r"^(`(documented default|inherited from [\w-]+|known, open|known, closed as stale|not found in the tracker)`|the same$)", start)

    def test_the_versions(self):
        names = [b for b in self.blocks if re.match(r"\| (\*\*|the same)", b)]
        self.assertEqual(len(names), len(rows()))
        for name in names:
            packages = next((p for start, p in VERSIONS.items() if name.startswith(start)), [])
            expected = [SETUPS[t]["with aiohttp"]["packages"][p] if p == "aiohttp" else version(t, p) for t, p in packages]
            self.assertEqual(numbers(name.strip("|").split("|")[0]), expected, name[:60])
        for target, setup in SETUPS.items():
            for part in [setup] + [setup[key] for key in setup if key == "with aiohttp"]:
                text = read(os.path.join(run.ROOT, part["lock"]))
                for package, number in part["packages"].items():
                    with self.subTest(target, package=package):
                        if part["lock"].endswith(".json"):
                            self.assertEqual(json.loads(text)["packages"]["node_modules/" + package]["version"], number)
                        else:
                            self.assertRegex(text, r"(?mi)^%s==%s$" % (re.escape(package), re.escape(number)))
            runs = [r for name, r in RUNS.items() if name.startswith(target + "-R0")]
            for r in runs:  # some programs have the versions in their results too
                for package in set(r["packages"]) & set(setup["packages"]):
                    self.assertEqual(r["packages"][package], setup["packages"][package], target)

    def test_the_text(self):
        for start, expected in prose().items():
            with self.subTest(start):
                self.assertEqual(numbers(self.block(start)), expected)

    def test_no_number_is_left_out(self):
        known = tuple(rows()) + tuple(faults()) + tuple(prose())
        for block in self.blocks:
            if numbers(block) and not block.startswith("| ---"):
                with self.subTest(block[:80]):
                    self.assertTrue(block.startswith(known), "no test knows the numbers of this block")

    def test_the_readme(self):
        libraries = {version(target, package) + package for packages in VERSIONS.values() for target, package in packages[:1]
                     if package != "langchain-anthropic"}
        waited = {target for target in SETUPS for name, r in RUNS.items()
                  if re.match(target + "-R[12](-|$)", name) and r["ended_by"] == "limit" and r["settings"]["limit_seconds"] == LIMIT}
        self.assertIn("With default settings and a model server that never answers, %d of [%d clients and frameworks](docs/frameworks.md) "
                      "were still waiting after %d minutes in at least one call style." % (
            len(waited), len(libraries), LIMIT / 60), flat("README.md"))

    def test_claims_without_a_number(self):
        for name, r in RUNS.items():
            self.assertTrue(len(r["lines"]) < 2 or name.startswith("crewai-D7-3-again-stay-"), name)
            twice = [text for text, n in collections.Counter(line["text"] for line in r["lines"]).items() if n > 1]
            self.assertEqual(twice, [], name)  # no answer was carried out twice
        ran_early = {name for name, r in RUNS.items() if re.search(r"-R3[bc]?(-|$)", name) and r["lines"]}
        self.assertEqual(ran_early, {"google-genai-R3b-%s-stream" % kind for kind in ("sync", "async", "aiohttp-async")})
        for name, r in RUNS.items():  # the client closed the request before the answer came, except in two kinds of runs
            if "-R6-" in name:
                closed = all(request["gave_up_after"] is not None for request in r["requests"])
                self.assertEqual(closed, not re.match(r"langchain-py-R6-step-(invoke|stream)-", name), name)
        for r in some("anthropic-node-R9stall-stream", "openai-node-R9stall-stream"):
            self.assertEqual((r["ended_by"], r["marks"]), ("limit", []))  # timeout alone does not end a started stream
        (r,) = some("crewai-D7-extra-stream-stay")
        self.assertTrue(told_late(r))
        for start in faults():
            for cell in self.cells(start)[1:3]:
                self.assertEqual(GOOGLES in cell, "45 min" in cell and bool(re.search(r"google|Google", start)), start)
        (r,) = some("crewai-R3c-scaled-stream")  # CrewAI did not run a call that was complete before the stream ended
        self.assertEqual((r["lines"], r["settings"]["fault"]["events"], r["marks"][0]["name"]), ([], 7, "ERROR"))
        for name, r in RUNS.items():  # what is not a default, and the runs that the page names as having the default
            extra = {"crewai": ["CREWAI_DISABLE_TELEMETRY", "CREWAI_TRACING_ENABLED"], "agents": ["OPENAI_AGENTS_DISABLE_TRACING"]}
            default = re.search(r"-(telemetry|collector)\b", name)
            self.assertEqual(r["settings"]["extra_env"], [] if default else extra.get(name.split("-")[0], []), name)
        for name in ("google-genai-R3b-sync-stream", "google-genai-R0-sync-stream"):
            warning = RUNS[name]["last_lines"][0]
            self.assertIn("generate_content_stream is not recommended", warning)
            self.assertIn("Chat.send_message_stream", warning)
        for r in some("openai-node-R4-{,repeat-}plain", "agents-sdk-tool-js-R4-ns"):
            self.assertRegex(r["last_lines"][0], r"TypeError terminated")
        for r in some("vercel-ai-N-fix-hang-awaittext") + some("vercel-ai-R3{b,c}", "vercel-ai-R3{b,c}-anthropic"):
            self.assertEqual(r["exit_code"], 1)
        (r,) = some("langchain-py-S1-step-hang-stream-1")
        self.assertEqual((r["ended_by"], r["settings"]["limit_seconds"]), ("limit", 90))
        page = flat(PAGE)
        self.assertEqual(page.count("`not found in the tracker`"), page.count("`not found in the tracker`" + SEARCHED) + 1)


if __name__ == "__main__":
    unittest.main()
