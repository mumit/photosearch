"""Every test runs against a fresh copy of a made-up library (tests/library.py), with a fake search model, and with
everything that would touch the Photos app or iCloud replaced: nothing here reads or writes the real library."""
import os, shutil, socket, sys, tempfile
from pathlib import Path

import numpy as np
import pytest

WORK = Path(tempfile.mkdtemp(prefix="photosearch-test-"))
os.environ["PHOTOSEARCH_DATA"] = str(WORK / "data")  # before photosearch is imported: all its paths hang off this
os.environ["PHOTOSEARCH_REGISTRY"] = str(WORK / "indexes.json")  # not the real list of indexes on this Mac


class NoPhotosOrModel:
    """The tests must pass on a fresh clone, for someone whose terminal can't read Photos and who hasn't downloaded the
    model: so the libraries that read the Photos library or run the model can't even be imported here."""
    BLOCKED = ("osxphotos", "photoscript", "photokit", "torch", "sentence_transformers", "transformers")

    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in self.BLOCKED:
            raise ImportError(f"{name} reads your Photos library or runs the model; tests use the stand-ins in conftest.py")


sys.meta_path.insert(0, NoPhotosOrModel())

from photosearch import clutter, config, dupes, embed, geonames, people, recreate, search, smartbox, store, text, thennow, videos, watch  # noqa: E402
from photosearch import photos_app as photos  # noqa: E402  (the fixture below is called photos_app)
import library  # noqa: E402

REAL_FETCH = photos.fetch_in_subprocess  # replaced for every test below; the lock test checks the real one
REAL_READINGS = text.readings  # likewise: the reader test gives it a stand-in for Vision
REAL_MODEL, REAL_EMBED_QUERY = embed.model, embed.embed_query
TEMPLATE = WORK / "template"
NAMED = library.build(TEMPLATE)


def fake_embed(text):
    return library.fake_embed(text, search.INTERESTING, search.BORING, people.PORTRAIT)


def reset_caches():
    store._vecs = (None, [], np.zeros((0, config.DIM), np.float32), {})
    store._lib = (None, None)
    search._interest = (None, None)
    search._hubs = clutter._found = (None, None, None)
    thennow._pairs = thennow._people = recreate._ideas = (None, None, None)
    videos._clips = (None,)
    text._texts = (None, {})
    watch.state.update(job=None, since=None, error=None)
    geonames._places = None
    for c in (dupes._dupes, dupes._sharp, dupes._hash, dupes._px, store._ar):
        c.clear()


class PhotosApp:
    """Stands in for the Photos app: records what would have been added to which album."""
    def __init__(self):
        self.added = []

    def __call__(self, name, uuids):
        uuids = list(dict.fromkeys(uuids))
        self.added.append((name, uuids))
        return len(uuids)


def no_photos_app(name, uuids):
    raise AssertionError("a test reached the real Photos app")


@pytest.fixture(scope="session", autouse=True)
def offline():
    """For the whole run: the fake model, and no Photos app, iCloud or smart-search service."""
    with pytest.MonkeyPatch.context() as mp:
        # HTTPServer resolves the bind address to populate an unused server_name. Keep the real sockets
        # for HTTP and LAN tests while avoiding a DNS lookup when a synthetic server starts.
        mp.setattr(socket, "getfqdn", lambda address="": address or "localhost")
        mp.setattr(embed, "embed_query", fake_embed)
        mp.setattr(embed, "model", lambda audio=False: None)
        mp.setattr(config, "APP_SUPPORT", WORK / "user")
        mp.setattr(photos, "add_to_photos_album", no_photos_app)
        mp.setattr(photos, "fetch_in_subprocess", lambda con, uuids, wait=True: [])
        mp.delenv("PHOTOSEARCH_LOCAL_ONLY", raising=False)
        mp.setattr(smartbox, "jev_key", lambda: None)
        mp.setattr(text, "read", lambda path: [])  # Apple's Vision: tests say what's written instead
        mp.setattr(watch, "start", lambda log=print: None)  # it would start `photosearch index` on the real library
        mp.setattr(geonames, "CACHE", WORK / "geonames")  # no list of towns, and no downloading one
        mp.setattr(geonames, "download", lambda: (_ for _ in ()).throw(OSError("no downloads in tests")))
        mp.setattr(text, "readings", lambda jobs: ((u, text.read(f)) for u, f in jobs))  # in this process
        yield


@pytest.fixture(autouse=True)
def lib(monkeypatch):
    """{name: uuid} of the made-up library's photos, freshly copied into place."""
    shutil.rmtree(config.DATA, ignore_errors=True)
    shutil.copytree(TEMPLATE, config.DATA)
    reset_caches()
    monkeypatch.setattr(photos, "add_to_photos_album", PhotosApp())
    return dict(NAMED)


@pytest.fixture
def photos_app():
    return photos.add_to_photos_album


@pytest.fixture
def readings():
    """The real one, for a test that also replaces the reading process: it would otherwise start Vision."""
    return REAL_READINGS


@pytest.fixture
def fetch_in_subprocess():
    """The real one, for a test that also replaces subprocess.run: it would otherwise start `photosearch fetch`."""
    return REAL_FETCH


@pytest.fixture
def con():
    c = store.db()
    yield c
    c.close()


def pytest_sessionfinish(session):
    shutil.rmtree(WORK, ignore_errors=True)
