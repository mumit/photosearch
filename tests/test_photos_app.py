"""Adding to albums in the Photos app, with stand-ins for osxphotos (reads the library) and photoscript (drives Photos):
only ever into the library this index was built from, and only when Photos has that library open."""
import io, sys, types
from argparse import Namespace

import pytest
from PIL import Image

from photosearch import cli, images, photos_app, store


def test_served_jpeg_strips_metadata_from_an_older_large_cache(con, lib):
    uuid = lib["beach0"]
    cached = store.media_root(con) / "large" / f"{uuid}.jpg"
    cached.parent.mkdir(exist_ok=True)
    exif = Image.Exif()
    exif[270] = "Private camera description"
    Image.new("RGB", (1200, 800), "yellow").save(cached, exif=exif, comment=b"Private comment")

    with Image.open(io.BytesIO(images.photo_jpeg(con, uuid))) as served:
        assert served.size == (1200, 800)
        assert not served.getexif()
        assert "comment" not in served.info
    with Image.open(cached) as original:
        assert original.getexif()[270] == "Private camera description"


class FakePhotos:
    """indexed: the uuids in this index's library. open_has: the uuids in the library Photos has open."""
    def __init__(self, monkeypatch, indexed, open_has, library="/Users/x/Pictures/Photosearch Demo.photoslibrary"):
        self.albums, self.opened = {}, []
        fake = self

        class PhotosDB:
            def __init__(self, dbfile=None):
                fake.opened.append(dbfile)
                self.library_path = dbfile or library

            def photos(self, uuid=(), intrash=False):
                return [types.SimpleNamespace(uuid=u, hidden=False, intrash=False) for u in uuid if u in indexed]

        class PhotosAlbum:
            def __init__(self, name):
                fake.albums.setdefault(name, [])  # the real one makes the album here, before adding
                self.name = name

            def extend(self, photos):  # osxphotos' own name; the stand-in has no others, so a wrong one fails here
                fake.albums[self.name] += [p.uuid for p in photos]

        def Photo(uuid):
            if uuid not in open_has:
                raise ValueError(f"Invalid photo id: {uuid}")

        osxphotos = types.ModuleType("osxphotos"); osxphotos.PhotosDB = PhotosDB
        album = types.ModuleType("osxphotos.photosalbum"); album.PhotosAlbum = PhotosAlbum
        photoscript = types.ModuleType("photoscript"); photoscript.Photo = Photo
        for name, mod in (("osxphotos", osxphotos), ("osxphotos.photosalbum", album), ("photoscript", photoscript)):
            monkeypatch.setitem(sys.modules, name, mod)


def test_adds_when_photos_has_the_right_library_open(lib, monkeypatch):
    ids = [lib["beach0"], lib["beach1"], lib["dog0"]]
    fake = FakePhotos(monkeypatch, indexed=set(ids), open_has=set(ids))
    assert photos_app.add_now("Summer", [ids[2], ids[0], ids[1], ids[0]]) == 3
    assert fake.albums == {"Summer": [ids[2], ids[0], ids[1]]}  # in the order given, once each


def test_refuses_before_making_an_album_when_another_library_is_open(lib, monkeypatch):
    ids = [lib["beach0"], lib["beach1"]]
    fake = FakePhotos(monkeypatch, indexed=set(ids), open_has=set())  # e.g. your own library, during a demo
    with pytest.raises(LookupError, match="another library.*Photosearch Demo.*Nothing was added"):
        photos_app.add_now("Summer", ids)
    assert fake.albums == {}


def test_photos_not_in_the_library_add_nothing(monkeypatch):
    fake = FakePhotos(monkeypatch, indexed=set(), open_has=set())
    assert photos_app.add_now("Summer", ["0000-NOT-THERE"]) == 0 and fake.albums == {}


def test_each_index_reads_its_own_library(con, monkeypatch):
    fake = FakePhotos(monkeypatch, indexed=set(), open_has=set())
    store.photos_db()
    con.execute("insert into meta values('library', '/Volumes/Demo/Photosearch Demo.photoslibrary')"); con.commit()
    store.photos_db()
    store.photos_db("/elsewhere.photoslibrary")  # asked for by name: that one
    assert fake.opened == [None, "/Volumes/Demo/Photosearch Demo.photoslibrary", "/elsewhere.photoslibrary"]


def test_the_cli_goes_through_the_check(lib, monkeypatch):
    fake = FakePhotos(monkeypatch, indexed=set(lib.values()), open_has=set())
    with pytest.raises(LookupError, match="another library"):
        photos_app.cmd_add_to_album(Namespace(name="Dogs", uuids=[lib["dog0"]]))
    with pytest.raises(LookupError, match="another library"):
        cli.cmd_album(Namespace(name="Dogs", query="dog", k=5, person=None, after=None, before=None, place=None, kind=None))
    assert fake.albums == {}


