"""The LAN guest can only browse, search or love current members of one collection."""
import json
import sys
from contextlib import contextmanager
from threading import Event
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest

from photosearch import albums, cli, family, lan, server, smartbox, stories
from photosearch.config import THUMBS
from photosearch.shared import write_json
from library import axis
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
        assert b"Refine results" not in page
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
        for path in ("/api/story", "/api/album", "/api/sharp", "/api/eval_score", "/api/album_photos", "/api/refine"):
            assert srv.post(path, dict(uuids=[visible]), **signed)[0] == 403, path
        assert srv.get(f"/photo/{private}.jpg")[0] == 200
        assert srv.json("/api/search?q=dog")[0]["uuid"] != visible


def test_full_library_refinement_requires_a_signed_in_guest(lib, guest_server):
    body = dict(search=dict(q="beach"), generation=0, more=[lib["beach0"]])
    with guest_server() as srv:
        assert srv.post("/api/refine", body, **guest())[0] == 401
        signed = guest(login(srv)[1])
        assert b'id="rrefine"' in srv.get("/", **signed)[2]
        assert srv.json("/api/refine", body, **signed)


def test_full_library_guest_sees_album_photos_and_uses_local_search_only(lib, con, monkeypatch, guest_server):
    aid = albums.save_album(con, dict(name="Beaches", q="beach", filters=dict(person="Sam"),
                                      pinned=[lib["beach0"]], removed=[lib["dog0"]]))["id"]
    a = albums.load_album(aid)
    write_json(albums.ALBUMS / f"{aid}.json", dict(a, photos_album=dict(name="Owner's Photos album")))

    def unexpected(*args, **kwargs):
        pytest.fail("a guest tried to use a provider or fetch a Photos original")

    monkeypatch.setattr(smartbox, "jev_key", lambda: "test-key")
    monkeypatch.setattr(server, "check", unexpected)
    monkeypatch.setattr(server.Fetcher, "add", unexpected)
    monkeypatch.setattr(server.photos_app, "fetch_in_subprocess", unexpected)
    with guest_server() as srv:
        signed = guest(login(srv)[1])
        assert srv.get("/api/search?q=beach&check=1&local_only=0", **signed)[0] == 200
        assert not srv.json("/api/parse?q=beach&local_only=0", **signed)["jev"]
        view = srv.json(f"/api/album?id={aid}", **signed)
        assert view["album"] == dict(id=aid, name="Beaches") and view["photos"]
        assert set(srv.json("/api/albums", **signed)[0]) == {"id", "name", "n", "cover"}
        assert srv.get("/review/2025", **signed)[0] == 200
        for path in ("/api/lan_pairing", "/api/open", "/api/sharp", "/api/review_sharp", "/api/story", "/api/album",
                     "/review/2025?download=1", "/book/2025.pdf", "/calendar/2026.pdf"):
            assert srv.post(path, {}, **signed)[0] == 403, path


def test_guest_access_is_bound_to_the_session_and_story(lib, guest_server):
    stories.save_review(dict(id="story-shared", title="Shared story", made_by="you",
                             chapters=[dict(title="One day", photos=[dict(uuid=lib["beach0"], caption="A day at the beach")])]))
    path = "/api/guest_access"
    story_path = path + "?story=story-shared"
    with guest_server() as srv:
        code, cookie = login(srv)
        signed = guest(cookie)
        status, _, app = srv.get("/", **signed)
        assert status == 200
        app_data = json.loads(app.split(b"const SERVER = ", 1)[1].split(b";</script>", 1)[0])
        status, _, story = srv.get("/review/story-shared", **signed)
        assert status == 200
        story_data = json.loads(story.split(b'type="application/json">', 1)[1].split(b"</script>", 1)[0])
        app_signed = guest(cookie)
        app_signed["headers"]["X-Photosearch-View"] = app_data["guest_view"]
        story_signed = guest(cookie)
        story_signed["headers"]["X-Photosearch-View"] = story_data["guest_view"]

        assert srv.get(path, **guest())[0] == 401
        assert srv.get(path, **signed)[0] == 403
        assert srv.get(story_path, **app_signed)[0] == 403
        assert srv.json(path, **app_signed) is True
        assert srv.json(story_path, **story_signed) is True
        assert srv.get(path, **app_signed)[1]["cache-control"] == "no-store"
        assert cookie.split("=", 1)[1].encode() not in app + story

        stories.save_review(dict(stories.saved_review("story-shared"), private=True))
        status, _, denied = srv.get(story_path, **story_signed)
        assert status == 404 and b"A day at the beach" not in denied
        assert srv.get("/review/story-shared", **signed)[0] == 404
        assert srv.json(path, **app_signed) is True

        status, headers, _ = srv.post("/login", dict(code=code), **signed)
        assert status == 200
        assert srv.get(path, **app_signed)[0] == 401
        app_signed["headers"]["Cookie"] = headers["set-cookie"].split(";", 1)[0]
        assert srv.get(path, **app_signed)[0] == 403

