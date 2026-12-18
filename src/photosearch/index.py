"""`photosearch index`: read the Photos library and embed what's new."""
import json, os, re, sys, threading, time
from contextlib import closing
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path

import numpy as np

from . import embed, folders
from .config import DIM, MODEL, THUMB_PX
from .dates import apply as apply_dates
from .shared import held, managed_path, private_directory
from .store import (bump_generation, db, default_library, index_library, library_stamp, media_root, other_indexes,
                    record_library_scan, register, scan_library)
from .images import file_revision, indexed_preview, open_image, save_jpeg, verify_jpeg
from .text import read_all as read_text
from .videos import embed_videos, remove_frames


UNAVAILABLE = "no preview on this Mac"
RETRY_BATCH = 12
RETRY_BACKOFF = timedelta(hours=1)


def due_skips(con, now=None):
    """Oldest unavailable previews first. Decode failures require an explicit retry."""
    cutoff = ((now or datetime.now()) - RETRY_BACKOFF).isoformat(timespec="seconds")
    return {u for (u,) in con.execute("select uuid from skipped where reason=? and coalesce(at, '') <= ? "
                                      "order by at, uuid limit ?", (UNAVAILABLE, cutoff, RETRY_BATCH))}


def check_settings(con):
    """Vectors from different models or vision-token budgets don't mix, so pin them on first index."""
    have = dict(con.execute("select key, value from meta"))
    for k, v in (("model", MODEL), ("vision_tokens", str(embed.VISION_TOKENS))):
        if k in have and have[k] != v:
            sys.exit(f"index was built with {k}={have[k]}, not {v}; use that, or run `photosearch index --rebuild` with the new settings")
        con.execute("insert or ignore into meta values(?,?)", (k, v))
    con.commit()


# `index --quick`: a first index at 70 vision tokens, about 5x faster (27 min for 17,000 photos, not 2 h 20), redone
# at the full 280 by the next plain `index`, newest first. A quick vector scores 0.019 higher against words than the
# full one, so while some photos are quick they'd crowd every search: with a quarter left, half of each search's first
# 24. Moving each quick vector that far back along the direction words share (QUICK_WORDS, the app's own) fixed it on
# 2,000 photos and 25 searches held out: each kind took its share of the first 24, and 18.2-21.8 of them were the same
# as with every photo at 280 (15.6-18.4 without the fix).
QUICK_TOKENS, QUICK_GAP = 70, 0.019
QUICK_WORDS = ["a photo", "people", "a room", "outdoors", "a child posing for the camera"]


def quick_shift():
    from .search import BORING, INTERESTING
    m = np.stack([embed.embed_query(t) for t in INTERESTING + BORING + QUICK_WORDS]).mean(0)
    return (QUICK_GAP * m / (m @ m)).astype(np.float32)


def best_local_image(p):
    """Largest on-disk preview (fast to decode; for videos it's the poster frame), else a local original."""
    edited = getattr(p, "hasadjustments", False)
    if edited and p.isphoto and (render := getattr(p, "path_edited", None)) and Path(render).is_file():
        return render
    ders = [d for d in (getattr(p, "path_derivatives", None) or []) if Path(d).is_file()]
    if edited and (modified := getattr(p, "date_modified", None)):
        ders = [d for d in ders if Path(d).stat().st_mtime >= modified.timestamp()]
    if ders:
        return ders[0]  # osxphotos returns largest first
    if not edited and getattr(p, "isphoto", False) and (original := getattr(p, "path", None)) and Path(original).is_file():
        return original
    return None


