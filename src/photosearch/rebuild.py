"""Stage an index and publish its derived data in one SQLite transaction."""
import re
import shutil
import sqlite3
from contextlib import closing
from copy import copy
from pathlib import Path
from uuid import uuid4

import numpy as np

from . import folders
from .config import DATA, DIM
from .dates import apply as apply_dates
from .images import verify_jpeg
from .index import META_COLS, asset_source, index, index_source, meta, updated_revision
from .shared import held, managed_path, private_directory
from .store import MEDIA_PREFIX, bump_generation, db, library_stamp, media_root, record_library_scan, register, scan_library

DERIVED = ("photos", "skipped", "clips", "videos_done", "texts", "words")
SETTINGS = ("model", "vision_tokens", "library", "visibility", "indexed", "library_scan",
            "library_verified_at", "visibility_cleanup", "media_generation")
CANDIDATE = "candidate.sqlite"
CHANGED = "the library changed during the rebuild; try again"


def discard(directory):
    try:
        shutil.rmtree(directory)
    except FileNotFoundError:
        pass


def retire_legacy_media():
    uid = r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"
    for directory, suffix in (("thumbs", r"(?:\.part)?\.jpg"), ("large", r"\.(?:jpg|part)"),
                              ("previews", r"(?:\.part)?\.jpg"), ("faces", r"-[0-9a-f]+\.jpg"),
                              ("frames", r"")):
        parent = DATA / directory
        if parent.is_symlink():
            continue
        for entry in parent.glob("*"):
            if re.fullmatch(uid + suffix, entry.name):
                if directory == "frames" and entry.is_dir() and not entry.is_symlink():
                    discard(entry)
                else:
                    entry.unlink(missing_ok=True)
    for name in ("sharpness.json", "galaxy.json"):
        (DATA / name).unlink(missing_ok=True)


def clean_media(con):
    """Remove abandoned builds and old derived media after a committed switch. The caller holds the index lock."""
    with held("asset-media"):
        active = media_root(con)
        for directory in DATA.glob(f"{MEDIA_PREFIX}*"):
            if (directory != active and directory.is_dir() and not directory.is_symlink()
                and re.fullmatch(re.escape(MEDIA_PREFIX) + r"[0-9a-f]{32}", directory.name)):
                discard(directory)
        if active != DATA:
            for suffix in ("", "-shm", "-wal"):
                (active / (CANDIDATE + suffix)).unlink(missing_ok=True)
            if con.execute("select 1 from meta where key='retire_legacy_media'").fetchone():
                retire_legacy_media()
                with con:
                    con.execute("delete from meta where key='retire_legacy_media'")


def validate(con, stage, visible, media):
    """Reject a corrupted or incomplete candidate before touching the live index."""
    check = stage.execute("pragma quick_check").fetchall()
    if check != [("ok",)]:
        raise ValueError("the rebuilt index did not pass SQLite's integrity check")
    if not stage.execute("select 1 from meta where key='library_scan'").fetchone():
        raise ValueError("the rebuilt index did not finish scanning the library")
    indexed = {u for (u,) in stage.execute("select uuid from photos")}
    skipped = {u for (u,) in stage.execute("select uuid from skipped")}
    if indexed | skipped != visible or indexed & skipped:
        raise ValueError("the rebuilt index did not account for every visible asset")
    old = {u for (u,) in con.execute("select uuid from photos")}
    if missing := (old & visible) - indexed:
        raise ValueError(f"{len(missing):,} previously indexed assets could not be read. Make their originals or "
                         "previews available on this Mac and run the rebuild again.")
    old_clips = {(u, kind) for u, kind in con.execute("select distinct uuid, kind from clips") if u in indexed}
    clips = {(u, kind) for u, kind in stage.execute("select distinct uuid, kind from clips")}
    if missing_clips := old_clips - clips:
        raise ValueError(f"{len({u for u, _ in missing_clips}):,} videos lost searchable frames or sound. Make those "
                         "videos available on this Mac and run the rebuild again.")
    read = {u for (u,) in stage.execute("select uuid from texts")}
    if missing_text := {u for (u,) in con.execute("select uuid from texts where text != ''")
                        if u in indexed and u not in read}:
        raise ValueError(f"Vision did not finish reading {len(missing_text):,} photos with searchable text. "
                         "Run the rebuild again when Vision is responding.")
    for table in ("photos", "clips"):
        for (blob,) in stage.execute(f"select vec from {table}"):
            if not blob or len(blob) != DIM * 4 or not np.isfinite(np.frombuffer(blob, np.float32)).all():
                raise ValueError(f"invalid embeddings in the rebuilt {table} table")
    for u in indexed:
        if Path(u).name != u or u in ("", ".", ".."):
            raise ValueError("invalid photo ID in the rebuilt index")
        verify_jpeg(managed_path(media, "thumbs", f"{u}.jpg"))
    for u, t in stage.execute("select uuid, t from clips where kind='frame'"):
        if u not in indexed:
            raise ValueError("the rebuilt index contains a frame without a video")
        verify_jpeg(managed_path(media, "frames", u, f"{int(t)}.jpg"))


