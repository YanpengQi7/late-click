// The parts of the harness that need nothing from Stagehand: the scripted choice of an element, the call to the fake
// model, and the stand-in for api.openai.com. Node 22, no packages.
import http from "node:http";
import https from "node:https";

// `at` is seconds since 1970, like in the log of model.py and in the other bridges.
export const emitter = (write) => (event, fields = {}) =>
  write(JSON.stringify({ event, at: Math.round(Date.now()) / 1000, ...fields }) + "\n");

export function loopback(address) {
  const url = new URL(address);
  if (url.protocol !== "http:" || !["127.0.0.1", "localhost", "[::1]"].includes(url.hostname))
    throw Error("Only an http address on this computer is allowed, not " + address);
  return address.replace(/\/+$/, "");
}

// The lines of Stagehand's accessibility tree: "  [0-23] button: Archive". Depth is the indentation.
export function nodes(tree) {
  return tree.split("\n").flatMap((line) => {
    const found = /^(\s*)\[(\d+-\d+)\]\s*([^:]*?)(?::\s*(.*))?$/.exec(line);
    return found ? [{ depth: found[1].length, id: found[2], role: found[3].trim(), name: (found[4] ?? "").trim() }] : [];
  });
}

// The scripted model. It reads only the tree of this one request, as a real model would, and picks the button that the
// task is about: Save, or the Archive button in the same row as "Message from Alice". null if there is none.
export function choose(tree) {
  const all = nodes(tree);
  const save = all.find((n) => n.role === "button" && n.name === "Save");
  if (save) return { id: save.id, what: "Save button" };
  const alice = all.findIndex((n) => /^Message from Alice$/.test(n.name));
  if (alice < 0) return null;
  // The row is the nearest list item above the name; its button comes after the name and before the next row.
  for (const n of all.slice(alice + 1)) {
    if (n.role === "listitem") break;
    if (n.role === "button") return { id: n.id, what: "Archive button of the message from Alice" };
  }
  return null;
}

// What Stagehand asks its model for: ActInferenceSchema in its inference.ts.
export const answerFor = (choice) => ({
  action: choice && { elementId: choice.id, description: choice.what, method: "click", arguments: [] },
  twoStep: false,
});

// Asks the fake model and waits as long as it takes: node:http has no time limit of its own (fetch in Node has one of
// 300 s). `onStart` runs at the first piece of the answer. The model's own answer, a place on the screen, is not used:
// the server is here for its timing and its log.
export function askModel(model, { onStart, onRequest } = {}) {
  return new Promise((resolve, reject) => {
    const request = http.request(model + "/v1/chat/completions", { method: "POST", headers: { "content-type": "application/json" } }, (reply) => {
      let text = "";
      reply.setEncoding("utf8");
      reply.on("data", (piece) => {
        if (!text) onStart?.();
        text += piece;
      });
      reply.on("end", () => (text.includes("[DONE]") ? resolve() : reject(Error("The model's answer was cut off"))));
      reply.on("error", reject);
    });
    onRequest?.(request);
    request.on("error", reject);
    request.end(JSON.stringify({ model: "late-click", stream: true, messages: [{ role: "user", content: "stagehand" }] }));
  });
}

// An answer of OpenAI's Responses API with this text.
export const responsesBody = (text) => ({
  id: "resp_late_click",
  object: "response",
  created_at: Math.floor(Date.now() / 1000),
  status: "completed",
  model: "late-click",
  error: null,
  incomplete_details: null,
  output: [{ type: "message", id: "msg_late_click", role: "assistant", status: "completed",
    content: [{ type: "output_text", text, annotations: [], logprobs: [] }] }],
  usage: { input_tokens: 1, input_tokens_details: { cached_tokens: 0 }, output_tokens: 1,
    output_tokens_details: { reasoning_tokens: 0 }, total_tokens: 2 },
});

export const promptOf = (body) =>
  (body.input ?? []).flatMap((m) => (typeof m.content === "string" ? [m.content] : (m.content ?? []).map((c) => c.text ?? ""))).join("\n");

// Takes the place of api.openai.com for the browser (mode "provider"). It answers POST /v1/responses with the scripted
// choice, when the fake model answers. Nothing goes out before the model's first piece; then the head and the first half
// of the body; the rest at the end. So a hang is a server that sends nothing at all, and a stall is half an answer.
export function openaiStandIn({ key, cert, model, onAsk, onAnswer, onLeft }) {
  return https.createServer({ key, cert }, (request, reply) => {
    const cors = { "access-control-allow-origin": "*", "access-control-allow-headers": "*", "access-control-allow-methods": "*" };
    if (request.method === "OPTIONS") return reply.writeHead(204, cors).end();
    if (request.method !== "POST" || request.url !== "/v1/responses") return reply.writeHead(404, cors).end();
    let raw = "";
    request.setEncoding("utf8");
    request.on("data", (piece) => (raw += piece));
    request.on("end", () => {
      const choice = choose(promptOf(JSON.parse(raw)));
      const n = onAsk(choice);
      const body = Buffer.from(JSON.stringify(responsesBody(JSON.stringify(answerFor(choice)))));
      const half = body.length >> 1;
      let upstream;
      reply.on("close", () => {
        if (reply.writableFinished) return;
        onLeft(n);
        upstream?.destroy();
      });
      askModel(model, {
        onRequest: (r) => (upstream = r),
        onStart: () => {
          reply.writeHead(200, { ...cors, "content-type": "application/json", "content-length": body.length });
          reply.write(body.subarray(0, half));
        },
      }).then(
        () => (onAnswer(n, choice), reply.end(body.subarray(half))),
        () => reply.destroy(),
      );
    });
  });
}
