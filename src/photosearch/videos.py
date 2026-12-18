"""`photosearch videos`: what's heard in each video, and what happens after its first frame. `photosearch index` embeds
only a video's poster frame; this adds a vector for every SOUND_WIN seconds of sound and a frame every FRAME_EVERY
seconds, so "people singing Happy Birthday" finds the video and the moment it happens.

Sound vectors land in the same space as text and images, but a noisy clip (a trampoline park, a stadium) is close to
every sound, so a sound counts by how much closer it is to the search than to SOUND_BASE, the everyday sounds of home
videos. Measured on 48 videos: a match stood out by +0.09 to +0.19 (Happy Birthday over a cake, laughing on a couch),
others by about 0. SOUND_AT was set by ear (data/sound-marks.json): at 0.59, the heard videos in the top 24 of 12
searches were 19 right and 6 wrong, all 6 "a dog barking" (kids shouting). At 0.62, wrong ones flooded in.

Most videos live only in iCloud. With --icloud they're downloaded through PhotoKit (~2 s each), which leaves the
original in the Photos library as `photosearch fetch` does; nothing in the library changes. Only frames are kept here.
"""
import os, shutil, subprocess, tempfile, threading, time
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

import numpy as np

from . import embed
from .config import DATA, DIM, THUMB_PX
from .images import open_image, save_jpeg
from .shared import held, managed_path, private_directory, user_held
from .store import bump_generation, cache_revision, indexed, media_root, visible_asset

FRAMES = DATA / "frames"  # FRAMES/<uuid>/<seconds>.jpg, for showing the moment
FRAME_EVERY = 3  # seconds between frames
FRAME_EMBED_PX = 768  # what the model sees of a frame; the kept copy is THUMB_PX
SOUND_WIN = 10  # seconds of sound per vector, so a long video says when
RATE = 16000  # the model wants mono 16 kHz
SOUND_AT = 0.59
SOUND_BASE = ["people talking", "background noise", "a room", "voices", "a sound", "someone speaking",
              "noise outdoors", "a video"]


def forget(con, uuid):
    """A video gone from the library: its moments go too."""
    con.execute("delete from clips where uuid=?", (uuid,))
    con.execute("delete from videos_done where uuid=?", (uuid,))
    remove_frames(con, uuid)


def remove_frames(con, uuid):
    root = managed_path(media_root(con), "frames")
    if Path(uuid).name != uuid or uuid in ("", ".", ".."):
        raise ValueError("invalid photo ID")
    directory = root / uuid
    try:
        if directory.is_symlink():
            directory.unlink()
        else:
            shutil.rmtree(directory)
    except FileNotFoundError:
        pass


VIDEO_FORMATS = "mov,mp4,m4a,3gp,3g2,mj2,avi,mpeg,mpegvideo,mpegts,mpegtsraw,m4v,matroska,webm,asf,flv"


def ffmpeg_input(path):
    """Use a local video file and demuxers that do not interpret playlists."""
    source = Path(path).resolve(strict=True)
    if not source.is_file():
        raise ValueError("video source is not a regular file")
    return ["-protocol_whitelist", "file", "-format_whitelist", VIDEO_FORMATS, "-i", str(source)]


def sound_of(path):
    """Mono 16 kHz samples as float32 in [-1, 1]; empty if the video has no sound."""
    r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", *ffmpeg_input(path), "-vn", "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"],
                       capture_output=True)
    return np.frombuffer(r.stdout, np.int16).astype(np.float32) / 32768


def frames_of(path):
    """[(seconds, image)], a frame every FRAME_EVERY seconds from the start."""
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", *ffmpeg_input(path), "-vf",
                        f"fps=1/{FRAME_EVERY}:start_time=0:round=down:eof_action=pass,scale={FRAME_EMBED_PX}:{FRAME_EMBED_PX}:force_original_aspect_ratio=decrease",
                        "-q:v", "3", f"{tmp}/%05d.jpg"], check=True)
        return [(i * FRAME_EVERY, open_image(f, FRAME_EMBED_PX)) for i, f in enumerate(sorted(Path(tmp).glob("*.jpg")))]


