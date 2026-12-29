"""The co-simulation with its circuit baked (kicad_mcp/bake) and run inside the firmware's simulator: fast enough to play with.

`LiveCosim` is a cosim.Cosim with another circuit engine; cosim.py knows nothing of it. Here too: which inputs a board's circuit has and what they can do (`ranges`), the baking with
the simulator itself as the runner, the comparison with ngspice on the same random inputs (`Checked`), the saved models, and what a
chip's simulator is told to run one (cosim_live_chips.py). A model belongs to one circuit: its file is named after the netlist's lines, the watched
vectors and the solver, so a changed value, part or seed is another model."""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path

import numpy as np

from ..bake.bake import MOST_WORK, Baked, Limits, NotBaked, Probe, bake, distance, fingerprint, peaks, random_probe
from ..bake.known import rails
from .backend import BackendError
from .cosim import RIPPLE_SPAN, RIPPLE_STEP, Cosim, _node, _repl_clock
from .cosim_live_chips import chip_of
from .cosim_spice import SpiceError, Stepper

SUPPLY = 0.12                   # the supply is tried this share up and down from its nominal
PWM_HZ = (1e3, 20e3)            # tried on a pin that has a timer, beside the frequency it has now
CHECK_SLICES = (40, 16)         # ngspice runs this many slices without a PWM, and this many with one
STEADY = 160                    # slices a PWM runs on in the bake's own check of its leaps
MIPS = 48                       # what a chip of a faster clock or an unknown one computes at: more takes longer and seldom shows
FAR = 0.02                      # of the supply: a net that is further from ngspice than this in the comparison is said in the notes
PROOFS = 6                      # runs with other random inputs that a finished model has to come through
SAVED_ENV = "BOARDMAN_BAKED"    # the folder of saved models


def saved_dir() -> Path:
    v = os.environ.get(SAVED_ENV)
    return Path(v) if v else Path.home() / ".boardman" / "baked"


def ranges(board, plan: dict, pins: dict, hz_now) -> dict:
    """What each input of this board's circuit can do while it runs: input -> what bake.random_probe draws from. pins: the chip's
    pins as the firmware has them now; hz_now(pin state): the frequency of a pin's PWM."""
    out: dict = {}
    for s in board.sticks.values():
        out[s["source"]] = {"levels": (0.0, 1.0)}
    for s in board.switches.values():
        out[s] = {"states": [0.0, 1.0]}
    if board.host:
        v = board.sources[board.host]
        out[board.host] = {"levels": (v * (1 - SUPPLY), v * (1 + SUPPLY / 2))}
    timed = {q["pin"] for q in plan["pins"].values() if q.get("timer")}
    for key in plan.get("timer_af") or {}:
        port, rest = key.split("#")
        timed |= {p for p, q in plan["pins"].items() if q["port"] == port and q["line"] == int(rest.split("@")[0])}
    for pin, b in board.pins.items():
        q = pins.get(pin, {})
        if not (q.get("oe", q.get("mode") == "out" or q.get("mode") == "af" and q.get("duty") is not None)):
            continue
        r: dict = {"states": [0.0, 1.0]}
        now = q.get("hz") or (hz_now(q) if q.get("mode") == "af" else None)
        if now or pin in timed and any(ld["pin"] == pin for ld in plan.get("loads", [])):
            r["pwm"] = [float(now)] if now else list(PWM_HZ)
        out[b["drv"]] = r
    return out


def pin_levels(board, want: dict) -> dict:
    """Input -> level, as the circuit has them at the start (a PWM: off; a switch: before it bounces)."""
    return {k: (v[0][1] if k in board.pwl else v[1] if v[0] == "level" else 0.0) for k, v in want.items()}


def spice_rows(lines: list, watch: list, pwl: set, probe: Probe, waves: set, stop=lambda: False) -> tuple[list, float]:
    """The same inputs through ngspice: rows as the solver's runner gives them, and the wall seconds."""
    t0, st = time.monotonic(), Stepper(lines, watch, tstop=1e4, tmax=probe.slice_s / 10, grid=probe.slice_s, waves=waves)
    rows, level = [], {n: 0.0 for n in pwl}
    todo: dict = {n: (v,) for n, v in probe.start.items()}
    changes = sorted(probe.changes, key=lambda c: c[0])
    try:
        for s in range(probe.slices):
            if stop():
                break
            while changes and changes[0][0] <= s:
                c = changes.pop(0)
                todo[c[1]] = tuple(c[2:])
            pulses, bounce = {}, {}
            for n, v in todo.items():
                if n in pwl:
                    bounce[n], level[n] = [(st.t, level[n]), (st.t + 1e-7, v[0])], v[0]
                else:
                    pulses[n] = Cosim._shape(("level", v[0]) if len(v) == 1 else ("pwm", *v))
            todo = {}
            r = st.step((s + 1) * probe.slice_s, pulses=pulses, pwl=bounce)
            rows.append([[r[w][k] for k in ("last", "min", "max", "mean")] for w in watch])
    finally:
        st.close()
    return rows, time.monotonic() - t0


