"""Reconciliation against synthetic libraries, including legacy index data and old media URLs."""
import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from photosearch import config, evals, folders, images, index, lan, people, store, stories, text, videos, watch
from server import Server
from test_index import Model, run


@pytest.fixture
def source(con, monkeypatch, tmp_path):
    from photosearch import mcp_server
    root = tmp_path / "Test.photoslibrary"
    db_path = root / "database" / "Photos.sqlite"
    db_path.parent.mkdir(parents=True)
    db_path.write_text("synthetic source")
    originals = root / "originals"
    originals.mkdir()
    assets = {}
    for u, d, kind, names, src in con.execute("select uuid, date, kind, persons, src from photos"):
        original = originals / f"{u}.jpg"
        original.write_bytes(Path(src).read_bytes())
        assets[u] = SimpleNamespace(uuid=u, date=datetime.fromisoformat(d), ismovie=kind == "video",
                                    isphoto=kind == "photo", hidden=False, intrash=False, title="", place=None,
                                    persons=json.loads(names), albums=[], labels=[], location=None,
                                    path_derivatives=[str(original)], path=str(original))
    # A pre-upgrade index. Stale rows and caches already exist before the first reconciliation.
    con.execute("insert into meta values('library', ?)", (str(root),))
    con.execute("delete from meta where key='visibility'")
    con.commit()
    pdb = SimpleNamespace(library_path=str(root), photos=lambda intrash=False: list(assets.values()))
    monkeypatch.setattr(store, "photos_db", lambda lib=None: pdb)
    monkeypatch.setattr(mcp_server, "con", con)
    m = Model()
    m.proc.image_seq_length = 280
    monkeypatch.setattr(index.embed, "model", lambda audio=False: m)
    return SimpleNamespace(assets=assets, db=db_path, pdb=pdb, mcp=mcp_server)


@pytest.fixture
def sessions(monkeypatch):
    monkeypatch.setattr(lan, "lan_ip", lambda: "127.0.0.1")
    srv = Server(lan=True)
    # The two clients use loopback in tests. The family client still goes through the real sign-in gate.
    srv.httpd.RequestHandlerClass.local = lambda self: not self.headers.get("X-Test-Family")
    guest = {"X-Test-Family": "1"}
    assert srv.get("/api/stories", headers=guest)[0] == 401
    code = json.loads(lan.LAN_FILE.read_text())["passcode"]
    status, headers, _ = srv.post("/login", {"code": code}, headers=guest)
    assert status == 200
    family = dict(guest, Cookie=headers["set-cookie"].split(";")[0])
    try:
        yield srv, ({}, family)
    finally:
        srv.close()


