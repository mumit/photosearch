"""photosearch: semantic search over an Apple Photos library with EmbeddingGemma 2.

  photosearch index [--rebuild] [--quick] [--limit N] [--library PATH]   embed photos, and new videos on this Mac (incremental)
  photosearch search "kids on a slide" [-k 24] [--person NAME] [--after 2020-01-01] [--before ...]
  photosearch similar UUID [-k 24]                      photos that look like this one
  photosearch serve [--port 8765] [--lan]               the web page: search, map, galaxy, time machine, games, albums
  photosearch album "Name" "query" [-k 50]              put the results into a Photos album
  photosearch today [--day 08-14]                       photos from this day in earlier years
  photosearch trips                                     trips, found from where photos were taken
  photosearch review 2025|trip-2024-05-02 [--export F.html]   a year or a trip as a slideshow
  photosearch eval run NAME tokens=70 | score | report   compare two variants of the index, judged blind
  photosearch dates [set GROUP 2007-01 | undo GROUP|all]  date the photos whose date is a placeholder
  photosearch videos [--icloud] [--limit N]             embed each video's sound and a frame every 3 s
  photosearch why "a red balloon" UUID [--out F.jpg]     why a photo matches: where in it, which words, what it sees
  photosearch text [--limit N]                          read the words in photos (signs, pages), so searches find them
  photosearch library [--library PATH]                  which Photos library it reads, and how many items it has
  photosearch update [--check]                          the newest release, for an installed copy

Nothing is downloaded from iCloud: with "Optimize Mac Storage" on we embed the
local preview Photos keeps (the model only sees ~280 visual tokens anyway).
Only `videos --icloud` downloads (videos), and `fetch` (full-size photos).
"""
import argparse, json, sys
from pathlib import Path

from . import embed, startup, states, watch
from .config import DATA
from .shared import atomic_write
from .store import coverage, db, index_library, other_indexes, photos_db, register, visible_photos
from .index import cmd_index, cmd_thumbs
from .search import search, similar
from .places import trips
from .explore import on_this_day
from .stories import REVIEWS, auto_review, date_range, load_review, render_review, save_review, story_uuids
from .photos_app import add_now, cmd_add_to_album, cmd_fetch, fetch_large, needs_fetch
from .server import cmd_serve
from .family import photos_albums
from .demo import cmd_demo_check
from .evals import cmd_eval
from .videos import cmd_download_videos, cmd_videos
from .dates import cmd_dates
from .why import cmd_why
from .book import cmd_book, cmd_calendar
from .text import cmd_read_text, cmd_text
from .update import cmd_update, version


def cmd_album(a):
    uuids = [r["uuid"] for r in search(db(), a.query, a.k, **fkw(a))]
    n = add_now(a.name, uuids)
    print(f"added {n} photos to album '{a.name}'")


def show(results):
    for r in results:
        who = ", ".join(r["persons"])
        when = f"  {'heard' if r['heard'] else 'seen'} at {int(r['at']) // 60}:{int(r['at']) % 60:02}" if "at" in r else ""
        print(f"{r['score']:.3f}  {r['date']}  {r['kind']:5}  {r['uuid']}  {r['place'][:40]}  {who}{when}")


def fkw(a):
    return dict(person=a.person, after=a.after, before=a.before, kind=a.kind, place=a.place)


def cmd_search(a): show(search(db(), a.query, a.k, a.exclude, **fkw(a)))
def cmd_similar(a): show(similar(db(), a.uuid, a.k, **fkw(a)))


def cmd_trips(a):
    con = db()
    made = {f.stem: json.loads(f.read_text()).get("made_by") for f in REVIEWS.glob("*.json")} if REVIEWS.exists() else {}
    for t in trips(con):
        tag = {"agent": "  ✨ curated", "claude": "  ✨ curated", "auto": "  (automatic review)"}.get(made.get(t["id"]), "")
        print(f"{t['id']}  {date_range(t['start'], t['end']):30}  {t['photos']:5} photos  {t['name']}{tag}")


def cmd_review(a):
    con = db()
    if a.auto:
        save_review(auto_review(con, a.story), replace=True)
    r = load_review(con, a.story, make=True)
    print(f"{r['title']}: {sum(len(c['photos']) for c in r['chapters'])} photos in {len(r['chapters'])} chapters "
          f"(made by {r['made_by']})")
    if a.export:
        if need := [u for u in story_uuids(r) if needs_fetch(con, u)]:
            print(f"fetching full-size copies of {len(need)} photos from iCloud…")
            fetch_large(con, need, log=print)
        with atomic_write(a.export, "w") as f:
            f.write(render_review(con, r, embed=True))
        print(f"wrote {a.export} ({Path(a.export).stat().st_size / 1e6:.1f} MB): one file, opens in any browser")


