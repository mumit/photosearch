"""Run PYTHONPATH=src uv run python experiments/performance/search_hot_path.py [size].

Pass the path to this script when benchmarking a checkout that predates it. Only a
disposable index is used. The timed queries reuse loaded vectors, clips, and labels.
"""
from argparse import ArgumentParser
from contextlib import closing
from hashlib import sha256
import os
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

import numpy as np


def run(size, repeats):
    from photosearch import config, embed, search, store, videos, why

    rng = np.random.default_rng(117)

    def unit(count):
        vectors = rng.standard_normal((count, config.DIM), dtype=np.float32)
        vectors /= np.linalg.norm(vectors, axis=1)[:, None]
        return vectors

    matrix = unit(size)
    queries = unit(8)
    labels = unit(search.HUB_WORDS)
    words = videos.SOUND_BASE + search.INTERESTING + search.BORING
    other_words = dict(zip(words, unit(len(words))))
    uuids = [f"asset-{i:06d}" for i in range(size)]
    photo_index = uuids, matrix, {u: i for i, u in enumerate(uuids)}
    search.vectors = lambda con: photo_index
    embed.embed_query = other_words.__getitem__
    why.vocab = lambda con: ([], labels)
    only = {uuids[i] for i in rng.choice(size, size=size // 20, replace=False)}

    with closing(store.db()) as con:
        with con:
            con.executemany("insert into photos(uuid, date, kind, persons) values(?,?,?,?)", (
                (u, f"{2000 + i % 19}-01-01", "photo" if i % 25 else "video", '["Ada"]' if i % 6 else '[]')
                for i, u in enumerate(uuids)
            ))
            for u in uuids[::25]:
                timeline = [("frame", t) for t in range(0, 54, 3)] + [("sound", t) for t in range(0, 54, 10)]
                con.executemany("insert into clips values(?,?,?,?)", (
                    (u, kind, t, v.tobytes()) for (kind, t), v in zip(timeline, unit(len(timeline)))
                ))
        search.hub_penalty(con)
        search.interest(con)
        started = perf_counter()
        if hasattr(videos, "_clip_index"):
            clip_index = videos._clip_index(con)
            videos._clip_index = lambda con: clip_index
        else:
            clips = videos.clips(con)
            videos.clips = lambda con: clips
        print("clips, first load", round((perf_counter() - started) * 1000, 2), "ms")
        if hasattr(videos, "_nearest_frames"):
            timings = []
            for _ in range(repeats):
                started = perf_counter()
                videos._nearest_frames(clip_index.starts, clip_index.sound, clip_index.seconds)
                timings.append((perf_counter() - started) * 1000)
            print("closest-frame lookups during load", round(median(timings), 2), "ms")

        def rank(q, k=48, **filters):
            return search.rank_candidates(con, q, k, sounds=True, words=True, **filters)

        workloads = {
            "video moments": lambda q: videos.moments(con, q),
            "first page": rank,
            "date range": lambda q: rank(q, after="2014-01-01", before="2015-01-01"),
            "collection": lambda q: rank(q, only=only),
            "all candidates": lambda q: rank(q, k=None),
            "filters only": lambda q: search.best_candidates(con, 48, person="Ada"),
        }
        print(f"{size:,} items, {len(uuids[::25]):,} videos, NumPy {np.__version__}")
        for name, operation in workloads.items():
            operation(queries[0])
            times, digest = [], sha256()
            for iteration in range(repeats):
                for q in queries:
                    started = perf_counter()
                    result = operation(q)
                    times.append((perf_counter() - started) * 1000)
                    if iteration == 0:
                        digest.update(repr(result).encode())
                    del result
            print(f"{name:17s} {median(times):8.3f} ms  {digest.hexdigest()}")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("size", type=int, nargs="?", default=17000)
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="photosearch-search-bench-") as directory:
        os.environ["PHOTOSEARCH_DATA"] = directory
        os.environ["PHOTOSEARCH_REGISTRY"] = str(Path(directory) / "registry.json")
        run(args.size, args.repeats)
