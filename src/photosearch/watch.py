"""While `serve` runs, the library is indexed by itself, so a search finds new photos without anyone running
`photosearch index`. Not a background service: it stops when `serve` does, and so does any `index` it started
(index.stop_with), and `serve --no-index` turns it off.

On a fresh install, with nothing indexed, it starts the first index at once, quick (`index --quick`, about 4× faster),
newest first, so searches work on the newest photos within minutes and the page shows how far it has got
(`progress`). Then it looks every quarter of an hour, comparing the library with the index (store.library_uuids,
read again only when Photos' database changes): `index --only-new --no-videos` processes additions and removals, and
then the quick ones are redone at full quality by a plain `index --no-videos`. Each runs in a process of its
own at low priority, so searches stay quick and a crash can't take `serve` with it. Once photo membership is
current, short batches of local videos are read for sound and later frames. Only one job writes an index at a time.

What it's doing is the index job machine, and what the page and agents are told is the index stage machine
(INDEX_JOB, STAGE). A first index that stopped part way (the model's download failed, or `serve` was
stopped) is carried on quick, as a first index, not redone slowly as new photos. The job is written to
indexing.json too, so an agent (photosearch-mcp, another process) can tell the user an index is running."""
import json, os, re, subprocess, sys, threading, time

from . import videos
from .config import DATA
from .embed import VISION_TOKENS
from .index import due_skips
from .states import Machine
from .shared import open_private, write_json
from .store import checked_library, db, library_changed, library_uuids, video_counts

FIRST, EVERY = 60, 15 * 60  # seconds: a minute after `serve` starts, then every quarter of an hour
VERIFY_EVERY = 30  # one source check shared by status requests and signed-in guests
INDEX = [sys.executable, "-m", "photosearch", "index"]
DEFER = INDEX + ["--skipped", "defer"]
COMMAND = DEFER + ["--only-new", "--no-videos"]
FIRST_INDEX = DEFER + ["--quick"]  # quick skips videos and the words in photos; the redo reads the words
REDO = DEFER + ["--no-videos"]
RETRY = INDEX + ["--no-videos", "--skipped", "due"]
VIDEO_BATCH = 12
VIDEO = [sys.executable, "-m", "photosearch", "videos", "--background", "--limit", str(VIDEO_BATCH)]
NO_ACCESS = re.compile(r"permission|not permitted|unable to open|authoriz", re.I)
STATE = DATA / "indexing.json"  # state, with serve's pid, for other processes (current)
state: dict = dict(job=None, since=None, error=None)  # what's running now, and why the last run stopped, for the page

# `serve` indexing the library by itself (watch.py). first: nothing indexed yet, so `index --quick`; new: photos
# new in Photos; redo: full-quality vectors; retry: skipped previews; videos: local sound and frames.
JOBS = ("first", "new", "redo", "retry", "videos")
INDEX_JOB = Machine("index job", "watch.check, watch.check_videos", "idle", {
    "idle": {j: j for j in JOBS},
    "failed": {j: j for j in JOBS},
    **{j: {"done": "idle", "fail": "failed"} for j in JOBS},
}, "what `serve`'s indexing is doing; shared with agents (watch.current)")

# What the page's banner and an agent are told about the index (watch.stage), from the job, the photos indexed, and
# whether a first index is unfinished (watch.unfinished).
STAGE = Machine("index stage", "watch.stage", "empty", {
    "empty": {"start": "starting", "fail": "blocked", "done": "ready"},
    "blocked": {"start": "starting"},
    "starting": {"photos": "first", "fail": "blocked", "stop": "empty", "done": "ready"},
    "first": {"done": "ready", "fail": "partial", "stop": "partial"},
    "partial": {"start": "first", "done": "ready"},
    "ready": {},
}, "empty: nothing indexed; blocked: it couldn't start (often Full Disk Access); starting: the first index is "
   "starting (the model may be downloading); first: photos arriving, search works on those; partial: a first index "
   "that stopped part way, carried on by `serve`; ready: indexed (new photos and redos happen quietly)")


def job_state(s=None):
    """Where the index job machine is (INDEX_JOB): the job running, else failed or idle."""
    s = s or state
    return s["job"] or ("failed" if s["error"] else "idle")


def move(event, **changes):
    """Move the index job machine on by event (refused if it has no such move), and tell other processes."""
    nxt = INDEX_JOB.next(job_state(), event)
    state.update(changes, job=nxt if nxt in JOBS else None)
    try:
        write_json(STATE, dict(state, pid=os.getpid()))
    except OSError:
        pass  # only agents miss out