def cmd_status(a):
    con = db()
    c = coverage(con)
    register(con)  # so another copy on this Mac can find this index
    print(f"{c['photos']:,} photos and {c['videos']:,} videos indexed, in {DATA}")
    model = startup.current()
    if model["stage"] == "loading":
        print("- search startup: loading the model")
    elif model["stage"] == "labels":
        print("- search startup: preparing labels")
    elif model["stage"] == "failed":
        print(f"- search startup: {model['error']} Choose Retry on the web page on this Mac.")
    elif model["stage"] == "ready":
        print("- search startup: ready")
    video = watch.video_progress(con)
    if video["total"]:
        print(f"- video sound and later frames: {video['read']:,} of {video['total']:,} videos read"
              + (" (reading local videos)" if video["stage"] == "reading" else ""))
    for folder, n in other_indexes(index_library()) if index_library() else []:
        print(f"- another index of this library, of {n:,} items, is in {folder} (PHOTOSEARCH_DATA picks one)")
    for g in c["gaps"]:
        extra = ", ".join(f"{n:,} {k}" for k, n in g.get("why", {}).items()) or (f"{g['failed']:,} couldn't be read" if g.get("failed") else "")
        print(f"- {g['n']:,} {g['gap']}{f' ({extra})' if extra else ''}: {g['fix']}")
    if not c["gaps"]:
        print("nothing missing")


def cmd_library(a):
    if a.albums:
        for album in photos_albums(a.library or index_library()):
            print(f"{album.uuid}  {' / '.join([*album.folder_names, album.title])}")
        return
    lib = photos_db(a.library)
    print(lib.library_path, len(visible_photos(lib)))


def cmd_today(a):
    r = on_this_day(db(), a.day)
    if r["window"]:
        print(f"nothing on {r['day']} itself; the week around it:")
    for y in r["years"]:
        trip = f"  (trip: {y['trip']['name']}, {y['trip']['id']})" if y["trip"] else ""
        ago = "this year" if not y["ago"] else f"{y['ago']} year{'s' * (y['ago'] > 1)} ago"
        print(f"\n{y['year']} · {ago}{trip}")
        show([dict(x, score=0.0) for x in y["photos"]])


