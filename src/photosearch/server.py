"""`photosearch serve`: the web page and its API."""
import base64, hmac, json, re, secrets, sys, time
from datetime import date
from pathlib import Path
from threading import BoundedSemaphore

import numpy as np

from . import embed, evals, folders, keepday, memory, photos_app, smartbox, startup, watch
from .config import DATA, LIBRARY, ROOT, WEB
from .store import ThreadCon, index_library, indexed, indexed_ids, media_root, photo_info, photos_db
from .images import cached_jpeg, photo_jpeg
from .search import MAX_EXAMPLES, best_of, can_refine, refine, search, search_filters, similar
from .checks import CHECK_N, check
from .smartbox import parse_query
from .places import near, world
from .people import people, person, choose as choose_portrait, face
from .explore import SURPRISE_HISTORY, around, days, galaxy, game_round, on_this_day, overview, photo_math, rediscover, surprise, timeline
from .stories import STORY_ID, RevisionConflict, edit_review, export_name, load_review, playback_revision, render_review, saved_review, stories, story_candidates, story_for_editor, story_uuids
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
from .lan import LOGIN, SESSION_AGE, LanAccess, pairing_qr
from .family import UUID, FamilyShare, album_share_preview
from .shared import managed_path, user_held

GUEST_PAUSED = "Sharing is paused while Photosearch checks the library on the Mac. Try again after it has been indexed."
PUBLIC = {"/login", "/manifest.webmanifest", "/icon-192.png", "/icon-512.png", "/apple-touch-icon.png", "/favicon.ico"}
GUEST_READS = {
    "/", "/api/indexing", "/api/startup", "/api/memory_status", "/api/surprise", "/api/stories", "/api/today",
    "/api/around", "/api/search", "/api/info", "/api/parse", "/api/galaxy", "/api/overview", "/api/rediscover",
    "/api/world", "/api/people", "/api/albums", "/api/album", "/api/person", "/api/days", "/api/near",
    "/api/timeline", "/api/game", "/api/frames", "/api/why", "/api/picks", "/api/loved", "/api/thennow",
    "/api/visible", "/api/math",
}
GUEST_WRITES = {"/api/pick", "/api/refine"}
OWNER_ACTIONS = {"/api/open", "/api/review_sharp", "/api/lan_pairing"}


def index_generation(con):
    row = con.execute("select value from meta where key='index_generation'").fetchone()
    return int(row[0]) if row else 0


def story_view(rid, review, generation):
    return f"story:{rid}:{playback_revision(rid, review)}:{generation}"


