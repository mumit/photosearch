"""Videos found by what's heard in them and by their later frames (`photosearch videos`), with the moment shown."""
import shutil, subprocess
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

import library
from photosearch import embed, search, videos
from server import Server


def clip(con, uuid, kind, t, v):
    con.execute("insert into clips values(?,?,?,?)", (uuid, kind, t, library.unit(v).tobytes())); con.commit()


def test_sound_comes_in_pieces_and_silence_is_skipped():
    s = lambda sec: np.full(int(sec * videos.RATE), 0.1, np.float32)
    assert [t for t, _ in videos.windows(s(25))] == [0, 10, 20]
    w = videos.windows(s(21))  # the last second joins the piece before
    assert [t for t, _ in w] == [0, 10] and len(w[-1][1]) == 11 * videos.RATE
    assert videos.windows(s(0.5)) == [] and videos.windows(np.zeros(5 * videos.RATE, np.float32)) == []


def test_search_without_indexed_moments_only_embeds_the_query(con, lib, monkeypatch):
    calls = []

    def record(query):
        calls.append(query)
        return library.axis("beach")

    monkeypatch.setattr(embed, "embed_query", record)
    assert search.search(con, "beach")
    assert calls == ["beach"]

    clip(con, lib["video"], "sound", 10, library.axis("cake"))
    search.search(con, "beach")
    assert calls == ["beach", "beach", *videos.SOUND_BASE]


def test_a_video_is_found_by_what_is_heard(con, lib):
    clip(con, lib["video"], "frame", 0, library.axis("dog"))
    clip(con, lib["video"], "frame", 12, library.axis("dog"))
    clip(con, lib["video"], "sound", 10, library.axis("cake"))  # someone sings Happy Birthday off camera
    first = search.search(con, "a birthday")[0]
    assert first["uuid"] == lib["video"]
    assert (first["at"], first["heard"], first["frame"]) == (10, True, 12)  # the frame nearest the sound's middle
    assert lib["video"] not in {r["uuid"] for r in search.search(con, "a birthday", kind="photo")}
    # a photo isn't heard: looking for photos like a cake doesn't bring up the singing
    assert not any(r.get("heard") for r in search.similar(con, lib["cake0"]))


def test_a_later_frame_finds_a_video_and_says_when(con, lib):
    clip(con, lib["video"], "frame", 0, library.axis("dog"))
    clip(con, lib["video"], "frame", 6, library.axis("snow"))
    r = {x["uuid"]: x for x in search.search(con, "snow", k=100)}[lib["video"]]
    assert (r["at"], r["heard"], r["frame"]) == (6, False, 6)
    r = {x["uuid"]: x for x in search.search(con, "a dog", k=100)}[lib["video"]]
    assert "at" not in r  # the poster frame already shows it


def test_the_page_gets_a_videos_frames(con, lib):
    clip(con, lib["video"], "frame", 0, library.axis("dog")); clip(con, lib["video"], "frame", 3, library.axis("dog"))
    d = videos.FRAMES / lib["video"]; d.mkdir(parents=True)
    for t in (0, 3):
        Image.new("RGB", (40, 40), "blue").save(d / f"{t}.jpg")
    srv = Server()
    try:
        assert srv.json(f"/api/frames?uuid={lib['video']}") == [0, 3]
        assert srv.get(f"/frame/{lib['video']}/3.jpg")[0] == 200
        assert srv.get(f"/frame/{lib['video']}/4.jpg")[0] == 404
        assert srv.get("/frame/..%2F..%2Findex.sqlite/1.jpg")[0] == 404
    finally:
        srv.close()
    videos.forget(con, lib["video"])
    assert not d.exists() and videos.frame_list(con, lib["video"]) == []


class Hears:
    """Stands in for the model: every frame looks like a beach, and every sound like a birthday."""
    def encode(self, xs, **kw):
        return np.stack([library.axis("cake" if isinstance(x, dict) else "beach") for x in xs])


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_a_video_file_becomes_frames_and_sound(con, lib, monkeypatch, tmp_path):
    f = tmp_path / "v.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=d=7:s=320x240:r=10", "-f", "lavfi", "-i",
                    "sine=f=440:d=7", "-shortest", "-c:v", "mpeg4", "-c:a", "aac", str(f)], check=True)
    monkeypatch.setattr(embed, "model", lambda audio=False: Hears())
    assert videos.embed_video(con, lib["video"], f) == (3, 1)  # frames at 0, 3 and 6 s; one piece of sound
    assert videos.frame_list(con, lib["video"]) == [0, 3, 6]
    assert (videos.FRAMES / lib["video"] / "0.jpg").stat().st_mode & 0o777 == 0o600
    first = search.search(con, "a birthday")[0]
    assert first["uuid"] == lib["video"] and first["heard"]


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_index_reads_new_videos_on_this_mac_and_leaves_icloud_ones(con, lib, monkeypatch, tmp_path):
    f = tmp_path / "v.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=d=4:s=320x240:r=10", "-f", "lavfi", "-i",
                    "sine=f=440:d=4", "-shortest", "-c:v", "mpeg4", "-c:a", "aac", str(f)], check=True)
    away = lib["dog0"]
    con.execute("update photos set kind='video' where uuid=?", (away,)); con.commit()
    here = SimpleNamespace(hasadjustments=False, path=str(f), path_edited=None, hidden=False, intrash=False)
    cloud = SimpleNamespace(hasadjustments=False, path=None, path_edited=None, hidden=False, intrash=False)
    pdb = SimpleNamespace(get_photo=lambda u: here if u == lib["video"] else cloud)
    monkeypatch.setattr(embed, "model", lambda audio=False: Hears())
    videos.embed_videos(con, pdb)  # no icloud: nothing is downloaded
    done = dict(con.execute("select uuid, frames from videos_done").fetchall())
    assert done == {lib["video"]: 2}  # the iCloud one waits for `photosearch videos --icloud`
    videos.embed_videos(con, pdb)
    assert con.execute("select count(*) from videos_done").fetchone()[0] == 1  # and the done one isn't read again


