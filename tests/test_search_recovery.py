"""Recover zero-result searches through the browser with the synthetic index."""
from urllib.parse import quote

import pytest

from test_search_interactions import check, pytestmark


@pytest.mark.parametrize("phone", [False, True], ids=["desktop", "phone"])
def test_relax_one_filter_preserves_quoted_words_and_history(phone, con, lib):
    con.execute("insert into texts values (?, 'OnlyHere', '')", (lib["beach0"],))
    con.commit()
    query = quote('"OnlyHere"')
    check([
        ("empty search", "", 0.7),
        ("inspect recovery actions",
         "if (R.results.length || !$('grid').textContent.includes('quoted words')) throw new Error('expected a quoted miss'); "
         "const links = [...$('grid').querySelectorAll('[data-relax-filter]')]; "
         "if (links.map(a => a.dataset.relaxFilter).join() !== 'person,place,after') throw new Error('incorrect recovery actions'); "
         "$('smartlocal').checked = true; $('smartlocal').dispatchEvent(new Event('change')); "
         "$('smart').checked = true; const real = fetch; window.parseCalls = 0; "
         "window.fetch = (url,...args) => { if (String(url).startsWith('/api/parse?q=')) window.parseCalls++; "
         "return real(url,...args) }; links.find(a => a.dataset.relaxFilter === 'after').focus()", 0.15),
        ("remove start date", "KEY:Enter", 0.7),
        ("keep quoted words, other filters and privacy",
         f"if (R.results.length !== 1 || R.results[0].uuid !== '{lib['beach0']}') throw new Error('wrong results'); "
         "if (R.q !== '\"OnlyHere\"' || F.person !== 'Sam' || F.place !== 'Cannon Beach' || F.after || "
         "[...AUTO].join() !== 'place') throw new Error('changed more than one filter'); "
         "if (!$('smartlocal').checked || !$('smart').checked || window.parseCalls) throw new Error('reparsed the search'); "
         "if (document.activeElement !== $('rtitle')) throw new Error('focus was lost on navigation'); history.back()", 0.7),
        ("restore original empty search",
         "if (R.results.length || F.after !== '2025-01-01' || !AUTO.has('after') || "
         "!$('grid').querySelector('[data-relax-filter=after]')) throw new Error('Back did not restore the original search'); "
         "$('grid').querySelector('[data-edit-search]').focus()", 0.15),
        ("edit words", "KEY:Enter", 0.2),
        ("focus search input",
         "if (document.activeElement !== $('q') || $('q').selectionStart !== 0 || $('q').selectionEnd !== $('q').value.length "
         "|| !$('q').value.includes('OnlyHere')) throw new Error('did not focus and select the current query'); "
         "if (F.after !== '2025-01-01' || window.parseCalls) throw new Error('editing changed the search')", 0),
    ], f"#search/{query}?person=Sam&place=Cannon+Beach&after=2025-01-01&auto=after,place", phone=phone)


def test_quoted_miss_without_filters_can_edit_the_search():
    query = quote('"a missing phrase"')
    check([
        ("quoted miss", "", 0.7),
        ("edit available",
         "if (R.results.length || $('grid').querySelector('[data-relax-filter]') || "
         "!$('grid').textContent.includes('quoted words') || !$('grid').querySelector('[data-edit-search]')) "
         "throw new Error('offered to change a filter that was never applied')", 0),
    ], f"#search/{query}", phone=True)


def test_relaxing_last_filter_is_an_explicit_browsing_action():
    check([
        ("empty filter", "", 0.7),
        ("still filtered", "const link = $('grid').querySelector('[data-relax-filter=person]'); "
         "if (R.results.length || link?.hash !== '#search/') throw new Error('missing action for the last filter'); "
         "link.click()", 0.7),
        ("browse the results", "if (!R.results.length || F.person || location.hash !== '#search/') "
         "throw new Error('explicit removal did not show results'); history.back()", 0.7),
        ("back to the empty filter", "if (R.results.length || F.person !== 'No such person') "
         "throw new Error('Back did not restore the filter-only search')", 0),
    ], "#search/?person=No+such+person")


def test_empty_index_reports_indexing_instead_of_relaxing_filters(con):
    con.execute("delete from photos")
    con.commit()
    check([
        ("empty index", "", 0.7),
        ("indexing notice",
         "if (!$('grid').textContent.includes('as they’re indexed') || $('grid').querySelector('.search-recovery')) "
         "throw new Error('offered search recovery before there were indexed photos')", 0),
    ], "#search/a%20beach?person=Sam")
