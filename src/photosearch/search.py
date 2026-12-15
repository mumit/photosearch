"""Search by words or by example, with filters, and how interesting each photo looks."""
from dataclasses import dataclass
from typing import NamedTuple

import numpy as np

from . import embed, text, videos
from .config import HEMISPHERE
from .store import photo_info, unicode_fold, vec_of, vectors


def filtered(con, person=None, after=None, before=None, kind=None, place=None, months=None, only=None):
    """person: a name or a list of names (all must be in the photo); names and place match on substrings.
    months: month numbers to keep, e.g. (6, 7, 8) for summer. only: a set of uuids to keep to."""
    clauses, params = [], []
    for name in [person] if isinstance(person, str) else person or []:
        clauses.append("exists (select 1 from json_each(persons) where instr(unicode_fold(value), ?) > 0)")
        params.append(unicode_fold(name))
    if place:
        clauses.append("instr(unicode_fold(place), ?) > 0")
        params.append(unicode_fold(place))
    if months:
        clauses.append(f"cast(substr(date,6,2) as integer) in ({','.join('?' * len(months))})"); params.extend(months)
    if after:
        clauses.append("date >= ?"); params.append(after)
    if before:
        clauses.append("date < ?"); params.append(before)
    if kind:
        clauses.append("kind = ?"); params.append(kind)
    uuids, M, pos = vectors(con)
    if not clauses and only is None:
        return uuids, M
    # Keep the vector order for equal scores even when a date range selects rows through its index.
    keep = [r[0] for r in con.execute("select uuid from photos where " + " and ".join(clauses) + " order by rowid",
                                      params)] if clauses else uuids
    keep = [u for u in keep if u in pos and (only is None or u in only)]
    return keep, M[[pos[u] for u in keep]]


# Some photos come up for almost any words: accidental shots, black frames, close textures (leaves, rocks, dry
# grass). Each loses up to HUB_W by how many first pages (HUB_K) it is in when Photos' own labels are searched for,
# counted up to HUB_CAP. Judged blind on 115 searches, the photos this changes in the first 10 fit better: 98
# coming in against 75 going out, most where search was weakest (dark, black-and-white, dusk, printed pages).
HUB_W, HUB_K, HUB_CAP, HUB_WORDS = 0.04, 24, 40, 100
_hubs = (None, None)

def hub_penalty(con):
    """{uuid: how much to take off its score for words}, from the photos that match everything."""
    global _hubs
    uuids, M, _ = vectors(con)
    if _hubs[0] is not M:
        from .why import vocab
        _, V = vocab(con)
        pen = {}
        if len(V) >= HUB_WORDS and len(uuids) > HUB_K:  # too few labels (a new library) to tell
            top = np.argpartition(-(V @ M.T), HUB_K, axis=1)[:, :HUB_K]
            n = np.bincount(top.ravel(), minlength=len(uuids))
            pen = {uuids[i]: HUB_W * min(int(n[i]), HUB_CAP) / HUB_CAP for i in np.nonzero(n)[0]}
        _hubs = (M, pen)
    return _hubs[1]


class Candidate(NamedTuple):
    uuid: str
    score: float
    moment: dict | None = None


def rank_candidates(con, qvec, k=None, sounds=False, words=False, **filters):
    """A video scores by its best moment (videos.py): a later frame, or with sounds, what's heard. at: when.
    words: qvec is a search for words, so photos that match everything count for less (hub_penalty)."""
    uuids, M = filtered(con, **filters)
    if not uuids:
        return []
    scores, at = M @ qvec, {}
    if words and (pen := hub_penalty(con)):
        scores = scores - np.array([pen.get(u, 0.0) for u in uuids], np.float32)
    if filters.get("kind") != "photo":
        mo = videos.moments(con, qvec, sounds)
        if mo:
            pos = {u: i for i, u in enumerate(uuids)}
            for u, (s, t, heard, frame) in mo.items():
                i = pos.get(u)
                if i is not None and s > scores[i]:
                    scores[i] = s
                    if t or heard:  # the first frame is the poster
                        at[u] = dict(at=t, heard=heard, frame=frame)
    return [Candidate(uuids[i], float(scores[i]), at.get(uuids[i])) for i in np.argsort(-scores)[:k]]


def ranked_photos(con, ranked):
    info = photo_info(con, [p.uuid for p in ranked])
    return [dict(info[p.uuid], score=p.score, **(p.moment or {})) for p in ranked if p.uuid in info]


