"""Local visual feedback, using synthetic vectors and media."""
import json
from contextlib import closing

import pytest

from library import axis, unit
from photosearch import cli, evals, search, server, smartbox
from server import Server


def set_vec(con, uuid, vec):
    con.execute("update photos set vec=? where uuid=?", (unit(vec).tobytes(), uuid))


def test_examples_rerank_stills_and_keep_video_scores_and_moments(con, lib):
    more, less, target, distractor = (lib[f"beach{i}"] for i in range(4))
    with con:
        for uuid, weight in [(more, 0.9), (less, -0.9), (target, 0.6), (distractor, -0.4)]:
            set_vec(con, uuid, axis("beach") + weight * axis("city"))
        con.execute("insert into clips values(?,?,?,?)", (lib["video"], "frame", 12, axis("beach").tobytes()))
        con.execute("update photos set kind='video' where uuid=?", (lib["beach4"],))
    query = dict(exclude="dog", after="2018-01-01", k=200)
    baseline = {r["uuid"]: r for r in search.search(con, "beach", **query)}
    positive = {r["uuid"]: r for r in search.refine(con, "beach", more=[more], **query)}
    negative = {r["uuid"]: r for r in search.refine(con, "beach", less=[less], **query)}
    assert positive.keys() == negative.keys() == baseline.keys()
    assert baseline[target]["score"] < baseline[distractor]["score"]
    assert positive[target]["score"] > positive[distractor]["score"]
    assert negative[target]["score"] > negative[distractor]["score"]
    assert baseline[lib["video"]]["at"] == 12
    for uuid in (lib["video"], lib["beach4"]):
        assert positive[uuid] == negative[uuid] == baseline[uuid]
    combined = {r["uuid"]: r for r in search.refine(con, "beach", **query, more=[more], less=[less])}
    assert combined[target]["score"] > max(positive[target]["score"], negative[target]["score"])
    assert combined[lib["video"]] == baseline[lib["video"]]


def test_examples_must_satisfy_date_place_person_text_kind_and_scope(con, lib):
    sample = lib["beach1"]
    with con:
        con.execute("insert into texts values(?,?,'')", (sample, "today tide schedule"))
        con.execute("insert into texts values(?,?,'')", (lib["dog0"], "tide schedule"))
    q = 'beach "tide schedule"'
    f = dict(after="2019-01-01", before="2020-01-01", months=(7,), person="Sam", place="Cannon",
             kind="photo", only={sample, lib["beach2"], lib["dog0"]})
    assert [r["uuid"] for r in search.refine(con, q, more=[sample], **f)] == [sample]
    for uuid in (lib["beach2"], lib["dog0"], lib["video"], "gone"):
        with pytest.raises(ValueError, match="outside this search"):
            search.refine(con, q, more=[uuid], **f)
    for options in ({**f, "only": set()}, {**f, "person": "No one"}, {**f, "months": (12,)}):
        with pytest.raises(ValueError, match="outside this search"):
            search.refine(con, q, more=[sample], **options)
    with con:
        con.execute("delete from photos where uuid=?", (sample,))
    with pytest.raises(ValueError, match="no longer indexed"):
        search.refine(con, q, more=[sample], **f)


def test_endpoint_is_local_to_the_index_and_rejects_invalid_requests(monkeypatch, con, lib):
    def no_jev(*args, **kwargs):
        raise AssertionError("refinement touched Jev")

    monkeypatch.setattr(smartbox, "jev_enabled", no_jev)
    monkeypatch.setattr(server, "check", no_jev)
    body = dict(search=dict(q="beach", check="1"), generation=0, k=48, more=[lib["beach0"]])
    with closing(Server()) as srv:
        status, headers, raw = srv.post("/api/refine", body)
        assert status == 200 and json.loads(raw)["results"] and headers["cache-control"] == "no-store"
        assert json.loads(srv.get("/api/search?q=beach")[2])["refine_max"] == search.MAX_EXAMPLES
        for fields in ("q=%22sign%22", "q=beach&kind=video", f"like={lib['beach0']}", "person=Sam"):
            assert "refine_max" not in json.loads(srv.get(f"/api/search?{fields}")[2])
        for changes in (dict(generation=9), dict(k=481), dict(search=[]), dict(more=[]), dict(more=[{}]),
                        dict(more="invalid"), dict(less=body["more"]), dict(more=[lib[f"beach{i}"] for i in range(7)]),
                        dict(search={"q": '"tide schedule"'}), dict(search={"q": "beach", "kind": "video"})):
            assert srv.post("/api/refine", body | changes)[0] == 400
        for invalid in ([], "{"):
            assert srv.post("/api/refine", invalid)[0] == 400
        assert srv.post("/api/refine", body, headers={"Origin": "https://example.com"})[0] == 403
        with con:
            con.execute("insert into meta values('index_generation', '1')")
        assert srv.post("/api/refine", body)[0] == 400
        assert srv.post("/api/refine", body | dict(generation=1))[0] == 200


def test_refinement_eval(con, lib, tmp_path, monkeypatch, capsys):
    """Compare the app's ranking paths against human-defined synthetic targets that are distinct from the examples."""
    queries = tmp_path / "queries.txt"
    manifest = tmp_path / "examples.json"
    cases = [
        ("beach", [("beach0", .6, .8), ("beach1", .75, -.66), ("beach2", .4, .92)], ("more", "beach2"), "beach0"),
        ("dog", [("dog0", .6, .8), ("dog1", .75, -.66), ("dog2", .6, -.8)], ("less", "dog2"), "dog0"),
        ("snow", [("snow0", .95, .31), ("snow1", .9, -.44), ("snow2", .35, -.94)], ("more", "snow2"), "snow0"),
    ]
    with con:
        ids = [lib[name] for _, rows, _, _ in cases for name, *_ in rows]
        con.executemany("delete from photos where uuid=?",
                        [(uuid,) for uuid in lib.values() if uuid not in ids])
        for query, rows, _, _ in cases:
            for name, subject, style in rows:
                set_vec(con, lib[name], subject * axis(query) + style * axis("city"))
    queries.write_text("".join(f"{query}\n" for query, *_ in cases))
    manifest.write_text(json.dumps({q: {sign: [lib[photo]]} for q, _, (sign, photo), _ in cases}))
    monkeypatch.setattr("sys.argv", ["photosearch", "eval", "run", "refinement", f"search=refine:{manifest}",
                                      "--a", "search", "--queries", str(queries), "-k", "3"])
    cli.main()
    run = json.loads((evals.EVALS / "refinement" / "run.json").read_text())
    targets = {q: lib[target] for q, _, _, target in cases}
    first = [[row[side][0] == targets[row["q"]] for row in run["searches"]] for side in "AB"]
    assert first == [[False, False, True], [True, True, False]]
    assert run["searches"][-1]["B"][0] == lib["snow1"]  # a misleading example can steer away from the target
    assert len(list((evals.EVALS / "refinement" / "sheets").glob("*.jpg"))) == len(cases)
    assert "Same photo first | 0 of 3" in capsys.readouterr().out
