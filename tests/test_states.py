"""The state machines (states.py, and each in the module that moves it): each is whole, and the code moves things
only as its machine says."""
import importlib, json, os, subprocess

import pytest

from photosearch import recreate, states, stories, watch
from server import Server


@pytest.mark.parametrize("m", states.machines(), ids=lambda m: m.name)
def test_every_machine_is_whole(m):
    seen, todo = set(), [m.start]
    while todo:  # every state can be reached from the first
        s = todo.pop()
        if s not in seen:
            seen.add(s); todo += m.moves[s].values()
    assert seen == set(m.states)
    for where in m.where.split(", "):  # and the code that moves it is where it says
        mod, name = where.rsplit(".", 1)
        assert hasattr(importlib.import_module(f"photosearch.{mod}"), name), where


def test_a_move_a_machine_hasnt_got_is_refused_saying_what_it_can_do():
    assert recreate.RECREATE.next("todo", "yes") == "done"
    with pytest.raises(ValueError, match="can't yes when done.*it can: undo, unpick"):
        recreate.RECREATE.next("done", "yes")
    with pytest.raises(ValueError, match="no state 'lost'"):
        recreate.RECREATE.next("lost", "yes")


def test_states_prints_them_all(capsys):
    states.cmd_states(None)
    out = capsys.readouterr().out
    assert all(m.name in out for m in states.machines()) and "todo --yes--> done" in out


@pytest.fixture
def runs(monkeypatch):
    out = []
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: out.append(cmd) or subprocess.CompletedProcess(cmd, 0))
    return out


def test_a_first_index_that_stopped_before_any_photo_starts_again_quick(lib, con, monkeypatch, runs):
    # `index` records the library before the model downloads: a failed download left it recorded with nothing indexed
    con.execute("delete from photos"); con.commit()
    monkeypatch.setattr(watch, "library_uuids", lambda: {"A", "B"})
    assert watch.job(con) == ("first", None, watch.FIRST_INDEX)
    assert watch.progress(con)["stage"] == "empty"
    watch.check(con, lambda m: None)
    assert runs == [watch.FIRST_INDEX]


def test_a_first_index_that_stopped_part_way_carries_on_quick(lib, con, monkeypatch):
    have = [u for (u,) in con.execute("select uuid from photos")]
    con.execute("update photos set quick=1"); con.execute("delete from meta where key='indexed'"); con.commit()
    monkeypatch.setattr(watch, "library_uuids", lambda: set(have) | {"NEW-1", "NEW-2"})
    assert watch.job(con) == ("first", 2, watch.FIRST_INDEX)
    monkeypatch.setattr(watch, "library_status", lambda con: ({"state": "pending"}, watch.library_uuids()))
    assert watch.progress(con)["stage"] == "partial"
    con.execute("insert into meta values('indexed', '2026-12-01T10:00:00')"); con.commit()  # it went through once
    assert watch.job(con) == ("new", 2, watch.COMMAND)  # so these are just new
    assert watch.progress(con)["stage"] == "ready"


@pytest.mark.parametrize("job, photos, error, left, stage", [
    (None, 0, None, 0, "empty"), ("first", 0, None, 0, "starting"), (None, 0, "PermissionError", 0, "blocked"),
    ("first", 40, None, 0, "first"), (None, 40, "killed", 9, "partial"), ("new", 40, None, 0, "ready"),
    (None, 40, "PermissionError", 0, "ready"),
])
def test_what_the_page_and_agents_are_told(job, photos, error, left, stage):
    assert watch.stage(job, photos, error, left) == stage and stage in watch.STAGE.states


def test_the_job_machine_moves_and_refuses(lib, con, monkeypatch):
    monkeypatch.setattr(watch, "library_uuids", lambda: None)
    con.execute("delete from photos"); con.commit()
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1))
    watch.check(con, lambda m: None)
    assert watch.job_state() == "failed"
    watch.state["job"] = "first"
    with pytest.raises(ValueError, match="can't new when first"):  # one job at a time
        watch.move("new")


def test_agents_see_what_serves_index_is_doing(lib, con, monkeypatch):
    watch.STATE.write_text(json.dumps(dict(job="first", since=1.0, error=None, pid=os.getppid())))  # another process
    assert watch.current()["job"] == "first"
    from photosearch import mcp_server
    monkeypatch.setattr(watch, "library_uuids", lambda: None)
    assert mcp_server.library_overview()["indexing"]["stage"] in ("first", "starting")
    watch.STATE.write_text(json.dumps(dict(job="first", since=1.0, error=None, pid=2 ** 22 + 7)))  # that serve has gone
    assert watch.current() == dict(job=None, since=None, error=None)
    watch.STATE.unlink()


def test_a_recreation_moves_only_as_its_machine_says(con):
    u = con.execute("select uuid from photos limit 1").fetchone()[0]
    recreate.post(con, dict(uuid=u, action="pick"))
    recreate.post(con, dict(uuid=u, action="pick"))  # picked on another phone too: still one
    assert [x["then"]["uuid"] for x in recreate.recreations(con)["todo"]] == [u]
    with pytest.raises(ValueError, match="can't undo when todo"):
        recreate.post(con, dict(uuid=u, action="undo"))
    recreate.post(con, dict(uuid=u, action="unpick")); recreate.post(con, dict(uuid=u, action="unpick"))
    with pytest.raises(ValueError, match="can't yes when not picked"):
        recreate.post(con, dict(uuid=u, action="yes", match=u))


def test_a_refused_move_is_a_400_with_the_reason(con):
    u = con.execute("select uuid from photos limit 1").fetchone()[0]
    srv = Server()
    try:
        code, _, body = srv.post("/api/recreate", dict(uuid=u, action="undo"))
        assert code == 400 and "can't undo when not picked" in body.decode()
    finally:
        srv.close()


def test_a_storys_author(con):
    assert stories.author(None) == "auto"
    assert stories.author(dict(made_by="claude")) == "agent"  # from before other agents
    assert stories.author(dict(made_by="agent", edited=True)) == "edited"
    r = stories.auto_review(con, "2024")
    stories.edit_review(con, dict(id="2024", title="Mine", chapters=r["chapters"]))
    assert stories.author(stories.saved_review("2024")) == "you"
