# Contributing

## Run the tests

    python3 -m unittest discover -s tests -v

Python 3.9 or newer. No packages to install. The full run takes several minutes when real agents are set up. Tests that
need something under `agents/` are skipped when it is not there, and say why. A skip is not a pass: if you change a
bridge, run its tests with the agent installed.

## Third-party agents

- Run them unmodified. Do not patch their code, and do not change their timeouts, retries or checks. A setting that is
  not their default must show in the name of the result.
- Run them in a sandbox: loopback connections only, no screen, mouse, keyboard or microphone, their own home folder,
  and none of your environment variables. See the `.sb` profiles in `lateclick/bridges/`.
- Fake input and fake screen only. Nothing may touch a real desktop.
- Their code stays under `agents/`, which git ignores. Do not copy it into this repository.

## Add a target

Read [docs/add-your-agent.md](docs/add-your-agent.md) first. Then:

1. Write `lateclick/bridges/<name>_run.py`: `installed()`, how to start it, `summary()` and `COLUMNS`. Add a sandbox
   profile next to it.
2. Add it to `REAL` in `run.py`.
3. Add tests. The parts that need no agent always run. The parts that need the agent are skipped with a reason that
   names what is missing.
4. Write a page `docs/<name>.md` like the others: the exact version or commit, what was run and what was not (for example: not its
   desktop app, not a real model), how to install it, and the results. Add it to [docs/README.md](docs/README.md) and
   [docs/results.md](docs/results.md).

[docs/design.md](docs/design.md) has the rules for a fair test.

## Record results

- Every number must come from result files that are in the repository. Keep the raw files, not only the table.
- Copy them with `python3 evidence.py evidence/DATE --from results/A --raw 'PATTERN'`. It removes paths, user names and
  host names, e-mail addresses, keys and ids. Look at the files yourself before you commit them.
- Then pack them: `python3 evidence.py evidence/DATE --pack --keep runs/NAME.json`. That puts all runs into one archive. Keep the files
  that a page links to.
- Write down the commands you ran, and the runs that failed or were cut off.
- Say how many runs and how many start phases a number comes from.
- `tests/test_docs.py` counts the table of late answers and the numbers of the README again from the files, and checks the links.
