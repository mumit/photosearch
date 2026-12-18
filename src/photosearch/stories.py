"""Stories: a year or a trip as a slideshow, made automatically, by an AI agent (MCP), or edited by hand. A story
of any photos from any days ("story-grandma-at-80") is made by an agent or by you, never automatically."""
import json, re, unicodedata
from collections import Counter
from datetime import date, datetime, timedelta
from hashlib import sha256
from urllib.parse import quote
from uuid import uuid4

import numpy as np

from . import memory
from .config import DATA, WEB
from .states import Machine
from .store import DATED, index_library, indexed_ids, photo_info, vectors
from .images import photo_jpeg
from .search import MIN_INTEREST, interest, search, similar
from .places import AWAY_KM, find_trip, homes, km, short_place, trips
from .shared import held, write_json

REVIEWS = DATA / "reviews"
MONTHS = "January February March April May June July August September October November December".split()
# "2025", a trip by its first day, or a story of any photos by its name
STORY_ID = re.compile(r"\d{4}|trip-\d{4}-\d{2}-\d{2}|story-[a-z0-9]+(-[a-z0-9]+)*")
OWN = "story-"  # the start of a story of any photos' id
AGENT = ("agent", "claude")  # made_by for a story an AI agent made; "claude" from before any other agent could

# Who a story is by (stories.author). edited: an agent's story you've changed. An agent can't replace yours or one
# you've edited unless the user says so (save_story's replace=True: "agent replaces").
AUTHOR = Machine("story author", "stories.edit_review, mcp_server.save_story", "auto", {
    "auto": {"edit": "you", "agent saves": "agent", "agent replaces": "agent"},
    "you": {"edit": "you", "agent replaces": "agent"},
    "agent": {"edit": "edited", "agent saves": "agent", "agent replaces": "agent"},
    "edited": {"edit": "edited", "agent replaces": "agent"},
}, "auto stories are made afresh each time, so they follow the library; the others are kept as made")


def day_after(d):
    return (date.fromisoformat(d) + timedelta(days=1)).isoformat()


def date_range(start, end):
    """ "August 10–18, 2026" """
    a, b = date.fromisoformat(start), date.fromisoformat(end)
    ma, mb = MONTHS[a.month - 1], MONTHS[b.month - 1]
    if a == b:
        return f"{ma} {a.day}, {a.year}"
    if (a.year, a.month) == (b.year, b.month):
        return f"{ma} {a.day}–{b.day}, {a.year}"
    if a.year == b.year:
        return f"{ma} {a.day} – {mb} {b.day}, {a.year}"
    return f"{ma} {a.day}, {a.year} – {mb} {b.day}, {b.year}"


def kicker(review, year="Year in review"):
    """The line under a story's title: its dates for a trip, its years for a story of any photos spanning several."""
    if review.get("private"):
        day = review.get("kept_day")
        return date_range(day, day) if day else "Private story"
    if review.get("kind") == "own" and review["start"][:4] != review["end"][:4]:
        return f"{review['start'][:4]} – {review['end'][:4]}"
    return date_range(review["start"], review["end"]) if review.get("kind") in ("trip", "own") else year


def span_photos(con, start, end, home=None, exact=False):
    """(uuid, date, persons) of the indexed photos from day start to day end (inclusive), in time order. home: a
    (lat, lon) whose photos to leave out, e.g. a trip's first morning at home; photos without a location stay.
    exact: leave out photos the date detective dated only to a month or a year."""
    _, _, pos = vectors(con)
    guessed = " and uuid not in (select uuid from redated where precision != 'day')" if exact else ""
    return [r[:3] for r in con.execute(f"select uuid, date, persons, lat, lon from photos where kind='photo' and date >= ? "
                                       f"and date < ? and {DATED}{guessed} order by date, rowid", (start, day_after(end)))
            if r[0] in pos and not (home and r[3] is not None and km(home, (r[3], r[4])) <= AWAY_KM)]


