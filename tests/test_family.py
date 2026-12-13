"""The LAN guest can only browse, search or love current members of one collection."""
import json
import sys
from contextlib import contextmanager
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest

from photosearch import albums, cli, family, lan, stories
from photosearch.config import THUMBS
from server import Server


@pytest.fixture
def guest_server():
    @contextmanager
    def start(lan_enabled=True, **scope):
        srv = Server(lan=lan_enabled, **scope)
        try:
            # Keep network tests deterministic even on an offline Mac and preserve the owner request path.
            srv.httpd.RequestHandlerClass.local = lambda handler: handler.headers.get("X-Test-Guest") is None
            yield srv
        finally:
            srv.close()
    return start


def guest(cookie=None):
    return {"headers": {"X-Test-Guest": "1", "Cookie": cookie}}


def login(srv):
    code = json.loads(lan.LAN_FILE.read_text())["passcode"]
    status, headers, _ = srv.post("/login", dict(code=code), **guest())
    assert status == 200
    return code, headers["set-cookie"].split(";", 1)[0]


def save_story(uuid, made_by="you"):
    stories.save_review(dict(id="story-shared", title="Shared story", made_by=made_by,
                             chapters=[dict(photos=[dict(uuid=uuid, caption="A day at the beach")])]))


def test_story_sign_in_browse_search_and_love(lib, con, guest_server):
    visible, private = lib["beach0"], lib["dog0"]
    save_story(visible)
    con.executemany("insert into texts values(?,?,'')", [(visible, "beach sign"), (private, "dog sign")])
    con.commit()
    with guest_server(share_story="story-shared") as srv:
        assert b"family passcode" in srv.get("/", **guest())[2]
        assert srv.get(f"/photo/{visible}.jpg", **guest())[0] == 401
        assert srv.get("/api/share", **guest())[0] == 401
        code, cookie = login(srv)
        signed = guest(cookie)
        page = srv.get("/", **signed)[2]
        assert b"Search shared photos" in page and b"const SERVER" not in page and code.encode() not in page
        results = srv.json("/api/share", **signed)
        assert results == dict(title="Shared story", more=False,
                               items=[dict(uuid=visible, kind="photo", caption="A day at the beach")])
        for query, expected in [('"dog sign"', []), ('"sign"', [visible]), ("Dog", [visible])]:
            assert [p["uuid"] for p in srv.json("/api/share?" + urlencode(dict(q=query)), **signed)["items"]] == expected
        for path in (f"/thumb/{visible}.jpg", f"/photo/{visible}.jpg"):
            status, headers, _ = srv.get(path, **signed)
            assert status == 200 and headers["cache-control"] == "no-store"
        assert srv.json("/api/pick", dict(uuid=visible, who="Sam"), **signed) == ["Sam"]
        assert srv.json(f"/api/loved?uuid={visible}", **signed) == ["Sam"]
        assert srv.json("/api/pick", dict(uuid=visible, who="Sam", on=False), **signed) == []

        for path in (f"/thumb/{private}.jpg", f"/photo/{private}.jpg", f"/api/loved?uuid={private}"):
            assert srv.get(path, **signed)[0] == 404
        assert srv.post("/api/pick", dict(uuid=private, who="Sam"), **signed)[0] == 404
        for path in ("/api/search?q=dog", f"/api/info?uuid={visible}", f"/api/around?uuid={visible}",
                     "/api/overview", "/api/picks", "/api/stories", "/api/album?id=other", "/api/people",
                     f"/face/{visible}.jpg", f"/frame/{visible}/3.jpg", "/review/story-shared?download=1",
                     "/book/story-shared.pdf", "/calendar/2025.pdf", f"/photo/other/{visible}.jpg", "/js/core.js"):
            assert srv.get(path, **signed)[0] == 403, path
        for path in ("/api/story", "/api/album", "/api/sharp", "/api/eval_score", "/api/album_photos"):
            assert srv.post(path, dict(uuids=[visible]), **signed)[0] == 403, path
        assert srv.get(f"/photo/{private}.jpg")[0] == 200
        assert srv.json("/api/search?q=dog")[0]["uuid"] != visible


