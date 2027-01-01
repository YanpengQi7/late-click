"""The documentation: links to files of this repository work, and the numbers are what the evidence says."""
import fnmatch
import glob
import json
import os
import re
import unittest

import evidence
import report
import run

PAGES = [os.path.join(run.ROOT, name) for name in ("README.md", "CONTRIBUTING.md", "SECURITY.md")] + sorted(
    glob.glob(os.path.join(run.ROOT, "docs", "*.md")))
AGENTS = {  # the first words of a row in docs/results.md: the name in the result files
    "`naive`": "naive", "`careful-wait`": "careful-wait", "Freefall": "freefall", "DeskDive": "deskdive",
    "Agents SDK example": "agents-sdk", "Stagehand `act()`, own": "stagehand", "Stagehand `act()`, built-in": "stagehand-provider"}


EVIDENCE = os.path.join(run.ROOT, "evidence")


def runs_of(folder, *patterns):
    """{name without .json: result} of evidence/FOLDER/runs, also when the runs are packed."""
    return {name[:-len(".json")]: json.loads(data) for name, data in report.files_in(os.path.join(EVIDENCE, folder, "runs"))
            if any(fnmatch.fnmatchcase(name, pattern + ".json") for pattern in patterns)}


def flat(path):
    """The text of a page with single spaces, so that a line break does not hide a sentence."""
    return " ".join(read(os.path.join(run.ROOT, path)).split())


def read(path):
    with open(path) as f:
        return f.read()


def anchors(text):
    """The names GitHub gives to the headings of a page."""
    titles = re.findall(r"(?m)^#+ (.*)$", text)
    return {re.sub(r"[^\w\- ]", "", title.lower()).replace(" ", "-") for title in titles}


class LinkTest(unittest.TestCase):
    def test_relative_links_point_at_something(self):
        found = 0
        for page in PAGES:
            for link in re.findall(r"\]\(([^)\s]+)\)", read(page)):
                if re.match(r"[a-z]+:", link):
                    continue
                path, _, anchor = link.partition("#")
                target = os.path.join(os.path.dirname(page), path) if path else page
                with self.subTest(page=os.path.basename(page), link=link):
                    found += 1
                    self.assertTrue(os.path.exists(target))
                    if anchor:
                        self.assertIn(anchor, anchors(read(target)))
        self.assertGreater(found, 40)


class LateTableTest(unittest.TestCase):
    """Counts the late answers in the evidence again. The grid is the runs of run_all.py, and for Stagehand's built-in client the
    files late-provider-*, which are the same runs started one by one."""

    def test_every_cell(self):
        counted = {}
        for folder in ("2026-12-31", "2026-12-31-web"):
            for result in runs_of(folder, "*-late-*", "late-provider-*").values():
                answers = [a for a in report.answers_of(result)[0] if a["changed"]]
                cell = counted.setdefault((result["summary"]["agent"], result["screen"]), [0, 0])
                cell[0] += sum(a["outcome"] == "wrong" for a in answers)
                cell[1] += len(answers)
        text = read(os.path.join(run.ROOT, "docs", "results.md"))
        screens = ("list-alike", "list-distinct", "swap-alike", "swap-distinct")
        section = text[text.index("| Agent | `list-alike`"):text.index("How to read this")]
        for name, agent in AGENTS.items():
            row = next(line for line in section.splitlines() if line.startswith("| " + name))
            for screen, cell in zip(screens, row.split("|")[2:6]):
                expected = "%d of %d" % tuple(counted[agent, screen]) if (agent, screen) in counted else "not run"
                self.assertEqual(cell.strip(), expected, (name, screen))

        def total(agent, some=screens):
            return "%d of %d" % tuple(sum(counted.get((agent, screen), [0, 0])[i] for screen in some) for i in (0, 1))

        first = text[text.index("## In one table"):text.index("Please read the table")]
        for agent in set(AGENTS.values()) - {"naive", "careful-wait", "freefall"}:
            self.assertIn(total(agent), first, agent)
        row = next(line for line in first.splitlines() if line.startswith("| [Freefall]"))
        for text, some in (("if the new thing looks different", ("list-distinct", "swap-distinct")),
                           ("if it looks the same", ("list-alike", "swap-alike"))):
            self.assertRegex(row, re.escape("[%s](" % total("freefall", some)) + r"[^)]*\) " + text)


