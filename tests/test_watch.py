"""While `serve` runs, the library is indexed by itself (watch.py), in an `index` process of its own."""
import os, subprocess
from datetime import datetime
from pathlib import Path

import pytest

from photosearch import index, store, videos, watch
from test_index import run
from test_visibility import source  # noqa: F401


@pytest.fixture
def runs(monkeypatch):
    """The `index` commands watch would have run (none really run), and the environment they'd have had."""
    out = []
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: out.append((cmd, kw["env"])) or subprocess.CompletedProcess(cmd, 0))
    return out


def test_new_photos_are_indexed_in_a_process_of_their_own(lib, con, monkeypatch, runs):
    have = {u for (u,) in con.execute("select uuid from photos")}
    said = []
    monkeypatch.setattr(store, "library_uuids", lambda: set(have))
    monkeypatch.setattr(watch, "library_uuids", lambda: set(have))
    assert watch.check(con, said.append) == 0 and runs == []  # nothing new: nothing runs
    monkeypatch.setattr(watch, "library_uuids", lambda: have | {"NEW-1", "NEW-2"})
    assert watch.check(con, said.append) == 2
    assert [c for c, _ in runs] == [watch.COMMAND] and runs[0][0][-2:] == ["--only-new", "--no-videos"]
    assert runs[0][1]["PHOTOSEARCH_STOP_WITH"] == str(os.getpid())  # it stops if serve goes
    assert said == ["indexing 2 new from Photos…", "indexed: they're in searches now"]


def test_photos_index_couldnt_read_arent_tried_every_time(lib, con, monkeypatch):
    have = {u for (u,) in con.execute("select uuid from photos")}
    con.execute("insert into skipped values ('ICLOUD-1', 'no preview on this Mac', '')"); con.commit()
    monkeypatch.setattr(watch, "library_uuids", lambda: have | {"ICLOUD-1"})
    assert watch.new_photos(con) == 0
    monkeypatch.setattr(watch, "library_uuids", lambda: None)  # no access to Photos
    assert watch.new_photos(con) == 0


def test_due_preview_retries_are_bounded_and_leave_decode_errors_for_explicit_retry(con):
    skips = [(f"U{i:02}", index.UNAVAILABLE, "2026-01-01T00:00:00") for i in range(index.RETRY_BATCH + 1)]
    con.executemany("insert into skipped values (?, ?, ?)", skips + [("bad", "unreadable", "")])
    assert not index.due_skips(con, datetime(2026, 1, 1, 0, 59, 59))
    assert index.due_skips(con, datetime(2026, 1, 1, 1)) == {u for u, _, _ in skips[:-1]}
    con.execute("update skipped set at='2026-01-01T01:00:00' where uuid='U00'")
    assert index.due_skips(con, datetime(2026, 1, 1, 1, 15)) == {u for u, _, _ in skips[1:]}


def test_watcher_retries_a_preview_that_appears_without_a_new_source_stamp(con, lib, source):
    u, edited, corrupt = (lib[name] for name in ("beach0", "beach1", "beach2"))
    path, bad = (Path(source.assets[uid].path) for uid in (u, corrupt))
    jpeg = path.read_bytes()
    con.execute("delete from photos where uuid in (?, ?)", (u, corrupt)); con.commit()
    path.unlink()
    bad.write_bytes(b"corrupt image")
    run(only_new=True)
    assert dict(con.execute("select uuid, reason from skipped")) == {u: index.UNAVAILABLE, corrupt: "unreadable"}
    assert watch.job(con) is None
    before = store.library_stamp(source.pdb.library_path)
    path.write_bytes(jpeg)
    bad.write_bytes(jpeg)
    con.execute("update skipped set at='2000-01-01T00:00:00'"); con.commit()
    assert store.library_stamp(source.pdb.library_path) == before
    assert watch.job(con) == ("retry", 1, watch.RETRY)
    run(skipped="due")
    assert store.indexed(con, u) and not store.indexed(con, corrupt)
    assert watch.job(con) is None

    # An explicit retry should leave unrelated edits queued for ordinary reconciliation.
    revision = con.execute("select revision from photos where uuid=?", (edited,)).fetchone()
    asset = source.assets[edited]
    asset.hasadjustments = True
    asset.path_edited = str(Path(asset.path).with_name("cropped.jpg"))
    Path(asset.path_edited).write_bytes(jpeg)
    source.db.write_text("asset edit")
    run(skipped="only")
    assert store.indexed(con, corrupt) and store.indexed(con, edited)
    assert con.execute("select revision from photos where uuid=?", (edited,)).fetchone() == revision
    assert watch.job(con) == ("new", 0, watch.COMMAND)
    run(only_new=True, skipped="defer")
    assert con.execute("select revision from photos where uuid=?", (edited,)).fetchone() != revision


def test_an_all_skipped_first_index_does_not_restart_in_a_loop(con, lib, source):
    photo = lib["beach0"]
    asset = source.assets[photo]
    source.assets.clear()
    source.assets[photo] = asset
    Path(asset.path).unlink()
    con.execute("delete from photos"); con.commit()
    run(quick=True, skipped="defer")
    assert watch.complete(con) and watch.job(con) is None
    con.execute("update skipped set at='2000-01-01T00:00:00'"); con.commit()
    assert watch.job(con) == ("retry", 1, watch.RETRY)


