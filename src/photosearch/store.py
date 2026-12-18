"""The index: photos with their vectors and what Photos knows about them, in data/index.sqlite."""
import contextlib, hashlib, json, os, re, sqlite3, threading, time
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple
from unicodedata import normalize

import numpy as np

from . import config
from .config import DATA, DB, DIM, LIBRARY
from .shared import managed_path, open_private, private_directory


def unicode_fold(value):
    return normalize("NFC", normalize("NFC", value).casefold()) if isinstance(value, str) else None


def db(path=None):
    con = private_db(path or DB, check_same_thread=False)
    con.create_function("unicode_fold", 1, unicode_fold, deterministic=True)
    con.execute("pragma journal_mode=wal")  # lets `serve` read while `index` writes
    con.execute("""create table if not exists photos(
        uuid text primary key, date text, kind text, title text, place text,
        persons text, albums text, labels text, src text, vec blob)""")
    additions = dict(lat="real", lon="real", geo="text", flags="text", faces="text", quick="integer",
                     source_path="text", revision="text")
    if additions.keys() - photo_columns(con):
        # Thumbnail requests can arrive together on the first open of an older index.
        with con:
            con.execute("begin immediate")
            for c in additions.keys() - photo_columns(con):
                con.execute(f"alter table photos add column {c} {additions[c]}")
    # Let polling count rows without reading vector pages, and serve date ranges and DATED from the index.
    con.execute("create index if not exists photos_quick on photos(quick)")
    con.execute("create index if not exists photos_date on photos(date)")
    # Scan names and places without reading rows that hold vectors. Progress reads just the video IDs.
    con.execute("create index if not exists photos_people_places on photos(persons, place, uuid)")
    con.execute("create index if not exists photos_video on photos(uuid) where kind='video'")
    con.execute("create table if not exists meta(key text primary key, value text)")
    # dates I gave photos whose date in Photos is a placeholder (dates.py), with the date Photos has
    con.execute("""create table if not exists redated(uuid text primary key, date text, photos_date text,
                   precision text, how text, at text)""")
    # each video's sound and its later frames (videos.py)
    con.execute("create table if not exists clips(uuid text, kind text, t real, vec blob, primary key(uuid, kind, t))")
    con.execute("create table if not exists videos_done(uuid text primary key, frames int, sounds int, error text, at text)")
    # old photos I'll shoot again (recreate.py): state todo or done, match the new shot, no the shots that weren't it
    con.execute("""create table if not exists recreate(uuid text primary key, person text, picked text, state text,
                   match text, no text)""")
    # Photos' labels as the model reads them, for "what it sees" (why.py)
    con.execute("create table if not exists words(word text primary key, vec blob)")
    # family picks (picks.py): who loved which photo, and when
    con.execute("create table if not exists picks(uuid text, who text, at text, primary key(uuid, who))")
    # the portrait I chose for someone (people.py), instead of the one picked for them
    con.execute("create table if not exists portrait(name text primary key, uuid text, at text)")
    # the words in each photo, as Vision reads them (text.py); '' when it found none
    con.execute("create table if not exists texts(uuid text primary key, text text, at text)")
    # photos in the library that `index` couldn't read, and when it last tried
    con.execute("create table if not exists skipped(uuid text primary key, reason text, at text)")
    _init_cache_revisions(con)
    return con


def private_db(path, **options):
    """Make the original SQLite file private before SQLite creates journals beside it."""
    if os.fspath(path) == ":memory:":
        con = sqlite3.connect(":memory:", **options)
        con.execute("pragma trusted_schema=off")
        return con
    path = Path(path)
    generation = path.parent.parent == DATA and path.parent.name.startswith(MEDIA_PREFIX)
    if path.parent == DATA or generation:
        private_directory(path.parent, restrict_existing=generation or DATA == config.ROOT / "data")
    else:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open_private(path, os.O_RDWR | os.O_CREAT, "r+b"):
        pass
    for suffix in ("-wal", "-shm", "-journal"):
        try:
            with open_private(path.with_name(path.name + suffix), os.O_RDONLY, "rb"):
                pass
        except FileNotFoundError:
            pass
    con = sqlite3.connect(path, **options)
    con.execute("pragma trusted_schema=off")
    return con


