"""The list of conditions a layout is made to: each one a quantity, what it is measured on, and a lower or an upper bound, or both.

    {"version": 1, "conditions": [{"quantity": "distance", "of": ["C5.1", "U1.1"], "upper": 2.7, "why": "...", "from": "formula"}, ...]}

boardman's formulas, the user and an agent all write into this one list (the user's and the agent's part is saved with the project as
kicad_mcp_conditions.json). Ranges only narrow: entries on the same quantity and the same things hold together, the highest lower and the
lowest upper bound count, and entries that leave no range are named instead of placed.

A quantity is one entry of QUANTITIES. Those that aren't a length say how mm follow from their unit and back; the search only sees mm."""
from __future__ import annotations

import json
import math
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import bounds as B
from . import part_gaps as G

VERSION, FILE = 1, "kicad_mcp_conditions.json"


@dataclass
class Condition:
    quantity: str
    of: tuple                       # "REF.PIN" (or "REF#k", the k-th pad), "REF", "net:NAME", or "*" for every part
    lower: float | None = None
    upper: float | None = None
    inside: tuple | None = None     # quantity area: the box to stay in,
    outside: tuple | None = None    # ... or to keep free
    side: str | None = None
    hard: bool = True
    why: str = ""
    by: str = "user"                # formula, factory, user or agent ("from" in the file)
    level: bool = False             # both on one side of the board as well: the track between them may take no via
    limit: str = ""                 # the name placement_guide explains it under, where it is one of the board's own

    def __str__(self):
        rng = " to ".join(f"{v:g}" if v is not None else "" for v in (self.lower, self.upper)) if self.lower is not None and self.upper is not None else \
            f"at least {self.lower:g}" if self.lower is not None else f"at most {self.upper:g}" if self.upper is not None else f"inside {self.inside}" if self.inside else f"outside {self.outside}"
        return f"{self.quantity} of {' and '.join(self.of)} {rng} ({self.by}{': ' + self.why if self.why else ''})"


# ----------------------------------------------------------------------------- the quantities
@dataclass
class Quantity:
    """What is measured, on what, in which unit. mm(board, of, bound): the length at which the bound is reached; at(board, of, mm): its value
    there. falls: it gets less with distance, so its upper bound is a least gap."""
    unit: str
    ends: tuple                     # "pin", "part" or "net", for each thing it is measured on
    on: str = "router"              # what the layout holds for it: distance (pin to pin), gap (part to part), edge (part to each of the board's
                                    # edges), area, or nothing: it is the router's
    mm: Callable | None = None
    at: Callable | None = None
    falls: bool = False


def _per(value) -> dict:
    """A quantity that grows by value(board, of) with each mm."""
    return {"mm": lambda bd, of, v: v / value(bd, of), "at": lambda bd, of, mm: mm * value(bd, of)}


def _drop(bd, of) -> float:
    amps = next((a for _, s, c, a in bd.facts.get("feeds") or () if {s, c} == {bd.pin(o)[0].ref for o in of}), None)
    if amps is None:
        raise ValueError(f"voltage drop of {of}: how much current flows there isn't known; give the intent its loads")
    wide = max(bd.tech["track"], B.ipc2221_area_mil2(amps, 10) * B.MIL ** 2 / bd.tech["foil"])
    return 1e3 * B.RHO_CU * amps / (wide * bd.tech["foil"])


def _warm(bd, of) -> tuple:
    a, b = (bd.by[r] for r in of)
    a, b = (a, b) if a.ref in bd.watts else (b, a)
    if a.ref not in bd.watts:
        raise ValueError(f"temperature rise of {of}: neither is known to give off heat; give the intent its loads")
    return bd.watts[a.ref][0], G.half(a) + G.half(b)


def _cooler(bd, of, kelvin) -> float:
    watts, own = _warm(bd, of)
    return max(0.0, B.cooler_than(kelvin, watts, bd.fig, bd.tech) - own)


def _rise(bd, of, mm) -> float:
    watts, own = _warm(bd, of)
    return B.rise(watts, mm + own, bd.fig, bd.tech)


PINS, PARTS = ("pin", "pin"), ("part", "part")
QUANTITIES = {
    "distance": Quantity("mm", PINS, "distance", lambda bd, of, v: v, lambda bd, of, mm: mm),
    "gap": Quantity("mm", PARTS, "gap", lambda bd, of, v: v, lambda bd, of, mm: mm),
    "loop inductance": Quantity("nH", PINS, "distance", **_per(lambda bd, of: B.per_mm(bd.tech["track"], bd.tech)[0])),
    "stray capacitance": Quantity("pF", PINS, "distance", **_per(lambda bd, of: B.per_mm(bd.tech["track"], bd.tech)[1])),
    "voltage drop": Quantity("mV", PINS, "distance", **_per(_drop)),
    "temperature rise": Quantity("K", PARTS, "gap", _cooler, _rise, falls=True),
    "to edge": Quantity("mm", ("part",), "edge", lambda bd, of, v: v + bd.rim, lambda bd, of, mm: mm - bd.rim),
    "area": Quantity("mm", ("part",), "area"),
    "length difference": Quantity("mm", ("net", "net")),
    "track width": Quantity("mm", ("net",)),
    "wire length": Quantity("mm", ("net",)),
}


