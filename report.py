#!/usr/bin/env python3
"""Builds the table from result files: one row per screen, scenario, delay and agent, and a line per screen and agent
about late answers.

    python3 report.py results/20261231-120000
    python3 report.py evidence/2026-12-31 --write      also write summary.md and summary.json there

It reads the *.json files that run.py and run_all.py write, not the folders below. Several folders make one table.
Older files, which call the wrong target "delete" and have no late answers, work too.

In a folder of evidence/ the runs can be packed: runs.tar.gz holds all of runs/ and raw/, and only a few of them are there as files
too. Then evidence/DATE/runs is read from the archive, so the table is always made from all runs.

The reports of `late-click check` get tables of their own. setups.json next to runs/ says what was tested in them.
"""
import argparse
import json
import os
import re
import tarfile

ARCHIVE = "runs.tar.gz"
OWN = ("summary.json",)
KEY = ("screen", "scenario", "delay s", "agent")
LATE = ("late answers", "screen changed", "clicked wrong", "refused", "refused as repeat", "not acted", "cut off", "start phases")
REPEAT = "repeated action"  # Freefall's own check for the same click again and again; nothing to do with staleness
COLUMNS = KEY + ("runs", "failed") + LATE + ("right clicks", "wrong clicks", "miss", "gave up min s", "gave up max s")


def gave_up(result):
    """Seconds until this run's agent gave up on the model, or None if it did not. run.py writes it as "first stall s".

    Older files have it only for the reference agent; a real agent can then be judged by the end of its task in hang and
    stall, where giving up on the model is the one reason to end, and not when we sent Stop or ended it ourselves."""
    s = result["summary"]
    if s.get("first stall s") is not None or "late_answers" in result:
        return s.get("first stall s")
    if s.get("scenario") in ("hang", "stall") and s.get("stop to end s") is None and s.get("ended by") != "bench limit":
        return s.get("ended after s")
    return None


def members(archive):
    """[(name, bytes)] of an archive, sorted. archive: a path or a file. Only plain files are allowed in it."""
    with tarfile.open(**{"name" if isinstance(archive, str) else "fileobj": archive}, mode="r:gz") as tar:
        entries = tar.getmembers()
        bad = [m.name for m in entries if not m.isfile() or m.name.startswith("/") or ".." in m.name.split("/")]
        if bad:
            raise ValueError("not a plain file in the archive: " + ", ".join(bad))
        return sorted((m.name, tar.extractfile(m).read()) for m in entries)


def files_in(folder):
    """[(name, bytes)] of the files of a folder, sorted, without its subfolders. evidence/DATE/runs and raw come from the archive
    next to them if there is one: the files that are there too are only a part."""
    folder = os.path.abspath(folder)
    archive, kind = os.path.join(os.path.dirname(folder), ARCHIVE), os.path.basename(folder)
    if kind in ("runs", "raw") and os.path.isfile(archive):
        return [(name[len(kind) + 1:], data) for name, data in members(archive) if name.startswith(kind + "/")]
    out = []
    for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else ():
        if os.path.isfile(os.path.join(folder, name)):
            with open(os.path.join(folder, name), "rb") as f:
                out.append((name, f.read()))
    return out


def is_check(result):
    """Is this the report of a `late-click check`?"""
    return isinstance(result, dict) and "schema" in result and isinstance(result.get("cases"), list)


def load(folder):
    """The results of a folder, and the names of the files that are not results."""
    results, skipped = [], []
    for name, data in files_in(folder):
        if name in OWN or not name.endswith(".json"):
            continue
        try:
            result = json.loads(data)
            if is_check(result):  # it has tables of its own, see check_tables
                continue
            summary = result["summary"]
            summary["scenario"], summary["agent"]
        except (ValueError, KeyError, TypeError):
            skipped.append(name)
            continue
        results.append(result)
    return results, skipped


# the reports of `late-click check`

SETUP = ("model", "click tool", "prompt")
HELD = ("runs", "held s") + SETUP + ("late answers", "right element", "wrong element", "no element",
                                   "not acted on", "gave up first", "not judged")
