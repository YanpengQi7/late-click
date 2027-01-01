// Quickstart: https://platform.claude.com/docs/en/cli-sdks-libraries/sdks/typescript#tool-helpers
// The Anthropic client with its own tool runner and one tool.
//
// Every setting of the client is its default. Options: --stream asks for a stream, --fix sets timeout=30 s and maxRetries=0,
// --timeout S and --retries N set one of the two, --idle S sets streamIdleTimeout, --cancel-after S aborts with an AbortSignal, --linger S stays alive after an
// error or a cancel. See docs/toolrun.md.
import fs from "node:fs";
import Anthropic from "@anthropic-ai/sdk";
import { betaZodTool } from "@anthropic-ai/sdk/helpers/beta/zod";
import { z } from "zod";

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
  if (option("--idle") !== undefined) out.streamIdleTimeout = option("--idle") * 1000;
  return out;
}

const tool = betaZodTool({
  name: "append_line",
  description: "Append one line of text to the file.",
  inputSchema: z.object({ text: z.string() }),
  run: ({ text }) => appendLine(text),
});

async function main(signal) {
  const client = new Anthropic(settings());
  const request = { model: "claude-haiku-5-5", max_tokens: 1000, tools: [tool],
    messages: [{ role: "user", content: "Append one line to the file." }] };
  let message;
  if (STREAM) {
    for await (const stream of client.beta.messages.toolRunner({ ...request, stream: true }, { signal })) {
      message = await stream.finalMessage();
    }
  } else {
    message = await client.beta.messages.toolRunner(request, { signal });
  }
  console.log("answer:", message.content.filter((b) => b.type === "text").map((b) => b.text).join(""));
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