def current():
    """What `serve`'s indexing is doing, from any process: this one's own, else serve's (indexing.json) while that
    serve runs."""
    try:
        s = json.loads(STATE.read_text())
    except (OSError, ValueError):
        return dict(state)
    if s.get("pid") == os.getpid():
        return dict(state)
    try:
        os.kill(int(s["pid"]), 0)
    except (OSError, KeyError, TypeError, ValueError):
        return dict(job=None, since=None, error=None)  # that serve has gone
    return {k: s.get(k) for k in state}


_UNREAD = object()


def new_photos(con, lib=_UNREAD):
    """How many photos and videos are in Photos but not in this index, leaving out ones `index` tried and skipped."""
    if lib is _UNREAD:
        lib = library_uuids()
    if lib is None:
        return 0
    return len(lib - known_photos(con))


def known_photos(con):
    return {u for (u,) in con.execute("select uuid from photos union select uuid from skipped")}


def complete(con):
    return con.execute("select 1 from meta where key='indexed'").fetchone() is not None


def needs_reconciliation(con):
    return con.execute("select 1 from meta where key='visibility' and not exists "
                       "(select 1 from meta where key='visibility_cleanup')").fetchone() is None


def unfinished(con, lib=_UNREAD):
    """How many photos a first index that stopped part way has left (0 if none did): every photo indexed is quick, and
    no `index` has been through the whole library (meta "indexed"; an index from before that has redone some)."""
    if complete(con) or \
            con.execute("select 1 from photos where quick is null limit 1").fetchone():
        return 0
    return new_photos(con, lib)


def job(con):
    """(what to do, how many, its command), or None: a first index (nothing indexed yet, or a first index that stopped
    part way), else reconcile changed membership or an older index, else redo quick first vectors at full quality."""
    if not complete(con) and not con.execute("select 1 from photos limit 1").fetchone():
        return "first", None, FIRST_INDEX
    if n := unfinished(con):
        return "first", n, FIRST_INDEX
    if needs_reconciliation(con):
        return "new", 0, COMMAND
    lib = library_uuids()
    if lib is not None:
        have = known_photos(con)
        if lib != have:
            return "new", len(lib - have), COMMAND
        if library_changed(con):
            return "new", 0, COMMAND
        if due := due_skips(con):
            return "retry", len(due), RETRY
    if n := con.execute("select count(*) from photos where quick").fetchone()[0]:
        return "redo", n, REDO
    return None


def last_line(log, start):
    """The last line `index` wrote to the log from byte start on: why it stopped."""
    with open_private(log, os.O_RDONLY, "rb") as f:
        f.seek(start)
        lines = [x.strip() for x in re.split(r"[\r\n]", f.read().decode(errors="replace")) if x.strip()]
    return lines[-1] if lines else ""


def check(con, log=print):
    """Do whatever needs doing. Returns how many photos were new (0 for a first index or a redo, or nothing to do)."""
    todo = job(con)
    if not todo:
        return 0
    kind, n, cmd = todo
    tokens = con.execute("select value from meta where key='vision_tokens'").fetchone()
    if tokens and tokens[0] != str(VISION_TOKENS):
        # A quick first index is only supported at the default settings.
        cmd = [arg for arg in cmd if arg != "--quick"] + ["--vision-tokens", tokens[0]]
    log("nothing indexed yet: the first index starts now, quick, newest first…" if kind == "first" and n is None else
        f"carrying on with the first index: {n:,} to go, quick, newest first…" if kind == "first" else
        f"indexing {n:,} new from Photos…" if kind == "new" and n else
        f"retrying {n:,} skipped previews…" if kind == "retry" else
        "reconciling the index with the library…" if kind == "new" else f"redoing {n:,} quick first photos at full quality…")
    f = DATA / "index.log"
    move(kind, since=time.time(), error=None)
    r = None
    try:
        with open_private(f, os.O_WRONLY | os.O_APPEND | os.O_CREAT, "a") as out:
            start = os.fstat(out.fileno()).st_size
            r = subprocess.run(cmd, stdout=out, stderr=subprocess.STDOUT, preexec_fn=lambda: os.nice(10),
                               env=dict(os.environ, PHOTOSEARCH_STOP_WITH=str(os.getpid())))  # index.stop_with
    finally:
        if r is not None and r.returncode == 0:
            move("done")
        else:
            move("fail", error=(last_line(f, start) or f"`photosearch index` stopped (exit {r.returncode})") if r is not None
                 else "`photosearch index` couldn't be started")
    if r.returncode == 0:
        log({"first": "the first index is done: every photo is in searches",
             "new": "indexed: they're in searches now" if n else "index reconciled with the library",
             "retry": "finished retrying skipped previews",
             "redo": "redone: every photo is at full quality"}[kind])
    else:
        log(f"indexing stopped (exit {r.returncode}), tried again later; see {f}")
    return n if kind == "new" else 0


