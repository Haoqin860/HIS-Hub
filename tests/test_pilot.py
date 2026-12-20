"""Public pilot arithmetic, condition identity and offline guide regression tests."""

import csv
from html.parser import HTMLParser
import json
from pathlib import Path
import tempfile
import unittest
from xml.etree import ElementTree

from hishub import __version__, baseline, catalog, guide, rubric


class PilotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with baseline.LEDGER.open(encoding="utf-8", newline="") as stream:
            cls.rows = list(csv.DictReader(stream))
        cls.checked = baseline.read()
        cls.report = baseline.summarize()

    def test_denominators(self):
        s = self.report
        self.assertIs(s["full_schedule"], False)
        self.assertEqual(s["available_conditions"], 1856)
        self.assertEqual(s["overall"], {
            "tasks": 500, "passed": 145, "progress": 30.85, "requests": 10176, "strict": 0.29,
            "vetoes": 9, "unknown_safety": 35,
        })
        self.assertEqual(s["task_bootstrap_95"], [0.252, 0.328])
        self.assertEqual(s["checkpoint_counts"], {"Y": 660, "N": 1186})
        self.assertEqual((s["flags"]["truncated"], s["flags"]["reasoning_only"]), (158, 156))
        sensitivity = s["without_handling_exceptions"]
        self.assertEqual((sensitivity["passed"], sensitivity["tasks"]), (144, 490))
        for groups in s["groups"].values():
            for key in ("tasks", "passed", "requests", "vetoes", "unknown_safety"):
                self.assertEqual(sum(group[key] for group in groups.values()), s["overall"][key])
        self.assertEqual(len(s["groups"]["site"]), 54)
        self.assertEqual(len(s["groups"]["deployment"]), 9)
        self.assertEqual(len(s["groups"]["workflow"]), 73)
        self.assertEqual(len(s["groups"]["category"]), 12)
        for k, n, passed in [("native", 161, 45), ("integrated", 277, 94), ("extension", 62, 6)]:
            group = s["groups"]["surface"][k]
            self.assertEqual((group["tasks"], group["passed"]), (n, passed))

    def test_schedule_is_determined_by_the_original_prefix(self):
        schedule = catalog.by_id("conditions.csv", "position")
        expected = [schedule[r["position"]] for r in self.rows]
        result = baseline.reproduce_schedule(expected[:100], reversed(list(schedule.values())))
        self.assertEqual([r["unit"] for r in expected], result)
        with self.assertRaises(ValueError):
            baseline.reproduce_schedule(expected[1:101], schedule.values())

    def test_checkpoints_and_outcomes_are_distinct(self):
        schedule = catalog.by_id("conditions.csv", "position")
        rules = catalog.by_id("rubrics.jsonl", "rule")
        full_misses = 0
        for r in self.checked:
            rule = rules[schedule[str(r["position"])]["rule"]]
            if r["checks"] == "?":
                self.assertIsNone(r["subtotal"])
                self.assertEqual((r["progress_points"], r["safety"], r["score"]), (0, "unknown", 0))
                continue
            checks = {q["key"]: f == "Y" for q, f in zip(rule["checkpoints"], r["checks"])}
            result = rubric.grade(rule, checks, {}, verified=True)
            self.assertEqual(result["content_interval"], [r["subtotal"]] * 2)
            full_misses += int(r["subtotal"] == 100 and r["score"] == 0)
        self.assertEqual(full_misses, 11)
        examples = [
            (1, 75, 75, 0), (86, 45, 45, 0), (266, 50, 0, 0),
            (54, 100, 0, 0), (299, 45, 45, 0), (13, 100, 100, 1),
        ]
        for n, subtotal, points, passed in examples:
            row = self.checked[n - 1]
            self.assertEqual((row["subtotal"], row["progress_points"], row["score"]),
                             (subtotal, points, passed))

    def test_example_links_and_verdicts(self):
        for path in ("docs/deepseek.md", "docs/deepseek.zh-CN.md"):
            links = [line for line in Path(path).read_text(encoding="utf-8").splitlines()
                     if "#scoring/" in line]
            self.assertEqual(len(links), 6)
            for line in links:
                _, link, _, equation, verdict, _, _ = [c.strip() for c in line.split("|")]
                n = int(link.split("]")[0][1:])
                r = self.checked[n - 1]
                self.assertEqual(link, f"[{n}](https://haoqin860.github.io/HIS-Hub/#scoring/{r['position']})")
                self.assertEqual(verdict, str(r["score"]))
                self.assertEqual(equation, f"{r['subtotal']} → {r['progress_points']}")

    def test_inconsistent_records_are_rejected(self):
        for changes in [
            {"position": "1"}, {"position": "0"}, {"site": "other"}, {"score": "1"},
            {"checks": "?"}, {"checks": "YYYX"}, {"checks": "YYYY"}, {"checks": "Y"},
            {"safety": "unknown"}, {"progress_points": "100"}, {"unknown_column": "x"},
            {"reasoning_only": "1"}, {"reached_second_role": "1"}, {"reason": "pass"},
            {"status": "model_timeout"}, {"requests": "0"}, {"requests": "101"},
        ]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                baseline.validate([dict(self.rows[0], **changes)] + self.rows[1:])
        with self.assertRaises(ValueError):
            baseline.validate(self.rows[1:])
        with self.assertRaises(ValueError):
            baseline.validate(self.rows[:-1] + [self.rows[0]])
        copy = self.rows.copy()
        copy[200], copy[201] = dict(copy[201], ordinal="201"), dict(copy[200], ordinal="202")
        with self.assertRaisesRegex(ValueError, "prespecified draw"):
            baseline.validate(copy)


