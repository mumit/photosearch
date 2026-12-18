"""A folder of photos as a library, for photos that aren't in Apple Photos: a drive of scans, Lightroom's folders, a
Google Photos export. `photosearch index --library FOLDER` records it as the data folder's library, and from then
on every command reads it the way they read Photos: `Folder` and `File` answer with the few fields of osxphotos'
PhotosDB and PhotoInfo the app uses (store.photos_db picks the kind), so little else needs to know.

Every image and video under the folder counts, but not inside a Photos library or a hidden folder. A file's id comes
from a SHA-256 digest of the whole file, so moving or renaming one keeps it in the index, and two
copies of a file count once. The date comes from EXIF (with its time zone), a video's from its own tags, else the
file's date; the place from EXIF GPS, named by geonames.py; its albums are the folder it's in; what's in it from
Apple's Vision (LABEL_AT); screenshots are PNGs no camera made, selfies those from a front camera. Mac only: Apple's
ImageIO reads each file's metadata and makes previews of what Pillow can't open (RAW). What's been read is kept in
FILES (by path and file stat, so a later scan only hashes new and changed files), a database of its own so it never
waits on `index` writing the index."""
import json, os, re, stat, subprocess, tempfile, uuid as uuidlib
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timedelta, timezone
from errno import ELOOP, ENOENT, ENOTDIR
from hashlib import file_digest, sha1
from pathlib import Path
from typing import NamedTuple

from .config import DATA
from .shared import held, managed_path, private_directory

LINKS = Path.home() / "Pictures" / "Photosearch albums"  # albums, as folders of links: the photo folder isn't touched
PREVIEWS = DATA / "previews"  # for files Pillow can't read: RAW photos, and videos' first frames
FILES = DATA / "folder.sqlite"  # what's been read from each file, and Vision's labels
PILLOW = {".jpg", ".jpeg", ".heic", ".heif", ".png", ".tif", ".tiff", ".webp", ".gif", ".bmp"}
RAW = {".dng", ".cr2", ".cr3", ".nef", ".arw", ".raf", ".orf", ".rw2", ".pef", ".srw"}
VIDEOS = {".mov", ".mp4", ".m4v", ".3gp", ".3g2", ".avi", ".mpg", ".mts", ".mkv"}
CHUNK = 64 * 1024
LABEL_AT = 0.3  # Vision's confidence for a label: about as many a photo as Photos gives, and most the same (FINDINGS.md)


def is_folder(library):
    """Whether a library path is a folder of photos, not a Photos library (which has its database inside)."""
    p = Path(library)
    if p.suffix.lower() == ".photoslibrary":
        return False
    try:
        mode = p.stat().st_mode
        if not stat.S_ISDIR(mode):
            return False
        for name in ("Photos.sqlite", "photos.db"):
            if (p / "database" / name).exists():
                return False
    except FileNotFoundError:
        return False
    return True


_in_use = {}


def in_use():
    """Whether this data folder's index is of a folder of photos (so there's no Photos app or iCloud to ask)."""
    if DATA not in _in_use:
        from .store import index_library
        if (lib := index_library()) is None:
            return False  # no index yet: don't remember, the first index records which
        _in_use[DATA] = is_folder(lib)
    return _in_use[DATA]


def walk_error(error):
    raise error


def walk(root):
    """os.walk, leaving out hidden folders (and NAS ones: @eaDir, $RECYCLE.BIN), Photos libraries, and the albums
    this app makes as folders of links."""
    for d, dirs, names in os.walk(root, onerror=walk_error):
        dirs[:] = sorted(x for x in dirs if not x.startswith((".", "@", "$")) and not x.endswith(".photoslibrary")
                         and x != "Photosearch albums")
        yield d, names


def files(root):
    """Every photo and video file under root."""
    for d, names in walk(root):
        for n in sorted(names):
            if not n.startswith(".") and Path(n).suffix.lower() in PILLOW | RAW | VIDEOS:
                yield Path(d) / n


def file_entries(root, unavailable):
    """Follow links to regular files. Broken file links can conceal an indexed source."""
    for path in files(root):
        try:
            st = path.stat()
        except OSError as error:
            if error.errno not in (ENOENT, ENOTDIR, ELOOP) or not path.is_symlink():
                raise
            unavailable.append(str(path))
            continue
        if stat.S_ISREG(st.st_mode):
            yield path, st


