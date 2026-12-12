"""Known-item evals use fixture photos, a synthetic video match, and invented trial observations."""
import json
import sys

import pytest

import library
from photosearch import cli, known_items


def write_json(path, data):
    path.write_text(json.dumps(data))
    return path


def test_reports_rank_and_distinguishes_video_from_moment(con, lib, tmp_path, monkeypatch, capsys):
    con.execute("insert into clips values(?,?,?,?)", (lib["video"], "sound", 10, library.axis("cake").tobytes()))
    con.commit()
    tasks = write_json(tmp_path / "tasks.json", [
        dict(id="beach", query="beach", uuid=lib["beach0"]),
        dict(id="singing", query="a birthday", uuid=lib["video"], moment=[10, 12]),
        dict(id="other-moment", query="a birthday", uuid=lib["video"], moment=[20, 22]),
        dict(id="miss", query="lisbon city street", uuid=lib["beach0"]),
    ])
    monkeypatch.setattr(sys, "argv", ["photosearch", "eval", "known-items", str(tasks), "--depth", "10"])
    cli.main()
    report = json.loads(capsys.readouterr().out)
    ranked = report["photosearch"]["tasks_by_id"]
    assert 1 <= ranked["beach"]["rank"] <= 8
    assert ranked["singing"] == dict(rank=1, item_rank=1, result_seconds=10)
    assert ranked["other-moment"] == dict(rank=None, item_rank=1, result_seconds=10)
    assert ranked["miss"] == dict(rank=None, item_rank=None, result_seconds=None)
    assert report["photosearch"]["success_at_10"] == 0.5
    assert report["trials"] is None


def test_manual_trials_include_failures_and_match_the_same_participant_and_task(tmp_path, lib):
    tasks = write_json(tmp_path / "tasks.json", [dict(id="beach", query="beach", uuid=lib["beach0"])])
    def trial(participant, tool, rank, opened, seconds, changes):
        return dict(participant=participant, task="beach", tool=tool, rank=rank, opened=opened,
                    elapsed_seconds=seconds, reformulations=changes)
    trials = write_json(tmp_path / "trials.json", [
        trial("a", "Other", None, True, 9, 1),
        trial("a", "PhotoSearch", 3, True, 4, 0),
        trial("b", "Other", None, False, 60, 2),
        trial("b", "PhotoSearch", 14, True, 13, 1),
        trial("c", "Other", 1, True, 2, 0),
    ])
    result = known_items.report(tasks, trials)["trials"]
    assert result["tools"]["Other"] == dict(tasks=3, hits_at_10=1, success_at_10=1/3, opened=2,
                                            median_seconds_to_open=5.5, median_reformulations=1)
    comparison, = result["matched"]
    assert comparison["pairs"] == 2 and comparison["opened_in_both"] == 1
    assert comparison["summary_a"]["success_at_10"] == 0 and comparison["summary_b"]["success_at_10"] == 0.5
    assert comparison["median_seconds_difference_b_minus_a"] == -5


def test_checks_target_kind_and_duplicate_trials(tmp_path, lib):
    tasks = write_json(tmp_path / "tasks.json", [dict(id="beach", query="beach", uuid=lib["beach0"], moment=[1, 2])])
    with pytest.raises(ValueError, match="only videos"):
        known_items.report(tasks)
    write_json(tasks, [dict(id="beach", query="beach", uuid=lib["beach0"])])
    record = dict(participant="a", task="beach", tool="Other", rank=None, opened=False, elapsed_seconds=60,
                  reformulations=1)
    trials = write_json(tmp_path / "trials.json", [record, record])
    with pytest.raises(ValueError, match="duplicate trial"):
        known_items.report(tasks, trials)
