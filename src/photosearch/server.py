"""`photosearch serve`: the web page and its API."""
import json, re, sys, time
from datetime import date
from pathlib import Path

import numpy as np

from . import embed, evals, folders, keepday, memory, photos_app, smartbox, startup, watch
from .config import DATA, LIBRARY, ROOT, WEB
from .store import ThreadCon, index_library, indexed, indexed_ids, media_root, photo_info, photos_db
from .images import photo_jpeg
from .search import MAX_EXAMPLES, best_of, can_refine, refine, search, search_filters, similar
from .checks import CHECK_N, check
from .smartbox import parse_query
from .places import near, world
from .people import people, person, choose as choose_portrait, face
from .explore import SURPRISE_HISTORY, around, days, galaxy, game_round, on_this_day, overview, photo_math, rediscover, surprise, timeline
from .stories import STORY_ID, RevisionConflict, edit_review, export_name, load_review, render_review, stories, story_candidates, story_for_editor, story_uuids
from .albums import album_preview, album_to_photos, album_view, albums, delete_album, save_album
from .dupes import DUP_LEVELS, dupes, dupes_choose, dupes_send
from .clutter import clutter, clutter_choose, clutter_send
from .dates import next_group, set_date, undo as undo_dates
from .thennow import then_and_now
from .picks import loved_by, pick, picks
from .recreate import ideas as recreate_ideas, post as recreate_post, recreations
from .videos import frame_list
from .why import explain, vocab
from .photos_app import Fetcher
from .lan import LOGIN, LanAccess
from .family import FamilyShare, album_share_preview
from .shared import user_held

VIDEO_FRAME = re.compile(r"[0-9A-F-]{36}/\d{1,6}\.jpg")  # a frame kept by `photosearch videos`
UUID_ISH = re.compile(r"[0-9A-F-]{36}")
GUEST_PAUSED = "Sharing is paused while Photosearch checks the library on the Mac. Try again after it has been indexed."


def app_icon(px):
    """The app icon: the brand's colour wheel (amber, coral, violet, blue, green, as in the page's logo) around a dark
    lens. Drawn once, then cached."""
    f = DATA / f"icon-{px}.png"
    if not f.exists():
        from PIL import Image, ImageFilter
        stops = np.array([(242, 179, 61), (232, 102, 74), (143, 91, 214), (62, 143, 214), (79, 192, 141), (242, 179, 61)], float)
        y, x = np.mgrid[0:px, 0:px] / px - 0.5
        t = ((np.degrees(np.arctan2(y, x)) + 110) % 360) / 360 * (len(stops) - 1)
        i = np.floor(t).astype(int); w = (t - i)[..., None]
        rgb = stops[i] * (1 - w) + stops[np.minimum(i + 1, len(stops) - 1)] * w
        r = np.hypot(x, y)[..., None]
        rgb = rgb * (1.08 - 0.5 * np.clip(r - 0.3, 0, 1))  # a little darker towards the corners
        lens = r[..., 0] < 0.24
        rgb[lens] = (15, 14, 12)
        rgb[(r[..., 0] >= 0.24) & (r[..., 0] < 0.262)] = (246, 241, 232)
        hl = (np.hypot(x + 0.08, y + 0.08) < 0.035)  # a glint on the lens
        rgb[hl] = rgb[hl] * 0.75 + 255 * 0.25
        img = Image.fromarray(np.clip(rgb, 0, 255).astype(np.uint8))
        img.resize((px * 2, px * 2)).filter(ImageFilter.SMOOTH).resize((px, px), Image.LANCZOS).save(f)
    return f.read_bytes()


MANIFEST = json.dumps(dict(name="Photosearch", short_name="Photos", start_url="/", display="standalone", background_color="#0f0e0c",
                           theme_color="#0f0e0c", icons=[dict(src="/icon-192.png", sizes="192x192", type="image/png"),
                                                         dict(src="/icon-512.png", sizes="512x512", type="image/png", purpose="any maskable")]))


# The page's own files, by name: nothing else under web/ is served
STATIC = {"/app.css": "text/css; charset=utf-8"} | {f"/js/{f.name}": "text/javascript; charset=utf-8" for f in (WEB / "js").glob("*.js")}