def test_legacy_reconciliation_removes_hidden_and_trashed_assets_for_both_clients(con, lib, source, sessions, monkeypatch):
    srv, clients = sessions
    photo, video, keep = lib["beach0"], lib["video"], lib["beach1"]
    rid = "story-summer"
    story = dict(id=rid, kind="own", start="2025-01-01", end="2025-12-31", title="Summer", made_by="you",
                 chapters=[dict(title="July", photos=[dict(uuid=u, caption=c) for u, c in
                                                     ((photo, "First beach"), (keep, "Second beach"))])])
    story = stories.save_review(story)
    con.execute("update photos set faces=? where uuid=?", (json.dumps({"Sam": [.5, .5, .2]}), photo))
    con.execute("insert into texts values(?, 'KEEP THIS WORD', '')", (photo,))
    con.execute("insert into clips select uuid, 'frame', 3, vec from photos where uuid=?", (video,))
    con.execute("insert into videos_done values(?, 1, 0, null, '')", (video,))
    con.execute("insert into skipped values('OLD-SKIP', 'no preview on this Mac', '')")
    con.execute("insert into picks values(?, 'Sam', '')", (photo,))
    con.execute("insert into portrait values('Sam', ?, '')", (photo,))
    con.execute("insert into recreate values(?, 'Sam', '', 'todo', null, '[]')", (photo,))
    con.execute("insert into redated values(?, '2020-07-02T12:00:00+00:00', '', 'day', '', '')", (photo,))
    con.commit()
    jpeg = (config.THUMBS / f"{photo}.jpg").read_bytes()
    full = config.LARGE / f"{photo}.jpg"
    full.parent.mkdir(exist_ok=True)
    full.write_bytes(jpeg)
    frame = videos.FRAMES / video / "3.jpg"
    frame.parent.mkdir(parents=True)
    frame.write_bytes(jpeg)
    # A resource fork is not an asset and must not prevent reconciliation.
    (config.THUMBS / f"._{photo}.jpg").write_bytes(b"resource fork")
    sheet_dir = evals.EVALS / "cached" / "sheets"
    sheet_dir.mkdir(parents=True)
    (sheet_dir / "01.jpg").write_bytes(jpeg)
    monkeypatch.setattr(evals, "sheet", lambda *a: dict(n=1, total=1, left=1, q="beach", verdict=None, x=[photo], y=[keep]))
    assert source.mcp.eval_sheet("cached")[0].data == jpeg
    media = [f"/thumb/{photo}.jpg", f"/photo/{photo}.jpg", f"/face/{photo}.jpg?who=Sam", f"/frame/{video}/3.jpg"]
    for headers in clients:
        assert all(srv.get(path, headers=headers)[0] == 200 for path in media)
    assert list(people.FACES.glob(f"{photo}-*.jpg"))
    assert photo in {r["uuid"] for r in source.mcp.search_photos("beach", limit=100)}
    assert photo in text.written(con) and video in videos.clips(con)[0]
    assert watch.job(con) == ("new", 0, watch.COMMAND)

    source.assets[photo].hidden = True
    source.assets[video].intrash = True
    source.db.write_text("hidden and trashed")
    assert {photo, video}.isdisjoint(store.library_uuids())
    run(only_new=True)
    for position, headers in enumerate(clients):
        assert all(srv.get(path, headers=headers)[0] == 404 for path in media)
        assert srv.get(f"/thumb/{keep}.jpg", headers=headers)[1]["cache-control"] == "no-store"
        assert {photo, video}.isdisjoint(r["uuid"] for r in srv.json("/api/search?q=beach&k=120", headers=headers))
        assert photo not in srv.get(f"/review/{rid}", headers=headers)[2].decode()
        if position == 0:
            assert srv.json(f"/api/story?id={rid}", headers=headers)["chapters"][0]["photos"][0]["uuid"] == keep
        else:
            assert srv.get(f"/api/story?id={rid}", headers=headers)[0] == 403
        row = next(r for r in srv.json("/api/stories", headers=headers) if r["id"] == rid)
        assert row["cover"] == keep and row["photos"] == 1
    assert stories.saved_review(rid) == story
    assert not full.exists() and not frame.exists() and not list(people.FACES.glob(f"{photo}-*.jpg"))
    for table, u in (("texts", photo), ("clips", video), ("videos_done", video), ("skipped", "OLD-SKIP")):
        assert not con.execute(f"select 1 from {table} where uuid=?", (u,)).fetchone()
    for table in ("picks", "portrait", "recreate", "redated"):
        assert con.execute(f"select 1 from {table} where uuid=?", (photo,)).fetchone()
    assert photo not in text.written(con) and video not in videos.clips(con)[0]
    assert {photo, video}.isdisjoint(r["uuid"] for r in source.mcp.search_photos("beach", limit=100))
    assert json.loads(source.mcp.view_photos([photo, video])[0]) == [{"not indexed": [photo, video]}]
    with pytest.raises(LookupError, match="no longer indexed"):
        source.mcp.eval_sheet("cached")

    # File leftovers never grant access through the media routes or the contact sheet.
    full.write_bytes(jpeg)
    frame.parent.mkdir(parents=True)
    frame.write_bytes(jpeg)
    (config.THUMBS / f"{photo}.jpg").write_bytes(jpeg)
    for headers in clients:
        assert all(srv.get(path, headers=headers)[0] == 404 for path in media)
    with pytest.raises(LookupError):
        images.contact_sheet(con, [photo])

    source.assets[photo].hidden = source.assets[video].intrash = False
    source.db.write_text("restored")
    assert watch.job(con) == ("new", 2, watch.COMMAND)
    run(only_new=True)
    assert con.execute("select date from photos where uuid=?", (photo,)).fetchone()[0].startswith("2020-07-02")
    for headers in clients:
        assert all(srv.get(path, headers=headers)[0] == 200 for path in media[:3])
        assert {photo, video} <= {r["uuid"] for r in srv.json("/api/search?q=beach&k=120", headers=headers)}
        row = next(r for r in srv.json("/api/stories", headers=headers) if r["id"] == rid)
        assert row["cover"] == photo and row["photos"] == 2


