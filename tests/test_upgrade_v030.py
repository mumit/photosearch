"""Open the synthetic v0.3.0 data folder with the current app, with no Photos source or model."""

from contextlib import closing
import json
from pathlib import Path
import shutil
import sqlite3

from PIL import Image

from library import axis
from photosearch import albums, config, dates, index, people, picks, search, store, stories, videos


FIXTURE = Path(__file__).parent / "fixtures" / "v030"
CORRECTED, ALTERNATIVE, UNDATED, VIDEO = [f"00000000-0000-0000-0000-{i:012d}" for i in range(1, 5)]
PLACEHOLDER = "2002-01-01T00:00:00-08:00"
CORRECTED_AT = "2004-06-15T12:00:00-08:00"
JUNE_PHOTOS = dict(kind="photo", after="2004-06-01", before="2004-07-01")


def test_upgrade_v030_keeps_the_index_and_saved_choices(tmp_path, monkeypatch):
    data = tmp_path / "data"
    shutil.copytree(FIXTURE, data, ignore=shutil.ignore_patterns("index.sql"))
    monkeypatch.setattr(config, "DATA", data)
    monkeypatch.setattr(store, "DATA", data)
    monkeypatch.setattr(store, "DB", data / "index.sqlite")
    monkeypatch.setattr(albums, "ALBUMS", data / "albums")
    monkeypatch.setattr(stories, "REVIEWS", data / "reviews")

    with closing(sqlite3.connect(store.DB)) as legacy:
        legacy.executescript((FIXTURE / "index.sql").read_text())
    thumbs = data / "thumbs"
    frames = data / "frames" / VIDEO
    thumbs.mkdir()
    frames.mkdir(parents=True)
    image = Image.new("RGB", (60, 40), "teal")
    image.save(thumbs / f"{CORRECTED}.jpg")
    image.save(frames / "6.jpg")

    legacy_story = stories.REVIEWS / "2004.json"
    original_story = legacy_story.read_bytes()
    original_album = json.loads((albums.ALBUMS / "seacliff.json").read_text())
    with closing(store.db()) as reader:
        # Opening the old data folder migrates it in place. The legacy media paths still work.
        index.check_settings(reader)
        assert store.index_library(reader) == "/synthetic/Release Test.photoslibrary"
        assert store.media_root(reader) == data
        assert {"source_path", "revision"} <= store.photo_columns(reader)
        assert {"photos_quick", "photos_date"} <= {r[1] for r in reader.execute("pragma index_list(photos)")}
        assert reader.execute("select quick from photos where uuid=?", (ALTERNATIVE,)).fetchone() == (1,)
        info = store.photo_info(reader, [CORRECTED, UNDATED])
        assert (info[CORRECTED]["date"], info[CORRECTED]["approx"], info[CORRECTED]["ar"]) == ("2004-06-15", "month", 1.5)
        assert info[UNDATED]["undated"] is True
        assert [p["uuid"] for p in search.search(reader, "beach", **JUNE_PHOTOS)] == [CORRECTED, ALTERNATIVE]
        assert [p["uuid"] for p in search.search(reader, 'beach "Ferry Office"')] == [CORRECTED]
        assert search.search(reader, "cake", kind="video")[0]["at"] == 6
        assert videos.frame_list(reader, VIDEO) == [6]

        album = albums.album_view(reader, "seacliff")
        assert album["album"] == dict(original_album, collection_id=album["album"]["collection_id"])
        assert [p["uuid"] for p in album["photos"]] == [CORRECTED]
        story = stories.story_for_editor(reader, "2004")
        chapter = story["chapters"][0]
        assert (story["title"], story["made_by"], chapter["text"]) == ("Summer at Seacliff", "you", "From the family album")
        assert [(p["uuid"], p["caption"]) for p in chapter["photos"]] == [
            (CORRECTED, "Waiting for the ferry"), (ALTERNATIVE, "Exploring the tide pools"),
        ]
        assert legacy_story.read_bytes() == original_story
        saved, _ = stories.edit_review(reader, dict(story, title="Our summer at Seacliff"))
        assert saved["revision"] != story["revision"]

        # A refresh writes to the upgraded DB while the reader's caches are already warm.
        with closing(store.db()) as writer:
            with writer:
                writer.execute("update photos set date=?, vec=? where uuid=?", (PLACEHOLDER, axis("dog").tobytes(), CORRECTED))
                writer.execute("update clips set vec=? where uuid=?", (axis("snow").tobytes(), VIDEO))
            dates.apply(writer)
        assert [p["uuid"] for p in search.search(reader, "beach", **JUNE_PHOTOS)] == [ALTERNATIVE, CORRECTED]
        assert search.search(reader, "snow", kind="video")[0]["at"] == 6
        assert "at" not in search.search(reader, "cake", kind="video")[0]

    with closing(store.db()) as reopened:
        assert reopened.execute("select date, photos_date, precision, how from redated where uuid=?", (CORRECTED,)).fetchone() == (
            CORRECTED_AT, PLACEHOLDER, "month", "from the album",
        )
        assert store.photo_info(reopened, [CORRECTED])[CORRECTED]["date"] == "2004-06-15"
        loved, = picks.picks(reopened)["photos"]
        assert loved["uuid"] == CORRECTED and set(loved["by"]) == {"Ada", "Jun"}
        assert people.chosen(reopened) == {"Ada": CORRECTED}
        assert albums.album_view(reopened, "seacliff")["album"] == album["album"]
        edited = stories.story_for_editor(reopened, "2004")
        assert edited["revision"] == saved["revision"] and edited["title"] == "Our summer at Seacliff"
        assert edited["chapters"] == story["chapters"]
