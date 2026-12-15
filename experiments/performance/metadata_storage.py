"""Run PYTHONPATH=src uv run python experiments/performance/metadata_storage.py --rows 100000.

Compare metadata reads across disposable SQLite layouts with synthetic names,
places and 3 KiB vectors. The split layout is an experiment, without any migration.
"""
import argparse
from contextlib import closing, ExitStack
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import random
import sqlite3
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from measure import used_pages


NARROW = "create index photos_people_places on photos(persons,place,uuid)"
WIDE = "create index photos_browse on photos(persons,place,kind,date,uuid)"
VIDEO = "create index photos_video on photos(uuid) where kind='video'"
LAYOUTS = {"stock": (), "narrow": (NARROW,), "wide": (WIDE,), "narrow+video": (NARROW, VIDEO), "split": ()}
PERSON = "exists (select 1 from json_each(persons) where instr(unicode_fold(value), 'name 20') > 0)"
PLACE = "instr(unicode_fold(place), 'montréal') > 0"
DATE = "date >= '2014-01-01' and date < '2015-01-01'"


def populate(con, count, layout):
    split = layout == "split"
    for name in ("photos_people_places", "photos_video"):
        con.execute(f"drop index if exists {name}")
    if split:
        con.execute("alter table photos drop column vec")
        con.execute("create table vectors(uuid text primary key, vec blob)")
    for statement in LAYOUTS[layout]:
        con.execute(statement)

    ids = [f"{i:036}" for i in range(count)]
    start, rng = datetime(2005, 1, 1), random.Random(1703)

    def photo(i, u):
        taken = start + timedelta(seconds=rng.randrange(630720000))
        return (u, taken.isoformat(), "photo" if i % 25 else "video",
                "Portland, Oregon, USA" if i % 7 else "Montréal, QC, Canada",
                json.dumps([f"Name {i % 31}", f"Person {i % 207}"]) if i % 3 == 0 else "[]",
                '["sky","water","summer","cloud"]', f"/test/{u}/file.jpg")

    with con:
        columns = "uuid,date,kind,place,persons,labels,src" + ("" if split else ",vec")
        values = "?,?,?,?,?,?,?" + ("" if split else ",zeroblob(3072)")
        con.executemany(f"insert into photos({columns}) values({values})", (photo(i, u) for i, u in enumerate(ids)))
        if split:
            con.execute("insert into vectors select uuid, zeroblob(3072) from photos order by rowid")
        con.executemany("insert into videos_done values(?,1,1,?,?)", (
            (u, None if i % 4 else "synthetic decoder error", "2025-01-01") for i, u in enumerate(ids[::25]) if i % 3
        ))
        con.execute("insert into meta values('indexed', 'yes')")
    con.execute("pragma wal_checkpoint(truncate)")


class NamesSource:
    def __init__(self, con, distinct):
        self.con = con
        self.sql = "select distinct persons from photos" if distinct else "select persons from photos"

    def execute(self, sql):
        # All layouts run the same masking code. Substitute the name read from before or after the change.
        assert sql.removeprefix("select ").removeprefix("distinct ") == "persons from photos"
        return self.con.execute(self.sql)


def operations(con, layout, positions):
    from photosearch import smartbox, store, watch

    def filter_rows(clause, dates=False):
        ordered = layout == "stock" or dates
        sql = f"select uuid from photos where {clause}" + (" order by rowid" if ordered else "")
        rows = [positions[u] for (u,) in con.execute(sql)]
        if not ordered:
            rows.sort()
        return rows

    return {
        "person filter": lambda: filter_rows(PERSON),
        "place filter": lambda: filter_rows(PLACE),
        "person + date": lambda: filter_rows(f"{PERSON} and {DATE}", dates=True),
        "name masking": lambda: smartbox.mask(NamesSource(con, layout != "stock"), "Name 20 and Person 1 in Montréal"),
        "video counts": lambda: store.video_counts(con),
        "index progress": lambda: watch.progress(con),
        "vector read": lambda: con.execute("select uuid, vec from " + ("vectors" if layout == "split" else "photos")).fetchall(),
    }


def compare(connections, rows, repeats):
    positions = {f"{i:036}": i for i in range(rows)}
    workloads = {mode: operations(con, mode, positions) for mode, con in connections.items()}
    zero_vector = bytes(3072)
    for name in workloads["stock"]:
        times = {mode: [] for mode in workloads}
        expected = workloads["stock"][name]() if name != "vector read" else None
        for i in range(repeats + 1):
            for mode in list(workloads)[::1 if i % 2 else -1]:
                start = perf_counter_ns()
                result = workloads[mode][name]()
                elapsed = (perf_counter_ns() - start) / 1e6
                if expected is not None:
                    assert result == expected, (name, mode)
                else:
                    assert len(result) == rows and all(v == zero_vector and positions[u] == j
                                                       for j, (u, v) in enumerate(result)), mode
                if i:
                    times[mode].append(elapsed)
                del result
        print(f"{name:17}" + "".join(f" {median(samples):12.2f}" for samples in times.values()))


def show_plans(con):
    from photosearch import store

    video_query = []
    con.set_trace_callback(video_query.append)
    try:
        store.video_counts(con)
    finally:
        con.set_trace_callback(None)
    for name, statement in (
        ("person filter", f"select uuid from photos where {PERSON}"),
        ("place filter", f"select uuid from photos where {PLACE}"),
        ("person + date", f"select uuid from photos where {PERSON} and {DATE} order by rowid"),
        ("name masking", "select distinct persons from photos"),
        ("video counts", video_query[0]),
    ):
        plan = " | ".join(r[-1] for r in con.execute("explain query plan " + statement))
        print(f"  {name}: {plan}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=17_000)
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args()
    if args.rows < 1 or args.repeats < 1:
        parser.error("--rows and --repeats must be positive")
    with TemporaryDirectory(prefix="photosearch-metadata-") as temp, ExitStack() as stack:
        os.environ["PHOTOSEARCH_DATA"] = temp
        os.environ["PHOTOSEARCH_REGISTRY"] = str(Path(temp) / "registry.json")
        from photosearch import store, videos

        videos.ffmpeg_available = lambda: True

        connections, build, disk = {}, {}, {}
        for mode in LAYOUTS:
            con = connections[mode] = stack.enter_context(closing(store.db(Path(temp) / f"{mode}.sqlite")))
            start = perf_counter_ns()
            populate(con, args.rows, mode)
            build[mode] = (perf_counter_ns() - start) / 1e9
            disk[mode] = used_pages(con) / 2**20
        print(f"{args.rows:,} synthetic assets, SQLite {sqlite3.sqlite_version}")
        print(f"{'Operation':17}" + "".join(f" {mode:>12}" for mode in LAYOUTS))
        print(f"{'Populate, s':17}" + "".join(f" {elapsed:12.2f}" for elapsed in build.values()))
        print(f"{'Index, MiB':17}" + "".join(f" {size:12.2f}" for size in disk.values()))
        compare(connections, args.rows, args.repeats)
        print("narrow+video query plans")
        show_plans(connections["narrow+video"])
        with connections["stock"] as existing:
            started = perf_counter_ns()
            existing.execute(NARROW)
            existing.execute(VIDEO)
            existing.execute("pragma wal_checkpoint(truncate)")
            print(f"Add narrow+video to existing index: {(perf_counter_ns() - started) / 1e6:.1f} ms")


if __name__ == "__main__":
    main()