def test_a_confirmed_empty_library_is_ready_and_restoration_is_new(con, lib, source, sessions):
    srv, clients = sessions
    for a in source.assets.values():
        a.hidden = True
    source.db.write_text("all hidden")
    run(only_new=True)
    assert watch.job(con) is None
    for headers in clients:
        assert srv.json("/api/search?q=beach", headers=headers) == []
        assert srv.json("/api/stories", headers=headers) == []
        assert srv.json("/api/indexing", headers=headers)["stage"] == "ready"
        assert srv.json("/api/indexing", headers=headers)["library"] == 0
    assert source.mcp.library_overview()["indexed"] == 0
    source.assets[lib["beach0"]].hidden = False
    source.db.write_text("one restored")
    assert watch.job(con) == ("new", 1, watch.COMMAND)
    run(only_new=True)
    assert watch.job(con) is None
    source.assets.clear()  # this time the last visible photo was permanently deleted
    source.db.write_text("none left")
    assert watch.job(con) == ("new", 0, watch.COMMAND)
    run(only_new=True)
    assert watch.job(con) is None and watch.progress(con)["stage"] == "ready"


@pytest.mark.parametrize("failure", ["missing", "partial", "changed"])
def test_failed_scans_leave_the_last_good_index_and_media(con, lib, source, sessions, monkeypatch, failure):
    srv, clients = sessions
    photo = lib["beach0"]
    run(only_new=True)
    source.assets[photo].hidden = True
    source.db.write_text("attempt to hide")

    def fail(intrash=False):
        yield source.assets[photo]
        if failure == "partial":
            raise PermissionError("asset scan interrupted")
        source.db.write_text("source changed during enumeration")

    with monkeypatch.context() as m:
        if failure == "missing":
            source.db.unlink()
        else:
            m.setattr(source.pdb, "photos", fail)
        assert store.library_uuids() is None
        with pytest.raises(OSError):
            run(only_new=True)
        for headers in clients:
            assert srv.get(f"/thumb/{photo}.jpg", headers=headers)[0] == 200
            assert photo in {r["uuid"] for r in srv.json("/api/search?q=beach&k=120", headers=headers)}
        assert photo in {r["uuid"] for r in source.mcp.search_photos("beach", limit=100)}
    source.db.write_text("source back")
    assert watch.job(con) == ("new", 0, watch.COMMAND)
    run(only_new=True)
    for headers in clients:
        assert srv.get(f"/thumb/{photo}.jpg", headers=headers)[0] == 404


def test_an_unreadable_folder_is_distinct_from_an_empty_one(con, monkeypatch, tmp_path):
    root = tmp_path / "album"
    root.mkdir()
    sub = root / "scans"
    sub.mkdir()
    fake = next(iter(config.THUMBS.glob("*.jpg"))).read_bytes()
    (sub / "photo.jpg").write_bytes(fake)
    con.execute("delete from photos"); con.commit()
    m = Model()
    m.proc.image_seq_length = 280
    monkeypatch.setattr(index.embed, "model", lambda audio=False: m)
    run(library=str(root))
    before = store.library_uuids()
    assert len(before) == 1
    real = folders.os.scandir

    def blocked(path):
        if path == str(sub):
            raise PermissionError("unreadable subfolder")
        return real(path)

    with monkeypatch.context() as patch:
        patch.setattr(folders.os, "scandir", blocked)
        assert store.library_uuids() is None
        with pytest.raises(PermissionError):
            run()
        assert set(store.vectors(con)[0]) == before
    (sub / "photo.jpg").unlink()
    assert store.library_uuids() == set()
    run()
    assert watch.progress(con)["stage"] == "ready" and watch.job(con) is None


