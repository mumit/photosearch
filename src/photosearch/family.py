"""Membership and browsing for one collection shared with LAN guests."""
import hashlib, hmac, re, secrets
from threading import Lock

from . import albums, folders, startup, stories
from .lan import album_grant
from .search import search
from .store import db, index_library, indexed, indexed_ids, library_stamp, photo_info, photos_db, visible_asset

UUID = re.compile(r"[0-9A-F]{8}(?:-[0-9A-F]{4}){3}-[0-9A-F]{12}", re.I | re.ASCII)
PAGE_SIZE = 48


def photos_albums(library):
    if not library or folders.is_folder(library):
        raise LookupError("an indexed Apple Photos library is needed to share or list Photos albums")
    return photos_db(library).album_info


def fixed_members(con, album, ids):
    visible = indexed_ids(con, ids) - set(album.get("removed", []))
    return [u for u in ids if u in visible]


def album_share_preview(con, aid, view, offset):
    album = albums.load_album(aid)
    mode, snapshot = album_grant(aid, album.get("collection_id"))
    matches = albums.album_members(con, album)
    current = fixed_members(con, album, snapshot) if mode == "fixed" else matches if mode == "live" else []
    current_ids, match_ids = set(current), set(matches)
    added = [u for u in matches if u not in current_ids]
    removed = [u for u in current if u not in match_ids]
    lists = dict(candidate=matches, current=current, added=added, removed=removed)
    if view not in lists or offset < 0:
        raise ValueError("invalid share preview")
    ids = lists[view][offset:offset + PAGE_SIZE]
    info = photo_info(con, ids)
    return dict(mode=mode, totals={name: len(items) for name, items in lists.items()},
                items=[info[u] for u in ids if u in info], more=offset + PAGE_SIZE < len(lists[view]))