class Checked:
    """A baked model held against ngspice, in the background: `error` fills in when it is done."""

    def __init__(self, baked: Baked, lines: list, pwl: set, runs: list, file: Path, waves: set):
        self.baked, self.file, self.error, self.failed = baked, file, None, None
        self._stop = False
        self._thread = threading.Thread(target=self._run, args=(lines, pwl, runs, waves), name="baked-check", daemon=True)
        self._thread.start()

    def _run(self, lines, pwl, runs, waves):
        worst, far = {"v": (0.0, "", 0), "i": (0.0, "", 0)}, {"v": (0.0, "", 0), "i": (0.0, "", 0)}
        slices, wall = 0, 0.0
        try:
            for probe, rows in runs:
                exact, took = spice_rows(lines, self.baked.watch, pwl, probe, waves, lambda: self._stop)
                if self._stop:
                    return
                slices, wall = slices + len(exact), wall + took
                off = distance(rows, exact, self.baked.watch)
                worst = {k: max(worst[k], off[k], key=lambda x: x[0]) for k in worst}
                off = peaks(rows, exact, self.baked.watch)
                far = {k: max(far[k], off[k], key=lambda x: x[0]) for k in far}
        except (SpiceError, OSError) as e:
            self.failed = f"ngspice did not finish the comparison: {e}"[:300]
            return
        # volts, amps: of a slice's mean, and of its end where it holds still. peak_: of its lowest and highest value
        got = {"volts": round(worst["v"][0], 5), "where_volts": worst["v"][1], "amps": round(worst["i"][0], 6), "where_amps": worst["i"][1],
               "peak_volts": round(far["v"][0], 4), "where_peak_volts": far["v"][1], "peak_amps": round(far["i"][0], 5), "where_peak_amps": far["i"][1],
               "against": "ngspice", "slices": slices, "ngspice_s": round(wall, 1)}
        keep = json.loads(self.file.read_text(encoding="utf-8"))
        _save(self.file, {**keep, "checked": got})
        self.error = got

    def wait(self, seconds: float | None = None):
        self._thread.join(seconds)

    def stop(self):
        self._stop = True
        self._thread.join(30)


def _save(file: Path, what: dict):
    file.parent.mkdir(parents=True, exist_ok=True)
    tmp = file.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(what), encoding="utf-8")
    os.replace(tmp, file)


