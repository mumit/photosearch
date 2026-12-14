"""Source verification and live views, on simulated libraries and a headless page."""
import json
from contextlib import closing
from pathlib import Path

import pytest
from PIL import Image

from photosearch import lan, store, stories, watch
from server import Server
from test_browser import CHROME, tour
from test_index import run
from test_rebuild import local_source, run as rebuild  # noqa: F401
from test_visibility import source  # noqa: F401


def test_one_source_check_serves_repeated_status_requests(con, source, monkeypatch):
    run(only_new=True)
    calls = []
    stamp = store.library_stamp

    def counted(library):
        calls.append(library)
        return stamp(library)

    monkeypatch.setattr(store, "library_stamp", counted)
    with closing(Server()) as server:
        ready = server.json("/api/indexing")
        assert ready["source"]["state"] == "verified" and ready["source"]["last_indexed"]
        first_calls = len(calls)
        assert first_calls > 0
        for _ in range(3):
            assert server.json("/api/indexing")["source"] == ready["source"]
        assert len(calls) == first_calls
        run(only_new=True)
        assert server.json("/api/indexing")["generation"] == ready["generation"]


@pytest.mark.parametrize("scoped", [False, True])
def test_opt_in_guest_pause_leaves_local_search_usable_and_resumes_after_verification(con, lib, source, monkeypatch, scoped):
    u = lib["beach0"]
    rid = "story-freshness"
    stories.save_review(dict(id=rid, title="Summer", made_by="you", chapters=[dict(photos=[dict(uuid=u)])]))
    options = {"share_story": rid} if scoped else {}
    monkeypatch.setattr(watch, "VERIFY_EVERY", 0)
    with closing(Server(lan=True, pause_lan_when_stale=True, **options)) as server:
        server.httpd.RequestHandlerClass.local = lambda self: "X-Test-Guest" not in self.headers
        headers = {"X-Test-Guest": "1"}
        code = json.loads(lan.LAN_FILE.read_text())["passcode"]
        status, login, _ = server.post("/login", {"code": code}, headers=headers)
        assert status == 200
        headers["Cookie"] = login["set-cookie"].split(";")[0]
        thumbnail = f"/thumb/{u}.jpg"
        browse = "/api/share" if scoped else "/api/search?q=beach"
        assert server.get(browse, headers=headers)[0] == 503  # old index has no completed source scan
        assert server.get(thumbnail, headers=headers)[0] == 503
        assert server.get("/api/search?q=beach")[0] == 200

        run(only_new=True)
        ready = server.json("/api/indexing")
        assert ready["source"]["state"] == "verified" and ready["lan_policy"] == "pause"
        assert server.get(browse, headers=headers)[0] == 200
        assert server.get(thumbnail, headers=headers)[0] == 200

        with monkeypatch.context() as patch:
            def unplugged(library):
                raise OSError("unavailable source")
            patch.setattr(store, "library_stamp", unplugged)
            stale = server.json("/api/indexing")
            assert stale["stage"] == "ready" and stale["source"]["state"] == "unavailable"
            assert stale["source"]["last_checked"] and stale["generation"] == ready["generation"]
            assert server.get(thumbnail, headers=headers)[0] == 503
            assert server.get(thumbnail)[0] == 200
            if scoped:
                assert server.json("/api/share_status", headers=headers)["paused"]
            else:
                assert server.json("/api/indexing", headers=headers)["guest_paused"]
        assert server.get(thumbnail, headers=headers)[0] == 200

        source.assets[u].hidden = True
        source.db.write_text("hidden on the Mac")
        assert server.json("/api/indexing")["source"]["state"] == "pending"
        assert server.get(thumbnail, headers=headers)[0] == 503
        run(only_new=True)
        updated = server.json("/api/indexing")
        assert updated["source"]["state"] == "verified" and updated["generation"] > ready["generation"]
        assert server.get(thumbnail, headers=headers)[0] == 404
        assert server.get(browse, headers=headers)[0] == 200


@pytest.mark.parametrize("width, height, phone", [(1440, 900, False), (390, 844, True)], ids=["desktop", "phone"])
@pytest.mark.browser
@pytest.mark.skipif(not Path(CHROME).exists(), reason="needs Google Chrome")
def test_first_photos_fill_home_while_typing(con, monkeypatch, width, height, phone):
    con.execute("create table staged as select * from photos")
    con.execute("delete from photos")
    con.commit()
    watch.move("first")
    progress = watch.progress
    calls = 0

    def publish_on_poll(connection):
        nonlocal calls
        calls += 1
        if calls == 2:
            connection.execute("insert into photos select * from staged")
            connection.execute("insert into meta values ('indexed', 'yes')")
            store.bump_generation(connection)
            connection.commit()
            watch.move("done")
        return progress(connection)

    monkeypatch.setattr(watch, "progress", publish_on_poll)
    steps = [
        ("empty Home", "", 0.8),
        ("typing", "if (IX.stage !== 'starting' || document.querySelector('#rediscover img')) throw new Error('expected empty Home'); "
                   "window.sameDocument = true; $('q').focus(); $('q').value = 'beach'; $('q').setSelectionRange(2, 2); indexing()", 1.1),
        ("photos appear", "if (!window.sameDocument || IX.stage !== 'ready' || !document.querySelector('#rediscover img')) "
                          "throw new Error('Home did not fill in place'); "
                          "if (document.activeElement !== $('q') || $('q').value !== 'beach' || $('q').selectionStart !== 2) "
                          "throw new Error('search draft lost its focus or text')", 0),
    ]
    with closing(Server()) as server:
        assert not (errors := tour(f"http://localhost:{server.port}/", width, height, phone, steps=steps)), "\n".join(errors)