class FamilyShare:
    def __init__(self, kind, collection_id, *, fixed_album=False):
        if kind == "album" and not re.fullmatch(r"[a-z0-9-]{1,60}", collection_id):
            raise LookupError("use a saved Photosearch album ID")
        if kind == "story" and not stories.STORY_ID.fullmatch(collection_id):
            raise LookupError("use a saved story ID")
        if kind == "photos-album" and not UUID.fullmatch(collection_id):
            raise LookupError("use an Apple Photos album UUID from `photosearch library --albums`")
        self.kind, self.id = kind, collection_id.upper() if kind == "photos-album" else collection_id
        self.con, self.lock = db(), Lock()
        self.library = index_library(self.con)
        self.identity = None
        self.fixed_album = fixed_album
        self.fixed = None
        self.revision = self.cached = None
        self.browser_key = secrets.token_bytes(32)

    def close(self):
        with self.lock:
            self.con.close()

    def validate(self):
        """Bind this server to the collection selected at startup."""
        try:
            if self.kind == "photos-album":
                self.identity = self.library
                return self.collection()[0]
            if self.kind == "story":
                review = stories.share_review(self.id)
                self.identity = review["collection_id"]
                return self.collection()[0]
            album = albums.album_with_identity(self.id)
            self.identity = album["collection_id"]
            title = album["name"]
            if isinstance(title, str) and title.strip():
                return title
        except (LookupError, OSError, ValueError, TypeError, AttributeError) as ex:
            raise LookupError("the shared collection is unavailable") from ex
        raise LookupError("the shared smart album needs a name")

    def saved_collection(self):
        saved = albums.load_album(self.id) if self.kind == "album" else stories.saved_review(self.id)
        if not saved or saved.get("collection_id") != self.identity:
            raise LookupError("the shared collection has changed")
        return saved

    def require_current(self):
        """Check that guests can still sign in to this grant without ranking an album."""
        try:
            if self.kind == "photos-album":
                self.collection()
            else:
                self.saved_collection()
        except (LookupError, OSError, ValueError, TypeError, AttributeError) as ex:
            raise LookupError("the shared collection is unavailable") from ex

    def source_revision(self):
        if self.kind == "photos-album":
            if not self.library or folders.is_folder(self.library) or index_library(self.con) != self.library:
                raise LookupError("an indexed Apple Photos library is needed to share a Photos album")
            return library_stamp(self.library)
        directory = albums.ALBUMS if self.kind == "album" else stories.REVIEWS
        st = (directory / f"{self.id}.json").stat()
        file = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
        # data_version is relative to a single connection. A smart album can change when the index changes.
        version = self.con.execute("pragma data_version").fetchone()[0] if self.kind == "album" else None
        return file, version

    def browser_revision(self):
        """An opaque change signal without ranking an album or revealing local source metadata."""
        try:
            if self.kind == "photos-album":
                self.collection()
                with self.lock:
                    stamp = self.revision
            else:
                with self.lock:
                    stamp, _ = self.source_revision()
                    self.saved_collection()
        except (LookupError, OSError, ValueError, TypeError, AttributeError) as ex:
            raise LookupError("the shared collection is unavailable") from ex
        # The index generation is reported separately. Changes such as a new Love don't reset the page.
        return hmac.new(self.browser_key, repr(stamp).encode(), hashlib.sha256).hexdigest()

    def load(self):
        if self.kind == "album":
            album = self.saved_collection()
            ids = (fixed_members(self.con, album, self.fixed) if self.fixed_album
                   else albums.album_members(self.con, album))
            return album["name"], dict.fromkeys(ids, "")
        if self.kind == "story":
            review = self.saved_collection()
            return review["title"], {p["uuid"]: p.get("caption", "") for c in review["chapters"] for p in c["photos"]}
        album = next((a for a in photos_albums(self.library) if a.uuid.upper() == self.id), None)
        if album is None:
            raise LookupError("Apple Photos album not found in this index's library")
        return album.title, dict.fromkeys((p.uuid for p in album.photos if visible_asset(p)), "")

    def capture(self):
        """Take the grant's initial snapshot of the current album."""
        with self.lock, self.con:
            self.con.execute("begin")
            ids = albums.album_members(self.con, self.saved_collection())
            self.saved_collection()  # a new collection cannot inherit an in-flight grant
            return ids

    def collection(self):
        if self.fixed_album and self.fixed is None:
            startup.require()
            raise startup.Unavailable("The shared selection is unavailable. Ask the owner to check Photosearch.")
        with self.lock:
            try:
                revision = self.source_revision()
                if self.revision != revision:
                    collection = self.load()
                    if self.source_revision() != revision:
                        raise LookupError("the shared collection is being updated")
                    self.cached, self.revision = collection, revision
            except Exception as ex:
                # A failed read can never fall back to membership from a previous snapshot.
                self.cached = self.revision = None
                raise LookupError("the shared collection is unavailable") from ex
            return self.cached

    def require_member(self, con, uuid):
        if not UUID.fullmatch(uuid) or uuid not in self.collection()[1] or not indexed(con, uuid):
            raise LookupError("no longer shared")

    def browse(self, con, query, offset):
        title, collection = self.collection()
        # Even a saved story can still name an asset removed from the index while it was open.
        visible = indexed_ids(con, collection)
        if query and visible:
            hits = search(con, query, k=min(offset + PAGE_SIZE + 1, len(visible)), only=visible)
            hits = [item for item in hits if item["uuid"] in visible][offset:]
        else:
            ids = [u for u in collection if u in visible][offset:offset + PAGE_SIZE + 1]
            info = photo_info(con, ids)
            hits = [info[u] for u in ids if u in info]
        items = [dict(uuid=p["uuid"], kind=p["kind"], caption=collection[p["uuid"]]) for p in hits[:PAGE_SIZE]]
        if self.collection() != (title, collection) or len(indexed_ids(con, [p["uuid"] for p in items])) != len(items):
            raise LookupError("the shared collection changed while browsing")
        return dict(title=title, items=items, more=len(hits) > PAGE_SIZE)
