"""The search model's readiness while `serve` starts, shared with the page, CLI and MCP."""
import json, os, threading
from contextvars import ContextVar

from .config import DATA
from .shared import write_json
from .states import Machine

STATE = DATA / "startup.json"
STARTUP = Machine("search startup", "startup.Warmup", "idle", {
    "idle": {"start": "loading"},
    "loading": {"labels": "labels", "fail": "failed"},
    "labels": {"done": "ready", "fail": "failed"},
    "failed": {"retry": "loading"},
}, "warm the search model and its label vocabulary in the serving process")

REQUEST = ContextVar("search_startup", default=None)


class Unavailable(RuntimeError):
    """A request that needs the model reached it before it's ready."""


def require():
    warmup = REQUEST.get()
    if warmup is None:
        return
    status = warmup.status()
    if status["stage"] != "ready":
        raise Unavailable(status["error"] or "Search is getting ready. Try again shortly.")


class Warmup:
    def __init__(self, load, labels, on_ready=None, publish=False):
        self.load, self.labels, self.on_ready = load, labels, on_ready
        self.publish = publish
        self.lock = threading.Lock()
        self.state = dict(stage=STARTUP.start, error=None)

    def status(self):
        with self.lock:
            return dict(self.state)

    def move(self, event, error=None):
        # The caller holds the lock, so retry can't launch a second warmup.
        self.state = dict(stage=STARTUP.next(self.state["stage"], event), error=error)
        if self.publish:
            try:
                write_json(STATE, dict(self.state, pid=os.getpid()))
            except OSError:
                pass  # the page still has the live state

    def start(self, retry=False):
        with self.lock:
            if self.state["stage"] == ("failed" if retry else STARTUP.start):
                self.move("retry" if retry else "start")
                threading.Thread(target=self.run, daemon=True, name="search startup").start()
            return dict(self.state)

    def run(self):
        step = "load the search model"
        try:
            self.load()
            with self.lock:
                self.move("labels")
            step = "prepare the search labels"
            self.labels()
        except Exception as ex:
            error = f"Couldn't {step} ({type(ex).__name__})."
            if step == "load the search model":
                error += " Check your internet connection and available disk space."
            with self.lock:
                self.move("fail", error)
            if self.publish:
                print(error, flush=True)
            return
        with self.lock:
            self.move("done")
        if self.on_ready is not None:
            self.on_ready()


def current():
    """The serving process's startup state, while that process is alive."""
    try:
        s = json.loads(STATE.read_text())
        if (pid := s["pid"]) <= 0:
            raise ValueError(pid)
        os.kill(pid, 0)
        return dict(stage=STARTUP.check(s["stage"]), error=s["error"])
    except (OSError, ValueError, KeyError, TypeError):
        return dict(stage=STARTUP.start, error=None)
