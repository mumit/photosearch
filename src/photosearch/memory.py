"""Private preferences for photos Photosearch offers on its own."""
import json
import unicodedata
from datetime import date
from threading import Lock
from uuid import uuid4

from .config import DATA
from .shared import updating
from .store import indexed, library_stamp, photo_info

PREFERENCES = DATA / "memory.json"
_cache_lock = Lock()
_cached = None, frozenset()


def preferences():
    try:
        return json.loads(PREFERENCES.read_text())
    except FileNotFoundError:
        return {}


def status(owner=False):
    p = preferences()
    out = dict(revision=p.get("revision", ""))
    if owner:
        out["quiet"] = p.get("quiet", False)
    return out


def _fold(text):
    return unicodedata.normalize("NFKC", " ".join(text.split())).casefold()


def rule_list(con):
    p = preferences()
    rows = p.get("rules", [])
    info = photo_info(con, [r["value"] for r in rows if r["kind"] == "photo"])
    for r in rows:
        if r["kind"] == "photo":
            photo = info.get(r["value"], {})
            r["label"] = ", ".join(x for x in (photo.get("date"), photo.get("place")) if x) or "Photo unavailable"
    return dict(rules=rows, quiet=p.get("quiet", False), revision=p.get("revision", ""))


def _new_rule(con, body):
    kind = body.get("kind")
    if kind == "date":
        try:
            start, end = (date.fromisoformat(body[k]).isoformat() for k in ("start", "end"))
        except (KeyError, TypeError, ValueError):
            raise ValueError("Choose a start and end date.") from None
        if start > end:
            raise ValueError("The end date must be on or after the start.")
        return dict(kind=kind, start=start, end=end)
    value = " ".join(str(body.get("value") or "").split())
    if kind == "photo":
        if not indexed(con, value):
            raise ValueError("Choose a photo from this index.")
    elif kind not in ("person", "place") or not value or len(value) > 260:
        raise ValueError("Choose a photo, person, place or date range.")
    return dict(kind=kind, value=value)


def change(con, body):
    action = body.get("action")
    rule = _new_rule(con, body) if action == "add" else None
    if action not in ("add", "remove", "quiet") or (action == "quiet" and type(body.get("quiet")) is not bool):
        raise ValueError("Choose a memory preference to change.")
    with updating(PREFERENCES) as p:
        rules = p.setdefault("rules", [])
        if action == "quiet" and p.get("quiet", False) != body["quiet"]:
            p["quiet"] = body["quiet"]
            p["revision"] = uuid4().hex
        if action == "remove":
            left = [r for r in rules if r["id"] != body.get("id")]
            if len(left) != len(rules):
                p["rules"] = left
                p["revision"] = uuid4().hex
        if rule and not any(_rule_key(r) == _rule_key(rule) for r in rules):
            rules.append(dict(rule, id=uuid4().hex))
            p["revision"] = uuid4().hex
    return rule_list(con)


def _rule_key(rule):
    kind = rule["kind"]
    if kind == "date":
        return kind, rule["start"], rule["end"]
    value = rule["value"]
    return kind, value if kind == "photo" else _fold(value)


def _muted_rows(con, rules):
    keys = [_rule_key(r) for r in rules]
    direct = {key[1] for key in keys if key[0] == "photo"}
    people = {key[1] for key in keys if key[0] == "person"}
    places = {key[1] for key in keys if key[0] == "place"}
    dates = [(key[1], key[2]) for key in keys if key[0] == "date"]
    if people or places or dates:
        for uuid, names, place, taken in con.execute("select uuid, persons, place, date from photos"):
            if ((people and any(_fold(name) in people for name in json.loads(names or "[]")))
                    or (places and place and (_fold(place) in places or _fold(place.split(",", 1)[0]) in places))
                    or (taken and any(start <= taken[:10] <= end for start, end in dates))):
                direct.add(uuid)
    return direct


def _stamp(con):
    # data_version is local to one connection, while requests use a connection per thread.
    # The database and WAL stamps cover commits by any of them, without scanning photo metadata.
    path = con.execute("pragma database_list").fetchone()[2]
    if con.in_transaction or not path:
        return None
    try:
        return library_stamp(path)
    except OSError:
        return None


def muted(con):
    """IDs excluded from automatic recommendations, shared by the server's request threads."""
    global _cached
    p = preferences()
    rules = p.get("rules", [])
    if not rules:
        return frozenset()
    if all(r["kind"] == "photo" for r in rules):
        return frozenset(r["value"] for r in rules)
    stamp = _stamp(con)
    if stamp is None:
        return frozenset(_muted_rows(con, rules))
    key = stamp, p.get("revision")
    with _cache_lock:
        if _cached[0] == key:
            return _cached[1]
        result = frozenset(_muted_rows(con, rules))
        if _stamp(con) == stamp:
            _cached = key, result
        return result