@pytest.mark.browser
@pytest.mark.skipif(not Path(CHROME).exists(), reason="needs Google Chrome")
def test_open_results_viewer_and_story_draft_follow_publication(con, lib, local_source, monkeypatch):
    u = lib["beach0"]
    asset = local_source.assets[u]
    asset.persons = ["Freshness subject"]
    run(only_new=True)
    story_id = "story-live"
    fields = stories.own_fields(con, story_id, [u])
    stories.save_review(dict(fields, title="Summer", made_by="you", chapters=[dict(photos=[dict(uuid=u, caption="Beach")])]))
    progress = watch.progress
    calls = 0

    def publish_on_poll(connection):
        nonlocal calls
        calls += 1
        if calls in (2, 3):
            asset.hidden = calls == 2
            local_source.db.write_text(f"updated membership {calls}")
            run(only_new=True)
        elif calls == 4:
            crop = Path(asset.path).with_name("crop.jpg")
            Image.new("RGB", (45, 90), "red").save(crop)
            asset.hasadjustments = True
            asset.path_edited = str(crop)
            run(only_new=True)
        elif calls == 5:
            rebuild()
        return progress(connection)

    monkeypatch.setattr(watch, "progress", publish_on_poll)
    steps = [
        ("open search", "", 0.7),
        ("open viewer", f"const at = $('grid')._list.findIndex(x => x.uuid === '{u}'); "
                        "if (at < 0) throw new Error('test photo absent'); lightbox($('grid')._list, at); window.firstGen = IX.generation", 0.4),
        ("hide photo", "indexing()", 1.6),
        ("removed in place", f"const present = $('grid')._list.some(x => x.uuid === '{u}'); const open = $('lb').classList.contains('on'); "
                             "if (IX.generation <= window.firstGen || open || present) "
                             "throw new Error(`hidden photo: ${IX.generation}/${window.firstGen}, grid ${present}, viewer ${open}`); indexing()", 1.6),
        ("restored in place", f"if (!$('grid')._list.some(x => x.uuid === '{u}')) throw new Error('restored photo not found'); "
                              "window.beforeCrop = IX.generation; indexing()", 1.6),
        ("crop changes media", "if (IX.generation <= window.beforeCrop || !$('grid').querySelector('img')?.src.includes(`generation=${IX.generation}`)) "
                               "throw new Error('crop did not refresh media'); location.hash = 'edit/story-live'", 0.8),
        ("unsubmitted draft", "if ($('edtitle').value !== 'Summer') throw new Error('story not loaded'); "
                              "$('edtitle').focus(); $('edtitle').value = 'Private draft'; window.beforeRebuild = IX.generation; indexing()", 2.5),
        ("draft remains", "if (IX.generation <= window.beforeRebuild || $('edtitle').value !== 'Private draft' || document.activeElement !== $('edtitle')) "
                           "throw new Error('rebuild discarded draft or focus')", 0),
    ]
    with closing(Server()) as server:
        assert not (errors := tour(f"http://localhost:{server.port}/#search/?person=Freshness%20subject", 1440, 900, False,
                                   steps=steps)), "\n".join(errors)


@pytest.mark.browser
@pytest.mark.skipif(not Path(CHROME).exists(), reason="needs Google Chrome")
def test_late_search_does_not_scroll_home():
    steps = [
        ("Home loads", "", 0.8),
        ("search held", "const fetchNow = fetch; const held = new Promise(resolve => window.releaseSearch = resolve); "
                        "window.fetch = async (url, ...args) => { if (String(url).startsWith('/api/search?q=beach')) await held; return fetchNow(url, ...args); }; "
                        "location.hash = 'search/beach'", 0.5),
        ("return to Home", "if ($('status').textContent !== 'searching…') throw new Error('the response was not held'); location.hash = 'home'", 0.5),
        ("scroll while pending", "scrollTo(0,500); window.homeScroll = scrollY; if (!homeScroll) throw new Error('Home did not scroll'); releaseSearch()", 0.5),
        ("unchanged Home", "if (tab !== 'home' || scrollY !== window.homeScroll) throw new Error('late response moved the active page')", 0),
    ]
    with closing(Server()) as server:
        assert not (errors := tour(f"http://localhost:{server.port}/", 1440, 900, False, steps=steps)), "\n".join(errors)