def _init_cache_revisions(con):
    # The revision rows and their triggers appear together, including on concurrent first opens.
    if con.execute("select 1 from sqlite_schema where type='table' and name='cache_revisions'").fetchone():
        return
    with con:
        con.execute("begin immediate")
        con.execute("""create table if not exists cache_revisions(
            id integer primary key check (id = 1), vectors blob not null, metadata blob not null,
            membership blob not null, clips blob not null)""")
        con.execute("insert or ignore into cache_revisions values(1, randomblob(16), randomblob(16), "
                    "randomblob(16), randomblob(16))")
        # SQLite rolls these writes back with the source rows. A fresh token also distinguishes databases and
        # prevents cache hits on one transaction's revision after it rolled back and another wrote in its place.
        for table, revision in (("photos", "metadata"), ("redated", "metadata"), ("clips", "clips")):
            for action in ("insert", "update", "delete"):
                change = f"{revision}=randomblob(16)"
                if table == "photos" and action != "update":
                    change += ", vectors=randomblob(16), membership=randomblob(16)"
                elif table == "photos":
                    # The matrix reads vectors in row order. Changing a rowid or UUID can replace another photo.
                    change += (", vectors=case when old.rowid is not new.rowid or old.uuid is not new.uuid "
                               "or old.vec is not new.vec or old.quick is not new.quick "
                               "then randomblob(16) else vectors end, "
                               "membership=case when old.rowid is not new.rowid or old.uuid is not new.uuid "
                               "then randomblob(16) else membership end")
                con.execute(f"""create trigger if not exists cache_{table}_{action} after {action} on {table}
                    begin update cache_revisions set {change} where id=1; end""")


def cache_revision(con, *, clips=False):
    """Version of the photo matrix or the video moment matrix and its photo membership join."""
    fields = "membership, clips" if clips else "vectors"
    return con.execute(f"select {fields}, (select value from meta where key='visibility') "
                       "from cache_revisions where id=1").fetchone()


def metadata_revision(con):
    """Version of metadata used to select, group or label already cached vectors."""
    return con.execute("select metadata from cache_revisions where id=1").fetchone()[0]


MEDIA_PREFIX = ".index-media-"


def media_root(con):
    """The media directory published by this index, or the data folder for an older index."""
    row = con.execute("select value from meta where key='media_generation'").fetchone()
    if not row:
        return DATA
    name = row[0]
    if not re.fullmatch(re.escape(MEDIA_PREFIX) + r"[0-9a-f]{32}", name):
        raise ValueError("invalid media generation in index")
    return managed_path(DATA, name)


def photo_columns(con):
    return {r[1] for r in con.execute("pragma table_info(photos)")}


def video_counts(con):
    total, read, failed = con.execute("""
        select count(*), count(case when d.uuid is not null and d.error is null then 1 end), count(d.error)
        from photos p left join videos_done d using (uuid)
        where p.kind='video'
    """).fetchone()
    return dict(total=total, read=read, pending=total-read, failed=failed)


