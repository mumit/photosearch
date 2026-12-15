"""A rebuild uses synthetic source assets and leaves author-owned and live data intact on failure."""
import shutil
from contextlib import closing
from pathlib import Path

import pytest
from PIL import Image

from photosearch import config, dates, dupes, embed, index, rebuild, search, shared, store, stories, text
from server import Server
from test_index import Model, run as _index
from test_text import vision  # noqa: F401
from test_visibility import source  # noqa: F401


@pytest.fixture
def local_source(con, source, monkeypatch):  # noqa: F811
    monkeypatch.setattr(index, "embed_videos", lambda con, pdb: None)
    con.executemany("update photos set src=? where uuid=?", [(p.path, u) for u, p in source.assets.items()])
    con.execute("insert into meta values('vision_tokens', '280')")
    con.commit()
    return source


def run(**options):
    _index(**dict(dict(rebuild=True, no_videos=False, only_new=False), **options))


def test_rebuild_preserves_searchable_text_on_failure_and_accepts_a_blank_edit(con, lib, local_source, vision):
    u = lib["beach0"]
    con.execute("insert into texts values (?, 'RECEIPT123', '')", (u,))
    con.commit()
    assert text.written_in(con, ["RECEIPT123"]) == {u}
    with pytest.raises(LookupError, match="Vision did not finish reading 1 photos with searchable text"):
        run()
    assert store.media_root(con) == config.DATA
    assert text.written_in(con, ["RECEIPT123"]) == {u}

    edited = Path(local_source.assets[u].path).with_name("cropped.jpg")
    Image.new("RGB", (45, 90), "white").save(edited)
    local_source.assets[u].path_edited = str(edited)
    local_source.assets[u].hasadjustments = True
    vision.ok = True
    run()
    assert store.media_root(con) != config.DATA
    assert con.execute("select text from texts where uuid=?", (u,)).fetchone() == ("",)
    assert not text.written_in(con, ["RECEIPT123"])


def test_rebuild_rejects_targeted_retry(con, local_source):
    with pytest.raises(LookupError, match="Run --rebuild and --retry-skipped separately"):
        run(skipped="only")
    assert store.media_root(con) == config.DATA


