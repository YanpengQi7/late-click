// OpenAI Agents SDK for JavaScript with one function tool: run, or run with stream: true (--stream).
// Quickstart: https://github.com/openai/openai-agents-js/blob/@openai/agents@0.25.0/docs/src/content/docs/guides/quickstart.mdx
// timeoutMs: https://github.com/openai/openai-agents-js/blob/@openai/agents@0.25.0/docs/src/content/docs/guides/models.mdx
// signal: https://github.com/openai/openai-agents-js/blob/@openai/agents@0.25.0/docs/src/content/docs/guides/streaming.mdx
//
// Every setting of the SDK is its default. Options of this program:
//   --stream            run(..., { stream: true }) and await stream.completed, as in the streaming guide
//   --fix               modelSettings: { timeoutMs: 30000 }
//   --timeout N         modelSettings: { timeoutMs: N * 1000 }
//   --client-timeout N  setDefaultOpenAIClient(new OpenAI({ timeout: N * 1000 })); the retries of the client stay
//   --cancel-after N    abort the signal of run() after N seconds
import { appendFileSync } from 'node:fs';
import { Agent, run, tool, setDefaultOpenAIClient } from '@openai/agents';
import OpenAI from 'openai';
import { z } from 'zod';

const has = name => process.argv.includes(name);
const value = name => has(name) ? Number(process.argv[process.argv.indexOf(name) + 1]) : undefined;
const mark = name => console.log('LATE_CLICK_MARK ' + name);

const appendLine = tool({
  name: 'append_line',
  description: 'Append one line of text to the file.',
  parameters: z.object({ text: z.string() }),
  execute: async ({ text }) => {
    appendFileSync(process.env.LATE_CLICK_FILE, text + '\n');
    return 'ok';
  },
});

if (value('--client-timeout') !== undefined) {
  setDefaultOpenAIClient(new OpenAI({ timeout: value('--client-timeout') * 1000 }));
}
const timeout = value('--timeout') ?? (has('--fix') ? 30 : undefined);
const agent = new Agent({
  name: 'Assistant',
  instructions: 'You are a helpful assistant.',
  tools: [appendLine],
  ...(timeout === undefined ? {} : { modelSettings: { timeoutMs: timeout * 1000 } }),
});

const controller = new AbortController();
const options = {};
const cancelAfter = value('--cancel-after');
if (cancelAfter !== undefined) {
  options.signal = controller.signal;
  setTimeout(() => { mark('CANCELLED'); controller.abort(); }, cancelAfter * 1000).unref();
}

try {
  if (has('--stream')) {
    const stream = await run(agent, 'Append one line to the file.', { ...options, stream: true });
    await stream.completed;
    console.log('completed, cancelled:', stream.cancelled, 'final output:', stream.finalOutput);
    mark('RETURNED');
  } else {
    const result = await run(agent, 'Append one line to the file.', options);
    console.log('answer:', result.finalOutput);
  }
} catch (error) {
  console.log('threw:', error?.name, error?.constructor?.name, String(error?.message).slice(0, 200));
  mark(controller.signal.aborted ? 'RETURNED' : 'ERROR');
  process.exitCode = 1;
}
