"""ngspice stepped a slice at a time, for co-simulation with Renode (cosim.py).

simulate.py runs one whole analysis per process. Co-simulation needs the transient to stop at the end
of each slice, hand its node voltages to the firmware side, take back what the firmware drives (a PWM
pin, a GPIO level) and carry on from where it stopped. libngspice can do that in one process:

- each input from the other side is a PULSE (a level, a ramp, a PWM) or PWL (a switch's bounce)
  source in the netlist, reshaped between slices with `alter @v[pulse] = [...]`, so no Python runs at
  ngspice's time points and a PWM's edges are simulated, not averaged. ngspice only puts time steps on
  a PULSE or PWL source's corners as it reaches them, one corner ahead, so with `grid` a source no one
  changes puts breakpoints at every slice's end and `gap` after it, a flat source keeps its corners on
  those, and a changed source starts its edges `gap` after the slice's end;
- EXTERNAL voltage sources (`V1 n 0 dc 0 external`, answered through GetVSRCData) are still supported
  for a value that must follow the orchestrator at every time point; note that ngspice adds the dc
  value to the callback's (keep it 0), and that one Python call per source per time point is slow;
- the transient stops at a slice's end with `stop when v(grid_time) > t` and goes on with `resume`, the
  breakpoint mechanism of ngspice's own interactive front end (an old stop is deleted first, or it
  would stop again at every time point). v(grid_time) is a source that ramps 1 V/s. ngspice 47 (KiCad for
  Windows) turns `stop when time > t` into a time step at t, just before the slice's end, and then leaves
  out the slice's end as too close to it;
- only the vectors asked for are kept, but at every time point: memory grows with the run, 8 bytes a vector
  and point. A run stops with an error before that takes more than half of the memory that was free at its start;
- after each slice the worker reads the saved vectors from where the last slice ended and sends back,
  per vector, its last value, minimum, maximum and time-weighted mean over the slice, so a rail dip
  between two slice boundaries is still seen.

As in simulate.py, ngspice runs in its own process (it can't be reinitialised, keeps global state and
may call exit()): this file is also the worker script, spoken to as JSON lines on stdin / stdout.
"""
from __future__ import annotations

import ctypes.util
import json
import math
import os
import re
import subprocess
import sys
import threading
from pathlib import Path

START_S = 30.0                  # wall seconds for the worker to load ngspice and the circuit
STEP_WALL_S = 120.0             # wall seconds one slice may take
MOST_STEPS = 1e6              # the longest run, in steps of tmax: ngspice reserves 8 bytes for each and vector before it starts
LIB_ENV = "NGSPICE_LIB"         # libngspice's full path, when it isn't where KiCad or the system keeps it


def pulse_shape(want: tuple) -> tuple:
    """The PULSE shape for what a source should do: ("pwm", hz, duty), or ("level", v): flat, a step at the slice's start."""
    if want[0] == "pwm":
        return (0.0, 1.0, want[1], want[2], 20e-9)
    return (want[1], want[1], 1e3, 1.0, 1e-9)


