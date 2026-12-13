"""Search and photo viewer behaviors in headless Chrome with the synthetic library."""
from contextlib import closing
from pathlib import Path

import pytest

from server import Server
from test_browser import CHROME, tour

pytestmark = [pytest.mark.browser, pytest.mark.skipif(not Path(CHROME).exists(), reason="needs Google Chrome")]


def check(steps, route="", *, phone=False):
    width, height = (390, 844) if phone else (1440, 900)
    with closing(Server()) as server:
        errors = tour(f"http://localhost:{server.port}/{route}", width, height, phone, steps=steps)
    assert not errors, "\n".join(errors)


def test_empty_loading_and_failed_searches_do_not_retain_playable_results():
    check([
        ("prior search", "", 0.7),
        ("hold a new query", "if (!$('grid')._list.length || !$('rshow')) throw new Error('expected a prior slideshow'); "
         "const real = fetch; const wait = new Promise(resolve => window.releaseEmptySearch = resolve); "
         "window.fetch = async (url, ...args) => { if (String(url).includes('after=1901')) await wait; "
         "if (String(url).startsWith('/api/search?q=force-error')) return new Response(JSON.stringify({error:'Synthetic search failed.'}), {status:503}); "
         "return real(url, ...args); }; location.hash = 'search/beach?after=1901-01-01&before=1902-01-01'", 0.5),
        ("loading", "if ($('rshow') || $('grid')._list.length || R.results.length || !$('grid').hasAttribute('aria-busy')) "
         "throw new Error('prior media remains playable while loading'); releaseEmptySearch()", 0.6),
        ("empty", "if ($('rshow') || $('racts').children.length || $('grid')._list.length || !$('grid').textContent.includes('Nothing found')) "
         "throw new Error('empty search retained actions or results'); location.hash = 'search/force-error'", 0.6),
        ("failed", "if ($('rshow') || $('grid')._list.length || $('grid').hasAttribute('aria-busy') || "
         "!$('status').textContent.includes('Synthetic search failed.')) throw new Error('failed search retained stale controls')", 0),
    ], "#search/beach")


@pytest.mark.parametrize("phone", [False, True], ids=["desktop", "phone"])
def test_keyboard_grid_more_and_love_name_keep_the_intended_focus(phone):
    check([
        ("results", "", 0.7),
        ("focus a result", "localStorage.removeItem('who'); window.originTile = document.querySelectorAll('#grid .tileopen')[1]; "
         "if (!window.originTile.getAttribute('aria-label').startsWith('Open ') || !window.originTile.getAttribute('aria-label').includes(',')) "
         "throw new Error('missing photo context'); window.originTile.focus()", 0.15),
        ("open with Enter", "KEY:Enter", 0.4),
        ("viewer focus", "if (LB.at !== 1 || document.activeElement !== $('lbclose') || $('lbmath').getClientRects().length) "
         "throw new Error(`viewer result ${LB.at}, focus ${document.activeElement.id}, More ${$('lbmore').open}`); "
         "$('lbmore').querySelector('summary').focus()", 0.15),
        ("open More", "KEY:Enter", 0.2),
        ("More expanded", "if (!$('lbmore').open || !$('lbmath').getClientRects().length) throw new Error('More is inaccessible'); "
         "for (const action of $('lbmoreactions').querySelectorAll('button:not([hidden])')) { "
         "const rect = action.getBoundingClientRect(); if (rect.left < 0 || rect.right > innerWidth || !rect.width) "
         "throw new Error(`${action.id} is outside the viewport: ${rect.left}–${rect.right}`) }", 0),
        ("close More", "KEY:Escape", 0.15),
        ("Love name", "if ($('lbmore').open || !$('lb').classList.contains('on')) throw new Error('Escape closed the wrong thing'); "
         "$('lbpick').click()", 0.55),
        ("edit Love name", "if (document.activeElement !== $('lbwhoi')) throw new Error('name field was not focused'); "
         "$('lbwhoi').value='Sam'; $('lbwhoi').setSelectionRange(3,3)", 0.15),
        ("left moves cursor", "KEY:ArrowLeft", 0.15),
        ("protect active photo", "if ($('lbwho').hidden || LB.at !== 1 || $('lbwhoi').selectionStart !== 2) throw new Error('left did not edit text'); "
         "$('lbclose').focus(); $('lbclose').dispatchEvent(new KeyboardEvent('keydown', {key:'ArrowLeft', bubbles:true, isComposing:true})); "
         "if (LB.at !== 1) throw new Error('viewer handled an IME shortcut')", 0.15),
        ("close viewer", "KEY:Escape", 0.25),
        ("restore result focus", "if ($('lb').classList.contains('on') || document.activeElement !== window.originTile) "
         "throw new Error('focus did not return to the invoking tile')", 0),
    ], "#search/beach", phone=phone)