def test_broken_media_links_index_neighbors_without_authorizing_removals(con, monkeypatch, tmp_path, capsys):
    from PIL import Image

    root = tmp_path / "scans"
    root.mkdir()
    target = tmp_path / "offline.jpg"
    Image.new("RGB", (45, 90), "red").save(target)
    link = root / target.name
    link.symlink_to(target)
    con.execute("delete from photos"); con.commit()
    model = Model(); model.proc.image_seq_length = 280
    monkeypatch.setattr(index.embed, "model", lambda: model)
    run(library=str(root))
    (original,) = store.library_uuids()
    thumb = config.THUMBS / f"{original}.jpg"
    assert thumb.exists()
    checked = con.execute("select value from meta where key='library_scan'").fetchone()

    target.unlink()
    Image.new("RGB", (90, 45), "green").save(root / "neighbor.jpg")
    run()
    assert str(link) in capsys.readouterr().out
    assert store.library_uuids() is None
    assert con.execute("select value from meta where key='library_scan'").fetchone() == checked
    assert con.execute("select count(*) from photos").fetchone() == (2,)
    assert store.indexed(con, original) and thumb.exists()
    from test_rebuild import run as rebuild
    with pytest.raises(LookupError, match="Folder scan incomplete"):
        rebuild()

    link.unlink()
    run()
    assert len(store.library_uuids()) == 1
    assert not store.indexed(con, original) and not thumb.exists()


def test_a_populated_unbound_index_requires_its_real_source(con):
    before = len(store.vectors(con)[0])
    with pytest.raises(SystemExit, match="original library"):
        run()
    assert len(store.vectors(con)[0]) == before


@pytest.mark.parametrize("restored", [False, True])
def test_media_cleanup_retries_even_if_the_asset_was_restored(con, lib, source, sessions, monkeypatch, restored):
    srv, clients = sessions
    photo = lib["beach0"]
    thumb = config.THUMBS / f"{photo}.jpg"
    full = config.LARGE / f"{photo}.jpg"
    full.parent.mkdir(exist_ok=True)
    full.write_bytes(thumb.read_bytes())
    source.assets[photo].hidden = True
    source.db.write_text("hidden")
    real = Path.unlink

    def cant_unlink(path, **kw):
        if path == thumb:
            raise PermissionError("cache unavailable")
        return real(path, **kw)

    with monkeypatch.context() as m:
        m.setattr(Path, "unlink", cant_unlink)
        with pytest.raises(PermissionError, match="cache unavailable"):
            run(only_new=True)
    assert thumb.exists() and full.exists()
    assert not store.indexed(con, photo)
    assert watch.needs_reconciliation(con) and watch.job(con) == ("new", 0, watch.COMMAND)
    for headers in clients:
        assert srv.get(f"/thumb/{photo}.jpg", headers=headers)[0] == 404
        assert srv.get(f"/photo/{photo}.jpg", headers=headers)[0] == 404

    if restored:
        source.assets[photo].hidden = False
        source.db.write_text("visible again")
    run(only_new=True)
    assert not watch.needs_reconciliation(con)
    assert not full.exists()
    assert thumb.exists() == restored
    assert store.indexed(con, photo) == restored


