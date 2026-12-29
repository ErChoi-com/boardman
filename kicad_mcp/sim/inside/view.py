"""The inside view of one bench: open while a page looks at it, and nothing at all when none does.

The desk calls heard() after each step, in the thread of the run, and given() for each input; the page asks look().
"""
from __future__ import annotations

import threading
import time

from .pane import Pane
from .recorder import Recorder
from .source import Run, classes
from .steps import steps, told

LOOKED_S = 4.0                  # a page that hasn't asked for so long is gone
RATE_S = 1.0                    # of board time, over which the blocks' use is taken


class View:
    def __init__(self, run, between, kinds=None, panes=None):
        """run(): the Run going on now, or None while there is none. between(job): have job() done between two steps of it.
        kinds, panes: the classes of sources and panes; those of the two packages, unless told."""
        self._run, self._between, self._kinds = run, between, kinds
        self._panes = sorted(classes(".panes", Pane) if panes is None else panes, key=lambda p: p.order)
        self._asked = 0.0
        self._lock = threading.RLock()          # held while the recorder changes or is read
        self._recorder: Recorder | None = None
        self._listens: tuple | None = None      # Run.key of what the recorder was opened on
        self._made: dict[str, Pane] = {}
        self._use: list = []                    # [(board time, {place: how often})], the last RATE_S
        self.starts = 0                         # another number: another recorder, whose stories count from 0

    # -- the run's side
    def heard(self):
        """After a step, by the thread that did it."""
        if not self._recorder:
            return
        with self._lock:
            if self._recorder and (time.monotonic() - self._asked > LOOKED_S or self._listens != self._key()):
                self.close()
            if self._recorder:
                self._recorder.take()
                self._count()

    def given(self, address: str, value):
        if self._recorder:
            with self._lock:
                if self._recorder:
                    self._recorder.given(address, value)

    def _key(self):
        run = self._run()
        return run and run.key

    def _open(self):
        with self._lock:
            run = self._run()
            if run is None or self._recorder and self._listens == run.key:
                return
            self.close()
            r = Recorder(run, self._kinds)
            try:
                r.open()
            except Exception:
                r.close()
                raise
            about = r.about()
            self._made = {p.name: p(run.bench, about) for p in self._panes}
            self._recorder, self._listens, self._use = r, run.key, []
            self.starts += 1

    def close(self):
        with self._lock:
            r, self._recorder = self._recorder, None
            if r:
                r.close()

    def _count(self):
        r = self._recorder
        self._use.append((r.run.bench.t, r.used))
        while len(self._use) > 2 and self._use[-1][0] - self._use[1][0] >= RATE_S:
            self._use.pop(0)

    # -- the page's side
    def look(self, after: int = 0, starts: int = 0) -> dict:
        """What changed since the recorder's count `after`, of the recorder number `starts`. The first look opens it."""
        self._asked = time.monotonic()
        if self._key() is None:
            return {"wait": "The circuit is starting."}
        if not self._recorder or self._listens != self._key():
            self._between(self._open)
        with self._lock:
            r = self._recorder
            if r is None:
                return {"wait": "The board is starting."}
            if starts != self.starts:
                after = 0
            span = self._use[-1][0] - self._use[0][0] if len(self._use) > 1 else 0
            often: dict = {}
            for _, use in self._use[1:]:
                for k, n in use.items():
                    often[k] = often.get(k, 0) + n
            return {"starts": self.starts, "count": r.count, "t": r.run.bench.t, "ideal": r.run.circuit is None, "cannot": r.cannot(),
                    "now": r.now, "often": {k: n / span for k, n in often.items()} if span else {},
                    "stories": [self._head(s) | ({"before": s.before, "steps": [told(x) for x in steps(s)]} if s.given else {}) for s in r.stories.values() if s.changed > after]}

    @staticmethod
    def _head(s) -> dict:
        e = s.root
        return {"id": s.id, "given": s.given, "t": e.t, "say": e.say, "at": e.at, "in": e.code.function if e.code else None, "times": s.times, "every": s.every,
                "more": s.more, "kind": "|".join(map(str, s.key[:2])) + str(s.key[2] if s.key else "")}

    def story(self, number: int) -> dict:
        """One of the board's own stories, whole."""
        with self._lock:
            s = self._recorder and self._recorder.stories.get(number)
            if not s:
                raise KeyError("this has come again since: pick it anew")
            return {**self._head(s), "before": s.before, "steps": [told(x) for x in steps(s)]}

    def panes(self) -> list[dict]:
        return [{"name": p.name, "title": p.title} for p in self._panes]

    def ground(self, name: str) -> dict:
        return self._made[name].ground()

    def more(self, name: str, what: str):
        return self._made[name].more(what)
