"""The `late-click` command. It only picks the program and runs it, the programs are the ones of the repository.

The scripts of the repository root (run.py, run_all.py, report.py, evidence.py) are in lateclick/_scripts in an installed package
and next to lateclick/ in a checkout. An installed package has no agents/ folder, so the real agents cannot run there.
"""
import importlib
import os
import runpy
import sys

VERSION = "0.1.0"  # the same as in pyproject.toml, tests/test_cli.py compares them
PACKAGE = os.path.dirname(os.path.abspath(__file__))
BUNDLED = os.path.join(PACKAGE, "_scripts")

MODULES = {  # command: (module, what it does)
    "check": ("lateclick.check", "test your own agent with your real model server, one command"),
    "proxy": ("lateclick.proxy", "inject faults between your agent and your real model server"),
    "screen": ("lateclick.screen", "the fake screen, as pictures"),
    "web": ("lateclick.web", "the fake screen as a web page, for agents that drive a browser"),
    "model": ("lateclick.model", "the fake model server"),
    "loop": ("lateclick.loop", "the small reference agent"),
    "toolrun": ("lateclick.toolrun", "run one program with one tool against one fault, without a screen"),
    "toolmodel": ("lateclick.toolmodel", "the fake model server of toolrun"),
}
SCRIPTS = {  # command: (script, what it does)
    "run": ("run", "run one agent against one fault"),
    "run-all": ("run_all", "run many and build the table"),
    "report": ("report", "build the table from result files"),
    "evidence": ("evidence", "copy result files without the names of this computer"),
}
OUTSIDE = ("late-click: this agent needs the third-party code under agents/, which the installed package does not have.\n"
           "Clone the late-click repository, set the agent up as its page in docs/ says, and use `python3 run.py` there.")


def usage():
    lines = ["usage: late-click COMMAND [options]", "", "What an agent does when its model server hangs.", "", "commands:"]
    lines += ["  %-9s  %s" % (name, text) for name, (_, text) in {**MODULES, **SCRIPTS}.items()]
    lines += ["", "late-click COMMAND --help shows the options of a command. late-click --version shows the version."]
    return "\n".join(lines)


def outside_checkout():
    sys.exit(OUTSIDE)


def load_script(name):
    """run, run_all or report as a module."""
    installed = os.path.isdir(BUNDLED)
    folder = BUNDLED if installed else os.path.dirname(PACKAGE)
    sys.path.insert(0, folder)  # they import each other by these short names
    module = importlib.import_module(name)
    if installed and name in ("run", "run_all"):
        adapt(importlib.import_module("run"))
    if installed and name == "evidence":
        module.ROOT = os.getcwd()  # the paths it replaces with <repo>
    return module


def adapt(run):
    """For an installed package: results go to ./results, not into site-packages, and a real agent says why it cannot
    run. The servers still start from the folder of the scripts, so that a file in the user's folder with the name of a
    standard module cannot take its place."""
    spawn = run.spawn
    run.ROOT = os.getcwd()

    def spawn_from_package(argv, **settings):
        if settings.get("cwd") == run.ROOT:
            settings["cwd"] = BUNDLED
        return spawn(argv, **settings)

    run.spawn = spawn_from_package
    for bridge in run.REAL.values():
        bridge.installed = outside_checkout


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if not argv or argv[0] in ("-h", "--help"):
        print(usage())
        return 0 if argv else 2
    if argv[0] == "--version":
        print("late-click " + VERSION)
        return 0
    command, rest = argv[0], argv[1:]
    if command not in MODULES and command not in SCRIPTS:
        print("late-click: no command %r\n\n%s" % (command, usage()), file=sys.stderr)
        return 2
    sys.argv = ["late-click " + command] + rest  # argparse takes the name in its messages from here
    try:
        if command in MODULES:
            runpy.run_module(MODULES[command][0], run_name="__main__")
            return 0
        return load_script(SCRIPTS[command][0]).main()
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
