"""Build the self-contained Chinese guide using the checked public release only."""

import csv
import json

from . import __version__, baseline, catalog
from .baseline import RESOURCES
from .bundle import digest, require

BRIEFS = RESOURCES / "briefs.zh.csv"
BRIEF_SHA256 = "a54c85ba05f17b76c83fada79e8767b208169db87bdb45aa4cf12bc2c57c5f62"


def payload():
    tasks = catalog.tasks_with_labels()
    require(digest(BRIEFS) == BRIEF_SHA256, "The task guide has changed")
    with BRIEFS.open(encoding="utf-8", newline="") as stream:
        notes = list(csv.DictReader(stream))
    require([r["id"] for r in notes] == [t["id"] for t in tasks], "Task guide ID mismatch")
    require(len({r["brief_zh"] for r in notes}) == len(tasks), "Duplicate task notes")
    for i, (t, note) in enumerate(zip(tasks, notes), 1):
        require(note["brief_zh"].endswith("。"), "Missing task description")
        t.update(brief=note["brief_zh"], number=i)
    cases = baseline.read()
    overview = baseline.aggregate(cases)
    return {
        "version": __version__,
        "tasks": tasks,
        "categories": catalog.load("categories.csv"),
        "workflows": catalog.load("workflows.csv"),
        "sites": catalog.load("hospitals.csv"),
        "profiles": catalog.AXES,
        "conditions": catalog.load("conditions.csv"),
        "rules": catalog.by_id("rubrics.jsonl", "rule"),
        "pilot": cases,
        "overall": overview,
        "interval": baseline.interval(cases),
    }


def render():
    def resource(name):
        return (RESOURCES / name).read_text(encoding="utf-8").replace("\r\n", "\n")

    text = resource("guide.html")
    for name, asset in [("STYLE", "guide.css"), ("CAMPUS", "campus.svg"), ("LOGIC", "guide.js")]:
        token = "<!--" + name + "-->"
        require(text.count(token) == 1, "Missing template marker")
        text = text.replace(token, resource(asset))
    data = json.dumps(payload(), ensure_ascii=False, separators=(",", ":"))
    return text.replace("<!--DATA-->", data.replace("<", r"\u003c"))


def export(path):
    document = render()
    with path.open("x", encoding="utf-8", newline="\n") as f:
        f.write(document)
