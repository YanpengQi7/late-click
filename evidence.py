#!/usr/bin/env python3
"""Copies results into a folder that is tracked, without anything that names this computer.

    python3 evidence.py evidence/DATE --from results/A results/B one-run.json --raw 'list-alike-late-45-*-1.json' ...

OUT/runs/ gets every run without its logs (enough for report.py to rebuild the table), OUT/raw/ the runs that match a
--raw pattern with their clicks, requests and events, and OUT/summary.md and summary.json the table. The logs of the
agents themselves are left out. --lines FOLDER is for many small runs of one kind: OUT/<folder>.jsonl gets one line for each.
Text files in a --from folder are copied to OUT/raw/. The same command can be run again: it starts runs/ and raw/ anew.

Paths, the user's names and the host name are replaced, and so are e-mail addresses, keys and the ids of sessions and requests. The
script fails if one is left in any file of OUT.

Results of `late-click toolrun` are copied whole, and a folder that has only these gets no table.

Reports of `late-click check` can be copied too. Some agents print their own log as JSON, with data about the account in it. Of such
lines only what the agent said and the commands it ran are kept.

    python3 evidence.py evidence/DATE --pack --keep runs/hang-x-1.json raw/late-x-1.json ...

puts all of runs/ and raw/ into one runs.tar.gz, writes SHA256SUMS, and deletes the files except those after --keep. report.py reads
such a folder like the others. To unpack and check it by hand: tar -xzf runs.tar.gz && shasum -a 256 -c SHA256SUMS
"""
import argparse
import fnmatch
import getpass
import glob
import gzip
import hashlib
import io
import json
import os
import pwd
import re
import socket
import sys
import tarfile

import report

ROOT = os.path.dirname(os.path.abspath(__file__))
SHORT = ("summary", "speed", "period", "screen", "layout", "start", "fault_seconds", "late_answers", "error")
RAW = SHORT + ("clicks", "requests", "events", "options")
HOMES = re.compile(r"/(?:Users|home)/")
TEMPORARY = re.compile(r"(?:/private)?/(?:var/folders|tmp)/[^\s\"'\\:,]+")
SUMS = "SHA256SUMS"
PRIVATE = [(re.compile(pattern), new) for pattern, new in (  # what an agent or a client can print about an account
    (r"[\w.%+-]+@(?:[\w-]+\.)+[A-Za-z]{2,}", "<e-mail>"),
    (r"\b[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\b", "<id>"),
    (r"\b(?:req|msg|toolu|session|org|user|acct)_(?=\w*\d)[A-Za-z0-9]{12,}", "<id>"),
    (r"\b(?:sk|pk|rk|gsk|hf|xox[a-z]|gh[opsu]|github_pat)[-_][\w-]{12,}|\bAKIA[A-Z0-9]{12,}|\beyJ[\w.-]{16,}", "<key>"),
    (r"(?i)\bbearer\s+[\w.~+/=-]{8,}", "<key>"))]
ACCOUNT = re.compile(r"rate_?limit_?(?:info|event|type)|overage(?:Status|Disabled)|\b(?:session|account|organi[sz]ation)_?(?:id|uuid)\b",
                     re.I)  # nothing replaces these: such a line does not belong here
SAID = re.compile(r'"type":"text","text":"((?:[^"\\]|\\.)*)')
RAN = re.compile(r'"input":\{"command":"((?:[^"\\]|\\.)*)"')


def private_words():
    user = pwd.getpwuid(os.getuid())
    words = {getpass.getuser(), user.pw_name, user.pw_gecos, socket.gethostname(), socket.gethostname().split(".")[0]}
    return sorted((w for w in words if len(w) > 2), key=len, reverse=True)


def clean(value):
    """The same JSON with this computer's paths and names replaced."""
    if isinstance(value, dict):
        return {key: clean(item) for key, item in value.items()}
    if isinstance(value, list):
        return [clean(item) for item in value]
    if not isinstance(value, str):
        return value
    for path, name in ((ROOT, "<repo>"), (os.path.expanduser("~"), "~")):
        value = value.replace(path, name)
    value = TEMPORARY.sub("<tmp>", value)
    for word in private_words():
        value = re.sub(re.escape(word), "<name>", value, flags=re.I)
    for pattern, new in PRIVATE:
        value = pattern.sub(new, value)
    return value


