"""Time application reads from a disposable index with synthetic vectors and metadata."""

import argparse
from contextlib import closing
from datetime import datetime, timedelta
from functools import cache
import hashlib
import json
import os
from pathlib import Path
import platform
import sqlite3
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns

import numpy as np


def unit_vectors(rng, count, dim):
    vectors = rng.standard_normal((count, dim), dtype=np.float32)
    return vectors / np.linalg.norm(vectors, axis=1)[:, None]


def populate(con, count, dim):
    rng = np.random.default_rng(117)
    date_slots = rng.permutation(count)
    start = datetime(2005, 1, 1)
    labels = [json.dumps([f"label {i}", f"label {(i + 5) % 180}"]) for i in range(180)]

    def photo(i, vector):
        taken = start + timedelta(seconds=int(date_slots[i]) * 630720000 // count)
        return (
            f"{i:036}", taken.isoformat() if i % 100 else "2002-01-01T00:00:00",
            "photo" if i % 25 else "video", "London" if i % 7 else "Paris",
            '["Ada"]' if i % 6 else "[]", "[]", labels[i % 180], vector.tobytes(),
            1 if i % 20 == 1 else None, 51.5 if i % 4 else None, -0.1 if i % 4 else None,
        )

    for start_row in range(0, count, 1000):
        vectors = unit_vectors(rng, min(count - start_row, 1000), dim)
        con.executemany("insert into photos(uuid,date,kind,place,persons,albums,labels,vec,quick,lat,lon) "
                        "values(?,?,?,?,?,?,?,?,?,?,?)", (photo(i, v) for i, v in enumerate(vectors, start_row)))
    for i in range(0, count, 25):
        con.executemany("insert into clips values(?,?,?,?)", (
            (f"{i:036}", "frame" if j < 5 else "sound", j * 3, v.tobytes())
            for j, v in enumerate(unit_vectors(rng, 6, dim))
        ))
    con.execute("insert into meta values('indexed', 'yes')")
    con.commit()


def install_fake_embeddings(dim):
    from photosearch import embed

    @cache
    def fake(phrase):
        seed = int.from_bytes(hashlib.sha256(phrase.encode()).digest()[:8], "big")
        return unit_vectors(np.random.default_rng(seed), 1, dim)[0]

    embed.embed_query = fake


def workloads(con):
    from photosearch import explore, places, search, store, stories, watch

    def vector_poll():
        uuids, matrix, _ = store.vectors(con)
        return len(uuids), uuids[0], uuids[-1], float(matrix[0, 0])

    return {
        "vector poll": lambda i: vector_poll(),
        "index progress": lambda i: watch.progress(con),
        "word search": lambda i: search.search(con, f"query {i}", 48),
        "one-day search": lambda i: search.search(con, f"query {i}", 48, after="2014-01-01", before="2014-01-02"),
        "one-year search": lambda i: search.search(con, f"query {i}", 48, after="2014-01-01", before="2015-01-01"),
        "person search": lambda i: search.search(con, f"query {i}", 48, person="Ada"),
        "story cover": lambda i: stories.cover(con, f"{2006 + i % 18}-01-01", f"{2006 + i % 18}-12-31"),
        "around": lambda i: explore.around(con, f"{i:036}"),
        "trips": lambda i: places.trips(con),
    }


def measure(operations, label, answers, repeats):
    samples = {}
    for name, run in operations.items():
        samples[name] = []
        for i in range(1, repeats + 1):
            run(i)  # populate application and SQLite caches outside the timings
        for i in range(1, repeats + 1):
            start = perf_counter_ns()
            result = run(i)
            samples[name].append((perf_counter_ns() - start) / 1e6)
            if answers.setdefault((name, i), result) != result:
                raise AssertionError(f"{label} changed {name}, input {i}")
    return samples


def plans(con):
    from photosearch.store import DATED

    queries = {
        "legacy vector poll stamp": "select count(*), max(rowid), count(quick) from photos",
        "placeholder dates": "select date from photos group by date having count(*) >= 50",
        "filtered search": "select uuid from photos where date >= '2014-01-01' and date < '2015-01-01' order by rowid",
        "trips": f"select date, lat, lon, geo from photos where {DATED} order by date, rowid",
    }
    for name, query in queries.items():
        print(f"  {name}: " + " | ".join(row[-1] for row in con.execute(f"explain query plan {query}")))


def used_pages(con):
    pages = con.execute("pragma page_count").fetchone()[0]
    free = con.execute("pragma freelist_count").fetchone()[0]
    page_size = con.execute("pragma page_size").fetchone()[0]
    return (pages - free) * page_size


def compare_indexes(con, operations, repeats):
    indexes = dict(con.execute("select name, sql from sqlite_schema where name in ('photos_quick', 'photos_date')"))
    assert len(indexes) == 2
    for name in indexes:
        con.execute(f"drop index {name}")
    baseline_bytes = used_pages(con)
    answers, samples = {}, {mode: {name: [] for name in operations} for mode in ("stock", "indexed")}
    for round_no, mode in enumerate(("stock", "indexed", "indexed", "stock")):
        if round_no == 1:
            start = perf_counter_ns()
            for sql in indexes.values():
                con.execute(sql)
            print(f"index build: {(perf_counter_ns() - start) / 1e6:.1f} ms, "
                  f"{(used_pages(con) - baseline_bytes) / 1024**2:.2f} MiB more in use")
        if round_no == 3:
            for name in indexes:
                con.execute(f"drop index {name}")
        con.execute("pragma wal_checkpoint(truncate)")
        if round_no < 2:
            print(f"{mode} plans")
            plans(con)
        for name, timings in measure(operations, mode, answers, repeats).items():
            samples[mode][name].extend(timings)
    print(f"{'Operation':<20} {'Stock, ms':>10} {'Indexed, ms':>12} {'Speedup':>9}")
    for name in operations:
        stock, indexed = (median(samples[mode][name]) for mode in ("stock", "indexed"))
        print(f"{name:<20} {stock:>10.3f} {indexed:>12.3f} {stock / indexed:>8.2f}x")


def measure_caches(con, count, dim, repeats):
    """Run the same workload in each checkout to compare cache reads and incremental updates."""
    from photosearch import search, store, videos

    def photo_ids(size):
        # Numeric IDs are assigned in insert order, so spread reads across the database.
        return [f"{i * count // min(size, count):036}" for i in range(min(size, count))]

    page_ids, export_ids = photo_ids(48), photo_ids(5000)
    a, b = (v.tobytes() for v in unit_vectors(np.random.default_rng(231), 2, dim))

    def vector_poll(i):
        uuids, matrix, _ = store.vectors(con)
        return len(uuids), uuids[0], float(matrix[0, 0])

    def clip_poll(i):
        uuids, _, _, _, matrix, _ = videos.clips(con)
        return len(uuids), uuids[0], float(matrix[0, 0])

    def update_batch(i):
        first = 1 + (i * 53) % max(1, count - 31)
        with con:
            return con.execute("update photos set vec=case when vec=? then ? else ? end where rowid between ? and ?",
                               (a, b, a, first, first + 31)).rowcount

    operations = {
        "vector poll": vector_poll,
        "clip poll": clip_poll,
        "photo info (48)": lambda i: store.photo_info(con, page_ids),
        "photo info (5,000)": lambda i: store.photo_info(con, export_ids),
        "word search": lambda i: search.search(con, f"query {i}", 48),
        "32 vector updates": update_batch,
    }
    answers = {}
    samples = measure(operations, "caches", answers, repeats)
    for name, times in samples.items():
        print(f"{name:<20} {median(times):>8.3f} ms")
    # Lets runs in different checkouts verify result and ranking parity.
    digest = hashlib.sha256(json.dumps(sorted(answers.items()), sort_keys=True).encode()).hexdigest()
    print(f"Result SHA-256: {digest}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=17_000)
    parser.add_argument("--repeats", type=int, default=5, help="timed inputs per workload per round")
    parser.add_argument("--caches", action="store_true", help="time cache reads and 32 vector updates in this checkout")
    args = parser.parse_args()
    if not 2 <= args.repeats < args.rows:
        parser.error("--repeats must be at least 2 and smaller than --rows")
    with TemporaryDirectory(prefix="photosearch-perf-") as temp:
        os.environ["PHOTOSEARCH_DATA"] = temp
        os.environ["PHOTOSEARCH_REGISTRY"] = str(Path(temp) / "registry.json")
        from photosearch import config, store

        install_fake_embeddings(config.DIM)
        print(f"{args.rows:,} assets, {platform.system()} {platform.machine()}, "
              f"SQLite {sqlite3.sqlite_version}, NumPy {np.__version__}")
        with closing(store.db()) as con:
            populate(con, args.rows, config.DIM)
            if args.caches:
                measure_caches(con, args.rows, config.DIM, args.repeats)
            else:
                compare_indexes(con, workloads(con), args.repeats)


if __name__ == "__main__":
    main()