def asset_source(p):
    """The source path, the image to read, and the evidence for its current revision."""
    if isinstance(p, folders.File):
        # Generating a RAW or video preview must wait until any superseded cache is removed.
        return p.path, None, {"digest": p.digest, "preview": p.file_revision
                              if p.isphoto and Path(p.path).suffix.lower() in folders.PILLOW else None}
    edited = getattr(p, "hasadjustments", False)
    source = getattr(p, "path_edited" if edited else "path", None)
    sidecar = getattr(p, "adjustments_path", None) if edited else None
    adjustment = None
    if sidecar:
        try:
            adjustment = sha256(Path(sidecar).read_bytes()).hexdigest()
        except FileNotFoundError:
            pass
    preview = best_local_image(p)
    return source or preview, preview, {
        "edit": [bool(edited), getattr(p, "adjustment_type", None), str(getattr(p, "date_modified", "")) if edited else "",
                 getattr(p, "width", None), getattr(p, "height", None), getattr(p, "original_orientation", None)],
        "adjustment": adjustment, "file": file_revision(source), "preview": file_revision(preview),
    }


def updated_revision(prior, current):
    """Compare the evidence available on both scans, remembering a preview that just went offline."""
    if prior:
        before = json.loads(prior)
        changed = any(v is not None and before.get(k) is not None and v != before[k] for k, v in current.items()
                      if k != "preview" or "digest" not in current)
        current = dict(before, **{k: v for k, v in current.items() if v is not None})
        return json.dumps(current, sort_keys=True), changed
    return json.dumps(current, sort_keys=True), False


def geo(p):
    """Structured place names, for naming trips. Photos' "city" can be a borough (Santa Maria Maior), its "area" the city."""
    if not p.place:
        return "{}"
    n = p.place.names
    first = lambda *xs: next((x[0] for x in xs if x), None)
    g = dict(city=first(n.city), area=first(n.sub_administrative_area), state=first(n.state_province),
             country=first(n.country), water=first(n.body_of_water, n.ocean, n.inland_water))
    return json.dumps({k: v for k, v in g.items() if v}, ensure_ascii=False)


def meta(p):
    """Everything we keep about a photo except its vector: cheap to recompute, so refreshed on every index run."""
    lat, lon = p.location or (None, None)
    return (p.date.isoformat(), "video" if p.ismovie else "photo", p.title or "",
            (p.place.name if p.place else "") or "",
            json.dumps(list(dict.fromkeys(x for x in p.persons if x != "_UNKNOWN_"))), json.dumps(p.albums),
            json.dumps(p.labels), lat, lon, geo(p), json.dumps([f for f in FLAGS if getattr(p, f, False)]), json.dumps(faces(p)))


FLAGS = ("screenshot", "selfie")  # what Photos knows about how a photo was made
META_COLS = "date, kind, title, place, persons, albums, labels, lat, lon, geo, flags, faces"
def faces(p):
    """{name: [x, y, size]} for the people Photos has found in a photo: the face's centre as fractions of the photo's
    width and height as shown, and its size as a fraction of the photo's longer side. For portraits (people.py)."""
    out = {}
    for f in getattr(p, "face_info", None) or []:
        if f.name and f.name != "_UNKNOWN_" and f.size > 0 and f.size > out.get(f.name, [0, 0, 0])[2]:
            # Photos counts up from the bottom of the photo as shown, whatever its orientation (checked against
            # Apple's face detector on 40 photos of each orientation: within 2% of the face)
            out[f.name] = [round(f.center_x, 4), round(1 - f.center_y, 4), round(f.size, 4)]
    return out
N_META = len(META_COLS.split(","))


def stop_with(pid, every=2):
    """Stop when process pid is no longer this one's parent: `serve` (watch.py) started it and has gone, however it
    went (even kill -9), so it doesn't index on by itself. What's indexed so far is kept."""
    while os.getppid() == pid:
        time.sleep(every)
    os._exit(1)


def cmd_index(a):
    if pid := os.environ.get("PHOTOSEARCH_STOP_WITH"):
        threading.Thread(target=stop_with, args=(int(pid),), daemon=True).start()
    try:
        with held("index", wait=False):  # two at once would write the same rows
            from .rebuild import clean_media, rebuild
            with closing(db()) as con:
                clean_media(con)
                if getattr(a, "rebuild", False):
                    rebuild(con, a)
                else:
                    index(con, a)
    except BlockingIOError:
        sys.exit("another `photosearch index` is running on this data folder (perhaps `serve`'s); try again when it's done")


