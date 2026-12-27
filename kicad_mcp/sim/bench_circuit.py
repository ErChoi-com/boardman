"""The board's real circuit, run for the bench's page: cosim.Cosim in a thread of its own, a slice at a time.

It computes much slower than the board would run, so it is asked for a stretch (or to go on until told to stop), and what
each slice gave goes to `heard`; the page plays that back. What the user does in between counts from the next slice.
"""
from __future__ import annotations

import queue
import threading
import time
from collections import deque

from .cosim import Cosim

PACE_OVER = 20                  # slices over which the pace is taken
MOST_S = 20.0                   # of circuit time in one go


class CircuitRun:
    """One co-simulation. state: starting, paused, running, failed or closed. pace: seconds of computing for one of circuit time."""

    def __init__(self, bench, nets: list[str], heard, prepare):
        """heard(cosim): after each slice. prepare(cosim): once, when it is up, to give it the inputs as they are."""
        self._bench, self._nets, self._heard, self._prepare = bench, nets, heard, prepare
        self.cosim: Cosim | None = None
        self.state, self.error = "starting", None
        self.sources: set = set()               # the nets that have a source of the bench's own
        self.pace: float | None = None
        self.t = 0.0
        self.left = 0.0                         # circuit time still to run
        self._counting = threading.Lock()       # a pause that comes as a slice ends still counts
        self.starts = 0                         # how often the circuit began again at 0
        self._todo: queue.Queue = queue.Queue()
        self._times: deque = deque(maxlen=PACE_OVER)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._work, name="bench-circuit", daemon=True)
        self._thread.start()

    # -- what others ask of it
    def play(self, seconds: float | None = None):
        """Go on for so long, or (None) until told to stop."""
        if seconds is not None and not 0 < seconds <= MOST_S:
            raise ValueError(f"seconds must be above 0 and at most {MOST_S:g}")
        self._up()
        with self._counting:
            self.left = float("inf") if seconds is None else float(seconds)
        self._todo.put(None)

    def pause(self):
        with self._counting:
            self.left = 0.0

    def do(self, what):
        """Have what(cosim) done between two slices; an error of it is raised here."""
        self._up()
        box, done = {}, threading.Event()

        def job(c):
            try:
                box["value"] = what(c)
            except Exception as e:      # noqa: BLE001  (goes to the one who asked)
                box["error"] = e
            finally:
                done.set()
        self._todo.put(job)
        while not done.wait(0.5):
            if not self._thread.is_alive():
                self._up()
                raise RuntimeError("the circuit's run has ended")
        if "error" in box:
            raise box["error"]
        return box.get("value")

    def put_sources(self, nets, first: bool = False) -> bool:
        """Give these nets a source of the bench's own; the circuit then begins again at 0, the firmware goes on. Whether it had to.
        first: nets() says which, once the circuit is up, and what was given while it started is told to it."""
        def job(c: Cosim):
            new = {n.lstrip("/") for n in (nets() if first else nets)} - set(c.board.sticks) - self.sources
            if not new:
                if first:
                    self._prepare(c)
                return False
            self.sources |= new
            c.instruments = set(self.sources)
            self._begin(c)
            return True
        return self.do(job)

    def close(self):
        self._stop.set()
        self._todo.put(None)
        self._thread.join(150)
        self.state = "closed"

    def _up(self):
        if self.state in ("failed", "closed"):
            raise RuntimeError(self.error or "the circuit isn't running")

    # -- the thread
    def advance(self, seconds: float):
        """Run so long, telling of each slice. Only from this thread: from a job of do()."""
        c = self.cosim
        for _ in range(max(1, round(seconds / c.slice))):
            was = time.monotonic()
            c.run(c.slice)
            self.t = c.t
            self._times.append((time.monotonic() - was) / c.slice)
            self.pace = sum(self._times) / len(self._times)
            self._heard(c)
            del c.trace[:-1]                    # what the page needs of it, it has: each slice holds every net

    def _begin(self, c: Cosim):
        if c.spice or c.trace:
            c.restart_circuit()
        elif c.instruments != set(c.board.instruments):
            c.restart_circuit()
        c.record(self._nets)
        self._prepare(c)
        self.starts += 1
        self.t = 0.0

    def _work(self):
        b = self._bench
        try:
            c = self.cosim = Cosim(b.schematic, b.elf, b.firmware, chips=b.chips)
            self._begin(c)
            self.state = "paused"
            while not self._stop.is_set():
                while not self._todo.empty() or self.left < c.slice / 2:
                    if self._todo.empty():
                        self.state = "paused"
                        self._times.clear()
                    job = self._todo.get()
                    if self._stop.is_set():
                        return
                    if job:
                        job(c)
                self.state = "running"
                self.advance(c.slice)
                with self._counting:
                    self.left = max(self.left - c.slice, 0.0)
        except Exception as e:          # noqa: BLE001  (shown on the page; the live bench goes on)
            self.error, self.state = f"{type(e).__name__}: {e}"[:1500], "failed"
        finally:
            if self.cosim:
                self.cosim.close()