def presenter_library(a):
    """`serve --demo`, for recording a demo: the name of the library it shows, or exits if this isn't a demo index.
    It must be a separate data folder (PHOTOSEARCH_DATA) built from a separate Photos library, never your own."""
    if a.lan:
        sys.exit("--demo is for recording on this Mac, so it doesn't go with --lan")
    if DATA.resolve() == (ROOT / "data").resolve():
        sys.exit("--demo needs a demo's data folder (PHOTOSEARCH_DATA=...): data/ is your own library's index")
    lib = index_library()
    if not lib:
        sys.exit(f"{DATA} doesn't record which Photos library it's of: run `photosearch index --library ...` for it")
    try:
        from osxphotos.utils import get_system_library_path
        system = get_system_library_path() or str(LIBRARY)
    except Exception:
        system = str(LIBRARY)
    if Path(lib).resolve() == Path(system).resolve():
        sys.exit(f"{DATA} is an index of your own library ({lib}), not a demo's")
    return Path(lib).stem


class Checked(list):
    """Search results, and whether Jev checked them (✨, checks.py)."""
    def __init__(self, items, checked):
        super().__init__(items); self.checked = checked


def cmd_serve(a):
    def start_index():
        if not a.demo and not getattr(a, "no_index", False):
            watch.start(lambda m: print(f"new photos: {m}", flush=True))

    with make_server(a, on_ready=start_index, publish=True) as httpd:
        httpd.serve_forever()