class Live:
    """The baked circuit of one co-simulation: made or loaded, given to the chip's simulator, its results read back."""

    def __init__(self, cosim, chip, limits: Limits | None = None, check: bool = True):
        self.c, bd = cosim, cosim.board
        self.chip = chip
        lines = bd.netlist()
        names = {w.lower() for ln in lines[1:] for w in ln.split()}
        self.watch = sorted(v for v in bd.save if not v.startswith("v(") or v[2:-1].lower() in names)      # a net no part is on has no volts
        self.waves = {b["drv"] for b in bd.pins.values()}
        cosim._mcu_outputs()
        start = pin_levels(bd, cosim._want)
        self.can = ranges(bd, cosim.plan, cosim.bench.last.get("pins", {}), lambda q: cosim._pwm_hz(q.get("timer")))
        limits = limits or Limits()
        key = fingerprint(lines, self.watch, cosim.slice, sorted(self.can.items()), vars(limits))
        self.file = saved_dir() / f"{key}.json"
        self.checked: Checked | None = None
        t0 = time.monotonic()
        kept = json.loads(self.file.read_text(encoding="utf-8")) if self.file.is_file() else None
        self.from_file = kept is not None
        run = self.chip.run_model
        if kept:
            self.baked = Baked(**{k: kept[k] for k in ("model", "save", "watch", "inputs", "path", "blocks", "cost", "error", "notes", "seconds")})
        else:
            probe = random_probe(self.can, cosim.slice, 60, 1, start)
            steady = [Probe(start, [[0, n, r["pwm"][-1], 0.5]], cosim.slice, STEADY) for n, r in sorted(self.can.items()) if r.get("pwm")][:2]
            proof = [random_probe(self.can, cosim.slice, 40, 100 + k, start if k % 2 else None) for k in range(PROOFS)]
            self.baked = bake(lines, self.watch, probe, run, limits, steady=steady, hints=rails, proof=proof)
            _save(self.file, vars(self.baked))
        self.error = kept.get("checked") if kept else None
        if check and self.error is None:
            calm = {n: {k: v for k, v in r.items() if k != "pwm"} for n, r in self.can.items()}
            pwm = {n: r for n, r in self.can.items() if r.get("pwm")}
            probes = [random_probe(calm, cosim.slice, CHECK_SLICES[0], 2, start)]
            if pwm:
                probes.append(random_probe(pwm, cosim.slice, CHECK_SLICES[1], 3, start))
            runs = []
            for p in probes:
                r = run(self._question(p))
                if not r["started"] or r["failed"]:
                    raise NotBaked("the circuit", "the baked model stops on inputs it was not tried on")
                runs.append((p, r["rows"]))
            self.checked = Checked(self.baked, lines, set(bd.pwl), runs, self.file, self.waves)
        self.ready_s = time.monotonic() - t0
        self.ix = {n: i for i, n in enumerate(self.baked.inputs)}
        try:
            self.chip.start(self._spec(start))
        except Exception:
            self.close()
            raise
        self.sent = {k: v for k, v in cosim._want.items() if k not in bd.pwl or len(v) == 1}       # a bounce is still to come
        self.spent, self.slices = 0.0, 0
        self.seen: dict = {}

    def _question(self, p: Probe) -> dict:
        b, ix = self.baked, {n: i for i, n in enumerate(self.baked.inputs)}
        return {"model": b.model, "start": [p.start.get(n, 0.0) for n in b.inputs], "slice": p.slice_s, "n": p.slices,
                "changes": [[c[0], ix[c[1]], *c[2:]] for c in p.changes], "save": b.save, "most": MOST_WORK}

    def _spec(self, start: dict) -> dict:
        """What the chip's simulator needs: the model, and which of its unknowns and inputs each pin is."""
        c, plan = self.c, self.c.plan
        at = dict(zip(self.baked.watch, self.baked.save))
        buttons, digital = {b["pin"] for b in plan["buttons"]}, {d["pin"] for d in plan["digital"]}
        analog = {a["pin"]: a["channel"] for a in plan["analog"]}
        pins = [{"name": p, "port": plan["pins"][p]["port"], "line": plan["pins"][p]["line"], "at": at[f"v({b['node']})"],
                 **{k: self.ix[b[k]] for k in ("drv", "oe", "pu", "pd")}, "channel": analog.get(p), "analog": p in analog,
                 "digital": p in buttons or p in digital} for p, b in c.board.pins.items()]
        return {"model": self.baked.model, "slice": c.slice, "start": [start.get(n, 0.0) for n in self.baked.inputs], "pins": pins,
                "vdd": at[f"v({c.board.vdd})"], "vdda": at[f"v({c.board.vdda})"], "save": self.baked.save, "vref": plan["vref"],
                "timer_clock": c.timer_clock, "io": plan.get("io")}

    # -- running
    def push(self, want: dict, now: float):
        """The user's inputs that changed: levels at once, a switch's bounce at its times."""
        changes = []
        mine = {b[k] for b in self.c.board.pins.values() for k in ("drv", "oe", "pu", "pd")}
        for n, v in want.items():
            if n in mine or self.sent.get(n) == v:
                continue
            self.sent[n] = v
            if n in self.c.board.pwl:
                changes.append([self.ix[n], next((lvl for t, lvl in reversed(v) if t <= now), v[0][1])])    # this takes back what was to come
                for (t0, a), (t1, b) in zip(v, v[1:]):
                    if a != b and t1 > now:
                        changes.append([self.ix[n], max(t0 + 0.6 * (t1 - t0), now), b])     # where the switch's hysteresis lets go
            else:
                changes.append([self.ix[n], v[1]])
        if changes:
            self.chip.set(changes)

    def take(self) -> np.ndarray:
        """The slices since the last call: [slice][vector][last, min, max, mean]."""
        got = self.chip.rows()
        if got["failed"]:
            raise SpiceError("the baked circuit stopped: its equations could not be solved on. Start it again, or use engine='exact' (cosim.Cosim).")
        self.spent += got["spent"]
        self.slices += got["n"]
        return np.frombuffer(got["rows"], dtype="<f4").reshape(got["n"], len(self.watch), 4)

    def info(self) -> dict:
        b, k = self.baked, self.checked
        out = {"engine": "live", "why_exact": [], "compile_s": round(self.ready_s, 2), "from_file": self.from_file, "notes": b.notes,
               "blocks": b.blocks, "path": b.path, "range": self.can}
        out["error"] = self.error or (k.error if k else None) or ({"failed": k.failed} if k and k.failed else {"checking": True} if k else {"unchecked": True})
        if self.slices:
            out["circuit_share"] = round(self.spent / (self.slices * self.c.slice), 4)
        out["outside"] = self.outside()
        return out

    def outside(self) -> list:
        """The pins that now do what the comparison with ngspice did not cover."""
        out = []
        for pin, b in self.c.board.pins.items():
            q = self.c.bench.last.get("pins", {}).get(pin, {})
            if not self.c._driven(q):
                continue
            can = self.can.get(b["drv"])
            hz = q.get("hz") or (self.c._pwm_hz(q.get("timer")) if q.get("mode") == "af" and q.get("duty") is not None else None)
            if can is None:
                out.append(f"{pin} is an output now; it was none when the circuit was checked")
            elif hz and not any(0.5 <= hz / f <= 2 for f in can.get("pwm", [])):
                out.append(f"{pin} puts out {hz:g} Hz; checked: " + (", ".join(f"{f:g} Hz" for f in can["pwm"]) if can.get("pwm") else "no PWM on it"))
        for n, v in self.sent.items():
            r = self.can.get(n, {})
            if "levels" in r and n not in self.c.board.pwl and not r["levels"][0] - 1e-9 <= v[1] <= r["levels"][1] + 1e-9:
                out.append(f"{re.sub('^v', '', n)} at {v[1]:g}; checked from {r['levels'][0]:g} to {r['levels'][1]:g}")
        return out

    def close(self):
        if self.checked:
            self.checked.stop()
        self.chip.stop()


