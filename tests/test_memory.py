from contextlib import closing

import pytest

from photosearch import explore, memory, picks, recreate, store, stories, thennow
from server import Server
from test_family import guest, guest_server, login  # noqa: F401
from test_keepday import candidate_day


def mute(con, kind, **terms):
    return memory.change(con, dict(action="add", kind=kind, **terms))


def test_memory_rules_use_exact_names_and_inclusive_calendar_dates(con, lib):
    first = mute(con, "person", value="Sam")
    assert mute(con, "person", value="  SAM ") == first
    assert first["rules"][0]["value"] == "Sam"
    before, anchor = lib["dog0"], lib["beach0"]
    con.execute("update photos set persons='[\"Samantha\"]' where uuid=?", (before,))
    con.commit()
    assert anchor in memory.muted(con) and before not in memory.muted(con)
    day = con.execute("select substr(date,1,10) from photos where uuid=?", (before,)).fetchone()[0]
    date_rule = mute(con, "date", start=day, end=day)["rules"][-1]
    assert before in memory.muted(con)
    memory.change(con, dict(action="remove", id=date_rule["id"]))
    assert before not in memory.muted(con)
    assert mute(con, "place", value="Cannon Beach, Oregon, USA")["rules"][-1]["kind"] == "place"
    assert lib["beach1"] in memory.muted(con)
    with pytest.raises(ValueError):
        mute(con, "date", start="2025-01-01", end="2024-01-01")
    with pytest.raises(ValueError):
        mute(con, "photo", value="no photo")


def test_cached_rules_refresh_after_metadata_changes_and_new_rules(con, lib, monkeypatch):
    anchor = lib["beach0"]
    mute(con, "person", value="Sam")
    real_scan = memory._muted_rows
    calls = []

    def scan(*args):
        calls.append(args[0])
        return real_scan(*args)

    monkeypatch.setattr(memory, "_muted_rows", scan)
    assert anchor in memory.muted(con)
    with closing(store.db()) as reader:
        assert anchor in memory.muted(reader)
        assert len(calls) == 1
        con.execute("update photos set persons='[]' where uuid=?", (anchor,))
        assert anchor not in memory.muted(con)
        con.commit()
        assert anchor not in memory.muted(reader)
        assert len(calls) == 3
        mute(con, "photo", value=anchor)
        assert anchor in memory.muted(reader)
        assert len(calls) == 4


def test_automatic_suggestions_skip_muted_photos_but_search_and_story_keep_them(con, lib):
    anchor, before, after = candidate_day(con, lib)
    rid = "story-memory"
    stories.save_review(dict(id=rid, title="An authored day", made_by="you", kind="own", start="2020-07-10", end="2020-07-10",
                             chapters=[dict(title="The day", photos=[dict(uuid=before, caption="Keep this caption")])]))
    picks.pick(con, before, "Sam")
    mute(con, "photo", value=before)
    with closing(Server()) as srv:
        assert before not in {p["uuid"] for p in srv.json("/api/rediscover?n=80")}
        assert before not in {p["uuid"] for y in srv.json("/api/today?day=07-10")["years"] for p in y["photos"]}
        assert all(d["cover"] != before for d in srv.json("/api/days?year=2020")["days"])
        assert srv.json("/api/picks?memories=1") == dict(photos=[], people=[])
        assert srv.json("/api/picks")["photos"][0]["uuid"] == before
        assert before in {p["uuid"] for p in srv.json("/api/search?q=dog&k=73")}
        assert before not in {p["uuid"] for p in srv.json("/api/search?q=dog&k=73&memories=1")}
        assert before not in {p["uuid"] for p in srv.json(f"/api/keep_day?uuid={anchor}")["picks"]}
        assert [p["uuid"] for p in srv.json(f"/api/keep_day?uuid={before}")["picks"]].count(before) == 1
        assert srv.json(f"/api/story?id={rid}")["chapters"][0]["photos"][0]["caption"] == "Keep this caption"
        assert all(r["id"] != rid for r in srv.json("/api/stories?memories=1"))
        valid = srv.json("/api/stories")
        assert next(r for r in valid if r["id"] == rid)["cover"] is None
    # Even when read directly, generated year previews respect the same rules.
    assert before not in stories.story_uuids(stories.load_review(con, "2020", make=True))


def test_muting_all_candidates_does_not_offer_unrelated_photos(con, lib):
    mute(con, "date", start="1900-01-01", end="2100-12-31")
    assert explore.rediscover(con) == []
    assert explore.on_this_day(con, "07-10")["years"] == []
    assert explore.days(con, 2020)["days"] == []
    with pytest.raises(LookupError, match="no photos"):
        explore.game_round(con)
    assert recreate.ideas(con) == []
    assert thennow.then_and_now(con) == thennow.then_and_now(con, person=True) == []
    with closing(Server()) as srv:
        assert srv.json("/api/people?memories=1") == []
        assert srv.json("/api/people")
        assert srv.json("/api/stories") == []
        assert srv.json("/api/search?q=beach")


def test_only_the_owner_can_read_or_change_rules(con, guest_server):
    with guest_server() as srv:
        signed = guest(login(srv)[1])
        change = dict(action="add", kind="person", value="A private name")
        saved = srv.json("/api/memory", change)
        assert saved["rules"][0]["value"] == "A private name"
        assert srv.get("/api/memory", **signed)[0] == 403
        assert srv.post("/api/memory", dict(action="quiet", quiet=True), **signed)[0] == 403
        srv.json("/api/memory", dict(action="quiet", quiet=True))
        assert srv.json("/api/memory_status")["quiet"] is True
        assert set(srv.json("/api/memory_status", **signed)) == {"revision"}
