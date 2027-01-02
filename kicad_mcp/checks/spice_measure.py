"""Figures from a simulation's curves: rise time, bandwidth, distortion and so on, each asked for as text, 'rise(OUT)'.

measure() works on all points the simulator gave, not on the thinned curves of an answer."""
from __future__ import annotations

import math
import re

_CALL = re.compile(r"\s*([a-z_]+)\s*\(\s*(.*?)\s*\)\s*\Z", re.I | re.S)
SPLIT = re.compile(r",(?![^()]*\))")
TIME = {"min": "smallest", "max": "largest", "pp": "max - min", "avg": "average over time", "rms": "", "final": "last value",
        "at": "value at a time: at(OUT, 1m)", "cross": "when it first passes a level: cross(OUT, 1.65)",
        "rise": "10 % to 90 % of the step from its first to its last value; of its whole range when it comes back", "fall": "", "delay": "delay(IN, OUT): between their first half-way points",
        "freq": "", "duty": "% of the time above half-way", "overshoot": "% past the final value, of the step",
        "settle": "when it stays within 1 % (or settle(OUT, 0.1%)) of the final value", "thd": "% distortion: thd(OUT, 1k), harmonics 2 to 10"}
SWEEP = {k: TIME[k] for k in ("min", "max", "pp", "at", "cross", "final")}
AC = {"gain": "dB at a frequency: gain(OUT, 1k)", "phase": "degrees at a frequency", "peak": "largest gain, dB", "f_peak": "where that is",
      "bandwidth": "where the gain above f_peak is 3 dB down", "low_cut": "where the gain below f_peak is 3 dB down",
      "unity": "where the gain passes 0 dB", "phase_margin": "of a loop gain: 180 degrees + its phase at unity",
      "gain_margin": "of a loop gain: how far below 0 dB where its phase passes -180 degrees"}
KINDS = {"tran": TIME, "ac": AC, "dc": SWEEP, "op": {}}


def number(text, kind: str = "") -> float:
    """A value as a schematic writes it: '1M' is a million, '10 k', '4,7k' and '4k7' work, and what can't be read is refused
    ('1M' as SPICE has it, a thousandth, only holds in an analysis' params)."""
    from .simulate import read_value
    if isinstance(text, bool) or text is None:
        raise ValueError(f"{text!r} is not a number")
    if isinstance(text, (int, float)):
        if not math.isfinite(text):
            raise ValueError(f"{text!r} is not a finite number")
        return float(text)
    s = str(text).strip()
    if not kind and (m := re.fullmatch(r"(.*[\d.]\s*[a-zµμ]?)\s*(?:s|sec|seconds?|hz)", s, re.I)) and not re.search(r"[Mm][Hh][Zz]$", s):
        s = m[1]                        # a time or a frequency with its unit; '1mhz' could be either, so that is left to be refused
    return -read_value(s[1:], kind) if s.startswith("-") else read_value(s.removeprefix("+"), kind)


def parse(text: str, analysis: str) -> tuple[str, list[str], dict]:
    """'avg(OUT, from=1m)' -> ('avg', ['OUT'], {'from': 0.001})"""
    kinds = KINDS.get(analysis) or {}
    m = _CALL.match(str(text))
    name = m[1].lower() if m else ""
    if name not in kinds:
        raise ValueError(f"measure {text!r}: for {analysis} there are " + ", ".join(f"{k} ({v})" if v else k for k, v in kinds.items())
                         if kinds else f"{analysis} has no curve to measure")
    args, named = [], {}
    for a in SPLIT.split(m[2]):
        k, eq, v = a.partition("=")
        if eq and k.strip().lower() in ("from", "to"):
            named[k.strip().lower()] = number(v)
        elif a.strip():
            args.append(a.strip())
    need = {"delay": 2, "at": 2, "cross": 2, "gain": 2, "phase": 2}.get(name, 1)
    if not need <= len(args) <= max(need, 2 if name in ("settle", "thd") else need):
        raise ValueError(f"measure {text!r}: {name} takes {need} value{'s' if need > 1 else ''}" + (f": {kinds[name]}" if kinds[name] else ""))
    if name in ("at", "cross", "gain", "phase") or name == "thd" and len(args) > 1:
        number(args[1])                 # refused before anything runs
    return name, args, named


def signals_in(text: str, analysis: str) -> list[str]:
    """The nodes and currents a measurement reads, as it writes them ('A-B' is two)."""
    name, args, _ = parse(text, analysis)
    own = args[:2] if name == "delay" else args[:1]
    return [s.strip() for a in own for s in re.split(r"(?<=[\w)])-(?=[A-Za-z/])", a)]


