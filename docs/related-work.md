# Related work

Clicks on a screen that has changed are not a new finding. Several groups have measured them. This page says what they did and what
is different here. Looked up on 31 December 2026.

## Stale clicks

| Work | What it does |
| --- | --- |
| [Atomicity for Agents](https://arxiv.org/abs/2603.00476) (arXiv 2603.00476) | Pages that change between the look and the click. 10 open-source browser agents and Codex: each of the 11 had at least one violation. A check before the action brings the vulnerable cases to 0 of 14 in three agent frameworks. **The closest work.** |
| [What Does "Now" Mean to Your Computer-Use Agent?](https://arxiv.org/abs/2610.39282) (arXiv 2610.39282), with [preflight-bench](https://github.com/multimodal-ai-engineering/preflight-bench) | How often it happens. On 31 public pages, 0.4% of the clicks planned on a fully loaded page were stale within 30 s, and 17% of those planned in the first second after the page opened. |
| [Temporal UI State Inconsistency in Desktop GUI Agents](https://arxiv.org/abs/2604.18860) (arXiv 2604.18860) | An attacker changes the desktop between look and click. The gap was 6.51 s on average. Compares pixels and windows before each action. |
| [One Step, Four Clocks](https://arxiv.org/abs/2611.31522) (arXiv 2611.31522) | The same tasks with the screen paused, replayed and live. Shows which actions become invalid while the agent thinks. |
| [Don't Sleep, Keep Watch](https://arxiv.org/abs/2611.28947) (arXiv 2611.28947) | A small model watches the screen while the large one thinks. |
| [Do GUI Agents Believe Their Eyes?](https://arxiv.org/abs/2607.04334) (arXiv 2607.04334) | Whether agents trust the pixels or the page structure when the two disagree. |
| [Desktop-Delta Bench](https://arxiv.org/abs/2607.26041) (arXiv 2607.26041) | Whether models understand what changed between two screens. |

The second row matters for reading our results. On a page that has finished loading, a change at the click point during a wait of 30 s
is rare. It is not rare in a list that gets new entries, such as an inbox, a queue or a chat. We did not measure how often it
happens.

**What the 0.4% covers.** The 31 pages were public and not commercial. The paper says that applications behind a login that update all
the time may behave differently, and it did not measure the rate there. An inbox is such a list. We did not measure it either: our
page changes when we say so.

## Faults injected into agents

| Work | Where the fault is |
| --- | --- |
| [AgentChaos](https://github.com/floritange/AgentChaos) | In the answers of the model API: errors, cut answers, empty answers. Closest in method. It looks at whether the task succeeds, not at a screen. |
| [ReliabilityBench](https://arxiv.org/abs/2601.06112) (arXiv 2601.06112) | In the tools that the agent calls: timeouts, rate limits, partial answers. |
| [WAREX](https://arxiv.org/abs/2510.03285) (arXiv 2510.03285), [StressWeb](https://arxiv.org/abs/2604.16385) (arXiv 2604.16385) | On the side of the website and the network, or in the page. |

## What is different here

This project puts the fault at the model server and looks at the screen. It measures the time until the agent notices, the
retries, what the caller is told, what a late answer does, and whether Stop works.

We found no other study that hangs, stalls or delays the model server of an agent that drives a screen and measures these. That is the
result of a search, not a proof that there is none. If you know one, please open an issue.

## Reports that model servers do hang

- [OpenHands software-agent-sdk, pull request 5000](https://github.com/OpenHands/software-agent-sdk/pull/5000)
- [agent-zero, issue 1882](https://github.com/agent0ai/agent-zero/issues/1882)
- Our own measurements on vLLM, see [durations.md](durations.md)

## What the tested projects already know

The page of each agent lists the issues and pull requests of that project that are close to our findings:
[freefall.md](freefall.md#what-the-project-already-knows), [deskdive.md](deskdive.md#what-the-project-already-knows),
[stagehand.md](stagehand.md#what-the-project-already-knows) and [agents-sdk.md](agents-sdk.md#what-openai-recommends).