# ============================================================================= worker (subprocess)
def _worker() -> int:
    import ctypes as C

    out = sys.stdout
    sys.stdout = sys.stderr     # anything ngspice or Python prints goes to stderr, not into the protocol
    log: list[str] = []
    state = {"exit": None, "values": {}, "pwm": {}, "steps": {}}

    def send(obj):
        out.write(json.dumps(obj) + "\n")
        out.flush()

    def fail(msg):
        send({"error": msg, "log": log})

    try:
        first = json.loads(sys.stdin.readline())
    except (ValueError, TypeError):
        fail("no load command")
        return 2
    try:
        ng = C.CDLL(first["lib"])
    except OSError as e:
        fail(f"cannot load ngspice: {e}")
        return 2

    SendChar = C.CFUNCTYPE(C.c_int, C.c_char_p, C.c_int, C.c_void_p)
    SendStat = C.CFUNCTYPE(C.c_int, C.c_char_p, C.c_int, C.c_void_p)
    ControlledExit = C.CFUNCTYPE(C.c_int, C.c_int, C.c_bool, C.c_bool, C.c_int, C.c_void_p)
    SendData = C.CFUNCTYPE(C.c_int, C.c_void_p, C.c_int, C.c_int, C.c_void_p)
    SendInitData = C.CFUNCTYPE(C.c_int, C.c_void_p, C.c_int, C.c_void_p)
    BGThreadRunning = C.CFUNCTYPE(C.c_int, C.c_bool, C.c_int, C.c_void_p)
    GetVSRCData = C.CFUNCTYPE(C.c_int, C.POINTER(C.c_double), C.c_double, C.c_char_p, C.c_int, C.c_void_p)
    GetISRCData = C.CFUNCTYPE(C.c_int, C.POINTER(C.c_double), C.c_double, C.c_char_p, C.c_int, C.c_void_p)

    def on_char(s, _i, _u):
        log.append((s or b"").decode("utf-8", "replace"))
        del log[:-400]
        return 0

    def on_exit(status, _unload, _quit, _i, _u):
        state["exit"] = status
        return 0

    values, pwm, steps = state["values"], state["pwm"], state["steps"]

    def on_vsrc(ret, t, name, _i, _u):
        n = (name or b"").decode().lower()
        p = pwm.get(n)
        if p is not None:
            f, duty, hi, lo, t0 = p
            if duty <= 0:
                ret[0] = lo
            elif duty >= 1:
                ret[0] = hi
            else:
                ph = ((t - t0) * f) % 1.0
                ret[0] = hi if ph < duty else lo
        elif n in steps:                    # a schedule of levels: the last one whose time has come
            v = steps[n][0][1]
            for ts, vs in steps[n]:
                if ts > t:
                    break
                v = vs
            ret[0] = v
        else:
            ret[0] = values.get(n, 0.0)
        return 0

    def on_isrc(ret, _t, _name, _i, _u):
        ret[0] = 0.0
        return 0

    cbs = (SendChar(on_char), SendStat(lambda *_: 0), ControlledExit(on_exit), SendData(lambda *_: 0),
           SendInitData(lambda *_: 0), BGThreadRunning(lambda *_: 0), GetVSRCData(on_vsrc),
           GetISRCData(on_isrc))
    _worker.callbacks = cbs     # ngspice calls these from its own code: keep them alive

    class VecInfo(C.Structure):
        _fields_ = [("vname", C.c_char_p), ("vtype", C.c_int), ("vflags", C.c_short),
                    ("vrealdata", C.POINTER(C.c_double)), ("vcompdata", C.POINTER(C.c_double)),
                    ("vlength", C.c_int)]

    ng.ngSpice_Init.argtypes = [SendChar, SendStat, ControlledExit, SendData, SendInitData, BGThreadRunning,
                                C.c_void_p]
    ng.ngSpice_Init_Sync.argtypes = [GetVSRCData, GetISRCData, C.c_void_p, C.POINTER(C.c_int), C.c_void_p]
    ng.ngSpice_Command.argtypes = [C.c_char_p]
    ng.ngSpice_Circ.argtypes = [C.POINTER(C.c_char_p)]
    ng.ngGet_Vec_Info.argtypes = [C.c_char_p]
    ng.ngGet_Vec_Info.restype = C.POINTER(VecInfo)
    ng.ngSpice_CurPlot.restype = C.c_char_p
    ng.ngSpice_AllVecs.argtypes = [C.c_char_p]
    ng.ngSpice_AllVecs.restype = C.POINTER(C.c_char_p)
    ng.ngSpice_Init(*cbs[:6], None)
    ident = C.c_int(0)
    # no GetSyncData: with one, ngspice hands each rejected time step to it to shorten, and a callback
    # that leaves the step as it is makes ngspice retry it forever (seen on a motor with a diode)
    ng.ngSpice_Init_Sync(cbs[6], cbs[7], None, C.byref(ident), None)

    def cmd(c: str) -> int:
        return ng.ngSpice_Command(c.encode())

    for c in ("set noaskquit", "set nomoremode", "set ngbehavior=ps",
              # ngspice 47 exits on Windows if tstop / tstep points of every node, kept or not, wouldn't fit in memory
              "set no_mem_check"):
        cmd(c)
    for cm in first.get("codemodels", []):
        cmd(f"codemodel {cm}")
    lines = [ln.encode("utf-8", "replace") for ln in first["netlist"]]
    arr = (C.c_char_p * (len(lines) + 1))(*lines, None)
    if ng.ngSpice_Circ(arr) != 0 or state["exit"] is not None:
        fail("ngspice rejected the netlist")
        return 3
    save = [s.lower() for s in first["save"]]
    tstep, tstop, tmax = first["tstep"], first["tstop"], first["tmax"]
    send({"ok": True})

    started, last_i, t_now = False, 0, 0.0

    def vec(name):
        p = ng.ngGet_Vec_Info(name.encode())
        return p.contents if p else None

    for raw in sys.stdin:
        try:
            req = json.loads(raw)
        except ValueError:
            fail("bad request")
            continue
        op = req.get("op")
        if op == "quit":
            break
        if op != "step":
            fail(f"unknown op {op!r}")
            continue
        for k, v in (req.get("set") or {}).items():
            k = k.lower()
            pwm.pop(k, None), values.pop(k, None), steps.pop(k, None)
            if isinstance(v, dict) and "steps" in v:
                steps[k] = sorted((float(a), float(b)) for a, b in v["steps"]) or [(0.0, 0.0)]
            elif isinstance(v, dict):
                pwm[k] = (float(v["f"]), float(v["duty"]), float(v["hi"]), float(v.get("lo", 0.0)), t_now)
            else:
                values[k] = float(v)
        for c in req.get("alter") or []:    # a PULSE source's new shape, built by Stepper.step from numbers
            if not re.fullmatch(r"alter @[a-z0-9_]+\[(?:pulse|pwl)\] = \[[-+0-9.e ]+\]", c):
                fail(f"refused command {c!r}")
                return 3
            cmd(c)
        until = float(req["until"])
        if started:                     # the old stop; before the first run this would delete the .save lines too
            cmd("delete all")
        cmd(f"stop when v(grid_time) > {float(req.get('stop', until))!r}")
        if not started:
            cmd(f"tran {tstep!r} {tstop!r} 0 {tmax!r}")
            started = True
        else:
            cmd("resume")
        if state["exit"] is not None:
            fail("ngspice stopped")
            return 4
        tv = vec("time")
        if tv is None or tv.vlength <= last_i:
            fail("the transient did not advance (convergence?)")
            return 5
        n = tv.vlength                      # ngGet_Vec_Info answers in one static struct: copy before the next call
        ts = [tv.vrealdata[i] for i in range(max(last_i - 1, 0), n)]
        t_end = ts[-1]
        if t_end < float(req.get("stop", until)) * (1 - 1e-9):     # aborted: the points so far are no slice
            fail(f"the transient stopped at {t_end:g} s, before {until:g} s (convergence?)")
            return 5
        res = {}
        for s in save:
            v = vec(s)
            if v is None or not v.vrealdata or v.vlength < n:
                res[s] = None
                continue
            ys = [v.vrealdata[i] for i in range(max(last_i - 1, 0), n)]
            if any(not math.isfinite(y) for y in ys):
                res[s] = None
                continue
            body = ys[1:] if last_i > 0 else ys
            area = sum((ts[i + 1] - ts[i]) * (ys[i + 1] + ys[i]) / 2 for i in range(len(ts) - 1))
            span = ts[-1] - ts[0]
            res[s] = [ys[-1], min(body), max(body), area / span if span > 0 else ys[-1]]
        last_i = n
        t_now = t_end
        kept = ng.ngSpice_AllVecs(ng.ngSpice_CurPlot())
        send({"t": t_now, "points": n, "kept": next(i for i in range(1 << 20) if not kept[i]), "vec": res})
    sys.stdout = out
    os._exit(0)                 # skip ngspice's teardown: not needed, and it can hang


