# Documentation

| Page | What it is |
| --- | --- |
| [running.md](running.md) | the parts, the scenarios, the screens, and all commands |
| [results.md](results.md) | all results in one place, with their files |
| [real-model.md](real-model.md) | the runs with a real agent and real models |
| [frameworks.md](frameworks.md) | what client libraries and agent frameworks do in a hang: how long they wait, what they send again, what a stop leaves |
| [check.md](check.md) | `late-click check`: test your own browser agent with one command |
| [add-your-agent.md](add-your-agent.md) | test your own agent, with or without code |
| [proxy.md](proxy.md) | the fault proxy between your agent and your real model server |
| [toolrun.md](toolrun.md) | `late-click toolrun`: a client library or a framework with one tool and no screen |
| [durations.md](durations.md) | how long real servers were stuck, and the presets made from that |
| [design.md](design.md) | why the bench works the way it does, and the rules for a fair test |
| [related-work.md](related-work.md) | what others have measured, and what is different here |

## What is where in the repository

| Path | What it is |
| --- | --- |
| `lateclick/`, `bridges/` | the bench, `late-click check`, and what connects each third-party agent |
| `run.py`, `run_all.py`, `report.py`, `evidence.py` | one run, many runs, the table, a clean copy of results |
| `evidence/` | every run behind the numbers, see [results.md](results.md) for how to open it |
| `targets/` | small programs with one tool, for `late-click toolrun` |
| `examples/`, `tools/` | two small agents, and the program that made [demo.cast](demo.cast) |
| `tests/` | `python3 -m unittest discover -s tests` |

[demo.cast](demo.cast) is a recording of the two commands of the main README that need no key. The page, the model server and the agents in
it are test stand-ins. Play it with `asciinema play docs/demo.cast`.

## The agents that were tested

One page for each. It says what was run and what was not, how to install it, and what was measured.

| Page | Version | What was run | What was not run |
| --- | --- | --- | --- |
| [freefall.md](freefall.md) | 0.6.0, commit fa158a33 | its brain, with our client in the place of its Mac app | the Mac app |
| [deskdive.md](deskdive.md) | main at 68349a83, 21 commits after release 0.5.2 | its control loop, on its own fake desktop | its macOS part |
| [agents-sdk.md](agents-sdk.md) | openai-agents 0.30.0, openai 3.77.0 | the shipped example `computer_use.py`, in a headless browser | a real desktop, the JavaScript SDK |
| [stagehand.md](stagehand.md) | 4.5.0 | `act()` in local mode, in a headless browser | `observe()`, `extract()`, the hosted service |

All of them ran unmodified, with their defaults unless a page or a row names an option, and with a fake model. The runs with a real model
are on [their own page](real-model.md).
