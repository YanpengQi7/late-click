"""Turns one click on the fake screen into the answer each agent expects from a chat completions endpoint.

  plain     tool call click(x, y) in screen pixels; what our own small agent reads
  freefall  text, one command per line: "click 180 200". Streaming only: the agent refuses a reply that is not a stream
  deskdive  tool call click(target.point), x and y from 0 to 1

Freefall and DeskDive can also be told to hold a key down: pass {"hold": "shift"} instead of a click. DeskDive holds only
ordinary keys, like "a", and for 10 seconds at most, so it is asked for 10.

After an action without a visible effect DeskDive refuses input until the model has asked for a new picture. That is
{"look": True}, and wants_look() says when.

The styles in RESPONSES_STYLES are answers of the OpenAI Responses API (POST /v1/responses), not chat completions:

  agents-sdk  an item `computer_call` with actions [{"type": "click", "button": "left", x, y}], in pixels of the picture.
              {"done": True} instead of a click is a message with text, which ends the agent's run

The page of each agent in docs/ says where in its code this was read. All of these were used in runs with the real agents.
"""
import hashlib
import json
import time

STYLES = ("plain", "freefall", "deskdive")
RESPONSES_STYLES = ("agents-sdk",)
HOLD_MS = 10000
WORDS = "Save is here, I click it.".split()
DONE = "Done, I clicked it."