# ============================================================================= orchestrator side
def ngspice_lib() -> str:
    """libngspice / ngspice.dll: NGSPICE_LIB, else beside KiCad's binaries (KICAD_BIN, or where KiCad
    installs them), else the system's."""
    from ..app import KICAD_BIN
    v = os.environ.get(LIB_ENV)
    if v:
        if Path(v).is_file():
            return v
        raise FileNotFoundError(f"{LIB_ENV}={v}: no such file")
    names = ("ngspice.dll",) if os.name == "nt" else ("libngspice.so", "libngspice.so.0", "libngspice.dylib")
    for n in names:
        if (KICAD_BIN / n).is_file():
            return str(KICAD_BIN / n)
    found = ctypes.util.find_library("ngspice")
    if found:
        return found
    for d in ("/usr/lib/x86_64-linux-gnu", "/usr/lib/aarch64-linux-gnu", "/usr/lib", "/usr/local/lib",
              "/opt/homebrew/lib"):
        for n in names:
            if (Path(d) / n).is_file():
                return str(Path(d) / n)
    raise FileNotFoundError(f"libngspice not found: install ngspice's shared library or set {LIB_ENV}")


def codemodels(lib: str) -> list[str]:
    """The XSPICE code models beside the library (KiCad's lib/ngspice, the system's ngspice folder)."""
    p = Path(lib).resolve().parent
    for d in (p / "ngspice", p.parent / "lib" / "ngspice", p / ".." / "lib" / "ngspice"):
        if d.is_dir():
            return [str(f).replace("\\", "/") for f in sorted(d.glob("*.cm"))]
    return []