class Rows:
    """The slices of a live run, looking like Cosim.trace's list of {"t", "v": {vector: {last, min, max, mean}}}: `del rows[:n]` forgets the
    oldest too, for a run that goes on for long."""

    def __init__(self, watch: list, slice_s: float):
        self.watch, self.slice, self.parts = watch, slice_s, []
        self.n = 0                      # all there ever were, and how many of them were forgotten
        self.gone = 0

    def add(self, block: np.ndarray):
        if len(block):
            self.parts.append(block)
            self.n += len(block)

    def all(self) -> np.ndarray:
        if len(self.parts) > 1:
            self.parts = [np.concatenate(self.parts)]
        return self.parts[0] if self.parts else np.zeros((0, len(self.watch), 4), "<f4")

    def __len__(self):
        return self.n - self.gone

    def __getitem__(self, i):
        if isinstance(i, slice):
            return [self[k] for k in range(*i.indices(len(self)))]
        k = i + len(self) if i < 0 else i
        if not 0 <= k < len(self):
            raise IndexError(i)
        row = self.all()[k]
        return {"t": (self.gone + k + 1) * self.slice, "v": {w: dict(zip(("last", "min", "max", "mean"), map(float, r))) for w, r in zip(self.watch, row)}}

    def __delitem__(self, i: slice):
        first, end, step = i.indices(len(self))
        if first or step != 1:
            raise IndexError("only the oldest slices can be forgotten")
        self.parts = [self.all()[end:].copy()]
        self.gone += end


