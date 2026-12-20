"""Audit and summarize the fixed, one-condition-per-task DeepSeek pilot.

The scores are recorded verdicts. The public observations let readers verify
joins, sums and failure accounting. They cannot rerun the private verifiers.
"""

from collections import Counter, defaultdict
import csv
import hashlib
import json
from pathlib import Path
import random

from .bundle import digest, require
from .catalog import by_id, load

RESOURCES = Path(__file__).parent / "resources"
LEDGER = RESOURCES / "deepseek-flash-500.csv"
SHA256 = "1734217b377a4532ba7292f637628f511a67bad859d2c987e268940bfc0c5072"
# The 100 web cases were frozen before extending the study to the remaining tasks.
FIRST_100 = "fb4159c69e5fa1925ce7223c645eeef55d159a6dd115750c9875964ff7a08f42"
SEED = "his-hub/deepseek-flash/one-condition-for-each-remaining-task/v1/20261220"
FIELDS = (
    "ordinal task position site surface backend_group block kind route status score "
    "progress_points safety reason requests checks reached_second_role truncated reasoning_only "
    "recovered_start replayed_response separate_verifier caption_fix extra_updates"
).split()
FLAGS = FIELDS[FIELDS.index("reached_second_role"):]
REASONS = {
    "scored": {"pass", "partial", "zero", "at_step_cap", "safety"},
    "model_invalid_action": {"length", "bad_action", "bad_key", "empty", "safety"},
    "model_timeout": {"model_timeout"},
    "model_step_budget": {"model_step_budget"},
}
AXES = (
    "block", "surface", "backend_group", "route", "kind", "difficulty", "category",
    "workflow", "deployment", "site", "role_mode", "status", "safety", "reason",
)


def _pin(items):
    data = json.dumps(items, ensure_ascii=False, separators=(",", ":")).encode()
    return hashlib.sha256(data).hexdigest()


def reproduce_schedule(first, schedule):
    """Preserve the original 100-web prefix, then draw by deployment, site and unit."""
    require(len(first) == 100 and _pin([r["unit"] for r in first]) == FIRST_100,
            "The original web pilot prefix has changed")
    taken = {r["task"] for r in first}
    pool = defaultdict(list)
    for condition in schedule:
        if condition["task"] not in taken:
            pool[condition["task"]].append(condition)
    units = []
    for task, options in sorted(pool.items()):
        for key, level in (("deployment", "deployment"), ("site", "site"), ("unit", "condition")):
            values = sorted({c[key] for c in options})
            chosen = min(values, key=lambda v: _pin([SEED, task, level, v]))
            options = [c for c in options if c[key] == chosen]
        require(len(options) == 1, "Condition IDs must be unique")
        units.append(options[0]["unit"])
    return [r["unit"] for r in first] + sorted(units, key=lambda u: _pin([SEED, "order", u]))