def coverage(con):
    """How much of the library search can find so far, and what each gap needs: what an agent or `photosearch status`
    can tell the user. Only the gaps are listed under "gaps", each with the command that fills it."""
    one = lambda sql: con.execute(sql).fetchone()[0]
    photos = one("select count(*) from photos where kind='photo'")
    video = video_counts(con)
    gaps, lib = [], library_uuids()
    if lib is not None:  # what's in Photos that `index` hasn't seen yet, and what's left of photos deleted there
        have, tried = ({u for (u,) in con.execute(f"select uuid from {t}")} for t in ("photos", "skipped"))
        if n := len(lib - have - tried):
            gaps.append(dict(gap="new in Photos since the last index", n=n, fix="`photosearch index`"))
        if n := len(have - lib):
            gaps.append(dict(gap="hidden or removed from the library, still found by search", n=n,
                             fix="`photosearch index` removes them"))
    if n := one("select count(*) from skipped"):
        why = dict(con.execute("select reason, count(*) from skipped group by reason order by 2 desc").fetchall())
        gaps.append(dict(gap="not indexed", n=n, why=why, fix="Run `photosearch index --retry-skipped` after making "
                         "previews available or repairing files that could not be decoded"))
    if n := one("select count(*) from photos where quick"):
        gaps.append(dict(gap="quick first vectors, slightly less exact", n=n, fix="`photosearch index` redoes them"))
    if video["pending"]:
        from .videos import ffmpeg_available
        fix = "install ffmpeg (`brew install ffmpeg`), then " if not ffmpeg_available() else ""
        fix += "run `photosearch videos` for videos on this Mac or `photosearch videos --icloud` for the rest"
        gaps.append(dict(gap="videos not searchable by sound or later frames yet", n=video["pending"],
                         failed=video["failed"], fix=fix))
    if n := one("select count(*) from photos where kind='photo' and uuid not in (select uuid from texts)"):
        gaps.append(dict(gap='words in photos not read yet (searches in "quotes")', n=n, fix="`photosearch text`"))
    if n := one("select count(*) from photos where faces is null"):
        gaps.append(dict(gap="face positions not read (portraits crop around faces)", n=n, fix="`photosearch index`"))
    return dict(photos=photos, videos=video["total"], gaps=gaps)


# Timestamps shared by 50+ photos aren't real dates: scans, or a camera whose clock was reset (here 1,042 photos
# say 2002-01-01 00:00). Year-based features (time machine, games, year in review) leave these out. Photos I've
# dated (dates.py) have a new date, and their old one stays a placeholder however few photos are left on it.
PLACEHOLDER_COUNT = 50
DATED = (f"date not in (select date from photos group by date having count(*) >= {PLACEHOLDER_COUNT} "
         "union select photos_date from redated)")


def load_matrix(con, where="", params=()):
    rows = con.execute(f"select uuid, vec from photos {where}", params).fetchall()
    if not rows:
        return [], np.zeros((0, DIM), np.float32)
    return [r[0] for r in rows], np.stack([np.frombuffer(r[1], np.float32) for r in rows])


_vecs = (None, [], np.zeros((0, DIM), np.float32), {})

def vectors(con):
    """All vectors, held in memory until their contents, order, membership or visibility change."""
    global _vecs
    stamp = cache_revision(con)
    cached = _vecs
    if cached[0] != stamp:
        uuids, M = load_matrix(con)
        cached = (stamp, uuids, M, {u: i for i, u in enumerate(uuids)})
        # The rows are one SQLite snapshot. Publish them only if the surrounding reads saw the same revision.
        if cache_revision(con) == stamp:
            _vecs = cached
    return cached[1:]


def visible_asset(photo):
    """The ordinary library excludes both Hidden and Recently Deleted."""
    return not (photo.hidden or photo.intrash)


def visible_photos(pdb, **filters):
    return [photo for photo in pdb.photos(intrash=False, **filters) if visible_asset(photo)]


def library_stamp(library):
    """Identify a readable library and the version of its membership on disk."""
    from . import folders
    path = Path(library).resolve()
    if folders.is_folder(path):
        return path, folders.stamp(path)
    if path.is_dir():
        path = path / "database" / "Photos.sqlite"
        if not path.exists():
            path = path.with_name("photos.db")
    elif path.name.lower() == "photos.db" and path.with_name("Photos.sqlite").exists():
        path = path.with_name("Photos.sqlite")
    def changed(st):
        return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns
    main = changed(path.stat())  # must exist, even if there is a WAL
    try:
        wal_stat = path.with_name(path.name + "-wal").stat()
        wal = changed(wal_stat) if wal_stat.st_size else None  # SQLite can create an empty WAL on first read
    except FileNotFoundError:
        wal = None
    return path, main, wal


