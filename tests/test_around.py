"""Time context uses indexed capture times and includes videos."""
import pytest

from photosearch.explore import around
from server import Server


def set_times(con, lib, **times):
    con.executemany("update photos set date=? where uuid=?", [(when, lib[key]) for key, when in times.items()])
    con.commit()


def group(result, side):
    return [p["uuid"] for p in result[side]["items"]]


def test_api_groups_neighbors_by_time_and_widens_the_range(con, lib):
    set_times(con, lib, beach0="2030-06-03T10:00:00-07:00", dog0="2030-06-03T09:45:00-07:00",
              dog1="2030-06-03T08:00:00-07:00", dog2="2030-06-02T22:00:00-07:00",
              snow0="2030-06-03T17:00:00+00:00", video="2030-06-03T10:30:00-07:00",
              snow1="2030-06-08T10:00:00-07:00")
    s = Server()
    try:
        endpoint = f"/api/around?uuid={lib['beach0']}"
        narrow = s.json(endpoint)
        assert group(narrow, "before") == [lib["dog0"], lib["dog1"]]
        assert group(narrow, "same") == [lib["snow0"]]
        assert group(narrow, "after") == [lib["video"]]
        assert narrow["after"]["items"][0]["kind"] == "video"
        assert narrow["after"]["items"][0]["taken"] == "2030-06-03T10:30:00-07:00"
        medium = s.json(f"{endpoint}&window=24h")
        assert group(medium, "before") == [lib["dog0"], lib["dog1"], lib["dog2"]]
        wide = s.json(f"{endpoint}&window=7d")
        assert group(wide, "after") == [lib["video"], lib["snow1"]]
        assert s.get("/api/around?uuid=unknown")[0] == 404
    finally:
        s.close()


def test_empty_and_undated_or_imprecise_items(con, lib):
    set_times(con, lib, beach0="2030-06-03T10:00:00", dog0="2030-06-03T11:00:00", dog1="2030-06-03T12:00:00")
    con.executemany("insert into redated (uuid, date, photos_date, precision) values (?,?,?,?)", [
        (lib["snow0"], "2029-01-01", "2030-06-03T11:00:00", "day"),
        (lib["dog1"], "2030-06-03T12:00:00", "2000-01-01", "month"),
    ])
    con.commit()
    empty = around(con, lib["beach0"])
    assert empty["status"] == "dated" and all(not group(empty, s) for s in ("before", "same", "after"))
    assert around(con, lib["dog0"]) == around(con, lib["dog1"]) == {"status": "undated"}
    with pytest.raises(LookupError, match="unknown time range"):
        around(con, lib["beach0"], "24 weeks")
