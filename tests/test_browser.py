"""Every view of the web page in headless Chrome, at desktop and phone size, against the made-up library: no JavaScript
errors, nothing wider than the screen. Slow (a few minutes) and needs Chrome, so it only runs when asked:

    uv run pytest -m browser                          # PHOTOSEARCH_SHOTS=dir also saves a screenshot of every step
"""
import asyncio, base64, json, os, shutil, subprocess, tempfile, time, urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from threading import Event
from urllib.parse import urlencode, urljoin

import numpy as np
import pytest

from photosearch import albums, evals, lan, stories, why
from photosearch.search import search
from library import axis, noise, unit
from server import Server

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
pytestmark = [pytest.mark.browser, pytest.mark.skipif(not Path(CHROME).exists(), reason="needs Google Chrome")]

# throws, so the step fails, unless this element is on top all over the screen (a 5 x 5 grid of points)
ON_TOP = ("for (let i = 1; i < 6; i++) for (let j = 1; j < 6; j++) {{ const e = document.elementFromPoint(innerWidth * i / 6, innerHeight * j / 6); "
          "if (!e?.closest('#{}')) throw new Error('covered by ' + e?.tagName + '#' + e?.id + '.' + e?.className) }}")


def beach_corner(im):
    """The fake model's squares for Why?: a beach in the top left corner of every photo."""
    rng = np.random.default_rng(5)
    T = np.stack([unit(noise(rng, 1)) for _ in range(24)])
    for i in (0, 1, 6, 7):
        T[i] = unit(axis("beach") + 0.3 * T[i])
    return T, 6, 4


# (name, JavaScript to run, seconds to wait after)
STEPS = [
    ("home", "", 5),
    ("home-scroll", "scrollTo(0, 700)", 1),
    ("home-people", "document.getElementById('peopleshelf').scrollIntoView({block:'center'})", 1),
    ("home-cal", "document.getElementById('calbox').scrollIntoView({block:'center'})", 1),
    ("cal-hover", "[...document.querySelectorAll('.calg i[style]')].at(-2).dispatchEvent(new PointerEvent('pointerover',{bubbles:true}))", 1),
    ("day", "[...document.querySelectorAll('.calg i[style]')].at(-2).click()", 3),
    ("suggest", "scrollTo(0,0); const q=document.getElementById('q'); q.focus(); q.value='sa'; q.dispatchEvent(new Event('input'))", 2),
    ("search", "document.getElementById('sugg').classList.remove('on'); location.hash='search/'+encodeURIComponent('sunset at the beach')", 3),
    ("by-date", "document.querySelector('.seg [data-s=date]').click()", 1),
    ("lightbox", "document.querySelector('.seg [data-s=best]').click(); document.querySelector('#grid .tile').click()", 3),
    ("why", "document.getElementById('lbwhy').click()", 2),
    ("why-shown", "if (!document.querySelector('#whypanel .wsees span') || !document.querySelector('#whypanel .wrow')) throw new Error('no why panel'); "
                  "if (!document.getElementById('lbimg').style.webkitMaskImage) throw new Error('no heat map')", 0),
    ("around-open", "window.aroundY = window.scrollY; window.aroundHash = location.hash; "
                    "window.aroundUuid = LB.list[LB.at].uuid; document.getElementById('lbaround').click()", 1),
    ("around-widen", "if (!document.getElementById('arounddialog').open) throw new Error('no nearby dialog'); "
                     "document.querySelector('#aroundranges [data-window=\"7d\"]').click()", 1),
    ("around-neighbor", "document.querySelector('#aroundresults [data-neighbor]').click(); "
                        "if (LB.list[LB.at].uuid === window.aroundUuid || document.getElementById('lbreturn').hidden) "
                        "throw new Error('did not open a nearby photo')", 1),
    ("around-back", "document.getElementById('lbreturn').click(); "
                    "if (document.getElementById('arounddialog').open || !document.getElementById('lb').classList.contains('on') || "
                    "window.scrollY !== window.aroundY || location.hash !== window.aroundHash || LB.list[LB.at].uuid !== window.aroundUuid) "
                    "throw new Error('did not return to the original photo and search')", 1),
    ("wander", "document.querySelector('#lbsims img').click()", 3),
    ("wander-no-why", "if (!document.getElementById('lbwhy').hidden || !document.getElementById('whypanel').hidden) throw new Error('why on a look-alike')", 0),
    ("love-who", "localStorage.removeItem('who'); document.getElementById('lbpick').click()", 2),
    ("love", "if (document.getElementById('lbwho').hidden) throw new Error('no who chooser'); "
             "document.getElementById('lbwhoi').value='Sam'; document.getElementById('lbwho').requestSubmit()", 2),
    ("loved", "if (!document.getElementById('lbpick').classList.contains('on') || !document.getElementById('lbpick').textContent.includes('Sam')) "
              "throw new Error('not loved: ' + document.getElementById('lbpick').textContent)", 0),
    ("filtered", "lbOff(); location.hash='search/?person=Sam'", 3),
    ("filters", "document.getElementById('ftoggle').click()", 1),
    ("person", "closePanel(); location.hash='person/Sam'", 3),
    ("person-scroll", "scrollTo(0, 650)", 1),
    ("portrait", "scrollTo(0,0); document.querySelector('#pyears .tile').click(); setTimeout(()=>{ document.getElementById('lbportrait').click(); "
                 "setTimeout(()=>document.querySelector('#lbwho [data-w]')?.click(), 400) }, 800)", 3),
    ("portrait-set", "if (!document.getElementById('lbportrait').textContent.includes('✓')) throw new Error('not set: ' + "
                     "document.getElementById('lbportrait').textContent)", 0),
    ("lightbox-day", "scrollTo(0,0); document.querySelector('#pyears .tile').click(); setTimeout(()=>document.querySelector('#lbmode [data-w=day]').click(), 800)", 3),
    ("world", "lbOff(); location.hash='world'", 5),
    ("world-region", "document.querySelector('#wregions [data-k=\"1\"]').click()", 3),
    ("world-sheet", "const c=[...WM.cells].sort((a,b)=>b.n-a.n)[0]; openPlace({cells:[c], n:c.n, head:c})", 3),
    ("world-photo", "document.querySelector('#wgrid .tile').click()", 2),
    ("world-photo-top", ON_TOP.format("lb"), 0),  # the map once covered photos opened from it
    ("world-slideshow", "lbOff(); document.getElementById('wplay').click()", 3),
    ("world-slideshow-top", ON_TOP.format("frame") + "; closeFrame()", 1),
    ("galaxy", "location.hash='galaxy/beach'", 12),
    ("galaxy-grow", "document.getElementById('gplay').click()", 4),
    ("galaxy-person", "stopGrow(); setUpto(null); location.hash='galaxy/?person=Sam'", 3),
    ("time-empty", "location.hash='time'", 2),
    ("time", "location.hash='time/birthday%20cake'", 4),
    ("time-person", "location.hash='time/?person=Alex'", 4),
    ("time-flip", "document.querySelector('#tspeed [data-v=flip]').click(); document.getElementById('tplay').click()", 2),
    ("time-who", "stopPlay(); document.getElementById('twho').click()", 1),
    ("play", "location.hash='play'", 2),
    ("players", "for (const n of ['Ana','Ben']) { document.getElementById('pname').value=n; document.getElementById('addp').requestSubmit(); }", 1),
    ("game-first", "document.querySelector('.card[data-mode=first]').click()", 4),
    ("game-reveal", "document.querySelector('.pair figure').click()", 2),
    ("game-year", "localStorage.removeItem('players'); playMenu(); document.querySelector('.card[data-mode=year]').click()", 3),
    ("detective", "playMenu(); document.getElementById('detcard').click()", 2),
    ("thennow", "playMenu(); document.getElementById('tncard').click()", 3),
    ("thennow-next", "document.getElementById('tnnext')?.click()", 2),
    ("thennow-person", "document.querySelector('#tnby [data-by=person]').click()", 3),
    ("recreate", "playMenu(); document.getElementById('rccard').click()", 3),
    ("recreate-pick", "document.querySelector('.rcadd')?.click()", 2),
    ("recreate-todo", "document.querySelector('#rctabs [data-t=todo]').click()", 2),
    ("judge", "location.hash='judge'", 2),
    ("judge-sheet", "document.querySelector('.jrun').click()", 2),
    ("judge-tap", "document.querySelector('.jrow[data-r=x] figure').click(); document.querySelector('#jfirst [data-v=x]').click(); "
                  "if (!document.querySelector('.jrow figure.fit')) throw new Error('no fit mark')", 1),
    ("judge-next", "document.getElementById('jnext').click()", 2),
    ("judge-last", "if (!document.querySelector('.jq').textContent.includes('snow')) throw new Error('not the second search'); "
                   "document.getElementById('jnext').click()", 3),
    ("judge-results", "if (!document.querySelector('.jres')) throw new Error('no results')", 0),
    ("math", "location.hash='math'; document.getElementById('mtext').value='a street'; document.getElementById('mplus').value='snow'; runMath()", 3),
    ("search-more", "location.hash='search/'+encodeURIComponent('a photo'); setTimeout(()=>document.getElementById('morebtn')?.click(), 2000)", 4),
    ("frame", "document.getElementById('rshow').click()", 3),
    ("frame-ambient", "closeFrame(); location.hash='frame'", 3),
    ("frame-pick", "setTimeout(()=>document.getElementById('fsrc').click(), 500)", 2),
    ("frame-person", "location.hash='frame/?person=Sam'", 3),
    ("frame-picks", "location.hash='frame/?picks=1'", 3),
    ("frame-picks-by", "if (!document.getElementById('fby').textContent.includes('Sam')) throw new Error('no picker in the frame')", 0),
    ("home-picks", "location.hash='home'; setTimeout(()=>document.getElementById('pickbox').scrollIntoView({block:'center'}), 1500)", 3),
    ("home-picks-shown", "if (document.getElementById('pickbox').hidden || !document.querySelector('#pickshelf .tile')) throw new Error('no family picks on home')", 0),
    ("keys", "closeFrame(); setTimeout(()=>dispatchEvent(new KeyboardEvent('keydown',{key:'?'})), 800)", 2),
    ("stories", "dispatchEvent(new KeyboardEvent('keydown',{key:'Escape'})); location.hash='stories'", 3),
    ("edit", "location.hash='edit/trip-2025-03-10'", 4),
    ("albums", "location.hash='albums'", 3),
    ("clutter", "location.hash='clutter'", 3),
    ("clutter-papers", "document.querySelector('#clukinds [data-k=papers]').click()", 2),
    ("album-search", "location.hash='search/beach'", 3),
    ("album-new", "document.querySelector('#racts a[href^=\"#album/new\"]').click()", 4),
    ("album-teach", "document.querySelector('#albgrid .tile .tacts [data-a=out]').click()", 3),
    ("album-strict", "const r=document.getElementById('albn'); r.value=5; r.dispatchEvent(new Event('input'))", 2),
    ("album-miss", "document.getElementById('albmiss').scrollIntoView()", 1),
    ("album-create", "scrollTo(0,0); document.getElementById('albsave').click()", 3),
    ("album-edit", "const r=document.getElementById('albn'); r.value=6; r.dispatchEvent(new Event('input'))", 2),
    ("album-new-again", "location.hash='search/beach'; setTimeout(()=>document.querySelector('#racts a[href^=\"#album/new\"]').click(), 2000)", 4),
    ("album-new-left", "location.hash='home'", 2),  # a new album is saved only by its button: leaving it once saved it, and bounced back
    ("album-new-not-saved", "if (location.hash !== '#home' || document.documentElement.dataset.view !== 'home') throw new Error('kept on ' + location.hash)", 0),
    ("albums-list", "location.hash='albums'", 3),
    ("cleanup", "location.hash='cleanup'", 4),
    ("cleanup-keep", "document.querySelector('.clg figure:not(.keep)').click()", 2),
    ("cleanup-similar", "document.querySelector('#cllevel [data-l=similar]').click()", 3),
    ("phone", "location.hash='home'; setTimeout(()=>document.getElementById('phonebtn').click(), 1500)", 3),
]