def legacy_library(con):
    """Recover the original Photos library from the paths stored by an older index."""
    roots = {p for (src,) in con.execute("select distinct src from photos where src is not null")
             for p in Path(src).parents if p.suffix.lower() == ".photoslibrary"}
    return str(roots.pop()) if len(roots) == 1 else None


def cached_assets(media):
    """UUIDs with media on disk, including leftovers from before the index tracked their visibility."""
    names = {p.name.removesuffix(".part.jpg").removesuffix(".jpg")
             for name in ("thumbs", "large", "previews") for p in (media / name).glob("*.jpg")}
    names.update(p.stem for p in (media / "large").glob("*.part"))
    names.update(p.name[:36] for p in (media / "faces").glob("*.jpg") if p.name[36:37] == "-")
    frames = media / "frames"
    if frames.exists():
        names.update(p.name for p in frames.iterdir() if p.is_dir())
    return {u for u in names if re.fullmatch(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", u)}


def reconcile(con, pdb, library, stamp, lib, sources, done, *, retry_only=False):
    """Publish the visible membership and clear its expired derived data. User decisions live outside these tables."""
    keep = done & lib.keys()
    refreshed, changed, metadata_changed = [], set(), False
    columns = ", ".join(f"p.{col}" for col in META_COLS.split(", "))
    for u, prior, old_src, correction, *old in con.execute(
            f"select p.uuid, p.revision, p.src, r.date, {columns} from photos p left join redated r using(uuid)"):
        if u not in keep:
            continue
        source, src, observed = sources[u]
        revision, edited = updated_revision(prior, observed)
        # A legacy row has no baseline for edits. Refresh assets Photos marks as adjusted on upgrade.
        if edited or (prior is None and getattr(lib[u], "hasadjustments", False)):
            changed.add(u)
            continue
        if isinstance(lib[u], folders.File) and Path(lib[u].path).suffix.lower() in folders.PILLOW:
            src = lib[u].path
        current_meta = meta(lib[u])
        metadata_changed |= (src is not None and src != old_src) or (correction or current_meta[0], *current_meta[1:]) != tuple(old)
        refreshed.append(current_meta + (src, source, revision, u))
    with held("asset-media"):
        if library_stamp(library) != stamp:
            raise OSError("the library changed during the scan; try again")
        media = media_root(con)
        gone = set()
        if not folders.unavailable_links(stamp):
            gone = (cached_assets(media) | {u for (u,) in con.execute(
                "select uuid from photos union select uuid from texts union select uuid from skipped "
                "union select uuid from clips union select uuid from videos_done")}) - lib.keys()
        row = con.execute("select value from meta where key='visibility_cleanup'").fetchone()
        # A targeted retry leaves an edit and its prior revision for the next ordinary scan.
        expired = gone if retry_only else gone | changed
        expired_media = expired | set(json.loads(row[0]) if row else [])
        if any(Path(u).name != u or u in ("", ".", "..") for u in expired_media):
            raise ValueError("invalid photo ID in index")
        with con:
            for table in ("photos", "texts", "skipped", "clips", "videos_done"):
                con.executemany(f"delete from {table} where uuid=?", [(u,) for u in expired])
            con.executemany(f"update photos set ({META_COLS}) = ({','.join('?' * N_META)}), src=coalesce(?, src), "
                            "source_path=coalesce(?, source_path), revision=? where uuid=?", refreshed)
            con.execute("insert or ignore into meta values('library', ?)", (str(pdb.library_path),))
            con.execute("insert or replace into meta values('visibility', ?)", (datetime.now().isoformat(),))
            if expired_media:
                con.execute("insert or replace into meta values('visibility_cleanup', ?)",
                            (json.dumps(sorted(expired_media)),))
            if metadata_changed or expired & done:
                bump_generation(con)
            apply_dates(con)  # keep my dates in the same commit, so no reader sees the placeholders
        # The new membership is already in effect if clearing the files fails. The next scan retries cleanup.
        faces = managed_path(media, "faces")
        for crop in faces.glob("*.jpg"):
            if crop.name[:36] in expired_media and crop.name[36:37] == "-":
                crop.unlink(missing_ok=True)
        for u in expired_media:
            for directory, suffix in (("thumbs", ".jpg"), ("thumbs", ".part.jpg"), ("large", ".jpg"), ("large", ".part"),
                                      ("previews", ".jpg"), ("previews", ".part.jpg")):
                (managed_path(media, directory) / f"{u}{suffix}").unlink(missing_ok=True)
            remove_frames(con, u)
        with con:
            con.execute("delete from meta where key='visibility_cleanup'")
    print(f"refreshed {len(keep) - len(changed)}, removed {len(done & gone)} hidden or removed from the library, "
          f"{len(changed)} edits to re-index")
    return done - expired


def index_source(con, a):
    done = {u for (u,) in con.execute("select uuid from photos")}
    have = index_library(con)
    if have and a.library:
        path = Path(a.library).resolve()
        if path.is_file():  # osxphotos also accepts the database file inside a library
            path = path.parent.parent
        if Path(have).resolve() != path:
            sys.exit(f"this index is of {have}, not {a.library}; for another library, use another data folder "
                     "(PHOTOSEARCH_DATA=...)")
    library = a.library or have
    if not library and done:
        library = legacy_library(con)
        if not library:
            sys.exit("this index does not record its source; run `photosearch index --library PATH` with its original library")
    return library or default_library(), have, done


def index(con, a, *, staging=False):
    library, have, done = index_source(con, a)
    print("opening the library…", flush=True)
    stamp = library_stamp(library)
    unavailable = folders.unavailable_links(stamp)
    if unavailable:
        for path in unavailable:
            print(f"  skip unavailable media link: {path}")
        print(folders.incomplete_message(unavailable))
    pdb, lib = scan_library(library, stamp, allow_partial=not staging)
    print(f"library: {pdb.library_path}")
    if have and Path(have).resolve() != Path(pdb.library_path).resolve():
        sys.exit(f"this index is of {have}, not {pdb.library_path}; for another library, use another data folder "
                 "(PHOTOSEARCH_DATA=...)")
    if not have and not done and not getattr(a, "here", False) and (others := other_indexes(pdb.library_path)):
        folder, n = others[0]
        sys.exit(f"there's already an index of this library on this Mac, of {n:,} items, in {folder}.\n"
                 f"To use it: export PHOTOSEARCH_DATA=\"{folder}\" (in your shell's profile, so every photosearch "
                 f"command uses it).\nTo start another one here anyway: photosearch index --here")
    check_settings(con)
    quick = getattr(a, "quick", False)
    skipped_mode = getattr(a, "skipped", None)
    retry = skipped_mode in ("only", "due")
    if quick and embed.VISION_TOKENS != 280:
        sys.exit("--quick is for an index at the default 280 vision tokens")
    media = media_root(con)
    thumbs, previews = (managed_path(media, name) for name in ("thumbs", "previews"))
    for p in lib.values():
        if isinstance(p, folders.File):
            p.preview_dir = previews
    sources = {u: asset_source(p) for u, p in lib.items()}
    done = reconcile(con, pdb, library, stamp, lib, sources, done, retry_only=retry)
    private_directory(thumbs, restrict_existing=True)
    pending = lib.keys() - done
    if skipped_mode:
        skipped_ids = due_skips(con) if skipped_mode == "due" else {
            u for (u,) in con.execute("select uuid from skipped")}
        pending = pending & skipped_ids if retry else pending - skipped_ids
    todo = [p for u, p in lib.items() if u in pending]
    todo.sort(key=lambda p: p.date, reverse=True)
    redo = [] if retry or quick or getattr(a, "only_new", False) or embed.VISION_TOKENS != 280 else \
        sorted((lib[u] for (u,) in con.execute("select uuid from photos where quick order by rowid") if u in lib),
               key=lambda p: p.date, reverse=True)
    todo += redo
    if a.limit:
        todo = todo[: a.limit]
    print(f"{len(done)} already indexed, {len(todo) - len(redo)} to go" + (f", {len(redo)} quick ones to redo" if redo else "") +
          f" (vision tokens: {QUICK_TOKENS if quick else embed.VISION_TOKENS})")
    if not staging and not done and not quick and len(todo) > 1000:  # a first index: say what it takes, and the quicker way
        print(f"a first index at full quality takes about {len(todo) / 2.1 / 3600:.1f} h on an M3 Pro; "
              f"`photosearch index --quick` makes them searchable in about a quarter of that (stop this with ^C), "
              f"and a later plain `index` redoes them at full quality, newest first", flush=True)
    m = embed.model() if todo else None
    batch_size = a.batch
    if batch_size is None:
        device = getattr(m, "device", None)
        first_full_index = not done and not staging and not quick and embed.VISION_TOKENS == 280
        # Four at a time commits the first photos sooner and is faster than 16 on the measured M3 Pro.
        batch_size = 4 if first_full_index and getattr(device, "type", None) == "mps" else 16
    if quick and todo:
        embed.set_vision_tokens(m, QUICK_TOKENS); shift = quick_shift()
    t0, n, skipped, batch = time.time(), 0, 0, []

    def flush():
        nonlocal n
        if not batch:
            return
        vecs = m.encode([{"image": im} for _, im, _, _ in batch], batch_size=len(batch),
                        normalize_embeddings=True).astype(np.float32)
        if vecs.shape != (len(batch), DIM) or not np.isfinite(vecs).all():
            raise ValueError("the model returned invalid photo embeddings")
        if quick:
            vecs = vecs - shift
        with held("asset-media"), con:
            for (p, im, src, preview_stamp), v in zip(batch, vecs):
                source, _, observed = sources[p.uuid]
                revision, _ = updated_revision(None, dict(observed, preview=preview_stamp))
                th = im.copy(); th.thumbnail((THUMB_PX, THUMB_PX))
                save_jpeg(th, managed_path(thumbs, f"{p.uuid}.jpg"), quality=82)
                con.execute(f"insert or replace into photos (uuid, {META_COLS}, src, vec, quick, source_path, revision) "
                            f"values ({','.join('?' * (N_META + 6))})",
                            (p.uuid, *meta(p), src, v.tobytes(), 1 if quick else None, source, revision))
                con.execute("delete from skipped where uuid=?", (p.uuid,))
            bump_generation(con)
            apply_dates(con, [p.uuid for p, _, _, _ in batch])  # a restored photo may already have a date I chose
        n += len(batch); batch.clear()
        rate = n / (time.time() - t0)
        print(f"\r{n}/{len(todo)}  {rate:.1f}/s  eta {(len(todo)-n)/max(rate,1e-9)/60:.0f} min  skipped {skipped}   ",
              end="", flush=True)

    def skip(p, reason):  # one already indexed (a quick vector to redo) stays searchable, so isn't a gap
        nonlocal skipped
        skipped += 1
        if p.uuid not in done:
            with con:
                con.execute("insert or replace into skipped values(?,?,?)", (p.uuid, reason, datetime.now().isoformat(timespec="seconds")))

    for p in todo:
        src = best_local_image(p) if isinstance(p, folders.File) else sources[p.uuid][1]
        if not src and getattr(p, "ismovie", False) and getattr(p, "hasadjustments", False) and sources[p.uuid][0]:
            src = folders.preview(sources[p.uuid][0], p.uuid, video=True, directory=previews)
        if not src:
            skip(p, UNAVAILABLE); continue
        try:
            expected = sources[p.uuid][2].get("preview")
            with_ctime = bool(expected and len(expected) == 5)
            stamp_before = file_revision(src, with_ctime=with_ctime)
            if stamp_before is None or (expected is not None and expected != stamp_before):
                skip(p, UNAVAILABLE); continue
            im = open_image(src)
            if file_revision(src, with_ctime=with_ctime) != stamp_before:
                skip(p, UNAVAILABLE); continue
            batch.append((p, im, src, stamp_before))
        except (FileNotFoundError, PermissionError):
            skip(p, UNAVAILABLE); continue
        except Exception as ex:
            skip(p, "unreadable"); print(f"\n  skip {p.uuid} ({ex.__class__.__name__}: {ex})"); continue
        if len(batch) >= batch_size:
            flush()
    flush()
    if not a.limit and not unavailable and not retry:  # a first index that stops before this is carried on by the watcher
        con.execute("insert or replace into meta values('indexed', ?)", (datetime.now().isoformat(timespec="seconds"),))
    con.commit()
    if not staging:
        register(con)
    print(f"\ndone: {n} embedded, {skipped} skipped (no local preview / unreadable) in {(time.time()-t0)/60:.1f} min")
    if quick and todo:
        embed.set_vision_tokens(m, embed.VISION_TOKENS)
        print("search works now; a plain `photosearch index` later redoes these at full quality, newest first")
    if not a.limit and not a.no_videos and not quick and not retry:  # read local videos' sound and frames (videos.py)
        embed_videos(con, pdb)
    if not a.limit and not quick:  # the words in new photos (text.py), about 20 a second
        read_text(con, uuids={p.uuid for p in todo} if retry else None)
    if not a.limit and not unavailable and not retry:
        with con:
            record_library_scan(con, stamp)
    return library, stamp, lib.keys()


def cmd_thumbs(a):
    with held("index"):
        with closing(db()) as con:
            rebuild_thumbs(con)


def rebuild_thumbs(con):
    """Repair absent or corrupt JPEGs and resize smaller ones when a better source is available."""
    rebuilt, failed, t0 = 0, 0, time.time()
    rows = con.execute("select uuid, src, revision from photos").fetchall()
    media = media_root(con)
    thumbs = managed_path(media, "thumbs")
    private_directory(thumbs, restrict_existing=True)
    for i, (u, src, revision) in enumerate(rows, 1):
        th = managed_path(thumbs, f"{u}.jpg")
        try:
            have = max(verify_jpeg(th))
        except (OSError, ValueError):
            have = 0
        if have >= THUMB_PX:
            continue
        im, error = None, None
        for path in (managed_path(media, "large", f"{u}.jpg"), indexed_preview(src, revision)):
            try:
                if not path or not Path(path).is_file():
                    continue
                candidate = open_image(path, THUMB_PX)
            except (OSError, ValueError) as ex:
                error = str(ex)
                continue
            if im is None or max(candidate.size) > max(im.size):
                im = candidate
            if max(im.size) >= THUMB_PX:
                break
        if im is None:
            if not have:
                failed += 1
                print(f"\n  could not repair {u}: {error or 'no readable source on this Mac'}")
        elif max(im.size) > have:
            try:
                with held("asset-media"):
                    save_jpeg(im, th, quality=82)
                rebuilt += 1
            except OSError as ex:
                failed += 1
                print(f"\n  could not write {u}: {ex}")
        if i % 200 == 0:
            print(f"\r{i}/{len(rows)}  rebuilt {rebuilt}", end="", flush=True)
    print(f"\rrebuilt {rebuilt} of {len(rows)} thumbnails in {(time.time() - t0) / 60:.1f} min")
    if rebuilt:
        with con:
            bump_generation(con)
    if failed:
        noun = "thumbnail" if failed == 1 else "thumbnails"
        raise LookupError(f"Could not repair {failed:,} {noun}. Make the source images available, check that "
                          "the index's media directory is writable, and run `photosearch thumbs` again.")
