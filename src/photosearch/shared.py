"""Files more than one photosearch process writes: `serve`, `photosearch-mcp` and the commands all run at once on one
data folder. A file is written whole (a reader never sees half of one), and a change that reads a file and writes it
back holds a lock, so two writers can't drop each other's changes. Per-user locks protect Photos automation and
PhotoKit across all indexes."""
import fcntl, json, os, stat, tempfile
from contextlib import contextmanager
from pathlib import Path

from . import config


def private_directory(path, *, restrict_existing=False):
    """Create an app-owned directory and restrict access to an existing one."""
    path = Path(path)
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if restrict_existing and os.fstat(fd).st_mode & 0o077:
            os.fchmod(fd, 0o700)
    finally:
        os.close(fd)


def open_private(path, flags, mode):
    """Open app-owned files without following links and restrict previously created files."""
    fd = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            raise OSError(f"expected a regular file with one link: {Path(path).name}")
        if st.st_mode & 0o077:
            os.fchmod(fd, 0o600)
        return os.fdopen(fd, mode)
    except BaseException:
        os.close(fd)
        raise


def managed_path(root, *parts):
    """Build a path below an app-managed root using only unlinked path components."""
    path = root
    for part in parts:
        if not part or part in (".", "..") or "/" in part:
            raise ValueError("invalid local path component")
        path /= part
        if path.is_symlink():
            raise ValueError(f"unexpected symbolic link in app files: {path.name}")
    return path


@contextmanager
def held(name, wait=True, *, directory=None):
    """An exclusive lock shared by threads and processes, in the data folder by default."""
    directory = config.DATA if directory is None else directory
    if directory == config.DATA or directory == config.APP_SUPPORT / "locks":
        private_directory(directory, restrict_existing=directory in (config.ROOT / "data", config.APP_SUPPORT / "locks"))
    else:
        directory.mkdir(parents=True, exist_ok=True)
    with open_private(directory / f".{name}.lock", os.O_WRONLY | os.O_APPEND | os.O_CREAT, "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def user_held(name, wait=True):
    """A lock for a macOS user resource shared by every Photosearch index."""
    return held(name, wait, directory=config.APP_SUPPORT / "locks")


@contextmanager
def atomic_write(path, mode="wb", *, replace=True):
    """Publish a private file whole, optionally requiring a new destination name."""
    path = Path(path)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".photosearch-", suffix=".part")
    try:
        with os.fdopen(fd, mode) as f:
            yield f
        if replace:
            os.replace(tmp, path)
        else:
            os.link(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def write_json(path, obj, **dumps):
    """Write obj to path whole: into a temporary file beside it, then renamed over it."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with atomic_write(path, "w") as f:
        json.dump(obj, f, **dumps)


@contextmanager
def updating(path, default=dict):
    """Read a JSON file (default() if there's none), let the caller change it, and write it back, all under one lock."""
    path = Path(path)
    with held(path.stem, directory=path.parent):
        obj = json.loads(path.read_text()) if path.exists() else default()
        yield obj
        write_json(path, obj)