def message(style, click, width, height, call_id="call_1"):
    """The whole answer as one assistant message. An agent may want a new call_id for every answer."""
    check(style, click, width, height)
    if style in RESPONSES_STYLES:
        raise ValueError("the %s style is not a chat completion, use response()" % style)
    if style == "freefall":
        line = "hold " + click["hold"] if "hold" in click else "click %d %d" % (click["x"], click["y"])
        return {"role": "assistant", "content": line + "\n"}
    name, arguments = tool_call(style, click, width, height)
    return {"role": "assistant", "content": None, "tool_calls": [
        {"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}]}


def chunks(style, click, width, height, call_id="call_1"):
    """The same answer as a list of streaming choices. The first half alone is never a click, so a stall gives none."""
    if style in RESPONSES_STYLES:
        return response_events(response(style, click, width, height, call_id))
    whole = message(style, click, width, height, call_id)
    out = [{"delta": {"role": "assistant", "content": ""}}]
    if style == "freefall":
        # The agent runs a line when its newline arrives, so the newline is the last piece.
        out += [{"delta": {"content": piece}} for piece in pieces(whole["content"][:-1], 4) + ["\n"]]
    elif style == "plain":
        out += [{"delta": {"content": word + " "}} for word in WORDS]
        out += [{"delta": {"tool_calls": [dict(whole["tool_calls"][0], index=0)]}}]
    else:
        call = whole["tool_calls"][0]
        function = {"name": call["function"]["name"], "arguments": ""}
        out += [{"delta": {"tool_calls": [dict(call, index=0, function=function)]}}]
        out += [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": piece}}]}}
                for piece in pieces(call["function"]["arguments"], 6)]
    return out + [{"delta": {}, "finish_reason": finish_reason(style)}]


def response(style, click, width, height, call_id="call_1"):
    """The whole answer as the body of a Responses API reply, with the fields that openai-python 3.77.0 requires."""
    check(style, click, width, height)
    if "done" in click:
        item = {"id": "msg_" + call_id, "type": "message", "role": "assistant", "status": "completed",
                "content": [{"type": "output_text", "text": DONE, "annotations": [], "logprobs": []}]}
    else:
        item = {"id": "cu_" + call_id, "type": "computer_call", "call_id": call_id, "status": "completed",
                "pending_safety_checks": [],
                "actions": [{"type": "click", "button": "left", "x": click["x"], "y": click["y"]}]}
    return response_with(item, call_id)


def response_with(item, call_id, model="late-click"):
    """The body of a Responses API reply around one output item."""
    return {"id": "resp_" + call_id, "object": "response", "created_at": int(time.time()), "status": "completed",
            "model": model, "output": [item], "parallel_tool_calls": False, "tool_choice": "auto", "tools": [],
            "error": None, "incomplete_details": None, "instructions": None, "metadata": {},
            "usage": {"input_tokens": 1, "input_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 0},
                      "output_tokens": 1, "output_tokens_details": {"reasoning_tokens": 0}, "total_tokens": 2}}


def response_events(whole):
    """The same reply as the events of a stream. A click is in the last two, so half of them give none. The arguments of a
    function call come in pieces, as from the real API."""
    item, open_ = whole["output"][0], dict(whole, status="in_progress", output=[], usage=None)
    events = [{"type": "response.created", "response": open_}, {"type": "response.in_progress", "response": open_}]
    if item["type"] == "message":
        part, at = item["content"][0], {"item_id": item["id"], "output_index": 0, "content_index": 0}
        events += [{"type": "response.output_item.added", "output_index": 0,
                    "item": dict(item, status="in_progress", content=[])},
                   dict(at, type="response.content_part.added", part=dict(part, text=""))]
        events += [dict(at, type="response.output_text.delta", delta=piece, logprobs=[]) for piece in pieces(part["text"], 4)]
        events += [dict(at, type="response.output_text.done", text=part["text"], logprobs=[]),
                   dict(at, type="response.content_part.done", part=part)]
    elif item["type"] == "function_call":
        at = {"item_id": item["id"], "output_index": 0}
        events += [{"type": "response.output_item.added", "output_index": 0,
                    "item": dict(item, status="in_progress", arguments="")}]
        events += [dict(at, type="response.function_call_arguments.delta", delta=piece) for piece in pieces(item["arguments"], 4)]
        events += [dict(at, type="response.function_call_arguments.done", arguments=item["arguments"])]
    else:
        events += [{"type": "response.output_item.added", "output_index": 0,
                    "item": dict(item, status="in_progress", actions=[])}]
    events += [{"type": "response.output_item.done", "output_index": 0, "item": item},
               {"type": "response.completed", "response": whole}]
    return [dict(event, sequence_number=i) for i, event in enumerate(events)]


def clicks_done(body):
    """How many actions the agent has carried out, by the pictures it sent back in this request."""
    given = body.get("input")
    return sum(i.get("type") == "computer_call_output" for i in given if isinstance(i, dict)) if isinstance(given, list) else 0


def picture_key(body):
    """Tells one picture from another: the last one in the request, and how many there are. None without a picture."""
    count = clicks_done(body)
    if not count:
        return None
    last = [i for i in body["input"] if isinstance(i, dict) and i.get("type") == "computer_call_output"][-1]
    return count, hashlib.sha256(json.dumps(last.get("output"), sort_keys=True).encode()).hexdigest()


def wants_look(style, body):
    """True if the last thing the agent was told to do is an action, so a real model would look at the screen first."""
    if style != "deskdive":
        return False
    calls = [c["function"]["name"] for m in body.get("messages") or [] for c in m.get("tool_calls") or []]
    return bool(calls) and calls[-1] != "inspect"


def finish_reason(style):
    return "stop" if style == "freefall" else "tool_calls"


def tool_call(style, click, width, height):
    if "look" in click:
        return "inspect", {}
    if "hold" in click:
        return "hold", {"inputs": {"keys": {"keys": [click["hold"]]}}, "duration_ms": HOLD_MS}
    x, y = click["x"], click["y"]
    if style == "deskdive":  # 0 is the first pixel and 1 is the last one
        return "click", {"target": {"point": {"x": x / (width - 1), "y": y / (height - 1)}}}
    return "click", click


def check(style, click, width, height):
    if style not in STYLES + RESPONSES_STYLES:
        raise ValueError("style must be one of " + ", ".join(STYLES + RESPONSES_STYLES))
    if "done" in click and style in RESPONSES_STYLES:
        return
    if "hold" in click or "look" in click:
        if style != "deskdive" and (style != "freefall" or "look" in click):
            raise ValueError("the %s style cannot do that" % style)
        return
    if not (0 <= click["x"] < width and 0 <= click["y"] < height):
        raise ValueError("the click is outside the screen")


def pieces(text, count):
    size = -(-len(text) // count)
    return [text[i:i + size] for i in range(0, len(text), size)]
