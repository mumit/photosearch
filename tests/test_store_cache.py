"""The warm matrix caches reflect committed index changes without scanning the tables."""

from contextlib import closing

import numpy as np
import pytest

from photosearch import config, store, videos


def vec(value):
    vector = np.zeros(config.DIM, np.float32)
    vector[0] = value
    return vector.tobytes()


def test_vector_cache_tracks_in_place_changes_replace_and_rollback(tmp_path):
    path = tmp_path / "index.sqlite"
    with closing(store.db(path)) as con, closing(store.db(path)) as reader:
        con.execute("insert into photos(uuid,vec) values('original',?)", (vec(1),))
        con.commit()
        _, original, _ = store.vectors(con)
        assert store.vectors(reader)[1] is original

        con.execute("update photos set vec=? where uuid='original'", (vec(2),))
        assert store.vectors(reader)[1][0, 0] == 1
        assert store.vectors(con)[1][0, 0] == 2
        con.rollback()

        with con:
            con.execute("insert or replace into photos(rowid,uuid,vec) values(1,'replacement',?)", (vec(3),))
        uuids, matrix, pos = store.vectors(reader)
        assert uuids == ["replacement"] and pos == {"replacement": 0}
        assert matrix[0, 0] == 3
        with con:
            con.execute("insert into photos(uuid,vec) values('second',?)", (vec(4),))
        assert store.vectors(reader)[0] == ["replacement", "second"]
        with con:
            con.execute("update photos set rowid=3 where uuid='replacement'")
        assert store.vectors(reader)[0] == ["second", "replacement"]


def test_video_cache_tracks_clips_and_photo_membership(tmp_path):
    path = tmp_path / "index.sqlite"
    with closing(store.db(path)) as con, closing(store.db(path)) as reader:
        with con:
            con.execute("insert into clips values('video','frame',0,?)", (vec(1),))
        assert videos.clips(reader)[0] == []
        with con:
            con.execute("insert into photos(uuid,vec) values('video',?)", (vec(1),))
        original = videos.clips(reader)[4]
        assert original[0, 0] == 1

        with con:
            con.execute("update photos set date='2003-01-02' where uuid='video'")
        assert videos.clips(reader)[4] is original
        con.execute("update clips set vec=? where uuid='video'", (vec(2),))
        assert videos.clips(con)[4][0, 0] == 2
        con.rollback()
        with con:
            con.execute("insert or replace into clips(rowid,uuid,kind,t,vec) values(1,'video','frame',0,?)", (vec(3),))
        assert videos.clips(reader)[4][0, 0] == 3

        # An implicit delete from REPLACE still changes the set of photos available to the clip join.
        with con:
            con.execute("insert or replace into photos(rowid,uuid,vec) values(1,'unrelated',?)", (vec(1),))
        assert videos.clips(reader)[0] == []


def test_metadata_and_visibility_invalidate_only_their_dependent_caches(con):
    photo = "photo"
    with con:
        con.execute("insert into photos(uuid,vec) values(?,?)", (photo, vec(1)))
    first = store.vectors(con)[1]
    revision = store.metadata_revision(con)
    clips = videos.clips(con)[4]
    with con:
        con.execute("insert into picks values(?, 'Ada', '')", (photo,))
    assert store.vectors(con)[1] is first
    assert videos.clips(con)[4] is clips
    assert store.metadata_revision(con) == revision

    with con:
        con.execute("update photos set flags='[\"screenshot\"]' where uuid=?", (photo,))
    assert store.vectors(con)[1] is first
    edited = store.metadata_revision(con)
    assert edited != revision
    assert videos.clips(con)[4] is clips
    with con:
        con.execute("insert into redated values(?, '2003-01-02', '2002-01-01', 'day', '', '')", (photo,))
    assert store.vectors(con)[1] is first
    assert store.metadata_revision(con) != edited
    assert videos.clips(con)[4] is clips
    with con:
        con.execute("insert or replace into meta values('visibility', 'new reconciliation')")
    assert store.vectors(con)[1] is not first
    assert videos.clips(con)[4] is not clips


def test_cache_does_not_cross_independent_in_memory_databases(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with closing(store.db(":memory:")) as first, closing(store.db(":memory:")) as second:
        for con, value in ((first, 1), (second, 2)):
            with con:
                con.execute("insert into photos(uuid,vec) values('video',?)", (vec(value),))
                con.execute("insert into clips values('video','frame',0,?)", (vec(value),))
        for con, value in ((first, 1), (second, 2), (first, 1)):
            assert store.vectors(con)[1][0, 0] == value
            assert videos.clips(con)[4][0, 0] == value
    assert not (tmp_path / ":memory:").exists()


def test_index_permissions_are_private_and_links_are_rejected(tmp_path):
    path = tmp_path / "index.sqlite"
    path.touch(mode=0o644)
    with closing(store.db(path)) as con, con:
        con.execute("insert into photos(uuid,vec) values('photo',?)", (vec(1),))
        for suffix in ("", "-wal", "-shm"):
            assert path.with_name(path.name + suffix).stat().st_mode & 0o777 == 0o600
    link = tmp_path / "linked.sqlite"
    link.symlink_to(path)
    with pytest.raises(OSError):
        store.db(link)


def test_concurrent_commit_during_vector_cache_miss(tmp_path, monkeypatch):
    path = tmp_path / "index.sqlite"
    with closing(store.db(path)) as con, closing(store.db(path)) as reader, closing(store.db(path)) as earlier:
        with con:
            con.execute("insert into photos(uuid,vec) values('photo',?)", (vec(1),))
        earlier.execute("begin")
        assert earlier.execute("select count(*) from photos").fetchone() == (1,)
        load = store.load_matrix

        def commit_then_load(reader):
            with con:
                con.execute("update photos set vec=? where uuid='photo'", (vec(2),))
            return load(reader)

        with monkeypatch.context() as patch:
            patch.setattr(store, "load_matrix", commit_then_load)
            assert store.vectors(reader)[1][0, 0] == 2
        assert store.vectors(earlier)[1][0, 0] == 1
        assert store.vectors(reader)[1][0, 0] == 2


def test_photo_info_matches_dated_at_row_threshold_and_after_correction(tmp_path):
    with closing(store.db(tmp_path / "dates.sqlite")) as con:
        placeholder = "2002-01-01T00:00:00"
        photos = [(f"scan{i}", placeholder) for i in range(49)] + [("original", "2003-01-02T12:00:00")]
        with con:
            con.executemany("insert into photos(uuid,date,persons) values(?,?,'[]')", photos)
        assert "undated" not in store.photo_info(con, ["scan0"])["scan0"]
        with con:
            con.execute("insert into photos(uuid,date,persons) values('scan49',?,'[]')", (placeholder,))
        assert store.photo_info(con, ["scan0"])["scan0"]["undated"] is True
        with con:
            con.execute("update photos set date='2003-01-03' where uuid='scan49'")
            con.execute("insert into redated values('scan49', '2003-01-03', ?, 'month', '', '')", (placeholder,))
            con.execute("insert into redated values('original', '2003-01-02', null, 'day', '', '')")
        info = store.photo_info(con, ["scan0", "scan49", "original"])
        assert info["scan0"]["undated"] is True
        assert info["scan49"]["approx"] == "month"
        assert "undated" not in info["scan49"] and "undated" not in info["original"]
