"""Smart albums: a saved search that keeps itself up to date, and learns from what you take out."""
import json, re
from bisect import bisect_right
from datetime import date, datetime
from uuid import uuid4

import numpy as np

from . import photos_app
from .config import DATA, DIM
from .store import indexed_ids, photo_info, vectors
from .search import Query, best_candidates, rank_candidates, ranked_photos, search_filters
from .shared import held, write_json
from .stories import slug

ALBUMS = DATA / "albums"
FILTER_KEYS = ("person", "place", "after", "before", "season", "kind")

def album_vector(con, a, query=None):
    """What the album looks for: its words (minus what it should leave out), nudged towards the photos pinned into it
    and away from the ones taken out, so every removal teaches it. None for an album of filters only."""
    query = query if query is not None else Query.parse(a.get("q", ""), a.get("exclude"))
    _, M, pos = vectors(con)
    pinned = [M[pos[u]] for u in a.get("pinned", []) if u in pos]
    removed = [M[pos[u]] for u in a.get("removed", []) if u in pos]
    if not (query.terms or query.phrases or pinned):
        return None
    v = np.zeros(DIM, np.float32)
    if query.terms or query.phrases:
        v = query.vector()
    if pinned:
        v = v + 0.5 * np.mean(pinned, 0)
    if removed:
        v = v - 0.3 * np.mean(removed, 0)
    if not (pinned or removed):
        return v
    norm = np.linalg.norm(v)
    return (v / norm).astype(np.float32) if norm else v


def has_cutoff(a, query):
    return bool(query.terms or (a.get("pinned") and not query.phrases))


def album_candidates(con, a, query):
    filters = query.filters(con, **search_filters(a.get("filters") or {}))
    if filters.get("only") == set():
        return []
    v = album_vector(con, a, query)
    if v is None:
        ranked = [] if has_cutoff(a, query) else best_candidates(con, **filters)
    else:
        words = bool(query.terms or query.phrases)
        ranked = rank_candidates(con, v, sounds=words, words=words, **filters)
    out = set(a.get("removed", []))
    return [p for p in ranked if p.uuid not in out]


def album_rank(con, a, k=400):
    """The candidates, best first, with scores: (uuid, score). Taken-out photos never appear."""
    query = Query.parse(a.get("q", ""), a.get("exclude"))
    return [(p.uuid, p.score) for p in album_candidates(con, a, query)[:k]]


def visible_pins(con, a):
    pins = dict.fromkeys(a.get("pinned", []))
    visible = indexed_ids(con, list(pins)) - set(a.get("removed", []))
    return [u for u in pins if u in visible]


def selections(ranked, pins, scored, threshold):
    if scored:
        ranked = [p for p in ranked if threshold is not None and p.score >= threshold]
    have = {p.uuid for p in ranked}
    return [p.uuid for p in ranked] + [u for u in pins if u not in have]


def album_selection(con, a):
    query = Query.parse(a.get("q", ""), a.get("exclude"))
    scored, threshold = has_cutoff(a, query), a.get("threshold")
    ranked = [] if scored and threshold is None else album_candidates(con, a, query)
    return selections(ranked, visible_pins(con, a), scored, threshold), ranked


def album_members(con, a):
    """The visible pins and all matches above the cutoff, if the search needs one."""
    return album_selection(con, a)[0]


def load_album(aid):
    f = ALBUMS / f"{aid}.json"
    if not re.fullmatch(r"[a-z0-9-]{1,60}", aid or ""):
        raise LookupError(f"no album {aid!r}")
    try:
        return json.loads(f.read_text())
    except FileNotFoundError as ex:
        raise LookupError(f"no album {aid!r}") from ex


def album_with_identity(aid):
    """Give a legacy album a creation ID before editing or sharing it."""
    album = load_album(aid)
    if album.get("collection_id"):
        return album
    with held("albums"):
        album = load_album(aid)
        if not album.get("collection_id"):
            album["collection_id"] = uuid4().hex
            write_json(ALBUMS / f"{aid}.json", album, indent=1, ensure_ascii=False)
        return album


def require_album_identity(album, expected):
    if expected and expected != album.get("collection_id"):
        raise LookupError("this album has been replaced; reopen it to make changes")


def albums(con, *, include_sync=True):
    out = []
    for f in sorted(ALBUMS.glob("*.json"), key=lambda f: -f.stat().st_mtime) if ALBUMS.exists() else []:
        a = json.loads(f.read_text())
        ids = album_members(con, a)
        synced = a.get("photos_album", {}).get("synced") if include_sync else None
        summary = dict(id=a["id"], name=a["name"], n=len(ids), cover=ids[0] if ids else None)
        if include_sync:
            summary.update(q=a.get("q", ""), filters=a.get("filters", {}),
                           new=None if synced is None else len(set(ids) - set(synced)))
        out.append(summary)
    return out


def album_view(con, aid, *, include_editor=True):
    a = album_with_identity(aid) if include_editor else load_album(aid)
    ids, ranked = album_selection(con, a)
    info = photo_info(con, ids)
    moments = {p.uuid: p.moment for p in ranked if p.moment}
    details = a if include_editor else dict(id=a["id"], name=a["name"])
    return dict(album=details, photos=[dict(info[u], **moments.get(u, {})) for u in ids if u in info])


