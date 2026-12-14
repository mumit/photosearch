"""Private, editable stories from an intentionally opened photo."""
import json
import math
import re
from datetime import date

from . import clutter, memory, stories
from .places import km
from .search import search
from .store import DATED, load_matrix
from .thennow import COPY_AT, LOOK_AT, NEAR_M, YEARS

LIMIT = 8
CHOICES = 48
BURST_SECONDS = 90
BURST_SIMILARITY = 0.9


def _anchor(con, uuid):
    info = stories.story_photos(con, [uuid]).get(uuid)
    if not info or info["kind"] != "photo":
        raise LookupError("Choose an indexed photo for this story.")
    return info


def _memory_candidates(con, uuids):
    """Filter automatic suggestions. An owner can always choose an indexed photo by hand."""
    candidates = set(uuids)
    excluded = {u for rows in clutter.found(con, only=candidates).values() for u in rows}
    return candidates - excluded - memory.muted(con)


def _later_match(con, anchor, vector):
    """An optional ending uses Then and Now's same-spot rules for this anchor alone."""
    lat, lon = anchor["lat"], anchor["lon"]
    if lat is None or lon is None or vector is None:
        return None
    day = date.fromisoformat(anchor["date"])
    year = day.year + YEARS
    if year > date.max.year:
        return None
    # February 29 anniversaries in other years fall at the end of February.
    try:
        since = day.replace(year=year).isoformat()
    except ValueError:
        since = day.replace(year=year, day=28).isoformat()
    delta_lat = NEAR_M / 110_000
    delta_lon = delta_lat / max(.00001, math.cos(math.radians(abs(lat) + delta_lat)))
    rows = con.execute(f"""
        select uuid, lat, lon from photos
         where kind='photo' and date >= ? and lat between ? and ? and {DATED}
           and (abs(lon - ?) <= ? or abs(lon - ?) >= 360 - ?)
           and not exists (select 1 from redated where redated.uuid = photos.uuid and precision in ('month','year'))
         order by date desc, uuid limit 512
    """, (since, lat - delta_lat, lat + delta_lat, lon, delta_lon, lon, delta_lon))
    nearby = [u for u, nlat, nlon in rows if km((lat, lon), (nlat, nlon)) <= NEAR_M / 1000]
    ids, matrix = load_matrix(con, "where uuid in (select value from json_each(?)) and vec is not null", (json.dumps(nearby),))
    if not ids:
        return None
    score = matrix @ vector
    matches = sorted(((float(value), u) for u, value in zip(ids, score) if LOOK_AT <= value < COPY_AT), reverse=True)[:8]
    allowed = _memory_candidates(con, (u for _, u in matches))
    return next((u for _, u in matches if u in allowed), None)


def day_preview(con, uuid, query=""):
    """A short chronological selection and nearby moments to swap in. Reads only from the index."""
    anchor = _anchor(con, uuid)
    known = not (anchor.get("approx") or anchor.get("undated"))
    day = anchor["date"] if known else None
    if query:
        found = search(con, query, k=CHOICES, kind="photo")
        candidates = [p["uuid"] for p in found if p["uuid"] != uuid]
        info = stories.story_photos(con, candidates)
        return dict(choices=[info[u] for u in candidates if u in info])
    title = stories.date_range(day, day) if day else "Untitled story"
    if not day:
        return dict(day=None, title=title, picks=[anchor], choices=[], ending=None, limit=LIMIT)

    rows = con.execute(f"""
        select uuid, date, julianday(date) from photos
         where kind='photo' and date >= ? and date < ? and {DATED}
           and not exists (select 1 from redated where redated.uuid = photos.uuid and precision in ('month','year'))
         order by julianday(date), uuid
    """, (day, stories.day_after(day))).fetchall()
    clock = next((t for u, _, t in rows if u == uuid), None)
    if clock is None:
        return dict(day=None, title="Untitled story", picks=[anchor], choices=[], ending=None, limit=LIMIT)
    allowed = _memory_candidates(con, (r[0] for r in rows))
    ids, matrix = load_matrix(con, "where uuid in (select value from json_each(?)) and vec is not null",
                              (json.dumps(list(allowed | {uuid})),))
    vector = dict(zip(ids, matrix))
    earlier = [r for r in reversed(rows) if r[0] in allowed and r[0] != uuid and r[2] is not None and r[2] < clock]
    later = [r for r in rows if r[0] in allowed and r[0] != uuid and r[2] is not None and r[2] > clock]
    same = [r for r in rows if r[0] in allowed and r[0] != uuid and r[2] == clock]

    picked = [(uuid, anchor["taken"], clock)]
    def choose_side(rows):
        while rows:
            u, taken, stamp = rows.pop()
            burst = any(u in vector and old in vector and abs(stamp - t) * 86400 <= BURST_SECONDS
                        and float(vector[u] @ vector[old]) >= BURST_SIMILARITY for old, _, t in picked)
            if not burst:
                picked.append((u, taken, stamp))
                return

    # A before and an after make the anchor a moment in the sequence. Alternate time directions,
    # then use other same-time photos if the day has room.
    before, after = list(reversed(earlier)), list(reversed(later))
    while len(picked) < LIMIT and (before or after or same):
        choose_side(before)
        if len(picked) < LIMIT:
            choose_side(after)
        if len(picked) < LIMIT and not (before or after):
            choose_side(same)

    chosen = {u for u, _, _ in picked}
    nearby = sorted([r for r in rows if r[0] in allowed and r[0] not in chosen and r[2] is not None],
                    key=lambda r: (abs(r[2] - clock), r[0]))[:CHOICES]
    end = _later_match(con, anchor, vector.get(uuid))
    info = stories.story_photos(con, [u for u, _, _ in picked + nearby] + ([end] if end else []))
    ordered = lambda rs: [info[u] for u, _, _ in sorted(rs, key=lambda r: (r[2], r[0])) if u in info]
    return dict(day=day, title=title, picks=ordered(picked), choices=ordered(nearby), ending=info.get(end), limit=LIMIT)


def save_day(con, body):
    """Save only the owner's confirmed selection and words, without fetching or sharing the photos."""
    token = body.get("token")
    if not isinstance(token, str) or not re.fullmatch(r"[0-9a-f]{32}", token):
        raise ValueError("Open Keep this day to start a draft.")
    anchor = _anchor(con, str(body.get("anchor", "")))
    uuids = body.get("photos")
    if (not isinstance(uuids, list) or not 1 <= len(uuids) <= LIMIT
            or any(not isinstance(u, str) for u in uuids) or len(set(uuids)) != len(uuids)
            or anchor["uuid"] not in uuids):
        raise ValueError("Choose up to eight distinct photos, including the original.")
    kinds = dict(con.execute("select uuid, kind from photos where uuid in (select value from json_each(?))",
                             (json.dumps(uuids),)))
    if any(kinds.get(u) != "photo" for u in uuids):
        raise ValueError("A selected photo is no longer available. Pick it again from the library.")
    day = anchor["date"] if not (anchor.get("approx") or anchor.get("undated")) else None
    chapter = stories.date_range(day, day) if day else "Photos"
    title = str(body.get("title") or "").strip()[:120] or (chapter if day else "Untitled story")
    caption = str(body.get("caption") or "").strip()[:300]
    photos = [dict(uuid=u, caption=caption if u == anchor["uuid"] else "") for u in uuids]
    rid = f"story-day-{token}"
    return stories.save_private_day(con, rid, title, day, anchor["uuid"], dict(title=chapter, photos=photos))
