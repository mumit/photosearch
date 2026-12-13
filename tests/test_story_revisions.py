from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Event

from photosearch import shared, stories
from server import Server
from test_index import run
from test_visibility import source  # noqa: F401


def beach_story(lib):
    return dict(id="story-beach", kind="own", start="2018-07-10", end="2018-07-12",
                title="Beach", made_by="you", chapters=[dict(title="June", photos=[
                    dict(uuid=lib["beach0"], caption="First morning"),
                    dict(uuid=lib["beach1"], caption="Private caption"),
                    dict(uuid=lib["beach2"], caption="Last day"),
                ])])


def test_legacy_story_stable_across_reads_and_revision_advanced_on_save(con, lib):
    original = beach_story(lib)
    rid = original["id"]
    path = stories.REVIEWS / f"{rid}.json"
    shared.write_json(path, original)
    with closing(Server()) as first:
        a = first.json(f"/api/story?id={rid}")
    with closing(Server()) as second:
        b = second.json(f"/api/story?id={rid}")
        assert a == b and stories.saved_review(rid) == original
        reply = second.json("/api/story", dict(b, title="Holiday"))
        c = second.json(f"/api/story?id={rid}")
        assert a["revision"] != c["revision"] == reply["revision"]
        assert [p["id"] for p in c["chapters"][0]["photos"]] == [p["id"] for p in a["chapters"][0]["photos"]]
        assert a["chapters"][0]["id"] == c["chapters"][0]["id"]


def test_title_save_preserves_private_caption_and_position_through_restore(con, lib, source):
    original = stories.save_review(beach_story(lib))
    rid = original["id"]
    photo = original["chapters"][0]["photos"][1]
    run(only_new=True)
    with closing(Server()) as srv:
        source.assets[photo["uuid"]].hidden = True
        source.db.write_text("hide one")
        run(only_new=True)
        code, _, data = srv.get(f"/api/story?id={rid}")
        assert code == 200 and all(str(photo[k]).encode() not in data for k in ("uuid", "id", "caption"))
        draft = srv.json(f"/api/story?id={rid}")
        reply = srv.json("/api/story", dict(draft, title="Beach holiday"))
        assert reply["photos"] == 2
        source.assets[photo["uuid"]].hidden = False
        source.db.write_text("restore one")
        run(only_new=True)
        # Restoring after GET and before another save still cannot delete the omitted entry.
        reply = srv.json("/api/story", dict(draft, revision=reply["revision"], title="Our beach holiday"))
        after = srv.json(f"/api/story?id={rid}")
        assert after["title"] == "Our beach holiday"
        assert [{k: p[k] for k in ("id", "uuid", "caption")} for p in after["chapters"][0]["photos"]] == original["chapters"][0]["photos"]


def test_two_story_sessions_cannot_commit_the_same_base_revision(con, lib):
    rid = stories.save_review(beach_story(lib))["id"]
    with closing(Server()) as srv, ThreadPoolExecutor(max_workers=2) as worker:
        first = srv.json(f"/api/story?id={rid}")
        second = srv.json(f"/api/story?id={rid}")
        second["chapters"][0]["photos"][0]["caption"] = "New caption"
        jobs = [worker.submit(srv.post, "/api/story", body) for body in [dict(first, title="My title"), second]]
        statuses = [job.result()[0] for job in jobs]
        assert sorted(statuses) == [200, 409]
        after = srv.json(f"/api/story?id={rid}")
        assert (after["title"], after["chapters"][0]["photos"][0]["caption"]) == (
            ("My title", "First morning") if statuses[0] == 200 else ("Beach", "New caption"))


def test_delayed_auto_read_cannot_overwrite_authored_story(con, monkeypatch):
    rid = "2024"
    base = stories.story_for_editor(con, rid)
    assert not stories.review_path(rid).exists()
    real_auto = stories.auto_review
    generated, release = Event(), Event()

    def delayed(conn, story_id):
        result = real_auto(conn, story_id)
        if not generated.is_set():
            generated.set()
            assert release.wait(5)
        return result

    monkeypatch.setattr(stories, "auto_review", delayed)
    with closing(Server()) as srv, ThreadPoolExecutor(max_workers=1) as worker:
        opening = worker.submit(srv.json, f"/api/story?id={rid}")
        try:
            assert generated.wait(5)
            saved = srv.json("/api/story", dict(base, title="Our 2024"))
            assert saved["made_by"] == "you"
        finally:
            release.set()
        assert opening.result()["title"] == "Our 2024"
        assert stories.saved_review(rid)["title"] == "Our 2024"


def test_mcp_save_invalidates_open_web_editor(con, lib):
    from photosearch import mcp_server
    rid = "story-agent"
    chapters = [dict(title="First", photos=[dict(uuid=lib["beach0"])])]
    mcp_server.save_story(rid, "The beach", "", chapters)
    with closing(Server()) as srv:
        open_editor = srv.json(f"/api/story?id={rid}")
        mcp_server.save_story(rid, "The beach in June", "", chapters)
        assert srv.post("/api/story", dict(open_editor, title="My title"))[0] == 409
        assert srv.json(f"/api/story?id={rid}")["title"] == "The beach in June"


def test_browser_draft_scope_is_stable_on_first_save_and_changes_on_replacement(con):
    rid = "2024"
    first = stories.story_for_editor(con, rid)
    stories.edit_review(con, dict(first, title="My year"))
    edited = stories.story_for_editor(con, rid)
    assert edited["draft_scope"] == first["draft_scope"]
    stories.save_review(stories.auto_review(con, rid), replace=True)
    reset = stories.story_for_editor(con, rid)
    assert reset["draft_scope"] != first["draft_scope"]
    assert reset["revision"] != first["revision"]
    stories.edit_review(con, dict(reset, title="My second story"))
    assert stories.story_for_editor(con, rid)["draft_scope"] == reset["draft_scope"]


def test_browser_draft_scope_differs_between_indexes_with_the_same_story(con, lib, tmp_path, monkeypatch):
    legacy = beach_story(lib)
    rid = legacy["id"]
    shared.write_json(stories.review_path(rid), legacy)
    first = stories.story_for_editor(con, rid)
    monkeypatch.setattr(stories, "REVIEWS", tmp_path / "other-index" / "reviews")
    shared.write_json(stories.review_path(rid), legacy)
    second = stories.story_for_editor(con, rid)
    assert first["revision"] == second["revision"]
    assert first["draft_scope"] != second["draft_scope"]
    with closing(Server()) as srv:
        assert srv.post("/api/story", dict(first, title="Private work from the first index"))[0] == 409