def _crossings(x, y, level: float, way: int = 0) -> list[float]:
    """Where y passes level, between the points; way: 1 only upwards, -1 only downwards."""
    import numpy as np
    up = y >= level
    i = np.flatnonzero(up[1:] != up[:-1])
    if way:
        i = i[up[i + 1] == (way > 0)]
    return [float(x[k] + (level - y[k]) * (x[k + 1] - x[k]) / (y[k + 1] - y[k])) for k in i]


def _fail(why: str):
    raise ValueError(why)


SETTLED = 0.005     # of the step: how much may still be to come when a figure takes the last value for the final one
AHEAD = 100         # tenths of the run that are looked ahead, ten more runs: what creeps too slowly to matter by then (a bias filter of seconds under
                    # an edge of microseconds) is not waited for, since only the slow part's own end would settle it


def _still_going(x, y, within: float) -> str | None:
    """Why the last value is not the final one, when the end of the run is one smooth approach with more than `within` of the step still to
    come in the next AHEAD tenths: d(q + q² + ...) of an exponential, from its last two tenths of the run (d, and q times the one before)."""
    import numpy as np
    span, step = float(x[-1] - x[0]), abs(float(y[-1] - y[0]))
    if not span or not step:
        return None
    tail = y[x >= x[-1] - 0.2 * span]
    a, b, c = np.interp([x[-1] - 0.2 * span, x[-1] - 0.1 * span, x[-1]], x, y)
    d1, d2 = float(b - a), float(c - b)
    moves = np.diff(tail)
    if d1 * d2 <= 0 or not (np.all(moves >= 0) or np.all(moves <= 0)):
        return None                             # it rings or repeats: no approach to follow
    q = d2 / d1
    left = abs(d2) * (AHEAD if q >= 1 else q * (1 - q ** AHEAD) / (1 - q))
    if left <= within * step:
        return None
    return "it is still moving at the end of the run" + (
        f", with about {100 * left / (step + left):.2g} % of its way to go" if q < 0.99 else "") + ": simulate longer"


CREEP = 2e-5        # of the step over a whole run: less is the solver's own


def creep(text: str, analysis: str, x, signals: dict) -> str | None:
    """What a figure that takes the last value for the final one leaves out, though it stands: the curve ends in a slope that hardly bends, so some part of
    the circuit is far slower than the run, and how far it still goes can't be told from here."""
    import numpy as np
    name, args, named = parse(text, analysis)
    if analysis != "tran" or name not in ("rise", "fall", "overshoot", "settle") or named or len(signals_in(text, analysis)) > 1:
        return None
    x, y = np.asarray(x, float), np.asarray(signals[args[0]], float)
    span, step = float(x[-1] - x[0]), abs(float(y[-1] - y[0]))
    if not span or step <= 0.5 * float(y.max() - y.min()):
        return None
    moves = np.diff(y[x >= x[-1] - 0.2 * span])
    a, b, c = np.interp([x[-1] - 0.2 * span, x[-1] - 0.1 * span, x[-1]], x, y)
    d1, d2 = float(b - a), float(c - b)
    if not (np.all(moves >= 0) or np.all(moves <= 0)) or not 0.9 < (d2 / d1 if d1 else 0) < 1.1 or 10 * abs(d2) <= CREEP * step:
        return None
    return (f"{args[0]} still creeps at the end of the run, by {1000 * abs(d2) / step:.2g} % of its step in the time of one run: something in the circuit is far slower "
            f"than the run, and where that ends isn't in {name}, which takes the last value for the final one")


def _edge(x, y, way: int, name: str) -> float:
    lo, hi = float(y.min()), float(y.max())
    if abs(y[-1] - y[0]) > 0.5 * (hi - lo):     # a step: between its first and last value, whatever it overshoots
        lo, hi = sorted((float(y[0]), float(y[-1])))
        if (y[-1] - y[0]) * way > 0 and (why := _still_going(x, y, SETTLED)):
            _fail(why)
    a, b = lo + 0.1 * (hi - lo), lo + 0.9 * (hi - lo)
    if way < 0:
        a, b = b, a
    ends = _crossings(x, y, b, way) if hi > lo else []
    if not ends:
        _fail(f"it never {name}s")
    starts = [t for t in _crossings(x, y, a, way) if t <= ends[0]]
    return ends[0] - starts[-1] if starts else _fail(f"it is {name}ing already at the start")