def test_removal_reconciliation_uses_the_existing_indexes_token_budget(lib, con, monkeypatch, runs):
    have = watch.known_photos(con)
    monkeypatch.setattr(watch, "library_uuids", lambda: have - {lib["beach0"]})
    con.execute("insert into meta values('vision_tokens', '70')"); con.commit()
    watch.check(con, lambda m: None)
    assert runs[0][0] == watch.COMMAND + ["--vision-tokens", "70"]


def test_a_fresh_install_starts_its_first_index_quick(lib, con, monkeypatch, runs):
    con.execute("delete from photos"); con.execute("delete from meta where key='library'"); con.commit()
    monkeypatch.setattr(watch, "library_uuids", lambda: None)
    said = []
    watch.check(con, said.append)
    assert runs[0][0] == watch.FIRST_INDEX and runs[0][0][-1] == "--quick"
    assert said[0].startswith("nothing indexed yet") and said[1].startswith("the first index is done")
    assert watch.progress(con) == dict(stage="empty", job=None, since=watch.state["since"], photos=0, quick=0, library=None,
                                       generation=0, source=dict(state="unconfigured", last_checked=None, last_indexed=None),
                                       error=None, hint=None, video=dict(stage="ready", total=0, read=0, pending=0, failed=0))


def test_quick_photos_are_redone_once_nothings_new(lib, con, monkeypatch, runs):
    have = {u for (u,) in con.execute("select uuid from photos")}
    monkeypatch.setattr(watch, "library_uuids", lambda: set(have))
    con.execute("update photos set quick=1 where uuid in (select uuid from photos limit 5)"); con.commit()
    assert watch.job(con) == ("redo", 5, watch.REDO)
    monkeypatch.setattr(watch, "library_uuids", lambda: have | {"NEW-1"})
    assert watch.job(con)[0] == "new"  # new photos first


def test_why_an_index_stopped_is_shown(lib, con, monkeypatch):
    con.execute("delete from photos"); con.execute("delete from meta where key='library'"); con.commit()
    monkeypatch.setattr(watch, "library_uuids", lambda: None)

    def fails(cmd, stdout, **kw):
        stdout.write("opening Photos library…\nPermissionError: [Errno 1] Operation not permitted: 'Photos.sqlite'\n"); stdout.flush()
        return subprocess.CompletedProcess(cmd, 1)
    monkeypatch.setattr(subprocess, "run", fails)
    watch.check(con, lambda m: None)
    p = watch.progress(con)
    assert p["error"].startswith("PermissionError") and p["hint"] == "access"


def test_an_index_serve_started_stops_when_serve_goes(monkeypatch):
    gone = []
    monkeypatch.setattr(os, "getppid", lambda: 1)  # serve went, and launchd took the index on
    monkeypatch.setattr(os, "_exit", gone.append)
    index.stop_with(4321, every=0)
    assert gone == [1]


def test_local_video_job_waits_for_photo_work_and_reports_coverage(lib, con, monkeypatch):
    have = watch.known_photos(con)
    monkeypatch.setattr(videos, "ffmpeg_available", lambda: True)
    monkeypatch.setattr(watch, "library_uuids", lambda: have | {"NEW-1"})
    con.execute("update photos set kind='video' where uuid=?", (lib["beach0"],)); con.commit()
    calls = []

    def run(cmd, **kw):
        calls.append((cmd, kw["env"]))
        assert watch.video_progress(con) == dict(stage="reading", total=2, pending=2, read=0, failed=0)
        con.execute("insert into videos_done values(?, 2, 1, null, '')", (lib["video"],)); con.commit()
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(watch.subprocess, "run", run)
    assert not watch.check_videos(con) and calls == []
    monkeypatch.setattr(watch, "library_uuids", lambda: have)
    assert watch.check_videos(con)  # another pass soon, because there was progress
    assert calls == [(watch.VIDEO, dict(os.environ, PHOTOSEARCH_STOP_WITH=str(os.getpid())))]
    assert "--icloud" not in watch.VIDEO
    assert watch.progress(con)["video"] == dict(stage="waiting", total=2, pending=1, read=1, failed=0)


def test_missing_ffmpeg_keeps_posters_searchable_and_has_a_status(lib, con, monkeypatch, runs):
    monkeypatch.setattr(videos, "ffmpeg_available", lambda: False)
    monkeypatch.setattr(watch, "library_uuids", lambda: watch.known_photos(con))
    monkeypatch.setattr(store, "library_uuids", lambda: watch.known_photos(con))
    assert not watch.check_videos(con) and runs == []
    assert watch.progress(con)["video"] == dict(stage="missing-ffmpeg", total=1, pending=1, read=0, failed=0)
    gap = next(g for g in store.coverage(con)["gaps"] if g["gap"].startswith("videos not searchable"))
    assert gap["n"] == 1 and "brew install ffmpeg" in gap["fix"]


def test_video_job_preserves_photo_error_when_library_is_unreadable(con, monkeypatch, runs):
    monkeypatch.setattr(videos, "ffmpeg_available", lambda: True)
    monkeypatch.setattr(watch, "library_uuids", lambda: None)
    assert watch.job(con) is None  # an established index with no quick rows and an unavailable source
    error = "PermissionError: unable to open Photos.sqlite"
    watch.move("new")
    watch.move("fail", error=error)
    assert not watch.check_videos(con) and runs == []
    assert watch.current()["error"] == error
