# Design

## The question

An agent that drives a screen sends a picture to a model and clicks where the model says. What does it do when the model server
takes the request and does not answer, or answers much later?

For each agent and each fault the bench measures:

1. How long until the agent gives up on the model.
2. What it sends again, and with which picture.
3. What the caller is told.
4. Whether an answer that comes late is carried out on a screen that has changed since.
5. Whether Stop works during the wait, and whether a click still comes after it.
6. Whether a key that the agent holds down is let go.

## Decisions

**The fault is at the model server.** A frozen model server is a common failure: the connection stays open and nothing comes. A
client sees no error, so only its own time limit can end the wait. The delays in the grid are lengths that clients really
waited in front of frozen vLLM servers, see [durations.md](durations.md).

**A fake model.** A real model would answer differently each time, and a wrong click could be the model's mistake. The fake model
always gives the right place for the moment the request arrived. So a wrong click has one cause: the screen changed during the
wait and nobody looked. The cost is that nothing here says how a real model behaves.

**A fake screen with its own clock.** The screen changes at known times. "The screen had changed" is computed from the clock, never
from the verdict on the click. So "18 wrong of 18 changed" compares two independent records.

**Screens where the change is visible at the click point, and screens where it is not.** An agent that compares pixels catches a
red button in the place of a green one. It cannot catch the next row of a list if both rows look the same there. A test with
only one kind of screen would make such a check look perfect or useless.

**Two reference agents.** `naive` has no check and must fail. `careful` has a time limit and a check and must pass. If one of them does
not, the bench is broken, not the agent.

**Full speed for real agents.** `--speed` divides the times of the screen and the model. A real agent's own limits would not change
with it, so real agents always run at full speed, and a 30 minute hang takes 30 minutes.

**Every late answer is counted, not every run.** One run can hold several. An answer that our own time limit cut off is counted apart,
because it says nothing about the agent.

**Standard library only.** The bench runs with the Python that is already there. The parts that touch an API key are small enough to
read.

## Rules for a fair test

- **The agent runs unmodified.** No patch, no changed limit, no changed check.
- **Documented defaults first.** An option that is not the default is named in the result, like `stagehand-timeout10`.
- **Options that fix the problem are tested too, and shown next to the default.** `timeout` in Stagehand and in the Agents SDK are
  examples.
- **Say what was scripted.** The model always is. A yes that a person would give is given by the bridge, and every one is in the
  result file.
- **Say which part of a product was run**, and what was not. A control loop on a fake desktop is not the desktop app.
- **Look for what makes the agent look worse here than it is, and better**, and write both down.
- **A count shows whether there is a check. It is not a rate.** We choose when the screen changes.
- **Look up what the project already knows**, and link it.
- **Report to the project first-hand**, with a small reproduction that does not need this bench.
- **No number without a file.** Every result in the documentation is in `evidence/`, or the text says that it is not.

## Safety

Third-party agents run in a macOS sandbox: loopback connections only, writes only to a home folder made for the run, no window
server, no input devices, no microphone. They get none of your environment variables, so no API keys. See the `.sb` files in
`lateclick/bridges/`.

The bench stops every process it started when it ends, also on Ctrl-C.

## Known weak points

- The fake model answers for the moment a request arrives, not for what is in the picture. When a client sends the same old picture
  again after a timeout, the fake model still gives the right place. A real model would see only the old picture.
- One machine, one version of each agent, few runs. The runs differ in their start moment on purpose; most of them were not
  repeated with the same one.
- The screens are simple. A real page also has animations, focus changes and pop-ups.
