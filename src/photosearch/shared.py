"""Files more than one photosearch process writes: `serve`, `photosearch-mcp` and the commands all run at once on one
data folder. A file is written whole (a reader never sees half of one), and a change that reads a file and writes it
back holds a lock, so two writers can't drop each other's changes. Per-user locks protect Photos automation and
PhotoKit across all indexes."""
import fcntl, json, os, tempfile
from contextlib import contextmanager
from pathlib import Path

from . import config


@contextmanager
def held(name, wait=True, *, directory=None):
    """An exclusive lock shared by threads and processes, in the data folder by default."""
    directory = config.DATA if directory is None else directory
    directory.mkdir(parents=True, exist_ok=True)
    with open(directory / f".{name}.lock", "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def user_held(name, wait=True):
    """A lock for a macOS user resource shared by every Photosearch index."""
    return held(name, wait, directory=config.APP_SUPPORT / "locks")


def write_json(path, obj, **dumps):
    """Write obj to path whole: into a temporary file beside it, then renamed over it."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".part")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(obj, f, **dumps)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


@contextmanager
def updating(path, default=dict):
    """Read a JSON file (default() if there's none), let the caller change it, and write it back, all under one lock."""
    path = Path(path)
    with held(path.stem, directory=path.parent):
        obj = json.loads(path.read_text()) if path.exists() else default()
        yield obj
        write_json(path, obj)