def own_words(lines):
    """The last lines of an agent. Of lines that are JSON, also when they are cut off, only what it said and what it ran."""
    out, dropped = [], 0
    for line in lines:
        if not line.lstrip().startswith(("{", "[")):
            out.append(line)
            continue
        found = [(kind, text) for kind, pattern in (("ran: ", RAN), ("said: ", SAID)) for text in pattern.findall(line)
                 if '"type":"assistant"' in line]
        for kind, text in found:
            try:
                text = json.loads('"%s"' % text)
            except ValueError:
                pass  # cut off in the middle of an escape
            out.append(kind + text)
        dropped += not found
    return out + (["(%d more lines of the agent's own log are left out)" % dropped] if dropped else [])


def clean_check(result):
    """The report of a `late-click check`, for others to see."""
    return clean(dict(result, cases=[dict(case, process=case.get("process") and dict(
        case["process"], last_lines=own_words(case["process"]["last_lines"]))) for case in result["cases"]]))


def clean_toolrun(result):
    """The result of a `late-click toolrun`, for others to see. A traceback can quote a line of code like session_id=session.id."""
    lines = ["(a line is left out)" if ACCOUNT.search(line) else line for line in result.get("last_lines", [])]
    return clean(dict(result, last_lines=lines))


def is_toolrun(result):
    """Is this a result of `late-click toolrun`?"""
    return isinstance(result, dict) and "marks" in result and "requests" in result and "summary" not in result


def names_this_computer(text):
    """Is a path, a user name, a host name or something about an account left?"""
    return (any(word.lower() in text.lower() for word in private_words()) or bool(HOMES.search(text))
            or bool(TEMPORARY.search(text)) or bool(ACCOUNT.search(text)) or any(p.search(text) for p, _ in PRIVATE))


def archive_of(files):
    """The bytes of a tar.gz with these [(name, bytes)]. The same files give the same bytes, and nothing about this computer or the
    time is in it."""
    out = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=out, compresslevel=9, mtime=0) as packed:
        with tarfile.open(fileobj=packed, mode="w", format=tarfile.USTAR_FORMAT) as tar:
            for name, data in sorted(files):
                entry = tarfile.TarInfo(name)  # owner, group and time are 0 or empty
                entry.size, entry.mode = len(data), 0o644
                tar.addfile(entry, io.BytesIO(data))
    return out.getvalue()


def sums_of(files):
    return "".join("%s  %s\n" % (hashlib.sha256(data).hexdigest(), name) for name, data in sorted(files))


def pack(folder, keep=()):
    """Puts runs/ and raw/ of a folder into one archive. keep: the files that also stay as they are, like runs/x.json."""
    files = [(kind + "/" + name, data) for kind in ("runs", "raw") for name, data in report.files_in(os.path.join(folder, kind))]
    missing = set(keep) - {name for name, _ in files}
    if missing or not files:
        sys.exit("not in %s: %s" % (folder, ", ".join(sorted(missing)) or "any run"))
    with open(os.path.join(folder, report.ARCHIVE), "wb") as f:
        f.write(archive_of(files))
    with open(os.path.join(folder, SUMS), "w") as f:
        f.write(sums_of(files))
    for name, data in files:
        path = os.path.join(folder, name)
        if name in keep:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as f:
                f.write(data)
        elif os.path.exists(path):
            os.remove(path)
    for kind in ("runs", "raw"):
        if os.path.isdir(os.path.join(folder, kind)) and not os.listdir(os.path.join(folder, kind)):
            os.rmdir(os.path.join(folder, kind))