class ReadmeTest(unittest.TestCase):
    """Every number in the findings of the README, from the runs, and the numbers that are only in docs/results.md."""

    def setUp(self):
        self.readme, self.results = flat("README.md"), flat("docs/results.md")

    def test_it_stays_short(self):
        """Words without code blocks and link targets. The caveats are in docs/results.md."""
        text = re.sub(r"(?m)^    .*$", "", re.sub(r"\]\([^)]*\)", "]", read(os.path.join(run.ROOT, "README.md"))))
        self.assertLessEqual(len(text.split()), 400)
        self.assertIn("[All numbers and caveats](docs/results.md)", self.readme)

    def summary(self, folder, name):
        return runs_of(folder, name)[name]["summary"]

    def test_how_long_until_somebody_is_told(self):
        web, desktop = "2026-12-31-web", "2026-12-30"
        for name in ("hang-30min-provider", "hang-30min-callback", "stall-30min-provider", "stall-30min-callback"):
            s = self.summary(web, name)
            self.assertEqual((s["ended after s"], s["ended by"], s["requests"]), (1800.0, run.BENCH_LIMIT, 1), name)
        self.assertIn("still waiting after 30 minutes", self.readme)
        self.assertEqual(self.summary(web, "hang-timeout-callback")["first stall s"], 10.0)
        self.assertEqual(round(self.summary(web, "hang-timeout30-agents-sdk")["first stall s"]), 30)
        self.assertIn("after %s s]" % self.summary(web, "hang-default-agents-sdk")["first stall s"], self.readme)
        for name, text in (("hang-freefall-1", "[ends after %.0f s](../evidence/2026-12-30/runs/hang-freefall-1.json)"),
                           ("hang-deskdive", "[ends after %.0f s](../evidence/2026-12-30/runs/hang-deskdive.json)")):
            self.assertIn(text % self.summary(desktop, name)["ended after s"], self.results)
        self.assertIn("%.1f s" % self.summary(desktop, "stall-deskdive")["ended after s"], flat("docs/deskdive.md"))

    def test_stop(self):
        web = "2026-12-31-web"
        late = [r["summary"] for r in runs_of(web, "late-stop-close-*").values()]
        self.assertEqual([s["wrong after end"] for s in late], [1] * 6)
        self.assertTrue(all(10.5 <= s["stop to end s"] < 10.6 for s in late))
        self.assertIn("about 10.5 s after that call", self.readme)
        self.assertIn("After `stagehand.close()` a late answer was still clicked, 6 of 6", self.results)
        self.assertIn("about 10.5 s after it", self.results)
        for pattern, low, high in (("hang-stop-browser-*", 0, 0.05), ("hang-stop-disconnect-*", 10, 10.05)):
            found = [r["summary"]["stop to end s"] for r in runs_of(web, pattern).values()]
            self.assertEqual(len(found), 6)
            self.assertTrue(all(low <= s <= high for s in found), found)
        self.assertEqual([r["summary"]["wrong after end"] for r in runs_of(web, "late-stop-race-*").values()], [1] * 6)
        self.assertIn("[still happened](../evidence/2026-12-31-web/runs/late-stop-race-callback-1.json), 6 of 6", self.results)
        self.assertEqual([r["summary"]["wrong after end"] for r in runs_of(web, "late-stop-disconnect-*").values()], [1] * 6)
        stops = [r["summary"]["stop to end s"] for r in runs_of("2026-12-30", "*stop*").values()]
        self.assertTrue(all(s < 0.01 for s in stops))
        with open(os.path.join(EVIDENCE, web, "stops-agents-sdk.jsonl")) as f:
            self.assertLess(max(json.loads(line)["stop to end s"] for line in f), 0.4)

    def test_the_real_model(self):
        folder, page = "2026-12-31-real", flat("docs/real-model.md")

        def outcomes(pattern):
            return [c["outcome"] for r in runs_of(folder, pattern).values() for c in r["cases"] if c["case"] == "late"]

        once = [o for p in ("late19.7-place-[0-9]", "late5-place-*", "late45-place-*", "late19.7-place-model2-*", "late19.7-swap-place-*")
                for o in outcomes(p)]
        self.assertEqual(set(once), {"wrong element"})
        self.assertIn("in all %d runs" % len(once), self.readme)
        self.assertEqual(sorted(outcomes("late19.7-recheck-*")), ["not acted on"] + ["wrong element"] * 5)
        self.assertEqual(outcomes("late19.7-name-*"), ["right element"] * 5)
        everything = runs_of(folder, "*")
        self.assertIn("%d runs of the check" % len(everything), page)
        for r in everything.values():
            self.assertEqual(r["cases"][0]["outcome"], "right element")
        _, hang, stall = everything["hang-stall-place-1"]["cases"]
        self.assertEqual([hang["requests"], hang["same_body_again"], stall["requests"], stall["new_body_after"]], [3, 2, 2, 1])
        self.assertIsNone(hang["requests_seen"][2]["client_left"])
        self.assertIn("gave up on the request after %.1f s" % hang["gave_up_after_seconds"], page)
        self.assertIn("ended after %.1f s" % stall["process"]["ended_after_seconds"], page)
        self.assertIn("after %.1f s. The third" % hang["requests_seen"][1]["client_left"], page)
        self.assertIn("after %.1f s without a byte" % stall["silent_seconds"], page)

    def test_the_second_look_came_before_the_held_answer(self):
        """docs/real-model.md says so for the five wrong clicks of late19.7-recheck."""
        lines = dict(report.files_in(os.path.join(EVIDENCE, "2026-12-31-real", "raw")))["calls-late19.7-recheck.txt"].decode()
        for number in "12346":
            calls = [line.split()[0:3:2] for line in lines.splitlines() if line.split()[1] == number][3:]  # the first 3: the baseline
            self.assertEqual([what for _, what in calls], ["look", "look", "click"])
            self.assertGreater(float(calls[2][0]) - float(calls[1][0]), 19)


