"""File locking between fake Python workers with different index directories."""
import json
import os
import subprocess
import sys

from photosearch import config
from photosearch.shared import held, updating, user_held


def worker(tmp_path, code):
    header = """
import sys
from pathlib import Path
from photosearch import config
from photosearch.shared import held, updating, user_held
config.APP_SUPPORT = Path(sys.argv[1])
"""
    result = subprocess.run(
        [sys.executable, "-c", header + code, str(config.APP_SUPPORT)],
        env=dict(os.environ, PHOTOSEARCH_DATA=str(tmp_path / "second"), PHOTOSEARCH_REGISTRY=str(config.REGISTRY)),
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr


def test_resource_locks_are_shared_but_index_locks_are_independent(tmp_path):
    with held("index"), user_held("photos-app"), user_held("photokit"):
        worker(tmp_path, """
with held("index", wait=False):
    pass
for name in ("photos-app", "photokit"):
    try:
        with user_held(name, wait=False):
            raise AssertionError(f"got {name} while the other index held it")
    except BlockingIOError:
        pass
""")
    worker(tmp_path, """
with user_held("photos-app", wait=False), user_held("photokit", wait=False):
    pass
""")


def test_registry_lock_is_beside_the_shared_json(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "REGISTRY", tmp_path / "indexes.json")
    with updating(config.REGISTRY) as known:
        known["one"] = {"items": 73}
        worker(tmp_path, """
try:
    with held(config.REGISTRY.stem, wait=False, directory=config.REGISTRY.parent):
        raise AssertionError("registry update did not hold the shared lock")
except BlockingIOError:
    pass
""")
    worker(tmp_path, """
with updating(config.REGISTRY) as known:
    known["two"] = {"items": 42}
""")
    assert json.loads(config.REGISTRY.read_text()) == {"one": {"items": 73}, "two": {"items": 42}}