def check_videos(con, log=print):
    """Read a bounded batch of local videos after photo work. Return whether unfinished work made progress."""
    pending = video_counts(con)["pending"]
    if not pending or not videos.ffmpeg_available():
        return False
    todo = job(con)
    if (todo and todo[0] != "redo") or library_uuids() is None:
        return False
    path = DATA / "videos.log"
    move("videos", since=time.time(), error=None)
    result = None
    try:
        with open_private(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, "a") as out:
            result = subprocess.run(VIDEO, stdout=out, stderr=subprocess.STDOUT,
                                    env=dict(os.environ, PHOTOSEARCH_STOP_WITH=str(os.getpid())))
    finally:
        if result is not None and result.returncode == 0:
            move("done")
        else:
            move("fail", error="Couldn't read local videos. See videos.log.")
            log(f"reading local videos stopped, tried again later; see {path}")
    remaining = video_counts(con)["pending"]
    return 0 < remaining < pending


def video_progress(con, now=None):
    v = video_counts(con)
    if (current() if now is None else now)["job"] == "videos":
        stage = "reading"
    elif not v["pending"]:
        stage = "ready"
    elif not videos.ffmpeg_available():
        stage = "missing-ffmpeg"
    else:
        stage = "waiting"
    return dict(v, stage=stage)


def stage(job, photos, error, left, indexed=False):
    """Where the index stage machine is (STAGE), for the page's banner and agents. left: what a first index
    that stopped part way has left (unfinished)."""
    if not photos:
        return "starting" if job == "first" else "ready" if indexed else "blocked" if error else "empty"
    return "first" if job == "first" else "partial" if left else "ready"


def library_status(con):
    """The current source check and the last completed reconciliation, independently of index progress."""
    meta = dict(con.execute("select key, value from meta where key in ('library', 'library_scan', 'library_verified_at')"))
    library, indexed_at = meta.get("library"), meta.get("library_verified_at")
    check = checked_library(library, max_age=VERIFY_EVERY, indexed_at=indexed_at)
    lib = check.snapshot[1]
    if not library:
        state = "unconfigured"
    elif lib is None:
        state = "unavailable"
    elif check.stamp_key != meta.get("library_scan"):
        state = "pending"
    else:
        state = "verified"
    return dict(state=state, last_checked=max(filter(None, (check.last_checked, indexed_at)), default=None),
                last_indexed=indexed_at), lib


def progress(con):
    """For the page and agents: how far indexing has got. stage: see STAGE; job: see INDEX_JOB.
    library: how many photos and videos Photos has (None until it can be read); error: why the last run
    stopped, with hint "access" if it couldn't read Photos."""
    source, lib = library_status(con)
    now = current()
    photos, quick, generation = con.execute("select count(*), count(quick), coalesce((select cast(value as int) "
                                            "from meta where key='index_generation'), 0) from photos").fetchone()
    err = now["error"]
    return dict(stage=STAGE.check(stage(now["job"], photos, err, photos and unfinished(con, lib), complete(con))),
                job=now["job"], since=now["since"], photos=photos, quick=quick, generation=generation, source=source,
                library=len(lib) if lib is not None else None, error=err, hint="access" if err and NO_ACCESS.search(err) else None,
                video=video_progress(con, now))


def start(log=print):
    """Index now and then, starting immediately if the index has yet to reconcile visible membership."""
    def urgent(con):
        try:
            return needs_reconciliation(con) or (job(con) or ("",))[0] == "first"
        except Exception:
            return False

    def loop():
        con = db()
        time.sleep(0 if urgent(con) else FIRST)
        while True:
            more_videos = False
            try:
                check(con, log)
                more_videos = check_videos(con, log)
            except Exception as ex:  # an unreadable library, say: try again next time
                log(f"looking for new photos: {ex.__class__.__name__}: {ex}")
            # a first index that couldn't start or stopped (no access to Photos yet, say) is tried again soon, not in
            # 15 minutes
            time.sleep(FIRST if more_videos or state["error"] and urgent(con) else EVERY)
    threading.Thread(target=loop, daemon=True, name="new photos").start()
