"""One bench as its page and the bench tool see it: the arrangement of elements, the inputs as given, and what every
joined address did over time, from the live run or from the circuit.

Live: the firmware runs in its simulator at about the board's pace, on ideal inputs. Circuit: the same firmware beside the
board's real circuit in ngspice, much slower; it starts from its reset with the inputs as they are. The two never mix:
each has its own samples, and an address that a mode can't tell gives nothing there.
"""
from __future__ import annotations

import math
import threading
import time
from collections import deque
from pathlib import Path

from .bench import is_pressed
from .bench_circuit import STRETCH_S, CircuitRun
from .bench_elements import FOLDER, Kinds
from .bench_layout import FILE, Layout, addresses
from .bench_signals import Signals
from .bench_suggest import MOST_IN_READOUT, printed_size, suggest
from .inside.source import Run
from .inside.view import View

LIVE, CIRCUIT, EXACT = "live", "circuit", "exact"      # EXACT is asked for only: the circuit, with ngspice itself
HELD = ("button:", "input:", "pin:", "part:")       # what stays as it was given
LET_GO = ("auto", "none", "release", "pull")
MOST_SAMPLES = 40_000               # kept of each mode
SLOW_EVERY = 5                      # variables are read in every so many steps: each read stops the simulator a moment
MOST_LIVE_HZ = 25.0                 # of a generator in the live run
DEAD_V = 0.02                       # a supply below this has nothing on it
FAST_SLICE_S = 0.002                # the shortest step of the live run, while a generator needs it
WAVES = ("steady", "sine", "square", "triangle", "ramp")
STEPS_A_PERIOD = 20
FIRST_LOOK_S, FIRST_LOOK_WALL_S = 0.6, 6.0  # board time the firmware gets before the elements are chosen, and the wall time that may take


def wave(w: dict, t: float) -> float:
    """What a generator gives at t."""
    lo, hi, phase = w["low"], w["high"], (t * w["hz"]) % 1.0
    share = {"steady": 1.0, "sine": 0.5 - 0.5 * math.cos(2 * math.pi * phase), "square": 1.0 if phase < w["duty"] else 0.0,
             "triangle": 2 * phase if phase < 0.5 else 2 - 2 * phase, "ramp": phase}[w["wave"]]
    return lo + (hi - lo) * share


