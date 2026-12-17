"""Accessible search and viewer controls exercised in headless Chrome."""

import pytest

from test_search_interactions import check, pytestmark


@pytest.mark.parametrize("phone", [False, True], ids=["desktop", "phone"])
def test_search_suggestions_and_filter_disclosure_have_keyboard_focus(phone):
    check([
        ("home", "", 0.6),
        ("type in the combobox",
         "const q = $('q'); q.focus(); q.value = 'Sam'; q.dispatchEvent(new Event('input', {bubbles: true}))", 0.3),
        ("move through suggestions",
         "const q = $('q'); const previous = q.getAttribute('aria-activedescendant'); "
         "q.dispatchEvent(new KeyboardEvent('keydown', {key:'ArrowDown', bubbles:true})); "
         "const selected = $(q.getAttribute('aria-activedescendant')); "
         "if (q.getAttribute('aria-expanded') !== 'true' || q.getAttribute('aria-controls') !== 'sugg' || "
         "!previous || !selected || selected.id === previous || selected.getAttribute('aria-selected') !== 'true' || "
         "document.activeElement !== q) throw new Error('the combobox did not expose the active suggestion')", 0.1),
        ("dismiss suggestions", "KEY:Escape", 0.15),
        ("check collapse",
         "if ($('q').getAttribute('aria-expanded') !== 'false' || $('q').hasAttribute('aria-activedescendant') || "
         "document.activeElement !== $('q')) throw new Error('dismissal left stale suggestion state'); "
         "$('q').dispatchEvent(new KeyboardEvent('keydown', {key:'ArrowUp', bubbles:true})); "
         "const last = $('sugg').querySelector('a:last-child'); "
         "if (last.id !== $('q').getAttribute('aria-activedescendant')) throw new Error('ArrowUp did not select the last suggestion')", 0),
        ("dismiss reopened suggestions", "KEY:Escape", 0.15),
        ("tab to the filter button", "KEY:Tab", 0.15),
        ("open filters with the keyboard", "KEY:Enter", 0.2),
        ("edit a filter draft",
         "if ($('ftoggle').getAttribute('aria-expanded') !== 'true' || $('ftoggle').getAttribute('aria-controls') !== 'fpanel' "
         "|| document.activeElement !== $('fperson')) throw new Error('keyboard disclosure did not expose filters'); "
         "$('fperson').value = 'Draft person'", 0),
        ("dismiss filters", "KEY:Escape", 0.15),
        ("restore filter toggle focus", "if ($('ftoggle').getAttribute('aria-expanded') !== 'false' || F.person || "
         "document.activeElement !== $('ftoggle')) throw new Error('closing applied the draft or lost focus')", 0),
        ("reopen the filter disclosure", "KEY:Enter", 0.2),
        ("apply a filter", "if ($('fperson').value) throw new Error('canceled draft was kept'); $('fperson').value = 'Sam'", 0),
        ("submit filters", "KEY:Enter", 0.6),
        ("announce results", "if (F.person !== 'Sam' || $('status').getAttribute('role') !== 'status' || "
         "document.activeElement !== $('ftoggle')) throw new Error('filter action lost focus or results status')", 0),
    ], phone=phone)


@pytest.mark.parametrize("phone", [False, True], ids=["desktop", "phone"])
def test_viewer_isolates_background_and_preserves_focus_in_nested_dialog(phone):
    check([
        ("search", "", 0.7),
        ("prepare viewer trigger",
         "const tiles = $('grid').querySelectorAll('.tileopen'); window.viewerTrigger = tiles[tiles.length - 2]; "
         "window.viewerTrigger.focus(); $('indexing').inert = true", 0.15),
        ("open viewer", "KEY:Enter", 0.5),
        ("check modal isolation",
         "if (!document.querySelector('header').inert || !document.querySelector('main').inert || "
         "document.activeElement !== $('lbclose')) throw new Error('viewer did not isolate background or take focus'); "
         "$('q').focus(); if (document.activeElement !== $('lbclose')) throw new Error('background took focus'); "
         "dispatchEvent(new KeyboardEvent('keydown', {key:'?'})); if (!$('keys').hidden) throw new Error('opened inert shortcuts'); "
         "for (const b of [$('lbclose'), $('lbnext')]) { const r = b.getBoundingClientRect(); "
         "if (!r.width || (matchMedia('(pointer: coarse)').matches && (r.width < 44 || r.height < 44))) "
         "throw new Error('viewer control is too small'); } $('lbnext').focus()", 0.15),
        ("next photo", "KEY:Enter", 0.5),
        ("last photo focus",
         "if (LB.at !== LB.list.length - 1 || document.activeElement !== $('lbprev')) throw new Error('focus fell off last photo'); "
         "const related = $('lbsims').querySelector('button'); "
         "if (!related || !related.getAttribute('aria-label')) throw new Error('related thumbnail is not named'); "
         "$('lbaround').focus()", 0.15),
        ("open nested dialog", "KEY:Enter", 0.5),
        ("nested modal keeps viewer available",
         "if (!$('arounddialog').open || !$('arounddialog').contains(document.activeElement) || "
         "!document.querySelector('main').inert) throw new Error('nested modal lost focus or isolation')", 0),
        ("close nested dialog", "KEY:Escape", 0.3),
        ("return to viewer control",
         "if ($('arounddialog').open || document.activeElement !== $('lbaround')) throw new Error('did not return to viewer'); "
         "localStorage.removeItem('who'); $('lbpick').focus()", 0.15),
        ("open Love name form", "KEY:Enter", 0.5),
        ("name field has focus and label",
         "if (document.activeElement !== $('lbwhoi') || !$('lbwhoi').getAttribute('aria-label')) "
         "throw new Error('Love name field is unavailable')", 0),
        ("close Love name form", "KEY:Escape", 0.25),
        ("return to Love and choose a related photo",
         "if (!$('lbwho').hidden || document.activeElement !== $('lbpick')) throw new Error('Love name form lost focus'); "
         "const related = $('lbsims').querySelector('button'); window.viewerPhoto = LB.list[LB.at].uuid; related.focus()", 0.15),
        ("open related photo", "KEY:Enter", 0.65),
        ("related photo ready", "if (LB.list[LB.at].uuid === window.viewerPhoto || !$('lbtrail').querySelector('button')) "
         "throw new Error('related photos and the return trail are not keyboard operable')", 0),
        ("close viewer", "KEY:Escape", 0.3),
        ("restore prior focus and inert state",
         "if (document.querySelector('header').inert || document.querySelector('main').inert || !$('indexing').inert || "
         "document.activeElement !== window.viewerTrigger) throw new Error('closing viewer did not restore the page')", 0),
    ], "#search/beach", phone=phone)