@pytest.mark.parametrize("rebuilt", [False, True])
def test_thumbnail_repair_uses_the_active_directory(con, lib, local_source, rebuilt):
    if rebuilt:
        run()
    thumb = store.media_root(con) / "thumbs" / f"{lib['beach0']}.jpg"
    with closing(Server()) as server:
        shutil.rmtree(thumb.parent)
        assert server.get(f"/thumb/{thumb.name}")[0] == 404
        index.cmd_thumbs(None)
        status, _, jpeg = server.get(f"/thumb/{thumb.name}")
        assert status == 200
        thumb.write_bytes(jpeg[:len(jpeg) // 2])  # valid headers alone are insufficient
        index.cmd_thumbs(None)
        assert server.get(f"/thumb/{thumb.name}")[2] == jpeg


def test_thumbnail_repair_reports_unavailable_sources(con, lib, local_source):
    u = lib["beach0"]
    Path(local_source.assets[u].path).unlink()
    (config.THUMBS / f"{u}.jpg").unlink()
    with pytest.raises(LookupError, match="Could not repair 1 thumbnail.*Make the source images available"):
        index.cmd_thumbs(None)


def test_rebuild_publishes_for_running_readers_and_preserves_legacy_choices(con, lib, local_source, monkeypatch):
    photo, hidden = lib["beach0"], lib["beach1"]
    old_date = local_source.assets[photo].date.isoformat()
    date = "2001-03-03T12:00:00"
    con.execute("delete from meta where key='library'")  # a legacy index only has paths inside the library
    con.execute("insert into picks values(?, 'Sam', '')", (photo,))
    con.execute("insert into portrait values('Sam', ?, '')", (photo,))
    con.execute("insert into recreate values(?, 'Sam', '', 'todo', null, '[]')", (photo,))
    con.execute("insert into redated values(?, ?, ?, 'day', '', '')", (photo, date, old_date))
    con.execute("insert into words select 'dog', vec from photos where uuid=?", (photo,))
    con.commit()
    story = dict(id="story-keep", title="Keep my story", made_by="you", chapters=[])
    stories.save_review(story)
    cleanup = dict(nope=["example"], sent=[hidden], keep={"example": photo})
    shared.write_json(dupes.CLEANUP, cleanup)

    before = store.vectors(con)[1]
    old_jpeg = (config.THUMBS / f"{photo}.jpg").read_bytes()
    local_source.assets[hidden].hidden = True
    monkeypatch.setattr(embed, "VISION_TOKENS", 140)
    real_validate = rebuild.validate
    with closing(Server()) as server:
        assert server.get(f"/thumb/{photo}.jpg")[2] == old_jpeg

        def validate(live, stage, visible, media):
            assert store.vectors(live)[1] is before
            assert server.get(f"/thumb/{hidden}.jpg")[0] == 200
            assert [r[2] for r in stage.execute("pragma index_info(photos_date)")] == ["date"]
            with store.db() as author:
                dates.set_date(author, [photo], 2002, 4, 5)
            real_validate(live, stage, visible, media)

        monkeypatch.setattr(rebuild, "validate", validate)
        run()

        active = store.media_root(con)
        assert active != config.DATA and not (active / rebuild.CANDIDATE).exists()
        assert store.vectors(con)[1] is not before
        assert server.get(f"/thumb/{photo}.jpg")[2] == (active / "thumbs" / f"{photo}.jpg").read_bytes()
        assert server.get(f"/thumb/{hidden}.jpg")[0] == 404
        assert not (config.THUMBS / f"{hidden}.jpg").exists()

    assert store.index_library(con) == str(local_source.db.parent.parent)
    assert con.execute("select value from meta where key='vision_tokens'").fetchone() == ("140",)
    assert con.execute("select date from photos where uuid=?", (photo,)).fetchone() == ("2002-04-05T12:00:00",)
    assert search.filtered(con, after="2002-04-05", before="2002-04-06")[0] == [photo]
    assert con.execute("select uuid, photos_date from redated").fetchone() == (photo, old_date)
    assert con.execute("select uuid, who from picks").fetchone() == (photo, "Sam")
    assert con.execute("select uuid, name from portrait").fetchone() == (photo, "Sam")
    assert con.execute("select uuid, state from recreate").fetchone() == (photo, "todo")
    assert con.execute("select count(*) from words").fetchone() == (0,)
    assert stories.load_review(con, story["id"])["title"] == story["title"]
    assert dupes.cleanup_state() == cleanup
    dates.undo(con, [photo])
    assert con.execute("select date from photos where uuid=?", (photo,)).fetchone() == (old_date,)


@pytest.mark.parametrize("failure", ["encode", "validation", "publication"])
def test_rebuild_failure_leaves_live_data_and_can_be_retried(con, lib, local_source, monkeypatch, failure):
    photo = lib["beach0"]
    old_thumb = config.THUMBS / f"{photo}.jpg"
    before = (store.vectors(con)[1], old_thumb.read_bytes())
    monkeypatch.setattr(embed, "VISION_TOKENS", 140)

    def interrupted(*args, **kwargs):
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        if failure == "encode":
            patch.setattr(Model, "encode", interrupted)
        elif failure == "validation":
            verify = rebuild.validate

            def corrupt(live, stage, visible, media):
                (media / "thumbs" / f"{photo}.jpg").write_bytes(b"not an image")
                verify(live, stage, visible, media)

            patch.setattr(rebuild, "validate", corrupt)
        else:
            patch.setattr(rebuild, "apply_dates", interrupted)
        with pytest.raises(LookupError if failure == "validation" else KeyboardInterrupt):
            run()

    assert store.vectors(con)[1] is before[0] and old_thumb.read_bytes() == before[1]
    assert con.execute("select value from meta where key='vision_tokens'").fetchone() == ("280",)
    assert not list(config.DATA.glob(f"{store.MEDIA_PREFIX}*"))

    # A process killed before its exception handler runs can leave a stage behind.
    abandoned = config.DATA / (store.MEDIA_PREFIX + "f" * 32)
    abandoned.mkdir()
    shutil.copy(old_thumb, abandoned / "old.jpg")
    run()
    assert store.media_root(con) != config.DATA
    assert not abandoned.exists()


def test_missing_previous_assets_refuse_to_publish(con, lib, local_source, monkeypatch):
    photo = lib["beach0"]
    Path(local_source.assets[photo].path).unlink()
    monkeypatch.setattr(embed, "VISION_TOKENS", 140)

    with pytest.raises(LookupError, match="1 previously indexed assets"):
        run()

    assert store.indexed(con, photo)
    assert (config.THUMBS / f"{photo}.jpg").is_file()
    assert con.execute("select value from meta where key='vision_tokens'").fetchone() == ("280",)


@pytest.mark.parametrize("change", ["unrelated", "hidden", "renamed", "preview renamed"])
def test_rebuild_rechecks_source_database_changes(con, lib, local_source, monkeypatch, change):
    real_validate = rebuild.validate

    def validate(live, stage, visible, media):
        real_validate(live, stage, visible, media)
        local_source.db.write_text("new database contents")
        asset = local_source.assets[lib["beach0"]]
        if change == "hidden":
            asset.hidden = True
        elif change == "renamed":
            renamed = Path(asset.path).with_name("renamed.jpg")
            Path(asset.path).rename(renamed)
            asset.path = str(renamed)
            asset.path_derivatives = [str(renamed)]
        elif change == "preview renamed":
            # A derivative can change names while the original does not.
            renamed = Path(asset.path).with_name("preview.jpg")
            renamed.hardlink_to(asset.path)
            asset.path_derivatives = [str(renamed)]

    monkeypatch.setattr(rebuild, "validate", validate)
    if change != "unrelated":
        with pytest.raises(LookupError, match="library changed during the rebuild"):
            run()
        assert store.media_root(con) == config.DATA
    else:
        run()
        assert store.media_root(con) != config.DATA
        assert con.execute("select value from meta where key='library_scan'").fetchone() == (
            store.stamp_key(store.library_stamp(local_source.db.parent.parent)),
        )
