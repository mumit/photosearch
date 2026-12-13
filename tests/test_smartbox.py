"""The ✨ smart search box (smartbox.py): Jev reads filters out of the words with a key, keyword rules without one."""
from datetime import date

import pytest

from photosearch import search, smartbox

TODAY = date(2026, 11, 22)


def test_without_a_key_the_rules_read_it(con, monkeypatch):
    monkeypatch.setattr(smartbox, "ask_jev", lambda text: pytest.fail("Jev was asked without a key"))
    f, by = smartbox.parse_query(con, "videos of Sam in the snow last year, no people", today=TODAY)
    assert by == "rules"
    assert f == dict(person="Sam", kind="video", after="2025-01-01", before="2026-01-01", season="", exclude="people")


@pytest.mark.parametrize("words, kind, season, when, exclude", [
    ("movie night with popcorn", "", "", {}, ""),  # a movie night isn't a video
    ("fall colours on the trail, just scenery", "", "autumn", {}, "people"),
    ("that video where someone fell off the trampoline", "video", "", {}, ""),  # fell isn't the season
    ("selfies with someone at the concert", "", "", {}, ""),  # wants selfies
    ("group photo at the wedding but not selfies please", "", "", {}, "a selfie"),
    ("only photos of the waterfall from 2019", "photo", "", dict(after="2019-01-01", before="2020-01-01"), ""),
    ("recent pics of the garden", "", "", dict(after="2026-07-25"), ""),
    ("pictures from when the kids were little", "", "", dict(before="2021-11-22"), ""),
    ("christmas morning when someone was a toddler", "", "", dict(before="2021-11-22"), ""),
    ("winter skiing pics 2023 not the videos", "photo", "winter", dict(after="2023-01-01", before="2024-01-01"), ""),
    ("thanksgiving dinner last yr", "", "", dict(after="2025-01-01", before="2026-01-01"), ""),
    ("videos of the kids at the beach last summer", "video", "summer", dict(after="2025-06-01", before="2026-09-01"), ""),
])
def test_what_the_rules_read(con, words, kind, season, when, exclude):
    f, _ = smartbox.parse_query(con, words, today=TODAY)
    assert (f["kind"], f["season"], {k: f[k] for k in ("after", "before") if f[k]}, f["exclude"]) == (kind, season, when, exclude)


def test_last_summer_is_the_latest_one_thats_over():
    when = lambda words, day: smartbox.read_words(words, day)["when"]["choice"]
    assert when("last summer", date(2026, 11, 22)) == "this year" and when("last summer", date(2027, 4, 1)) == "last year"
    assert when("last winter", date(2026, 11, 22)) == "this year" and when("last winter", date(2027, 1, 15)) == "last year"


def test_last_summer_means_either_of_the_last_two(con, monkeypatch):
    """In November, "last summer" is this year's to some and last year's to others (and to Jev): both are searched."""
    assert smartbox.last_two("summer", date(2026, 11, 22)) == ("2025-06-01", "2026-09-01")
    assert smartbox.last_two("summer", date(2027, 7, 1)) == ("2025-06-01", "2026-09-01")  # this one isn't over
    assert smartbox.last_two("winter", date(2026, 11, 22)) == ("2024-12-01", "2026-03-01")
    assert smartbox.last_two("fall", date(2027, 3, 1)) == ("2025-09-01", "2026-12-01")
    monkeypatch.setattr(smartbox, "jev_key", lambda: "test-key")
    monkeypatch.setattr(smartbox, "ask_jev", lambda text: jev_answers(when="last year"))  # Jev's reading
    f, by = smartbox.parse_query(con, "the snowy backyard last winter", today=TODAY)
    assert by == "jev" and (f["after"], f["before"], f["season"]) == ("2024-12-01", "2026-03-01", "winter")


@pytest.mark.parametrize("today, bounds", [
    (date(2024, 2, 29), ("2021-12-01", "2023-03-01")),
    (date(2024, 3, 1), ("2022-12-01", "2024-03-01")),
    (date(2026, 11, 30), ("2024-12-01", "2026-03-01")),
    (date(2026, 12, 1), ("2024-12-01", "2026-03-01")),
])
def test_last_winter_follows_the_latest_completed_march_boundary(today, bounds):
    assert smartbox.last_two("winter", today) == bounds


def test_southern_hemisphere_shifts_months_and_completed_season_boundaries(monkeypatch):
    seasons = search.season_months("south")
    assert seasons["winter"] == (6, 7, 8) and seasons["summer"] == (12, 1, 2)
    monkeypatch.setattr(smartbox, "SEASONS", seasons)
    assert smartbox.last_two("winter", date(2026, 8, 31)) == ("2024-06-01", "2025-09-01")
    assert smartbox.last_two("winter", date(2026, 9, 1)) == ("2025-06-01", "2026-09-01")
    assert smartbox.last_two("summer", date(2026, 12, 1)) == ("2024-12-01", "2026-03-01")


def test_long_ago_has_a_valid_cutoff_on_leap_day(con):
    filters, _ = smartbox.parse_query(con, "old photos", today=date(2024, 2, 29))
    assert filters["before"] == "2019-02-28"


@pytest.mark.parametrize("reader", ["rules", "jev"])
def test_only_unquoted_words_are_used_to_infer_filters(con, lib, monkeypatch, reader):
    requests = []
    monkeypatch.setattr(smartbox, "jev_key", lambda: "test-key")
    monkeypatch.setattr(smartbox, "ask_jev", lambda text: requests.append(text) or smartbox.read_words(text))
    literal = '“Videos Alex 2019 no people”'
    con.execute("insert into texts values (?, 'Videos Alex 2019 no people', '')", (lib["beach0"],))
    con.commit()
    filters, _ = smartbox.parse_query(con, literal, reader=reader)
    assert not any(filters.values()) and not requests
    filters, provider = smartbox.parse_query(con, f'Sam {literal} at the beach', reader=reader)
    assert provider == reader and filters["person"] == "Sam"
    assert not any(filters[k] for k in ("kind", "season", "after", "before", "exclude"))
    assert requests == (["someone at the beach"] if reader == "jev" else [])
    assert {r["uuid"] for r in search.search(con, literal)} == {lib["beach0"]}


def jev_answers(kind="either", season="none", when="any", no_people=0.0, no_selfies=0.0):
    c = lambda x: dict(choice=x, confidence=0.9)
    return dict(kind=c(kind), season=c(season), when=c(when), no_people=dict(noul=no_people), no_selfies=dict(noul=no_selfies))


def test_with_a_key_jev_reads_it_without_names(con, monkeypatch):
    sent = []
    monkeypatch.setattr(smartbox, "jev_key", lambda: "test-key")
    monkeypatch.setattr(smartbox, "ask_jev", lambda text: sent.append(text) or jev_answers(season="summer", no_selfies=0.9))
    f, by = smartbox.parse_query(con, "Sam on the beach in the warm months, none of me", today=TODAY)
    assert by == "jev" and sent == ["someone on the beach in the warm months, none of me"]
    assert (f["person"], f["season"], f["exclude"]) == ("Sam", "summer", "a selfie")


def test_when_jev_cant_answer_the_rules_do(con, monkeypatch):
    def offline(text):
        raise OSError("offline")
    monkeypatch.setattr(smartbox, "jev_key", lambda: "test-key")
    monkeypatch.setattr(smartbox, "ask_jev", offline)
    f, by = smartbox.parse_query(con, "winter videos, no selfies", today=TODAY)
    assert by == "rules" and (f["kind"], f["season"], f["exclude"]) == ("video", "winter", "a selfie")

