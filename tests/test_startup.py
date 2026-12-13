"""Serving the page and reporting search-model warmup without downloading a model or opening Photos."""
import json, subprocess, sys, threading

import numpy as np

from photosearch import cli, embed, server, startup, store, watch
from conftest import REAL_EMBED_QUERY, REAL_MODEL
from server import Server


def test_http_answers_while_loading_and_failed_model_can_retry(con, monkeypatch, capsys):
    from photosearch import mcp_server

    loading, release_load = threading.Event(), threading.Event()
    labeling, release_labels = threading.Event(), threading.Event()
    indexed = threading.Event()
    attempts = []

    class FakeModel:
        def encode(self, batch, **_):
            return np.array([np.ones(768) for _ in batch])

    def load(audio):
        attempts.append(audio)
        if len(attempts) == 1:
            loading.set()
            assert release_load.wait(5)
            raise OSError("a failed model download")
        return FakeModel()

    def labels(_con):
        labeling.set()
        assert release_labels.wait(5)

    monkeypatch.setattr(embed, "model", REAL_MODEL)
    monkeypatch.setattr(embed, "_model", None)
    monkeypatch.setattr(embed, "_audio", False)
    monkeypatch.setattr(embed, "load_model", load)
    monkeypatch.setattr(embed, "set_vision_tokens", lambda m, n: None)
    monkeypatch.setattr(embed, "embed_query", REAL_EMBED_QUERY)
    monkeypatch.setattr(server, "vocab", labels)
    monkeypatch.setattr(mcp_server, "con", con)
    monkeypatch.setattr(store, "library_uuids", lambda: None)
    monkeypatch.setattr(watch, "library_uuids", lambda: None)
    REAL_EMBED_QUERY.cache_clear()
    srv = Server(wait=False, publish=True, on_ready=indexed.set)
    try:
        assert loading.wait(5)
        assert b'id="startup"' in srv.get("/", timeout=1)[2]
        assert srv.json("/api/startup", timeout=1) == dict(stage="loading", error=None)
        assert srv.json("/api/indexing", timeout=1)["photos"] > 0
        assert srv.get("/api/search?q=first-run-test", timeout=1)[0] == 503
        assert not indexed.is_set()

        release_load.set()
        failure = srv.wait_for_startup("failed")
        assert "Check your internet connection" in failure["error"]
        assert srv.get("/api/search?q=first-run-test", timeout=1)[0] == 503
        assert mcp_server.library_overview()["startup"] == failure
        cli.cmd_status(None)
        assert "Choose Retry" in capsys.readouterr().out
        result = subprocess.run(
            [sys.executable, "-c", "import json; from photosearch.startup import current; print(json.dumps(current()))"],
            check=True, capture_output=True, text=True, timeout=5,
        )
        assert json.loads(result.stdout) == failure

        assert srv.json("/api/startup", {}) == dict(stage="loading", error=None)
        assert labeling.wait(5)
        assert srv.json("/api/startup", {}) == dict(stage="labels", error=None)
        assert srv.get("/api/search?q=first-run-test", timeout=1)[0] == 503
        assert not indexed.is_set()
        release_labels.set()
        assert srv.wait_for_startup("ready") == startup.current()
        assert indexed.wait(5)
        assert srv.get("/api/search?q=first-run-test")[0] == 200
        assert attempts == [False, False]
    finally:
        release_load.set()
        release_labels.set()
        srv.close()
        REAL_EMBED_QUERY.cache_clear()


def test_label_warmup_failure_can_retry(monkeypatch):
    attempts = []

    def labels(_con):
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("label preparation failed")

    monkeypatch.setattr(server, "vocab", labels)
    srv = Server(wait=False)
    try:
        assert "prepare the search labels" in srv.wait_for_startup("failed")["error"]
        assert srv.json("/api/startup", {})["stage"] == "loading"
        assert srv.wait_for_startup("ready")["error"] is None
        assert len(attempts) == 2
    finally:
        srv.close()