def rank(con, qvec, k, sounds=False, words=False, **filters):
    return ranked_photos(con, rank_candidates(con, qvec, k, sounds=sounds, words=words, **filters))


EXCLUDE_W = 0.5  # how hard `exclude` pushes away; tested on "group photos at a party" minus "a selfie"


@dataclass(frozen=True)
class Query:
    terms: str
    phrases: tuple[str, ...]
    exclude: tuple[str, ...]

    @classmethod
    def parse(cls, words, exclude=None):
        phrases, terms = text.quoted(words)
        values = exclude.split(",") if isinstance(exclude, str) else exclude or []
        return cls(terms, tuple(phrases), tuple(x.strip() for x in values if isinstance(x, str) and x.strip()))

    def filters(self, con, **filters):
        if self.phrases:
            written = text.written_in(con, self.phrases)
            only = filters.get("only")
            filters["only"] = written if only is None else written.intersection(only)
        return filters

    def vector(self):
        q = embed.embed_query(self.terms or " ".join(self.phrases))
        for term in self.exclude:
            q = q - EXCLUDE_W * embed.embed_query(term)
        if self.exclude:
            norm = np.linalg.norm(q)
            if norm:
                q = (q / norm).astype(np.float32)
        return q


def search(con, query, k=24, exclude=None, **f):
    """exclude: what the photos should NOT show ("a selfie", or a list). The model is weak at negation inside the
    query ("no selfies"), so each is subtracted from the query vector instead, as in photo_math.
    Words in "quotes" must be written in the photo (text.py), and the rest of the search ranks those photos."""
    if not con.execute("select 1 from photos limit 1").fetchone():
        return []
    query = Query.parse(query, exclude)
    filters = query.filters(con, **f)
    if filters.get("only") == set():
        return []
    return rank(con, query.vector(), k, sounds=True, words=True, **filters)


def similar(con, uuid, k=24, **f):
    return [r for r in rank(con, vec_of(con, uuid), k + 1, **f) if r["uuid"] != uuid][:k]


def season_months(hemisphere):
    first = {"spring": 3, "summer": 6, "autumn": 9, "winter": 12}
    shift = 6 if hemisphere.strip().lower() == "south" else 0
    return {name: tuple((month + shift - 1) % 12 + 1 for month in range(start, start + 3))
            for name, start in first.items()}


SEASONS = season_months(HEMISPHERE)


def search_filters(fields):
    return dict(person=[x.strip() for x in (fields.get("person") or "").split(",") if x.strip()],
                place=fields.get("place") or None, after=fields.get("after") or None,
                before=fields.get("before") or None, kind=fields.get("kind") or None,
                months=SEASONS.get(fields.get("season")))


INTERESTING = ["people at a party or celebration", "a family on vacation", "a beautiful landscape", "kids playing",
               "a city street while travelling", "friends sharing a meal", "a festival or event", "a group photo",
               "a famous landmark", "animals"]
BORING = ["a screenshot of a phone screen", "a photo of a document, receipt or paper", "a dark blurry photo",
          "a whiteboard or a sign with text", "an object photographed for reference", "a photo of a computer screen",
          "a photo of an ID card, passport or credit card"]
_interest = (None, None)

def interest(con):
    """How game-worthy each photo looks: closer to INTERESTING than to BORING."""
    global _interest
    uuids, M, _ = vectors(con)
    if not uuids:
        return np.zeros(0, np.float32)
    if _interest[0] is not M:
        good = np.stack([embed.embed_query(t) for t in INTERESTING]); bad = np.stack([embed.embed_query(t) for t in BORING])
        _interest = (M, (M @ good.T).max(1) - (M @ bad.T).max(1))
    return _interest[1]


def best_candidates(con, k=None, **f):
    """No words to search for, only filters (a person, a place, a season): their most interesting photos."""
    keep, _ = filtered(con, **f)
    _, _, pos = vectors(con)
    score = interest(con)
    top = sorted(keep, key=lambda u: -score[pos[u]])[:k]
    return [Candidate(u, float(score[pos[u]])) for u in top]


def best_of(con, k=48, **f):
    return ranked_photos(con, best_candidates(con, k, **f))


# Highlights never include photos that look more boring than interesting (interest below 0: ~10% of the library,
# mostly documents, screenshots and ID cards), even when a day has nothing else: better no photo than a passport.
MIN_INTEREST = 0.0