def scan_library(library, stamp=None, *, allow_partial=False):
    """Read a complete membership snapshot before the caller makes changes to the index."""
    from . import folders
    stamp = library_stamp(library) if stamp is None else stamp
    if not allow_partial and (unavailable := folders.unavailable_links(stamp)):
        raise OSError(folders.incomplete_message(unavailable))
    pdb = photos_db(library)
    photos = visible_photos(pdb)
    by_id = {p.uuid: p for p in photos}
    if len(by_id) != len(photos) or any(not u for u in by_id):
        raise OSError("the library scan returned invalid photo IDs; try again")
    if library_stamp(library) != stamp:
        raise OSError("the library changed during the scan; try again")
    return pdb, by_id


_lib = (None, None)  # (last successful scan's stamp, visible UUIDs)
_library_lock = threading.Lock()
_last_check = None


class LibraryCheck(NamedTuple):
    snapshot: tuple
    last_checked: str | None
    stamp_key: str | None


def checked_library(library, *, max_age=0, indexed_at=None):
    """Read a source at most once per polling interval, retaining the last success on a failed attempt."""
    global _lib, _last_check
    if not library:
        return LibraryCheck((None, None), None, None)
    with _library_lock:
        now = time.monotonic()
        checked = datetime.now(timezone.utc).isoformat()
        prior = _last_check if _last_check and _last_check[0] == library and _last_check[3].snapshot is _lib else None
        if prior and now - prior[1] < max_age and (not indexed_at or indexed_at <= prior[2]):
            return prior[3]
        try:
            stamp = library_stamp(library)
            if _lib[0] != stamp:
                _, photos = scan_library(library, stamp)
                _lib = stamp, frozenset(photos)
            result = LibraryCheck(_lib, checked, stamp_key(stamp))
        except Exception:
            _lib = (None, None)
            result = LibraryCheck(_lib, prior[3].last_checked if prior else None, None)
        _last_check = library, now, checked, result
        return result


def stamp_key(stamp):
    return hashlib.sha256(repr(stamp).encode()).hexdigest()


def record_library_scan(con, stamp):
    """Record a complete source scan in the same transaction as its stamp."""
    con.executemany("insert or replace into meta values(?, ?)", (
        ("library_scan", stamp_key(stamp)), ("library_verified_at", datetime.now(timezone.utc).isoformat())))


def bump_generation(con):
    """Advance the published generation inside the caller's index transaction."""
    con.execute("insert into meta values('index_generation', '1') "
                "on conflict(key) do update set value=cast(value as int)+1")


def library_changed(con):
    """A successful scan has observed a different source, even if the UUIDs are unchanged."""
    row = con.execute("select value from meta where key='library_scan'").fetchone()
    stamp = _lib[0]
    return stamp is not None and (row is None or row[0] != stamp_key(stamp))


def library_uuids():
    """Visible UUIDs, including an empty set after a complete empty scan. None means the source is unavailable."""
    return checked_library(index_library()).snapshot[1]


def register(con):
    """Note this index in config.REGISTRY: its data folder, library and size. Every copy on this Mac reads it."""
    from datetime import date
    from .shared import updating
    lib, n = index_library(con), con.execute("select count(*) from photos").fetchone()[0]
    if lib:
        with updating(config.REGISTRY) as known:
            known[str(DATA.resolve())] = dict(library=lib, items=n, at=date.today().isoformat())


def other_indexes(library):
    """[(data folder, items)] of this Mac's other indexes of `library` that are still there, biggest first."""
    try:
        known = json.loads(config.REGISTRY.read_text())
    except (OSError, ValueError):
        return []
    same = lambda a, b: Path(a).resolve() == Path(b).resolve()
    return sorted(((d, e["items"]) for d, e in known.items() if not same(d, DATA) and same(e.get("library", ""), library)
                   and (Path(d) / "index.sqlite").exists()), key=lambda x: -x[1])


