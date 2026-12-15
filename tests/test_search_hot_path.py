import numpy as np

from photosearch import config, embed, search, store, videos, why


def dense_moments(clips, q, sounds):
    uuids, starts, sound, seconds, vectors, base = clips
    scores = vectors @ q
    scores = np.where(sound, scores - base + videos.SOUND_AT, scores) if sounds else np.where(sound, -np.inf, scores)
    results = {}
    for uuid, a, b in zip(uuids, starts, [*starts[1:], len(scores)]):
        best = a + int(np.argmax(scores[a:b]))
        frames = [i for i in range(a, b) if not sound[i]]
        mid = seconds[best] + (videos.SOUND_WIN / 2 if sound[best] else 0)
        frame = int(seconds[min(frames, key=lambda i: abs(seconds[i] - mid))]) if frames else None
        results[uuid] = (float(scores[best]), float(seconds[best]), bool(sound[best]), frame)
    return results


def dense_rank(con, q, uuids, moments, words):
    _, all_vectors, pos = store.vectors(con)
    scores = all_vectors[[pos[u] for u in uuids]] @ q
    if words:
        penalty = search.hub_penalty(con)
        scores -= np.array([penalty.get(u, 0.0) for u in uuids], np.float32)
    annotations = {}
    for i, uuid in enumerate(uuids):
        if uuid in moments:
            score, seconds, heard, frame = moments[uuid]
            if score > scores[i]:
                scores[i] = score
                if seconds or heard:
                    annotations[uuid] = dict(at=seconds, heard=heard, frame=frame)
    return [search.Candidate(uuids[i], float(scores[i]), annotations.get(uuids[i])) for i in np.argsort(-scores)]


def test_word_and_example_ranks_equal_the_dense_calculation(con, monkeypatch):
    rng = np.random.default_rng(31)
    size = 1024
    uuids = [f"asset-{n:04d}" for n in rng.permutation(size)]
    vectors = rng.standard_normal((size, config.DIM), dtype=np.float32)
    vectors /= np.linalg.norm(vectors, axis=1)[:, None]
    vectors[5:8] = vectors[4]
    labels = vectors[:search.HUB_WORDS]
    monkeypatch.setattr(why, "vocab", lambda con: ([], labels))
    with con:
        con.execute("delete from clips")
        con.execute("delete from photos")
        con.executemany("insert into photos(uuid,date,kind,vec) values(?,?,?,?)", (
            (uuid, "2024-02-01" if i % 2 else "2025-01-01", "photo" if i % 5 else "video", vec.tobytes())
            for i, (uuid, vec) in enumerate(zip(uuids, vectors))
        ))
        con.executemany("insert into clips values(?,?,?,?)", (
            (uuid, kind, seconds, vectors[(i + seconds) % size].tobytes())
            for i, uuid in enumerate(uuids) if i % 5 == 0
            for kind, seconds in [("frame", 0), ("frame", 3), ("frame", 6), ("sound", 0), ("sound", 10)]
        ))
    q = vectors[4]
    only = set(uuids[::3]) | {"absent"}
    for words in (False, True):
        expected_moments = dense_moments(videos.clips(con), q, sounds=words)
        assert videos.moments(con, q, sounds=words) == expected_moments
        for filters, keep, moments in (
            ({}, uuids, expected_moments),
            ({"after": "2025-01-01"}, uuids[::2], expected_moments),
            ({"only": only}, uuids[::3], expected_moments),
            ({"before": "2025-01-01", "kind": "photo"}, [u for i, u in enumerate(uuids) if i % 2 and i % 5], {}),
        ):
            expected = dense_rank(con, q, keep, moments, words)
            for k in (None, 0, 24, -2):
                assert search.rank_candidates(con, q, k, sounds=words, words=words, **filters) == expected[:k]


def test_first_frame_and_sound_midpoint_ties_keep_their_times(con, monkeypatch):
    q = np.zeros(config.DIM, np.float32)
    q[0] = 1
    monkeypatch.setattr(embed, "embed_query", lambda _: np.zeros_like(q))
    with con:
        con.execute("delete from clips")
        assert videos.moments(con, q) == {}
        for uuid in ("both", "sound-only", "frame-only"):
            con.execute("insert into photos(uuid,kind,vec) values(?,?,?)", (uuid, "video", q.tobytes()))
        con.executemany("insert into clips values(?,?,?,?)", (
            (uuid, kind, t, q.tobytes())
            for uuid, kind, t in [("both", "frame", 2), ("both", "frame", 8), ("both", "sound", 0),
                                  ("sound-only", "sound", 10), ("frame-only", "frame", 4), ("absent", "sound", 0)]
        ))
    silence = videos.moments(con, q, sounds=False)
    assert silence == {"both": (1.0, 2.0, False, 2), "frame-only": (1.0, 4.0, False, 4),
                       "sound-only": (-np.inf, 10.0, True, None)}
    audible = videos.moments(con, q)
    assert audible == dense_moments(videos.clips(con), q, sounds=True)
    assert audible["both"][1:] == (0.0, True, 2)


def test_partial_selection_matches_full_sort_with_and_without_ties():
    rng = np.random.default_rng(345)
    scores = rng.permutation(2048).astype(np.float32)
    for ties in ([], [2047, 2046], [2024, 2023], [200, 201]):
        test_scores = scores.copy()
        if ties:
            test_scores[test_scores == ties[0]] = ties[1]
        assert np.array_equal(search._top_indices(test_scores, 24), np.argsort(-test_scores)[:24])