def test_story_edit_removal_and_index_removal_revoke_old_urls(lib, con, guest_server):
    before, after = lib["beach0"], lib["dog0"]
    save_story(before)
    with guest_server(share_story="story-shared") as srv:
        signed = guest(login(srv)[1])
        assert srv.get(f"/photo/{before}.jpg", **signed)[0] == 200
        save_story(after)
        assert srv.get(f"/photo/{before}.jpg", **signed)[0] == 404
        assert srv.get(f"/photo/{after}.jpg", **signed)[0] == 200
        con.execute("delete from photos where uuid=?", (after,))
        con.commit()
        assert (THUMBS / f"{after}.jpg").exists()
        assert srv.get(f"/thumb/{after}.jpg", **signed)[0] == 404
        assert srv.get(f"/photo/{after}.jpg", **signed)[0] == 404
        assert srv.post("/api/pick", dict(uuid=after, who="Sam"), **signed)[0] == 404
        assert srv.json("/api/share", **signed)["items"] == []
        assert srv.json("/api/share?q=dog", **signed)["items"] == []
        (stories.REVIEWS / "story-shared.json").unlink()
        assert srv.get("/api/share", **signed)[0] == 404


def test_guest_thumb_follows_published_media_generation(lib, con, guest_server):
    uuid = lib["beach0"]
    save_story(uuid)
    name = f"{uuid}.jpg"
    legacy = THUMBS / name
    old_bytes = legacy.read_bytes()
    new_bytes = (THUMBS / f"{lib['dog0']}.jpg").read_bytes()
    assert new_bytes != old_bytes
    generation = THUMBS.parent / (".index-media-" + "a" * 32)
    new_thumb = generation / "thumbs" / name
    new_thumb.parent.mkdir(parents=True)
    new_thumb.write_bytes(new_bytes)

    with guest_server(share_story="story-shared") as srv:
        signed = guest(login(srv)[1])
        path = f"/thumb/{name}"
        status, _, data = srv.get(path, **signed)
        assert (status, data) == (200, old_bytes)
        con.execute("insert into meta values('media_generation', ?)", (generation.name,))
        con.commit()
        status, _, data = srv.get(path, **signed)
        assert (status, data) == (200, new_bytes)
        assert legacy.read_bytes() == old_bytes
        new_thumb.unlink()
        assert srv.get(path, **signed)[0] == 404


def test_smart_album_uses_current_membership(lib, con, guest_server):
    before, after = lib["beach0"], lib["dog0"]
    body = dict(name="Family favourites", filters=dict(person="Sam"))
    aid = albums.save_album(con, body)["id"]
    with guest_server(share_album=aid) as srv:
        signed = guest(login(srv)[1])
        assert srv.get(f"/thumb/{before}.jpg", **signed)[0] == 200
        assert srv.get(f"/thumb/{after}.jpg", **signed)[0] == 404
        srv.json("/api/album", dict(body, id=aid, pinned=[after], removed=[before]))
        assert srv.get(f"/thumb/{before}.jpg", **signed)[0] == 404
        assert srv.get(f"/thumb/{after}.jpg", **signed)[0] == 200
        srv.json("/api/album_delete", dict(id=aid))
        assert srv.get(f"/photo/{after}.jpg", **signed)[0] == 404


def test_smart_album_defers_membership_and_denies_access_if_it_cannot_rank(lib, con, monkeypatch, guest_server):
    aid = albums.save_album(con, dict(name="Family favourites", q="beach"))["id"]
    calls = []
    def broken(con, album):
        calls.append(album["id"])
        raise OSError("model unavailable")

    monkeypatch.setattr(albums, "album_members", broken)
    with guest_server(share_album=aid) as srv:
        assert calls == []
        signed = guest(login(srv)[1])
        assert srv.get("/api/share", **signed)[0] == 404
        assert calls == [aid]
        assert srv.get(f"/thumb/{lib['beach0']}.jpg", **signed)[0] == 404