class FolderStamp(NamedTuple):
    files: tuple
    unavailable: tuple[str, ...]


def stamp(root):
    """Changes when a file is added, removed or edited, even when its folder's mtime is unchanged."""
    unavailable = []
    entries = tuple((str(f), *file_stat(st)) for f, st in file_entries(root, unavailable))
    return FolderStamp(entries, tuple(unavailable))


def unavailable_links(library_stamp):
    return library_stamp[1].unavailable if isinstance(library_stamp[1], FolderStamp) else ()


def incomplete_message(unavailable):
    return (f"Folder scan incomplete. {len(unavailable):,} media links could not be followed. "
            "Restore their targets or remove the broken links, then run `photosearch index` again.")


def legacy_file_id(path, size):
    """The partial hash used by older folder indexes, only needed while adopting their IDs."""
    h = sha1(str(size).encode())
    with open(path, "rb") as f:
        h.update(f.read(CHUNK))
        if size > 2 * CHUNK:
            f.seek(-CHUNK, os.SEEK_END); h.update(f.read(CHUNK))
    return str(uuidlib.UUID(bytes=h.digest()[:16])).upper()


def file_stat(st):
    return st.st_size, st.st_mtime_ns, st.st_dev, st.st_ino, st.st_ctime_ns


def digest_file(path, signature):
    with path.open("rb") as f:
        if file_stat(os.fstat(f.fileno())) != signature:
            raise OSError("a file changed during the folder scan; try again")
        digest = file_digest(f, "sha256").hexdigest()
    if file_stat(path.stat()) != signature:
        raise OSError("a file changed during the folder scan; try again")
    return digest


def image_meta(path):
    """(date, (lat, lon) or None, width, height, flags) from a photo's metadata, read by ImageIO (any format, RAW too).
    flags: "screenshot" for a PNG with no camera's make, "selfie" for a front camera's."""
    import Quartz
    from Foundation import NSURL
    src = Quartz.CGImageSourceCreateWithURL(NSURL.fileURLWithPath_(str(path)), None)
    props = src and Quartz.CGImageSourceCopyPropertiesAtIndex(src, 0, None)
    if not props:
        return None, None, 0, 0, []
    exif, tiff, gps, aux = (props.get(k) or {} for k in ("{Exif}", "{TIFF}", "{GPS}", "{ExifAux}"))
    date = exif_date(exif.get("DateTimeOriginal") or exif.get("DateTimeDigitized") or tiff.get("DateTime"),
                     exif.get("OffsetTimeOriginal") or exif.get("OffsetTime"))
    where = None
    if gps.get("Latitude") is not None and gps.get("Longitude") is not None:
        where = (float(gps["Latitude"]) * (-1 if gps.get("LatitudeRef") == "S" else 1),
                 float(gps["Longitude"]) * (-1 if gps.get("LongitudeRef") == "W" else 1))
    w, h = int(props.get("PixelWidth") or 0), int(props.get("PixelHeight") or 0)
    if int(props.get("Orientation") or 1) in (5, 6, 7, 8):
        w, h = h, w
    lens = str(exif.get("LensModel") or aux.get("LensModel") or "").lower()
    flags = (["screenshot"] if Path(path).suffix.lower() == ".png" and not tiff.get("Make") else []) + \
            (["selfie"] if "front" in lens else [])
    return date, where, w, h, flags


def exif_date(text, offset=None):
    """"2022:04:16 14:54:48" and "-07:00" as a datetime, in this Mac's time zone if EXIF doesn't say; None if unreadable."""
    try:
        d = datetime.strptime(str(text).strip()[:19], "%Y:%m:%d %H:%M:%S")
    except (TypeError, ValueError):
        return None
    if offset:
        try:
            sign, hh, mm = (-1 if offset[0] == "-" else 1), int(offset[1:3]), int(offset[4:6])
            return d.replace(tzinfo=timezone(sign * timedelta(hours=hh, minutes=mm)))
        except (ValueError, IndexError):
            pass
    return d.astimezone()


