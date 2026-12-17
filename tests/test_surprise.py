"""The automatic old-photo pick honors preferences and varies each browser's picks."""

from contextlib import closing
from datetime import date

from library import axis
from photosearch import memory
from server import Server
from test_family import guest, guest_server, login, save_story  # noqa: F401


def surprise_library(con, lib):
    rows = [
        ("beach0", "2012-04-01", '["Ada"]', "[]"),     # last pick
        ("beach1", "2012-04-01", '["Jun"]', "[]"),     # same day
        ("dog0", "2013-04-01", '["Ada"]', "[]"),       # same person
        ("dog1", "2014-04-01", '["Em"]', "[]"),        # neither
        ("dog2", "2013-04-02", '[]', '["screenshot"]'),
        ("dog3", "2013-04-03", '[]', "[]"),            # muted
        ("dog4", "2000-01-01", '[]', "[]"),            # placeholder
        ("dog5", date.today().isoformat(), '[]', "[]"),
        ("dog6", "2013-04-05", '[]', "[]"),            # low interest
        ("video", "2013-04-06", '[]', "[]"),
    ]
    ids = [lib[key] for key, *_ in rows]
    with con:
        con.execute(f"delete from photos where uuid not in ({','.join('?' * len(ids))})", ids)
        con.executemany("update photos set date=?, persons=?, flags=?, vec=? where uuid=?",
                        [(day, people, flags, axis("fun").tobytes(), lib[key]) for key, day, people, flags in rows])
        con.execute("update photos set vec=? where uuid=?", (axis("doc").tobytes(), lib["dog6"]))
        con.execute("insert into redated (uuid, date, photos_date, precision) values(?,?,?,'day')",
                    (lib["beach0"], "2012-04-01", "2000-01-01"))
    memory.change(con, dict(action="add", kind="photo", value=lib["dog3"]))
    return ids[:4]


def test_surprise_uses_old_stills_and_varies_day_person_and_recent_picks(con, lib):
    first, same_day, same_person, different = surprise_library(con, lib)
    with closing(Server()) as srv:
        assert srv.json(f"/api/surprise?recent={first}")["uuid"] == different
        recent = [different, first]
        for _ in range(2):
            photo = srv.json("/api/surprise?recent=" + ",".join(recent))
            assert photo["uuid"] in {same_day, same_person} - set(recent)
            recent.insert(0, photo["uuid"])
        assert srv.json("/api/surprise?recent=" + ",".join(recent))["uuid"] == first
        # An item removed while this tab was open still appears in its history until it expires.
        with con:
            con.execute("delete from photos where uuid=?", (first,))
        assert srv.json("/api/surprise?recent=" + ",".join(recent))["uuid"] == different
        srv.json("/api/memory", dict(action="quiet", quiet=True))
        assert srv.json("/api/surprise") is None
        srv.json("/api/memory", dict(action="quiet", quiet=False))
        with con:
            con.execute("delete from photos")
        assert srv.json("/api/surprise") is None


def test_scoped_guests_have_no_surprise(con, lib, guest_server):
    surprise_library(con, lib)
    save_story(lib["beach0"])
    with guest_server(share_story="story-shared") as srv:
        _, cookie = login(srv)
        signed = guest(cookie)
        assert b"Surprise me" not in srv.get("/", **signed)[2]
        assert srv.get("/api/surprise", **signed)[0] == 403
        assert srv.json("/api/surprise")["kind"] == "photo"