class SpiceError(RuntimeError):
    pass


def free_memory() -> int:
    """Bytes a new process can have now without swapping; 4 GB where the system doesn't say."""
    try:
        if os.name == "nt":
            import ctypes

            class Status(ctypes.Structure):
                _fields_ = [("size", ctypes.c_uint32), ("load", ctypes.c_uint32)] + [
                    (n, ctypes.c_uint64) for n in ("total", "free", "page_total", "page_free", "virt", "virt_free", "ext")]
            s = Status(size=ctypes.sizeof(Status))
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s)):
                return int(s.free)
        else:
            return int(re.search(r"MemAvailable:\s+(\d+) kB", Path("/proc/meminfo").read_text())[1]) * 1024
    except (OSError, TypeError, AttributeError):
        pass
    return 4 << 30


class Stepper:
    """One circuit in a running ngspice, advanced a slice at a time.

    netlist: SPICE lines (no analysis, no .end needed). Sources the other side drives are EXTERNAL
    voltage sources in it. save: vectors to report each slice (v(node), i(vsource)). tstop: the
    longest run, MOST_STEPS * tmax at most. tmax: the largest time step (set it from the fastest edge: a PWM's period / 200).
    waves: the PULSE sources that may become a PWM (default: all); each costs a source more."""

    def __init__(self, netlist: list[str], save: list[str], tstop: float, tmax: float, tstep: float | None = None,
                 lib: str | None = None, grid: float | None = None, waves=None):
        self.tstop = tstop = min(float(tstop), MOST_STEPS * tmax)
        lib = lib or ngspice_lib()
        body = [ln for ln in netlist if ln.strip().lower() != ".end"]
        self.grid = float(grid) if grid else None
        self.tstep_max = tmax
        # ngspice skips a breakpoint closer than tmax * 5e-5 to the one before (after the first resume)
        self.gap = max(1e-9, tmax * 2e-4)
        body += [f"Vgrid_time grid_time 0 pwl(0 0 {tstop!r} {tstop!r})", "Rgrid_time grid_time 0 1meg"]
        if self.grid:
            # a source nobody changes, whose edges put ngspice breakpoints at every slice's end and `gap`
            # after it: a slice stops exactly on the grid, and a changed source whose first edge is at
            # that second breakpoint gets ngspice's chain of breakpoints over all its later edges
            body += [f"Vgrid_mark grid_mark 0 pulse({' '.join(map(repr, self.flat(0.0)))})", "Rgrid_mark grid_mark 0 1meg"]
            # and one for each PULSE source's own edges, see step()
            self.marked = {m[1].lower() for ln in body if (m := re.match(r"(v\w+)\s+\S+\s+\S+\s+pulse\(", ln, re.I))} - {"vgrid_mark"}
            if waves is not None:
                self.marked &= {w.lower() for w in waves}
            for n in sorted(self.marked):
                body += [f"Vedge_{n} edge_{n} 0 pulse({' '.join(map(repr, self.flat(0.0)))})", f"Redge_{n} edge_{n} 0 1meg"]
        if not body or not body[0].startswith("*"):
            body.insert(0, "* boardman co-simulation")
        body += [f".save v(grid_time) {' '.join(save)}", ".end"]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.save = [s.lower() for s in save]
        self.p = subprocess.Popen([sys.executable, "-I", str(Path(__file__).resolve()), "--worker"],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                  creationflags=flags)
        self._err: list[str] = []
        threading.Thread(target=self._drain, daemon=True).start()
        self.t = 0.0
        self.points = 0             # time points so far, and the vectors ngspice keeps of each
        self.kept = 0
        self.memory = free_memory() // 2        # bytes the kept values may take
        self._slice_points = 0      # the most one slice has taken
        self._send({"lib": lib, "codemodels": codemodels(lib), "netlist": body, "save": save,
                    "tstep": tstep or tmax, "tstop": tstop, "tmax": tmax})
        self._recv(START_S)

    @property
    def edge_start(self) -> float:
        """Where a changed source's first edge goes: the grid's breakpoint `gap` after now, if there is a grid."""
        return self.t + self.gap if self.grid else self.t

    def flat(self, level: float) -> list:
        """A level as a PULSE shape with corners at each slice's end and `gap` after it. The slice's end is the end
        of the rise, not the period's start: a time step that lands a rounding error early there would miss `gap`."""
        g = self.grid
        return [level, level, g / 2, g / 2, g / 8, self.gap, g]

    def _drain(self):
        for ln in self.p.stderr:
            self._err.append(ln.rstrip())
            del self._err[:-200]

    def _send(self, obj):
        try:
            self.p.stdin.write(json.dumps(obj) + "\n")
            self.p.stdin.flush()
        except (OSError, ValueError) as e:
            raise SpiceError(f"ngspice worker gone: {e}; {' | '.join(self._err[-8:])}") from None

    def _recv(self, limit: float) -> dict:
        box: dict = {}

        def read():
            box["line"] = self.p.stdout.readline()
        th = threading.Thread(target=read, daemon=True)
        th.start()
        th.join(limit)
        if th.is_alive():
            self.close()
            raise SpiceError(f"ngspice did not answer within {limit:g} s")
        line = box.get("line") or ""
        if not line:
            raise SpiceError("ngspice worker stopped: " + " | ".join(self._err[-8:]))
        r = json.loads(line)
        if "error" in r:
            log = [ln for ln in r.get("log", []) if ln.strip()]
            stall = [ln for ln in log if "imestep too small" in ln and "trouble with" in ln]     # it names the node
            raise SpiceError(f"{r['error']}: " + " | ".join(stall[:1] + log))
        return r

    def step(self, until: float, drive: dict | None = None, pulses: dict | None = None,
             pwl: dict | None = None) -> dict:
        """Run to `until` seconds with the external sources set by drive: {source: volts},
        {source: {f, duty, hi, lo}} for a PWM computed at each time point, or {source: {steps:
        [[t, volts], ...]}} for levels that change at set times inside the slice (a switch's bounce).
        pulses: {pulse source: (low, high, freq, duty, edge)} reshapes a PULSE source in the netlist
        (a PWM output, or a steady level with duty 0), or (v1, v2, td, tr, tf, pw, per) gives the shape as
        it is. With a grid, a PULSE source in the netlist should start flat with its corners on the grid
        (flat()) or be set on the first step, before ngspice starts: ngspice places its time steps on the edges, so a
        large tmax stays exact, and no Python runs at each time point. pwl: {pwl source: [[t, v], ...]}
        reshapes a PWL source (a switch's bounce), times absolute. Returns
        {vector: {last, min, max, mean}} over the slice."""
        if until > self.tstop * (1 + 1e-9):
            raise SpiceError(f"stopped at {self.t:g} s: a run ends at {self.tstop:g} s at the latest with steps of {self.tstep_max:g} s. "
                             "What was simulated until then is unaffected; make the run shorter, or its slices longer.")
        need = (self.points + self._slice_points) * self.kept * 8
        if need > self.memory:
            raise SpiceError(f"stopped at {self.t:g} s, before the memory runs out: ngspice keeps every time point, and another "
                             f"slice takes it to {need / 1e6:.0f} MB, over half of the memory that was free at the start "
                             f"({self.memory / 1e6:.0f} MB). What was simulated until then is unaffected; make the run shorter.")
        alter = []
        for name, spec in (pulses or {}).items():
            if not re.fullmatch(r"[a-z0-9_]+", name.lower()):
                raise ValueError(f"bad source name {name!r}")
            if len(spec) == 7:              # a raw PULSE shape: v1 v2 td tr tf pw per
                shape = [float(x) for x in spec]
                if not all(math.isfinite(x) for x in shape) or min(shape[3:]) <= 0:
                    raise ValueError(f"{name}: bad pulse shape {shape}")
                alter.append(f"alter @{name.lower()}[pulse] = [ {' '.join(repr(x) for x in shape)} ]")
                continue
            lo, hi, freq, duty, edge = spec
            nums = [float(x) for x in (lo, hi, freq, duty, edge)]
            if not all(math.isfinite(x) for x in nums) or freq <= 0:
                raise ValueError(f"{name}: bad pulse {nums}")
            period = 1.0 / freq
            # ngspice drops one of two corners closer than tmax * 5e-5, so an edge is at least `gap` long; the mean stays
            edge = min(max(edge, self.gap), period / 20)
            if duty <= 0 or duty >= 1:      # a steady level: no edges for ngspice to place steps at
                level = hi if duty >= 1 else lo
                # flat, with its corners on the grid's own breakpoints when there is a grid: ngspice asks a
                # PULSE source for its next corner only once the last one it was told has passed, so a far
                # corner (500 s) would hide whatever the source is changed to next
                shape = self.flat(level) if self.grid else [level, level, 0.0, edge, edge, 500.0, 1000.0]
            else:
                # the first edge at the time ngspice stopped: ngspice chains a PULSE source's breakpoints
                # from one edge to the next, and only starts the chain when a breakpoint lands on an edge;
                # a shape changed mid-run with its edges elsewhere gets no breakpoints at all, and ngspice
                # then steps straight over the edges until the step collapses
                shape = [lo, hi, self.edge_start, edge, edge, max(duty * period - edge, edge / 2), period]
            alter.append(f"alter @{name.lower()}[pulse] = [ {' '.join(repr(x) for x in shape)} ]")
            if self.grid and name.lower() in self.marked:
                # ngspice asks a PULSE source for its next corner only once the last one has passed: a time step that
                # lands on an edge's start a rounding error early loses the edge's end, and the edge is drawn out over
                # the next step. So a flat source has corners at both edges' ends, its others halfway between the
                # edges: it asks for each end long before the edge starts
                if duty <= 0 or duty >= 1:
                    mark = self.flat(0.0)
                else:
                    high = shape[5]
                    low = period - high - 2 * edge
                    mark = [0.0, 0.0, self.edge_start - low / 2, low / 2 + edge, high / 2 + edge, high / 2, period]
                alter.append(f"alter @vedge_{name.lower()}[pulse] = [ {' '.join(repr(x) for x in mark)} ]")
        for name, points in (pwl or {}).items():
            if not re.fullmatch(r"[a-z0-9_]+", name.lower()):
                raise ValueError(f"bad source name {name!r}")
            pts, last = [], -1.0
            for t, v in points:
                t, v = float(t), float(v)
                if not (math.isfinite(t) and math.isfinite(v)):
                    raise ValueError(f"{name}: bad point {(t, v)}")
                t = max(t, last + 1e-9, self.edge_start)     # PWL times must rise, from the chain's start
                pts += [t, v]
                last = t
            pts += [last + 1000.0, pts[-1]]
            alter.append(f"alter @{name.lower()}[pwl] = [ {' '.join(repr(x) for x in pts)} ]")
        req = {"op": "step", "until": until, "set": drive or {}, "alter": alter}
        if self.grid:
            k = round(until / self.grid)
            if abs(k * self.grid - until) > self.grid * 1e-6:
                raise ValueError(f"until={until} is not on the {self.grid} s grid")
            req["stop"] = k * self.grid - 1e-10     # stop on the grid's breakpoint, not the point after it
        self._send(req)
        r = self._recv(STEP_WALL_S)
        self._slice_points = max(self._slice_points, int(r["points"]) - self.points)
        self.t, self.points, self.kept = float(r["t"]), int(r["points"]), int(r["kept"])
        return {k: (None if v is None else dict(zip(("last", "min", "max", "mean"), v))) for k, v in r["vec"].items()}

    def close(self):
        if self.p.poll() is None:
            try:
                self._send({"op": "quit"})
                self.p.wait(5)
            except (SpiceError, subprocess.TimeoutExpired):
                self.p.kill()
                self.p.wait(5)
        for f in (self.p.stdin, self.p.stdout, self.p.stderr):
            try:
                f.close()
            except OSError:
                pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def pwm_tmax(freq_hz: float, resolution: int = 200) -> float:
    """The time step that places a PWM edge within 1/resolution of its period."""
    return 1.0 / (freq_hz * resolution)


def wiper(x: float) -> float:
    """A stick's position (-1..1, centre 0) as the pot's wiper fraction (0..1)."""
    return min(max((x + 1.0) / 2.0, 0.0), 1.0)


def finite(v) -> bool:
    return v is not None and isinstance(v, (int, float)) and math.isfinite(v)


if __name__ == "__main__" and "--worker" in sys.argv:
    sys.exit(_worker())