def _thd(x, y, f0: float | None) -> float:
    import numpy as np
    if f0 is None:
        up = _crossings(x, y, float((y.min() + y.max()) / 2), 1)
        f0 = (len(up) - 1) / (up[-1] - up[0]) if len(up) > 1 else _fail("no period seen: give the frequency, thd(OUT, 1k)")
    whole = math.floor((x[-1] - x[0]) * f0 + 1e-6)
    if whole < 1:
        _fail("less than one period was simulated")
    whole = min(whole - 1 if whole > 2 else whole, 10)          # the last ones: the first period or so is still settling
    x, y = _between(x, [y], x[-1] - whole / f0, x[-1])
    y, dx = y[0], np.diff(x)

    def part(k: int) -> float:
        """The size of harmonic k: the exact Fourier integral of the straight lines between the points, so a sharp edge
        does not fold back as it does when samples are taken."""
        w = 2 * math.pi * k * f0
        e = np.exp(-1j * w * (x - x[0]))
        lines = np.where(dx > 0, np.diff(y) / np.where(dx > 0, dx, 1.0) * np.diff(e) / w ** 2, 0) + np.where(dx > 0, 0, np.diff(y) * e[:-1] / (1j * w))
        return abs(lines.sum() - (y[-1] * e[-1] - y[0] * e[0]) / (1j * w))
    parts = [part(k) for k in range(1, 11)]
    return 100 * math.sqrt(sum(p * p for p in parts[1:])) / parts[0] if parts[0] > 0 else _fail("nothing at that frequency")


def _between(x, ys: list, start: float, end: float):
    """The curves from start to end, with the values at the two ends themselves, on the lines between the points."""
    import numpy as np
    inside = (x > start) & (x < end)
    xs = np.concatenate(([start], x[inside], [end]))
    return xs, [np.concatenate(([np.interp(start, x, y)], y[inside], [np.interp(end, x, y)])) for y in ys]


def _time(name: str, args: list[str], x, ys: list) -> float:
    import numpy as np
    y = ys[0]
    if name in ("min", "max"):
        return float(getattr(y, name)())
    if name == "pp":
        return float(y.max() - y.min())
    if name == "final":
        return float(y[-1])
    if name in ("avg", "rms"):
        if x[-1] == x[0]:
            return float(y[-1])
        # the exact integral of the straight lines between the points
        area = float(np.sum(np.diff(x) * (y[1:] + y[:-1])) / 2) if name == "avg" else float(np.sum(np.diff(x) * (y[1:] ** 2 + y[1:] * y[:-1] + y[:-1] ** 2)) / 3)
        mean = float(area / (x[-1] - x[0]))
        return mean if name == "avg" else math.sqrt(mean)
    if name == "at":
        v = number(args[1])
        lo, hi = sorted((float(x[0]), float(x[-1])))
        order = np.argsort(x, kind="stable")
        return float(np.interp(v, x[order], y[order])) if lo <= v <= hi * (1 + 1e-9) else _fail(f"{args[1]} is outside {lo:g} to {hi:g}")
    if name == "cross":
        hit = _crossings(x, y, number(args[1]))
        return hit[0] if hit else _fail(f"it never passes {args[1]}")
    if name in ("rise", "fall"):
        return _edge(x, y, 1 if name == "rise" else -1, name)
    if name == "delay":
        t = [_crossings(x, q, float((q.min() + q.max()) / 2)) for q in ys]
        if not t[0]:
            _fail(f"{args[0]} doesn't change")
        after = [v for v in t[1] if v >= t[0][0]]
        return after[0] - t[0][0] if after else _fail(f"{args[1]} doesn't change after {args[0]}")
    if name in ("freq", "duty"):
        mid = float((y.min() + y.max()) / 2)
        up = _crossings(x, y, mid, 1)
        if len(up) < 2 or y.max() - y.min() < 1e-9 * max(1.0, abs(mid)):
            _fail("less than one whole period")
        if name == "freq":
            if len(up) == 2:        # one period: the falling crossings must tell the same, or it is no steady swing
                other = _crossings(x, y, mid, -1)
                if len(other) < 2 or abs(other[1] - other[0] - (up[1] - up[0])) > 0.01 * (up[1] - up[0]):
                    _fail("only one period was seen, and it isn't sure to be one: simulate longer, or read a ringing's frequency from pz")
            return (len(up) - 1) / (up[-1] - up[0])
        down = [next(t for t in _crossings(x, y, mid, -1) if t > u) for u in up[:-1]]
        return 100 * sum(d - u for u, d in zip(up, down)) / (up[-1] - up[0])
    step = float(y[-1] - y[0])
    if name == "overshoot":
        if not step:
            _fail("it ends where it began")
        if why := _still_going(x, y, SETTLED):
            _fail(why)
        return max(0.0, 100 * float((y.max() - y[-1]) / step if step > 0 else (y.min() - y[-1]) / step))
    if name == "settle":
        band = float(args[1].rstrip("% ")) if len(args) > 1 else 1.0
        if abs(step) > 0.5 * float(y.max() - y.min()) and (why := _still_going(x, y, abs(band) / 1000)):
            _fail(why)
        off = np.flatnonzero(np.abs(y - y[-1]) > abs(band) / 100 * (abs(step) or float(y.max() - y.min())))
        return float(x[off[-1] + 1] - x[0]) if len(off) else 0.0
    return _thd(x, y, number(args[1]) if len(args) > 1 else None)