def test_portrait_is_available_from_more():
    check([
        ("person page", "", 0.8),
        ("open a tagged photo", "document.querySelector('#pyears .tileopen').click()", 0.4),
        ("More opens", "$('lbmore').querySelector('summary').click(); "
         "if (!$('lbportrait').getClientRects().length) throw new Error('portrait action not available'); $('lbportrait').click()", 0.6),
        ("choose the person if needed", "$('lbwho').querySelector('[data-w=Sam]')?.click()", 0.5),
        ("portrait saved", "if (!$('lbportrait').textContent.includes('✓ Sam')) throw new Error('portrait was not set')", 0),
    ], "#person/Sam", phone=True)


def test_filtered_frame_never_falls_back_to_unrelated_photos():
    check([
        ("Home", "", 0.7),
        ("empty filter", "const real = fetch; window.unrelated = 0; window.fetch = async (url, ...args) => { "
         "if (String(url).startsWith('/api/rediscover?n=30')) ++window.unrelated; "
         "if (String(url).startsWith('/api/search?q=bad-frame')) return new Response(JSON.stringify({error:'Synthetic lookup failed.'}), {status:503}); "
         "return real(url,...args) }; location.hash='frame/?person=No%20such%20person'", 0.6),
        ("empty frame can be closed", "if (!frameOn() || $('fempty').hidden || !$('fempty').textContent.includes('No photos match') || "
         "FR.list.length || window.unrelated || document.activeElement !== $('fclose')) throw new Error('filtered frame fell back or cannot be closed')", 0),
        ("exit", "KEY:Escape", 0.45),
        ("failing filter", "if (tab !== 'home') throw new Error('frame did not exit'); location.hash='frame/?q=bad-frame'", 0.55),
        ("error keeps empty frame", "if (!frameOn() || !$('fempty').textContent.includes('Synthetic lookup failed.') || FR.list.length || window.unrelated) "
         "throw new Error('failing frame fell back to the library')", 0),
    ])


def test_late_parse_and_page_of_results_leave_the_active_draft_intact():
    check([
        ("first results", "", 0.7),
        ("start paging", "const real = fetch; const more = new Promise(resolve => window.releaseMore = resolve); "
         "const parse = new Promise(resolve => window.releaseParse = resolve); "
         "window.fetch = async (url,...args) => { const path = String(url); if (path.startsWith('/api/search') && path.includes('k=96')) await more; "
         "if (path.startsWith('/api/parse?q=')) await parse; const r=await real(url,...args); if (!path.startsWith('/api/indexing')) return r; "
         "const data = await r.json(); data.results.generation += 1; return new Response(JSON.stringify(data)); }; "
         "if (!$('morebtn')) throw new Error('not enough results to page'); $('morebtn').click();", 0.35),
        ("new generation", "const tile = $('grid').querySelector('.tileopen'); tile.focus(); "
         "window.focusedPhoto = tile.closest('[data-photo]').dataset.photo; indexing()", 0.6),
        ("old page released", "if (R.k !== 48 || R.results.length !== 48 || document.activeElement.closest('[data-photo]')?.dataset.photo !== window.focusedPhoto) "
         "throw new Error('refresh did not finish in place'); releaseMore()", 0.5),
        ("start a smart parse", "if (R.k !== 48 || R.results.length !== 48) throw new Error('old page overwrote fresh results'); "
         "$('q').focus(); $('q').value = 'winter'; SMART.enabled = true; $('smart').checked = true; submit()", 0.35),
        ("continue editing", "$('q').value = 'unfinished draft'; releaseParse()", 0.55),
        ("draft and results remain", "if ($('q').value !== 'unfinished draft' || document.activeElement !== $('q') || "
         "$('status').textContent.includes('understanding') || $('grid').hasAttribute('aria-busy') || !R.results.length) "
         "throw new Error('canceled parse stranded the grid or replaced the draft')", 0),
    ], "#search/a%20photo")