OVERFLOW = """document.documentElement.scrollWidth > innerWidth + 1 ? [...document.querySelectorAll('body *')].filter(e => {
  const r = e.getBoundingClientRect();
  return r.width && r.right > innerWidth + 1 && getComputedStyle(e).position !== 'fixed' && !e.closest('.shelf,#strip,#lbsims,.strip,#fchips');
}).slice(0, 4).map(e => e.tagName + '#' + e.id + '.' + e.className) : null"""


def tour(url, width, height, phone, shots=None, steps=STEPS, reduced_motion=False, before_load=None,
         landing_path=None):
    """Problems found, as text: [] when every step was clean."""
    import websockets
    profile = tempfile.mkdtemp(prefix="photosearch-chrome-")
    active_port = Path(profile) / "DevToolsActivePort"
    chrome = subprocess.Popen([CHROME, "--headless", "--disable-gpu", "--hide-scrollbars", "--remote-debugging-port=0",
                               "--disable-background-networking", "--disable-component-update", "--no-first-run",
                               "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1",
                               f"--user-data-dir={profile}", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    problems = []
    try:
        for _ in range(100):
            try:
                port, _ = active_port.read_text().split("\n", 1)
                with urllib.request.urlopen(f"http://127.0.0.1:{int(port)}/json", timeout=1) as response:
                    tabs = json.load(response)
            except (OSError, ValueError):  # Chrome may still be writing the port file
                tabs = []
            ws_url = next((t.get("webSocketDebuggerUrl") for t in tabs if t["type"] == "page"), None)
            if ws_url:
                break
            time.sleep(0.1)
        else:
            return ["Chrome did not open a page target"]

        async def run():
            async with websockets.connect(ws_url, max_size=80_000_000) as ws:
                n, step = 0, "load"
                loaded = set()
                committed = {}

                async def receive():
                    message = json.loads(await ws.recv())
                    event = message.get("method")
                    if event == "Runtime.exceptionThrown":
                        d = message["params"]["exceptionDetails"]
                        problems.append(f"{step}: JS error {d.get('exception', {}).get('description', d.get('text'))}")
                    if event == "Runtime.consoleAPICalled" and message["params"]["type"] == "error":
                        problems.append(f"{step}: console.error {[a.get('value', a.get('description')) for a in message['params']['args']]}")
                    if event == "Page.lifecycleEvent":
                        params = message["params"]
                        if params["name"] == "load":
                            loaded.add((params["frameId"], params["loaderId"]))
                    if event == "Page.frameNavigated":
                        frame = message["params"]["frame"]
                        committed[frame["id"], frame["loaderId"]] = frame["url"]
                    return message

                async def cmd(method, **params):
                    nonlocal n; n += 1; i = n
                    await ws.send(json.dumps(dict(id=i, method=method, params=params)))
                    while True:
                        m = await receive()
                        if m.get("id") == i:
                            return m.get("result", m)

                async def ev(js):
                    r = await cmd("Runtime.evaluate", expression=js, returnByValue=True, awaitPromise=True)
                    if "exceptionDetails" in r:
                        problems.append(f"{step}: step failed: {r['exceptionDetails'].get('exception', {}).get('description', '')[:200]}")
                    return r.get("result", {}).get("value")

                await cmd("Runtime.enable")
                await cmd("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=2 if phone else 1, mobile=phone)
                if phone:
                    await cmd("Emulation.setTouchEmulationEnabled", enabled=True)
                if reduced_motion:
                    await cmd("Emulation.setEmulatedMedia", features=[dict(name="prefers-reduced-motion", value="reduce")])
                await cmd("Page.enable")
                await cmd("Page.setLifecycleEventsEnabled", enabled=True)
                await cmd("Page.addScriptToEvaluateOnNewDocument", source="""
                  addEventListener("securitypolicyviolation", event => console.error(event.violatedDirective, event.blockedURI));
                """ + (before_load or ""))
                try:
                    async with asyncio.timeout(30):
                        navigation = await cmd("Page.navigate", url=url)
                        if not navigation.get("loaderId") or navigation.get("errorText"):
                            problems.append(f"load: navigation failed ({navigation.get('errorText', 'no document loader')})")
                            return
                        frame_id = navigation["frameId"]
                        if landing_path is None:
                            # Match this navigation so the initial about:blank load can't start the tour.
                            while (frame_id, navigation["loaderId"]) not in loaded:
                                await receive()
                        else:
                            # A scripted redirect can replace the original loader before it reaches load.
                            destination = urljoin(url, landing_path)
                            while not any(key[0] == frame_id and committed.get(key) == destination for key in loaded):
                                await receive()
                except TimeoutError:
                    problems.append("load: Chrome did not finish loading the page within 30 seconds")
                    return
                for step, js, wait in steps:
                    if js.startswith("KEY:"):
                        key = js[4:]
                        code = {"ArrowLeft": 37, "Enter": 13, "Escape": 27, "Tab": 9}[key]
                        for kind in ("keyDown", "keyUp"):
                            char = {"text": "\r"} if key == "Enter" and kind == "keyDown" else {}
                            await cmd("Input.dispatchKeyEvent", type=kind, key=key, code=key, windowsVirtualKeyCode=code, **char)
                    elif js:
                        await ev(f"{{ {js}; 1 }}")
                    await asyncio.sleep(wait)
                    if over := await ev(OVERFLOW):
                        problems.append(f"{step}: wider than the screen: {over}")
                    if (iw := await ev("innerWidth")) != width:
                        problems.append(f"{step}: the page widened the viewport to {iw}")
                    if shots:
                        s = await cmd("Page.captureScreenshot", format="jpeg", quality=70)
                        Path(shots, f"{width}-{step}.jpg").write_bytes(base64.b64decode(s["data"]))
        asyncio.run(run())
    finally:
        chrome.kill(); chrome.wait()
        shutil.rmtree(profile, ignore_errors=True)
    return problems


def test_hash_change_while_page_scripts_are_loading(monkeypatch):
    early_route = Event()
    srv = Server()
    try:
        handler = srv.httpd.RequestHandlerClass
        serve = handler.do_GET

        def hold_frame_script(request):
            if request.path == "/js/frame.js":
                early_route.wait(10)
            elif request.path == "/api/startup?early-route=1":
                early_route.set()
            serve(request)

        monkeypatch.setattr(handler, "do_GET", hold_frame_script)
        before_load = """
          const earlyRoute = setInterval(() => {
            if (typeof submit !== "function") return;
            clearInterval(earlyRoute);
            window.changedBeforeFrame = typeof frameOff === "undefined";
            addEventListener("hashchange", () => fetch("/api/startup?early-route=1"), {once: true});
            location.hash = "search/beach";
          }, 10);
        """
        steps = [
            ("show search results", "", 0.5),
            ("honor the early route",
             "if (!window.changedBeforeFrame || R.q !== 'beach' || !R.results.length) "
             "throw new Error('did not show results for the route set before frame.js loaded')", 0),
        ]
        problems = tour(f"http://localhost:{srv.port}/", 1440, 900, False, steps=steps,
                        reduced_motion=True, before_load=before_load)
        assert early_route.is_set()
        assert not problems, "\n".join(problems)
    finally:
        srv.close()


def test_album_search_and_guest_preview_on_phone(lib, con):
    from library import axis

    con.execute("insert into texts values(?, 'OnlyHere', '')", (lib["beach0"],))
    con.execute("update photos set vec=? where uuid=?", (axis("snow").tobytes(), lib["video"]))
    con.execute("insert into clips values(?, 'frame', 6, ?)", (lib["video"], axis("dog").tobytes()))
    con.commit()
    srv = Server()
    try:
        steps = [
            ("quote search", "", 1),
            ("quote album", "if (R.results.length !== 1) throw new Error('wrong literal search'); "
             "document.querySelector('#racts a.pill').click()", 1),
            ("quote membership", "if (!document.querySelector('#albgrid .tile') || AL.scored || AL.ranked.length !== 1) "
             "throw new Error('wrong literal album'); document.getElementById('albsave').click()", 1),
            ("guest preview", "if ($('albcount').textContent !== '1 item') throw new Error('wrong singular count'); "
             "SERVER.lan = {pause_when_stale: true}; document.getElementById('albshare').click()", 1),
            ("guest selection", "if (document.querySelectorAll('#albguestgrid .tile').length !== 1 || "
             f"!document.querySelector('#albguestgrid .tile img')?.src.includes('{lib['beach0']}')) "
             "throw new Error('wrong guest preview'); "
             "if (!$('albguesttabs').textContent.includes('Proposed selection') || "
             "!$('albguestcommand').textContent.includes('To start a fixed share') || "
             "!$('albguestcommand').textContent.includes('matches at startup') || "
             "[...$('albguestcommand').querySelectorAll('code')].some(code=>!code.textContent.includes('--pause-lan-when-stale'))) "
             "throw new Error('wrong sharing instructions'); location.hash = 'search/beach%20dog?exclude=dog'", 1),
            ("exclusion", "document.querySelector('#racts a.pill').click()", 1),
            ("exclusion parity", "if (R.results.slice(0,7).map(p=>p.uuid).join() !== AL.ranked.slice(0,7).map(p=>p.uuid).join()) "
             "throw new Error('exclusion did not survive'); location.hash = 'search/dog?kind=video'", 1),
            ("video", "document.querySelector('#racts a.pill').click()", 1),
            ("video moment", "if (R.results[0].at !== 6 || AL.ranked[0].at !== 6 || $('albcount').textContent !== '1 item') "
             "throw new Error('wrong video match'); "
             "location.hash = 'album/new?q=beach&after=2100-01-01'", 1),
            ("empty album", "document.getElementById('albsave').click()", 1),
            ("pending album", "if (!AL.pending || !document.getElementById('albsave').disabled) throw new Error('not pending')", 0),
        ]
        url = f"http://localhost:{srv.port}/#search/%22OnlyHere%22"
        assert not (problems := tour(url, 390, 844, True, steps=steps)), "\n".join(problems)
    finally:
        srv.close()


@pytest.mark.parametrize("width, height, phone", [(1440, 900, False), (390, 844, True)], ids=["desktop", "phone"])
def test_tour(monkeypatch, con, lib, width, height, phone):
    shots = os.environ.get("PHOTOSEARCH_SHOTS")
    if shots:
        Path(shots).mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(why, "tokens", beach_corner)
    monkeypatch.setattr(why, "COMMON", 0)  # the made-up library has too few labels to leave out the common ones
    first = search(con, "sunset at the beach", 1)[0]["uuid"]
    taken = con.execute("select date from photos where uuid=?", (first,)).fetchone()[0]
    neighbor = datetime.fromisoformat(taken) + timedelta(minutes=5)
    con.execute("update photos set date=? where uuid=?", (neighbor.isoformat(), lib["dog0"]))
    con.commit()
    q = Path(tempfile.mkdtemp()) / "q.txt"; q.write_text("a beach at sunset\nsnow\n")
    evals.run("tour", "dims=64", n=500, k=3, queries=str(q))  # a test to judge
    s = Server(monkeypatch)
    try:
        problems = tour(f"http://localhost:{s.port}/", width, height, phone, shots)
        assert not problems, "\n".join(problems)
    finally:
        s.close()


def test_owner_phone_panel_draws_the_qr_offline(monkeypatch):
    pytest.importorskip("Quartz")
    monkeypatch.setattr(lan, "lan_ip", lambda: "192.0.2.10")
    s = Server(lan=True)
    try:
        steps = [
            ("open the Phone panel", "if (SERVER.lan.code || $('phonebtn').hidden) throw new Error('unexpected pairing state'); "
             "$('phonebtn').click()", 1),
            ("check the invitation", "const qr = $('qr').querySelector('img'); "
             "if ($('qr').hidden || !qr?.naturalWidth || !qr.src.startsWith('data:image/png;base64,')) "
             "throw new Error('missing local QR'); "
             "if (!$('pairingDetails').textContent.includes('192.0.2.10') || !$('pairingDetails').querySelector('.code')) "
             "throw new Error('missing manual pairing details'); $('phonex').click()", 0),
            ("close the invitation", "if (!$('phone').hidden || $('phonebody').childElementCount) "
             "throw new Error('pairing details stayed on the page')", 0),
        ]
        assert not (problems := tour(f"http://localhost:{s.port}/", 1440, 900, False, steps=steps)), "\n".join(problems)
    finally:
        s.close()


def test_family_phone_tour(lib, monkeypatch):
    stories.save_review(dict(id="story-browser", title="A family weekend", made_by="you",
                             chapters=[dict(photos=[dict(uuid=lib["beach0"], caption="At the beach")])]))
    monkeypatch.setattr(lan, "lan_ip", lambda: "192.0.2.10")
    s = Server(lan=True, share_story="story-browser")
    try:
        s.httpd.RequestHandlerClass.local = lambda self: False
        login = urlencode(dict(code=json.loads(lan.LAN_FILE.read_text())["passcode"]))
        handler = s.httpd.RequestHandlerClass
        get = handler.do_GET

        def change_share(request):
            if request.path == "/api/share_status?fixture=edit":
                current = stories.saved_review("story-browser")
                stories.save_review(dict(current, title="Another weekend",
                                         chapters=[dict(photos=[dict(uuid=lib["dog0"], caption="With the dog")])]))
            if request.path == "/api/share_status?fixture=revoke":
                stories.save_review(stories.saved_review("story-browser"), replace=True)
            return get(request)

        monkeypatch.setattr(handler, "do_GET", change_share)
        steps = [
            ("signed in", "", 2),
            ("shared photo", "if (document.getElementById('title').textContent !== 'A family weekend') throw new Error('wrong share'); "
                             "document.querySelector('#tiles button').click()", 1),
            ("love", "if (!document.getElementById('viewer').open || !document.getElementById('photo').naturalWidth || "
                     "document.getElementById('caption').textContent !== 'At the beach') throw new Error('missing shared photo'); "
                     "document.getElementById('who').value = 'Sam'; document.getElementById('pick').requestSubmit()", 1),
            ("search", "if (document.getElementById('love').getAttribute('aria-pressed') !== 'true') throw new Error('not loved'); "
                       "document.getElementById('close').click(); document.getElementById('query').value = 'beach'; "
                       "document.getElementById('search').requestSubmit()", 1),
            ("only shared results", "if (document.querySelectorAll('#tiles button').length !== 1 || "
                                    f"!document.querySelector('#tiles img').src.includes('{lib['beach0']}')) "
                                    "throw new Error('wrong results'); document.querySelector('#tiles button').click()", 0.2),
            ("collection changed", "fetch('/api/share_status?fixture=edit').then(() => followShare())", 0.5),
            ("previous collection cleared", "if (el('viewer').open || el('photo').hasAttribute('src') || el('caption').textContent || "
                                             f"document.querySelector('#tiles img[src*=\"{lib['beach0']}\"]') || el('pick-status').textContent) "
                                             "throw new Error('stale photo survived the collection edit'); "
                                             "if (el('title').textContent !== 'Another weekend' || el('query').value !== 'beach' || el('clear').hidden) "
                                             "throw new Error('the new title or existing search was lost'); el('clear').click()", 0.5),
            ("new collection available", f"if (!document.querySelector('#tiles img')?.src.includes('{lib['dog0']}')) "
                                         "throw new Error('the changed collection did not load'); document.querySelector('#tiles button').click(); "
                                         "el('query').value = 'private search text'", 0.25),
            ("collection revoked", "fetch('/api/share_status?fixture=revoke').then(() => followShare())", 0.5),
            ("share data cleared", "if (el('viewer').open || el('photo').hasAttribute('src') || el('caption').textContent || "
                                   "el('tiles').children.length || el('query').value || el('title').textContent !== 'Shared photos' || "
                                   "document.title !== 'Photosearch') throw new Error('revoked share data survived')", 0),
        ]
        problems = tour(f"http://localhost:{s.port}/login#{login}", 390, 844, True, steps=steps, landing_path="/")
        assert not problems, "\n".join(problems)
    finally:
        s.close()


def test_full_guest_browses_saved_albums_without_owner_requests(con, monkeypatch):
    album = albums.save_album(con, {"name": "Sam’s photos", "filters": {"person": "Sam"}})
    stories.save_review(dict(stories.auto_review(con, "2024"), made_by="you"))
    monkeypatch.setattr(lan, "lan_ip", lambda: "192.0.2.10")
    s = Server(lan=True)
    try:
        monkeypatch.setattr(s.httpd.RequestHandlerClass, "local", lambda self: False)
        login = urlencode(dict(code=json.loads(lan.LAN_FILE.read_text())["passcode"]))
        steps = [
            ("albums", "go('albums')", 0.5),
            ("open read-only album", "if (document.querySelector('#albumgrid .newalb') || !$('tidyart').closest('[data-owner]').hidden) "
                                     f"throw new Error('owner album controls visible'); go('album/{album['id']}')", 0.5),
            ("shared album photos", "if ($('albtitle').textContent !== 'Sam’s photos' || !$('albsave').hidden || "
                                    "!$('albname').hidden || $('albshow').hidden || document.querySelector('#albgrid .tacts')) "
                                    "throw new Error('read-only album is incomplete'); document.querySelector('#albgrid .tileopen').click()", 0.5),
            ("shared photo", "if (!$('lb').classList.contains('on') || !$('lbimg').naturalWidth || !$('lbopen').hidden) "
                             "throw new Error('guest viewer controls incorrect'); go('album/new')", 0.5),
            ("owner album route", "if (tab !== 'albums') throw new Error('guest entered a new album'); go('edit/2024')", 0.5),
            ("guest story posters", "if (tab !== 'stories' || !document.querySelector('#years .poster') || document.querySelector('#years .pacts')) "
                                    "throw new Error('guest stories missing or editable'); go('judge')", 0.5),
            ("guest games", "if (tab !== 'play' || !$('tncard') || $('detcard') || $('rccard') || document.querySelector('#playroot [href=\"#judge\"]')) "
                            "throw new Error('guest games incorrect'); go('search/beach')", 0.5),
            ("guest search", "if (!document.querySelector('#grid .tile') || document.querySelector('#racts [href^=\"#album\"]')) "
                             "throw new Error('guest search controls incorrect'); "
                             "if (window.apiCalls.some(path => /^\\/api\\/(?:sharp|dupes|clutter|evals|story\\?|album_preview)/.test(path))) "
                             "throw new Error('guest requested an owner API')", 0),
        ]
        problems = tour(f"http://localhost:{s.port}/login#{login}", 390, 844, True, steps=steps, landing_path="/",
                        reduced_motion=True, before_load="""
                          window.apiCalls = [];
                          const fixtureFetch = window.fetch;
                          window.fetch = (url, ...args) => { window.apiCalls.push(url); return fixtureFetch(url, ...args); };
                        """)
        assert not problems, "\n".join(problems)
    finally:
        s.close()


@pytest.mark.parametrize("failure, wait", [("network", 0.4), ("timeout", 4.5)])
def test_full_guest_masks_search_until_rechecked_and_clears_it_on_failure(monkeypatch, failure, wait):
    monkeypatch.setattr(lan, "lan_ip", lambda: "192.0.2.10")
    s = Server(lan=True)
    try:
        monkeypatch.setattr(s.httpd.RequestHandlerClass, "local", lambda self: False)
        login = urlencode(dict(code=json.loads(lan.LAN_FILE.read_text())["passcode"]))
        steps = [
            ("search", "go('search/beach')", 0.6),
            ("hide a loaded search", """
              document.querySelector('#grid .tileopen').click();
              if (!$('lb').classList.contains('on')) throw new Error('photo did not open');
              window.fixtureHidden = true;
              document.dispatchEvent(new Event('visibilitychange'));
              if (!$('app-content').hidden || $('lb').checkVisibility()) throw new Error('hidden viewer remained visible');
            """, 0),
            ("hold the foreground access check", """
              window.fixtureHold = new Promise(resolve => window.fixtureRelease = resolve);
              window.fixtureHidden = false;
              document.dispatchEvent(new Event('visibilitychange'));
              if (!$('app-content').hidden) throw new Error('search exposed before revalidation');
              window.fixtureRelease();
            """, 0.5),
            ("resume the same search", f"""
              if ($('app-content').hidden || !location.hash.includes('beach') ||
                  !$('lb').classList.contains('on') || !document.querySelector('#grid .tile'))
                throw new Error('verified search context was lost');
              window.fixtureFail = {json.dumps(failure)};
              dispatchEvent(new Event('online'));
            """, wait),
            ("clear the active page after an access failure", """
              if (document.querySelector('#app-content, img[src*="/thumb/"], img[src*="/photo/"], dialog[open]') ||
                  location.hash || $('guest-status').hidden)
                throw new Error('failed access left guest content on the page');
            """, 0),
        ]
        problems = tour(f"http://localhost:{s.port}/login#{login}", 390, 844, True, steps=steps, landing_path="/",
                        reduced_motion=True, before_load="""
                          const actualFetch = window.fetch;
                          Object.defineProperty(document, "hidden", {get: () => !!window.fixtureHidden});
                          window.fetch = async (path, ...options) => {
                            if (path === "/api/guest_access") {
                              if (window.fixtureFail === "network") throw new TypeError("Network unavailable");
                              if (window.fixtureFail === "timeout") return new Promise((resolve, reject) =>
                                options[0].signal.addEventListener("abort", () => reject(options[0].signal.reason), {once: true}));
                              if (window.fixtureHold) await window.fixtureHold;
                            }
                            return actualFetch(path, ...options);
                          };
                        """)
        assert not problems, "\n".join(problems)
    finally:
        s.close()


def test_online_guest_story_stops_and_clears_when_made_private(lib, monkeypatch):
    review = stories.save_review(dict(id="story-browser", title="Family story", kind="own", made_by="you",
                                      start="2025-03-10", end="2025-03-10",
                                      chapters=[dict(title="One day", photos=[dict(uuid=lib["beach0"], caption="At the beach")])]))
    monkeypatch.setattr(lan, "lan_ip", lambda: "192.0.2.10")
    s = Server(lan=True)
    try:
        handler = s.httpd.RequestHandlerClass
        monkeypatch.setattr(handler, "local", lambda self: False)
        serve = handler.do_GET

        def update_story(request):
            if request.path == "/api/guest_access?fixture=private":
                stories.save_review(dict(review, private=True))
            return serve(request)

        monkeypatch.setattr(handler, "do_GET", update_story)
        login = urlencode(dict(code=json.loads(lan.LAN_FILE.read_text())["passcode"]))
        steps = [
            ("check story access", "", 0.5),
            ("play the online story", "document.getElementById('go').click(); show(2)", 0.4),
            ("hide for back-forward cache", """
              if (!playing || !document.querySelector('.slide.on > img')?.naturalWidth)
                throw new Error('guest story was not playing');
              dispatchEvent(new PageTransitionEvent('pagehide', {persisted: true}));
              if (!reviewContent.hidden || document.title !== 'Photosearch') throw new Error('story survived pagehide');
            """, 0),
            ("verify before restoring playback", """
              window.fixtureHold = new Promise(resolve => window.fixtureRelease = resolve);
              dispatchEvent(new PageTransitionEvent('pageshow', {persisted: true}));
              if (!reviewContent.hidden) throw new Error('story shown before revalidation');
              window.fixtureRelease();
            """, 0.4),
            ("resume the verified story", """
              if (reviewContent.hidden || document.title !== 'Family story' || at !== 2 || !playing)
                throw new Error('verified story did not resume');
              fetch('/api/guest_access?fixture=private').then(() => dispatchEvent(new Event('online')));
            """, 0.5),
            ("clear playback and captions", """
              if (playing || !reviewContent.hidden || document.title !== 'Photosearch' ||
                  document.querySelector('.slide, #review-data, img[src*="/photo/"]') ||
                  document.body.textContent.includes('At the beach') || document.getElementById('story-access').hidden)
                throw new Error('revoked story data survived');
            """, 0),
        ]
        problems = tour(f"http://localhost:{s.port}/login#{login}", 390, 844, True, steps=steps,
                        landing_path="/review/story-browser", before_load="""
                          if (location.pathname === "/") location.replace("/review/story-browser");
                          const actualFetch = window.fetch;
                          window.fetch = async (path, ...options) => {
                            if (path.startsWith("/api/guest_access?story=") && window.fixtureHold) await window.fixtureHold;
                            return actualFetch(path, ...options);
                          };
                        """)
        assert not problems, "\n".join(problems)
    finally:
        s.close()


def test_world_map_loads_local_assets_and_requires_tile_opt_in():
    s = Server()
    try:
        steps = [
            ("world map", "go('world')", 0.6),
            ("local assets", "const css = document.querySelector('link[href=\"/vendor/leaflet.min.css\"]'); "
                             "const js = document.querySelector('script[src=\"/vendor/leaflet.min.js\"]'); "
                             "if (!css?.sheet || !css.integrity || !js?.integrity || !WM.map || !document.querySelector('#wmap .pin')) "
                             "throw new Error('vendored map assets did not load'); "
                             "if (document.querySelector('#wmap .leaflet-tile') || performance.getEntriesByType('resource').some(r => new URL(r.name).origin !== location.origin)) "
                             "throw new Error('map loaded external resources without opt-in'); "
                             "document.querySelector('#wregions [data-k=\"1\"]').click()", 1.2),
            ("enable tiles with local stand-in", "window.tileURLs = []; const original = L.TileLayer.prototype.getTileUrl; "
                 "L.TileLayer.prototype.getTileUrl = function(coords) { window.tileURLs.push(original.call(this, coords)); "
                 "return 'data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7'; }; $('wtiles').click()", 0.25),
            ("online tile settings", "if (!window.tileURLs.length || !window.tileURLs.every(url => url.startsWith('https://tile.openstreetmap.org/')) || "
                                      "document.querySelector('#wmap .leaflet-tile')?.referrerPolicy !== 'origin') "
                                      "throw new Error('incorrect online tile URL or referrer policy'); go('home')", 0.25),
            ("leaving stops tiles", "if ($('wtiles').getAttribute('aria-pressed') !== 'false' || document.querySelector('#wmap .leaflet-tile')) "
                                    "throw new Error('tiles remained active after leaving'); go('play')", 0.25),
            ("place game", "document.querySelector('#playroot [data-mode=place]').click()", 0.5),
            ("guess locally", "if (!P.map || document.querySelector('#map .leaflet-tile')) throw new Error('place game needs online tiles'); "
                              "P.map.fire('click', {latlng: L.latLng(P.cur.lat, P.cur.lon)}); $('go').click(); "
                              "if (P.phase !== 'revealed' || !Number.isFinite(P.map.getCenter().lat)) throw new Error('offline place guess failed')", 0),
        ]
        problems = tour(f"http://localhost:{s.port}/", 390, 844, True, steps=steps, reduced_motion=True)
        assert not problems, "\n".join(problems)
    finally:
        s.close()


def test_downloaded_story_plays_with_unsafe_caption_as_text(con, tmp_path):
    r = stories.auto_review(con, "2024")
    caption = '</ScRiPt><img src="https://example.invalid/x">'
    r["chapters"][0]["photos"][0]["caption"] = caption
    path = tmp_path / "synthetic-story.html"
    path.write_text(stories.render_review(con, r, embed=True), encoding="utf-8")
    steps = [
        ("open downloaded story", "document.getElementById('go').click(); show(2)", 0.4),
        ("render caption as text", f"if (document.querySelector('.slide.on .cap .t')?.textContent !== {json.dumps(caption)} || "
                                   "!document.querySelector('.slide.on > img')?.naturalWidth || document.querySelector('img[src^=https]')) "
                                   "throw new Error('downloaded story did not render safely')", 0),
    ]
    problems = tour(path.as_uri(), 390, 844, True, steps=steps, reduced_motion=True)
    assert not problems, "\n".join(problems)


def test_story_poster_downloads_an_export_from_its_post(con):
    stories.save_review(dict(stories.auto_review(con, "trip-2025-03-10"), made_by="you"))
    s = Server()
    try:
        steps = [
            ("stories", "go('stories')", 0.5),
            ("explicit export", "document.querySelector('#trips [data-export$=\"download=1\"]').click()", 0.75),
            ("browser download", "if (window.exportMethod !== 'POST' || window.downloaded !== 'lisbon-2025.html' || "
                                 "!window.exportedStory?.includes('data:image/jpeg;base64,')) "
                                 "throw new Error('story was not downloaded through the export action')", 0),
        ]
        problems = tour(f"http://localhost:{s.port}/", 1000, 780, False, steps=steps, reduced_motion=True, before_load="""
          const fixtureFetch = window.fetch, createObjectURL = URL.createObjectURL;
          window.fetch = (url, options) => {
            if (url === '/review/trip-2025-03-10?download=1') window.exportMethod = options?.method;
            return fixtureFetch(url, options);
          };
          URL.createObjectURL = blob => {
            if (blob.type.startsWith('text/html')) blob.text().then(html => { window.exportedStory = html; });
            return createObjectURL(blob);
          };
          HTMLAnchorElement.prototype.click = function() { window.downloaded = this.download; };
        """)
        assert not problems, "\n".join(problems)
    finally:
        s.close()


def test_story_editor_serializes_saves_and_recovers_a_conflict(lib):
    rid = "story-editor-test"
    stories.save_review(dict(id=rid, kind="own", start="2018-07-10", end="2018-07-10",
                             title="A family weekend", made_by="you",
                             chapters=[dict(title="The first day", photos=[dict(uuid=lib["beach0"], caption="At the beach")])]))
    s = Server()
    try:
        steps = [
            ("open", "", 2),
            ("earlier edit", """
              window.storyWrites = [];
              window.originalFetch = fetch.bind(window);
              window.typeIn = (selector, value) => {
                const field = document.querySelector(selector);
                field.value = value; field.dispatchEvent(new Event('input', {bubbles:true}));
              };
              window.fetch = (path, options) => {
                if (path !== '/api/story' || options?.method !== 'POST') return originalFetch(path, options);
                const body = JSON.parse(options.body);
                storyWrites.push(body);
                if (body.title === 'Earlier') return new Promise(resolve => {
                  window.releaseStory = () => resolve(originalFetch(path, options));
                });
                return originalFetch(path, options);
              };
              typeIn('#edtitle', 'Earlier');
            """, 1),
            ("newer edit while saving", "typeIn('#edtitle', 'Latest')", 1),
            ("release earlier save", """
              if (storyWrites.map(x => x.title).join() !== 'Earlier') throw new Error('saves overlapped');
              if (document.getElementById('edstatus').textContent === 'saved ✓') throw new Error('premature acknowledgement');
              releaseStory();
            """, 1),
            ("concurrent edit", """
              if (storyWrites.map(x => x.title).join() !== 'Earlier,Latest') throw new Error('latest edit was dropped');
              if (storyWrites[0].revision === storyWrites[1].revision) throw new Error('wrong base revision');
              if (document.getElementById('edstatus').textContent !== 'saved ✓') throw new Error('save was not acknowledged');
              (async () => {
                const current = (await api('/api/story', {id:E.story.id})).results;
                const answer = await originalFetch('/api/story', {method:'POST', headers:{'content-type':'application/json'},
                  body:JSON.stringify({...current, title:'Another editor’s title'})});
                if (!answer.ok) throw new Error('other editor could not save');
                typeIn('#edchapters textarea', 'My new caption');
              })();
            """, 2),
            ("conflict and reload", """
              if (document.getElementById('eddrafts').hidden) throw new Error('conflict draft is missing');
              if (!document.getElementById('edstatus').textContent.includes('changed')) throw new Error('conflict not shown');
              location.reload();
            """, 2),
            ("review recovered draft", """
              if (document.getElementById('eddrafts').hidden) throw new Error('reload lost the draft');
              document.getElementById('edrecover').click();
            """, 1),
            ("save recovered draft", """
              if (document.getElementById('edtitle').value !== 'Another editor’s title'
                  || document.querySelector('#edchapters textarea').value !== 'My new caption') throw new Error('recovery lost an edit');
              if (document.getElementById('edrecoversave').hidden) throw new Error('missing recovery confirmation');
              document.getElementById('edrecoversave').click();
            """, 1),
            ("check recovery", """
              if (document.getElementById('edstatus').textContent !== 'saved ✓'
                  || !document.getElementById('eddrafts').hidden) throw new Error('recovery was not saved');
            """, 0),
            ("removed entries conflict with saved edits", """
              (async () => {
                const original = storyContents(E.story);
                const changedText = structuredClone(E.story);
                changedText.chapters[0].photos[0].caption = 'A newer caption';
                changedText.chapters[0].title = 'A newer chapter title';
                for (const remove of [
                  draft => { draft.chapters[0].photos = []; },
                  draft => { draft.chapters = []; },
                ]) {
                  const draft = structuredClone(original);
                  remove(draft);
                  try {
                    await mergeStoryDraft(changedText, {base:original, draft});
                  } catch (e) {
                    if (e.message.includes('was edited')) continue;
                    throw e;
                  }
                  throw new Error('recovery discarded a saved edit');
                }
                window.removalConflictChecked = true;
              })();
            """, 0),
            ("checked both removal conflicts", """
              if (!window.removalConflictChecked) throw new Error('removal conflict check did not finish');
            """, 0),
        ]
        problems = tour(f"http://localhost:{s.port}/#edit/{rid}", 390, 844, True, steps=steps)
        assert not problems, "\n".join(problems)
        saved = s.json(f"/api/story?id={rid}")
        assert saved["title"] == "Another editor’s title"
        assert saved["chapters"][0]["photos"][0]["caption"] == "My new caption"
    finally:
        s.close()


@pytest.mark.parametrize("width, height, phone", [(1440, 900, False), (390, 844, True)], ids=["desktop", "phone"])
def test_keep_this_day_returns_to_original_photo_after_preview_and_save(con, lib, width, height, phone):
    from test_keepday import candidate_day
    anchor, before, after = candidate_day(con, lib)
    s = Server()
    try:
        steps = [
            ("search", "", 2),
            ("open original", f"""
              const tile = [...document.querySelectorAll('#grid .tile')].find(x => x.querySelector('img').src.includes('{anchor}'));
              if (!tile) throw new Error('original missing from search');
              tile.click();
              document.getElementById('lbaround').focus();
              window.keepStart = {{ hash:location.hash, y:scrollY, list:LB.list, at:LB.at }};
              document.getElementById('lbaround').click();
            """, 1),
            ("preview day", "document.getElementById('keepdayopen').click()", 1),
            ("edit story", f"""
              const photos = [...document.querySelectorAll('#keepdaypicks img')].map(img => img.src);
              if (photos.length !== 3 || !photos[0].includes('{before}') || !photos[1].includes('{anchor}') || !photos[2].includes('{after}'))
                throw new Error('wrong chronological selection');
              document.getElementById('keepdaytitle').value = 'A day with kites';
              document.getElementById('keepdaycaption').value = 'We went for a picnic.';
              document.getElementById('keepdayguest').click();
            """, 1),
            ("check guest preview", """
              if (document.getElementById('keepdaypreview').hidden || !document.getElementById('keepdayguesttiles').textContent.includes('We went for a picnic.'))
                throw new Error('guest preview is missing');
              document.getElementById('keepdayrevise').click();
              document.querySelector('#keepdaypicks [data-remove]').click();
              if (document.querySelectorAll('#keepdaypicks img').length !== 2) throw new Error('could not revise the selection');
              document.getElementById('keepdaysave').click();
            """, 1),
            ("return to original", """
              if (document.getElementById('keepdaysaved').hidden) throw new Error('story not saved');
              document.querySelector('#arounddialog form[method=dialog] button').click();
            """, 1),
            ("check return and story cover", """
              if (location.hash !== keepStart.hash || scrollY !== keepStart.y || LB.list !== keepStart.list
                  || LB.at !== keepStart.at || document.activeElement.id !== 'lbaround') throw new Error('original context was lost');
              location.hash = '#stories';
            """, 1),
            ("cover visible", """
              if (document.getElementById('storylead').hidden || !document.getElementById('storylead').textContent.includes('A day with kites')
                  || document.querySelector('.storyhelp').open) throw new Error('Stories cover or instructions are missing');
            """, 0),
        ]
        problems = tour(f"http://localhost:{s.port}/#search/beach", width, height, phone, steps=steps)
        assert not problems, "\n".join(problems)
        saves = [r for r in stories.stories(con) if r.get("private")]
        assert len(saves) == 1
        story = stories.saved_review(saves[0]["id"])
        assert story["title"] == "A day with kites"
        assert [(p["uuid"], p["caption"]) for p in story["chapters"][0]["photos"]] == [
            (anchor, "We went for a picnic."), (after, "")]
    finally:
        s.close()


def test_surprise_me_opens_an_older_photo_on_a_narrow_phone(con, lib):
    from test_surprise import surprise_library

    eligible = surprise_library(con, lib)
    srv = Server()
    try:
        steps = [
            ("Home", "", 1),
            ("focus Surprise me", """
                const button = $('surprise');
                button.scrollIntoView({block:'center'});
                if (!button.checkVisibility() || button.getBoundingClientRect().height < 44) throw new Error('Small or hidden action');
                button.focus();
            """, 0),
            ("keyboard opens a photo", "KEY:Enter", .7),
            ("lightbox", f"""
                window.firstSurprise = LB.list[LB.at]?.uuid;
                if (!$('lb').classList.contains('on') || document.activeElement.id !== 'lbclose'
                    || !{json.dumps(eligible)}.includes(window.firstSurprise)) throw new Error('No eligible photo received focus');
            """, 0),
            ("close", "KEY:Escape", .2),
            ("tap again with a stale visibility response", """
                if (document.activeElement.id !== 'surprise') throw new Error('Focus did not return to Surprise me');
                const fetchBeforeSurprise = window.fetch;
                window.surpriseRequests = 0;
                window.fetch = (url, ...args) => {
                    const path = String(url);
                    if (path.startsWith('/api/surprise?')) window.surpriseRequests++;
                    if (path.startsWith('/api/visible?') && window.surpriseRequests === 1)
                        return Promise.resolve(Response.json({results:[]}));
                    return fetchBeforeSurprise(url, ...args);
                };
                $('surprise').click();
            """, .7),
            ("another eligible photo", f"""
                const chosen = LB.list[LB.at]?.uuid;
                if (window.surpriseRequests !== 2 || !$('lb').classList.contains('on')
                    || chosen === window.firstSurprise || !{json.dumps(eligible)}.includes(chosen)) throw new Error('The stale pick was not retried');
                lbOff();
            """, .7),
            ("index changes during a pick", """
                const fetchBeforeRebuild = window.fetch;
                window.fetch = async (url, ...args) => {
                    const response = await fetchBeforeRebuild(url, ...args);
                    if (String(url).startsWith('/api/surprise?')) IX.generation++;
                    return response;
                };
                $('surprise').click();
            """, .7),
            ("ignore a response from the old index", """
                if ($('lb').classList.contains('on') || $('surprise').hasAttribute('aria-busy')) throw new Error('The old index opened a photo');
                post('/api/memory', {action:'quiet', quiet:true}).then(memoryRefresh);
            """, .7),
            ("quiet Home", "if ($('surprise').checkVisibility()) throw new Error('Surprise me is visible in quiet Home')", 0),
        ]
        assert not (problems := tour(f"http://localhost:{srv.port}/#home", 320, 740, True, steps=steps)), "\n".join(problems)
    finally:
        srv.close()


def test_memory_preferences_refresh_home_and_respect_reduced_motion(con, lib):
    """Owner-only controls leave an intentional search intact and update the current shelves."""
    from test_keepday import candidate_day
    from library import axis, unit

    anchor, before, after = candidate_day(con, lib)
    for u, concept in [(anchor, "beach"), (before, "dog"), (after, "face")]:
        con.execute("update photos set vec=? where uuid=?", (unit(axis("fun") + axis(concept)).tobytes(), u))
    con.commit()
    s = Server()
    try:
        steps = [
            ("initial home", "", 2),
            ("pause default and open preferences", """
              if (!HOME.slides.length || !HOME.paused || HOME.timer || getComputedStyle(document.querySelector('.hs.on img')).animationName !== 'none')
                throw new Error('Home moved with reduced motion');
              if (!document.querySelector('.hs.on img').src.includes('/thumb/')) throw new Error('hero did a full photo request');
              if (document.getElementById('indexing').hidden) throw new Error('fixture needs a visible freshness notice');
              const pause = document.getElementById('hpause');
              const box = pause.getBoundingClientRect();
              const dock = document.getElementById('tabs').getBoundingClientRect();
              if (box.height < 44 || box.top < 0 || box.bottom > dock.top
                  || document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2) !== pause)
                throw new Error('pause is out of reach with the freshness notice');
              for (const id of ['hphoto', 'hopen']) {
                const action = document.getElementById(id), rect = action.getBoundingClientRect();
                if (document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2) !== action)
                  throw new Error('the hero overlay intercepts ' + id);
              }
              pause.click();
              if (HOME.paused || pause.getAttribute('aria-label') !== 'Pause memories') throw new Error('could not resume');
              pause.click();
              if (!HOME.paused || pause.getAttribute('aria-label') !== 'Resume memories') throw new Error('could not pause');
              document.getElementById('memoryopen').click();
            """, 1),
            ("quiet home", """
              const quiet = document.getElementById('memoryquiet');
              if (quiet.checked) throw new Error('Home was already quiet');
              quiet.click();
            """, 1),
            ("reload quiet home", """
              if (!document.getElementById('homefeatures').hidden) throw new Error('quiet left suggestions on Home');
              location.reload();
            """, 2),
            ("restore home", """
              if (!document.getElementById('homefeatures').hidden) throw new Error('quiet did not survive reload');
              document.getElementById('memoryopen').click();
            """, 1),
            ("resume home", """
              const quiet = document.getElementById('memoryquiet');
              if (!quiet.checked) throw new Error('checkbox did not reflect server');
              quiet.click();
            """, 1),
            ("viewer", f"""
              document.getElementById('memorydialog').close();
              if (document.getElementById('homefeatures').hidden) throw new Error('Home did not come back');
              const i = HOME.slides.findIndex(x => x.uuid === '{anchor}');
              if (i < 0) throw new Error('fixture anchor did not reach Home');
              heroShow(i);
              document.getElementById('hphoto').focus();
              if (document.activeElement.id !== 'hphoto') throw new Error('hero view button cannot receive focus');
              document.getElementById('hphoto').click();
              if (LB.list[LB.at].uuid !== HOME.slides[i].uuid) throw new Error('hero did not open the displayed photo');
              const more = document.getElementById('lbmore');
              if (more.open || !more.contains(document.getElementById('lbmemory'))) throw new Error('memory action outside More');
              more.querySelector('summary').click();
              document.getElementById('lbmemory').click();
            """, 1),
            ("mute original", "document.getElementById('memoryform').requestSubmit()", 1),
            ("verify home update", f"""
              if (HOME.slides.some(x => x.uuid === '{anchor}')) throw new Error('mute left a cached Home slide');
              if (!document.getElementById('memoryrules').textContent.includes('Unmute')) throw new Error('no reversible rule');
              document.getElementById('memorydialog').close();
              lbOff();
              location.hash = '#search/beach';
            """, 1),
            ("check deliberate search", f"""
              if (![...document.querySelectorAll('#grid img')].some(img => img.src.includes('{anchor}'))) throw new Error('search lost muted photo');
              const fetchNow = window.fetch;
              window.fetch = async (url, ...args) => {{
                const result = await fetchNow(url, ...args);
                const path = String(url);
                if (!window.frameHeld && path.startsWith('/api/search?q=beach') && path.includes('memories=1')) {{
                  window.frameHeld = true;
                  await new Promise(resolve => window.releaseFrame = resolve);
                }}
                if (window.publishIndex && path.startsWith('/api/indexing')) {{
                  const data = await result.json();
                  data.results.generation += 1;
                  return new Response(JSON.stringify(data));
                }}
                return result;
              }};
              location.hash = '#frame/?q=beach';
            """, 1),
            ("publish index while Frame loads", """
              if (!window.frameHeld || !$('fempty').textContent.includes('Finding photos'))
                throw new Error('Frame request was not held');
              window.publishIndex = true;
              indexing();
            """, 2),
            ("check frame paused by default", f"""
              if (!frameOn() || !FR.paused || FR.timer) throw new Error('frame moved with reduced motion');
              if (!FR.list.length || FR.list.some(x => x.uuid === '{anchor}')) throw new Error('frame included muted photo');
              window.freshFrame = FR.request;
              releaseFrame();
            """, 0.5),
            ("ignore old Frame reply", """
              if (!frameOn() || !FR.paused || FR.request !== window.freshFrame)
                throw new Error('old reply replaced current Frame');
            """, 0),
            ("empty frame selection", """
              location.hash = '#frame/?q=' + encodeURIComponent('"No indexed word matches this test"');
            """, 1),
            ("check empty frame", """
              const empty = document.getElementById('fempty');
              if (!frameOn() || empty.hidden || empty.textContent !== 'No photos match this photo frame.'
                  || FR.list.length || FR.ambient || document.getElementById('fslides').childElementCount)
                throw new Error('empty frame fell back to unrelated photos');
              location.hash = '#home/07-10';
            """, 1),
            ("unmute", "document.getElementById('memoryopen').click()", 1),
            ("remove rule", "document.querySelector('[data-unmute]').click()", 1),
            ("check restored", f"""
              if (document.querySelector('[data-unmute]') || !HOME.slides.some(x => x.uuid === '{anchor}'))
                throw new Error('unmute did not restore the photo to Home');
            """, 0),
        ]
        problems = tour(f"http://localhost:{s.port}/#home/07-10", 390, 844, True, steps=steps, reduced_motion=True)
        assert not problems, "\n".join(problems)
    finally:
        s.close()