def test_guest_access_checks_legacy_story_and_verification_pause(lib, guest_server, monkeypatch):
    from photosearch import watch

    write_json(stories.review_path("2025"),
               dict(title="Old story", made_by="you", chapters=[dict(title="One day", photos=[dict(uuid=lib["beach0"])])]))
    source = {"state": "verified"}
    monkeypatch.setattr(watch, "library_status", lambda con: (source, {}))
    with guest_server(pause_lan_when_stale=True) as srv:
        signed = guest(login(srv)[1])
        status, _, page = srv.get("/review/2025", **signed)
        assert status == 200
        data = json.loads(page.split(b'type="application/json">', 1)[1].split(b"</script>", 1)[0])
        signed["headers"]["X-Photosearch-View"] = data["guest_view"]
        assert srv.json("/api/guest_access?story=2025", **signed) is True
        source["state"] = "pending"
        assert srv.json("/api/guest_access?story=2025", **signed) == "paused"
        source["state"] = "verified"
        stories.review_path("2025").unlink()
        assert srv.get("/api/guest_access?story=2025", **signed)[0] == 403

    save_story(lib["beach0"])
    with guest_server(share_story="story-shared") as srv:
        signed["headers"]["Cookie"] = login(srv)[1]
        assert srv.get("/api/guest_access?story=2025", **signed)[0] == 403


def test_story_edit_removal_and_index_removal_revoke_old_urls(lib, con, guest_server):
    before, after = lib["beach0"], lib["dog0"]
    save_story(before)
    with guest_server(share_story="story-shared") as srv:
        signed = guest(login(srv)[1])
        revision = srv.json("/api/share_status", **signed)["revision"]
        srv.json("/api/pick", dict(uuid=before, who="Sam"), **signed)
        assert srv.json("/api/share_status", **signed)["revision"] == revision
        assert srv.get(f"/photo/{before}.jpg", **signed)[0] == 200
        save_story(after)
        assert srv.json("/api/share_status", **signed)["revision"] != revision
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
        assert srv.get("/api/share_status", **signed)[0] == 404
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
    with guest_server(share_album=aid, include_new_matches=True) as srv:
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
    with guest_server(share_album=aid, include_new_matches=True) as srv:
        assert calls == []
        signed = guest(login(srv)[1])
        assert srv.get("/api/share", **signed)[0] == 404
        assert calls == [aid]
        assert srv.get(f"/thumb/{lib['beach0']}.jpg", **signed)[0] == 404


