"""Existing and new indexes use compact SQLite indexes without changing feature results."""

from contextlib import closing
import sqlite3

import numpy as np

from photosearch import config, dates, explore, recreate, search, store, stories


def test_migrates_an_index_from_before_quick_vectors(tmp_path):
    path = tmp_path / "legacy.sqlite"
    with closing(sqlite3.connect(path)) as legacy, legacy:
        legacy.execute("create table photos(uuid text primary key, date text, kind text, title text, place text, "
                       "persons text, albums text, labels text, src text, vec blob)")
        legacy.execute("insert into photos(uuid, date, vec) values('legacy', '2014-04-03T12:00:00', ?)", (b"vector",))
    for _ in range(2):
        with closing(store.db(path)) as con:
            assert con.execute("select rowid, uuid, date, vec, quick from photos").fetchall() == [
                (1, "legacy", "2014-04-03T12:00:00", b"vector", None)
            ]
            assert [r[2] for r in con.execute("pragma index_info(photos_quick)")] == ["quick"]
            assert [r[2] for r in con.execute("pragma index_info(photos_date)")] == ["date"]
    with closing(store.db(path)) as con:
        revision = store.metadata_revision(con)
        with closing(sqlite3.connect(path)) as writer, writer:
            writer.execute("update photos set date='2015-04-03T12:00:00' where uuid='legacy'")
        assert store.metadata_revision(con) != revision


def test_lookup_plans_for_new_index(tmp_path):
    with closing(store.db(tmp_path / "new.sqlite")) as con:
        queries = [
            ("select count(*), max(rowid), count(quick) from photos", "COVERING INDEX photos_quick"),
            ("select date from photos group by date having count(*) >= 50", "COVERING INDEX photos_date"),
            ("select uuid from photos where date >= '2014' and date < '2015' order by rowid", "INDEX photos_date"),
        ]
        for query, expected in queries:
            assert any(expected in row[-1] for row in con.execute("explain query plan " + query))


def test_filtered_ranking_and_interactive_picks_keep_their_order(tmp_path, monkeypatch):
    path = tmp_path / "ties.sqlite"
    vector = np.zeros(config.DIM, np.float32)
    vector[0] = 1
    rows = [
        ("original", "2001-01-01T12:00:00"),
        ("first", "2014-04-03T12:00:00"),
        ("second", "2014-04-01T12:00:00"),
        ("third", "2014-04-01T12:00:00"),
    ]
    interest = lambda con: np.ones(len(rows))
    monkeypatch.setattr(search, "interest", interest)
    monkeypatch.setattr(stories, "interest", interest)
    monkeypatch.setattr(explore, "interest", interest)
    # Sampling a fixed slot exposes differences in the order of the eligible pool.
    monkeypatch.setattr(explore.random, "sample", lambda pool, n: pool[:n])
    with closing(store.db(path)) as con, con:
        con.executemany("insert into photos(uuid,date,kind,persons,vec) values(?,?,'photo','[\"Ada\"]',?)",
                        ((u, d, vector.tobytes()) for u, d in rows))
        filters = dict(kind="photo", after="2014-04-01", before="2014-04-04")
        assert search.filtered(con, **filters)[0] == ["first", "second", "third"]
        assert [p.uuid for p in search.rank_candidates(con, vector, **filters)] == ["first", "second", "third"]
        assert [p.uuid for p in search.best_candidates(con, **filters)] == ["first", "second", "third"]
        assert stories.cover(con, "2014-04-01", "2014-04-03") == "first"
        assert [r[0] for r in stories.span_photos(con, "2014-04-01", "2014-04-03")] == ["second", "third", "first"]
        assert recreate.new_shot(con, "original", "Ada", "2014-04-01", set()) == ("first", 1.0)
        assert [p["uuid"] for p in explore.rediscover(con, n=4)] == [u for u, _ in rows]


def test_date_ranges_follow_edits_in_already_open_readers(con, lib):
    photo = lib["beach0"]
    before = "2001-04-06"
    after = "2001-04-05"
    with closing(store.db()) as reader:
        assert photo not in search.filtered(reader, before=before, after=after)[0]
        dates.set_date(con, [photo], 2001, 4, 5)
        assert photo in search.filtered(reader, before=before, after=after)[0]
        dates.undo(con, [photo])
        assert photo not in search.filtered(reader, before=before, after=after)[0]
