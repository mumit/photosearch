"""Time search form submission through the first visible row in headless Chrome.

Run from the checkout with PYTHONPATH=src uv run python experiments/performance/end_to_end_search.py.
Add --real-model to use an already cached EmbeddingGemma 2. The index always uses generated media and vectors.
"""

import argparse
import functools
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import threading
from contextlib import closing, contextmanager
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import monotonic, perf_counter, sleep
from urllib.request import ProxyHandler, build_opener
from uuid import UUID

import numpy as np
from PIL import Image
from websockets.sync.client import connect


MAC_CHROME = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
WIDTH, HEIGHT = 1280, 900
TIMEOUT = 180
LOCAL_HTTP = build_opener(ProxyHandler({}))
QUERIES = (
    "red circles", "yellow squares", "blue lines", "orange triangles", "green stripes",
    "purple rectangles", "spotted patterns", "dark background", "pastel shapes",
    "white border", "pink dots", "overlapping arcs", "gray checkerboard",
    "wide landscape", "tall portrait", "bold contrasting colours", "a repeating pattern",
    "black diagonal lines", "bright colours", "soft texture",
)


def build_index(root, size):
    """Populate the current schema with deterministic vectors and generated JPEGs."""
    from photosearch import config, shared, store

    images = root / "images"
    images.mkdir()
    config.THUMBS.mkdir(parents=True)
    rng = np.random.default_rng(117)
    sources = []
    for i in range(min(96, size)):
        width, height = ((512, 384), (384, 512), (512, 512))[i % 3]
        pixels = rng.integers(0, 256, (8, 8, 3), dtype=np.uint8)
        base = Image.fromarray(pixels).resize((width, height), Image.Resampling.BICUBIC)
        noise = rng.integers(-24, 25, (height, width, 1), dtype=np.int16)
        image = Image.fromarray(np.clip(np.asarray(base, dtype=np.int16) + noise, 0, 255).astype(np.uint8))
        source = images / f"{i}.jpg"
        image.save(source, quality=85)
        sources.append(source)
    vectors = rng.standard_normal((size, config.DIM), dtype=np.float32)
    vectors /= np.linalg.norm(vectors, axis=1)[:, None]

    def records():
        for i, vector in enumerate(vectors):
            uuid = str(UUID(int=i + 1)).upper()
            source = sources[i % len(sources)]
            os.link(source, config.THUMBS / f"{uuid}.jpg")
            date = f"{2006 + i % 20}-{1 + i % 12:02d}-{1 + i % 28:02d}T12:00:00"
            yield uuid, date, str(source), vector.tobytes()

    with closing(store.db()) as con, con:
        con.executemany("insert into meta values (?, ?)", [
            ("library", str(images)), ("indexed", "2026-01-01"),
            ("visibility", "fixture"), ("visibility_cleanup", "fixture"),
        ])
        con.executemany(
            """insert into photos (uuid, date, kind, title, place, persons, albums, labels, src, vec)
               values (?, ?, 'photo', '', '', '[]', '[]', '[]', ?, ?)""", records(),
        )
    # Home's suggestions can start unrelated model work as soon as the page opens.
    shared.write_json(config.DATA / "memory.json", {"quiet": True})


def fake_model(dim):
    @functools.lru_cache(maxsize=512)
    def query_vector(query):
        seed = int.from_bytes(hashlib.sha256(query.encode()).digest()[:8], "little")
        vector = np.random.default_rng(seed).standard_normal(dim, dtype=np.float32)
        return vector / np.linalg.norm(vector)

    return query_vector


class Browser:
    def __init__(self, websocket):
        self.websocket = websocket
        self.sequence = 0

    def command(self, method, **params):
        self.sequence += 1
        self.websocket.send(json.dumps({"id": self.sequence, "method": method, "params": params}))
        until = monotonic() + TIMEOUT
        while True:
            message = json.loads(self.websocket.recv(timeout=max(0, until - monotonic())))
            if message.get("id") == self.sequence:
                if "error" in message:
                    raise RuntimeError(message["error"])
                return message["result"]

    def js(self, expression):
        response = self.command("Runtime.evaluate", expression=expression, awaitPromise=True, returnByValue=True)
        if error := response.get("exceptionDetails"):
            raise RuntimeError(error.get("exception", {}).get("description", error["text"]))
        return response["result"].get("value")