def video_meta(path):
    """(date, (lat, lon) or None) from a video's own tags, through ffprobe; (None, None) without it."""
    try:
        from .videos import ffmpeg_input
        r = subprocess.run(["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", *ffmpeg_input(path)],
                           capture_output=True, text=True, timeout=30)
        tags = json.loads(r.stdout or "{}").get("format", {}).get("tags", {})
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None, None
    date = None
    for k in ("com.apple.quicktime.creationdate", "creation_time"):  # the first has the local time and its offset
        if v := tags.get(k):
            try:
                date = datetime.fromisoformat(v.replace("Z", "+00:00"))
                date = date if date.tzinfo else date.replace(tzinfo=timezone.utc)
                break
            except ValueError:
                continue
    where = None
    if m := re.match(r"([+-]\d+(?:\.\d+)?)([+-]\d+(?:\.\d+)?)", tags.get("com.apple.quicktime.location.ISO6709", tags.get("location", ""))):
        where = (float(m.group(1)), float(m.group(2)))
    return date, where


def preview(path, uid, video, directory=PREVIEWS):
    """A JPEG preview of a file Pillow can't read: ImageIO's for a RAW photo, the first frame of a video (ffmpeg).
    Made once, kept in PREVIEWS; None if it can't be made."""
    out = managed_path(directory, f"{uid}.jpg")
    if out.exists():
        return str(out)
    private_directory(directory, restrict_existing=True)
    fd, part = tempfile.mkstemp(dir=directory, suffix=".jpg")
    os.close(fd)
    part = Path(part)
    try:
        if video:
            from .videos import ffmpeg_input
            subprocess.run(["ffmpeg", "-nostdin", "-v", "quiet", "-y", "-ss", "0.5", *ffmpeg_input(path), "-frames:v", "1", "-vf",
                            "scale='min(2048,iw)':-2", str(part)], timeout=60, check=True)
        else:
            import Quartz
            from Foundation import NSURL
            src = Quartz.CGImageSourceCreateWithURL(NSURL.fileURLWithPath_(str(path)), None)
            opts = {Quartz.kCGImageSourceCreateThumbnailFromImageAlways: True, Quartz.kCGImageSourceThumbnailMaxPixelSize: 2048,
                    Quartz.kCGImageSourceCreateThumbnailWithTransform: True}
            im = src and Quartz.CGImageSourceCreateThumbnailAtIndex(src, 0, opts)
            dest = im and Quartz.CGImageDestinationCreateWithURL(NSURL.fileURLWithPath_(str(part)), "public.jpeg", 1, None)
            if not dest:
                return None
            Quartz.CGImageDestinationAddImage(dest, im, {Quartz.kCGImageDestinationLossyCompressionQuality: 0.88})
            if not Quartz.CGImageDestinationFinalize(dest):
                return None
        part.rename(out)
        return str(out)
    except (OSError, subprocess.SubprocessError):
        return None
    finally:
        part.unlink(missing_ok=True)


def link_album(name, uuids):
    """An album of a folder's photos, as a folder of links to them in LINKS (made if needed). Only adds, as an album
    in Photos does: a photo already linked isn't linked again. Returns how many were added."""
    name = re.sub(r"[/:]", "-", str(name)).strip().lstrip(".") or "Album"
    private_directory(LINKS, restrict_existing=True)
    d = managed_path(LINKS, name)
    private_directory(d, restrict_existing=True)
    have = {str(f.resolve()) for f in d.iterdir() if f.is_symlink()}
    from .store import index_library
    lib = Folder(index_library())
    n = 0
    for p in lib.photos(uuid=list(dict.fromkeys(uuids))):
        target = str(Path(p.path).resolve())
        if target in have:
            continue
        f, k = d / Path(p.path).name, 1
        while True:
            try:
                f.symlink_to(target)
            except FileExistsError:
                k += 1
                f = d / f"{Path(p.path).stem} ({k}){Path(p.path).suffix}"
            else:
                have.add(target)
                n += 1
                break
    return n


