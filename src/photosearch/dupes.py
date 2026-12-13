"""Tidying up: near-duplicate photos, and which of each group to keep."""
import json
from collections import defaultdict
from datetime import datetime

import numpy as np

from . import photos_app
from .config import DATA
from .store import DATED, aspect, media_root, photo_info, thumbnail_stamp, vectors
from .search import interest
from .shared import updating

CLEANUP = DATA / "cleanup.json"   # choices: groups that aren't duplicates, which photo to keep, what went to Photos
MAYBE_DELETE = "Photosearch · maybe delete"
# Calibrated by eye on sample pairs: 0.93-0.95 is the same scene at another moment (a different smile); 0.95-0.97
# similar shots worth choosing between; 0.97+ near-identical bursts; 0.985+ the same picture (also caught across time,
# for copies imported twice).
DUP_LEVELS = {"same": (0.97, 600), "similar": (0.95, 120)}
COPY_SIM = 0.985
COPY_BLOCK = 2048  # about 16 MiB of float32 similarities per tile
# The search model sees every receipt, ID card or game screenshot as nearly the same picture. So:
# - copies far apart in time must also match on a 256-bit difference hash, within 24 bits (measured: real copies
#   3-23, different receipts and IDs 79-149; bursts can't be held to it, people move: 0-134);
# - anything document-like (interest under DOC_LIKE: receipts, IDs; or screen-shaped, narrower than 0.6 or wider
#   than 1.9, like phone screenshots, which can look "interesting" when colourful) only counts when it's practically
#   the same pixels: a mean difference of at most PIXEL_MAX out of 255 at 96x128, and under CHANGED_MAX of the
#   thumbnail's pixels changed by more than 48 (a game screen whose scores changed: 0.2%; real copies: at most 0.04%,
#   though their averages are alike). Missing a duplicate is fine; suggesting a real document for deletion isn't.
HASH_MAX, DOC_LIKE, PIXEL_MAX, CHANGED_MAX = 24, 0.03, 1.0, 0.0005
_dupes, _sharp, _hash, _px = {}, {}, {}, {}

def tiny(u, thumbs):
    path = thumbs / f"{u}.jpg"
    stamp = thumbnail_stamp(path)
    cached = _px.get(path)
    if cached is None or cached[0] != stamp:
        from PIL import Image
        try:
            with Image.open(path) as image:
                pixels = np.asarray(image.convert("L").resize((96, 128), Image.LANCZOS), np.float32)
        except OSError:
            pixels = None
        cached = _px[path] = (stamp, pixels)
    return cached[1]


def same_pixels(a, b, thumbs):
    A, B = tiny(a, thumbs), tiny(b, thumbs)
    if A is None or B is None or float(np.abs(A - B).mean()) > PIXEL_MAX:
        return False
    from PIL import Image
    try:
        with Image.open(thumbs / f"{a}.jpg") as a_im, Image.open(thumbs / f"{b}.jpg") as b_im:
            A = a_im.convert("L")
            B = b_im.convert("L").resize(A.size, Image.LANCZOS)
    except OSError:
        return False
    return float((np.abs(np.asarray(A, np.float32) - np.asarray(B, np.float32)) > 48).mean()) < CHANGED_MAX


def dhash(u, thumbs):
    path = thumbs / f"{u}.jpg"
    stamp = thumbnail_stamp(path)
    cached = _hash.get(path)
    if cached is None or cached[0] != stamp:
        from PIL import Image
        try:
            with Image.open(path) as image:
                a = np.asarray(image.convert("L").resize((17, 16), Image.LANCZOS), np.int16)
            h = (a[:, 1:] > a[:, :-1]).flatten()
        except OSError:
            h = None
        cached = _hash[path] = (stamp, h)
    return cached[1]