def _loop_phase(lf, db, phase):
    """(a loop gain's phase on the right turn, whether its sign is the inverting one). Unwrapping starts from whatever the first
    point gives, -180 to 180, so a sweep that begins past -180 comes out 360 degrees high. Bode's relation tells the turn:
    about 90 degrees for each 20 dB a decade of slope. An odd number of half turns away from that is an inversion too many."""
    import numpy as np
    near = max(1, int(np.searchsorted(lf, lf[0] + 0.1)) - 1)
    said = 90 * float(db[near] - db[0]) / (20 * float(lf[near] - lf[0]))
    half_turns = round((phase[0] - said) / 180)
    return phase - 180 * half_turns, half_turns % 2 == 1


def _ac(name: str, args: list[str], f, y) -> float:
    import numpy as np
    size = np.abs(y)
    if not size.any():
        _fail("it is zero: no source has an AC value")
    lf, db = np.log10(f), 20 * np.log10(np.maximum(size, 1e-30))
    phase = np.degrees(np.unwrap(np.angle(y)))
    top = int(np.argmax(db))
    if name in ("gain", "phase"):
        at = number(args[1])
        if not f[0] <= at * (1 + 1e-9) or at > f[-1] * (1 + 1e-9):
            _fail(f"{args[1]} is outside {f[0]:g} to {f[-1]:g} Hz")
        return float(np.interp(math.log10(at), lf, db if name == "gain" else phase))
    if name == "peak":
        return float(db[top])
    if name == "f_peak":
        return float(f[top])
    if name == "bandwidth":
        hit = _crossings(lf[top:], db[top:], db[top] - 10 * math.log10(2), -1)
        return 10 ** hit[0] if hit else _fail(f"it isn't 3 dB down up to {f[-1]:g} Hz")
    if name == "low_cut":
        hit = _crossings(lf[:top + 1], db[:top + 1], db[top] - 10 * math.log10(2), 1)
        return 10 ** hit[-1] if hit else _fail(f"it isn't 3 dB down at {f[0]:g} Hz")
    if name in ("unity", "phase_margin"):
        hit = _crossings(lf, db, 0.0, -1)
        if not hit:
            _fail("its gain never falls through 0 dB")
        if name == "unity":
            return 10 ** hit[-1]
    phase, turned = _loop_phase(lf, db, phase)
    inverted = f"the loop gain has the inverting sign (at {f[0]:g} Hz its phase doesn't go with its slope): take it from the other side of the inversion"
    if name == "phase_margin":
        got = 180 + float(np.interp(hit[-1], lf, phase))
        if turned:
            _fail(f"{inverted}. With the sign turned the margin is {got:.4g} degrees")
        return got if got <= 180 else _fail(f"its phase is {got - 180:.3g} degrees where its gain falls through 0 dB: that is no loop gain")
    hit = _crossings(lf, phase, -180.0, -1)
    if turned:
        _fail(inverted + (f". With the sign turned the margin is {-float(np.interp(hit[0], lf, db)):.4g} dB" if hit else ""))
    if not hit:
        _fail(f"its phase is past -180 degrees already at {f[0]:g} Hz: start the sweep lower" if phase[0] < -180 else "its phase never passes -180 degrees")
    return -float(np.interp(hit[0], lf, db))


def measure(text: str, analysis: str, x, signals: dict) -> float:
    """One figure. signals: what signals_in() names -> its values (complex for ac), as many as x."""
    import numpy as np
    name, args, named = parse(text, analysis)
    x = np.asarray(x, float)

    def curve(arg: str):
        a, *b = [np.asarray(signals[s.strip()]) for s in re.split(r"(?<=[\w)])-(?=[A-Za-z/])", arg)]
        return a - b[0] if b else a
    ys = [curve(a) for a in args[:2 if name == "delay" else 1]]
    if named:
        keep = (x >= named.get("from", -math.inf)) & (x <= named.get("to", math.inf))
        inside = named.get("from", -math.inf) < named.get("to", math.inf) and x.min() < named.get("to", math.inf) and x.max() > named.get("from", -math.inf)
        if keep.sum() < 2 and (analysis == "ac" or not inside):
            raise ValueError(f"measure {text!r}: fewer than two points between from and to")
        start, end = max(named.get("from", -math.inf), float(x.min())), min(named.get("to", math.inf), float(x.max()))
        x, ys = _between(x, ys, start, end) if analysis != "ac" and np.all(np.diff(x) >= 0) else (x[keep], [y[keep] for y in ys])
    try:
        return _ac(name, args, x, ys[0]) if analysis == "ac" else _time(name, args, x, ys)
    except ValueError as e:
        raise ValueError(f"measure {text!r}: {e}") from None
