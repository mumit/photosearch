"""Everything that talks to the Photos app or iCloud: adding to albums, fetching full-size copies.

Both run in a separate `photosearch` process: Photos automation and PhotoKit want a main thread."""
import re, sys, threading
from contextlib import nullcontext
from pathlib import Path

from .config import DISPLAY_PX, SHARP_PX, THUMB_PX
from . import folders
from .states import Machine
from .store import db, indexed, media_root, photos_db, visible_asset, visible_photos
from .images import indexed_preview, open_image, save_jpeg
from .shared import held, managed_path, private_directory, user_held
from .stories import STORY_ID, load_review, story_uuids

# A full-size copy from iCloud, for the page (photos_app.Fetcher). sharp: here, or the preview is big enough.
FETCH = Machine("fetch", "photos_app.Fetcher", "not asked", {
    "not asked": {"ask": "fetching", "here": "sharp"},
    "fetching": {"got": "sharp", "miss": "failed"},
    "failed": {"ask": "fetching"},
}, "kept in memory: after a restart, a failed one is \"not asked\" again")


def add_now(name, uuids, locked=False):
    """Add photos (uuids from this index) to an album in the Photos app, made if needed, in this process; only ever
    adds. Returns how many were added. Refuses before touching anything unless Photos has this index's library open:
    otherwise the album would be made in whichever library is open, e.g. your own while a demo's photos are added."""
    if folders.in_use():
        return folders.link_album(name, uuids)
    import photoscript
    from osxphotos.photosalbum import PhotosAlbum
    uuids = list(dict.fromkeys(uuids))
    pdb = photos_db()
    order = {u: i for i, u in enumerate(uuids)}
    photos = sorted(visible_photos(pdb, uuid=uuids), key=lambda p: order[p.uuid]) if uuids else []
    if not photos:
        return 0
    with nullcontext() if locked else user_held("photos-app"):
        for i in sorted({0, len(photos) // 2, len(photos) - 1}):  # one index is one library, so a few will tell
            try:
                photoscript.Photo(photos[i].uuid)
            except ValueError:
                raise LookupError(f"Photos has another library open, or didn't answer. Open {Path(pdb.library_path).stem} in "
                                  "Photos (hold Option while opening it), and check that this app may control Photos (System "
                                  "Settings → Privacy & Security → Automation). Nothing was added.") from None
        PhotosAlbum(name).extend(photos)
    return len(photos)


def add_to_photos_album(name, uuids):
    """Add photos to an album in the Photos app (made if needed), in a `photosearch add-to-album` process: Photos is driven
    by AppleScript, which is happiest on a process's main thread. Only ever adds. Returns how many were added."""
    import subprocess
    uuids = list(dict.fromkeys(uuids))
    if not uuids:
        return 0
    if folders.in_use():  # no Photos app: a folder of links (folders.link_album)
        return folders.link_album(name, uuids)
    # one process at a time drives Photos (two can stall it); waiting for the turn isn't part of the time limit
    with user_held("photos-app"):
        try:
            r = subprocess.run([sys.executable, "-m", "photosearch", "add-to-album", "--locked", "--", name, *uuids], capture_output=True,
                               text=True, timeout=120 + len(uuids))
        except subprocess.TimeoutExpired:
            raise LookupError("Photos didn't answer in time; some may have been added. Try again: it only adds what's missing.") from None
    m = re.search(r"added (\d+)", r.stdout)
    if r.returncode or not m:
        raise LookupError("Photos didn't take them: " + (r.stderr.strip().splitlines() or ["no reply"])[-1][:200])
    return int(m.group(1))


def cmd_add_to_album(a):
    print(f"added {add_now(a.name, a.uuids, locked=getattr(a, "locked", False))} photos to album '{a.name}'")


_fetch_lock = threading.Lock()


def needs_fetch(con, uuid):
    """True if a photo would look soft shown big: no full-size copy yet, and its local preview is under SHARP_PX."""
    from PIL import Image
    import pillow_heif
    pillow_heif.register_heif_opener()
    row = con.execute("select src, revision, kind from photos where uuid=?", (uuid,)).fetchone()
    if not row or row[2] != "photo":
        return False
    if managed_path(media_root(con), "large", f"{uuid}.jpg").is_file() or folders.in_use():
        return False
    try:
        if path := indexed_preview(*row[:2]):
            with Image.open(path) as im:
                return max(im.size) < SHARP_PX
        return True
    except Exception:
        return True


def fetch_large(con, uuids, log=None, locked=False):
    """Download full-size versions of photos that need them (see needs_fetch) from iCloud, through Photos with
    PhotoKit (~1 s each), into data/large/ at DISPLAY_PX, and rebuild their thumbnails from them. One fetch at a
    time across threads and processes (locked: the process that started this one holds the photokit lock).
    Returns how many were fetched. Nothing in the Photos library changes."""
    import tempfile
    from osxphotos import ExportOptions, PhotoExporter
    n, pdb = 0, None
    query = "select revision from photos where uuid=?"
    for u in dict.fromkeys(uuids):
        # and across processes: the page's fetches, an agent's, an export's
        with _fetch_lock, nullcontext() if locked else user_held("photokit"):
            if not needs_fetch(con, u):
                continue
            media = media_root(con)
            revision = con.execute(query, (u,)).fetchone()
            if pdb is None or pdb.get_photo(u) is None:  # opened once per fetch; again if the photo is newer
                pdb = photos_db()
            p = pdb.get_photo(u)
            if not p or not visible_asset(p):
                continue
            with tempfile.TemporaryDirectory() as tmp:
                try:
                    r = PhotoExporter(p).export(tmp, options=ExportOptions(download_missing=True, use_photokit=True,
                                                                           edited=p.hasadjustments, timeout=120))
                    files = [Path(f).resolve() for f in r.exported if Path(f).suffix.lower() not in (".mov", ".mp4", ".aae")]
                    files = [f for f in files if f.is_relative_to(Path(tmp).resolve()) and f.is_file()]
                    if not files:
                        raise RuntimeError(r.error or "nothing exported")
                    im = open_image(files[0], DISPLAY_PX)
                except Exception as ex:  # offline, or iCloud says no: keep showing the preview
                    if log:
                        log(f"  couldn't fetch {u}: {ex.__class__.__name__}: {ex}")
                    continue
            with held("asset-media"):
                # A scan may have removed or rebuilt this photo during the download.
                if revision is None or con.execute(query, (u,)).fetchone() != revision or media_root(con) != media:
                    continue
                large, thumbs = (managed_path(media, name) for name in ("large", "thumbs"))
                for directory in (large, thumbs):
                    private_directory(directory, restrict_existing=True)
                save_jpeg(im, managed_path(large, f"{u}.jpg"), quality=88)
                im.thumbnail((THUMB_PX, THUMB_PX))
                save_jpeg(im, managed_path(thumbs, f"{u}.jpg"), quality=82)
            n += 1
            if log:
                log(f"  fetched {n}: {u}")
    return n


def fetch_in_subprocess(con, uuids, wait=True):
    """fetch_large in a `photosearch fetch` process. PhotoKit hangs on its second request when its first came from a
    worker thread (seen with the web server's), so fetches run on a process's main thread, which can also be
    killed if iCloud stalls. When waiting, this process holds the photokit lock, so the time limit starts once it has
    it, not while a video download has it. Returns the uuids still needing a fetch afterwards (all of them if not
    waiting)."""
    import subprocess
    todo = [u for u in dict.fromkeys(uuids) if needs_fetch(con, u)]
    if not todo:
        return []
    cmd = [sys.executable, "-m", "photosearch", "fetch", *todo]
    if not wait:
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return todo
    try:
        with user_held("photokit"):
            subprocess.run([*cmd, "--locked"], timeout=30 + 10 * len(todo), capture_output=True)
    except subprocess.TimeoutExpired:
        pass
    return [u for u in todo if needs_fetch(con, u)]


class Fetcher:
    """A background thread working through fetch requests in batches, so pages never wait on iCloud. Each photo is in
    the fetch machine (FETCH): "sharp" (its full-size copy is here, or its preview is big enough), "fetching"
    (asked for and not done), "failed" (the last try didn't get it; asking again tries again) or "not asked"."""
    def __init__(self, con):
        import queue
        self.con, self.q, self.pending, self.failed = con, queue.Queue(), set(), set()
        threading.Thread(target=self.run, daemon=True).start()

    def add(self, uuids):
        for u in uuids:  # the fetch itself skips any that don't need it
            if u not in self.pending:
                self.pending.add(u); self.failed.discard(u); self.q.put(u)

    def run(self):
        import queue
        while True:
            batch = [self.q.get()]
            try:
                while len(batch) < 100:
                    batch.append(self.q.get_nowait())
            except queue.Empty:
                pass
            try:
                left = fetch_in_subprocess(self.con, batch)
            except Exception as ex:
                print(f"fetch: {ex}", file=sys.stderr); left = batch
            self.failed.update(left); self.pending.difference_update(batch)

    def status(self, u):
        """Where u is in the fetch machine (FETCH)."""
        if not needs_fetch(self.con, u):
            return "sharp"
        return FETCH.check("fetching" if u in self.pending else "failed" if u in self.failed else "not asked")


def cmd_fetch(a):
    """Full-size copies from iCloud for photos (uuids) or every photo in stories (2025, trip-2024-05-02)."""
    con = db()
    uuids = [u for x in a.what for u in (story_uuids(load_review(con, x, make=True)) if STORY_ID.fullmatch(x) else [x])]
    need = [u for u in dict.fromkeys(uuids) if needs_fetch(con, u)]
    print(f"{len(uuids)} photos, {len(need)} need a full-size copy")
    print(f"fetched {fetch_large(con, need, log=print, locked=a.locked)}")