@contextmanager
def headless(chrome, profile):
    flags = [
        "--headless", "--disable-background-networking", "--no-first-run", "--no-proxy-server",
        "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
        "--remote-debugging-port=0", f"--user-data-dir={profile}", "about:blank",
    ]
    with subprocess.Popen([chrome, *flags], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as process:
        try:
            port_file = profile / "DevToolsActivePort"
            until = monotonic() + 15
            tab = None
            while tab is None:
                try:
                    line, delimiter, _ = port_file.read_text().partition("\n")
                    if not delimiter:
                        raise ValueError("partial debugger port")
                    port = int(line)
                    with LOCAL_HTTP.open(f"http://127.0.0.1:{port}/json/list", timeout=1) as response:
                        tab = next((tab.get("webSocketDebuggerUrl") for tab in json.load(response)
                                    if tab["type"] == "page"), None)
                except (OSError, ValueError):
                    pass  # Chrome may be writing the debugger port or bringing the page up.
                if tab is not None:
                    break
                if process.poll() is not None or monotonic() >= until:
                    raise RuntimeError("Chrome did not start its headless debugger")
                sleep(0.05)
            with connect(tab, proxy=None) as websocket:
                yield Browser(websocket)
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def search(browser, query):
    # Use the normal input and submit events. Keep timing in the page's own clock.
    browser.js("document.getElementById('q').select()")
    browser.command("Input.insertText", text=query)
    browser.js("performance.clearResourceTimings(); window.benchStart = null;"
               "document.querySelector('#f').addEventListener('submit', () => {"
               "window.benchStart = performance.now(); }, {capture: true, once: true})")
    for action in ("keyDown", "keyUp"):
        browser.command("Input.dispatchKeyEvent", type=action, key="Enter", code="Enter",
                        windowsVirtualKeyCode=13, **({"text": "\r"} if action == "keyDown" else {}))

    return browser.js(f"""(async () => {{
      const query = {json.dumps(query)};
      const grid = document.querySelector('#grid');
      const deadline = performance.now() + {TIMEOUT * 1000 - 1000};
      const frame = () => new Promise(requestAnimationFrame);
      while (performance.now() < deadline) {{
        const response = performance.getEntriesByType('resource').find(entry => {{
          const url = new URL(entry.name);
          return url.pathname === '/api/search' && url.searchParams.get('q') === query
            && entry.startTime >= window.benchStart;
        }});
        if (response && window.benchStart !== null && !grid.hasAttribute('aria-busy')
            && R.q === query) {{
          const images = [...grid.querySelectorAll('.jrow:first-child .tile img')];
          if (!images.length) throw new Error('Search returned no tiles: ' + document.querySelector('#status').textContent);
          if (images.every(img => {{
            const box = img.getBoundingClientRect();
            return img.complete && img.naturalWidth && box.bottom > 0 && box.top < innerHeight
              && box.right > 0 && box.left < innerWidth
              && img.checkVisibility({{opacityProperty: true, visibilityProperty: true}});
          }})) {{
            await frame();  // allow a paint with the loaded row
            const now = performance.now();
            return {{ visible: now - window.benchStart, http: response.duration,
                      render: now - response.responseEnd, handler: R.meta.ms }};
          }}
        }}
        await frame();
      }}
      throw new Error('Search did not paint a row: ' + document.querySelector('#status').textContent);
    }})()""")


def report(label, rows):
    print(f"\n{label} (n={len(rows)}), ms")
    print(f"{'measure':17s} {'min':>9s} {'median':>9s} {'p90':>9s} {'max':>9s}")
    for field in ("visible", "http", "handler", "render", "query embedding", "other embeddings"):
        values = [row[field] for row in rows]
        print(f"{field:17s} {min(values):9.2f} {median(values):9.2f} "
              f"{np.percentile(values, 90):9.2f} {max(values):9.2f}")


def benchmark(root, args, chrome):
    os.environ.update(
        PHOTOSEARCH_DATA=str(root / "data"), PHOTOSEARCH_REGISTRY=str(root / "registry.json"),
        PHOTOSEARCH_LOCAL_ONLY="1", HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
        HF_HUB_DISABLE_TELEMETRY="1",
    )
    # The folder is the only permitted source, even if a code path tries to fall back to Photos.
    sys.modules.update(dict.fromkeys(("osxphotos", "photoscript", "photokit")))
    from photosearch import config, embed
    from photosearch.server import make_server

    build_index(root, args.size)
    if not args.real_model:
        embed.model = lambda audio=False: None
        embed.embed_query = fake_model(config.DIM)

    embed_query = embed.embed_query
    embeddings = {}

    def timed_embedding(query):
        before = embed_query.cache_info()
        started = perf_counter()
        vector = embed_query(query)
        embeddings[query] = ((perf_counter() - started) * 1000, embed_query.cache_info().hits > before.hits)
        return vector

    embed.embed_query = timed_embedding

    ready = []
    options = argparse.Namespace(port=0, lan=False, local_only=True)
    with (headless(chrome, root / "chrome") as browser,
          make_server(options, on_ready=lambda: ready.append(perf_counter())) as server):
        browser_info = browser.command("Browser.getVersion")
        started = perf_counter()
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}"
            until = monotonic() + TIMEOUT
            while not ready:
                with LOCAL_HTTP.open(url + "/api/startup", timeout=5) as response:
                    state = json.load(response)["results"]
                if state["stage"] == "failed" or monotonic() >= until:
                    raise RuntimeError(f"Startup did not reach ready: {state}. --real-model needs cached model weights.")
                sleep(0.05)
            backend = f"{config.MODEL} on {embed.model().device}" if args.real_model else "fake encoder"
            print(f"{args.size:,} rows, {backend}, Python {platform.python_version()}, NumPy {np.__version__}, "
                  f"{browser_info['product']}, {WIDTH}x{HEIGHT}", flush=True)
            print(f"Server warmup (model and label preparation): {(ready[0] - started) * 1000:.2f} ms", flush=True)
            browser.command("Emulation.setDeviceMetricsOverride", width=WIDTH, height=HEIGHT,
                            deviceScaleFactor=1, mobile=False)
            browser.command("Page.navigate", url=url)
            until = monotonic() + 15
            while not browser.js("document.readyState === 'complete' && typeof loadOverview === 'function' && SMART.enabled"):
                if monotonic() >= until:
                    raise RuntimeError("The search form did not initialise")
                sleep(0.05)
            browser.js("Promise.all([loadOverview(), api('/api/indexing')]).then(() => true)")

            def trial(query, expected_hit):
                embeddings.clear()
                result = search(browser, query)
                if query not in embeddings:
                    raise RuntimeError(f"The search did not reach the encoder for {query!r}")
                result["query embedding"], hit = embeddings.pop(query)
                result["other embeddings"] = sum(elapsed for elapsed, _ in embeddings.values())
                if hit != expected_hit:
                    raise RuntimeError(f"Unexpected query cache state for {query!r}")
                return result

            report("First search after startup", [trial("abstract geometric shapes", False)])
            queries = QUERIES[:args.samples]
            report("Warm server, new query", [trial(query, False) for query in queries])
            report("Warm server, repeated query", [trial(query, True) for query in queries])
        finally:
            server.shutdown()
            worker.join()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--size", type=int, default=17000, help="synthetic index rows (at least 48)")
    parser.add_argument("--samples", type=int, choices=range(2, len(QUERIES) + 1), default=len(QUERIES))
    parser.add_argument("--real-model", action="store_true", help="use the locally cached model while offline")
    parser.add_argument("--chrome", metavar="PATH", help="Chrome or Chromium binary")
    options = parser.parse_args()
    chrome = options.chrome or (str(MAC_CHROME) if MAC_CHROME.is_file() else
                                shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser"))
    if not chrome:
        parser.error("install Chrome or pass --chrome PATH")
    if options.size < 48:
        parser.error("--size must be at least 48")
    with TemporaryDirectory(prefix="photosearch-e2e-") as path:
        benchmark(Path(path), options, chrome)