def validate(rows):
    """Join by public schedule position and task ID. Check the recorded pilot conventions."""
    tasks = by_id("tasks.csv")
    schedule = by_id("conditions.csv", "position")
    rubrics = by_id("rubrics.jsonl", "rule")
    require(len(rows) == len(tasks) == 500 and {x["task"] for x in rows} == set(tasks),
            "Expected one result per original task")
    joined = []
    for i, row in enumerate(rows, 1):
        def check(ok, msg):
            require(ok, f"Pilot #{i} · {msg}")

        check(list(row) == FIELDS and all(row.values()), "Missing or unexpected field")
        r = dict(row)
        check(r["ordinal"] == str(i) and r["block"] == ("prior" if i <= 100 else "new"), "Block")
        c = schedule.get(r["position"])
        check(c and all(c[k] == r[k] for k in ("task", "site", "surface", "backend_group")),
              "Condition mismatch")
        task = tasks[r["task"]]
        rule = rubrics[c["rule"]]
        check(r["kind"] in {"read", "write"} and r["route"] in {"web", "desktop", "field", "stockflow"},
              "Unknown trial type")
        check(r["reason"] in REASONS.get(r["status"], ()), "Unsupported status or reason")
        check(r["safety"] in {"intact", "violated", "unknown"}, "Safety flag")
        check(all(r[k] in {"0", "1"} for k in [*FLAGS, "score"]), "Expected binary flags")
        for k in ["ordinal", "position", "score", "requests", "progress_points", *FLAGS]:
            r[k] = int(r[k])
        check(1 <= r["requests"] <= 100, "Request count")
        check(not r["reached_second_role"] or c["role_mode"] == "two_stage", "Role transition")
        check(r["reasoning_only"] <= r["truncated"] and (r["reason"] != "length" or r["truncated"]),
              "Inconsistent token limit flags")
        check((r["reason"] == "safety") == (r["safety"] == "violated"), "Safety veto")
        check(not r["extra_updates"] or r["safety"] == "violated", "Extra updates")
        flags = r["checks"]
        check((flags == "?") == (r["safety"] == "unknown"), "Evidence availability")
        subtotal = None
        if flags == "?":
            check(r["route"] == "desktop" and r["status"] != "scored", "Unobserved desktop case")
        else:
            parts = rule["checkpoints"]
            check(len(flags) == len(parts) and set(flags) <= {"Y", "N"}, "Invalid checkpoint map")
            met = {p["key"] for p, flag in zip(parts, flags) if flag == "Y"}
            check(all(set(p["requires"]) <= met for p in parts if p["key"] in met),
                  "Missing prerequisite")
            subtotal = sum(p["points"] for p in parts if p["key"] in met)
        # A model-side stop can have observations, even a full subtotal, with no awarded progress.
        eligible = r["status"] == "scored" and r["safety"] == "intact"
        check(r["progress_points"] == (subtotal if eligible else 0), "Inconsistent progress")
        check(r["score"] == int(r["reason"] == "pass"), "Verdict and reason disagree")
        check(not r["score"] or r["progress_points"] == 100, "Unexpected pass in this pilot")
        r.update(subtotal=subtotal, role_mode=c["role_mode"], deployment=c["deployment"],
                 category=task["category"], workflow=task["workflow"], difficulty=task["difficulty"])
        joined.append(r)
    assignments = [schedule[r["position"]] for r in rows]
    require(reproduce_schedule(assignments[:100], schedule.values()) == [x["unit"] for x in assignments],
            "Pilot order or allocation differs from the prespecified draw")
    return joined


def read():
    require(digest(LEDGER) == SHA256, "The published DeepSeek pilot ledger has changed")
    with LEDGER.open(encoding="utf-8", newline="") as stream:
        return validate(list(csv.DictReader(stream)))


def aggregate(rows):
    n = len(rows)
    passed = sum(x["score"] for x in rows)
    return {
        "tasks": n,
        "passed": passed,
        "strict": passed / n,
        "progress": sum(r["progress_points"] for r in rows) / n,
        "requests": sum(r["requests"] for r in rows),
        "vetoes": sum(r["safety"] == "violated" for r in rows),
        "unknown_safety": sum(r["safety"] == "unknown" for r in rows),
    }


def interval(rows):
    """Fixed sample and selected settings. No model or hospital resampling."""
    scores = [x["score"] for x in sorted(rows, key=lambda r: r["task"])]
    n = len(scores)
    rng = random.Random(4176)
    draws = sorted(sum(rng.choices(scores, k=n)) / n for _ in range(10_000))
    return [draws[250], draws[9750]]


def summarize():
    rows = read()
    groups = {}
    for axis in AXES:
        groups_for_axis = defaultdict(list)
        for row in rows:
            groups_for_axis[row[axis]].append(row)
        groups[axis] = {k: aggregate(v) for k, v in sorted(groups_for_axis.items())}
    observed = "".join(r["checks"] for r in rows if r["checks"] != "?")
    return {
        "model": "deepseek-flash",
        "scope": "Preliminary cloud pilot, one selected condition per task, equal task weight",
        "full_schedule": False,
        "available_conditions": len(load("conditions.csv")),
        "sha256": SHA256,
        "selection": {"prefix_sha256": FIRST_100, "tail_seed": SEED, "order_verified": True},
        "overall": aggregate(rows),
        "task_bootstrap_95": interval(rows),
        "checkpoint_counts": dict(Counter(observed)),
        "flags": {k: sum(r[k] for r in rows) for k in FLAGS},
        "without_handling_exceptions": aggregate([
            r for r in rows if not (r["replayed_response"] or r["separate_verifier"] or r["caption_fix"])
        ]),
        "groups": groups,
    }