def test_claudes_make_album_adds_in_its_own_process(lib, photos_app):
    """Through `photosearch add-to-album` (whose check is tested above), not on the MCP server's worker thread, where
    AppleScript to Photos can hang until it times out."""
    from photosearch import mcp_server
    assert mcp_server.make_album("Dogs", [lib["dog0"], lib["dog1"]]) == "added 2 of 2 photos to album 'Dogs'"
    assert photos_app.added == [("Dogs", [lib["dog0"], lib["dog1"]])]


def test_claude_hears_why_photos_refused(lib, monkeypatch):
    from photosearch import mcp_server
    def refused(name, uuids):
        raise LookupError("Photos didn't take them: LookupError: Photos has another library open")
    monkeypatch.setattr(photos_app, "add_to_photos_album", refused)
    with pytest.raises(LookupError, match="another library"):
        mcp_server.make_album("Dogs", [lib["dog0"]])


def test_a_fetch_says_where_it_is(lib, monkeypatch):
    """not asked → fetching → failed → (asked again) fetching → sharp, as the page sees it while it waits."""
    import queue, threading
    from photosearch.config import LARGE
    u, gate, tries, n = lib["cake0"], threading.Event(), queue.Queue(), []
    monkeypatch.setattr(photos_app, "needs_fetch", lambda con, x: not (LARGE / f"{x}.jpg").exists())

    def fetch(con, batch):  # the first try fails; the second makes the copy
        gate.wait(); gate.clear()
        if n:
            LARGE.mkdir(parents=True, exist_ok=True); (LARGE / f"{u}.jpg").write_bytes(b"jpeg")
        n.append(1); tries.put(1)
        return [x for x in batch if not (LARGE / f"{x}.jpg").exists()]
    monkeypatch.setattr(photos_app, "fetch_in_subprocess", fetch)
    f = photos_app.Fetcher(None)
    assert f.status(u) == "not asked"
    f.add([u]); f.add([u])  # asked twice: fetched once
    assert f.status(u) == "fetching"
    gate.set(); tries.get(timeout=5)
    for _ in range(100):
        if f.status(u) != "fetching":
            break
        threading.Event().wait(0.01)
    assert f.status(u) == "failed"
    f.add([u])
    assert f.status(u) == "fetching"
    gate.set(); tries.get(timeout=5)
    assert f.status(u) == "sharp" and len(n) == 2


def test_a_fetch_waits_for_photokit_before_its_time_limit_starts(lib, monkeypatch, fetch_in_subprocess):
    """A video download holding PhotoKit doesn't use up a fetch's time: the parent waits for the lock, then starts
    the fetch with --locked so the child doesn't wait on its own parent."""
    import fcntl, subprocess, threading, time
    from photosearch import config
    from photosearch.shared import user_held
    monkeypatch.setattr(photos_app, "needs_fetch", lambda con, u: True)
    runs, released = [], []

    def run(cmd, timeout=None, **kw):
        with open(config.APP_SUPPORT / "locks" / ".photokit.lock", "a") as f:  # someone else can't have it while the fetch runs
            with pytest.raises(BlockingIOError):
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        runs.append((cmd, time.monotonic()))
    monkeypatch.setattr(subprocess, "run", run)

    def video_download():
        with user_held("photokit"):
            started.set(); time.sleep(0.3)
            released.append(time.monotonic())
    started = threading.Event()
    t = threading.Thread(target=video_download); t.start(); started.wait()
    fetch_in_subprocess(None, [lib["cake0"]])
    t.join()
    (cmd, at), = runs
    assert cmd[-1] == "--locked" and lib["cake0"] in cmd and at >= released[0]


def test_direct_add_holds_photos_automation_lock(lib, monkeypatch):
    from photosearch.shared import user_held

    u = lib["dog0"]
    FakePhotos(monkeypatch, indexed={u}, open_has={u})
    original = sys.modules["photoscript"].Photo

    def photo(uuid):
        with pytest.raises(BlockingIOError), user_held("photos-app", wait=False):
            pytest.fail("Photos automation lock was free during album add")
        return original(uuid)

    monkeypatch.setattr(sys.modules["photoscript"], "Photo", photo)
    assert photos_app.add_now("Dogs", [u]) == 1


def test_spotlight_holds_photos_automation_lock(lib, monkeypatch):
    import subprocess
    from photosearch.shared import user_held
    from server import Server

    called = []

    def run(command):
        with pytest.raises(BlockingIOError), user_held("photos-app", wait=False):
            pytest.fail("Photos automation lock was free during Spotlight")
        called.append(command)

    monkeypatch.setattr(subprocess, "run", run)
    srv = Server()
    try:
        assert srv.get("/api/open?uuid=" + lib["dog0"])[0] == 405
        assert srv.post("/api/open", dict(uuid=lib["dog0"]), headers={"Origin": None})[0] == 403
        assert not called
        assert srv.json("/api/open", dict(uuid=lib["dog0"])) == {}
    finally:
        srv.close()
    assert len(called) == 1 and called[0][0] == "osascript" and lib["dog0"] in called[0][-1]
