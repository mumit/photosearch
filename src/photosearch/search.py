"""Search by words or by example, with filters, and how interesting each photo looks."""
from bisect import bisect_left
from dataclasses import dataclass
from typing import NamedTuple

import numpy as np

from . import embed, text, videos
from .config import HEMISPHERE
from .store import metadata_revision, photo_info, unicode_fold, vec_of, vectors


def _filter_rows(con, uuids, pos, person=None, after=None, before=None, kind=None, place=None, months=None, only=None):
    """person: a name or a list of names (all must be in the photo); names and place match on substrings.
    months: month numbers to keep, e.g. (6, 7, 8) for summer. only: a set of uuids to keep to."""
    clauses, params = [], []
    for name in [person] if isinstance(person, str) else person or []:
        clauses.append("exists (select 1 from json_each(persons) where instr(unicode_fold(value), ?) > 0)")
        params.append(unicode_fold(name))
    if place:
        clauses.append("instr(unicode_fold(place), ?) > 0")
        params.append(unicode_fold(place))
    text_clauses = len(clauses)
    if months:
        clauses.append(f"cast(substr(date,6,2) as integer) in ({','.join('?' * len(months))})"); params.extend(months)
    if after:
        clauses.append("date >= ?"); params.append(after)
    if before:
        clauses.append("date < ?"); params.append(before)
    if kind:
        clauses.append("kind = ?"); params.append(kind)
    if not clauses and only is None:
        return None
    if not clauses and isinstance(only, (set, frozenset)) and len(only) < len(uuids):
        return sorted(pos[u] for u in only if u in pos)
    keep = uuids
    sort_rows = bool(clauses) and len(clauses) == text_clauses
    if clauses:
        sql = "select uuid from photos where " + " and ".join(clauses)
        if not sort_rows:
            sql += " order by rowid"
        keep = (u for (u,) in con.execute(sql, params))
    rows = [i for u in keep if (i := pos.get(u)) is not None and (only is None or u in only)]
    if sort_rows:
        # A scan of the name and place index returns matches in metadata order. Ties use vector order.
        rows.sort()
    return rows


def filtered(con, person=None, after=None, before=None, kind=None, place=None, months=None, only=None):
    """The matching UUIDs and their vectors, in index order."""
    uuids, M, pos = vectors(con)
    rows = _filter_rows(con, uuids, pos, person, after, before, kind, place, months, only)
    return (uuids, M) if rows is None else ([uuids[i] for i in rows], M[rows])


# Some photos come up for almost any words: accidental shots, black frames, close textures (leaves, rocks, dry
# grass). Each loses up to HUB_W by how many first pages (HUB_K) it is in when Photos' own labels are searched for,
# counted up to HUB_CAP. Judged blind on 115 searches, the photos this changes in the first 10 fit better: 98
# coming in against 75 going out, most where search was weakest (dark, black-and-white, dusk, printed pages).
HUB_W, HUB_K, HUB_CAP, HUB_WORDS = 0.04, 24, 40, 100
_hubs = (None, None, None)


class HubPenalties(NamedTuple):
    by_uuid: dict
    by_row: np.ndarray | None


def _hub_penalties(con, uuids, M, *, persist=True):
    global _hubs
    revision = metadata_revision(con)
    cached = _hubs
    if cached[0] is not M or cached[1] != revision:
        from .why import vocab
        _, V = vocab(con) if persist else vocab(con, persist=False)
        by_uuid, by_row = {}, None
        if len(V) >= HUB_WORDS and len(uuids) > HUB_K:  # too few labels (a new library) to tell
            top = np.argpartition(-(V @ M.T), HUB_K, axis=1)[:, :HUB_K]
            n = np.bincount(top.ravel(), minlength=len(uuids))
            by_row = np.zeros(len(uuids), np.float32)
            for i in np.nonzero(n)[0]:
                penalty = HUB_W * min(int(n[i]), HUB_CAP) / HUB_CAP
                by_uuid[uuids[i]] = penalty
                by_row[i] = penalty
        cached = (M, revision, HubPenalties(by_uuid, by_row))
        if metadata_revision(con) == revision:
            _hubs = cached
    return cached[2]


def hub_penalty(con):
    """{uuid: how much to take off its score for words}, from the photos that match everything."""
    uuids, M, _ = vectors(con)
    return _hub_penalties(con, uuids, M).by_uuid


class Candidate(NamedTuple):
    uuid: str
    score: float
    moment: dict | None = None


def _top_indices(scores, k):
    neg = -scores
    if len(scores) >= 512 and k is not None and 0 < k <= len(scores) // 8:
        first = np.argpartition(neg, k)[:k + 1]
        first = first[np.argsort(neg[first])]
        # The existing full sort resolves equal scores. Partitioning is safe only
        # if neither the requested results nor their boundary contain a tie.
        ordered = neg[first]
        if np.all(ordered[:-1] < ordered[1:]):
            return first[:-1]
    return np.argsort(neg)[:k]


