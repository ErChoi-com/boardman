"""The cosimulate tool: a board's circuit in ngspice and its firmware in its simulator, kept open between calls (cosim.Cosim)."""
from __future__ import annotations

import atexit
import itertools
import time

from ..answer import first, last
from ..app import mcp

MOST_OPEN = 2
MAX_RUN_S = 2.0         # simulated seconds of one call
LIVE_S = 0.05           # of circuit time between two looks at the clock, with the live circuit
WALL_S = 45.0           # and the wall time after which it stops, saying how far it got

_OPEN: dict = {}
_IDS = itertools.count(1)


def _get(id: str):
    if id not in _OPEN:
        raise KeyError(f"no open co-simulation {id!r}; open: {', '.join(_OPEN) or 'none'} (give path and elf to start one)")
    return _OPEN[id]


def _watch(c, nets: list[str] | None):
    """Have ngspice record more nets; it takes them only before its first step."""
    from .cosim import _node
    from ..sch.netlist import parts_and_nets
    known = {n.lstrip("/"): n for n in parts_and_nets(c.schematic)[1]}
    for n in nets or []:
        if n.lstrip("/") not in known:
            raise KeyError(f"no net {n!r}; there are {', '.join(sorted(known))}")
        c.board.save.add(f"v({_node(known[n.lstrip('/')])})")
    c.asked = [n.lstrip("/") for n in nets or []]
    if c.board.vdd:                 # the chip's own supply is always of interest
        c.board.save.add(f"v({c.board.vdd})")
        if (vdd := str(c.board.vdd_net).lstrip("/")) not in c.asked:
            c.asked.append(vdd)


def _figure(r: dict, scale: float = 1.0) -> dict:
    return {k: round(r[k] * scale, 4) for k in ("min", "mean", "max", "last")}


def _set(c, values: dict, bounce_ms: float):
    for name, v in values.items():
        key = str(name).lstrip("/")
        if key == "supply":
            c.supply(float(v))
        elif key == "rumble":
            c.rumble(int(v))
        elif key in c.board.sticks:
            c.stick(key, float(v))
        elif key in c.board.switches:
            if not isinstance(v, (bool, int)):
                raise ValueError(f"{key} is a switch: true (closed) or false")
            c.press(key, bool(v), bounce_ms / 1e3)
        else:
            raise KeyError(f"nothing called {name!r} to set; there are the sticks {', '.join(sorted(c.board.sticks)) or '(none)'} (0 to 1), "
                           f"the switches {', '.join(sorted(c.board.switches)) or '(none)'} (true, false), supply (volts), rumble (0 to 255)")


def _drive(c, values: dict | None, bounce_ms: float, usb: str | None, say: str | None, cable: bool | None = None):
    _set(c, values or {}, bounce_ms)
    if cable is not None:
        c.bench.cable(cable)
    if usb is not None:
        c.bench.usb_report(usb)
    if say is not None:
        c.bench.peer_say(say)


@atexit.register
def _close_all():
    for key in list(_OPEN):
        try:
            _OPEN.pop(key).close()
        except Exception:       # noqa: BLE001  (the next one has to be closed all the same)
            pass