def test_a_crashed_download_loses_only_the_video_it_was_on(monkeypatch, tmp_path):
    """PhotoKit downloads run in their own process; pyobjc once crashed it. The run goes on without that video."""
    runs = []

    class Proc:  # stands in for `photosearch download-videos` (a real one would reach Photos)
        def __init__(self, cmd, **kw):
            uuids = cmd[cmd.index("download-videos") + 2:]
            runs.append(uuids)
            exported = uuids[:1] if len(runs) == 1 else uuids
            lines = []
            for u in exported:
                path = tmp_path / f"{u}.mov"
                path.touch()
                lines.append(f"{u} ok {path}")
            self.stdout, self.returncode = iter(x + "\n" for x in lines), -11 if len(runs) == 1 else 0

        def wait(self):
            return self.returncode

    monkeypatch.setattr(videos.subprocess, "Popen", Proc)
    monkeypatch.setattr(videos, "DOWNLOAD_BATCH", 3)
    got = list(videos.downloads(["A", "B", "C", "D"], str(tmp_path)))
    assert [(u, f is not None) for u, f, _ in got] == [("A", True), ("B", False), ("C", True), ("D", True)]
    assert "stopped" in got[1][2] and runs == [["A", "B", "C"], ["C", "D"]]  # B crashed it; C goes to a new process


def test_a_download_must_stay_in_its_temporary_directory(monkeypatch, tmp_path):
    export = tmp_path / "download"
    export.mkdir()
    outside = tmp_path / "outside.mov"
    outside.touch()
    link = export / "A.mov"
    link.symlink_to(outside)
    proc = SimpleNamespace(stdout=[f"A ok {link}\n"], wait=lambda: 0)
    monkeypatch.setattr(videos.subprocess, "Popen", lambda *args, **kwargs: proc)
    assert list(videos.downloads(["A"], export)) == [("A", None, "the download did not return a local export")]


def test_background_videos_resume_and_only_read_local_visible_edits(con, lib, monkeypatch, tmp_path):
    from photosearch.store import video_counts

    newest, hidden, need_edit, edited, original = (lib[n] for n in ("dog0", "beach0", "cake0", "video", "beach1"))
    for day, u in enumerate((original, edited, need_edit, hidden, newest), 1):
        con.execute("update photos set kind='video', date=? where uuid=?", (f"2026-01-0{day}", u))
    con.commit()
    raw, cut = (tmp_path / n for n in ("original.mov", "edited.mov"))
    raw.touch(); cut.touch()
    def asset(path=None, hidden=False, adjusted=False, path_edited=None):
        return SimpleNamespace(path=path, hidden=hidden, intrash=False, hasadjustments=adjusted, path_edited=path_edited)
    assets = {newest: asset(), hidden: asset(raw, hidden=True), need_edit: asset(raw, adjusted=True),
              edited: asset(raw, adjusted=True, path_edited=cut), original: asset(raw)}
    pdb = SimpleNamespace(get_photo=assets.get)
    reads = []

    def read(con, uuid, path):
        if uuid == original and len(reads) == 1:
            raise KeyboardInterrupt
        reads.append((uuid, path))
        return 3, 1

    monkeypatch.setattr(videos, "ffmpeg_available", lambda: True)
    monkeypatch.setattr(videos, "embed_video", read)
    monkeypatch.setattr(videos, "downloads", lambda *_: pytest.fail("a background job tried iCloud"))
    with pytest.raises(KeyboardInterrupt):
        videos.embed_videos(con, pdb, icloud=True, limit=2, background=True)
    assert reads == [(edited, cut)] and video_counts(con)["read"] == 1
    reads.clear()
    videos.embed_videos(con, pdb, icloud=True, limit=1, background=True)
    assert reads == [(original, raw)]
    assert video_counts(con) == dict(total=5, read=2, pending=3, failed=0)