def index_library(con=None):
    """The Photos library this index was built from (recorded by `photosearch index`), or None for an older index."""
    if con is None:
        with contextlib.closing(db()) as con:
            return index_library(con)
    row = con.execute("select value from meta where key='library'").fetchone()
    return row[0] if row else None


def photos_db(library=None):
    """The Photos library: the one given, else the one this index was built from, else the system library. So a
    second data folder (PHOTOSEARCH_DATA, e.g. a demo) always reads its own library. A folder of photos instead of a
    Photos library is read by folders.py, with the same fields."""
    from . import folders
    library = library or index_library()
    if library and folders.is_folder(library):
        return folders.Folder(library)
    import osxphotos
    if library:
        return osxphotos.PhotosDB(dbfile=library)
    try:
        return osxphotos.PhotosDB()
    except FileNotFoundError:  # newer Photos doesn't record the last library where osxphotos looks
        from osxphotos.utils import get_system_library_path
        return osxphotos.PhotosDB(dbfile=get_system_library_path() or str(LIBRARY))


def default_library():
    from osxphotos.utils import get_last_library_path, get_system_library_path
    return get_last_library_path() or get_system_library_path() or str(LIBRARY)


def indexed(con, uuid):
    return con.execute("select 1 from photos where uuid=?", (uuid,)).fetchone() is not None


def indexed_ids(con, uuids):
    return {u for (u,) in con.execute("select uuid from photos where uuid in (select value from json_each(?))",
                                     (json.dumps(list(uuids)),))}


def thumbnail_stamp(path):
    """Identify the exact on-disk thumbnail, including atomic replacement at the same name."""
    try:
        st = path.stat()
        return [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns]
    except OSError:
        return None


_ar = {}


def aspect(uuid, thumbs):
    """Width / height of the thumbnail (it keeps the photo's shape), so the page can lay out rows before images load."""
    path = thumbs / f"{uuid}.jpg"
    stamp = thumbnail_stamp(path)
    cached = _ar.get(path)
    if cached is None or cached[0] != stamp:
        try:
            from PIL import Image
            with Image.open(path) as image:
                w, h = image.size
            cached = _ar[path] = (stamp, round(w / h, 3))
        except OSError:
            return 1.0
    return cached[1]


def photo_info(con, uuids):
    # For a page of results, indexed lookups can stop at the 50th identical timestamp.
    undated = ("date in (select photos_date from redated) or exists (select 1 from photos same "
               f"where same.date=photos.date limit 1 offset {PLACEHOLDER_COUNT - 1})")
    rows = con.execute(f"select uuid, date, kind, place, persons, lat, lon, ({undated}), "
                       "(select precision from redated r where r.uuid = photos.uuid) from photos "
                       "where uuid in (select value from json_each(?))", (json.dumps(list(uuids)),))
    thumbs = media_root(con) / "thumbs"
    return {r[0]: dict(uuid=r[0], date=r[1][:10], kind=r[2], place=r[3], persons=json.loads(r[4]), lat=r[5], lon=r[6],
                       ar=aspect(r[0], thumbs), **({"undated": True} if r[7] else {}),
                       **({"approx": r[8]} if r[8] in ("month", "year") else {})) for r in rows}


def vec_of(con, uuid):
    row = con.execute("select vec from photos where uuid=?", (uuid,)).fetchone()
    if not row:
        raise LookupError(f"{uuid} not indexed")
    return np.frombuffer(row[0], np.float32)


class ThreadCon:
    """A connection per thread. The server answers requests in parallel, and queries interleaved on one shared
    sqlite connection hand back each other's rows."""
    def __init__(self):
        self.local = threading.local()

    def __getattr__(self, name):
        if not hasattr(self.local, "con"):
            self.local.con = db()
        return getattr(self.local.con, name)
