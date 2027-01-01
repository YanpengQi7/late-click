// Quickstart: https://github.com/openai/openai-node/blob/v7.83.0/README.md
// The OpenAI client with the Responses API and one tool. The loop is written by hand.
//
// Every setting of the client is its default. Options: --stream asks for a stream, --fix sets timeout=30 s and maxRetries=0,
// --timeout S and --retries N set one of the two, --cancel-after S aborts with an AbortSignal, --linger S stays alive after an
// error or a cancel. See docs/toolrun.md.
import fs from "node:fs";
import OpenAI from "openai";

const option = (name) => process.argv.includes(name) ? Number(process.argv[process.argv.indexOf(name) + 1]) : undefined;
const STREAM = process.argv.includes("--stream");
const CANCEL_AFTER = option("--cancel-after"), LINGER = option("--linger") ?? 0;
const mark = (name) => console.log("LATE_CLICK_MARK", name);

function appendLine(text) {
  fs.appendFileSync(process.env.LATE_CLICK_FILE, text + "\n");
  return "ok";
}

function settings() {
  const out = {};
  if (process.argv.includes("--fix")) Object.assign(out, { timeout: 30_000, maxRetries: 0 });
  if (option("--timeout") !== undefined) out.timeout = option("--timeout") * 1000;
  if (option("--retries") !== undefined) out.maxRetries = option("--retries");
  return out;
}

const TOOL = { type: "function", name: "append_line", description: "Append one line of text to the file.", strict: true,
  parameters: { type: "object", properties: { text: { type: "string" } }, required: ["text"], additionalProperties: false } };

async function main(signal) {
  const client = new OpenAI(settings());
  const input = [{ role: "user", content: "Append one line to the file." }];
  for (;;) {
    const request = { model: "gpt-4.1", input, tools: [TOOL] };
    const response = STREAM ? await client.responses.stream(request, { signal }).finalResponse()
      : await client.responses.create(request, { signal });
    const calls = response.output.filter((item) => item.type === "function_call");
    if (!calls.length) return console.log("answer:", response.output_text);
    for (const call of calls) {
      input.push({ type: "function_call", call_id: call.call_id, name: call.name, arguments: call.arguments });
      input.push({ type: "function_call_output", call_id: call.call_id, output: appendLine(JSON.parse(call.arguments).text) });
    }
  }
}

const controller = new AbortController();
const signal = CANCEL_AFTER === undefined ? undefined : controller.signal;
const timer = CANCEL_AFTER === undefined ? undefined : setTimeout(() => { mark("CANCEL_CALLED"); controller.abort(); }, CANCEL_AFTER * 1000);

try {
  await main(signal);
  if (controller.signal.aborted) console.log("note: the call returned normally after the abort");
} catch (e) {
  console.log("error:", e.constructor.name, e.message, e.cause?.code ?? e.cause?.cause?.code ?? "");
  mark(controller.signal.aborted ? "CANCELLED" : "ERROR");
  process.exitCode = 1;
}
clearTimeout(timer);
if (process.exitCode || controller.signal.aborted) await new Promise((done) => setTimeout(done, LINGER * 1000));
