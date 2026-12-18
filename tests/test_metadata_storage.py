import json
import sqlite3
from contextlib import closing

import numpy as np

from photosearch import config, explore, people, search, smartbox, store


def test_metadata_indexes_upgrade_an_old_database(tmp_path):
    path = tmp_path / "legacy.sqlite"
    with closing(sqlite3.connect(path)) as old, old:
        old.execute("create table photos(uuid text primary key, date text, kind text, title text, place text, "
                    "persons text, albums text, labels text, src text, vec blob)")
        old.executemany("insert into photos(uuid,kind,persons) values(?,?,'[]')", [("still", "photo"), ("old", "video")])
    for _ in range(2):
        with closing(store.db(path)) as con:
            assert con.execute("select uuid from photos order by rowid").fetchall() == [("still",), ("old",)]
            assert store.video_counts(con) == dict(total=1, pending=1, read=0, failed=0)
            assert [row[2] for row in con.execute("pragma index_info(photos_people_places)")] == ["persons", "place", "uuid"]
            assert [row[2] for row in con.execute("pragma index_info(photos_video)")] == ["uuid"]
            partial = {row[1]: row[4] for row in con.execute("pragma index_list(photos)")}
            assert partial["photos_video"] == 1


def test_metadata_search_keeps_vector_order_and_literal_matches(tmp_path):
    q = np.zeros(config.DIM, np.float32)
    q[0] = 1
    with closing(store.db(tmp_path / "ties.sqlite")) as con, con:
        con.executemany("insert into photos(uuid,date,kind,persons,place,vec) values(?,?,'photo',?,?,?)", (
            (uuid, day, json.dumps([name]), place, q.tobytes())
            for uuid, day, name, place in [
                ("first", "2005-03-06", "Zoë Maß", "Z-Montréal_%"),
                ("second", "2005-03-01", "Ada MASS", "A-Montre\u0301al_%"),
                ("third", "2005-03-05", "Ben Mass", "B-MontréalX11"),
            ]
        ))
        for filters in (dict(place="MONTRÉAL_%"), dict(person="MAß", place="montréal_%"),
                        dict(person="maSS", place="montréal_%", after="2005-03-01", before="2005-03-07")):
            assert search.filtered(con, **filters)[0] == ["first", "second"]
            assert [p.uuid for p in search.rank_candidates(con, q, **filters)] == ["first", "second"]
            assert [p.uuid for p in search.best_candidates(con, **filters)] == ["first", "second"]
        assert [p.uuid for p in search.rank_candidates(con, q, person="mass")] == ["first", "second", "third"]
        names = ["Zoë Maß", "Ada MASS", "Ben Mass"]
        assert [name for name, _ in explore.overview(con)["people"]] == names
        assert [p["name"] for p in people.people(con)] == names


def test_mask_deduplicates_name_lists_and_redacts_ambiguous_first_names(tmp_path):
    with closing(store.db(tmp_path / "names.sqlite")) as con, con:
        con.executemany("insert into photos(uuid,persons) values(?,?)", (
            (str(i), json.dumps(names)) for i, names in enumerate([
                ["Élodie Roy", "Moe Zeno"], ["Élodie Duval"], ["Élodie Roy", "Moe Zeno"], [],
            ])
        ))
        assert smartbox.mask(con, "Élodie and Élodie Roy with Moe") == (
            ["Élodie Roy", "Moe Zeno"], "someone and someone with someone",
        )
        assert smartbox.mask(con, "E\u0301lodie at the park") == ([], "someone at the park")
