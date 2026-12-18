from contextlib import closing

from photosearch import keepday, photos_app, server, stories
from library import axis, unit
from server import Server
from test_family import guest, guest_server, login  # noqa: F401


def put(con, lib, name, date, *, vector=None, coordinates=None):
    con.execute("update photos set date=? where uuid=?", (date, lib[name]))
    if vector is not None:
        con.execute("update photos set vec=? where uuid=?", (unit(vector).tobytes(), lib[name]))
    if coordinates is not None:
        con.execute("update photos set lat=?, lon=? where uuid=?", (*coordinates, lib[name]))
    con.commit()
    return lib[name]


def candidate_day(con, lib):
    when = "2020-07-10"
    anchor = put(con, lib, "beach0", when + "T12:00:00+01:00", vector=axis("beach"), coordinates=(10, 10))
    before = put(con, lib, "dog0", when + "T08:30:00+01:00", vector=axis("dog"))
    after = put(con, lib, "portrait", when + "T17:00:00+01:00", vector=axis("face"))
    put(con, lib, "beach1", when + "T12:00:03+01:00", vector=axis("beach"))
    put(con, lib, "receipt0", when + "T12:25:00+01:00")
    screen = put(con, lib, "dog1", when + "T13:25:00+01:00", vector=axis("dog"))
    con.execute("update photos set flags='[\"screenshot\"]' where uuid=?", (screen,))
    con.commit()
    return anchor, before, after


def test_preview_uses_local_day_retains_anchor_avoids_bursts_and_clutter(con, lib):
    anchor, before, after = candidate_day(con, lib)
    put(con, lib, "dog2", "2020-07-11T00:30:00+01:00", vector=axis("dog"))
    preview = keepday.day_preview(con, anchor)
    assert preview["day"] == "2020-07-10"
    assert [p["uuid"] for p in preview["picks"]] == [before, anchor, after]
    allowed = {p["uuid"] for p in preview["choices"]}
    assert set([lib["dog2"], lib["receipt0"], lib["dog1"]]).isdisjoint(allowed)
    assert not list(stories.REVIEWS.glob("*.json"))


def test_optional_then_now_ending_obeys_exact_anniversary(con, lib):
    anchor, _, _ = candidate_day(con, lib)
    near_match = 0.86 * axis("beach") + 0.51 * axis("city")
    put(con, lib, "beach2", "2024-07-09T17:00:00", vector=near_match, coordinates=(10.0001, 10))
    assert keepday.day_preview(con, anchor)["ending"] is None
    valid = put(con, lib, "beach3", "2024-07-10T17:00:00", vector=near_match, coordinates=(10.0001, 10))
    assert keepday.day_preview(con, anchor)["ending"]["uuid"] == valid


def test_uncertain_date_starts_with_anchor_and_manual_search(con, lib):
    anchor, _, _ = candidate_day(con, lib)
    con.execute("insert into redated values(?, ?, ?, 'month', '', '')",
                (anchor, "2020-07-10T12:00:00+01:00", "2002-01-01T00:00:00"))
    con.commit()
    r = keepday.day_preview(con, anchor)
    assert r["day"] is None and [p["uuid"] for p in r["picks"]] == [anchor] and r["choices"] == []
    assert lib["dog0"] in {p["uuid"] for p in keepday.day_preview(con, anchor, "dog")["choices"]}


def test_private_save_is_idempotent_and_does_not_fetch(con, lib, monkeypatch):
    anchor, before, after = candidate_day(con, lib)
    fetches = []
    monkeypatch.setattr(photos_app, "fetch_in_subprocess", lambda *args, **kw: fetches.append(args))
    monkeypatch.setattr(server.Fetcher, "add", lambda *args: fetches.append(args))
    with closing(Server()) as srv:
        path = f"/api/keep_day?uuid={anchor}"
        preview = srv.json(path)
        order = [p["uuid"] for p in preview["picks"]]
        assert order == [before, anchor, after]
        assert not list(stories.REVIEWS.glob("*.json"))
        body = dict(token="c" * 32, anchor=anchor, photos=order, title="Kites", caption="We went for a picnic.")
        rid = srv.json("/api/keep_day", body)["id"]
        assert srv.json("/api/keep_day", body)["id"] == rid
        assert srv.post("/api/keep_day", dict(body, title="Different draft"))[0] == 400
        assert not fetches
        story = srv.json(f"/api/story?id={rid}")
        assert story["private"] and story["title"] == "Kites"
        assert [(p["uuid"], p["caption"]) for p in story["chapters"][0]["photos"]] == [
            (before, ""), (anchor, "We went for a picnic."), (after, "")]
        srv.json("/api/story", dict(story, title="New private title"))
        assert srv.json(f"/api/story?id={rid}")["private"]
        assert srv.post("/api/keep_day", dict(body, token="d" * 32, photos=[anchor, lib["video"]]))[0] == 400
        assert srv.post("/api/keep_day", dict(body, token="e" * 32, photos=[before]))[0] == 400
        assert [f.stem for f in stories.REVIEWS.glob("*.json")] == [rid]
        con.execute("delete from photos where uuid=?", (anchor,))
        con.commit()
        code, _, data = srv.get(f"/api/story?id={rid}")
        assert code == 200 and anchor.encode() not in data and b"We went for a picnic." not in data


def test_full_library_guest_cannot_discover_read_or_edit_private_story(con, lib, guest_server):
    anchor, before, after = candidate_day(con, lib)
    body = dict(token="c" * 32, anchor=anchor, photos=[before, anchor, after], title="Keep private", caption="Private note")
    with guest_server() as srv:
        signed = guest(login(srv)[1])
        assert srv.get(f"/api/keep_day?uuid={anchor}", **signed)[0] == 403
        assert srv.post("/api/keep_day", body, **signed)[0] == 403
        rid = srv.json("/api/keep_day", body)["id"]
        owner = srv.json(f"/api/story?id={rid}")
        assert all(row["id"] != rid for row in srv.json("/api/stories", **signed))
        assert srv.get(f"/review/{rid}", **signed)[0] == 404
        for path in (f"/api/story?id={rid}", f"/api/story_photos?id={rid}",
                     f"/review/{rid}?download=1", f"/book/{rid}.pdf"):
            status, _, response = srv.get(path, **signed)
            assert status == 403 and b"Private note" not in response
        assert srv.post("/api/story", dict(owner, title="Guest edit"), **signed)[0] == 403
        assert srv.json(f"/api/story?id={rid}")["title"] == "Keep private"
        assert srv.get(f"/thumb/{anchor}.jpg", **signed)[0] == 200

    # An explicit scoped share can deliver the same set, while the stored story itself remains private.
    with guest_server(share_story=rid) as srv:
        signed = guest(login(srv)[1])
        share = srv.json("/api/share", **signed)
        assert [p["uuid"] for p in share["items"]] == body["photos"]
        assert share["items"][1]["caption"] == body["caption"]
        assert stories.saved_review(rid)["private"]