def make_server(a, *, on_ready=None, publish=False):
    """The web server for `serve`'s arguments, listening but not yet answering (serve_forever does)."""
    from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
    from urllib.parse import urlparse, parse_qs
    demo = presenter_library(a) if getattr(a, "demo", False) else None
    pause_lan = getattr(a, "pause_lan_when_stale", False)
    if pause_lan and not a.lan:
        raise LookupError("--pause-lan-when-stale needs --lan")
    scopes = [(kind, selected) for kind in ("album", "photos-album", "story")
              if (selected := getattr(a, f"share_{kind.replace('-', '_')}", None)) is not None]
    if scopes and (not a.lan or len(scopes) != 1):
        raise LookupError("select one collection to share with --lan")
    scope = scopes[0] if scopes else None
    live, refresh = getattr(a, "include_new_matches", False), getattr(a, "refresh_share", False)
    if (live or refresh) and (not scope or scope[0] != "album"):
        raise LookupError("--include-new-matches and --refresh-share require --lan --share-album")
    if live and refresh:
        raise LookupError("--refresh-share applies to fixed shares")
    fixed_album = scope and scope[0] == "album" and not live
    con = ThreadCon()
    share_error = None

    def prepare():
        nonlocal share_error
        vocab(con)
        if fixed_album and share.fixed is None:
            try:
                share.fixed = lan.fixed_selection(share.capture)
            except Exception as ex:
                reason = str(ex) if isinstance(ex, LookupError) else type(ex).__name__
                share_error = f"Couldn't prepare the fixed album selection ({reason})."
                if publish:
                    print(share_error, flush=True)

    warmup = startup.Warmup(lambda: embed.model(), prepare, on_ready, publish)
    fetcher = Fetcher(con)

    def local_search(q):
        return getattr(a, "local_only", False) or q.get("local_only") == "1"

    def api_search(q):
        f = search_filters(q)
        k = int(q.get("k", 48))
        if q.get("memories") == "1" and (muted := memory.muted(con)):
            f["only"] = {u for (u,) in con.execute("select uuid from photos")} - muted
        if "like" in q:
            return similar(con, q["like"], k, **f)
        if not q.get("q"):  # just filters, e.g. a person picked from the suggestions
            return best_of(con, k, **f)
        use_jev = q.get("check") and smartbox.jev_enabled(local_search(q))
        res = search(con, q["q"], max(k, CHECK_N) if use_jev else k, q.get("exclude"), **f)
        if q.get("check"):
            if use_jev:
                res, done = check(con, q["q"], res, local=local_search(q))
                return Checked(res[:k], checked=done)
            return Checked(res, checked=False)
        return res

    def api_refine(body):
        fields = body.get("search")
        k = body.get("k", 48)
        if (not isinstance(fields, dict) or any(not isinstance(v, str) for v in fields.values())
                or type(body.get("generation")) is not int
                or fields.get("like") or fields.get("memories") or type(k) is not int or not 1 <= k <= 480):
            raise ValueError("Choose examples from the results of a word search.")
        # Validate examples and rank against one read snapshot. A generation change starts a fresh search.
        con.execute("begin")
        try:
            generation = con.execute("select value from meta where key='index_generation'").fetchone()
            if body.get("generation") != (int(generation[0]) if generation else 0):
                raise ValueError("The library changed. Refresh the search to choose new examples.")
            return refine(con, fields.get("q", ""), k, fields.get("exclude"), more=body.get("more", ()),
                          less=body.get("less", ()), **search_filters(fields))
        finally:
            con.rollback()

    def api_eval_sheet(q):  # a blind sheet to judge (Play → Judge a test), with what the tiles need to lay out
        sh = evals.sheet(q.get("name", ""), int(q["n"]) if q.get("n") else None, q.get("who", ""))
        if not sh.get("done"):
            info = photo_info(con, sh["x"] + sh["y"])
            sh["x"], sh["y"] = ([info.get(u, dict(gone=True)) for u in sh[r]] for r in ("x", "y"))  # numbers stay put
        return sh

    def api_parse(q):
        local = local_search(q)
        info = dict(enabled=True, jev=smartbox.jev_enabled(local))
        if q.get("q"):
            filters, by = parse_query(con, q["q"], local=local)
            info.update(filters=filters, by=by)
        return info

    def api_open(q):  # reveal in Photos via AppleScript, or a folder's file in Finder (on this Mac's screen, so only for this Mac)
        import subprocess
        uuid = q.get("uuid", "")
        if not UUID_ISH.fullmatch(uuid) or not indexed(con, uuid):
            raise LookupError(uuid)
        if folders.in_use():
            if p := photos_db().get_photo(uuid):
                subprocess.run(["open", "-R", p.path])
            return {}
        with user_held("photos-app"):
            subprocess.run(["osascript", "-e", f'tell application "Photos" to spotlight media item id "{uuid}"'])
        return {}

    story_reads = {
        "/api/stories": lambda q, own: stories(con, include_private=own, recommendations=q.get("memories") == "1"),
        "/api/story": lambda q, own: story_for_editor(con, q.get("id", ""), include_private=own),
        "/api/story_photos": lambda q, own: story_candidates(con, q.get("id", ""), q.get("q"), q.get("like"), include_private=own),
    }

    def api_info(q):
        info = photo_info(con, [q["uuid"]])
        if not info:
            raise LookupError(q["uuid"])
        return info[q["uuid"]]

    api = {"/api/indexing": lambda q: watch.progress(con),
           "/api/today": lambda q: on_this_day(con, q.get("day")),
           "/api/sharp": lambda q: {u: fetcher.status(u) for u in q.get("uuids", "").split(",") if u},
           "/api/keep_day": lambda q: keepday.day_preview(con, q.get("uuid", ""), q.get("q", "")),
           "/api/evals": lambda q: evals.runs(), "/api/eval_sheet": api_eval_sheet,
           "/api/eval_results": lambda q: evals.results(q.get("name", ""), q.get("who", "")),
           "/api/around": lambda q: around(con, q.get("uuid", ""), q.get("window", "2h")),
           "/api/search": api_search, "/api/open": api_open, "/api/info": api_info, "/api/parse": api_parse,
           "/api/galaxy": lambda q: galaxy(con), "/api/overview": lambda q: overview(con),
           "/api/rediscover": lambda q: rediscover(con, min(60, int(q.get("n", 24)))),
           "/api/world": lambda q: world(con),
           "/api/people": lambda q: people(con, exclude=memory.muted(con) if q.get("memories") == "1" else ()),
           "/api/albums": lambda q: albums(con), "/api/album": lambda q: album_view(con, q.get("id", "")),
           "/api/dupes": lambda q: dupes(con, q.get("level", "same") if q.get("level") in DUP_LEVELS else "same",
                                         int(q.get("offset", 0)), min(60, int(q.get("limit", 24)))),
           "/api/person": lambda q: person(con, q.get("name", "")), "/api/days": lambda q: days(con, int(q.get("year", date.today().year))),
           "/api/near": lambda q: near(con, float(q["lat"]), float(q["lon"]), min(500.0, float(q.get("km", 2))), min(120, int(q.get("k", 60)))),
           "/api/timeline": lambda q: timeline(con, q.get("q", ""), int(q.get("per", 1)), q.get("person")),
           "/api/game": lambda q: game_round(con, q.get("mode", "year")),
           "/api/clutter": lambda q: clutter(con, q.get("kind"), int(q.get("offset", 0)), min(200, int(q.get("limit", 60)))),
           "/api/undated": lambda q: next_group(con, (q.get("skip") or "").split("|"), exclude=memory.muted(con)),
           "/api/frames": lambda q: frame_list(con, q.get("uuid", "")),
           "/api/recreate": lambda q: recreate_ideas(con, int(q.get("offset", 0)), min(60, int(q.get("limit", 24)))) if q.get("view") == "ideas" else recreations(con),
           "/api/why": lambda q: explain(con, q.get("q", ""), q.get("uuid", "")),
           "/api/picks": lambda q: picks(con, q.get("who"), exclude=memory.muted(con) if q.get("memories") == "1" else ()), "/api/loved": lambda q: loved_by(con, q.get("uuid", "")),
           "/api/thennow": lambda q: then_and_now(con, q.get("by") == "person"),
           "/api/visible": lambda q: sorted(indexed_ids(con, q.get("uuids", "").split(",")[:150])),
           "/api/math": lambda q: photo_math(con, q["base"], q.get("plus", ""), q.get("minus", ""),
                                             float(q.get("w", 1)), int(q.get("k", 24)))}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *x): pass

        def handle_one_request(self):
            token = startup.REQUEST.set(warmup)
            try:
                super().handle_one_request()
            except startup.Unavailable as ex:
                self.send(json.dumps(dict(error=str(ex), startup=warmup.status())).encode(), "application/json", 503)
            finally:
                startup.REQUEST.reset(token)

        def send(self, body, ctype, code=200):
            self.send_response(code); self.send_header("content-type", ctype)
            self.send_header("cache-control", "no-store")
            self.send_header("content-length", str(len(body))); self.end_headers(); self.wfile.write(body)

        def local(self):
            return self.client_address[0] in ("127.0.0.1", "::1", "::ffff:127.0.0.1")

        def guest_paused(self):
            return pause_lan and not self.local() and watch.library_status(con)[0]["state"] != "verified"

        def paused_response(self):
            return self.send(json.dumps(dict(error=GUEST_PAUSED)).encode(), "application/json", 503)

        def gate(self, page):
            """True when this request may go on. Every request must name this server (Host), which stops DNS
            rebinding: a website whose name resolves to 127.0.0.1 can't read photos through the visitor's browser.
            This Mac may use everything; other devices (--lan only) need a signed-in session."""
            if (self.headers.get("host") or "").lower() not in allowed:
                return self.send(b"forbidden", "text/plain", 403)
            if self.local() or (lan and lan.signed_in(self.headers.get("cookie"))):
                return True
            if page:
                return self.send(LOGIN.encode(), "text/html; charset=utf-8")
            return self.send(json.dumps(dict(error="sign in first")).encode(), "application/json", 401)

        def guest_get(self, path, q):
            if path == "/":
                return self.send((WEB / "family.html").read_bytes(), "text/html; charset=utf-8")
            try:
                if path == "/api/share":
                    offset = int(q.get("offset", "0"))
                    if offset < 0:
                        raise ValueError
                    results = share.browse(con, q.get("q", "").strip()[:300], offset)
                    return self.send(json.dumps(dict(results=results)).encode(), "application/json")
                if path == "/api/loved":
                    uuid = q.get("uuid", "")
                    share.require_member(con, uuid)
                    return self.send(json.dumps(dict(results=loved_by(con, uuid))).encode(), "application/json")
                parts = path.split("/")
                if len(parts) == 3 and parts[1] in ("thumb", "photo") and parts[2].endswith(".jpg"):
                    uuid = parts[2][:-4]
                    share.require_member(con, uuid)
                    data = (media_root(con) / "thumbs" / parts[2]).read_bytes() if parts[1] == "thumb" else photo_jpeg(con, uuid, px=1280)
                    return self.send(data, "image/jpeg")
            except (LookupError, OSError):
                return self.send(b'{"error":"no longer shared"}', "application/json", 404)
            except ValueError:
                return self.send(b'{"error":"invalid request"}', "application/json", 400)
            return self.send(b'{"error":"outside the shared collection"}', "application/json", 403)

        def guest_post(self, path, raw):
            if path != "/api/pick":
                return self.send(b'{"error":"outside the shared collection"}', "application/json", 403)
            try:
                body = json.loads(raw)
                if not isinstance(body, dict):
                    raise ValueError("expected a pick")
                uuid = str(body.get("uuid", ""))
                share.require_member(con, uuid)
                results = pick(con, uuid, body.get("who"), bool(body.get("on", True)))
            except LookupError:
                return self.send(b'{"error":"no longer shared"}', "application/json", 404)
            except ValueError as ex:
                return self.send(json.dumps(dict(error=str(ex))).encode(), "application/json", 400)
            return self.send(json.dumps(dict(results=results)).encode(), "application/json")

        def do_GET(self):
            u = urlparse(self.path); q = {k: v[0] for k, v in parse_qs(u.query).items() if v[0]}
            if u.path in ("/manifest.webmanifest", "/icon-192.png", "/icon-512.png", "/apple-touch-icon.png", "/favicon.ico"):
                if (self.headers.get("host") or "").lower() not in allowed:  # nothing private here, so no sign-in
                    return self.send(b"forbidden", "text/plain", 403)
                if u.path == "/manifest.webmanifest":
                    return self.send(MANIFEST.encode(), "application/manifest+json")
                return self.send(app_icon(512 if "512" in u.path else 180 if "apple" in u.path else 192), "image/png")
            if u.path == "/login":
                return self.send(LOGIN.encode(), "text/html; charset=utf-8") if (self.headers.get("host") or "").lower() in allowed \
                    else self.send(b"forbidden", "text/plain", 403)
            if not self.gate(page=not u.path.startswith(("/api/", "/thumb/", "/photo/", "/frame/", "/face/"))):
                return
            if share and not self.local() and u.path == "/api/share_status":
                paused = self.guest_paused()
                row = con.execute("select value from meta where key='index_generation'").fetchone()
                return self.send(json.dumps(dict(results=dict(paused=paused, generation=int(row[0]) if row else 0,
                                                              message=GUEST_PAUSED if paused else None))).encode(), "application/json")
            if u.path == "/api/indexing" and (not share or self.local()):
                status = api["/api/indexing"](q)
                if self.local():
                    status["lan_policy"] = "pause" if lan and pause_lan else "serve" if lan else None
                else:
                    status["error"] = None
                    status["guest_paused"] = bool(pause_lan and status["source"]["state"] != "verified")
                return self.send(json.dumps(dict(results=status, total=status["photos"], ms=0)).encode(), "application/json")
            if u.path not in ("/", "/api/startup") and u.path not in STATIC and self.guest_paused():
                return self.paused_response()
            if share and not self.local():
                return self.guest_get(u.path, q)
            if u.path == "/api/memory_status":
                return self.send(json.dumps(dict(results=memory.status(self.local()))).encode(), "application/json")
            if u.path == "/api/surprise":
                recent = q["recent"].split(",", SURPRISE_HISTORY)[:SURPRISE_HISTORY] if "recent" in q else []
                con.execute("begin")  # rank and check the candidates against one index snapshot
                try:
                    results = None if memory.status(self.local()).get("quiet") else surprise(con, recent)
                finally:
                    con.rollback()
                return self.send(json.dumps(dict(results=results)).encode(), "application/json")
            if u.path == "/api/memory":
                if not self.local():
                    return self.send(json.dumps(dict(error="Memory preferences are available on the Mac.")).encode(), "application/json", 403)
                return self.send(json.dumps(dict(results=memory.rule_list(con))).encode(), "application/json")
            if u.path == "/api/keep_day" and not self.local():
                return self.send(json.dumps(dict(error="Keep this day is available on the Mac.")).encode(), "application/json", 403)
            if u.path == "/api/open" and (demo or not self.local()):
                return self.send(json.dumps(dict(error="Open in Photos only works on the Mac")).encode(), "application/json", 403)
            if u.path == "/api/album_share_preview":
                if not self.local():
                    return self.send(b'{"error":"Guest preview only works on the Mac"}', "application/json", 403)
                try:
                    result = album_share_preview(con, q.get("id", ""), q.get("view", "candidate"), int(q.get("offset", "0")))
                except ValueError:
                    return self.send(b'{"error":"invalid share preview"}', "application/json", 400)
                except LookupError as ex:
                    return self.send(json.dumps(dict(error=str(ex))).encode(), "application/json", 404)
                return self.send(json.dumps(dict(results=result)).encode(), "application/json")
            if u.path == "/":
                # re-read, so edits show on reload; tell the page whether it's on this Mac, and (only then) how phones get in
                generation = con.execute("select value from meta where key='index_generation'").fetchone()
                server = dict(local=self.local(), lan=lan and self.local() and dict(url=lan.url, code=lan.st["passcode"]),
                              demo=bool(demo), folder=folders.in_use(), startup=warmup.status(),
                              generation=int(generation[0]) if generation else 0)
                if server["lan"] and pause_lan:
                    server["lan"]["pause_when_stale"] = True
                if share:
                    server["lan"]["share"] = dict(kind=share.kind, id=share.id)
                    if share.kind == "album":
                        server["lan"]["share"]["mode"] = "fixed" if fixed_album else "live"
                        if share_error:
                            server["lan"]["share"]["error"] = share_error
                page = (WEB / "index.html").read_text().replace("/*SERVER*/{}", json.dumps(server).replace("</", "<\\/"), 1)
                return self.send(page.encode(), "text/html; charset=utf-8")
            if u.path == "/api/startup":
                return self.send(json.dumps(dict(results=warmup.status())).encode(), "application/json")
            if u.path in STATIC:
                return self.send((WEB / u.path.lstrip("/")).read_bytes(), STATIC[u.path])
            name = Path(u.path).name
            try:
                if u.path.startswith("/thumb/"):
                    f = media_root(con) / "thumbs" / name
                    uuid = name.removesuffix(".jpg")
                    if name != f"{uuid}.jpg" or not indexed(con, uuid):
                        raise LookupError(uuid)
                    return self.send(f.read_bytes(), "image/jpeg")
                if u.path.startswith("/frame/"):  # /frame/UUID/SECONDS.jpg: a video's moment
                    parts = u.path.split("/")
                    if len(parts) != 4 or not VIDEO_FRAME.fullmatch(parts[2] + "/" + parts[3]) or not indexed(con, parts[2]):
                        raise LookupError(name)
                    return self.send((media_root(con) / "frames" / parts[2] / parts[3]).read_bytes(), "image/jpeg")
                if u.path.startswith("/photo/"):
                    return self.send(photo_jpeg(con, name.removesuffix(".jpg")), "image/jpeg")
                if u.path.startswith("/face/"):  # /face/UUID.jpg?who=Name: around their face, else the thumbnail
                    uuid, f = name.removesuffix(".jpg"), media_root(con) / "thumbs" / name
                    if not UUID_ISH.fullmatch(uuid) or name != f"{uuid}.jpg" or not indexed(con, uuid):
                        raise LookupError(uuid)
                    return self.send(face(con, uuid, q.get("who", "")) or f.read_bytes(), "image/jpeg")
                if u.path.startswith("/book/") and STORY_ID.fullmatch(name.removesuffix(".pdf")):  # 📖 (book.py)
                    from .book import SIZES, book, book_name
                    r = load_review(con, name.removesuffix(".pdf"), make=True, include_private=self.local())
                    photos_app.fetch_in_subprocess(con, story_uuids(r))  # print wants full size: ~1 s a missing one
                    pdf, _ = book(con, r, q.get("size") if q.get("size") in SIZES else "a4", "bleed" in q)
                    self.send_response(200); self.send_header("content-type", "application/pdf")
                    self.send_header("cache-control", "no-store")
                    self.send_header("content-disposition", f'attachment; filename="{book_name(r)}"')
                    self.send_header("content-length", str(len(pdf))); self.end_headers()
                    return self.wfile.write(pdf)
                if u.path.startswith("/calendar/") and re.fullmatch(r"\d{4}\.pdf", name):  # 📅 on a year (book.py)
                    from .book import SIZES, month_picks, wall_calendar
                    year = int(name[:4])
                    months = month_picks(con, int(q["from"]) if q.get("from", "").isdigit() else year - 1)
                    photos_app.fetch_in_subprocess(con, [m["uuid"] for m in months])
                    pdf, _ = wall_calendar(con, year, months, size=q.get("size") if q.get("size") in SIZES else "a4")
                    self.send_response(200); self.send_header("content-type", "application/pdf")
                    self.send_header("cache-control", "no-store")
                    self.send_header("content-disposition", f'attachment; filename="calendar-{year}.pdf"')
                    self.send_header("content-length", str(len(pdf))); self.end_headers()
                    return self.wfile.write(pdf)
                if u.path.startswith("/review/") and STORY_ID.fullmatch(name):
                    r = load_review(con, name, make=True, include_private=self.local())
                    if "download" in q:  # the file goes to family: wait for full-size copies (~1 s per missing one)
                        photos_app.fetch_in_subprocess(con, story_uuids(r))
                    else:  # the player shows ~5 s per photo, so queued copies arrive ahead of their slides
                        fetcher.add(story_uuids(r))
                    page = render_review(con, r, embed="download" in q).encode()
                    if "download" in q:  # one self-contained file to send to family
                        self.send_response(200); self.send_header("content-type", "text/html; charset=utf-8")
                        self.send_header("cache-control", "no-store")
                        self.send_header("content-disposition", f'attachment; filename="{export_name(r)}"')
                        self.send_header("content-length", str(len(page))); self.end_headers()
                        return self.wfile.write(page)
                    return self.send(page, "text/html; charset=utf-8")
                if u.path in api or u.path in story_reads:
                    t = time.time()
                    res = story_reads[u.path](q, self.local()) if u.path in story_reads else api[u.path](q)
                    total = con.execute("select count(*) from photos").fetchone()[0]
                    extra = dict(checked=res.checked) if isinstance(res, Checked) else {}
                    if u.path == "/api/search" and not q.get("like") and can_refine(q.get("q", ""), q.get("kind")):
                        extra["refine_max"] = MAX_EXAMPLES
                    return self.send(json.dumps(dict(results=res, ms=int((time.time()-t)*1000), total=total, **extra)).encode(),
                                     "application/json")
            except LookupError as ex:
                return self.send(json.dumps(dict(error=str(ex))).encode(), "application/json", 404)
            except FileNotFoundError:
                return self.send(b"not found", "text/plain", 404)
            self.send(b"not found", "text/plain", 404)

        def do_POST(self):
            # Read the body before any answer, refusals too: closing a connection with a body still unread resets it,
            # and the browser then sees a network error instead of the reason.
            try:
                n = int(self.headers.get("content-length") or 0)
            except ValueError:
                n = -1
            if not 0 <= n <= 1 << 20:
                self.close_connection = True
                return self.send(b"too large", "text/plain", 413)
            raw = self.rfile.read(n)
            # Only this page may POST. Other sites can't send JSON here without a CORS preflight, which we never
            # answer; checking Host too stops DNS rebinding (a site whose name resolves to 127.0.0.1).
            origin = self.headers.get("origin")
            if ((self.headers.get("host") or "").lower() not in allowed or (origin and urlparse(origin).netloc.lower() not in allowed)
                    or self.headers.get("content-type", "").split(";")[0].strip() != "application/json"):
                return self.send(b"forbidden", "text/plain", 403)
            path = urlparse(self.path).path
            if path == "/login" and lan:
                try:
                    body = json.loads(raw[:4096])
                    if share:
                        share.require_current()
                    token = lan.sign_in(self.client_address[0], body.get("code", ""))
                except (PermissionError, ValueError, AttributeError, LookupError) as ex:
                    return self.send(json.dumps(dict(error=str(ex) or "that's not it")).encode(), "application/json", 403)
                self.send_response(200); self.send_header("content-type", "application/json")
                self.send_header("set-cookie", f"ps_session={token}; Max-Age=31536000; Path=/; HttpOnly; SameSite=Strict")
                self.send_header("cache-control", "no-store")
                self.send_header("content-length", "2"); self.end_headers(); return self.wfile.write(b"{}")
            if not self.gate(page=False):
                return
            if self.guest_paused():
                return self.paused_response()
            if share and not self.local():
                return self.guest_post(path, raw)
            if path == "/api/refine":
                try:
                    body = json.loads(raw)
                    if not isinstance(body, dict):
                        raise ValueError("Expected a search with photo examples.")
                    t = time.time()
                    res = api_refine(body)
                except ValueError as ex:
                    return self.send(json.dumps(dict(error=str(ex))).encode(), "application/json", 400)
                return self.send(json.dumps(dict(results=res, ms=int((time.time()-t)*1000))).encode(), "application/json")
            if path == "/api/startup":
                if not self.local():
                    return self.send(json.dumps(dict(error="Search can only be restarted on the Mac.")).encode(),
                                     "application/json", 403)
                return self.send(json.dumps(dict(results=warmup.start(retry=True))).encode(), "application/json")
            if path == "/api/memory" and not self.local():
                return self.send(json.dumps(dict(error="Memory preferences are available on the Mac.")).encode(), "application/json", 403)
            if path == "/api/keep_day" and not self.local():
                return self.send(json.dumps(dict(error="Keep this day is available on the Mac.")).encode(), "application/json", 403)
            writes = {"/api/memory": lambda b: memory.change(con, b),
                      "/api/keep_day": lambda b: keepday.save_day(con, b),
                      "/api/album": lambda b: save_album(con, b), "/api/album_preview": lambda b: album_preview(con, b),
                      "/api/album_delete": lambda b: delete_album(str(b.get("id", "")), b.get("collection_id")),
                      "/api/album_photos": lambda b: album_to_photos(con, str(b.get("id", "")), b.get("collection_id")),
                      "/api/dupes": lambda b: dupes_choose(con, b),
                      "/api/dupes_send": lambda b: dupes_send(con, b.get("level") if b.get("level") in DUP_LEVELS else "same"),
                      "/api/recreate": lambda b: recreate_post(con, b),
                      # family picks: from phones too, that's the point
                      "/api/pick": lambda b: pick(con, str(b.get("uuid", "")), b.get("who"), bool(b.get("on", True))),
                      # a second judge for an experiment, on any device
                      "/api/eval_score": lambda b: dict(left=evals.record(str(b.get("name", "")), int(b.get("n", 0)), b.get("who"),
                                                                          b.get("x") or [], b.get("y") or [], b.get("first", "same"))),
                      "/api/portrait": lambda b: choose_portrait(con, str(b.get("name", "")), b.get("uuid") or None),
                      "/api/clutter": lambda b: clutter_choose(con, b), "/api/clutter_send": lambda b: clutter_send(con, str(b.get("kind", ""))),
                      # dates go in this index, not Photos; still only from this Mac, so a guest's guess doesn't stick
                      "/api/undated": lambda b: set_date(con, [str(u) for u in b["uuids"]][:2000], b["year"], b.get("month")),
                      "/api/undated_undo": lambda b: undo_dates(con, [str(u) for u in b["uuids"]][:2000])}
            if path in writes:
                if path in ("/api/album_photos", "/api/dupes_send", "/api/clutter_send") and not self.local():
                    return self.send(json.dumps(dict(error="copying into Photos only works on the Mac")).encode(), "application/json", 403)
                if path == "/api/portrait" and not self.local():
                    return self.send(json.dumps(dict(error="portraits can only be changed on the Mac")).encode(), "application/json", 403)
                if path in ("/api/undated", "/api/undated_undo") and not self.local():
                    return self.send(json.dumps(dict(error="dates can only be set on the Mac")).encode(), "application/json", 403)
                try:
                    body = json.loads(raw)
                    res = writes[path](body if isinstance(body, dict) else {})
                except (ValueError, LookupError, AttributeError, TypeError) as ex:
                    return self.send(json.dumps(dict(error=str(ex))).encode(), "application/json", 400)
                return self.send(json.dumps(dict(results=res)).encode(), "application/json")
            if path not in ("/api/story", "/api/sharp"):
                return self.send(b"not found", "text/plain", 404)
            try:
                body = json.loads(raw)
                if path == "/api/sharp":  # fetch full-size copies of these photos from iCloud, in the background
                    uuids = [str(u)[:64] for u in body.get("uuids", [])][:200]
                    fetcher.add(uuids)
                    return self.send(json.dumps(dict(results={u: fetcher.status(u) for u in uuids})).encode(), "application/json")
                res, uuids = edit_review(con, body, include_private=self.local())
                fetcher.add(uuids)
            except RevisionConflict as ex:
                return self.send(json.dumps(dict(error=str(ex))).encode(), "application/json", 409)
            except (ValueError, LookupError, AttributeError, TypeError) as ex:
                return self.send(json.dumps(dict(error=str(ex))).encode(), "application/json", 400)
            self.send(json.dumps(dict(results=res)).encode(), "application/json")

    class Server(ThreadingHTTPServer):
        # A page asks for its scripts and dozens of thumbnails at once. With the default queue of 5 waiting
        # connections, the rest were reset: a photo or a whole script would go missing.
        request_queue_size = 128
        daemon_threads = True

        def serve_forever(self, poll_interval=0.5):
            warmup.start()
            super().serve_forever(poll_interval)

        def server_close(self):
            super().server_close()
            if share:
                share.close()

    share = FamilyShare(*scope, fixed_album=fixed_album) if scope else None
    httpd = None
    try:
        if share:
            title = share.validate()  # validate the collection before listening for guests
            # A grant follows this creation of the collection, even if its public ID is reused later.
            scope = share.kind, share.id, share.identity
            if share.kind == "album":
                scope += ("fixed" if fixed_album else "live",)
        httpd = Server(("0.0.0.0" if a.lan else "127.0.0.1", a.port), H)
        port = httpd.server_port  # the OS picks the port when the requested port is zero
        lan = LanAccess(port, a.new_passcode, scope=scope, fixed=fixed_album, refresh=refresh) if a.lan else None
        if fixed_album:
            share.fixed = lan.st["members"]
        allowed = {f"localhost:{port}", f"127.0.0.1:{port}"} | (lan.hosts if lan else set())
    except BaseException:
        if httpd:
            httpd.server_close()
        elif share:
            share.close()
        raise
    print(f"http://localhost:{port}" + (f"  (presenter mode: {demo})" if demo else ""), flush=True)
    if lan:
        print(f"Phones and tablets on this Wi-Fi: {lan.url}  passcode: {lan.st['passcode']}\n"
              f"Sharing {'only ' + repr(title) if share else 'the full library'}. Scan the QR code under 📱 on the Mac's page.",
              flush=True)
    return httpd