def files_db():
    from .store import private_db
    con = private_db(FILES, timeout=30)
    con.execute("pragma journal_mode=wal")
    con.execute("create table if not exists files(path text primary key, size int, mtime int, uuid text, meta text)")
    con.execute("create table if not exists labels(uuid text primary key, labels text)")
    con.execute("create table if not exists identities(digest text primary key, uuid text not null unique)")
    additions = dict(dev="integer", ino="integer", ctime="integer", digest="text")
    columns = lambda: {row[1] for row in con.execute("pragma table_info(files)")}
    if additions.keys() - columns():
        with con:
            con.execute("begin immediate")
            for name in additions.keys() - columns():
                con.execute(f"alter table files add column {name} {additions[name]}")
    return con


def classify(path):
    """What Apple's Vision sees in a photo, as Photos' labels look ("Blue Sky"), at LABEL_AT or more; [] if it can't."""
    import Vision
    from Foundation import NSURL
    h = Vision.VNImageRequestHandler.alloc().initWithURL_options_(NSURL.fileURLWithPath_(str(path)), None)
    req = Vision.VNClassifyImageRequest.alloc().init()
    ok, _ = h.performRequests_error_([req], None)
    return [o.identifier().replace("_", " ").title() for o in (req.results() or []) if o.confidence() >= LABEL_AT] if ok else []


def place_info(p):
    """A place from geonames.name as osxphotos' PlaceInfo looks to index.geo and index.meta."""
    from types import SimpleNamespace
    one = lambda x: [x] if x else []
    return SimpleNamespace(name=p["name"], names=SimpleNamespace(
        city=one(p["city"]), sub_administrative_area=[], state_province=one(p["state"]), country=one(p["country"]),
        body_of_water=[], ocean=[], inland_water=[]))


class File:
    """One photo or video in a folder, with the fields of osxphotos' PhotoInfo the app reads."""
    hidden = intrash = False  # the folder scan already excludes hidden paths
    title, persons, face_info, hasadjustments, path_edited = "", [], [], False, None
    preview_dir = PREVIEWS

    def __init__(self, path, uid, date, where, root, flags=(), labels=None, digest=None, signature=None):
        self.path, self.uuid, self.date, self.location = str(path), uid, date, where
        self.ismovie = Path(path).suffix.lower() in VIDEOS
        self.isphoto = not self.ismovie
        rel = Path(path).relative_to(root).parent
        self.albums = [rel.name] if rel.parts else []
        self.screenshot, self.selfie = "screenshot" in flags, "selfie" in flags
        self.place, self._labels, self.digest = None, labels, digest
        self.file_revision = [signature[i] for i in (2, 3, 0, 1, 4)] if signature else None

    @property
    def labels(self):
        """What's in it, from Vision: read once, then kept in FILES."""
        if self._labels is None:
            src = (self.path_derivatives or [None])[0]
            self._labels = classify(src) if src else []
            con = files_db()
            con.execute("insert or replace into labels values(?,?)", (self.uuid, json.dumps(self._labels)))
            con.commit(); con.close()
        return self._labels

    @property
    def path_derivatives(self):
        """What `index` reads: the file itself if Pillow can, else a preview made from it (best_local_image)."""
        if self.isphoto and Path(self.path).suffix.lower() in PILLOW:
            return [self.path]
        p = preview(self.path, self.uuid, self.ismovie, self.preview_dir)
        return [p] if p else []


def indexed_sources(root):
    """The legacy index can identify which file supplied the vector when partial hashes collided."""
    from .store import db, index_library
    with closing(db()) as con:
        if index_library(con) != root:
            return {}
        sources = {}
        for u, source, revision in con.execute("select uuid, coalesce(source_path, src), revision from photos"):
            observed = json.loads(revision).get("file") if revision else None
            fingerprint = (observed[2], observed[3], observed[0], observed[1]) if observed else None
            if source and not Path(source).is_relative_to(root):
                source = None  # RAW and video src can be a cached JPEG, not the original path
            sources[u] = source, fingerprint
        return sources


