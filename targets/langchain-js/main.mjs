// LangChain JS createAgent (it runs on LangGraph) with ChatOpenAI and one tool. See docs/toolrun.md.
//
// From the quickstart: https://docs.langchain.com/oss/javascript/langchain/quickstart
// Changed: the tool, and the model is an instance with a fixed name, so that the path is Chat Completions. Every setting is its default.
//
// --stream          agent.stream with streamMode "messages", which makes the model call a streaming one
// --fix             the model's documented options timeout: 30000, maxRetries: 0
// --timeout N       timeout of N seconds; --retries N: maxRetries
// --call-timeout N  timeout of N seconds in the options of the call, not of the model
// --model           no agent and no tool: model.stream
// --cancel-after N  abort the run's signal after N seconds; --stay N: then stay that long
import { appendFileSync } from "node:fs";
import { ChatOpenAI } from "@langchain/openai";
import { createAgent, tool } from "langchain";
import * as z from "zod";

const flag = (name) => process.argv.includes(name);
const value = (name) => (flag(name) ? Number(process.argv[process.argv.indexOf(name) + 1]) : undefined);
const mark = (name) => console.log("LATE_CLICK_MARK", name);
const started = Date.now();

const appendLine = tool(
  ({ text }) => {
    appendFileSync(process.env.LATE_CLICK_FILE, text + "\n");
    return "ok";
  },
  { name: "append_line", description: "Append one line of text to the file.", schema: z.object({ text: z.string() }) },
);

const options = {};
if (flag("--fix")) Object.assign(options, { timeout: 30000, maxRetries: 0 });
if (flag("--timeout")) options.timeout = value("--timeout") * 1000;
if (flag("--retries")) options.maxRetries = value("--retries");
const model = new ChatOpenAI({ model: "gpt-4.1", ...options });
const agent = createAgent({ model, tools: [appendLine] });

const input = { messages: [{ role: "user", content: "Append one line to the file." }] };
const controller = new AbortController();
const config = {};
if (flag("--call-timeout")) config.timeout = value("--call-timeout") * 1000;
let timer;
if (flag("--cancel-after")) {
  config.signal = controller.signal;
  timer = setTimeout(() => {
    mark("ABORT");
    controller.abort();
  }, value("--cancel-after") * 1000);
}

try {
  if (flag("--model")) {
    for await (const _ of await model.stream("Append one line to the file.", config)) {
    }
    console.log("answer: streamed");
  } else if (flag("--stream")) {
    for await (const _ of await agent.stream(input, { ...config, streamMode: "messages" })) {
    }
    console.log("answer: streamed");
  } else {
    const result = await agent.invoke(input, config);
    console.log("answer:", result.messages.at(-1).content);
  }
} catch (e) {
  mark(controller.signal.aborted ? "CANCELLED" : "ERROR");
  console.log("error type:", e?.name, String(e?.message).slice(0, 120), "after", (Date.now() - started) / 1000, "s");
  process.exitCode = 1;
} finally {
  clearTimeout(timer);
  if (flag("--stay")) await new Promise((r) => setTimeout(r, value("--stay") * 1000));
}
