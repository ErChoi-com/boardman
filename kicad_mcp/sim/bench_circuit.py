"""The board's real circuit, run for the bench's page: a co-simulation in a thread of its own, a stretch at a time.

Which one is the engine's: cosim_live.LiveCosim, compiled and about as fast as the board, or cosim.Cosim with ngspice, exact and many times
slower. It is asked for some time (or to go on until told to stop), and what each stretch gave goes to `heard`; the page can play that back.
What the user does in between counts from the next stretch.
"""
from __future__ import annotations

import queue
import threading
import time
from collections import deque

from .cosim import Cosim

STRETCH_S = 0.02                # of circuit time in one call of the compiled engine: each call costs about as much as a millisecond of running
PACE_OVER = 20                  # stretches over which the pace is taken
MOST_S = 20.0                   # of circuit time in one go


class CircuitRun:
    """One co-simulation. state: starting, compiling, paused, running, failed or closed. pace: seconds of computing for one of circuit time."""

    def __init__(self, bench, nets: list[str], heard, prepare, exact: bool = False):
        """heard(cosim): after each stretch, whose slices are at the end of cosim.trace. prepare(cosim): once, when it is up, to give it the
        inputs as they are. exact: with ngspice."""
        self.exact = exact
        self.longest = STRETCH_S                # of a stretch; less while an input has to follow a wave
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

        def compiled(c: Cosim):
            changed = job(c)
            if first:                           # its last form for now: what the first run would wait for
                self._compile(c)
            return changed
        return self.do(compiled)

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
        """Run so long, telling of each stretch. Only from this thread: from a job of do()."""
        c = self.cosim
        left = max(1, round(seconds / c.slice))
        while left > 0:
            self._compile(c)
            n = min(left, self._stretch(c))
            was, t0 = time.monotonic(), c.t
            c.run(n * c.slice)
            left -= n
            self.t = c.t
            self._heard(c)
            del c.trace[:-1]                    # what the page needs of it, it has: each slice holds every net
            self._times.append((time.monotonic() - was, c.t - t0))
            self.pace = sum(w for w, _ in self._times) / sum(t for _, t in self._times)

    def _stretch(self, c: Cosim) -> int:
        """Slices of one call."""
        return max(1, round(self.longest / c.slice)) if getattr(c, "live", None) else 1

    def _compile(self, c: Cosim):
        if not self.exact and not c.live and not c.why_exact:
            was, self.state = self.state, "compiling"
            c.prepare()
            self.state = was

    def _kind(self) -> type[Cosim]:
        if self.exact:
            return Cosim
        from .cosim_live import LiveCosim           # with all that compiles a circuit: only where it is wanted
        return LiveCosim

    @property
    def engine(self) -> dict:
        """Which engine it runs on, and for the compiled one how far it was from ngspice: LiveCosim.live_info()."""
        c = self.cosim
        return c.live_info() if c and not self.exact else {"engine": "exact", "why_exact": [], "error": None}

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
            c = self.cosim = self._kind()(b.schematic, b.elf, b.firmware, chips=b.chips, peer=b.peer)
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
                was = c.t
                self.advance(min(self.left, self._stretch(c) * c.slice))
                with self._counting:
                    self.left = max(self.left - (c.t - was), 0.0)
        except Exception as e:          # noqa: BLE001  (shown on the page; the live bench goes on)
            self.error, self.state = f"{type(e).__name__}: {e}"[:1500], "failed"
        finally:
            if self.cosim:
                self.cosim.close()