def test_an_edit_refreshes_media_and_survives_an_interruption(con, lib, source, monkeypatch):
    from PIL import Image

    run(only_new=True)
    u = lib["beach0"]
    p = source.assets[u]
    thumb = config.THUMBS / f"{u}.jpg"
    full = config.LARGE / thumb.name
    crop = people.FACES / f"{u}-crop.jpg"
    for f in (full, crop):
        f.parent.mkdir(exist_ok=True)
        f.write_bytes(thumb.read_bytes())
    previous_vec = store.vec_of(con, u).copy()
    con.execute("update texts set text='original' where uuid=?", (u,))
    con.execute("insert into picks values(?, 'Sam', '')", (u,))
    con.execute("insert into redated values(?, '2020-07-02T12:00:00+00:00', '', 'day', '', '')", (u,))
    con.commit()
    render = Path(p.path).with_name("edited.jpg")
    Image.new("RGB", (45, 90), "red").save(render)
    p.path_edited, p.hasadjustments = str(render), True
    source.db.write_text("asset cropped and edited")
    assert watch.job(con) == ("new", 0, watch.COMMAND)

    with monkeypatch.context() as patch:
        def stopped():
            raise RuntimeError("interrupted before embedding")

        patch.setattr(index.embed, "model", stopped)
        with pytest.raises(RuntimeError, match="interrupted before embedding"):
            run(only_new=True)
    assert not thumb.exists() and not full.exists() and not crop.exists()
    assert not store.indexed(con, u) and u not in text.written(con)
    assert watch.job(con) == ("new", 1, watch.COMMAND)
    monkeypatch.setattr(text, "read", lambda file: ["current"] if Path(file) == render else [])
    run(only_new=True)
    assert watch.job(con) is None
    assert set(text.written(con)[u]) == {"current"}
    assert (store.vec_of(con, u) != previous_vec).any()
    with Image.open(thumb) as im:
        assert im.size == (45, 90)
    assert con.execute("select uuid from picks").fetchone() == (u,)
    assert con.execute("select date, src from photos where uuid=?", (u,)).fetchone() == (
        "2020-07-02T12:00:00+00:00", str(render))


def test_adjustment_metadata_changes_without_a_uuid_or_preview_change(con, lib, source):
    u = lib["video"]
    p = source.assets[u]
    p.hasadjustments = True
    sidecar = Path(p.path).with_suffix(".plist")
    sidecar.write_bytes(b"original edit")
    p.adjustments_path = sidecar
    run(only_new=True)
    con.execute("insert into clips select uuid, 'frame', 3, vec from photos where uuid=?", (u,))
    con.execute("insert into videos_done values(?, 1, 0, null, '')", (u,))
    con.commit()
    frame = videos.FRAMES / u / "3.jpg"
    frame.parent.mkdir(parents=True)
    frame.write_bytes(b"old frame")

    sidecar.write_bytes(b"a changed crop")
    run(only_new=True)
    assert store.indexed(con, u) and not frame.exists()
    assert not con.execute("select 1 from clips where uuid=?", (u,)).fetchone()
    assert not con.execute("select 1 from videos_done where uuid=?", (u,)).fetchone()


def test_a_source_rename_keeps_the_cached_revision(con, lib, source, monkeypatch):
    from photosearch import embed

    run(only_new=True)
    u = lib["beach0"]
    p = source.assets[u]
    before = con.execute("select revision, vec from photos where uuid=?", (u,)).fetchone()
    original = Path(p.path)
    renamed = original.rename(original.with_name("renamed.jpg"))
    p.path, p.path_derivatives = str(renamed), [str(renamed)]

    def unexpected_model():
        pytest.fail("a move should not run the model")

    monkeypatch.setattr(embed, "model", unexpected_model)
    run(only_new=True)
    assert con.execute("select src, source_path, revision, vec from photos where uuid=?", (u,)).fetchone() == (
        str(renamed), str(renamed), *before)


def test_empty_wal_does_not_change_library_stamp(source):
    before = store.library_stamp(source.pdb.library_path)
    wal = source.db.with_name(source.db.name + "-wal")
    wal.touch()
    assert store.library_stamp(source.pdb.library_path) == before
    wal.write_bytes(b"WAL content")
    assert store.library_stamp(source.pdb.library_path) != before


def test_a_folder_file_edit_wakes_the_watcher(con, tmp_path, monkeypatch):
    from PIL import Image

    root = tmp_path / "scans"
    root.mkdir()
    photo = root / "scan.jpg"
    Image.new("RGB", (45, 90), "red").save(photo)
    con.execute("delete from photos"); con.commit()
    m = Model()
    m.proc.image_seq_length = 280
    monkeypatch.setattr(index.embed, "model", lambda: m)
    run(library=str(root))
    assert watch.job(con) is None

    folder_mtime = root.stat().st_mtime_ns
    Image.new("RGB", (90, 45), "blue").save(photo)
    assert root.stat().st_mtime_ns == folder_mtime
    assert watch.job(con) == ("new", 1, watch.COMMAND)