def highlights(con, start, end, n=40, home=None, exact=False, *, exclude=()):
    """A varied set of the best photos taken from day start to day end (inclusive), in date order: candidates for a
    review (home as in span_photos). Greedy pick of the most interesting photo (family photos count a little extra),
    skipping near-duplicates of anything already picked and spreading picks across events (runs of photos with no
    day-long gap)."""
    uuids, M, pos = vectors(con)
    rows = [r for r in span_photos(con, start, end, home, exact) if r[0] not in exclude]
    if not rows:
        return []
    times = [datetime.fromisoformat(r[1]).replace(tzinfo=None) for r in rows]
    event = np.cumsum([0] + [(b - a).total_seconds() > 86400 for a, b in zip(times, times[1:])])
    V = M[[pos[r[0]] for r in rows]]
    score = interest(con)[[pos[r[0]] for r in rows]]
    base = score + 0.02 * np.array([min(len(json.loads(r[2])), 3) for r in rows])
    base[score < MIN_INTEREST] = -np.inf
    picked, per_event, closest = [], np.zeros(event[-1] + 1), np.full(len(rows), -1.0)
    for _ in range(min(n, len(rows))):
        val = base - 0.3 * np.clip(closest, 0, None) - 0.04 * per_event[event]
        val[closest > 0.9] = -np.inf  # near-duplicates of a pick (and the picks themselves)
        i = int(np.argmax(val))
        if val[i] == -np.inf:
            break
        picked.append(i); per_event[event[i]] += 1
        closest = np.maximum(closest, V @ V[i])
    info = photo_info(con, [rows[i][0] for i in picked])
    return [dict(info[rows[i][0]], event=int(event[i]), interest=round(float(score[i]), 3)) for i in sorted(picked)]


def cover(con, start, end, *, exclude=()):
    """The most interesting photo between two days, for a story's card."""
    uuids, M, pos = vectors(con)
    rows = [r[0] for r in con.execute(f"select uuid from photos where kind='photo' and date >= ? and date < ? "
                                      f"and {DATED} order by rowid",
                                      (start, day_after(end))) if r[0] in pos and r[0] not in exclude]
    score = interest(con)
    return max(rows, key=lambda u: score[pos[u]]) if rows else None


def story_span(con, rid):
    """(first day, last day, fields every review of it carries) for a year, a trip or a story of any photos. A trip
    with a review you or an agent made keeps the days it was made with, even if new photos would now shift where the
    trip is detected."""
    if not STORY_ID.fullmatch(rid):
        raise LookupError(f"not a story id: {rid!r} (a year like 2025, a trip like trip-2024-05-02, or story-a-name)")
    if rid.startswith(OWN):
        if not (r := saved_review(rid)):
            raise LookupError(f"there's no story {rid!r} yet: an AI agent, or you, makes one of any photos")
        return r["start"], r["end"], dict(id=rid, kind="own", start=r["start"], end=r["end"])
    if rid.isdigit():
        return f"{rid}-01-01", f"{rid}-12-31", dict(id=rid, kind="year", year=int(rid))
    t = saved_review(rid) or find_trip(con, rid)
    return t["start"], t["end"], dict(id=rid, kind="trip", start=t["start"], end=t["end"])


def own_fields(con, rid, uuids):
    """The fields of a story of any photos, its days running from its first photo to its last."""
    if not STORY_ID.fullmatch(rid) or not rid.startswith(OWN):
        raise ValueError(f"a story of any photos needs an id like story-grandma-at-80, not {rid!r}")
    marks = ",".join("?" * len(uuids))
    days = con.execute(f"select min(substr(date,1,10)), max(substr(date,1,10)) from photos where uuid in ({marks}) and {DATED}",
                       list(uuids)).fetchone()
    if not days[0]:  # only undated photos: their placeholder dates are all there is
        days = con.execute(f"select min(substr(date,1,10)), max(substr(date,1,10)) from photos where uuid in ({marks})", list(uuids)).fetchone()
    if not days[0]:
        raise ValueError("a story needs at least one photo from the index")
    return dict(id=rid, kind="own", start=days[0], end=days[1])