def sharpness(uuids, media):
    """Detail in the thumbnail (variance of the Laplacian at 256 px), cached by thumbnail revision."""
    from PIL import Image
    f = media / "sharpness.json"
    if f not in _sharp:
        _sharp[f] = json.loads(f.read_text()) if f.exists() else {}
    scores, changed = _sharp[f], {}
    for u in uuids:
        path = media / "thumbs" / f"{u}.jpg"
        stamp = thumbnail_stamp(path)
        old = scores.get(u)
        if isinstance(old, list) and old[0] == stamp:
            continue
        try:
            with Image.open(path) as image:
                im = image.convert("L")
                im.thumbnail((256, 256))
            g = np.asarray(im, np.float32)
            lap = g[1:-1, 1:-1] * 4 - g[:-2, 1:-1] - g[2:, 1:-1] - g[1:-1, :-2] - g[1:-1, 2:]
            score = round(float(lap.var()), 1) if lap.size else 0.0
        except OSError:
            score = 0.0
        changed[u] = [stamp, score]
    if changed:
        scores.update(changed)
        with updating(f) as saved:
            saved.update(changed)
    return {u: scores[u][1] for u in uuids}


def copy_pairs(V):
    """Vector pairs above the copy threshold, visiting each off-diagonal tile only once."""
    for a in range(0, len(V), COPY_BLOCK):
        left = V[a:a + COPY_BLOCK]
        for b in range(a, len(V), COPY_BLOCK):
            right = V[b:b + COPY_BLOCK]
            i, j = np.nonzero(left @ right.T >= COPY_SIM)
            for first, second in zip(i, j):
                if a != b or second > first:
                    yield a + first, b + second


def cleanup_state():
    st = json.loads(CLEANUP.read_text()) if CLEANUP.exists() else {}
    return dict(dict(nope=[], keep={}, sent=[]), **st)


