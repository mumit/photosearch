"""Jev's actual payloads and the local-only boundary."""
import io
import json
import sys
import urllib.request

import pytest

from photosearch import checks, cli, smartbox
from server import Server


def test_jev_payloads_only_use_the_intended_fields(monkeypatch, con, lib):
    received = []

    def post(req, timeout):
        assert req.full_url == smartbox.JEV_URL and req.get_method() == "POST"
        payload = json.loads(req.data)
        received.append(payload)
        if "kind" in payload["questions"]:
            answers = smartbox.read_words(payload["state"])
        else:
            answers = {key: {"noul": 0.8} for key in payload["questions"]}
        return io.BytesIO(json.dumps({"answers": answers}).encode())

    monkeypatch.setattr(smartbox, "jev_key", lambda: "test-key")
    monkeypatch.setattr(urllib.request, "urlopen", post)
    con.execute("update photos set persons=? where uuid=?", ('["Jordan Example"]', lib["lisbon2"]))
    con.execute("insert into texts values(?, 'SECRET FROM OCR', '')", (lib["lisbon2"],))
    con.commit()
    query = 'Jordan Example and Jordan at Porto near "a plaque"'
    masked = 'someone and someone at Porto near'
    filters, by = smartbox.parse_query(con, query)
    assert by == "jev" and filters["person"] == "Jordan Example"
    assert received[0]["state"] == masked

    index_row = {"uuid": lib["lisbon2"], "kind": "photo", "score": 0.5}
    assert checks.check(con, query, [index_row])[1]
    assert masked in received[1]["questions"]["p1"]["instructions"]
    description = received[1]["state"]
    assert "Apple Photos labels: City, Street" in description
    assert "Named people in it: 1" in description
    assert "Image:" in description
    for private in ("Jordan", "Lisbon", "a plaque", "SECRET FROM OCR", lib["lisbon2"]):
        assert private not in json.dumps(received)
    assert checks.check(con, '"a plaque"', [index_row]) == ([index_row], False)
    assert len(received) == 2


@pytest.mark.parametrize("scope", ["browser", "server", "environment"])
def test_local_only_keeps_both_web_stages_local(monkeypatch, scope):
    monkeypatch.setattr(smartbox, "jev_key", lambda: "test-key")
    monkeypatch.setattr(urllib.request, "urlopen", lambda *args, **kw: pytest.fail("Jev received a request"))
    if scope == "environment":
        monkeypatch.setenv("PHOTOSEARCH_LOCAL_ONLY", "1")
    local = "&local_only=1" if scope == "browser" else ""
    s = Server(monkeypatch, local_only=scope == "server")
    try:
        assert s.json("/api/parse?provider=1" + local) == {"enabled": True, "jev": False}
        parse = s.json("/api/parse?q=snowy+hike+videos" + local)
        assert parse["by"] == "rules" and parse["filters"]["kind"] == "video"
        status, _, data = s.get("/api/search?q=beach&check=1" + local)
        results = json.loads(data)
        assert status == 200 and results["results"] and not results["checked"]
    finally:
        s.close()


def test_environment_blocks_explicit_jev_and_cli_mcp_searches_remain_local(monkeypatch, con, capsys):
    from photosearch import mcp_server

    monkeypatch.setattr(smartbox, "jev_key", lambda: "test-key")
    monkeypatch.setenv("PHOTOSEARCH_LOCAL_ONLY", "1")
    monkeypatch.setattr(urllib.request, "urlopen", lambda *args, **kw: pytest.fail("Jev received a request"))
    monkeypatch.setattr(mcp_server, "con", con)
    monkeypatch.setattr(sys, "argv", ["photosearch", "search", "beach"])

    with pytest.raises(ValueError, match="disabled"):
        smartbox.parse_query(con, "beach", reader="jev")
    with pytest.raises(ValueError, match="disabled"):
        smartbox.ask_jev("beach")
    with pytest.raises(ValueError, match="disabled"):
        checks.ask("beach", ["Photo"])
    cli.main()
    assert capsys.readouterr().out
    assert mcp_server.search_photos("beach")