class LiveCosim(Cosim):
    """cosim.Cosim, the same calls, with its circuit baked at the first run(). A circuit that can't be runs in ngspice as Cosim does, and
    `why_exact` and the bench's notes say why. mips None: the chip's own clock, at most MIPS."""

    live: Live | None = None        # while the baked circuit runs
    engine = "live"                 # after the first run(): the one that really runs, "live" or "exact"
    why_exact: list = []
    _chip = None                    # the firmware's simulator, as the circuit uses it: one for all circuits of this run

    def __init__(self, schematic: str, elf: str, firmware: str | None = None, *, mips: float | None = None, **how):
        self._own_clock = mips is None
        super().__init__(schematic, elf, firmware, mips=mips or MIPS, **how)

    def _warm_up(self, limit):
        clock = _repl_clock(self.plan)
        if self._own_clock and clock and clock < MIPS * 1e6:
            self.bench.set_mips(max(clock / 1e6, 1))        # a core does no more than an instruction a clock
        return super()._warm_up(limit)

    def restart_circuit(self, *a, **how):
        self._stop_live()
        super().restart_circuit(*a, **how)
        self._began = False
        self._outside: list = []        # what the last run found beyond the live circuit's checked range

    def _stop_live(self):
        live, self.live = self.live, None
        if live:
            live.close()

    def close(self):
        self._stop_live()
        super().close()

    def _begin(self):
        """At the first slice, when what to watch is known: the baked circuit, or ngspice and why."""
        self._began, self.engine, self.why_exact = True, "exact", []
        self._chip = self._chip or chip_of(self.bench.backend)
        try:
            if self._chip is None:
                raise NotBaked("the circuit", "this chip's simulator can't run one beside the firmware")
            self.live = Live(self, self._chip)
            self.engine, self.trace = "live", Rows(self.live.watch, self.slice)
        except (NotBaked, BackendError) as e:
            self.why_exact = [str(e)[:300]]
            self.bench.add_note(f"Co-simulation: this circuit can't run live ({self.why_exact[0]}): it runs in ngspice, exact and slow.")

    def live_info(self) -> dict:
        """Which engine runs the circuit and, live, how far its values can be off: {engine, why_exact, error, compile_s, blocks, path, outside}."""
        return self.live.info() if self.live else {"engine": self.engine, "why_exact": list(self.why_exact), "error": None}

    def prepare(self):
        """Bake the circuit now, not at the first run()."""
        if not self._began:
            self._begin()

    def run(self, seconds: float):
        self.prepare()
        return self._run_live(seconds) if self.live else super().run(seconds)

    def _run_live(self, seconds: float):
        """The same slices with the baked circuit inside the firmware's simulator: one call however long. Serial lines get the time at its end."""
        n = max(1, round(float(seconds) / self.slice))
        self.live.push(self._want, self.t)
        now, was = self.live.outside(), self._outside
        for o in set(now) & set(was):           # twice in a row: a PWM that is being set up has odd frequencies for a moment
            self.bench.add_note(f"Co-simulation: outside what the live circuit was compared with ngspice for: {o}. engine 'exact' runs it as it is.")
        self._outside = now
        err = self.live.error or (self.live.checked and self.live.checked.error) or {}
        if err.get("volts", 0) > FAR * self.plan["vref"]:
            self.bench.add_note(f"Co-simulation: with random inputs the live circuit was {err['volts']:.2g} V away from ngspice at {err['where_volts']} (a circuit with "
                                "two states to rest in may start in the other one): don't rely on this one live; engine 'exact' runs it as it is.")
        self.bench.run(n * self.slice)
        rows = self.live.take()
        first = self.trace.n == 0
        self.trace.add(rows)
        self.t = self.trace.n * self.slice
        if first and len(rows):
            self._check_supply(self.trace[0]["v"])
        at = {w: k for k, w in enumerate(self.live.watch)}
        for an in self.plan["analog"]:
            b = self.board.pins.get(an["pin"])
            k = at.get(f"v({b['node']})") if b else None
            if k is not None and len(rows):
                self.bench.volts[an["pin"]] = round(float(rows[-1, k, 0]), 4)
                if rows[:, k, 2].max() - rows[:, k, 1].min() > RIPPLE_STEP * self.plan["vref"]:
                    if len(rows) > RIPPLE_SPAN:         # the last call's rows don't lead up to these
                        self._ripple[an["pin"]] = [float(rows[-RIPPLE_SPAN - 1, k, 0]), 0, []]
                    for r in rows[-RIPPLE_SPAN:]:
                        self._watch_ripple({f"v({b['node']})": dict(zip(("last", "min", "max", "mean"), map(float, r[k])))})
        for btn in self.plan["buttons"]:
            b = self.board.pins.get(btn["pin"])
            k = at.get(f"v({b['node']})") if b else None
            if k is not None and len(rows):
                self.bench.pressed[btn["id"]] = bool(rows[-1, k, 0] > self.plan["vref"] / 2) == (btn["pressed_level"] == "high")
        self._read_uart()
        self._read_usb()
        return self

    def rail(self, net: str, since: float = 0.0, until: float | None = None) -> dict:
        if not self.live:
            return super().rail(net, since, until)
        key = net if net.startswith(("v(", "i(")) else f"v({_node(net)})"
        a, z = (max(round(t / self.slice) - self.trace.gone, 0) for t in (since, self.t if until is None else until))
        got = self.trace.all()[a:z, self.live.watch.index(key)] if key in self.live.watch else ()
        if not len(got):
            raise KeyError(f"nothing recorded for {net} ({key}) in that span")
        return {"min": float(got[:, 1].min()), "max": float(got[:, 2].max()), "mean": float(got[:, 3].mean()), "last": float(got[-1, 0])}