class Desk:
    def __init__(self, bench, look: bool = True):
        """look: let the firmware run a moment first, so that what it sets up and prints counts for the first arrangement."""
        self.bench = bench
        self.folder = Path(bench.schematic).parent
        self.kinds = Kinds(self.folder / FOLDER)
        self.layout = Layout(self.kinds, self.folder / FILE, Path(bench.elf).stem)
        self.mode = LIVE
        self.circuit: CircuitRun | None = None
        self._exact = False
        self.signals = {LIVE: Signals(bench)}
        self.given: dict = {}           # address -> the last value given to it; the generators' too
        self._told: dict = {LIVE: {}, CIRCUIT: {}}      # what each run was last given of that
        self._samples = {LIVE: deque(maxlen=MOST_SAMPLES), CIRCUIT: deque(maxlen=MOST_SAMPLES)}
        self._last: dict = {LIVE: {}, CIRCUIT: {}}
        self._seq = {LIVE: 0, CIRCUIT: 0}
        self._from = {LIVE: 0, CIRCUIT: 0}      # the sample a run began with: who has seen none since needs everything
        self._cursors: dict = {LIVE: {}, CIRCUIT: {}}
        # Taken in this order: _switching, _changing, the bench's own (bench.hold), _lock. The run's thread has the bench's when it
        # comes here, so it only tries for _changing.
        self._switching = threading.RLock()     # held while the run is exchanged or begins anew
        self._changing = threading.RLock()      # held while the arrangement changes
        self._lock = threading.RLock()          # held while the samples change
        self._wall: deque = deque(maxlen=60)
        self._new_print = False                 # printed since the page was last looked at for it
        self._early = not look and not self.layout.elements     # arranged before the firmware set anything up: again once it has
        self.inside = View(self._going, self._between)
        bench.before_step.append(self._before)
        bench.after_step.append(self._after)
        if look and not self.layout.elements:
            self._first_look()
        if not self.layout.elements:
            self.suggest()
        self.sample(LIVE)

    # -- the arrangement
    def _first_look(self):
        end = time.monotonic() + FIRST_LOOK_WALL_S
        while self.bench.t < FIRST_LOOK_S and time.monotonic() < end:
            self.bench.run(0.05)

    def suggest(self, asked: bool = True):
        with self._changing:
            self.layout.fill(suggest(self.here, self.kinds, getattr(self.bench, "picture", None)), asked)

    def _regrow(self, printed: bool):
        """What the firmware does by now, on a page nobody has arranged: from the run's thread, which must not wait for one who arranges it."""
        early, self._new_print = self._early and self.bench.t >= FIRST_LOOK_S, self._new_print or printed
        if not (early or self._new_print) or not self._changing.acquire(blocking=False):
            return
        try:
            if early:
                self._early = False
                self.suggest(asked=False)
            self._grow()
            self._new_print = False
        except ValueError as e:             # someone's bench.json that can't be read: the run goes on
            self.bench.add_error(str(e))
        finally:
            self._changing.release()

    def _grow(self):
        """A program that begins to print values later gets its readout then."""
        names = list(self.signals[LIVE].printed.values)[:MOST_IN_READOUT]
        kind = self.kinds.best("numbers")
        if self.layout.saved or not self.layout.elements or not names or kind is None or "values" not in self.kinds.get(kind)["bind"]:
            return
        has = next((e for e in self.layout.elements if e["kind"] == kind), None)
        if has and addresses(has) and not all(a.startswith("print:") for a in addresses(has)):
            return
        if any(f"print:{n}" not in addresses(has or {}) for n in names):
            self.layout.grow({**({"id": has["id"]} if has else {}), "kind": kind, "title": "Printed values", "bind": {"values": [f"print:{n}" for n in names]}, "size": printed_size(len(names))})

    def edit(self, steps: list) -> list[str]:
        with self._changing:
            touched = self.layout.edit(steps)
        self.sample(self.mode)
        return touched

    @property
    def here(self) -> Signals:
        return self.signals[self.mode]

    def joined(self) -> list[str]:
        out = []
        for e in self.layout.elements:
            if e["id"] in self.layout.unread:
                continue
            whole = self.kinds.get(e["kind"])["whole"]
            out += addresses(e) + (self.signals[LIVE].whole(whole) if whole else [])
        return list(dict.fromkeys(out))

    # -- time goes by
    def _before(self, bench, seconds: float):
        waves = {a: v for a, v in list(self.given.items()) if isinstance(v, dict)}
        for a, w in waves.items():
            try:
                self.signals[LIVE].write(a, self._as(a, wave(w, bench.t + seconds / 2)))
            except (KeyError, ValueError) as e:
                bench.add_error(f"{a}: {e}")
                self.given.pop(a, None)
        fastest = max([w["hz"] for w in waves.values() if w["wave"] != "steady"], default=0)
        from .bench import SLICE_S
        bench.slice_s = min(SLICE_S, max(FAST_SLICE_S, 1 / (STEPS_A_PERIOD * fastest))) if fastest else SLICE_S

    @staticmethod
    def _as(addr: str, volts: float):
        """A generator on a pin that reads levels gives those."""
        return volts > 0.5 if addr.startswith("pin:") else round(volts, 4)

    def _after(self, bench):
        self._wall.append((time.monotonic(), bench.t))
        self.sample(LIVE)
        if self.mode == LIVE:
            self.inside.heard()

    def _heard(self, cosim):
        self.sample(CIRCUIT)

    def sample(self, mode: str, every: bool = False):
        """Note what every joined address says now, where it isn't what it said before. every: the firmware's variables too, each time."""
        s = self.signals[mode]
        if mode == CIRCUIT and s.circuit is None or s.bench._closed:
            return
        try:
            with s.bench.hold():
                self._sample(s, mode, every)
        except RuntimeError:
            if not s.bench._closed:         # closed while this waited: nothing to tell any more
                raise

    def _sample(self, s: Signals, mode: str, every: bool):
        if s is not self.signals[mode]:
            return
        new, self._cursors[mode] = s.bench.uart_since(self._cursors[mode])
        for uart, text in new.items():
            s.printed.feed(uart, text)
        if mode == LIVE:
            self._regrow(bool(new))
        wanted = self.joined()
        with self._lock:
            last = self._last[mode]
            if mode == CIRCUIT and s.circuit:
                self._between_looks(s, wanted, last)
            n = self._seq[mode] = self._seq[mode] + 1
            if n % SLOW_EVERY and not every and all(a in last for a in wanted if a.startswith("var:")):
                wanted = [a for a in wanted if not a.startswith("var:")]
            try:
                now = s.read(wanted)
            except Exception as e:      # noqa: BLE001  (a value that can't be read must not stop the run)
                s.bench.add_error(f"reading the bench: {e}")
                return
            changed = {a: v for a, v in now.items() if last.get(a) != v}
            last.update(changed)
            changed.update({f"text:{u}": x for u, x in new.items()})
            t = s.bench.t if mode == LIVE else self.circuit.cosim.t if self.circuit and self.circuit.cosim else 0.0
            self._samples[mode].append((n, round(t, 6), changed))

    def _between_looks(self, s: Signals, wanted: list, last: dict):
        """The slices of a stretch before its last: only the circuit is known at each."""
        rows, trace = self._samples[CIRCUIT], s.circuit.trace
        for row in trace[-(round(self.circuit.longest / s.circuit.slice) + 1):-1]:
            if rows and row["t"] > rows[-1][1] + 1e-9:
                now = s.of_slice(wanted, row["v"])
                if changed := {a: v for a, v in now.items() if last.get(a) != v}:
                    last.update(changed)
                    self._seq[CIRCUIT] += 1
                    rows.append((self._seq[CIRCUIT], round(row["t"], 6), changed))

    def since(self, after: int, mode: str) -> dict:
        """The samples after number `after`; from 0, or when some are gone, everything known now first."""
        with self._lock:
            rows, last = self._samples[mode], self._seq[mode]
            whole = after < max(self._from[mode], 1) or after > last or bool(rows) and after < rows[0][0] - 1
            if whole:
                return {"seq": last, "whole": True, "samples": [[rows[-1][1] if rows else 0.0, dict(self._last[mode])]],
                        "text": dict(self.signals[mode].bench.uart_text) if mode == LIVE or self.signals[mode].circuit else {}}
            new = []
            for n, t, changed in reversed(rows):
                if n <= after:
                    break
                new.append([t, changed])
            return {"seq": last, "samples": new[::-1]}

    # -- inputs
    def give(self, values: dict):
        """{address: value}: what the outside does from now on. A generator is a value too: {wave, hz, low, high, duty}."""
        mode = self.mode                    # which may change while this waits for the circuit
        for a, v in values.items():
            if isinstance(v, dict):
                v = self._generator(a, v)
            if mode == CIRCUIT and self._kept_for_the_start(a, v):
                continue
            if mode == CIRCUIT:
                self._give_circuit(a, v)
            else:
                with self.bench.hold():     # no step between what is told of it and what it does
                    if not isinstance(v, dict):
                        self.signals[LIVE].write(a, v)
                    self.inside.given(a, v)
            self._note(a, v, mode)
        if self.mode != mode:
            self._carry(self.mode)
        elif mode == LIVE and not self.bench._running.is_set():
            self.sample(LIVE, every=True)   # nothing else would tell of it while the board stands still

    def press(self, name: str, down: bool):
        """A button, or a pin wired to a switch the schematic doesn't draw as one: pressed, it goes the other way from its pull."""
        kind, d = self.bench._find(name, ("button", "digital"))
        if kind == "button":
            return self.give({f"button:{d['id']}": bool(down)})
        pull = self.here.bench.last.get("pins", {}).get(d["pin"], {}).get("pull") or d["pull_external"] or "up"
        self.give({f"pin:{d['pin']}": pull != "up" if down else None})

    def set(self, name: str, value):
        """An input by its bare name, as Bench.set takes it: volts, 'high' / 'low' / 'auto', pressed or not."""
        a, word = self.here.address_of(name), str(value).lower()
        level = {"high": True, "low": False, "1": True, "0": False, "true": True, "false": False, "h": True, "l": False, "on": True, "off": False}
        if a.startswith("button:"):
            return self.give({a: is_pressed(self.bench._find(name, ("button",))[1], value)})
        if a.startswith("pin:"):
            if word not in level and word not in LET_GO:
                raise ValueError(f"{name}: give high, low or auto, not {value!r}")
            return self.give({a: level.get(word)})
        if word not in (*LET_GO, "high", "low"):
            return self.give({a: float(value)})
        if self.mode == LIVE:               # an analog input as a digital one: only the live run knows such a hold
            self.bench.set(name, value)
            self._note(a, {"high": self.bench.top, "low": 0.0}.get(word), LIVE)
        else:
            self.give({a: {"high": self.bench.top, "low": 0.0}.get(word, self.bench.top / 2)})

    def _note(self, a: str, v, *told: str):
        """Keep what was given, for the other run and a new one; told: the runs that have it already."""
        if not a.startswith(HELD) and a != "supply":
            return
        with self._lock:
            for kept in (self.given, *(self._told[m] for m in told)):
                kept[a] = v
                if v is None or v is False and a.startswith("button:"):
                    del kept[a]

    def _kept_for_the_start(self, a: str, v) -> bool:
        """While the circuit starts an input is only kept: it begins with all of them. What nobody keeps (a turn, a text) waits for it."""
        self.signals[LIVE].describe(a)
        with self._lock:
            if self.circuit.state != "starting" or not a.startswith(HELD) and a != "supply":
                return False
            self._note(a, v)
            return True

    def _carry(self, mode: str):
        """The inputs as they are now, to the run one goes to: what changed while the other one ran."""
        with self._lock:
            was, given = self._told[mode], dict(self.given)
            self._told[mode] = dict(given)
        for a in dict.fromkeys([*was, *given]):
            v = given.get(a, False if a.startswith("button:") else None)
            if v == was.get(a, False if a.startswith("button:") else None) or v is None and not a.startswith("pin:"):
                continue
            try:
                if mode == CIRCUIT:
                    self._give_circuit(a, v)
                elif not isinstance(v, dict) and a != "supply":
                    self.signals[LIVE].write(a, v)
            except (KeyError, ValueError, RuntimeError) as e:
                self.signals[mode].bench.add_error(f"{a}: {e.args[0] if e.args else e}")
        self.sample(mode)

    def _generator(self, a: str, w: dict) -> dict:
        d = self.here.describe(a)
        if not a.startswith(("input:", "pin:", "part:")) or d["way"] == "out":
            raise ValueError(f"a generator goes on an analog input, a pin or a sensor's value, not on {a}")
        w = {"wave": "sine", "hz": 1.0, "low": 0.0, "high": d["max"] if d["max"] is not None else 1.0, "duty": 0.5, **w}
        if set(w) != {"wave", "hz", "low", "high", "duty"} or w["wave"] not in WAVES:
            raise ValueError(f"a generator is {{wave: {' | '.join(WAVES)}, hz, low, high, duty}}, got {w}")
        for k in ("hz", "low", "high", "duty"):
            if isinstance(w[k], bool) or not isinstance(w[k], (int, float)) or not math.isfinite(w[k]):
                raise ValueError(f"generator: {k} is a number, got {w[k]!r}")
        most = MOST_LIVE_HZ if self.mode == LIVE else (100_000.0 if w["wave"] == "square" and not a.startswith("part:") else 1 / (STEPS_A_PERIOD * self.circuit.cosim.slice) if self.circuit and self.circuit.cosim else 100.0)
        if not 0.01 <= w["hz"] <= most:
            raise ValueError(f"a generator's {w['wave']} goes from 0.01 to {most:g} Hz in the {self.mode} run" + (": the circuit run takes a faster one" if self.mode == LIVE else ""))
        if not 0.01 <= w["duty"] <= 0.99:
            raise ValueError("generator: duty is from 0.01 to 0.99")
        if a.startswith("input:") and not 0 <= min(w["low"], w["high"]) <= max(w["low"], w["high"]) <= d["max"]:
            raise ValueError(f"{a} takes 0 to {d['max']:g} V")
        return w

    # -- the circuit
    def _give_circuit(self, a: str, v):
        run = self.circuit
        self.signals[LIVE].describe(a)
        net = self._net(a)
        if net and v is not None:
            run.put_sources([net])          # waits until the circuit is up, when it is starting

        def job(c):
            self._apply(self.signals[CIRCUIT], c, a, v)
            self.inside.given(a, v)
        run.do(job)

    def _net(self, a: str) -> str | None:
        """The net an input is given on, for those that need a source in the circuit."""
        head, _, name = a.partition(":")
        plan = self.bench.plan
        if head == "pin":
            return plan["pins"][self.here._pin(name)]["net"].lstrip("/")
        if head == "input":
            return next(x["net"] for x in plan["analog"] if name in (x["net"], x["pin"])).lstrip("/")
        return None

    def _apply(self, s: Signals, c, a: str, v):
        if not isinstance(v, dict):
            return s.write(a, v)
        net = self._net(a)
        if v["wave"] == "square" and net and net not in c.board.sticks:
            volts = (0.0, c.supply_volts()) if a.startswith("pin:") else (v["low"], v["high"])
            return c.put(net, volts[1], (v["hz"], v["duty"], volts[0]))
        return s.write(a, self._as(a, wave(v, c.t + c.slice / 2)))

    def _prepare(self, c):
        """A circuit that begins: the inputs as they are."""
        s = self.signals[CIRCUIT]
        if s.circuit is not c:
            s = self.signals[CIRCUIT] = Signals(c.bench, c, lambda seconds: self.circuit.advance(seconds))
        self._anew(CIRCUIT)
        with self._lock:
            given = dict(self.given)
            gone = {a: False if a.startswith("button:") else None for a in self._told[CIRCUIT] if a not in given and a.startswith(("button:", "pin:"))}
            self._told[CIRCUIT] = told = {}
        for a, v in {**gone, **given}.items():
            net = self._net(a)
            if net and net not in c.board.sticks and net not in c.board.instruments:
                continue                    # it has no source yet: _carry() or the start's put_sources() sees to it
            if a in given:
                told[a] = v
            try:
                self._apply(s, c, a, v)
            except (KeyError, ValueError) as e:
                c.bench.add_error(f"{a}: {e}")
        self.sample(CIRCUIT)

    def _anew(self, mode: str):
        """The run began again: nothing of what was known counts any more."""
        with self._lock:
            self._samples[mode].clear()
            self._last[mode] = {}
            self._seq[mode] += 1
            self._from[mode] = self._seq[mode]

    def _waves_in_circuit(self, c):
        fastest = 0.0
        for a, w in list(self.given.items()):
            net = self._net(a)
            if isinstance(w, dict) and w["wave"] != "steady" and not (w["wave"] == "square" and net and net not in c.board.sticks):
                self._apply(self.signals[CIRCUIT], c, a, w)
                fastest = max(fastest, w["hz"])
        self.circuit.longest = min(STRETCH_S, 1 / (STEPS_A_PERIOD * fastest)) if fastest else STRETCH_S

    def _stretch_done(self, c):
        self._heard(c)
        if self.mode == CIRCUIT:
            self.inside.heard()
        self._waves_in_circuit(c)

    def switch(self, mode: str):
        """To the live run or to the circuit, compiled or exact; the one it leaves stands still meanwhile."""
        if mode not in (LIVE, CIRCUIT, EXACT):
            raise ValueError(f"mode is {LIVE}, {CIRCUIT} or {EXACT}")
        exact, mode = mode == EXACT, CIRCUIT if mode == EXACT else mode
        with self._switching:
            other = mode == CIRCUIT and self.circuit is not None and self.circuit.exact != exact
            if mode == self.mode and not other:
                return
            if mode == CIRCUIT:
                self.bench.pause()
                self._exact = exact
                if other:
                    self.circuit.close()
                if self.circuit is None or self.circuit.state in ("failed", "closed"):
                    self._start_circuit()
                else:
                    threading.Thread(target=self._quietly, args=(lambda: self._carry(CIRCUIT),), daemon=True).start()
                self.mode = CIRCUIT
                return
            self.circuit.pause()
            self.mode = LIVE
            self._carry(LIVE)

    def _start_circuit(self):
        self.signals[CIRCUIT] = self.signals[LIVE]          # until the circuit is up
        self._anew(CIRCUIT)
        self._cursors[CIRCUIT] = {}
        self._told[CIRCUIT] = {}
        run = self.circuit = CircuitRun(self.bench, self.signals[LIVE].nets(), self._stretch_done, self._prepare, self._exact)

        def nets():
            with self._lock:                # whoever saw it starting has kept his input by now
                return {n for a in self._inputs() if (n := self._net(a))}
        threading.Thread(target=self._quietly, args=(lambda: run.put_sources(nets, first=True),), daemon=True).start()

    def _inputs(self) -> list[str]:
        """The addresses the page's elements put something on."""
        out = []
        for e in self.layout.elements:
            if e["id"] in self.layout.unread:
                continue
            for slot, b in self.kinds.get(e["kind"])["bind"].items():
                if b["way"] != "out" and slot in e["bind"]:
                    out += addresses({"bind": {slot: e["bind"][slot]}})
        return [a for a in {*out, *self.given} if a.startswith(("input:", "pin:"))]

    @staticmethod
    def _quietly(what):
        try:
            what()
        except Exception:               # noqa: BLE001  (its own state says what went wrong)
            pass

    # -- the inside view (inside/view.py)
    def _going(self) -> Run | None:
        if self.mode == LIVE:
            return Run(self.bench)
        c = self.circuit.cosim if self.circuit and self.circuit.state in ("running", "paused") else None
        return c and Run(c.bench, c)

    def _between(self, job):
        """Have job() done between two steps of the run there is now."""
        if self.mode == CIRCUIT:
            return self.circuit.do(lambda _: job())
        with self.bench.hold():
            return job()

    # -- the run
    def play(self, seconds: float | None = None):
        if self.mode == CIRCUIT:
            return self.circuit.play(seconds)
        if seconds is None:
            return self.bench.resume()
        self.bench.pause()
        return self.bench.run(seconds)

    def pause(self):
        self.circuit.pause() if self.mode == CIRCUIT else self.bench.pause()

    def restart(self):
        """The board's power off and on, with the firmware as it is on disk now."""
        with self._switching:
            if self.mode == CIRCUIT:
                self.circuit.close()
                self._start_circuit()
                return
            with self.bench.hold():             # nobody reads the old one's values into the new one's
                try:
                    self.bench.restart()
                except Exception as e:
                    self.bench.add_error(f"it didn't start again: {e}")
                    raise
                self.signals[LIVE] = Signals(self.bench)
                self._cursors[LIVE] = self.bench.uart_since({})[1]
                self._anew(LIVE)
            self.sample(LIVE)

    def pace(self) -> float | None:
        """Seconds that pass here for one of the board's."""
        if self.mode == CIRCUIT:
            return self.circuit.pace
        rows = [r for r in self._wall if r[0] > time.monotonic() - 3]
        if len(rows) < 5 or rows[-1][1] <= rows[0][1]:
            return None
        return (rows[-1][0] - rows[0][0]) / (rows[-1][1] - rows[0][1])

    def status(self) -> dict:
        run, b = self.circuit, self.here.bench
        out = {"given": dict(self.given), "mode": self.mode, "rev": self.layout.rev, "saved": self.layout.saved, "pace": self.pace(), "closed": self.bench._closed,
               "errors": list(b.errors), "noticed": list(b.state().get("noticed", []))}
        if self.mode == CIRCUIT:
            c = run.cosim
            with self._lock:
                dead = [a[6:] for a, v in self._last[CIRCUIT].items() if a.startswith("volts:") and run.t > .01 and v and max(map(abs, v)) < DEAD_V]
            if dead:
                out["noticed"].insert(0, f"{', '.join(dead)}: no voltage. Nothing in this circuit feeds {'it' if len(dead) == 1 else 'them'}: the microcontroller's supply is what the simulation puts in.")
            return {**out, "t": round(run.t, 6), "running": run.state == "running", "state": run.state, "failed": run.error, "starts": run.starts,
                    "left": None if run.left == float("inf") else round(max(run.left, 0), 6), "slice_s": c.slice if c else None,
                    "engine": {k: v for k, v in run.engine.items() if k in ("engine", "why_exact", "error")} if c else None}
        return {**out, "t": round(b.t, 6), "running": b._running.is_set(), "state": "running" if b._running.is_set() else "paused", "speed": b.speed}

    def describe(self) -> dict:
        """{address: what it is} of all that is joined; one that isn't there has `wrong`."""
        out = {}
        for a in self.joined():
            try:
                out[a] = self.here.describe(a)
            except (KeyError, ValueError) as e:
                out[a] = {"type": "none", "title": a, "wrong": str(e.args[0] if e.args else e)}
        return out

    def close(self):
        self.inside.close()
        if self.circuit:
            self.circuit.close()