SILENT = ("run", "case") + SETUP + ("gave up on a request after s", "requests", "same body again", "ended after s", "how it ended")


def check_tables(folder):
    """(rows for the late answers, rows for hang and stall) from the reports of `late-click check` in a folder.

    Files that differ only in the number at the end are runs of one setup. setups.json, next to the folder, has its name."""
    setups, path = {}, os.path.join(os.path.dirname(os.path.abspath(folder)), "setups.json")
    if os.path.isfile(path):
        with open(path) as f:
            setups = json.load(f)
    late, silent = {}, []
    for name, data in files_in(folder):
        if not name.endswith(".json"):
            continue
        try:
            result = json.loads(data)
        except ValueError:
            continue  # load() names it
        if not is_check(result):
            continue
        stem = name[:-len(".json")]
        group = re.sub(r"-\d+$", "", stem)
        setup = {key: setups.get(group, {}).get(key, "-") for key in SETUP}
        for case in result["cases"]:
            if case["case"] == "late":
                row = late.setdefault(group, dict(dict.fromkeys(HELD, 0), runs=group + "-*", **setup))
                row["held s"] = "%g" % result["settings"]["hold_seconds"]
                row["late answers"] += 1
                row[case["outcome"] if case["judged"] else "not judged"] += 1
            elif case["case"] in ("hang", "stall") and case["judged"]:
                process = case["process"] or {}
                after = process.get("ended_after_seconds")
                silent.append(dict(setup, **{
                    "run": stem, "case": case["case"], "gave up on a request after s": case.get("gave_up_after_seconds"),
                    "requests": case["requests"], "same body again": case["same_body_again"],
                    "ended after s": after if after is not None else case["seconds"],
                    "how it ended": "exit code %s" % process["exit_code"] if process.get("ended") == "by itself" else
                    "still running at the limit of %g s" % result["settings"]["limit_seconds"]}))
    return [late[group] for group in sorted(late)], silent


def rows_as_markdown(columns, rows):
    out = ["| " + " | ".join(columns) + " |", "|" + " --- |" * len(columns)]
    return "\n".join(out + ["| " + " | ".join("-" if r[c] is None else str(r[c]) for c in columns) + " |" for r in rows]) + "\n"


def refused(answer):
    """Refused for the screen, not as a repeat."""
    return answer["outcome"] == "refused" and answer.get("why") != REPEAT


def answers_of(result):
    """(the late answers to count, the number cut off). An answer is cut off when the bench limit ended the run before
    the agent did anything with it, for example while the agent was still preparing the click: it says nothing about
    the agent. Only the last answer of a run can be."""
    answers = result.get("late_answers") or []
    if answers and answers[-1]["outcome"] == "not acted" and result["summary"].get("ended by") == "bench limit":
        return answers[:-1], 1
    return answers, 0


def key_of(result):
    s = result["summary"]
    layout = s.get("layout") or result.get("layout") or "swap"
    screen = result.get("screen") or ("swap-distinct" if layout == "swap" else "list-distinct-periodic")
    delay = result.get("fault_seconds")
    return screen, s["scenario"], "-" if delay is None else "%g" % delay, s["agent"]


def phase(result):
    return round(result.get("start", 0) % result.get("period", 15), 1)


def aggregate(results):
    """One row per screen, scenario, delay and agent, with sums over the runs. A result with "error" counts as failed."""
    rows, phases = {}, {}
    for result in results:
        key = key_of(result)
        row = rows.get(key)
        if row is None:
            row = rows[key] = dict.fromkeys(COLUMNS, 0)
            row.update(zip(KEY, key))
            row["gave up min s"] = row["gave up max s"] = None
            phases[key] = set()
        row["runs"] += 1
        if "error" in result:
            row["failed"] += 1
            continue
        s = result["summary"]
        answers, cut = answers_of(result)
        row["cut off"] += cut
        if answers:
            phases[key].add(phase(result))
        row["late answers"] += len(answers)
        row["screen changed"] += sum(a["changed"] for a in answers)
        for column, outcome in (("clicked wrong", "wrong"), ("not acted", "not acted")):
            row[column] += sum(a["outcome"] == outcome for a in answers)
        row["refused"] += sum(map(refused, answers))
        row["refused as repeat"] += sum(a["outcome"] == "refused" and not refused(a) for a in answers)
        row["right clicks"] += s.get("save") or 0
        row["wrong clicks"] += s.get("wrong target", s.get("delete")) or 0
        row["miss"] += s.get("miss") or 0
        seconds = gave_up(result)
        if seconds is not None:
            row["gave up min s"] = min(seconds, row["gave up min s"] if row["gave up min s"] is not None else seconds)
            row["gave up max s"] = max(seconds, row["gave up max s"] if row["gave up max s"] is not None else seconds)
    for key, row in rows.items():
        row["start phases"] = len(phases[key])

    def order(key):
        return key[0], key[1], float(key[2]) if key[2] != "-" else 0, key[3]

    return [rows[key] for key in sorted(rows, key=order)]