def verified_stamp(stage, library, stamp, visible, media):
    """A Photos database write can be unrelated to the assets in the replacement."""
    final = library_stamp(library)
    if final == stamp:
        return stamp
    _, assets = scan_library(library, final)
    if assets.keys() != visible:
        raise ValueError(CHANGED)
    for u, revision, source, src, *recorded in stage.execute(
            f"select uuid, revision, source_path, src, {META_COLS} from photos"):
        p = assets[u]
        if isinstance(p, folders.File):
            p.preview_dir = media / "previews"
        observed_source, preview, current = asset_source(p)
        _, changed = updated_revision(revision, current)
        # Photos can rename a derivative without changing its inode. Generated previews live in this stage.
        moved_preview = (not isinstance(p, folders.File) and not Path(src).is_relative_to(media) and src != preview)
        if changed or source != observed_source or moved_preview or meta(p) != tuple(recorded):
            raise ValueError(CHANGED)
    with stage:
        record_library_scan(stage, final)
    return final


def publish(con, media, library, stamp):
    """Switch the derived tables and media directory together. Authored rows stay in the live database."""
    con.execute("attach database ? as rebuilt", (str(media / CANDIDATE),))
    try:
        with held("asset-media"), con:
            con.execute("begin immediate")
            if library_stamp(library) != stamp:
                raise ValueError(CHANGED)
            old_media = media_root(con)
            # Retain a fetched original only when the old and new rows describe the same asset revision.
            for u, in con.execute("select p.uuid from photos p join rebuilt.photos r using(uuid) "
                                  "where p.revision is not null and p.revision = r.revision"):
                full = managed_path(old_media, "large", f"{u}.jpg")
                if full.is_file():
                    dest = managed_path(media, "large", full.name)
                    private_directory(dest.parent, restrict_existing=True)
                    dest.hardlink_to(full)
            columns = f"uuid, {META_COLS}, src, vec, quick, source_path, revision"
            for table in DERIVED:
                con.execute(f"delete from main.{table}")
                if table == "photos":
                    con.execute(f"insert into main.photos ({columns}) select {columns} from rebuilt.photos order by rowid")
                else:
                    con.execute(f"insert into main.{table} select * from rebuilt.{table}")
            slots = ",".join("?" * len(SETTINGS))
            con.execute(f"delete from main.meta where key in ({slots})", SETTINGS)
            con.execute(f"insert into main.meta select * from rebuilt.meta where key in ({slots})", SETTINGS)
            if old_media == DATA:
                con.execute("insert or ignore into main.meta values('retire_legacy_media', 'yes')")
            bump_generation(con)
            apply_dates(con)
    finally:
        con.execute("detach database rebuilt")


def rebuild(con, a):
    if a.limit is not None or a.quick or a.only_new or a.no_videos:
        raise LookupError("--rebuild needs a full index. Omit --limit, --quick, --only-new and --no-videos.")
    if getattr(a, "skipped", None):
        raise LookupError("Run --rebuild and --retry-skipped separately.")
    library, original, _ = index_source(con, a)
    a = copy(a)
    a.library = library
    a.here = True
    media = DATA / f"{MEDIA_PREFIX}{uuid4().hex}"
    print("Building a replacement index. Search continues to use the current index until this one is verified.",
          flush=True)
    try:
        with closing(db(media / CANDIDATE)) as stage:
            with stage:
                stage.execute("insert into meta values('media_generation', ?)", (media.name,))
                if original:
                    stage.execute("insert into meta values('library', ?)", (original,))
            library, stamp, visible = index(stage, a, staging=True)
            validate(con, stage, visible, media)
            stamp = verified_stamp(stage, library, stamp, visible, media)
        publish(con, media, library, stamp)
    except (OSError, ValueError, sqlite3.DatabaseError) as ex:
        raise LookupError(f"Could not rebuild the index: {ex}") from ex
    finally:
        if media_root(con) != media:
            discard(media)
    clean_media(con)
    register(con)
    print("Rebuilt index published.")