@pytest.mark.parametrize("kind", ["album", "story"])
def test_share_follows_one_creation_across_edits_and_restarts(lib, con, guest_server, kind):
    before, after = lib["beach0"], lib["dog0"]
    if kind == "album":
        body = dict(name="Family favourites", filters=dict(person="Sam"))
        old = albums.save_album(con, body)
        aid = old["id"]
        scope = dict(share_album=aid)
        save = lambda uuid: albums.save_album(con, dict(body, pinned=[uuid], removed=[before]))
        edit = lambda: albums.save_album(con, dict(body, id=aid, name="Family weekends"))
        delete = lambda: albums.delete_album(aid)
        load = lambda: albums.load_album(aid)
    else:
        scope = dict(share_story="story-shared")
        save_story(before)
        save = save_story
        edit = lambda: stories.save_review(dict(load(), title="Family weekends"))
        delete = lambda: (stories.REVIEWS / "story-shared.json").unlink()
        load = lambda: stories.saved_review("story-shared")
    original_id = load()["collection_id"]
    thumb = f"/thumb/{before}.jpg"
    new_thumb = f"/thumb/{after}.jpg"

    with guest_server(**scope) as srv:
        code, cookie = login(srv)
        signed = guest(cookie)
        assert srv.get(thumb, **signed)[1]["cache-control"] == "no-store"
        edit()
        assert load()["collection_id"] == original_id
        assert srv.json("/api/share", **signed)["title"] == "Family weekends"
    with guest_server(**scope) as srv:
        assert srv.get(thumb, **signed)[0] == 200
        delete()
        assert srv.get(thumb, **signed)[0] == 404
        save(after)
        assert load()["collection_id"] != original_id
        for path in (thumb, new_thumb, "/api/share"):
            assert srv.get(path, **signed)[0] == 404
        assert srv.post("/login", dict(code=code), **guest())[0] == 403
    with guest_server(**scope) as srv:
        for path in (thumb, new_thumb, "/api/share"):
            assert srv.get(path, **signed)[0] == 401
        assert srv.post("/login", dict(code=code), **guest())[0] == 403
        new_code, new_cookie = login(srv)
        assert new_code != code
        assert srv.get(thumb, **guest(new_cookie))[0] == 404
        assert srv.get(new_thumb, **guest(new_cookie))[0] == 200


@pytest.mark.parametrize("kind", ["album", "story"])
def test_selecting_a_legacy_share_rotates_credentials(lib, con, guest_server, kind):
    if kind == "album":
        aid = albums.save_album(con, dict(name="Sea", q="beach", n=3))["id"]
        path = albums.ALBUMS / f"{aid}.json"
        scope = dict(share_album=aid)
    else:
        aid = "story-shared"
        save_story(lib["beach0"])
        path = stories.REVIEWS / f"{aid}.json"
        scope = dict(share_story=aid)
    content = json.loads(path.read_text())
    del content["collection_id"]
    write_json(path, content)
    write_json(lan.LAN_FILE, dict(scope=[kind, aid], passcode="maple-river-42", sessions=["previous"],
                                  generation="previous"))

    with guest_server(**scope) as srv:
        assert json.loads(path.read_text())["collection_id"]
        assert srv.get("/api/share", **guest("ps_session=previous"))[0] == 401
        assert srv.post("/login", dict(code="maple-river-42"), **guest())[0] == 403
        assert srv.json("/api/share", **guest(login(srv)[1]))["items"]


def test_replacing_a_review_with_an_agent_revokes_its_grant(lib, con, guest_server, monkeypatch):
    from photosearch import mcp_server

    save_story(lib["beach0"])
    monkeypatch.setattr(mcp_server, "con", con)
    with guest_server(share_story="story-shared") as srv:
        code, cookie = login(srv)
        replacement = [dict(title="New chapter", photos=[dict(uuid=lib["dog0"], caption="A dog")])]
        mcp_server.save_story("story-shared", "New story", "", replacement, replace=True)
        assert srv.get("/api/share", **guest(cookie))[0] == 404
        assert srv.get(f"/thumb/{lib['dog0']}.jpg", **guest(cookie))[0] == 404
        assert srv.post("/login", dict(code=code), **guest())[0] == 403