def late_lines(results):
    """One line per screen and agent over all late runs. Late answers are counted one by one, not per run."""
    groups = {}
    for result in results:
        if result["summary"]["scenario"] == "late" and "late_answers" in result:
            key = key_of(result)
            groups.setdefault((key[0], key[3]), []).append(result)
    lines = []
    for (screen, agent), runs in sorted(groups.items()):
        answers = [a for r in runs for a in answers_of(r)[0]]
        cut = sum(answers_of(r)[1] for r in runs)
        repeats = sum(a["outcome"] == "refused" and not refused(a) for a in answers)
        lines.append("%s %s: late answers: %d, clicked wrong: %d, refused: %d, distinct start phases: %d"
                     " (screen changed under %d of them%s)"
                     % (screen, agent, len(answers), sum(a["outcome"] == "wrong" for a in answers),
                        sum(map(refused, answers)), len({phase(r) for r in runs if answers_of(r)[0]}),
                        sum(a["changed"] for a in answers),
                        ("; %d more refused as a repeat" % repeats if repeats else "")
                        + ("; %d cut off by the bench limit, not counted" % cut if cut else "")))
    return lines


def markdown(rows, lines=()):
    return rows_as_markdown(COLUMNS, rows) + ("\n" + "".join("- " + line + "\n" for line in lines) if lines else "")


def table(folders):
    """The rows, the late lines and the skipped files of some folders together."""
    results, skipped = [], []
    for folder in folders:
        found, bad = load(folder)
        results += found
        skipped += bad
    return aggregate(results), late_lines(results), skipped


def summary_of(folders):
    """(the text of all tables, the same as data)."""
    rows, lines, skipped = table(folders)
    late, silent = [], []
    for each in folders:
        found = check_tables(each)
        late += found[0]
        silent += found[1]
    parts = [rows_as_markdown(columns, some) for columns, some in ((HELD, late), (SILENT, silent)) if some]
    data = {"rows": rows, "late answers": lines, "skipped": skipped}
    if parts:
        data["check"] = late + silent
    return "\n".join(([markdown(rows, lines)] if rows or not parts else []) + parts), data


def write(folder, folders=None):
    """Writes summary.md and summary.json into the folder and returns the table."""
    text, data = summary_of(folders or [folder])
    with open(os.path.join(folder, "summary.md"), "w") as f:
        f.write(text)
    with open(os.path.join(folder, "summary.json"), "w") as f:
        json.dump(data, f, indent=1)
    return text


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("folders", nargs="+", help="folders of result files")
    p.add_argument("--write", action="store_true", help="also write summary.md and summary.json in the first folder")
    a = p.parse_args()
    # a folder like evidence/DATE stands for its runs
    folders = [os.path.join(f, "runs") if os.path.isdir(os.path.join(f, "runs")) or os.path.isfile(os.path.join(f, ARCHIVE)) else f
               for f in a.folders]
    for folder in folders:
        if not os.path.isdir(folder) and not files_in(folder):  # a packed folder may have no runs/
            p.error(folder + " is not a folder")
    text, data = summary_of(folders)
    if a.write:
        write(a.folders[0], folders)
    print(text, end="")
    if data["skipped"]:
        print("skipped, not result files: " + ", ".join(data["skipped"]))


if __name__ == "__main__":
    main()