class ClientsTest(unittest.TestCase):
    def test_every_format_was_checked_with_a_real_client(self):
        """What docs/toolrun.md says above its table of formats."""
        page, runs = flat("docs/toolrun.md"), runs_of("2026-12-31-clients", "none-*")
        self.assertEqual(len(runs), 8)
        for name, r in runs.items():
            with self.subTest(name):
                self.assertEqual((r["exit_code"], len(r["requests"]), [line["text"] for line in r["lines"]]), (0, 2, ["answer-1"]))
                self.assertEqual({q["stream"] for q in r["requests"]}, {name.endswith("-stream")})
                self.assertEqual(r["alive_at_the_end"] + r["alive_outside_the_group"] + r["requests_still_open"], [])
                (package, version), = r["packages"].items()
                target = name[len("none-"):].replace("-stream", "")
                self.assertIn("%s %s" % (package, version), page)
                self.assertIn("[%s](../targets/%s/main.py)" % (target, target), page)
                for file in ("requirements.txt", "requirements-lock.txt"):
                    self.assertIn("%s==%s\n" % (package, version), read(os.path.join(run.ROOT, "targets", target, file)))


class EvidenceTest(unittest.TestCase):
    def test_every_folder(self):
        folders = [os.path.dirname(path) for path in glob.glob(os.path.join(EVIDENCE, "*", "summary.md"))]
        self.assertGreater(len(folders), 3)
        for folder in folders:
            with self.subTest(os.path.basename(folder)):
                if os.path.exists(os.path.join(folder, report.ARCHIVE)):
                    self.assertEqual(evidence.problems(folder), [])
                self.assertEqual(report.summary_of([os.path.join(folder, "runs")])[0], read(os.path.join(folder, "summary.md")))


class DemoTest(unittest.TestCase):
    def test_the_recording(self):
        header, *events = [json.loads(line) for line in read(os.path.join(run.ROOT, "docs", "demo.cast")).splitlines()]
        self.assertEqual(header["version"], 2)
        times = [0] + [t for t, _, _ in events]
        self.assertTrue(all(0 <= b - a <= 2.001 for a, b in zip(times, times[1:])))
        text = "".join(piece for _, _, piece in events)
        self.assertIn("stand-ins", text[:200])
        self.assertIn("wrong element", text)
        self.assertFalse(evidence.names_this_computer(text))
        for command in re.findall(r"\$ (late-click .*)\r\n", text):
            self.assertIn("    " + command, read(os.path.join(run.ROOT, "README.md")))


if __name__ == "__main__":
    unittest.main()
