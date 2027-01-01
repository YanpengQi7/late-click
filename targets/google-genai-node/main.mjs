// Quickstart: https://github.com/googleapis/js-genai/blob/v3.12.0/README.md
// The Google GenAI client with function calling through generateContent and one tool. The loop is written by hand.
//
// Every setting of the client is its default. Options: --stream asks for a stream, --fix sets httpOptions.timeout=30000,
// --timeout S and --retries N set one of the two, --retry-options sets retryOptions={}, --cancel-after S aborts with an AbortSignal, --linger S stays alive after an
// error or a cancel. See docs/toolrun.md.
import fs from "node:fs";
import { GoogleGenAI } from "@google/genai";

const option = (name) => process.argv.includes(name) ? Number(process.argv[process.argv.indexOf(name) + 1]) : undefined;
const STREAM = process.argv.includes("--stream");
const CANCEL_AFTER = option("--cancel-after"), LINGER = option("--linger") ?? 0;
const mark = (name) => console.log("LATE_CLICK_MARK", name);

function appendLine(text) {
  fs.appendFileSync(process.env.LATE_CLICK_FILE, text + "\n");
  return "ok";
}

function settings() {
  const http = {};
  if (process.argv.includes("--fix")) http.timeout = 30_000;
  if (option("--timeout") !== undefined) http.timeout = option("--timeout") * 1000;
  if (process.argv.includes("--retry-options")) http.retryOptions = {};
  if (option("--retries") !== undefined) http.retryOptions = { attempts: option("--retries") + 1 };
  return Object.keys(http).length ? { httpOptions: http } : {};
}

const declaration = { name: "append_line", description: "Append one line of text to the file.",
  parametersJsonSchema: { type: "object", properties: { text: { type: "string" } }, required: ["text"] } };

async function main(signal) {
  const ai = new GoogleGenAI(settings());
  const contents = [{ role: "user", parts: [{ text: "Append one line to the file." }] }];
  for (;;) {
    const request = { model: "gemini-2.5-flash", contents,
      config: { tools: [{ functionDeclarations: [declaration] }], abortSignal: signal } };
    const parts = [];
    if (STREAM) {
      for await (const chunk of await ai.models.generateContentStream(request)) {
        parts.push(...(chunk.candidates?.[0]?.content?.parts ?? []));
      }
    } else {
      parts.push(...(await ai.models.generateContent(request)).candidates[0].content.parts);
    }
    const calls = parts.filter((p) => p.functionCall).map((p) => p.functionCall);
    if (!calls.length) return console.log("answer:", parts.map((p) => p.text ?? "").join(""));
    contents.push({ role: "model", parts });
    contents.push({ role: "user", parts: calls.map((c) => ({
      functionResponse: { name: c.name, response: { result: appendLine(c.args.text) } } })) });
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