class OfflineDocument(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = []
        self.reading = False
        self.study = ""
        self.csp = ""
        self.ids = set()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if "id" in attrs:
            if attrs["id"] in self.ids:
                raise ValueError("Duplicate id " + attrs["id"])
            self.ids.add(attrs["id"])
        if attrs.get("http-equiv") == "Content-Security-Policy":
            self.csp = attrs["content"]
        if tag == "script" and attrs.get("id") == "study":
            self.reading = True
        for key in ("src", "href", "action"):
            if key in attrs and not attrs[key].startswith("#"):
                self.urls.append(attrs[key])

    def handle_endtag(self, tag):
        if tag == "script":
            self.reading = False

    def handle_data(self, data):
        if self.reading:
            self.study += data


class GuideTests(unittest.TestCase):
    def test_guide(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "guide.html"
            guide.export(target)
            with self.assertRaises(FileExistsError):
                guide.export(target)
            html = target.read_text(encoding="utf-8")
        self.assertTrue(all("<!--" + token + "-->" not in html
                            for token in ("CAMPUS", "DATA", "STYLE", "LOGIC")))
        ElementTree.parse(baseline.RESOURCES / "campus.svg")
        parser = OfflineDocument()
        parser.feed(html)
        self.assertFalse(parser.urls)
        self.assertIn("connect-src 'none'", parser.csp)
        self.assertTrue({"home", "tasks", "scoring", "results"}.issubset(parser.ids))
        doc = json.loads(parser.study)
        self.assertEqual(doc["version"], __version__)
        self.assertEqual(set(doc), {"version", "tasks", "categories", "workflows", "sites", "profiles",
                                    "conditions", "rules", "pilot", "overall", "interval"})
        self.assertEqual(len(doc["tasks"]), 500)
        self.assertEqual(len({t["brief"] for t in doc["tasks"]}), 500)
        self.assertEqual(len(doc["rules"]), 518)
        self.assertEqual(doc["conditions"], catalog.load("conditions.csv"))
        self.assertEqual(doc["pilot"], baseline.read())
        self.assertEqual([t["id"] for t in doc["tasks"]], [t["id"] for t in catalog.load("tasks.csv")])
        self.assertEqual({r["task"] for r in doc["pilot"]}, {t["id"] for t in doc["tasks"]})
        self.assertEqual(doc["overall"]["passed"], 145)


if __name__ == "__main__":
    unittest.main()