def test_native_album_uses_bound_library_uuid_and_live_membership(lib, con, tmp_path, monkeypatch, guest_server, capsys):
    library = tmp_path / "Family.photoslibrary"
    db = library / "database" / "Photos.sqlite"
    db.parent.mkdir(parents=True)
    db.write_bytes(b"synthetic source stamp")
    con.execute("insert into meta values('library', ?)", (str(library),))
    con.commit()
    photo = lambda key, hidden=False: SimpleNamespace(uuid=lib[key], hidden=hidden, intrash=False)
    target = SimpleNamespace(uuid="10000000-0000-0000-0000-000000000000", title="Summer", folder_names=["Family"],
                             photos=[photo("beach0"), photo("beach1", hidden=True)])
    other = SimpleNamespace(uuid="20000000-0000-0000-0000-000000000000", title="Summer", folder_names=["Other"],
                            photos=[photo("dog0")])
    reads = []
    def photos_db(source):
        reads.append(source)
        assert source == str(library)
        return SimpleNamespace(album_info=[target, other])

    monkeypatch.setattr(family, "photos_db", photos_db)
    monkeypatch.setattr(sys, "argv", ["photosearch", "library", "--albums"])
    cli.main()
    listing = capsys.readouterr().out
    assert f"{target.uuid}  Family / Summer" in listing and f"{other.uuid}  Other / Summer" in listing
    with guest_server(share_photos_album=target.uuid) as srv:
        signed = guest(login(srv)[1])
        assert [p["uuid"] for p in srv.json("/api/share", **signed)["items"]] == [lib["beach0"]]
        assert srv.get(f"/photo/{lib['beach0']}.jpg", **signed)[0] == 200
        assert srv.get(f"/photo/{lib['dog0']}.jpg", **signed)[0] == 404
        assert srv.get(f"/thumb/{lib['beach1']}.jpg", **signed)[0] == 404
        assert reads == [str(library)] * 2  # listing plus startup, no Photos database reload per image
        target.photos = [photo("snow0")]
        db.write_bytes(b"a new revision of the database")
        assert srv.get(f"/photo/{lib['beach0']}.jpg", **signed)[0] == 404
        assert srv.get(f"/photo/{lib['snow0']}.jpg", **signed)[0] == 200
        db.unlink()
        assert srv.get(f"/photo/{lib['snow0']}.jpg", **signed)[0] == 404


def test_invalid_scope_never_starts_lan(lib, guest_server):
    save_story(lib["beach0"], made_by="auto")
    with pytest.raises(LookupError, match="unavailable"), guest_server(share_story="story-shared"):
        pytest.fail("an automatic story is not a reviewed share")
    with pytest.raises(LookupError, match="select one"), guest_server(False, share_story="story-shared"):
        pytest.fail("a share must require explicit LAN access")
    assert not lan.LAN_FILE.exists()


def test_changing_scope_revokes_passcodes_and_cookies(lib, guest_server):
    save_story(lib["beach0"])
    with guest_server() as unrestricted:
        old_code, unrestricted_cookie = login(unrestricted)
        assert unrestricted.get("/api/people", **guest(unrestricted_cookie))[0] == 200
        with guest_server(share_story="story-shared") as scoped:
            assert scoped.get("/api/share", **guest(unrestricted_cookie))[0] == 401
            assert unrestricted.get("/api/people", **guest(unrestricted_cookie))[0] == 401
            assert scoped.post("/login", dict(code=old_code), **guest())[0] == 403
            scoped_code, scoped_cookie = login(scoped)
            assert scoped.get("/api/share", **guest(scoped_cookie))[0] == 200
        with guest_server(share_story="story-shared") as same_scope:
            assert same_scope.get("/api/share", **guest(scoped_cookie))[0] == 200
        with guest_server() as back_to_full:
            assert back_to_full.get("/api/people", **guest(scoped_cookie))[0] == 401
            assert back_to_full.post("/login", dict(code=scoped_code), **guest())[0] == 403