def main():
    ap = argparse.ArgumentParser(prog="photosearch", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=f"photosearch {version()}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def filters(p):
        p.add_argument("-k", type=int, default=24)
        p.add_argument("--person"); p.add_argument("--after"); p.add_argument("--before"); p.add_argument("--place")
        p.add_argument("--kind", choices=["photo", "video"])

    p = sub.add_parser("index"); p.add_argument("--limit", type=int)
    p.add_argument("--rebuild", action="store_true", help="build and verify a fresh index before replacing the current "
                   "one, keeping saved choices, stories and dates")
    p.add_argument("--library", help="a Photos library, or a folder of photos (and the folders in it), instead of the system library")
    p.add_argument("--only-new", action="store_true", help="refresh new and edited photos and skip quick redos "
                   "(what `serve` runs)")
    retry = p.add_mutually_exclusive_group()
    retry.add_argument("--retry-skipped", dest="skipped", action="store_const", const="only",
                       help="retry skipped items, including images that could not be decoded")
    retry.add_argument("--skipped", choices=("defer", "due"), help=argparse.SUPPRESS)
    p.add_argument("--here", action="store_true", help="start an index in this data folder even if this Mac has another "
                   "of the same library")
    p.add_argument("--batch", type=int, help="photos per batch (default: 4 for a first full-quality index on MPS, 16 otherwise)")
    p.add_argument("--quick", action="store_true", help="a first index about 5x faster, at slightly lower quality; "
                   "a plain `index` later redoes it at full quality, newest first (stop it any time)")
    p.add_argument("--no-videos", action="store_true", help="skip reading new videos' sound and frames (`photosearch videos` does it later)")
    p.add_argument("--vision-tokens", type=int, default=embed.VISION_TOKENS,
                   help="per-image token budget; keep it the same for the whole index"); p.set_defaults(fn=cmd_index)
    p = sub.add_parser("search"); p.add_argument("query"); p.add_argument("--exclude", help='e.g. "a selfie"')
    filters(p); p.set_defaults(fn=cmd_search)
    p = sub.add_parser("similar"); p.add_argument("uuid"); filters(p); p.set_defaults(fn=cmd_similar)
    p = sub.add_parser("album"); p.add_argument("name"); p.add_argument("query"); filters(p); p.set_defaults(fn=cmd_album)
    p = sub.add_parser("add-to-album", help="add photos (by uuid) to an album in Photos; used by the web page")
    p.add_argument("name"); p.add_argument("uuids", nargs="+")
    p.add_argument("--locked", action="store_true", help=argparse.SUPPRESS)  # its parent holds the Photos lock
    p.set_defaults(fn=cmd_add_to_album)
    p = sub.add_parser("serve"); p.add_argument("--port", type=int, default=8765)
    p.add_argument("--lan", action="store_true", help="let phones and tablets sign in on this network (full library unless a share is selected)")
    p.add_argument("--pause-lan-when-stale", action="store_true", help="with --lan: pause guest access until the "
                   "index is verified against its source library")
    share = p.add_mutually_exclusive_group()
    share.add_argument("--share-album", metavar="ID", help="with --lan: share the current selection from this saved smart album")
    share.add_argument("--share-photos-album", metavar="UUID", help="with --lan: share only this Apple Photos album (see library --albums)")
    share.add_argument("--share-story", metavar="ID", help="with --lan: share only this saved reviewed story")
    p.add_argument("--include-new-matches", action="store_true", help="with --share-album: guests see the album as matches change")
    p.add_argument("--refresh-share", action="store_true", help="with --share-album: share a fresh fixed selection with a new passcode")
    p.add_argument("--new-passcode", action="store_true", help="with --lan: a new passcode, and every device signs in again")
    p.add_argument("--demo", action="store_true", help="presenter mode, for recording: only a demo's index (PHOTOSEARCH_DATA), "
                   "nothing about this Mac or how phones get in")
    p.add_argument("--no-index", action="store_true", help="don't index the library or read local videos while serving")
    p.add_argument("--local-only", action="store_true", help="keep smart search on this Mac, even with a TypeSafe key")
    p.set_defaults(fn=cmd_serve)
    p = sub.add_parser("demo-check", help="before showing a demo (PHOTOSEARCH_DATA): nothing in it from your own library")
    p.add_argument("real", help="your own library's data folder, e.g. data"); p.set_defaults(fn=cmd_demo_check)
    p = sub.add_parser("fetch", help="full-size copies from iCloud for photos whose local preview is small")
    p.add_argument("what", nargs="+", help="story ids (2025, trip-2024-05-02) or photo uuids")
    p.add_argument("--locked", action="store_true", help=argparse.SUPPRESS)  # its parent holds the photokit lock
    p.set_defaults(fn=cmd_fetch)
    p = sub.add_parser("states", help="every state machine in photosearch: what each thing can be and what moves it")
    p.set_defaults(fn=states.cmd_states)
    p = sub.add_parser("thumbs", help="rebuild thumbnails at the current size, where the source allows")
    p.set_defaults(fn=cmd_thumbs)
    p = sub.add_parser("today", help="photos from this day in earlier years")
    p.add_argument("--day", help="MM-DD instead of today"); p.set_defaults(fn=cmd_today)
    p = sub.add_parser("trips", help="trips, found from where photos were taken"); p.set_defaults(fn=cmd_trips)
    p = sub.add_parser("book", help="a story as a photo book to print: a PDF of 300 dpi pages")
    p.add_argument("story", help="a year (2025), a trip id from `photosearch trips` (trip-2024-05-02), or a story an agent "
                                 "or you made (story-grandma-at-80)")
    p.add_argument("--out", help="where to write it (default: named after the story)")
    p.add_argument("--size", choices=["a4", "letter"], default="a4", help="landscape A4 (default) or US Letter")
    p.add_argument("--bleed", action="store_true", help="3 mm extra around each page, for a print shop to trim")
    p.set_defaults(fn=cmd_book)
    p = sub.add_parser("calendar", help="a wall calendar to print, a photo a month: a PDF of 300 dpi pages")
    p.add_argument("year", type=int, nargs="?", help="the calendar's year (default: next year)")
    p.add_argument("--photos-from", type=int, help="the year whose months it shows (default: the year before)")
    p.add_argument("--title", help="for the cover (default: the year)")
    p.add_argument("--out", help="where to write it (default: calendar-YEAR.pdf)")
    p.add_argument("--size", choices=["a4", "letter"], default="a4", help="portrait A4 (default; weeks start on Monday) "
                                                                          "or US Letter (on Sunday)")
    p.add_argument("--bleed", action="store_true", help="3 mm extra around each page, for a print shop to trim")
    p.set_defaults(fn=cmd_calendar)
    p = sub.add_parser("review", help="a year or trip as a slideshow: build (if needed), optionally export as one file")
    p.add_argument("story", help="a year (2025) or a trip id from `photosearch trips` (trip-2024-05-02)")
    p.add_argument("--auto", action="store_true", help="rebuild the automatic version")
    p.add_argument("--export", metavar="FILE.html"); p.set_defaults(fn=cmd_review)
    p = sub.add_parser("eval", help="compare two variants of the index on a sample: how much they agree, and blind sheets to judge")
    ev = p.add_subparsers(dest="what", required=True)
    q = ev.add_parser("run", help="compare variant B (tokens=70, dims=256, bits=1, index=PATH) with A on a sample")
    q.add_argument("name"); q.add_argument("b"); q.add_argument("--a", default="index", help="default: this index as it is")
    q.add_argument("--photos", type=int, default=2000); q.add_argument("--seed", type=int, default=7)
    q.add_argument("-k", type=int, default=5, help="photos per row on the sheets")
    q.add_argument("--queries", help="a file of searches, one per line (default: the built-in 50)")
    q.add_argument("--speed", type=int, default=0, metavar="N", help="with tokens=: also time N photos at both settings")
    q = ev.add_parser("score", help="record which photos on a sheet fit its search")
    q.add_argument("name"); q.add_argument("n", type=int, help="the sheet's number")
    q.add_argument("--x", default="", help="numbers of row X's photos that fit, e.g. 1,2,4")
    q.add_argument("--y", default="", help="the same for row Y")
    q.add_argument("--first", default="same", choices=["x", "y", "same"], help="whose first photo fits better")
    q.add_argument("--judge", default="me")
    q = ev.add_parser("report", help="the results, unblinded"); q.add_argument("name")
    q = ev.add_parser("known-items", help="measure searches for exact photos or video moments")
    q.add_argument("tasks", help="JSON file of target tasks")
    q.add_argument("--trials", help="optional JSON file of timed trials from any search tool")
    q.add_argument("--depth", type=int, default=24, help="how many results to rank (at least 10)")
    p.set_defaults(fn=cmd_eval)
    p = sub.add_parser("dates", help="date the photos whose date in Photos is a placeholder (kept here, never in Photos)")
    p.add_argument("do", nargs="?", default="list", choices=["list", "set", "undo"])
    p.add_argument("group", nargs="?", help="an album name, or p:UUID for a loose photo and its look-alikes; undo: also all")
    p.add_argument("when", nargs="?", help="2007, 2007-01 or 2007-01-15")
    p.add_argument("--limit", type=int, default=40); p.set_defaults(fn=cmd_dates)
    p = sub.add_parser("videos", help="embed each video's sound and a frame every 3 s, so searches find what's heard and when")
    p.add_argument("--icloud", action="store_true", help="also download videos only in iCloud (~2 s each; Photos keeps the original)")
    p.add_argument("--background", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--limit", type=int); p.set_defaults(fn=cmd_videos)
    p = sub.add_parser("why", help="why a photo matches a search: where in it (a lit copy), which words, what it sees")
    p.add_argument("query"); p.add_argument("uuid", help="the photo's uuid, or its first few characters")
    p.add_argument("--out", metavar="F.jpg", help="where to write the lit copy (default why-UUID.jpg)"); p.set_defaults(fn=cmd_why)
    p = sub.add_parser("text", help="read the words in photos (signs, pages, receipts) on this Mac, so searches find them")
    p.add_argument("--limit", type=int); p.set_defaults(fn=cmd_text)
    p = sub.add_parser("status", help="how much of the library search can find so far, and what fills each gap")
    p.set_defaults(fn=cmd_status)
    p = sub.add_parser("library", help="which Photos library it reads (the index's, else the system one), and how many items")
    p.add_argument("--library"); p.add_argument("--albums", action="store_true", help="list Apple Photos albums by UUID and folder")
    p.set_defaults(fn=cmd_library)
    p = sub.add_parser("update", help="install the newest release from PyPI (a git checkout uses git pull)")
    p.add_argument("--check", action="store_true", help="only say whether there's a newer one"); p.set_defaults(fn=cmd_update)
    p = sub.add_parser("download-videos", help="download videos (by uuid) from iCloud into a folder; used by `videos --icloud`")
    p.add_argument("dir"); p.add_argument("uuids", nargs="+"); p.set_defaults(fn=cmd_download_videos)
    p = sub.add_parser("read-text", help="the words in image files, as JSON lines; used by `text`")
    p.add_argument("files", nargs="+"); p.set_defaults(fn=cmd_read_text)
    a = ap.parse_args()
    if a.fn is cmd_dates and ((a.do == "set" and not a.when) or (a.do != "list" and not a.group)):
        ap.error("dates set GROUP WHEN, or dates undo GROUP|all")
    if getattr(a, "vision_tokens", None):
        embed.VISION_TOKENS = a.vision_tokens
    try:
        a.fn(a)
    except LookupError as ex:
        sys.exit(str(ex))