def windows(x):
    """[(seconds, samples)]: SOUND_WIN-second pieces; a last piece under 2 s joins the one before."""
    n = SOUND_WIN * RATE
    if len(x) < RATE or np.abs(x).max() < 1e-4:  # under a second, or silent
        return []
    out = [(i // RATE, x[i:i + n]) for i in range(0, len(x), n)]
    if len(out) > 1 and len(out[-1][1]) < 2 * RATE:
        t, last = out.pop(); out[-1] = (out[-1][0], np.concatenate([out[-1][1], last]))
    return out


def embed_video(con, uuid, path):
    """Embeds one video's frames and sound into clips, and keeps its frames. Returns (frames, sounds)."""
    m = embed.model(audio=True)
    fr, so = frames_of(path), windows(sound_of(path))
    rows = []
    if fr:
        V = m.encode([im for _, im in fr], batch_size=8, normalize_embeddings=True).astype(np.float32)
        frames = managed_path(media_root(con), "frames")
        d = managed_path(frames, uuid)
        for directory in (frames, d):
            private_directory(directory, restrict_existing=True)
        for (t, im), v in zip(fr, V):
            im.thumbnail((THUMB_PX, THUMB_PX))
            save_jpeg(im, managed_path(d, f"{t}.jpg"), quality=80)
            rows.append((uuid, "frame", t, v.tobytes()))
    if so:
        V = m.encode([{"audio": {"array": x, "sampling_rate": RATE}} for _, x in so], batch_size=4,
                     normalize_embeddings=True).astype(np.float32)
        rows += [(uuid, "sound", t, v.tobytes()) for (t, _), v in zip(so, V)]
    con.execute("delete from clips where uuid=?", (uuid,))
    con.executemany("insert into clips values(?,?,?,?)", rows)
    return len(fr), len(so)


def local_file(p):
    """The video as shown in Photos (edited if it was), if it's on this Mac."""
    f = p.path_edited if p.hasadjustments else p.path
    return f if f and Path(f).is_file() else None


VIDEO_FILES = (".mov", ".mp4", ".m4v", ".3gp", ".3g2", ".avi", ".mpg", ".mts")  # 3gp: 2010 phones
DOWNLOAD_BATCH = 25  # videos per downloading process; each holds at most this many files at once


def downloads(uuids, tmp):
    """Yields (uuid, file or None, error) as a `photosearch download-videos` process gets each from iCloud, so one
    video can be embedded while the next downloads. PhotoKit runs in its own process, so a crash (pyobjc segfaulted
    on edited videos) only loses the video it was on, which is tried again next run."""
    import sys
    queue = list(uuids)
    while queue:
        batch, queue, seen = queue[:DOWNLOAD_BATCH], queue[DOWNLOAD_BATCH:], set()
        proc = subprocess.Popen([sys.executable, "-m", "photosearch", "download-videos", tmp, *batch],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        for line in proc.stdout:
            u, _, rest = line.rstrip("\n").partition(" ")
            if u in batch and u not in seen:
                seen.add(u)
                if rest.startswith("ok "):
                    exported = Path(rest[3:]).resolve()
                    if exported.is_relative_to(Path(tmp).resolve()) and exported.is_file():
                        yield u, exported, None
                    else:
                        yield u, None, "the download did not return a local export"
                else:
                    yield u, None, rest
        proc.wait()
        left = [u for u in batch if u not in seen]
        if left:  # it crashed on the first of these; the others go to a new process
            yield left[0], None, f"the download process stopped (exit {proc.returncode})"
            queue = left[1:] + queue


def cmd_download_videos(a):
    """For `downloads`: each video from iCloud into a.dir, printing "UUID ok PATH" or "UUID ERROR" as it goes."""
    from osxphotos import ExportOptions, PhotoExporter
    from .store import photos_db
    pdb = photos_db()
    for u in a.uuids:
        p = pdb.get_photo(u)
        if not p or not visible_asset(p):
            continue
        try:
            d = managed_path(Path(a.dir), u)
            private_directory(d)
            # the original, even of an edited video: PhotoKit rendering an edit crashed the process every time
            with user_held("photokit"):
                r = PhotoExporter(p).export(str(d), options=ExportOptions(download_missing=True, use_photokit=True,
                                                                          edited=False, timeout=300))
            f = [x for x in r.exported if Path(x).suffix.lower() in VIDEO_FILES]
            print(f"{u} ok {f[0]}" if f else f"{u} {r.error or 'nothing exported'} {[Path(x).name for x in r.exported]}", flush=True)
        except Exception as ex:
            print(f"{u} {ex.__class__.__name__}: {ex}"[:300], flush=True)


def ffmpeg_available():
    return shutil.which("ffmpeg") is not None


def embed_videos(con, pdb, icloud=False, limit=None, *, background=False):
    """Reads every video not done yet, newest first. Without icloud, only those already on this Mac; the rest wait
    for `photosearch videos --icloud`. A video that couldn't be read is tried again next time."""
    if not ffmpeg_available():
        print("videos: skipped, ffmpeg isn't installed (brew install ffmpeg)")
        return
    icloud = icloud and not background
    done = con.execute("select count(*) from videos_done where error is null").fetchone()[0]
    order = "d.at asc, " if background else ""
    todo = [u for (u,) in con.execute(f"""
        select p.uuid from photos p left join videos_done d using (uuid)
        where p.kind='video' and (d.uuid is null or d.error is not null)
        order by {order}p.date desc, p.uuid
    """)]
    if limit and not background:
        todo = todo[:limit]
    photos = {u: p for u in todo if (p := pdb.get_photo(u)) and visible_asset(p)}
    here = {u: f for u, p in photos.items() if (f := local_file(p))}
    away = [u for u, p in photos.items() if u not in here and not p.hasadjustments]
    if background:
        here = dict(list(here.items())[:limit])
    print(f"videos: {done} done, {len(here) + (len(away) if icloud else 0)} to read", flush=True)
    t0, n = time.time(), 0

    def read(u, f, err):
        nonlocal n
        nf = ns = 0
        if f:
            try:
                with con:
                    nf, ns = embed_video(con, u, f)
                    con.execute("insert or replace into videos_done values(?,?,?,?,?)",
                                (u, nf, ns, None, datetime.now().isoformat()))
                    if nf or ns:
                        bump_generation(con)
            except Exception as ex:  # ffmpeg can't read it: try again next time
                err = f"{ex.__class__.__name__}: {ex}"[:300]
        if err:
            print(f"\n  couldn't read {u}: {err}")
            with con:
                con.execute("insert or replace into videos_done values(?,?,?,?,?)",
                            (u, 0, 0, err, datetime.now().isoformat()))
        n += 1
        print(f"\r{n} read  {(time.time() - t0) / n:.1f} s each   ", end="", flush=True)

    for u, f in here.items():
        read(u, f, None)
    if icloud and away:
        with tempfile.TemporaryDirectory() as tmp:
            for u, f, err in downloads(away, tmp):
                read(u, f, err)
                shutil.rmtree(Path(tmp) / u, ignore_errors=True)
    if todo:
        print(f"\nvideos: {n} read in {(time.time() - t0) / 60:.1f} min"
              + (f"; {len(away)} are only in iCloud (`photosearch videos --icloud` downloads them)" if away and not icloud else ""))


def cmd_videos(a):
    from .index import check_settings, stop_with
    from .store import db, photos_db
    background = getattr(a, "background", False)
    if not ffmpeg_available():
        print("videos: skipped, ffmpeg isn't installed (brew install ffmpeg)")
        return
    if background:
        os.nice(10)
        if pid := os.environ.get("PHOTOSEARCH_STOP_WITH"):
            threading.Thread(target=stop_with, args=(int(pid),), daemon=True).start()
    try:
        with held("index", wait=not background), closing(db()) as con:
            tokens = con.execute("select value from meta where key='vision_tokens'").fetchone()
            if tokens:
                embed.VISION_TOKENS = int(tokens[0])
            check_settings(con)
            embed_videos(con, photos_db(), a.icloud, a.limit, background=background)
    except BlockingIOError:
        if not background:
            raise
        print("videos: another index job is running, trying again later")


_clips = (None,)

class ClipIndex(NamedTuple):
    uuids: list[str]
    starts: np.ndarray
    sound: np.ndarray
    seconds: np.ndarray
    vectors: np.ndarray
    base: np.ndarray
    owners: np.ndarray
    frames: np.ndarray


def _nearest_frames(starts, sound, seconds):
    """Clip row of the closest kept frame, or -1 if the video has no frames."""
    nearest = np.full(len(seconds), -1, dtype=int)
    for a, b in zip(starts, [*starts[1:], len(seconds)]):
        frames = a + np.flatnonzero(~sound[a:b])
        if not len(frames):
            continue
        nearest[frames] = frames
        sounds = a + np.flatnonzero(sound[a:b])
        if not len(sounds):
            continue
        mid = seconds[sounds] + SOUND_WIN / 2
        times = seconds[frames]
        split = np.searchsorted(times, mid)
        left = np.maximum(split - 1, 0)
        right = np.minimum(split, len(times) - 1)
        # In a tie, keep the earlier frame, as in the ordered clip rows.
        use_right = np.abs(times[right] - mid) < np.abs(times[left] - mid)
        nearest[sounds] = frames[np.where(use_right, right, left)]
    return nearest


def _clip_index(con):
    global _clips
    stamp = cache_revision(con, clips=True)
    cached = _clips
    if cached[0] != stamp:
        rows = con.execute("select uuid, clips.kind, t, clips.vec from clips join photos using(uuid) "
                           "order by uuid, clips.kind, t").fetchall()
        C = np.stack([np.frombuffer(r[3], np.float32) for r in rows]) if rows else np.zeros((0, DIM), np.float32)
        owner = [r[0] for r in rows]
        starts = np.array([i for i in range(len(rows)) if i == 0 or owner[i] != owner[i - 1]], int)
        sound = np.array([r[1] == "sound" for r in rows], bool)
        seconds = np.array([r[2] for r in rows], float)
        if rows:
            B = np.stack([embed.embed_query(t) for t in SOUND_BASE])
            base = (C @ B.T).mean(1)
        else:
            base = np.zeros(0, np.float32)
        owners = np.repeat(np.arange(len(starts)), np.diff(starts, append=len(rows))) if rows else starts
        cached = (stamp, ClipIndex([owner[i] for i in starts], starts, sound, seconds, C, base,
                                  owners, _nearest_frames(starts, sound, seconds)))
        if cache_revision(con, clips=True) == stamp:
            _clips = cached
    return cached[1]


def clips(con):
    """Every moment's vector, grouped by video: (uuids, starts, kinds, seconds, vectors, base)."""
    return _clip_index(con)[:6]


def moments(con, q, sounds=True):
    """{uuid: (score, seconds, heard, frame)}: each video's best moment for the query vector q, and the kept frame
    that shows it (for a sound, the one nearest its middle). Sounds only for words: a photo isn't heard."""
    index = _clip_index(con)
    if not index.uuids:
        return {}
    s = index.vectors @ q
    sound, t = index.sound, index.seconds
    s = np.where(sound, s - index.base + SOUND_AT, s) if sounds else np.where(sound, -np.inf, s)
    peaks = np.maximum.reduceat(s, index.starts)
    # argmax chooses the first maximum, including the first NaN if there is one.
    matches = (s == peaks[index.owners]) | np.isnan(s)
    winners = np.minimum.reduceat(np.where(matches, np.arange(len(s)), len(s)), index.starts)
    return {u: (float(s[i]), float(t[i]), bool(sound[i]), int(t[f]) if f >= 0 else None)
            for u, i, f in zip(index.uuids, winners, index.frames[winners])}


def frame_list(con, uuid):
    """The seconds at which a video has a kept frame, for flipping through it."""
    if not indexed(con, uuid):
        return []
    frames = managed_path(media_root(con), "frames", uuid)
    return [int(r[0]) for r in con.execute("select t from clips where uuid=? and kind='frame' order by t", (uuid,))
            if managed_path(frames, f"{int(r[0])}.jpg").is_file()]