def criteria(body):
    q = str(body.get("q") or "").strip()[:300]
    query = Query.parse(q, body.get("exclude"))
    f = {k: str((body.get("filters") or {}).get(k) or "").strip()[:100] for k in FILTER_KEYS}
    clean = lambda xs: [str(u)[:64] for u in (xs or []) if re.fullmatch(r"[0-9A-Fa-f-]{8,64}", str(u))][:2000]
    return (dict(q=q, exclude=list(query.exclude), filters={k: v for k, v in f.items() if v},
                 pinned=clean(body.get("pinned")), removed=clean(body.get("removed"))), query)


def recommended_size(ranked):
    return min(150, max(10, sum(p.score >= ranked[0].score - 0.07 for p in ranked))) if ranked else 0


def album_preview(con, a, k=400):
    """For the album page: the ranked candidates with scores, so a slider can choose where the album ends."""
    threshold = a.get("threshold")
    a, query = criteria(a)
    scored = has_cutoff(a, query)
    ranked = album_candidates(con, a, query)
    pins = visible_pins(con, a)
    pinned = set(pins)
    shown = ranked_photos(con, ranked[:k])
    extra = photo_info(con, [u for u in pins if u not in {p["uuid"] for p in shown}])
    other_scores = [-p.score for p in ranked if p.uuid not in pinned]
    for p in shown:
        p["pinned"] = p["uuid"] in pinned
        p["members"] = len(pins) + bisect_right(other_scores, -p["score"])
    return dict(ranked=shown, pinned=[extra[u] for u in pins if u in extra], scored=scored,
                n=len(selections(ranked, pins, scored, threshold)), total=len(ranked),
                suggested=min(recommended_size(ranked), len(ranked)), pinned_total=len(pins))


def save_album(con, body):
    """Create or update an album from the page. Validates everything; the id comes from the name."""
    if not isinstance(body, dict):
        raise ValueError("expected an album")
    name = str(body.get("name") or "").strip()[:80]
    if not name:
        raise ValueError("an album needs a name")
    selection, query = criteria(body)
    if not selection["q"] and not selection["filters"]:
        raise ValueError("an album needs words or a filter to look for")
    new = not body.get("id")
    # an update only of an album that exists (the id names its file); a new one's id is picked when it's written
    old = {} if new else load_album(str(body["id"]))
    require_album_identity(old, body.get("collection_id"))
    aid = (slug(name)[:50].strip("-") or "album") if new else old["id"]
    a = dict(old, **selection, id=aid, name=name, created=old.get("created", date.today().isoformat()))
    scored = has_cutoff(a, query)
    ranked = album_candidates(con, a, query)
    n = body.get("n")
    chosen = isinstance(n, int) and not isinstance(n, bool) and n > 0
    old_selection, old_query = criteria(old)
    pending = has_cutoff(old, old_query) and old.get("threshold") is None
    if not scored or (pending and body.get("confirm_matches") is not True):
        a["threshold"] = None
    elif chosen or selection != old_selection or new or pending:
        n = n if chosen else recommended_size(ranked)
        a["threshold"] = ranked[min(n, len(ranked)) - 1].score if ranked else None
    with held("albums"):
        if new:  # don't overwrite one with the same name, even one made a moment ago
            base, k = aid, 2
            while (ALBUMS / f"{aid}.json").exists():
                aid = f"{base}-{k}"; k += 1
            a["id"] = aid
            a["collection_id"] = uuid4().hex
        else:
            current = load_album(aid)
            require_album_identity(current, old.get("collection_id"))
            a["collection_id"] = current.get("collection_id") or uuid4().hex
            if synced := current.get("photos_album"):
                a["photos_album"] = synced  # a copy into Photos may have finished since `old` was read
        write_json(ALBUMS / f"{aid}.json", a, indent=1, ensure_ascii=False)
    members = selections(ranked, visible_pins(con, a), scored, a.get("threshold"))
    return dict(id=aid, collection_id=a["collection_id"], n=len(members), threshold=a.get("threshold"))


def delete_album(aid, collection_id=None):
    with held("albums"):
        require_album_identity(load_album(aid), collection_id)
        (ALBUMS / f"{aid}.json").unlink()
    return {}


def album_to_photos(con, aid, collection_id=None):
    """Copy the album into the Photos app (an album of the same name). Adds only what isn't there yet; renamed since
    the last copy, it's a new album in Photos, so every photo goes in."""
    a = album_with_identity(aid)
    require_album_identity(a, collection_id)
    identity = a["collection_id"]
    ids, name, was = album_members(con, a), a["name"], a.get("photos_album", {})
    done = set(was.get("synced", [])) if was.get("name") == name else set()
    n = photos_app.add_to_photos_album(name, [u for u in ids if u not in done])
    with held("albums"):  # the album as it is now: it may have been edited, or deleted, while Photos was busy
        try:
            a = load_album(aid)
            require_album_identity(a, identity)
        except LookupError:
            return dict(added=n, total=len(ids))
        a["photos_album"] = dict(name=name, synced=sorted(done | set(ids)), at=datetime.now().isoformat(timespec="seconds"))
        write_json(ALBUMS / f"{aid}.json", a, indent=1, ensure_ascii=False)
    return dict(added=n, total=len(ids))
