"""State machines: what a thing can be, the events that move it, and the code that moves it. Code that changes a
state asks its machine for the next one (`Machine.next`), so a move the machine hasn't got is refused, saying what
it can do instead, rather than leaving an index job, a recreation or a story half in one state. Each machine lives
in the module that moves it; `machines` lists them, and `photosearch states` prints them."""


class Machine:
    def __init__(self, name, where, start, moves, about=""):
        """moves: {state: {event: next state}}. A state with no events is one a thing stays in."""
        self.name, self.where, self.start, self.moves, self.about = name, where, start, moves, about
        self.states = list(dict.fromkeys([*moves, *(s for m in moves.values() for s in m.values())]))  # as written
        if start not in self.states:
            raise ValueError(f"{name}: no state {start!r}")
        for s in self.states:
            moves.setdefault(s, {})

    def next(self, state, event):
        """The state after event; ValueError if this machine has no such move."""
        if state not in self.moves:
            raise ValueError(f"{self.name}: no state {state!r} (it's one of {', '.join(self.states)})")
        if event not in self.moves[state]:
            can = ", ".join(self.moves[state]) or "nothing: it stays as it is"
            raise ValueError(f"{self.name}: can't {event} when {state} (when {state}, it can: {can})")
        return self.moves[state][event]

    def check(self, state):
        if state not in self.moves:
            raise ValueError(f"{self.name}: no state {state!r} (it's one of {', '.join(self.states)})")
        return state

    def describe(self):
        lines = [f"{self.name}  ({self.where})"] + ([f"  {self.about}"] if self.about else [])
        for s in self.states:
            lines += [f"  {s} --{e}--> {t}" for e, t in self.moves[s].items()] or [f"  {s}  (stays)"]
        return "\n".join(lines)


def machines():
    """Every machine, from the modules that move them (imported here, as they import Machine from this module). The
    page's game has its own, in play.js (GAME)."""
    from . import photos_app, recreate, startup, stories, watch
    return [startup.STARTUP, watch.INDEX_JOB, watch.STAGE, photos_app.FETCH, recreate.RECREATE, stories.AUTHOR]


def cmd_states(a):  # noqa: ARG001
    print("\n\n".join(m.describe() for m in machines()))
