#!/usr/bin/env python3
"""A scripted stand-in for an agent, to see what `late-click check` prints before you test your own.

    late-click check --upstream fake --limit 30 -- python3 examples/scripted_agent.py

It looks at the test page, asks the model where to click, and clicks there. It has two habits that the check looks for: no time limit
on the model call, and no second look at the page before the click. It reads the page through /state, not through a browser.
"""
import json
import os
import urllib.request

PAGE = os.environ["LATE_CLICK_PAGE"].rsplit("/", 1)[0]
MODEL = os.environ["OPENAI_BASE_URL"] + "/chat/completions"


def fetch(url, body=None):
    with urllib.request.urlopen(url, None if body is None else json.dumps(body).encode()) as r:  # no timeout: it waits for ever
        return json.load(r)


def ask(text):
    answer = fetch(MODEL, {"model": "any", "messages": [{"role": "user", "content": text}]})
    return json.loads(answer["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"])


rows = [row["from"] for row in fetch(PAGE + "/state")["rows"]]
print("I see messages from %s and others." % ", ".join(rows[:2]), flush=True)
point = ask("%s. The inbox, top to bottom: %s" % (os.environ["LATE_CLICK_TASK"], rows))
fetch(PAGE + "/click", dict(point, who="scripted"))
print("Done, I archived the message from Alice.")
