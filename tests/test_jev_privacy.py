"""Jev's actual payloads and the local-only boundary."""
import io
import json
import sys
import urllib.request
from email.message import Message
from types import SimpleNamespace
from urllib.response import addinfourl

import pytest

from photosearch import checks, cli, evals, smartbox, text
from server import Server


def stub_jev(monkeypatch, post=None):
    def opener(handler):
        assert isinstance(handler, smartbox.NoJevRedirects)
        if post is None:
            pytest.fail("Jev received a request")
        return SimpleNamespace(open=post)

    monkeypatch.setattr(urllib.request, "build_opener", opener)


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
    stub_jev(monkeypatch, post)
    con.execute("update photos set persons=? where uuid=?", ('["Jordan Example"]', lib["lisbon2"]))
    con.execute("update photos set labels=? where uuid=?", ('["City", "Street", "Jordan Example"]', lib["lisbon2"]))
    con.execute("insert into texts values(?, 'SECRET FROM OCR', '')", (lib["lisbon2"],))
    con.commit()
    query = 'Jordan Example and Jordan’s photos at Porto near "a plaque" «DEMO123» 「DEMO456」'
    assert text.quoted(query) == (["a plaque", "DEMO123", "DEMO456"], "Jordan Example and Jordan’s photos at Porto near")
    masked = "someone and someone's photos at Porto near"
    filters, by = smartbox.parse_query(con, query)
    assert by == "jev" and filters["person"] == "Jordan Example"
    assert received[0]["state"] == masked

    index_row = {"uuid": lib["lisbon2"], "kind": "photo", "score": 0.5}
    assert checks.check(con, query, [index_row])[1]
    assert masked in received[1]["questions"]["p1"]["instructions"]
    description = received[1]["state"]
    assert "Apple Photos labels: City, Street, someone" in description
    assert "Named people in it: 1" in description
    assert "Image:" in description
    for private in ("Jordan", "Lisbon", "a plaque", "DEMO123", "DEMO456", "SECRET FROM OCR", lib["lisbon2"]):
        assert private not in json.dumps(received)
    assert checks.check(con, '"a plaque"', [index_row]) == ([index_row], False)
    assert checks.check(con, 'boat near «unfinished quote', [index_row]) == ([index_row], False)
    assert smartbox.parse_query(con, 'boat near «unfinished quote')[1] == "rules"
    assert len(received) == 2


@pytest.mark.parametrize("query", [
    'receipt “order «DEMO123» total”',
    'receipt “order "DEMO123" total”',
    'receipt "order "DEMO123" total"',
    'receipt "order " DEMO123 " total"',
    'receipt "order ""DEMO123"" total"',
    r'receipt "order \"DEMO123\" total"',
    'receipt „outer “DEMO123” end“',
    'receipt «outer »DEMO123« end»',
    'receipt «outer » DEMO123 « end»',
    'receipt 「outer 『DEMO123』 end」',
    'receipt “outer 《DEMO123》 end”',
    'receipt "order“ DEMO123 "total”',
    'receipt "order" near 「unfinished DEMO123',
    'receipt DEMO123」 near "order"',
    "receipt ‘unfinished DEMO123",
    'receipt ⹂DEMO123',
])
def test_ambiguous_quotation_stays_local_in_both_jev_stages(monkeypatch, con, lib, query):
    monkeypatch.setattr(smartbox, "jev_key", lambda: "test-key")
    stub_jev(monkeypatch)

    local = smartbox.parse_query(con, query, reader="rules")
    assert smartbox.parse_query(con, query) == smartbox.parse_query(con, query, reader="jev") == local
    results = [{"uuid": lib["lisbon2"], "kind": "photo", "score": 0.5}]
    assert checks.check(con, query, results) == (results, False)
    with pytest.raises(ValueError, match="unambiguous quotation"):
        smartbox.ask_jev(query)
    with pytest.raises(ValueError, match="unambiguous quotation"):
        checks.ask(query, ["Photo"])


@pytest.mark.parametrize("query, unquoted", [
    ("Sam’s photos of O'Neill", "Sam’s photos of O'Neill"),
    ('the "order" and "total"', "the and"),
    ("le reçu « DEMO123 »", "le reçu"),
    ("領収書「DEMO123」", "領収書"),
    ("收据《DEMO123》", "收据"),
    ("receipt „DEMO123“ near ‘DEMO456’", "receipt near"),
])
def test_unquoted_words_can_still_be_sent(query, unquoted):
    assert smartbox.provider_text(query) == unquoted


def test_explicit_jev_evals_keep_ambiguous_quotes_local(monkeypatch, con):
    monkeypatch.setattr(smartbox, "jev_key", lambda: "test-key")
    stub_jev(monkeypatch)
    query = 'receipt “order «DEMO123» total”'
    automatic = evals.searcher("search=jev", con)
    local = evals.searcher("search=rules", con)
    assert automatic(query) == local(query)
    assert automatic.filters == local.filters
    with pytest.raises(SystemExit, match="search=check needs Jev"):
        evals.searcher("search=check", con)(query)


def test_jev_does_not_follow_redirects(monkeypatch):
    requests = []

    def respond(_handler, request):
        requests.append(request.full_url)
        headers = Message()
        headers["Location"] = "https://example.invalid/redirect"
        response = addinfourl(io.BytesIO(), headers, request.full_url, 302)
        response.msg = "Found"
        return response

    monkeypatch.setattr(smartbox, "jev_key", lambda: "test-key")
    monkeypatch.setattr(urllib.request.HTTPSHandler, "https_open", respond)
    with pytest.raises(OSError, match="redirect"):
        smartbox.ask_jev("beach")
    assert requests == [smartbox.JEV_URL]


@pytest.mark.parametrize("failure", ["invalid-json", "invalid-answer", "oversized"])
def test_bad_jev_replies_fall_back_to_local_search(monkeypatch, con, lib, failure):
    received = []

    def respond(request, timeout):
        questions = json.loads(request.data)["questions"]
        received.append(questions)
        if failure == "invalid-json":
            data = b"{"
        elif failure == "oversized":
            data = b" " * (smartbox.JEV_RESPONSE_MAX + 1)
        else:
            answers = {name: {"noul": True, "choice": "not-a-choice"} for name in questions}
            data = json.dumps({"answers": answers}).encode()
        return io.BytesIO(data)

    monkeypatch.setattr(smartbox, "jev_key", lambda: "test-key")
    stub_jev(monkeypatch, respond)
    query = f"snowy {failure} videos"
    assert smartbox.parse_query(con, query) == smartbox.parse_query(con, query, reader="rules")
    results = [{"uuid": lib["lisbon2"], "kind": "photo", "score": 0.5}]
    assert checks.check(con, query, results) == (results, False)
    assert len(received) == 2


@pytest.mark.parametrize("scope", ["browser", "server", "environment"])
def test_local_only_keeps_both_web_stages_local(monkeypatch, scope):
    monkeypatch.setattr(smartbox, "jev_key", lambda: "test-key")
    stub_jev(monkeypatch)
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
    stub_jev(monkeypatch)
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