def rank_candidates(con, qvec, k=None, sounds=False, words=False, examples=None, **filters):
    """A video scores by its best moment (videos.py): a later frame, or with sounds, what's heard. at: when.
    words: qvec is a search for words, so photos that match everything count for less (hub_penalty)."""
    uuids, M, pos = vectors(con)
    rows = _filter_rows(con, uuids, pos, **filters)
    direction = _example_direction(con, qvec, examples, rows, M, pos) if examples else None
    if not uuids or rows == []:
        return []
    candidates = M if rows is None else M[rows]
    scores = candidates @ qvec
    if words and (pen := _hub_penalties(con, uuids, M, persist=examples is None).by_row) is not None:
        scores = scores - (pen if rows is None else pen[rows])
    if rows is not None:
        uuids = [uuids[i] for i in rows]
    at = {}
    if filters.get("kind") != "photo":
        mo = videos.moments(con, qvec, sounds)
        if rows is not None and (mo or examples):
            pos = {u: i for i, u in enumerate(uuids)}
        if mo:
            for u, moment in mo.items():
                s, t, heard, _ = moment
                i = pos.get(u)
                if i is not None and s > scores[i]:
                    scores[i] = s
                    if t or heard:  # the first frame is the poster
                        at[u] = moment
    if direction is not None:
        adjustment = candidates @ direction
        if filters.get("kind") != "photo":
            # Keep each video's original word score and matched moment, including videos without stored moments.
            video_rows = [pos[u] for (u,) in con.execute("select uuid from photos where kind='video'") if u in pos]
            adjustment[video_rows] = 0
        scores += adjustment
    ranked = []
    for i in _top_indices(scores, k):
        u = uuids[i]
        moment = None
        if u in at:
            _, t, heard, frame = at[u]
            moment = dict(at=t, heard=heard, frame=frame)
        ranked.append(Candidate(u, float(scores[i]), moment))
    return ranked


def ranked_photos(con, ranked):
    info = photo_info(con, [p.uuid for p in ranked])
    return [dict(info[p.uuid], score=p.score, **(p.moment or {})) for p in ranked if p.uuid in info]


def rank(con, qvec, k, sounds=False, words=False, **filters):
    return ranked_photos(con, rank_candidates(con, qvec, k, sounds=sounds, words=words, **filters))


EXCLUDE_W = 0.5  # how hard `exclude` pushes away; tested on "group photos at a party" minus "a selfie"
MAX_EXAMPLES = 6
EXAMPLE_W = 0.25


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


def can_refine(query, kind):
    """Visual examples tune the semantic part of a word search and use still photos."""
    return kind in (None, "", "photo") and bool(Query.parse(query).terms)


def _example_direction(con, qvec, examples, rows, M, pos):
    more, less = examples
    for uuid in (*more, *less):
        i = pos.get(uuid)
        row = con.execute("select kind from photos where uuid=?", (uuid,)).fetchone()
        if i is None or row != ("photo",):
            raise ValueError("An example is outside this search or no longer indexed.")
        if rows is not None:
            j = bisect_left(rows, i)
            if j == len(rows) or rows[j] != i:
                raise ValueError("An example is outside this search or no longer indexed.")
    direction = np.zeros_like(qvec)
    for sign, group in ((1, more), (-1, less)):
        if group:
            direction += sign * M[[pos[u] for u in group]].mean(axis=0)
    # Apply feedback only across visual differences beyond the original word direction.
    norm2 = qvec @ qvec
    if norm2:
        direction -= qvec * ((direction @ qvec) / norm2)
    return EXAMPLE_W * direction


def refine(con, query, k=48, exclude=None, *, more=(), less=(), **f):
    """Rerank a word search using only examples that satisfy its current still-photo filters."""
    if not can_refine(query, f.get("kind")):
        raise ValueError("Refinement needs a word search with still photos.")
    if any(not isinstance(group, (list, tuple)) for group in (more, less)):
        raise ValueError("Expected two lists of photo examples.")
    ids = [*more, *less]
    if (not 1 <= len(ids) <= MAX_EXAMPLES or any(not isinstance(u, str) for u in ids)
            or len(set(ids)) != len(ids)):
        raise ValueError(f"Choose up to {MAX_EXAMPLES} distinct photo examples.")
    query = Query.parse(query, exclude)
    filters = query.filters(con, **f)
    return rank(con, query.vector(), k, sounds=True, words=True, examples=(more, less), **filters)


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

def _interest_scores(M):
    global _interest
    if not len(M):
        return np.zeros(0, np.float32)
    cached = _interest
    if cached[0] is not M:
        good = np.stack([embed.embed_query(t) for t in INTERESTING]); bad = np.stack([embed.embed_query(t) for t in BORING])
        cached = _interest = (M, (M @ good.T).max(1) - (M @ bad.T).max(1))
    return cached[1]


def interest(con):
    """How game-worthy each photo looks: closer to INTERESTING than to BORING."""
    return _interest_scores(vectors(con)[1])


def best_candidates(con, k=None, **f):
    """No words to search for, only filters (a person, a place, a season): their most interesting photos."""
    uuids, M, pos = vectors(con)
    rows = _filter_rows(con, uuids, pos, **f)
    score = _interest_scores(M)
    top = sorted(range(len(uuids)) if rows is None else rows, key=lambda i: -score[i])[:k]
    return [Candidate(uuids[i], float(score[i])) for i in top]


def best_of(con, k=48, **f):
    return ranked_photos(con, best_candidates(con, k, **f))


# Highlights never include photos that look more boring than interesting (interest below 0: ~10% of the library,
# mostly documents, screenshots and ID cards), even when a day has nothing else: better no photo than a passport.
MIN_INTEREST = 0.0