class Folder:
    """A folder of photos, with the fields of osxphotos' PhotosDB the app reads."""
    def __init__(self, root):
        self.library_path = str(Path(root).resolve())
        self._files = None

    def _read(self):
        """{uuid: File}, reading only files that are new or changed since the last scan."""
        with held("folder-scan"), closing(files_db()) as con, con:
            known = {row[0]: row[1:] for row in con.execute(
                "select path, size, mtime, dev, ino, ctime, digest, uuid, meta from files")}
            identities = dict(con.execute("select digest, uuid from identities"))
            labels = {u: json.loads(ls) for u, ls in con.execute("select * from labels")}
            legacy = defaultdict(set)
            for path, row in known.items():
                if row[5] is None and Path(path).is_relative_to(self.library_path):
                    legacy[row[6]].add(path)
            sources = indexed_sources(self.library_path) if legacy or not identities else {}
            source_fingerprints = {fingerprint for _, fingerprint in sources.values() if fingerprint}
            candidates, fingerprints = defaultdict(dict), defaultdict(set)
            entries, changed, unavailable = {}, set(), []
            for f, st in file_entries(self.library_path, unavailable):
                path, signature = str(f), file_stat(st)
                previous = known.get(path)
                if previous and signature == previous[:5] and previous[5]:
                    digest, _, metadata = previous[5:]
                else:
                    digest = digest_file(f, signature)
                    video = f.suffix.lower() in VIDEOS
                    date, where, *_, flags = (*video_meta(f), []) if video else image_meta(f)
                    date = date or datetime.fromtimestamp(st.st_mtime).astimezone()
                    metadata = json.dumps(dict(date=date.isoformat(), where=where, flags=flags))
                    changed.add(path)
                old_path = previous and previous[5] is None and signature[:2] == previous[:2]
                source_fingerprint = signature[:4] in source_fingerprints
                if old_path or source_fingerprint:
                    alias = legacy_file_id(f, st.st_size)
                    if old_path and previous[6] == alias:
                        candidates[alias][path] = digest
                    if source_fingerprint:
                        fingerprints[(alias, signature[:4])].add(digest)
                entries[path] = signature, digest, metadata
            claimed = set(identities.values())
            new = []
            for alias in legacy.keys() | sources.keys():
                paths = legacy[alias]
                matches = candidates[alias]
                source, fingerprint = sources.get(alias, (None, None))
                if fingerprint:
                    # The index recorded the inode of the file it actually embedded, even if it has since moved.
                    digests = fingerprints[(alias, fingerprint)]
                elif source:
                    digests = {matches[source]} if source in matches else set()
                else:
                    digests = set(matches.values()) if matches.keys() == paths else set()
                if len(digests) == 1 and alias not in claimed:
                    digest = next(iter(digests))
                    if digest not in identities:
                        identities[digest] = alias
                        claimed.add(alias)
                        new.append((digest, alias))
            out = {}
            for path, (signature, digest, metadata) in entries.items():
                if digest not in identities:
                    uid = str(uuidlib.UUID(hex=digest[:32])).upper()
                    while uid in claimed or uid in legacy:
                        uid = str(uuidlib.uuid4()).upper()
                    identities[digest] = uid
                    claimed.add(uid)
                    new.append((digest, uid))
                uid = identities[digest]
                if path in changed:
                    con.execute("insert or replace into files(path, size, mtime, dev, ino, ctime, digest, uuid, meta) "
                                "values(?,?,?,?,?,?,?,?,?)", (path, *signature, digest, uid, metadata))
                if uid not in out:
                    m = json.loads(metadata)
                    out[uid] = File(path, uid, datetime.fromisoformat(m["date"]), tuple(m["where"]) if m["where"] else None,
                                    self.library_path, m.get("flags", []), labels.get(uid), digest, signature)
            con.executemany("insert into identities values(?,?)", new)
            if not unavailable:
                con.executemany("delete from files where path=?", [(p,) for p in known.keys() - entries.keys()
                                                                   if Path(p).is_relative_to(self.library_path)])
        from . import geonames
        located = [x for x in out.values() if x.location]
        for x, p in zip(located, geonames.name([x.location for x in located])):
            x.place = p and place_info(p)
        self._files = out
        return out

    def photos(self, intrash=False, uuid=None):
        fs = self._files if self._files is not None else self._read()
        return [fs[u] for u in uuid if u in fs] if uuid is not None else list(fs.values())

    def get_photo(self, uuid):
        fs = self._files if self._files is not None else self._read()
        return fs.get(uuid)
