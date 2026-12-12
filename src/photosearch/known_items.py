"""Evaluate searches for an exact indexed item or a moment within a video."""
import json, math
from collections import defaultdict
from contextlib import closing
from itertools import combinations
from pathlib import Path
from statistics import median

from .search import search
from .store import db, photo_info


def read_records(path):
    records = json.loads(Path(path).read_text())
    if not isinstance(records, list) or not records or any(not isinstance(r, dict) for r in records):
        raise ValueError(f"{path}: expected a nonempty JSON array of objects")
    return records


def required_text(record, key):
    value = record.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"expected nonempty text for {key}")
    return value.strip()


def nonnegative(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def load_tasks(path, con):
    tasks = {}
    for record in read_records(path):
        task = required_text(record, "id")
        if task in tasks:
            raise ValueError(f"duplicate task {task!r}")
        query = required_text(record, "query")
        uuid = required_text(record, "uuid")
        moment = record.get("moment")
        if moment is not None and (not isinstance(moment, list) or len(moment) != 2
                                   or not all(nonnegative(t) for t in moment) or moment[0] > moment[1]):
            raise ValueError(f"{task}: moment must be [start, end] in seconds")
        tasks[task] = dict(query=query, uuid=uuid, moment=moment)
    info = photo_info(con, [t["uuid"] for t in tasks.values()])
    for task, goal in tasks.items():
        item = info.get(goal["uuid"])
        if item is None:
            raise ValueError(f"{task}: target {goal['uuid']!r} is missing from the index")
        if goal["moment"] is not None and item["kind"] != "video":
            raise ValueError(f"{task}: only videos have a target moment")
    return tasks


def rank_tasks(con, tasks, depth):
    rows = {}
    for task, goal in tasks.items():
        moment = goal["moment"]
        results = search(con, goal["query"], depth)
        match = next(((rank, r.get("at", 0)) for rank, r in enumerate(results, 1) if r["uuid"] == goal["uuid"]),
                     None)
        item_rank, seconds = match or (None, None)
        hit = item_rank is not None and (moment is None or moment[0] <= seconds <= moment[1])
        rows[task] = dict(rank=item_rank if hit else None, item_rank=item_rank,
                          result_seconds=seconds if moment is not None else None)
    return rows


def load_trials(path, tasks, depth):
    tools = defaultdict(dict)
    for r in read_records(path):
        participant, task, tool = (required_text(r, key) for key in ("participant", "task", "tool"))
        key = (participant, task)
        if task not in tasks:
            raise ValueError(f"unknown task {task!r} in trial")
        if key in tools[tool]:
            raise ValueError(f"duplicate trial for {participant!r}, {task!r}, {tool!r}")
        rank, opened, elapsed, reforms = (r.get(k) for k in ("rank", "opened", "elapsed_seconds", "reformulations"))
        if "rank" not in r or (rank is not None and (type(rank) is not int or not 1 <= rank <= depth)):
            raise ValueError(f"{participant}, {task}, {tool}: rank must be null or an integer from 1 to {depth}")
        if type(opened) is not bool or not nonnegative(elapsed) or type(reforms) is not int or reforms < 0:
            raise ValueError(f"{participant}, {task}, {tool}: expected opened, elapsed_seconds and reformulations")
        tools[tool][key] = dict(rank=rank, opened=opened, elapsed_seconds=elapsed, reformulations=reforms)
    return tools


def rank_summary(rows):
    hits = sum(row["rank"] is not None and row["rank"] <= 10 for row in rows)
    return {"tasks": len(rows), "hits_at_10": hits, "success_at_10": hits / len(rows) if rows else None}


def trial_summary(rows):
    opened = [r["elapsed_seconds"] for r in rows if r["opened"]]
    return dict(rank_summary(rows), opened=len(opened), median_seconds_to_open=median(opened) if opened else None,
                median_reformulations=median([r["reformulations"] for r in rows]) if rows else None)


def compare_trials(tools):
    matched = []
    for (name_a, a), (name_b, b) in combinations(sorted(tools.items()), 2):
        shared = sorted(a.keys() & b.keys())
        both_open = [b[k]["elapsed_seconds"] - a[k]["elapsed_seconds"] for k in shared
                     if a[k]["opened"] and b[k]["opened"]]
        matched.append(dict(a=name_a, b=name_b, pairs=len(shared), opened_in_both=len(both_open),
                            summary_a=trial_summary([a[k] for k in shared]),
                            summary_b=trial_summary([b[k] for k in shared]),
                            median_seconds_difference_b_minus_a=median(both_open) if both_open else None))
    return dict(tools={tool: trial_summary(list(rows.values())) for tool, rows in sorted(tools.items())},
                matched=matched)


def report(tasks_path, trials_path=None, depth=24):
    if depth < 10:
        raise ValueError("known-item rank depth must be at least 10")
    with closing(db()) as con:
        tasks = load_tasks(tasks_path, con)
        trials = load_trials(trials_path, tasks, depth) if trials_path else None
        ranked = rank_tasks(con, tasks, depth)
    return dict(depth=depth, photosearch=dict(rank_summary(list(ranked.values())), tasks_by_id=ranked),
                trials=compare_trials(trials) if trials is not None else None)