# ----------------------------------------------------------------------------- reading
def read(entries, by: str = "user") -> list[Condition]:
    """Conditions from the JSON's list; ValueError says which entry and field is wrong and what it wants."""
    if isinstance(entries, dict):
        if entries.get("version") != VERSION:
            raise ValueError(f"version: {VERSION} is known, got {entries.get('version')!r}")
        entries = entries.get("conditions")
    if not isinstance(entries, list):
        raise ValueError('conditions must be a list of entries, as {"quantity": "gap", "of": ["U1", "L1"], "lower": 5}')
    return [_read(e, f"conditions[{k}]", by) for k, e in enumerate(entries)]


def _read(e, at: str, by: str) -> Condition:
    def bad(name, wants):
        raise ValueError(f"{at}.{name} must be {wants}, got {e.get(name)!r}")
    if not isinstance(e, dict):
        raise ValueError(f"{at} must be an object, got {e!r}")
    known = {"quantity", "of", "lower", "upper", "inside", "outside", "side", "hard", "why", "from"}
    if extra := sorted(set(e) - known):
        raise ValueError(f"{at} has no field {extra[0]!r}; it has {', '.join(sorted(known))}")
    q = QUANTITIES.get(e.get("quantity"))
    if not q:
        bad("quantity", "one of " + ", ".join(QUANTITIES))
    of = e.get("of")
    if not isinstance(of, list) or len(of) != len(q.ends) or not all(isinstance(o, str) and o for o in of):
        bad("of", "a list of " + " and ".join({"pin": '"REF.PIN"', "part": '"REF"', "net": '"net:NAME"'}[k] for k in q.ends))
    num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)     # noqa: E731
    for name in ("lower", "upper"):
        if e.get(name) is not None and not (num(e[name]) and e[name] >= 0):
            bad(name, f"a number of {q.unit}, 0 or more")
    boxes = [n for n in ("inside", "outside") if e.get(n) is not None]
    if q.on == "area":
        if len(boxes) != 1:
            raise ValueError(f"{at} needs either inside or outside: a box [x0, y0, x1, y1] in mm")
        b = e[boxes[0]]
        if not isinstance(b, (list, tuple)) or len(b) != 4 or not all(map(num, b)) or b[0] >= b[2] or b[1] >= b[3]:
            bad(boxes[0], "[x0, y0, x1, y1] in mm, x0 < x1 and y0 < y1")
    elif boxes:
        raise ValueError(f"{at}.{boxes[0]} belongs to the quantity area; {e['quantity']} takes lower and upper")
    elif e.get("lower") is None and e.get("upper") is None:
        raise ValueError(f"{at} needs a lower or an upper bound, in {q.unit}")
    if e.get("side") not in (None, "top", "bottom"):
        bad("side", '"top" or "bottom"')
    if not isinstance(e.get("hard", True), bool):
        bad("hard", "true or false")
    box = lambda n: tuple(float(v) for v in e[n]) if e.get(n) is not None else None     # noqa: E731
    return Condition(e["quantity"], tuple(of), e.get("lower"), e.get("upper"), box("inside"), box("outside"), e.get("side"), e.get("hard", True), str(e.get("why") or ""), str(e.get("from") or by))


def write(conditions) -> dict:
    out = []
    for c in conditions:
        d = {"quantity": c.quantity, "of": list(c.of), "lower": c.lower, "upper": c.upper, "inside": c.inside and list(c.inside), "outside": c.outside and list(c.outside), "side": c.side,
             "hard": None if c.hard else False, "why": c.why or None, "from": c.by}
        out.append({k: v for k, v in d.items() if v is not None})
    return {"version": VERSION, "conditions": out}


def of_project(board_path: str) -> list[Condition]:
    f = Path(board_path).parent / FILE
    return read(json.loads(f.read_text(encoding="utf-8"))) if f.exists() else []


# ----------------------------------------------------------------------------- holding them together
@dataclass
class Range:
    """All that is asked of one quantity between the same things: where it may lie, and the entry that set each bound."""
    first: Condition
    lower: float = 0.0
    upper: float = math.inf
    low: Condition | None = None
    high: Condition | None = None
    level: bool = False

    def row(self, bd, mm) -> dict:
        """Its value, bounds and margin, in its own unit."""
        c, q = self.first, QUANTITIES[self.first.quantity]
        v = q.at(bd, c.of, mm)
        margin = min(v - self.lower if self.low else math.inf, self.upper - v if self.high else math.inf)
        out = {"quantity": c.quantity, "unit": q.unit, "of": list(c.of), "lower": self.lower if self.low else None, "upper": round(self.upper, 3) if self.high else None, "value": round(v, 2),
               "margin": round(margin, 2), "ok": margin > -1e-2, "hard": c.hard, "limit": c.limit or None, "set_by": sorted({str(s) for s in (self.low, self.high) if s})}
        return {k: v for k, v in out.items() if v is not None}


def overlap(conditions) -> list[Range]:
    """One range for each quantity and what it is measured on. ValueError names the entries that leave none."""
    got: dict = {}
    for c in conditions:
        q = QUANTITIES[c.quantity]
        if q.on == "area":
            continue
        r = got.setdefault((c.quantity, tuple(sorted(c.of)), c.hard), Range(c))
        r.level |= c.level
        if c.lower is not None and (r.low is None or c.lower > r.lower):
            r.lower, r.low = c.lower, c
        if c.upper is not None and (r.high is None or c.upper < r.upper):
            r.upper, r.high = c.upper, c
    clash = [f"{r.low} and {r.high}" for r in got.values() if r.lower > r.upper]
    if clash:
        raise ValueError("these conditions can't hold together: " + "; ".join(clash))
    return list(got.values())
