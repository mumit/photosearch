"""Search and photo viewer behaviors in headless Chrome with the synthetic library."""
from contextlib import closing
from pathlib import Path

import pytest

from server import Server
from test_browser import CHROME, tour

pytestmark = [pytest.mark.browser, pytest.mark.skipif(not Path(CHROME).exists(), reason="needs Google Chrome")]


def check(steps, route="", *, phone=False, phone_width=390):
    width, height = (phone_width, 844) if phone else (1440, 900)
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


@pytest.mark.parametrize("phone", [False, True], ids=["desktop", "phone"])
def test_visual_examples_preserve_the_search_and_reset_the_original_page(phone):
    check([
        ("open a checked search", "const real = fetch; window.refineRequests = []; window.baseLoads = 0; "
         "window.fetch = async (url, opts) => { const path = String(url); "
         "if (path === '/api/refine') window.refineRequests.push(JSON.parse(opts.body)); "
         "if (!path.startsWith('/api/search?q=beach&')) return real(url, opts); "
         "window.baseLoads++; const r = await real(url, opts); const data = await r.json(); "
         "data.checked = true; return new Response(JSON.stringify(data)) }; "
         "location.hash = 'search/beach?after=2018-01-01&exclude=dog'", 0.7),
        ("turn on refinement", "if (!R.meta.checked || R.k !== 48) throw new Error('expected a checked baseline'); "
         "window.origin = R.meta; window.refineHash = location.hash; $('rftoggle').focus()", 0.1),
        ("enable with keyboard", "KEY:Enter", 0.2),
        ("choose a positive example", "if ($('rrefine').hidden || document.activeElement !== $('rfsummary') || "
         "$('rftoggle').getAttribute('aria-expanded') !== 'true' || $('rftoggle').textContent !== 'Exit refinement') "
         "throw new Error('refinement did not open'); "
         "window.marked = $('grid')._list.filter(x => x.kind === 'photo')[22].uuid; "
         "const tile = $('grid').querySelector(`[data-photo=\"${window.marked}\"] .tileopen`); "
         "tile.scrollIntoView({block:'center'}); tile.click(); "
         "for (const id of ['lbrefplus', 'lbrefminus']) { const rect = $(id).getBoundingClientRect(); "
         "if (rect.left < 0 || rect.right > innerWidth || rect.height < 44) throw new Error('inaccessible action'); } "
         "$('lbrefplus').focus()", 0.15),
        ("mark with keyboard", "KEY:Enter", 0.5),
        ("refined grid", "if ($('lb').classList.contains('on') || $('rfchips').children.length !== 1 || "
         "$('racts').querySelector('a[href^=\"#album/new\"]') || R.meta.checked || R.meta === window.origin || "
         "document.activeElement !== $('rfsummary') || $('rftoggle').textContent !== 'Exit and reset') "
         "throw new Error('positive example did not apply'); "
         "const gridTop = $('grid').getBoundingClientRect().top; if (gridTop <= 0 || gridTop >= innerHeight) "
         "throw new Error('refinement left the top results offscreen'); "
         "const req = window.refineRequests[0]; if (location.hash !== window.refineHash || req.search.q !== 'beach' || "
         "req.search.after !== '2018-01-01' || req.search.exclude !== 'dog' || req.more[0] !== window.marked || req.less.length) "
         "throw new Error('search inputs changed'); $('morebtn').click()", 0.5),
        ("refined paging and negative mark", "if (R.k !== 96 || R.loading || $('grid').hasAttribute('aria-busy') || "
         "$('rftoggle').disabled || window.refineRequests[1].more[0] !== window.marked) throw new Error('refined paging failed'); "
         "window.secondMark = $('grid')._list.find(x => x.kind === 'photo' && x.uuid !== window.marked).uuid; "
         "$('grid').querySelector(`[data-photo=\"${window.secondMark}\"] .tileopen`).click(); $('lbrefminus').click()", 0.5),
        ("remove an example", "if ($('rfchips').children.length !== 2 || window.refineRequests[2].less[0] !== window.secondMark || "
         "!$('rfchips').lastElementChild.getAttribute('aria-label').includes('Less like this')) throw new Error('missing negative chip'); "
         "$('rfchips').lastElementChild.click()", 0.5),
        ("undo removal", "if ($('rfchips').children.length !== 1) throw new Error('remove failed'); $('rfundo').click()", 0.5),
        ("reset", "if ($('rfchips').children.length !== 2) throw new Error('undo failed'); $('rfreset').click()", 0.2),
        ("exact baseline", "if (R.meta !== window.origin || R.k !== 48 || !$('status').textContent.includes('Checked by Jev') || "
         "$('rfchips').children.length || window.baseLoads !== 1 || window.refineRequests.length !== 5 || "
         "location.hash !== window.refineHash) throw new Error('reset fetched or failed to restore the original page'); "
         "$('grid').querySelector('.tileopen').click(); $('lbrefplus').click()", 0.45),
        ("exit and reset", "$('rftoggle').click(); if (!$('rrefine').hidden || R.meta !== window.origin || "
         "$('rftoggle').textContent !== 'Refine results' || document.activeElement !== $('rftoggle')) "
         "throw new Error('exit did not restore the original results or focus')", 0),
    ], phone=phone, phone_width=375)


def test_late_visual_feedback_cannot_replace_a_new_search():
    check([
        ("beach results", "", 0.6),
        ("hold refinement", "const real = fetch; const wait = new Promise(ok => window.releaseRefine = ok); "
         "window.fetch = async (url, opts) => { if (url === '/api/refine') await wait; return real(url, opts) }; "
         "$('rftoggle').click(); $('grid').querySelector('.tileopen').click(); $('lbrefplus').click()", 0.25),
        ("switch queries while busy", "if (!$('grid').hasAttribute('aria-busy')) throw new Error('refinement never started'); "
         "location.hash = 'search/dog?kind=video'", 0.55),
        ("release old ranking", "window.releaseRefine()", 0.45),
        ("video results only", "if (R.q !== 'dog' || R.loading || !R.results.length || R.results.some(x => x.kind !== 'video') || "
         "!$('rrefine').hidden || $('rftoggle') || $('grid').hasAttribute('aria-busy')) throw new Error('old refinement replaced the current search')", 0),
    ], "#search/beach")