def story_home(con, fields):
    """Home in the year a trip started, so its highlights can skip photos taken there; None for a year."""
    if fields["kind"] != "trip":
        return None
    return homes(con.execute("select date, lat, lon from photos where substr(date,1,4) = ?", (fields["start"][:4],)).fetchall()).get(fields["start"][:4])


def story_highlights(con, rid, n=40, *, exclude=()):
    start, end, fields = story_span(con, rid)
    return highlights(con, start, end, n, story_home(con, fields), exclude=exclude)


def auto_review(con, rid, n=30):
    """A review without an agent: highlights grouped by month (a year) or by day (a trip), captioned with who's in them.
    The place and date show under every photo already, so the caption is just the names."""
    start, end, fields = story_span(con, rid)
    trip = fields["kind"] == "trip"
    chapters = []
    for h in story_highlights(con, rid, min(n, max(12, find_trip(con, rid)["photos"] // 10)) if trip else n, exclude=memory.muted(con)):
        key = h["date"] if trip else MONTHS[int(h["date"][5:7]) - 1]
        if not chapters or chapters[-1]["key"] != key:
            chapters.append(dict(key=key, photos=[], places=Counter()))
        chapters[-1]["photos"].append(dict(uuid=h["uuid"], caption=" & ".join(p.split()[0] for p in h["persons"][:3])))
        chapters[-1]["places"][short_place(h["place"])] += bool(h["place"])
    for c in chapters:
        key, places = c.pop("key"), c.pop("places")
        if trip:  # "Day 3 · Sintra"
            place = [p for p, k in places.most_common(1) if k]
            key = f"Day {(date.fromisoformat(key) - date.fromisoformat(start)).days + 1}" + "".join(f" · {p}" for p in place)
        c["title"] = key
    n = sum(len(c["photos"]) for c in chapters)
    title = find_trip(con, rid)["name"] if trip else rid
    intro = f"{date_range(start, end)} · {n} moments" if trip else f"{n} moments from {rid}"
    return dict(fields, title=title, intro=intro, made_by="auto", chapters=chapters)


class RevisionConflict(ValueError):
    """A story changed while an editor was open."""


def review_path(rid):
    if not STORY_ID.fullmatch(rid):
        raise LookupError(f"not a story id: {rid!r}")
    return REVIEWS / f"{rid}.json"


def _read_review(rid):
    try:
        return json.loads(review_path(rid).read_text())
    except FileNotFoundError:
        return None


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def _draft_identity(review):
    if "draft_id" in review:
        return review["draft_id"]
    if review.get("made_by") == "auto":
        return "automatic"
    return _identified(review)["revision"]


def _draft_scope(con, rid, review):
    return _digest([str(REVIEWS.parent.resolve()), index_library(con), rid, _draft_identity(review)])


def _identified(review):
    """Old files and repeatable generated previews get IDs without a migration write on read."""
    revision = review.get("revision")
    if not revision:
        # A share can add a collection ID to a legacy file without editing the story.
        content = {k: v for k, v in review.items() if k != "collection_id"}
        revision = _digest(content)
    def key(ci, pi="chapter"):
        return sha256(f"{revision}:{ci}:{pi}".encode()).hexdigest()[:32]
    chapters = [dict(c, id=c.get("id") or key(ci),
                     photos=[dict(p, id=p.get("id") or key(ci, pi)) for pi, p in enumerate(c.get("photos", []))])
                for ci, c in enumerate(review["chapters"])]
    return dict(review, revision=revision, chapters=chapters)


def _write_review(review, old, *, replace=False):
    """Write a new revision while the writer holds this story's lock."""
    rid = review["id"]
    if old and old.get("private"):
        review = dict(review, private=True)
    collection_id = None if replace else (old or {}).get("collection_id")
    if review.get("made_by") == "auto":
        # An explicitly reset preview starts a new editing lifetime.
        preview = dict(review, draft_id=uuid4().hex)
        write_json(review_path(rid), preview, indent=1, ensure_ascii=False)
        return preview
    same_story = not replace and (old or not rid.startswith(OWN))
    previous_identity = dict(old, id=rid, kind=old.get("kind", "year")) if old else {"made_by": "auto"}
    draft_id = _draft_identity(previous_identity) if same_story else uuid4().hex
    version = _identified(dict(review, revision=uuid4().hex, collection_id=collection_id or uuid4().hex, draft_id=draft_id))
    write_json(review_path(rid), version, indent=1, ensure_ascii=False)
    return version


def save_review(review, *, replace=False):
    rid = review["id"]
    path = review_path(rid)
    with held(rid, directory=path.parent):
        return _write_review(review, _read_review(rid), replace=replace)


def saved_review(rid):
    """The review you or an agent saved. Automatic previews follow the library as it changes."""
    review = _read_review(rid)
    return review if review and review.get("made_by") != "auto" else None


def playback_revision(rid, review):
    """A saved story can change independently of the index. Automatic stories follow the index."""
    if review is None or review.get("made_by") == "auto":
        return "auto"
    review = dict(review, id=rid, kind=review.get("kind", "year"))
    return _identified(review)["revision"]


def share_review(rid):
    """Give a legacy reviewed story a creation ID when the owner selects it for sharing."""
    path = review_path(rid)
    with held(rid, directory=path.parent):
        review = saved_review(rid)
        if review is None:
            raise LookupError("save a reviewed story before sharing it")
        if not review.get("collection_id"):
            review["collection_id"] = uuid4().hex
            write_json(path, review, indent=1, ensure_ascii=False)
        return review


def _with_reset_identity(preview, previous):
    if previous and "draft_id" in previous:
        preview = dict(preview, draft_id=previous["draft_id"])
    return preview


def load_review(con, rid, make=False, *, include_private=True):
    r = _read_review(rid)
    if not r or r.get("made_by") == "auto":
        if not make and not r:
            raise LookupError(f"no review for {rid}")
        generated = auto_review(con, rid)
        latest = _read_review(rid)
        r = latest if latest and latest.get("made_by") != "auto" else _with_reset_identity(generated, latest)
    if r.get("private") and not include_private:
        raise LookupError("no story for that ID")
    return dict(r, id=rid, kind=r.get("kind", "year"))  # year reviews saved before trips existed


def stories(con, *, include_private=True, recommendations=False):
    """Every trip and year, newest first: its saved review's title and author if it has one, else what was detected."""
    made = {f.stem: r for f in REVIEWS.glob("*.json") if STORY_ID.fullmatch(f.stem) and (r := saved_review(f.stem))}
    if not include_private:
        made = {rid: r for rid, r in made.items() if not r.get("private")}
    excluded = memory.muted(con)
    own = sorted((r for r in made.values() if r.get("kind") == "own"), key=lambda r: r["end"], reverse=True)
    def story(rid, start, end, **x):
        r = made.get(rid, {})
        uuids = story_uuids(r) if r else []
        present = indexed_ids(con, uuids)
        first = next((u for u in (r.get("anchor"), *uuids) if u in present and u not in excluded), None)
        if x["kind"] == "own":
            x["photos"] = sum(u in present for u in uuids)
        return dict(x, id=rid, start=start, end=end, title=r.get("title", x.get("title")), made_by=r.get("made_by"), agent=r.get("agent"), edited=r.get("edited"),
                    cover=first if r or x["kind"] == "own" else cover(con, start, end, exclude=excluded))
    found = {t["id"]: t for t in trips(con)}
    for rid, r in made.items():  # a saved trip that new photos have since merged into another, or moved
        if r.get("kind") == "trip" and rid not in found:
            n = con.execute("select count(*) from photos where date >= ? and date < ?", (r["start"], day_after(r["end"])))
            found[rid] = dict(r, photos=n.fetchone()[0], name=r["title"])
    out = [story(t["id"], t["start"], t["end"], kind="trip", title=t["name"], photos=t["photos"])
           for t in sorted(found.values(), key=lambda t: t["start"], reverse=True)]
    years = con.execute(f"select substr(date,1,4) y, count(*) from photos where {DATED} group by y order by y desc")
    items = ([story(r["id"], r["start"], r["end"], kind="own", title=r["title"],
                    **({"private": True, "kept_day": r.get("kept_day")} if r.get("private") else {}))
             for r in own] + out +
            [story(y, f"{y}-01-01", f"{y}-12-31", kind="year", title=y, photos=n) for y, n in years.fetchall()])
    if not excluded:
        return items
    if recommendations:
        return [r for r in items if r["cover"] and not (r["id"] in made and excluded.intersection(story_uuids(made[r["id"]])))]
    return [r for r in items if r["made_by"] or r["cover"]]


def story_photos(con, uuids):
    """photo_info plus the full timestamp (photo_info keeps just the day), so the editor can slot photos in by time."""
    if not uuids:
        return {}
    info = photo_info(con, uuids)
    for u, t in con.execute(f"select uuid, date from photos where uuid in ({','.join('?' * len(uuids))})", list(uuids)):
        if u in info:
            info[u]["taken"] = t
    return info


def story_for_editor(con, rid, *, include_private=True):
    r = load_review(con, rid, make=True, include_private=include_private)
    r = _identified(r)
    info = story_photos(con, story_uuids(r))
    scope = _draft_scope(con, rid, r)
    r.pop("collection_id", None)
    r.pop("draft_id", None)
    r.pop("anchor", None)
    return dict(r, draft_scope=scope, chapters=[dict(c, photos=[dict(info[p["uuid"]], id=p["id"], caption=p.get("caption", ""))
                                             for p in c["photos"] if p["uuid"] in info]) for c in r["chapters"]])


def story_candidates(con, rid, q=None, like=None, k=48, *, include_private=True):
    """Photos from a story's days to add or swap in: matches for q, look-alikes of like, else its highlights, topped
    up with the rest of its photos in time order when there are few (a short trip has only a handful of highlights).
    A story of any photos takes them from the whole library."""
    if not include_private and (old := saved_review(rid)) and old.get("private"):
        raise LookupError("no story for that ID")
    start, end, fields = story_span(con, rid)
    if fields["kind"] == "own":
        start, end = "0001-01-01", "9999-12-30"
    f = dict(kind="photo") if fields["kind"] == "own" else dict(after=start, before=day_after(end), kind="photo")
    if q or like:
        res = search(con, q, k, **f) if q else similar(con, like, k, **f)
    else:
        home = story_home(con, fields)
        res = highlights(con, start, end, k, home)
        have = {r["uuid"] for r in res}
        res += [dict(uuid=r[0]) for r in span_photos(con, start, end, home) if r[0] not in have][:k - len(res)]
    info = story_photos(con, [r["uuid"] for r in res])
    return [info[r["uuid"]] for r in res if r["uuid"] in info]


def author(review):
    """Where a story is in the story author machine (AUTHOR): auto, you, agent, or edited (an agent's you've
    changed). None is a story nobody has made yet: auto."""
    r = review or {}
    by = r.get("made_by", "auto")
    return AUTHOR.check(("edited" if r.get("edited") else "agent") if by in AGENT else by)


def _keep_positions(old, edited, keep):
    """Place retained entries in their previous slots while ordering the rest as the editor asked."""
    out = list(edited)
    for i, entry in enumerate(old):
        if entry["id"] in keep:
            out.insert(i, entry)
    return out


def _editor_chapters(con, old, body):
    def text(value, length):
        return str(value or "").strip()[:length]

    def entry_id(entry):
        value = entry.get("id")
        if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{32}", value):
            raise ValueError("invalid story entry ID")
        return value

    chapters = {}
    items = {}
    for c in body["chapters"]:
        cid = entry_id(c)
        if cid in chapters:
            raise ValueError("the same chapter appears twice")
        photos = []
        for p in c.get("photos", []):
            pid = entry_id(p)
            if pid in items:
                raise ValueError("the same story photo appears twice")
            item = dict(id=pid, uuid=text(p.get("uuid"), 64), caption=text(p.get("caption"), 300))
            items[pid] = item
            photos.append(item)
        chapters[cid] = dict(id=cid, title=text(c.get("title"), 120) or "Untitled", text=text(c.get("text"), 500), photos=photos)

    old_items = {p["id"]: p for c in old["chapters"] for p in c["photos"]}
    present = indexed_ids(con, {p["uuid"] for p in [*old_items.values(), *items.values()]})
    if any(p["uuid"] not in present and i not in old_items for i, p in items.items()):
        raise ValueError("a photo you added is no longer in the index")
    if any(i in old_items and old_items[i]["uuid"] != p["uuid"] for i, p in items.items()):
        raise ValueError("use a new story entry ID when swapping a photo")

    # Absence from a partial view does not authorize deletion. Entries missing from the index
    # keep their original content and position, including when their chapter was dropped.
    removed = set(body.get("removed_photos", []))
    protected = {i for i, p in old_items.items()
                 if p["uuid"] not in present or (i not in items and i not in removed)}
    gone_chapters = set(body.get("removed_chapters", []))
    retained = {}
    for old_chapter in old["chapters"]:
        cid = old_chapter["id"]
        if cid not in chapters:
            remaining = [p for p in old_chapter["photos"] if p["id"] in protected]
            if remaining or cid not in gone_chapters:
                retained[cid] = dict(old_chapter, photos=remaining)

    old_chapters = {c["id"]: c for c in old["chapters"]}
    for cid, c in chapters.items():
        c["photos"] = _keep_positions(old_chapters.get(cid, {}).get("photos", []),
                                      (p for p in c["photos"] if p["id"] not in protected), protected)
    places = [retained.get(c["id"], c) for c in old["chapters"]]
    return _keep_positions(places, chapters.values(), retained), present


def edit_review(con, body, *, include_private=True):
    """Apply an editor's ordered entries and explicit removals to the full story at its base revision."""
    rid = str(body.get("id", ""))
    path = review_path(rid)
    if not isinstance(body.get("chapters"), list):
        raise ValueError("provide the story chapters")
    if not isinstance(body.get("revision"), str):
        raise ValueError("reopen the story editor to get its current revision")
    # Generating a fresh preview may be slow. The authored document is checked again under the writer lock.
    preview = None if saved_review(rid) else auto_review(con, rid)
    with held(rid, directory=path.parent):
        previous = _read_review(rid)
        if previous and previous.get("private") and not include_private:
            raise LookupError("no story for that ID")
        authored = previous and previous.get("made_by") != "auto"
        raw = previous if authored else preview and _with_reset_identity(preview, previous)
        if not raw:
            raise RevisionConflict("This story changed since you opened it.")
        old = _identified(dict(raw, id=rid, kind=raw.get("kind", "year")))
        if old["revision"] != body["revision"] or _draft_scope(con, rid, old) != body.get("draft_scope"):
            raise RevisionConflict("This story changed since you opened it.")

        chapters, present = _editor_chapters(con, old, body)
        uuids = [p["uuid"] for c in chapters for p in c["photos"] if p["uuid"] in present]
        fields = {k: old[k] for k in ("start", "end", "year", "anchor", "kept_day") if k in old}
        fields.update(id=rid, kind=old.get("kind", "year"))
        if fields["kind"] == "own" and uuids and sum(len(c["photos"]) for c in chapters) == len(uuids):
            fields.update(own_fields(con, rid, uuids))
        def text(key, length):
            return str(body.get(key) or "").strip()[:length]
        by = AUTHOR.next(author(previous if authored else None), "edit")
        made_by = "you" if by == "you" else old["made_by"]
        attribution = dict(agent=old.get("agent"), edited=True) if by == "edited" else {}
        version = _write_review(dict(fields, title=text("title", 120) or old["title"], intro=text("intro", 300),
                                     outro=text("outro", 300), made_by=made_by, chapters=chapters, **attribution), previous)
        return dict(photos=len(uuids), chapters=len(chapters), made_by=made_by, revision=version["revision"]), uuids


def save_private_day(con, rid, title, day, anchor, chapter):
    """Create once so retrying after a response is lost keeps a single private story."""
    path = review_path(rid)
    with held(rid, directory=path.parent):
        if old := saved_review(rid):
            if not old.get("private") or old.get("anchor") != anchor:
                raise ValueError("Start a new draft for this photo.")
            previous = [(p["uuid"], p.get("caption", "")) for c in old["chapters"] for p in c["photos"]]
            submitted = [(p["uuid"], p["caption"]) for p in chapter["photos"]]
            if old["title"] != title or previous != submitted:
                raise ValueError("A story was already saved from this draft. Open it from Your stories to edit it.")
        else:
            fields = own_fields(con, rid, [p["uuid"] for p in chapter["photos"]])
            by = AUTHOR.next("auto", "edit")
            _write_review(dict(fields, title=title, made_by=by, private=True, kept_day=day,
                               anchor=anchor, chapters=[chapter]), None)
    return dict(id=rid)


def save_agent_review(con, rid, review, replace=False):
    """Check the author's state and write the agent's story under the same lock."""
    path = review_path(rid)
    uuids = story_uuids(review)
    if set(uuids) - indexed_ids(con, uuids):
        raise ValueError("a story photo is no longer in the index")
    with held(rid, directory=path.parent):
        old = _read_review(rid)
        was = author(old)
        if not replace and "agent saves" not in AUTHOR.moves[was]:
            raise ValueError(f"the user {'made' if was == 'you' else 'edited'} the story {rid!r} "
                             f'("{old.get("title")}"); ask them before replacing it, then call again with replace=true')
        fields = own_fields(con, rid, uuids) if rid.startswith(OWN) else story_span(con, rid)[2]
        AUTHOR.next(was, "agent replaces" if replace else "agent saves")
        return _write_review(dict(review, **fields), old, replace=replace)


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()).strip("-")


def export_name(review):
    if review["kind"] == "year":
        return f"year-in-review-{review['id']}.html"
    if review["kind"] == "own":
        return f"{slug(review['title']) or 'story'}.html"
    return f"{slug(review['title']) or 'trip'}-{review['start'][:4]}.html"


def render_review(con, review, embed=False, *, sharpen=False, guest_view=None):
    """The slideshow page for a review. embed=True inlines every photo, making one file you can send to family."""
    import base64
    info = photo_info(con, [p["uuid"] for c in review["chapters"] for p in c.get("photos", [])])
    def src(u):
        # 1600 px: sharp on a laptop or TV, and a 27-photo story is ~13 MB, under email attachment limits
        if embed:
            return "data:image/jpeg;base64," + base64.b64encode(photo_jpeg(con, u, 1600, 80)).decode()
        return f"/photo/{quote(u, safe='')}.jpg"
    data = dict(title=review["title"], kind=review["kind"], intro=review.get("intro", ""),
                outro=review.get("outro", ""), kicker=kicker(review),
                chapters=[dict(title=c["title"], text=c.get("text", ""),
                               photos=[dict(src=src(p["uuid"]), caption=p.get("caption", ""),
                                            date=info[p["uuid"]]["date"], place=short_place(info[p["uuid"]]["place"]))
                                       for p in c["photos"] if p["uuid"] in info])
                          for c in review["chapters"]])
    if sharpen and not embed:
        data["sharpen"] = review["id"]
    page = (WEB / "review.html").read_text()
    guest = bool(guest_view and not embed)
    if guest:
        data["guest_view"] = guest_view
        data["story"] = review["id"]
        page = page.replace('id="review-content"', 'id="review-content" hidden', 1)
    page = page.replace("/*REVIEW_CONNECT*/", "'self'" if guest or sharpen and not embed else "'none'", 1)
    page = page.replace("/*REVIEW_SCRIPTS*/", " 'self'" if guest else "", 1)
    page = page.replace("<!--GUEST_ACCESS-->", '<script src="/js/guest-access.js"></script>' if guest else "", 1)
    return page.replace("/*REVIEW*/null", json.dumps(data, ensure_ascii=False).replace("<", "\\u003c"), 1)


def story_uuids(review):
    return [p["uuid"] for c in review["chapters"] for p in c.get("photos", [])]