def export_request(path, q):
    return path.startswith(("/book/", "/calendar/")) or (path.startswith("/review/") and "download" in q)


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
STATIC.update({
    "/vendor/leaflet.min.css": "text/css; charset=utf-8",
    "/vendor/leaflet.min.js": "text/javascript; charset=utf-8",
})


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
    from urllib.parse import urlsplit, parse_qs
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

    def api_open(body):  # reveal in Photos via AppleScript, or a folder's file in Finder
        import subprocess
        uuid = body.get("uuid", "")
        if not UUID.fullmatch(uuid) or not indexed(con, uuid):
            raise LookupError(uuid)
        if folders.in_use():
            if p := photos_db().get_photo(uuid):
                subprocess.run(["open", "-R", p.path])
            return {}
        with user_held("photos-app"):
            subprocess.run(["osascript", "-e", f'tell application "Photos" to spotlight media item id "{uuid}"'])
        return {}

    viewer_reads = {
        "/api/albums": lambda q, own: albums(con, include_sync=own),
        "/api/album": lambda q, own: album_view(con, q.get("id", ""), include_editor=own),
        "/api/stories": lambda q, own: stories(con, include_private=own, recommendations=q.get("memories") == "1"),
        "/api/story": lambda q, own: story_for_editor(con, q.get("id", ""), include_private=own),
        "/api/story_photos": lambda q, own: story_candidates(con, q.get("id", ""), q.get("q"), q.get("like"), include_private=own),
    }

    def api_info(q):
        info = photo_info(con, [q["uuid"]])
        if not info:
            raise LookupError(q["uuid"])
        return info[q["uuid"]]

    api = {"/api/today": lambda q: on_this_day(con, q.get("day")),
           "/api/sharp": lambda q: {u: fetcher.status(u) for u in q.get("uuids", "").split(",") if u},
           "/api/keep_day": lambda q: keepday.day_preview(con, q.get("uuid", ""), q.get("q", "")),
           "/api/evals": lambda q: evals.runs(), "/api/eval_sheet": api_eval_sheet,
           "/api/eval_results": lambda q: evals.results(q.get("name", ""), q.get("who", "")),
           "/api/around": lambda q: around(con, q.get("uuid", ""), q.get("window", "2h")),
           "/api/search": api_search, "/api/info": api_info, "/api/parse": api_parse,
           "/api/galaxy": lambda q: galaxy(con), "/api/overview": lambda q: overview(con),
           "/api/rediscover": lambda q: rediscover(con, min(60, int(q.get("n", 24)))),
           "/api/world": lambda q: world(con),
           "/api/people": lambda q: people(con, exclude=memory.muted(con) if q.get("memories") == "1" else ()),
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
        timeout = 15

        def log_message(self, *x): pass

        def handle_one_request(self):
            token = startup.REQUEST.set(warmup)
            try:
                super().handle_one_request()
            except startup.Unavailable as ex:
                status = self.startup_status()
                message = status["error"] if not self.local() and status["error"] else str(ex)
                self.send(json.dumps(dict(error=message, startup=status)).encode(), "application/json", 503)
            finally:
                startup.REQUEST.reset(token)

        def end_headers(self):
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("cache-control", "no-store")
            super().end_headers()

        def send(self, body, ctype, code=200, *, headers=()):
            self.send_response(code)
            self.send_header("content-type", ctype)
            if ctype.startswith("text/html"):
                nonce = secrets.token_urlsafe(24)
                body = body.replace(b'<script nonce="__PHOTOSEARCH_NONCE__">', f'<script nonce="{nonce}">'.encode())
                self.send_header("Content-Security-Policy",
                                 f"default-src 'none'; script-src 'self' 'nonce-{nonce}'; style-src 'self' 'unsafe-inline'; "
                                 "img-src 'self' data: blob: https://tile.openstreetmap.org; connect-src 'self'; "
                                 "manifest-src 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'; form-action 'self'")
            for key, value in headers:
                self.send_header(key, value)
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def error(self, code, message):
            return self.send(json.dumps(dict(error=message)).encode(), "application/json", code)

        def request_host(self):
            values = self.headers.get_all("Host") or []
            return values[0].lower() if len(values) == 1 and values[0].lower() in allowed else None

        def browser_allowed(self, host, *, require_origin=False):
            origins = self.headers.get_all("Origin") or []
            site = self.headers.get_all("Sec-Fetch-Site") or []
            origin_ok = (len(origins) == 1 and origins[0] == f"http://{host}") if origins else not require_origin
            return origin_ok and (
                not site or site in (["same-origin"], ["none"]))

        def request_target(self):
            raw = self.requestline.split()[1]
            if not raw.startswith("/") or raw.startswith("//") or any(ord(c) < 32 for c in raw):
                raise ValueError("expected a path")
            target = urlsplit(raw)
            if target.fragment or "#" in raw:
                raise ValueError("expected a path")
            q = {k: v[0] for k, v in parse_qs(target.query, keep_blank_values=True, max_num_fields=64).items()
                 if v[0] or k == "download"}
            return target.path, q

        def local(self):
            return (self.client_address[0] in ("127.0.0.1", "::1", "::ffff:127.0.0.1")
                    and self.request_host() in owner_hosts)

        def startup_status(self):
            status = warmup.status()
            if not self.local() and status["error"]:
                status["error"] = "Search is unavailable. Ask the owner to check Photosearch."
            return status

        def guest_paused(self):
            return pause_lan and not self.local() and watch.library_status(con)[0]["state"] != "verified"

        def paused_response(self):
            return self.send(json.dumps(dict(error=GUEST_PAUSED)).encode(), "application/json", 503)

        def guest_view_proof(self, view="library"):
            cookies = "; ".join(self.headers.get_all("Cookie") or [])
            return lan.view_proof(cookies, view)

        def guest_access(self, own, rid):
            if own or share:
                return self.error(403, "this view is unavailable")
            if rid:
                try:
                    review = saved_review(rid)
                    if (review and review.get("private")) or (review is None and rid.startswith("story-")):
                        raise LookupError(rid)
                    view = story_view(rid, review, index_generation(con))
                except (LookupError, OSError, ValueError, TypeError):
                    return self.error(404, "this story is unavailable")
            else:
                view = "library"
            proof = self.headers.get("X-Photosearch-View", "")
            if not re.fullmatch(r"[0-9a-f]{64}", proof) or not hmac.compare_digest(proof, self.guest_view_proof(view)):
                return self.error(403, "this view is unavailable")
            result = "paused" if self.guest_paused() else True
            return self.send(json.dumps(dict(results=result)).encode(), "application/json")

        def gate(self, page):
            """True when this request may go on. Every request must name this server (Host), which stops DNS
            rebinding: a website whose name resolves to 127.0.0.1 can't read photos through the visitor's browser.
            This Mac may use everything; other devices (--lan only) need a signed-in session."""
            cookies = "; ".join(self.headers.get_all("Cookie") or [])
            if self.local() or (lan and lan.signed_in(cookies)):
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
                    data = (cached_jpeg(managed_path(media_root(con), "thumbs", parts[2]))
                            if parts[1] == "thumb" else photo_jpeg(con, uuid, px=1280, verified_only=True))
                    share.require_member(con, uuid)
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
            except (ValueError, TypeError, RecursionError) as ex:
                return self.send(json.dumps(dict(error=str(ex))).encode(), "application/json", 400)
            return self.send(json.dumps(dict(results=results)).encode(), "application/json")

        def owner_action(self, path, q, body):
            if path == "/api/open":
                if demo:
                    return self.error(403, "Open in Photos only works on the Mac")
                res = api_open(body)
                return self.send(json.dumps(dict(results=res)).encode(), "application/json")
            if path == "/api/review_sharp":
                r = load_review(con, body.get("id", ""), make=True)
                fetcher.add(story_uuids(r))
                return self.send(b'{"results":{}}', "application/json")
            if path == "/api/lan_pairing":
                if not lan or not lan.active_state():
                    return self.error(404, "sharing is unavailable")
                try:
                    qr = base64.b64encode(pairing_qr(lan.pairing_link())).decode("ascii")
                except (ImportError, AttributeError, OSError, RuntimeError, TypeError, ValueError):
                    qr = None
                return self.send(json.dumps(dict(results=dict(url=lan.url, code=lan.st["passcode"], qr=qr))).encode(),
                                 "application/json")
            if path.startswith("/review/") and STORY_ID.fullmatch(path.removeprefix("/review/")):
                r = load_review(con, path.removeprefix("/review/"), make=True)
                photos_app.fetch_in_subprocess(con, story_uuids(r))
                return self.send(render_review(con, r, embed=True).encode(), "text/html; charset=utf-8",
                                 headers=(("Content-Disposition", f'attachment; filename="{export_name(r)}"'),))
            from .book import SIZES, book, book_name, month_picks, wall_calendar
            size = q.get("size") if q.get("size") in SIZES else "a4"
            if path.startswith("/book/") and path.endswith(".pdf") and STORY_ID.fullmatch(path[6:-4]):
                r = load_review(con, path[6:-4], make=True)
                photos_app.fetch_in_subprocess(con, story_uuids(r))
                pdf, _ = book(con, r, size, "bleed" in q)
                name = book_name(r)
            elif re.fullmatch(r"/calendar/[0-9]{4}\.pdf", path):
                year = int(path[10:-4])
                months = month_picks(con, int(q["from"]) if q.get("from", "").isdigit() else year - 1)
                photos_app.fetch_in_subprocess(con, [m["uuid"] for m in months])
                pdf, _ = wall_calendar(con, year, months, size=size)
                name = f"calendar-{year}.pdf"
            else:
                raise LookupError("unknown export")
            return self.send(pdf, "application/pdf", headers=(("Content-Disposition", f'attachment; filename="{name}"'),))

        def do_GET(self):
            host = self.request_host()
            if not host:
                return self.error(403, "forbidden")
            try:
                path, q = self.request_target()
            except ValueError:
                return self.error(400, "invalid request")
            if path in PUBLIC:
                if path == "/login":
                    return self.send(LOGIN.encode(), "text/html; charset=utf-8")
                if path == "/manifest.webmanifest":
                    return self.send(MANIFEST.encode(), "application/manifest+json")
                return self.send(app_icon(512 if "512" in path else 180 if "apple" in path else 192), "image/png")
            if not self.browser_allowed(host):
                return self.error(403, "forbidden")
            if not self.gate(page=path == "/"):
                return
            own = self.local()
            if path == "/api/guest_access":
                return self.guest_access(own, q.get("story"))
            if share and not own and path == "/api/share_status":
                paused = self.guest_paused()
                try:
                    revision = None if paused else share.browser_revision()
                except LookupError:
                    return self.error(404, "no longer shared")
                return self.send(json.dumps(dict(results=dict(paused=paused, generation=index_generation(con),
                                                              revision=revision, message=GUEST_PAUSED if paused else None))).encode(),
                                 "application/json")
            if path == "/api/indexing" and (not share or own):
                status = watch.progress(con)
                if own:
                    status["lan_policy"] = "pause" if lan and pause_lan else "serve" if lan else None
                else:
                    status["error"] = None
                    status["hint"] = None
                    status["video"].pop("error", None)
                    status["guest_paused"] = bool(pause_lan and status["source"]["state"] != "verified")
                return self.send(json.dumps(dict(results=status, total=status["photos"], ms=0)).encode(), "application/json")
            if path not in ("/", "/api/startup") and path not in STATIC and self.guest_paused():
                return self.paused_response()
            if share and not own:
                return self.guest_get(path, q)
            if not own:
                section = path.split("/")[1]
                if (path not in GUEST_READS and path not in STATIC
                        and section not in ("thumb", "photo", "face", "frame", "review")) or (
                            section == "review" and "download" in q):
                    return self.error(403, "available on the Mac only")
                if path in ("/api/search", "/api/parse"):
                    q["local_only"] = "1"
            if path in OWNER_ACTIONS or export_request(path, q):
                return self.send(b'{"error":"use POST"}', "application/json", 405, headers=(("Allow", "POST"),))
            if path == "/api/memory_status":
                return self.send(json.dumps(dict(results=memory.status(own))).encode(), "application/json")
            if path == "/api/surprise":
                recent = q["recent"].split(",", SURPRISE_HISTORY)[:SURPRISE_HISTORY] if "recent" in q else []
                con.execute("begin")  # rank and check the candidates against one index snapshot
                try:
                    results = None if memory.status(own).get("quiet") else surprise(con, recent)
                finally:
                    con.rollback()
                return self.send(json.dumps(dict(results=results)).encode(), "application/json")
            if path == "/api/memory":
                return self.send(json.dumps(dict(results=memory.rule_list(con))).encode(), "application/json")
            if path == "/api/album_share_preview":
                try:
                    result = album_share_preview(con, q.get("id", ""), q.get("view", "candidate"), int(q.get("offset", "0")))
                except ValueError:
                    return self.send(b'{"error":"invalid share preview"}', "application/json", 400)
                except LookupError as ex:
                    return self.send(json.dumps(dict(error=str(ex))).encode(), "application/json", 404)
                return self.send(json.dumps(dict(results=result)).encode(), "application/json")
            if path == "/":
                # re-read, so edits show on reload; tell the page whether it's on this Mac, and (only then) how phones get in
                server = dict(local=own, lan=lan and own and dict(url=lan.url),
                              demo=bool(demo), folder=folders.in_use(), startup=self.startup_status(),
                              generation=index_generation(con))
                if not own:
                    server["guest_view"] = self.guest_view_proof()
                if server["lan"] and pause_lan:
                    server["lan"]["pause_when_stale"] = True
                if share:
                    server["lan"]["share"] = dict(kind=share.kind, id=share.id)
                    if share.kind == "album":
                        server["lan"]["share"]["mode"] = "fixed" if fixed_album else "live"
                        if share_error:
                            server["lan"]["share"]["error"] = share_error
                page = (WEB / "index.html").read_text().replace("/*SERVER*/{}", json.dumps(server).replace("</", "<\\/"), 1)
                if not own:
                    page = page.replace('id="app-content"', 'id="app-content" hidden', 1)
                return self.send(page.encode(), "text/html; charset=utf-8")
            if path == "/api/startup":
                return self.send(json.dumps(dict(results=self.startup_status())).encode(), "application/json")
            if path in STATIC:
                return self.send((WEB / path.lstrip("/")).read_bytes(), STATIC[path])
            name = Path(path).name
            try:
                if path.startswith("/thumb/"):
                    uuid = name.removesuffix(".jpg")
                    if path != f"/thumb/{uuid}.jpg" or not UUID.fullmatch(uuid) or not indexed(con, uuid):
                        raise LookupError(uuid)
                    return self.send(cached_jpeg(managed_path(media_root(con), "thumbs", name)), "image/jpeg")
                if path.startswith("/frame/"):  # /frame/UUID/SECONDS.jpg: a video's moment
                    parts = path.split("/")
                    if (len(parts) != 4 or not UUID.fullmatch(parts[2]) or not re.fullmatch(r"[0-9]{1,6}\.jpg", parts[3])
                            or not indexed(con, parts[2])):
                        raise LookupError(name)
                    frame = managed_path(media_root(con), "frames", parts[2], parts[3])
                    return self.send(cached_jpeg(frame), "image/jpeg")
                if path.startswith("/photo/"):
                    uuid = name.removesuffix(".jpg")
                    if path != f"/photo/{uuid}.jpg" or not UUID.fullmatch(uuid):
                        raise LookupError(uuid)
                    return self.send(photo_jpeg(con, uuid, verified_only=not own), "image/jpeg")
                if path.startswith("/face/"):  # /face/UUID.jpg?who=Name: around their face, else the thumbnail
                    uuid = name.removesuffix(".jpg")
                    if path != f"/face/{uuid}.jpg" or not UUID.fullmatch(uuid) or not indexed(con, uuid):
                        raise LookupError(uuid)
                    f = managed_path(media_root(con), "thumbs", name)
                    return self.send(face(con, uuid, q.get("who", "")) or cached_jpeg(f), "image/jpeg")
                if path == f"/review/{name}" and STORY_ID.fullmatch(name):
                    generation = None if own else index_generation(con)
                    r = load_review(con, name, make=True, include_private=own)
                    sharpen = own and self.headers.get_all("Sec-Fetch-Site") == ["same-origin"]
                    proof = None if own else self.guest_view_proof(story_view(name, r, generation))
                    return self.send(render_review(con, r, sharpen=sharpen, guest_view=proof).encode(), "text/html; charset=utf-8")
                if path in api or path in viewer_reads:
                    t = time.time()
                    res = viewer_reads[path](q, own) if path in viewer_reads else api[path](q)
                    total = con.execute("select count(*) from photos").fetchone()[0]
                    extra = dict(checked=res.checked) if isinstance(res, Checked) else {}
                    if path == "/api/search" and not q.get("like") and can_refine(q.get("q", ""), q.get("kind")):
                        extra["refine_max"] = MAX_EXAMPLES
                    return self.send(json.dumps(dict(results=res, ms=int((time.time()-t)*1000), total=total, **extra)).encode(),
                                     "application/json")
            except KeyError:
                return self.error(400, "missing request field")
            except LookupError as ex:
                return self.error(404, str(ex) if own else "not found")
            except OSError:
                return self.error(404, "not found")
            except (ValueError, OverflowError):
                return self.error(400, "invalid request")
            self.send(b"not found", "text/plain", 404)

        def do_POST(self):
            host = self.request_host()
            types = self.headers.get_all("Content-Type") or []
            try:
                path, q = self.request_target()
            except ValueError:
                return self.error(400, "invalid request")
            lengths = self.headers.get_all("Content-Length") or []
            if self.headers.get_all("Transfer-Encoding") or len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,10}", lengths[0]):
                return self.error(400, "invalid request length")
            n = int(lengths[0])
            if n > (4096 if path == "/login" else 1 << 20):
                return self.error(413, "request too large")
            raw = self.rfile.read(n)
            if len(raw) != n:
                return self.error(400, "incomplete request")
            if (not host or not self.browser_allowed(host, require_origin=True) or len(types) != 1
                    or types[0].split(";")[0].strip().lower() != "application/json"):
                return self.error(403, "forbidden")
            if path == "/login" and lan:
                try:
                    body = json.loads(raw)
                    if not isinstance(body, dict) or not isinstance(body.get("code"), str):
                        return self.error(400, "enter the family passcode")
                    cookies = "; ".join(self.headers.get_all("Cookie") or [])
                    token = lan.sign_in(self.client_address[0], body["code"], share.require_current if share else None,
                                        cookies=cookies)
                except PermissionError as ex:
                    return self.error(403, str(ex))
                except LookupError:
                    return self.error(403, "the shared collection is unavailable")
                except (ValueError, RecursionError):
                    return self.error(400, "invalid request")
                cookie = f"ps_session={token}; Max-Age={SESSION_AGE}; Path=/; HttpOnly; SameSite=Strict"
                return self.send(b"{}", "application/json", headers=(("Set-Cookie", cookie),))
            if not self.gate(page=False):
                return
            if self.guest_paused():
                return self.paused_response()
            if share and not self.local():
                return self.guest_post(path, raw)
            if not self.local() and path not in GUEST_WRITES:
                return self.error(403, "available on the Mac only")
            if path in OWNER_ACTIONS or export_request(path, q):
                try:
                    body = json.loads(raw)
                    if not isinstance(body, dict):
                        raise ValueError("expected a JSON object")
                    return self.owner_action(path, q, body)
                except LookupError as ex:
                    return self.error(404, str(ex))
                except OSError:
                    return self.error(404, "not found")
                except (ValueError, TypeError, RecursionError, OverflowError):
                    return self.error(400, "invalid request")
            if path == "/api/refine":
                try:
                    body = json.loads(raw)
                    if not isinstance(body, dict):
                        raise ValueError("Expected a search with photo examples.")
                    t = time.time()
                    res = api_refine(body)
                except (ValueError, RecursionError) as ex:
                    return self.send(json.dumps(dict(error=str(ex))).encode(), "application/json", 400)
                return self.send(json.dumps(dict(results=res, ms=int((time.time()-t)*1000))).encode(), "application/json")
            if path == "/api/startup":
                return self.send(json.dumps(dict(results=warmup.start(retry=True))).encode(), "application/json")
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
                      # a second judge for an experiment, on the Mac
                      "/api/eval_score": lambda b: dict(left=evals.record(str(b.get("name", "")), int(b.get("n", 0)), b.get("who"),
                                                                          b.get("x") or [], b.get("y") or [], b.get("first", "same"))),
                      "/api/portrait": lambda b: choose_portrait(con, str(b.get("name", "")), b.get("uuid") or None),
                      "/api/clutter": lambda b: clutter_choose(con, b), "/api/clutter_send": lambda b: clutter_send(con, str(b.get("kind", ""))),
                      # dates go in this index, not Photos; still only from this Mac, so a guest's guess doesn't stick
                      "/api/undated": lambda b: set_date(con, [str(u) for u in b["uuids"]][:2000], b["year"], b.get("month")),
                      "/api/undated_undo": lambda b: undo_dates(con, [str(u) for u in b["uuids"]][:2000])}
            if path in writes:
                try:
                    body = json.loads(raw)
                    if not isinstance(body, dict):
                        raise ValueError("expected a JSON object")
                    res = writes[path](body)
                except (ValueError, LookupError, AttributeError, TypeError, RecursionError) as ex:
                    return self.error(400, str(ex) if self.local() else "invalid request")
                return self.send(json.dumps(dict(results=res)).encode(), "application/json")
            if path not in ("/api/story", "/api/sharp"):
                return self.send(b"not found", "text/plain", 404)
            try:
                body = json.loads(raw)
                if not isinstance(body, dict):
                    raise ValueError("expected a JSON object")
                if path == "/api/sharp":  # fetch full-size copies of these photos from iCloud, in the background
                    uuids = [str(u)[:64] for u in body.get("uuids", [])][:200]
                    fetcher.add(uuids)
                    return self.send(json.dumps(dict(results={u: fetcher.status(u) for u in uuids})).encode(), "application/json")
                res, uuids = edit_review(con, body, include_private=self.local())
                fetcher.add(uuids)
            except RevisionConflict as ex:
                return self.send(json.dumps(dict(error=str(ex))).encode(), "application/json", 409)
            except (ValueError, LookupError, AttributeError, TypeError, RecursionError) as ex:
                return self.send(json.dumps(dict(error=str(ex))).encode(), "application/json", 400)
            self.send(json.dumps(dict(results=res)).encode(), "application/json")

    class Server(ThreadingHTTPServer):
        # A page asks for its scripts and dozens of thumbnails at once. With the default queue of 5 waiting
        # connections, the rest were reset: a photo or a whole script would go missing.
        request_queue_size = 128
        daemon_threads = True
        slots = BoundedSemaphore(32)

        def process_request(self, request, client_address):
            if not self.slots.acquire(timeout=0.25):
                self.shutdown_request(request)
                return
            try:
                super().process_request(request, client_address)
            except BaseException:
                self.slots.release()
                raise

        def process_request_thread(self, request, client_address):
            try:
                super().process_request_thread(request, client_address)
            finally:
                self.slots.release()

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
        owner_hosts = {f"localhost:{port}", f"127.0.0.1:{port}"}
        allowed = owner_hosts | (lan.hosts if lan else set())
    except BaseException:
        if httpd:
            httpd.server_close()
        elif share:
            share.close()
        raise
    print(f"http://localhost:{port}" + (f"  (presenter mode: {demo})" if demo else ""), flush=True)
    if lan:
        print(f"Phones and tablets on this Wi-Fi: {lan.url}\n"
              f"Sharing {'only ' + repr(title) if share else 'the full library'}. Open 📱 on the Mac for the QR code and passcode.",
              flush=True)
    return httpd