def test_pending_semantic_album_does_not_admit_future_candidates(lib, con, guest_server):
    body = dict(name="Next beach trip", q="beach", filters=dict(after="2100-01-01"), n=1)
    aid = albums.save_album(con, body)["id"]
    assert albums.load_album(aid)["threshold"] is None
    with guest_server(share_album=aid) as srv:
        signed = guest(login(srv)[1])
        assert srv.json("/api/share", **signed)["items"] == []
        candidates = [lib[key] for key in ("beach0", "dog0", "snow0")]
        con.executemany("update photos set date='2100-01-02' where uuid=?", [(uuid,) for uuid in candidates])
        con.commit()
        assert len(albums.album_rank(con, albums.load_album(aid))) == len(candidates)
        assert srv.json("/api/album?id=" + aid)["photos"] == []
        assert srv.json("/api/share", **signed)["items"] == []
        for uuid in candidates:
            assert srv.get(f"/thumb/{uuid}.jpg", **signed)[0] == 404

        renamed = srv.json("/api/album", dict(body, id=aid, name="Next holiday"))
        assert renamed["n"] == 0 and renamed["threshold"] is None
        reviewed = srv.json("/api/album", dict(body, id=aid, confirm_matches=True))
        assert reviewed["n"] == 1
        assert srv.json("/api/share", **signed)["items"] == []  # the fixed grant is still empty


def test_fixed_album_share_survives_restart_and_previews_live_diff(lib, con, guest_server):
    selected, new = lib["beach0"], lib["dog0"]
    body = dict(name="Holiday", filters=dict(after="2100-01-01"))
    con.execute("update photos set date='2100-01-02' where uuid=?", (selected,))
    con.commit()
    aid = albums.save_album(con, body)["id"]
    preview = f"/api/album_share_preview?id={aid}"
    path = f"/thumb/{selected}.jpg"
    scope = dict(share_album=aid)

    with guest_server(**scope) as srv:
        code, cookie = login(srv)
        signed = guest(cookie)
        assert srv.get(preview, **signed)[0] == 403
        assert srv.get(path, **signed)[0] == 200
        assert [p["uuid"] for p in srv.json(preview + "&view=current")["items"]] == [selected]
        con.execute("update photos set date='2100-01-02' where uuid=?", (new,))
        con.execute("update photos set date='2000-01-02' where uuid=?", (selected,))
        con.commit()
        diff = srv.json(preview + "&view=added")
        assert diff["totals"] == dict(candidate=1, current=1, added=1, removed=1)
        assert [p["uuid"] for p in diff["items"]] == [new]
        removed = srv.json(preview + "&view=removed")
        assert [p["uuid"] for p in removed["items"]] == [selected]
        assert [p["uuid"] for p in srv.json("/api/share", **signed)["items"]] == [selected]
    with guest_server(**scope) as srv:
        assert srv.get(path, **signed)[0] == 200
        con.execute("delete from photos where uuid=?", (selected,))
        con.commit()
        assert srv.get(path, **signed)[0] == 404
    with guest_server(**scope, include_new_matches=True) as srv:
        assert srv.post("/login", dict(code=code), **guest())[0] == 403
        assert [p["uuid"] for p in srv.json("/api/share", **guest(login(srv)[1]))["items"]] == [new]


def test_fixed_selection_honors_explicit_removal_and_refresh(lib, con, guest_server):
    selected, other = lib["beach0"], lib["dog0"]
    body = dict(name="Holiday", filters=dict(after="2100-01-01"))
    con.executemany("update photos set date='2100-01-02' where uuid=?", [(selected,), (other,)])
    con.commit()
    aid = albums.save_album(con, body)["id"]
    scope = dict(share_album=aid)
    with guest_server(**scope) as srv:
        code, cookie = login(srv)
        signed = guest(cookie)
        assert len(srv.json("/api/share", **signed)["items"]) == 2
        srv.json("/api/album", dict(body, id=aid, removed=[selected]))
        assert srv.get(f"/thumb/{selected}.jpg", **signed)[0] == 404
        assert [p["uuid"] for p in srv.json("/api/share", **signed)["items"]] == [other]
    with guest_server(**scope, refresh_share=True) as srv:
        assert srv.get("/api/share", **signed)[0] == 401
        assert srv.post("/login", dict(code=code), **guest())[0] == 403
        assert json.loads(lan.LAN_FILE.read_text())["members"] == [other]