def problems(folder):
    """What is wrong with a packed folder: a file that is not what SHA256SUMS says, in the archive or next to it."""
    with open(os.path.join(folder, SUMS)) as f:
        said = f.read()
    files = report.members(os.path.join(folder, report.ARCHIVE))
    found = [] if sums_of(files) == said else ["the archive is not what %s says" % SUMS]
    known = dict(files)
    for kind in ("runs", "raw"):
        for path in sorted(glob.glob(os.path.join(glob.escape(os.path.join(folder, kind)), "*"))):
            name = kind + "/" + os.path.basename(path)
            with open(path, "rb") as f:
                if known.get(name) != f.read():
                    found.append(name + " is not the one in the archive")
    return found


def sources(paths):
    """Every result to copy, as (name, result), and the text files, as (name, text)."""
    results, texts, seen = [], [], set()
    for path in paths:
        if os.path.isdir(path):
            files = report.files_in(path)
        else:
            with open(path, "rb") as f:
                files = [(os.path.basename(path), f.read())]
        for name, data in files:
            if not name.endswith((".json", ".txt")) or name == "summary.json":
                continue
            text = data.decode()
            if name.endswith(".txt"):
                texts.append((name, text))
                continue
            result = json.loads(text)
            if not isinstance(result, dict) or not ("summary" in result or report.is_check(result) or is_toolrun(result)):
                continue
            if name in seen:
                sys.exit("two folders have a file called " + name)
            seen.add(name)
            results.append((name, result))
    return results, texts


def save(path, value):
    with open(path, "w") as f:
        json.dump(value, f, indent=None, separators=(",", ":"))
        f.write("\n")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("out")
    what = p.add_mutually_exclusive_group(required=True)
    what.add_argument("--from", dest="folders", nargs="+", help="result folders or files")
    what.add_argument("--pack", action="store_true", help="put runs/ and raw/ of this folder into one archive")
    p.add_argument("--raw", nargs="*", default=[], help="file name patterns whose logs are kept")
    p.add_argument("--lines", nargs="*", default=[], help="folders of many small runs, one line for each run")
    p.add_argument("--keep", nargs="*", default=[], metavar="FILE", help="with --pack: files that also stay, like runs/x.json")
    a = p.parse_args(argv)
    if a.pack:
        return pack(a.out, a.keep)
    results, texts = sources(a.folders)  # read everything before anything old is deleted
    many = [(os.path.basename(folder.rstrip("/")), sources([folder])[0]) for folder in a.lines]
    for name in ("runs", "raw"):
        os.makedirs(os.path.join(a.out, name), exist_ok=True)
        for old in glob.glob(os.path.join(glob.escape(os.path.join(a.out, name)), "*")):
            os.remove(old)
    for name in (report.ARCHIVE, SUMS):  # of the runs that were there before
        if os.path.exists(os.path.join(a.out, name)):
            os.remove(os.path.join(a.out, name))
    for name, result in results:
        if report.is_check(result):
            save(os.path.join(a.out, "runs", name), clean_check(result))
            continue
        if is_toolrun(result):
            save(os.path.join(a.out, "runs", name), clean_toolrun(result))
            continue
        save(os.path.join(a.out, "runs", name), clean({k: result[k] for k in SHORT if k in result}))
        if any(fnmatch.fnmatch(name, pattern) for pattern in a.raw):
            save(os.path.join(a.out, "raw", name), clean({k: result[k] for k in RAW if k in result}))
    for name, text in texts:
        with open(os.path.join(a.out, "raw", name), "w") as f:
            f.write(clean(text))
    for folder, runs in many:
        with open(os.path.join(a.out, folder + ".jsonl"), "w") as f:
            for name, result in runs:
                f.write(json.dumps(clean(dict(result["summary"], file=name)), separators=(",", ":")) + "\n")
    if not results or not all(is_toolrun(result) for _, result in results):
        print(report.write(a.out, [os.path.join(a.out, "runs")]), end="")
    left = []
    for top, _, files in os.walk(a.out):
        for name in files:
            with open(os.path.join(top, name)) as f:
                text = f.read()
            if names_this_computer(text):
                left.append(name)
    if left:
        sys.exit("still names this computer: " + ", ".join(left))


if __name__ == "__main__":
    main()