@mcp.tool()
def cosimulate(id: str | None = None, path: str | None = None, elf: str | None = None, firmware: str | None = None, run_s: float | None = None,
               set: dict | None = None, bounce_ms: float = 0.0, usb: str | None = None, watch: list[str] | None = None,
               circuit: dict | None = None, slice_s: float | None = None, engine: str = "exact", peer: str | dict | None = None, say: str | None = None,
               cable: bool | None = None, close: bool = False) -> dict:
    """The board's real circuit and its firmware simulated together: ngspice's voltages reach the chip's pins and ADC, and
    what the firmware drives (levels, pulls, PWM) switches the circuit. For what bench_open's ideal inputs can't show:
    filters, debounce, a motor pulling a rail down, a wrong pull-up. Start with path (the board's folder or .kicad_sch),
    elf and firmware (its pin file): returns an id for the next calls, and what can be set and watched.
    set, before the run: {'STICK_X': 0.3 (of its track), 'SW5': true, 'supply': 4.6, 'rumble': 128}; bounce_ms: how long those
    switches bounce; usb: an output report from the host in hex. peer, at the start: a second device on the same air, as run_firmware's
    ("ble_hid_host": a computer for a Bluetooth gamepad; the firmware first runs alone until they are linked, and `reports` are those it got);
    say: a line for it ("out 2 50ff"); cable: false pulls the USB cable out, true plugs it in (as bench's). run_s: circuit time to run (at most 2; a second takes
    about half a minute to compute, and many minutes while a PWM drives a motor).
    engine='live', at the start: about real time instead. The circuit is made into a small model and compared with ngspice; `circuit` in the
    answer says how far its values can be off, or why it runs in ngspice ('exact') after all. Returns min, mean and max over this run of
    the supply rails, the nets in watch and the load
    currents, the firmware's new reports and serial lines, and what can't be trusted.
    circuit={'seed': 7, 'override': {'R3': '100k'}} starts the circuit afresh with other values while the firmware runs on: a
    seed draws every part within its tolerance. watch: more nets to record, given at the start or with circuit. slice_s: how
    often the two sides meet (default half the firmware's tick). Its id works in renode(...) too."""
    from . import cosim as C
    if close:
        _get(id).close()
        _OPEN.pop(id)
        return {"closed": id}
    if run_s is not None and not 0 < run_s <= MAX_RUN_S:
        raise ValueError(f"run_s must be above 0 and at most {MAX_RUN_S:g}: go on with another call")
    if engine not in ("exact", "live"):
        raise ValueError(f"engine is 'exact' or 'live', not {engine!r}")
    out: dict = {}
    if id is None:
        if not path or not elf:
            raise ValueError("give path and elf to start one, or the id of an open one" + (f": {', '.join(_OPEN)}" if _OPEN else ""))
        if len(_OPEN) >= MOST_OPEN:
            raise RuntimeError(f"{MOST_OPEN} co-simulations are open already ({', '.join(_OPEN)}): close one first")
        from .bench import find_files
        sch, _, fw = find_files(path, elf, firmware, None)
        extra = _circuit(circuit)
        kind = C.Cosim
        if engine == "live":
            from .cosim_live import LiveCosim as kind
        c = kind(sch, elf, fw, slice_s=slice_s, peer=peer, **extra)
        try:
            _known_parts(c, circuit)
            _watch(c, watch)
            _drive(c, set, bounce_ms, usb, say, cable)
        except BaseException:
            c.close()
            raise
        id = f"c{next(_IDS)}"
        _OPEN[id] = c
        out = {"id": id, "slice_ms": round(c.slice * 1e3, 4), "firmware_tick_ms": round(c.tick * 1e3, 4) if c.tick else None,
               "sticks": sorted(c.board.sticks), "switches": sorted(c.board.switches), "currents": sorted(c.board.currents),
               "not_in_the_circuit": first([f"{r}: {why}" for r, why in c.board.skipped], 20), "typical_figures_used_for": sorted(c.board.standins)}
        c.told = _said(c)
    else:
        c = _get(id)
        if path or elf or firmware or peer:
            raise ValueError("an open co-simulation keeps its board and firmware: close it and start another")
        if engine == "live" and not hasattr(c, "live"):
            raise ValueError("engine is chosen at the start: close this one and start another")
        if slice_s is not None and circuit is None:
            raise ValueError("slice_s changes only with a fresh circuit: circuit={}")
        if circuit is not None:
            if slice_s:
                c.slice = float(slice_s)
            _known_parts(c, circuit)
            c.restart_circuit(**_circuit(circuit))
            _watch(c, watch if watch is not None else c.asked)
        elif watch and (new := [n for n in watch if n.lstrip("/") not in c.asked and n.lstrip("/") not in c.board.rails]):
            raise ValueError(f"{', '.join(new)} wasn't recorded: watch takes more nets only at the start or with circuit={{}}")
        _drive(c, set, bounce_ms, usb, say, cable)
    if gone := [f"{ref}: {why}" for ref, why in c.board.skipped if ref in ((circuit or {}).get("override") or {})]:
        out["left_out"] = gone          # an override that no model takes
    if run_s is None:
        return {**out, "t": round(c.t, 6)}
    t0, reports, lines, start = c.t, len(c.reports), len(c.lines_seen), time.monotonic()
    while c.t < t0 + run_s - c.slice / 2 and time.monotonic() - start < WALL_S:
        c.run(min(LIVE_S, t0 + run_s - c.t) if getattr(c, "live", None) else c.slice)
    if c.t < t0 + run_s - c.slice / 2:
        out["stopped_early"] = f"{WALL_S:g} s of computing gave {c.t - t0:.4g} s of {run_s:g}: call again to go on"
    volts = {}
    for net in dict.fromkeys([*c.board.rails, *c.asked]):
        try:
            volts[net] = _figure(c.rail(net, since=t0))
        except KeyError:
            continue
    out |= {"t": round(c.t, 6), "volts": volts}
    if hasattr(c, "live"):
        out["circuit"] = {k: v for k, v in c.live_info().items() if k in ("engine", "why_exact", "error", "compile_s", "outside") and v}
    if c.board.currents:
        out["milliamps"] = {k: _figure(c.current(k, since=t0), 1e3) for k in c.board.currents}
    changed = [(t, r) for i, (t, r) in enumerate(c.reports[reports:]) if i == 0 or r != c.reports[reports + i - 1][1]]
    if changed:
        out["reports"] = last([{"t": round(t, 6), "bytes": bytes(r).hex(" ")} for t, r in changed], 20)
        out["reports_seen"] = len(c.reports) - reports
    if new := c.lines_seen[lines:]:
        out["serial"] = last([{"t": round(t, 6), "line": ln} for t, ln in new], 20)
        out["serial_lines"] = len(new)
    now = _said(c)
    if fresh := [s for s in now if s not in c.told]:
        out["noticed"] = fresh
        c.told = now
    return out


def _said(c) -> list[str]:
    return list(dict.fromkeys([*c.bench.errors, *c.bench.state().get("noticed", [])]))


def _known_parts(c, circuit: dict | None):
    """A part that isn't there, or a value nobody can read, would leave the circuit another one without a word."""
    from ..checks.simulate import read_value
    for ref, value in ((circuit or {}).get("override") or {}).items():
        if ref not in c.board.parts:
            raise KeyError(f"circuit: no part {ref!r} on this board")
        if ref.rstrip("0123456789") in ("R", "C", "L") and read_value(value, ref[0]) <= 0:
            raise ValueError(f"circuit: {ref} of {value!r} would be left out: give a small value for a short, a large one for an open")


def _circuit(circuit: dict | None) -> dict:
    extra = {k: v for k, v in (circuit or {}).items() if k in ("seed", "override")}
    if circuit and set(circuit) - {"seed", "override"}:
        raise ValueError("circuit is {'seed': a number, 'override': {'R3': '100k'}}")
    return extra
