// The AI SDK with one tool: generateText, or streamText with --stream. The loop and the tool call are the SDK's.
// Quickstart: https://github.com/vercel/ai/blob/ai@7.1.23/content/docs/02-getting-started/06-nodejs.mdx
// Timeouts, retries and abortSignal: https://github.com/vercel/ai/blob/ai@7.1.23/content/docs/03-ai-sdk-core/25-settings.mdx
//
// Every setting of the SDK is its default. Options of this program:
//   --stream            streamText instead of generateText
//   --anthropic         the Anthropic provider instead of the OpenAI one
//   --fix               the documented options timeout: { totalMs: 30000 } and maxRetries: 0
//   --timeout N         timeout: { totalMs: N * 1000 }       --retries N     maxRetries: N
//   --cancel-after N    abort the abortSignal after N seconds
//   --no-callbacks      with --stream: no onError and no onAbort, as in the quickstart
//   --await-text        with --stream: also await result.text after the loop
import { appendFileSync } from 'node:fs';
import { generateText, streamText, tool, isStepCount } from 'ai';
import { openai } from '@ai-sdk/openai';
import { createAnthropic } from '@ai-sdk/anthropic';
import { z } from 'zod';

const has = name => process.argv.includes(name);
const value = name => has(name) ? Number(process.argv[process.argv.indexOf(name) + 1]) : undefined;
const mark = name => console.log('LATE_CLICK_MARK ' + name);

// For the bench only: this provider wants /v1 in ANTHROPIC_BASE_URL, and toolrun sets the address without it.
const model = has('--anthropic')
  ? createAnthropic({ baseURL: process.env.ANTHROPIC_BASE_URL + '/v1' })('claude-sonnet-5-5')
  : openai('gpt-6-astra');

const options = {
  model,
  prompt: 'Append one line to the file.',
  tools: {
    append_line: tool({
      description: 'Append one line of text to the file.',
      inputSchema: z.object({ text: z.string() }),
      execute: async ({ text }) => {
        appendFileSync(process.env.LATE_CLICK_FILE, text + '\n');
        return 'ok';
      },
    }),
  },
  stopWhen: isStepCount(5), // as in the quickstart; without it there is no second request
};
const timeout = value('--timeout') ?? (has('--fix') ? 30 : undefined);
if (timeout !== undefined) options.timeout = { totalMs: timeout * 1000 };
const retries = value('--retries') ?? (has('--fix') ? 0 : undefined);
if (retries !== undefined) options.maxRetries = retries;

const controller = new AbortController();
const cancelAfter = value('--cancel-after');
if (cancelAfter !== undefined) {
  options.abortSignal = controller.signal;
  setTimeout(() => { mark('CANCELLED'); controller.abort(); }, cancelAfter * 1000).unref();
}

const show = (where, error) => console.log(where, error?.name, String(error?.message).slice(0, 200));

try {
  if (has('--stream')) {
    const result = streamText(has('--no-callbacks') ? options : {
      ...options,
      // streamText does not throw into the loop below; these two callbacks are how the caller hears of it
      onError: ({ error }) => { show('onError:', error); mark('ERROR'); },
      onAbort: () => { console.log('onAbort'); mark('ABORTED'); },
    });
    for await (const delta of result.textStream) process.stdout.write(delta);
    console.log('\ntextStream ended without throwing');
    mark('STREAM_ENDED');
    if (has('--await-text')) console.log('result.text:', JSON.stringify(await result.text));
  } else {
    const { text } = await generateText(options);
    console.log('answer:', text);
  }
} catch (error) {
  show('threw:', error);
  mark(controller.signal.aborted ? 'RETURNED' : 'ERROR');
  process.exitCode = 1;
}
