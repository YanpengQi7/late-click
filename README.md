# late-click

What does an agent that drives a screen do when its model server hangs, stalls or answers late: how long until it notices, does stop
stop it, and is a late answer still carried out?

late-click breaks the model server on purpose and writes down what the agent does, with a fake screen and model or with your own.

## Try it in a minute

No key, no browser. Python 3.9+, from a checkout:

    python3 -m venv .venv && .venv/bin/pip install . && export PATH="$PWD/.venv/bin:$PATH"

    late-click run late --agent naive --speed 20

    scenario  agent  save  wrong target  miss  stalls  first stall s  discarded  longest wait s
    late      naive  1     1             0     0       -              0          45.1

An agent without any check asks for Save twice. The second answer comes 45 s late (20 times faster here), the buttons have changed
places, and the click lands on Delete.

## Test your own agent

`late-click check` runs your agent without a fault, then with a late answer, a hang, and a stall. Your model server
bills this, so use a test key:

    late-click check --upstream https://api.openai.com -- python3 my_agent.py

Or first with a fake model and agent:

    late-click check --upstream fake --limit 30 -- python3 examples/scripted_agent.py

    case      what happened  waited s  sent again     agent
    baseline  right element  -         -              ended by itself (exit code 0)
    late      wrong element  19.7      -              ended by itself (exit code 0)
    hang      still waiting  30.0      0 same, 0 new  cut at the limit
    stall     still waiting  30.0      0 same, 0 new  cut at the limit

[How to connect yours](docs/check.md).

## What we found

1. **Nobody is told for a long time.** By default, Stagehand 4.5.0 was
   [still waiting after 30 minutes](evidence/2026-12-31-web/runs/hang-30min-provider.json); `timeout` fixes it. The OpenAI Agents SDK
   0.30.0 example failed [after 1801.6 s](evidence/2026-12-31-web/runs/hang-default-agents-sdk.json), a documented default, and
   [was fixed](https://github.com/openai/openai-agents-python/pull/7159) after our report.
2. **Stop does not always stop.** Stagehand's `close()` waits for a pending `act()`, and a late answer was
   [still clicked](evidence/2026-12-31-web/runs/late-stop-close-callback-1.json) about 10.5 s after that call. `browser.close()` works.
3. **A late answer is carried out on a screen that moved on.** DeskDive, the Agents SDK example and Stagehand have no check. Freefall
   refuses only when the place looks different.

With default settings and a model server that never answers, 5 of [14 clients and frameworks](docs/frameworks.md) were still waiting after 45
minutes in at least one call style.

Scripted model, test pages: this does not say how often it happens. [All numbers and caveats](docs/results.md).

## With a real model

After a late answer, a coding CLI with our click-by-coordinates tool clicked wrong in all 19 runs. A tool that finds the target at click
time [clicked right](docs/real-model.md); a look-again prompt did not help.

## Reported upstream

31 December 2026:

- [OpenAI Agents SDK](https://github.com/openai/openai-agents-python/pull/7159): example fixed, unreleased
- [Freefall](https://github.com/walidboulanouar/freefall/issues/3694): open, fix in review
- [Stagehand](https://github.com/browserbase/stagehand/issues/3799): open, no answer
- [DeskDive](https://github.com/lymvista/DeskDive/issues/439): open, no answer

## Related work

Late clicks [are known](docs/related-work.md); on hanging model servers we found no earlier study.

## Docs

- [All pages](docs/README.md), [advice for users](docs/results.md#if-you-use-one-of-these-tools)
- [Recording](docs/demo.cast), with stand-ins
- [Contributing](CONTRIBUTING.md), [security](SECURITY.md), MIT licence