def test_fixed_grant_waits_for_snapshot_without_blocking_owner_startup(lib, con, monkeypatch, guest_server):
    aid = albums.save_album(con, dict(name="Holiday", q="beach", n=4))["id"]
    started, release = Event(), Event()
    evaluate = albums.album_members

    def delayed(*args):
        started.set()
        assert release.wait(5)
        return evaluate(*args)

    monkeypatch.setattr(albums, "album_members", delayed)
    with guest_server(share_album=aid, wait=False) as srv:
        try:
            assert started.wait(5)
            signed = guest(login(srv)[1])
            assert srv.json("/api/startup")["stage"] == "labels"
            assert srv.get("/api/share", **signed)[0] == 503
            assert srv.get(f"/thumb/{lib['beach0']}.jpg", **signed)[0] == 503
            assert json.loads(lan.LAN_FILE.read_text())["members"] is None
        finally:
            release.set()
        srv.wait_for_startup("ready")
        assert srv.json("/api/share", **signed)["items"]


def test_failed_fixed_capture_leaves_owner_search_ready(lib, con, monkeypatch, guest_server):
    aid = albums.save_album(con, dict(name="Holiday", q="beach", n=4))["id"]

    def broken(*args):
        raise LookupError("the album changed")

    monkeypatch.setattr(albums, "album_members", broken)
    with guest_server(share_album=aid) as srv:
        assert srv.json("/api/startup")["stage"] == "ready"
        assert b"the album changed" in srv.get("/")[2]
        assert srv.json("/api/search?q=beach")
        assert srv.get("/api/share", **guest(login(srv)[1]))[0] == 503


@pytest.mark.parametrize("case", ["quotes", "exclude", "video"])
def test_saved_album_uses_search_matches_in_preview_and_guest_view(lib, con, guest_server, case):
    options = {}
    if case == "quotes":
        con.execute("insert into texts values(?, 'OnlyHere', '')", (lib["beach0"],))
        query, leading = '"OnlyHere"', lib["beach0"]
    elif case == "video":
        con.execute("update photos set vec=? where uuid=?", (axis("snow").tobytes(), lib["video"]))
        con.execute("insert into clips values(?, 'frame', 6, ?)", (lib["video"], axis("dog").tobytes()))
        options = dict(kind="video")
        query, leading = "dog", lib["video"]
    else:
        options = dict(exclude="dog")
        query, leading = "beach dog", None
    con.commit()

    with guest_server(False) as owner:
        search = owner.json("/api/search?" + urlencode(dict(q=query, **options)))
        kwargs = dict(exclude=options["exclude"]) if "exclude" in options else dict(filters=options)
        body = dict(name="Test criteria", q=query, n=7 if case == "exclude" else 1, **kwargs)
        preview = owner.json("/api/album_preview", body)
        assert [(p["uuid"], p["score"]) for p in preview["ranked"][:len(search)]] == [
            (p["uuid"], p["score"]) for p in search]
        if leading:
            assert search[0]["uuid"] == leading
        if case == "quotes":
            assert [p["uuid"] for p in preview["ranked"]] == [leading]
        saved = owner.json("/api/album", body)
        threshold = saved["threshold"]
        expected = [p["uuid"] for p in preview["ranked"] if threshold is None or p["score"] >= threshold]
        reopened = owner.json("/api/album?id=" + saved["id"])
        assert [p["uuid"] for p in reopened["photos"]] == expected
        if case == "video":
            assert search[0]["at"] == preview["ranked"][0]["at"] == reopened["photos"][0]["at"] == 6
    with guest_server(share_album=saved["id"]) as srv:
        assert [p["uuid"] for p in srv.json("/api/share", **guest(login(srv)[1]))["items"]] == expected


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