def dupe_groups(con, level="same"):
    """Groups of near-duplicate photos, newest first: runs of shots taken close together that look almost the same,
    plus identical copies wherever they are in time. Each has a pick to keep: the sharpest (then the more
    interesting), unless you chose another."""
    sim, window = DUP_LEVELS[level]
    uuids, M, pos = vectors(con)
    date_revision = con.execute("select value from meta where key='date_revision'").fetchone()
    thumbs = media_root(con) / "thumbs"
    cached = _dupes.get(level)
    if cached and cached[0] is M and cached[1] == (date_revision, thumbs):
        if all(thumbnail_stamp(path) == stamp for path, stamp in cached[2].items()):
            return cached[3]

    rows = sorted(((u, datetime.fromisoformat(d).timestamp()) for u, d in
                   con.execute(f"select uuid, date from photos where kind='photo' and {DATED}") if u in pos), key=lambda r: r[1])
    ids = [u for u, _ in rows]
    ts = np.array([t for _, t in rows])
    V = M if uuids == ids else M[[pos[u] for u in ids]]
    parent = list(range(len(ids)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for k in range(1, 9):  # the next few shots in time
        s = (V[:-k] * V[k:]).sum(1)
        for i in np.where((s >= sim) & (ts[k:] - ts[:-k] <= window))[0]:
            parent[root(i)] = root(i + k)
    for i, j in copy_pairs(V):  # the same picture, any time apart
        parent[root(i)] = root(j)
    comps = defaultdict(list)
    for i in range(len(ids)):
        comps[root(i)].append(i)
    candidates = [c for c in comps.values() if len(c) > 1]
    paths = [thumbs / f"{ids[i]}.jpg" for c in candidates for i in c]
    stamps = {path: thumbnail_stamp(path) for path in paths}
    score = interest(con) if candidates else None

    def doc(i):
        return score[pos[ids[i]]] < DOC_LIKE or not 0.6 <= aspect(ids[i], thumbs) <= 1.9

    def alike(i, seed):  # no chains drifting across a whole afternoon: everyone must resemble the first
        if float(V[i] @ V[seed]) < sim - 0.015:
            return False
        if i == seed:
            return True
        if stamps[thumbs / f"{ids[i]}.jpg"] is None or stamps[thumbs / f"{ids[seed]}.jpg"] is None:
            return False
        if doc(i) or doc(seed):
            return same_pixels(ids[i], ids[seed], thumbs)
        if abs(ts[i] - ts[seed]) > window:
            a, b = dhash(ids[i], thumbs), dhash(ids[seed], thumbs)
            return a is not None and b is not None and int((a != b).sum()) <= HASH_MAX
        return True

    groups = []
    for c in candidates:
        while len(c) > 1:
            seed = c[0]
            g = [i for i in c if alike(i, seed)]
            if len(g) > 1:
                groups.append(g)
                found = set(g)
                c = [i for i in c if i not in found]
            else:
                c = c[1:]
    out = []
    for g in groups:
        us = [ids[i] for i in g]
        far = ts[g].max() - ts[g].min() > window
        out.append(dict(key="|".join(sorted(us)), uuids=us, kind="copy" if far else "burst", t=float(ts[g].max())))
    out.sort(key=lambda g: -g["t"])
    _dupes[level] = (M, (date_revision, thumbs), stamps, out)
    return out


def dupe_keeper(con, g, st):
    """(the photo to keep, why): the one you picked, else the sharpest, with interest as a tie-breaker."""
    if st["keep"].get(g["key"]) in g["uuids"]:
        return st["keep"][g["key"]], "your pick"
    score = interest(con); _, _, pos = vectors(con)
    sh = sharpness(g["uuids"], media_root(con)); top = max(sh.values()) or 1
    return max(g["uuids"], key=lambda u: sh[u] / top + 2 * score[pos[u]]), "the sharpest"


def dupes(con, level="same", offset=0, limit=24):
    st = cleanup_state()
    sent = set(st["sent"])
    groups = [g for g in dupe_groups(con, level) if g["key"] not in set(st["nope"])]
    keeper = lambda g: dupe_keeper(con, g, st)
    page = groups[offset:offset + limit]
    info = photo_info(con, [u for g in page for u in g["uuids"]])
    out = []
    for g in page:
        keep, why = keeper(g)
        out.append(dict(key=g["key"], kind=g["kind"], keep=keep, why=why,
                        photos=[dict(info[u], sent=u in sent) for u in g["uuids"] if u in info]))
    return dict(groups=out, total=len(groups), extra=sum(len(g["uuids"]) - 1 for g in groups),
                sent=len(sent), level=level, album=MAYBE_DELETE)


def dupes_choose(con, body):
    key, action = str(body.get("key") or ""), body.get("action")
    if action not in ("keep", "nope"):
        raise ValueError("action is keep or nope")
    with updating(CLEANUP) as st:
        if action == "keep":
            st.setdefault("keep", {})[key] = str(body.get("uuid"))[:64]
        else:
            st["nope"] = sorted(set(st.get("nope", [])) | {key})
    return {}


def dupes_send(con, level="same"):
    """Every extra (all but each group's keeper) that isn't in the maybe-delete album yet goes there, in Photos.
    A group whose keeper is already there (you picked another after sending) is left out: sending the rest would put
    every copy in the album. Those are counted in `kept_but_sent`, to take out in Photos."""
    st = cleanup_state(); sent = set(st["sent"])
    nope = set(st["nope"])
    extras, kept_but_sent = [], 0
    for g in dupe_groups(con, level):
        if g["key"] not in nope:
            keep = dupe_keeper(con, g, st)[0]  # by the same rule the page shows
            if keep in sent:
                kept_but_sent += 1; continue
            extras += [u for u in g["uuids"] if u != keep and u not in sent]
    n = photos_app.add_to_photos_album(MAYBE_DELETE, extras)
    with updating(CLEANUP) as st:
        st["sent"] = sorted(set(st.get("sent", [])) | set(extras))
    return dict(added=n, album=MAYBE_DELETE, kept_but_sent=kept_but_sent)
