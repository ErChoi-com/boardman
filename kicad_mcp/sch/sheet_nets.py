"""The nets of one sheet as it is drawn, read without kicad-cli: what a change compares a sheet with, before and after.

Checked against KiCad's own netlist, sheet by sheet, on 334 sheets of other people (pull request 66): pins and the pins of supply
symbols connect only at wire ENDS or by touching another pin or label at the same point; labels connect anywhere along a wire; a wire
end on the middle of another wire connects only through a junction; junctions join every wire passing through them; one name is one
net, whichever kinds of label and supply symbol say it; a hidden supply pin is on the net of its name; a pin of type "no connect"
is joined to nothing, whatever touches it.
"""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

from ..kicad import sexpr as S
from ..calc.plane import on_segment as _on_segment
from .symbol_read import _lib_key, _lib_pins, _pk as _k, _sym_summary, _xform

# ============================================================================= reading the sheet
@dataclass
class Part:
    """A placed symbol (one unit)."""
    i: int
    s: int
    e: int
    tree: list
    ref: str
    unit: int
    lib_id: str
    x: float
    y: float
    rot: float
    mirror: str | None
    value: str
    lib: list
    power: bool = False          # a power-library symbol (net name, PWR_FLAG, ...)
    naming: bool = False         # a power symbol that names its net (power_in pin)
    pins: list = field(default_factory=list)   # dicts: number, name, lx, ly, ox, oy (local, current orientation)


@dataclass
class Scan:
    sch: object
    parts: list
    wires: list      # (s, e, a, b)
    labels: list     # (s, e, kind, text, shape, (x, y))
    junctions: list  # (s, e, (x, y))
    ncs: list        # (s, e, (x, y))


def _lib_pin_types(lib) -> set:
    return {str(p[1]) for p in S.walk(lib, "pin") if len(p) > 1}


def _local_pins(lib, unit, rot, mirror) -> list:
    out = []
    for p in _lib_pins(lib, unit):
        lx, ly = _xform(p["x"], p["y"], 0, 0, rot, mirror)
        a = math.radians(p["angle"] + 180)
        ox, oy = _xform(math.cos(a), math.sin(a), 0, 0, rot, mirror)
        out.append({"number": p["number"], "name": p["name"], "type": p["type"], "hidden": p["hidden"], "lx": lx, "ly": ly,
                    "ox": int(round(ox)), "oy": int(round(oy)), "length": p["length"], "angle": p["angle"]})
    return out


def _sch_from_text(path, text):
    """What the reading needs of a sheet: its path and its text, which need not be in the file yet."""
    return SimpleNamespace(path=Path(path), text=text)


def _scan_text(sch) -> Scan:
    text = sch.text
    libs = {}
    s0 = text.find("(lib_symbols")
    if s0 >= 0:
        for a, b in S.top_level_blocks(text, "symbol", s0):
            t = S.parse(text[a:b])
            libs[str(t[1])] = t
    parts = []
    for s, e in S.top_level_blocks(text, "symbol"):
        t = S.parse(text[s:e])
        lid = S.first(t, "lib_id")
        at = S.first(t, "at")
        if not lid or not at or len(at) < 3:
            raise ValueError(f"a placed symbol at offset {s} has no lib_id or position")
        info = _sym_summary(t)
        lib = libs.get(_lib_key(t))
        if lib is None:
            raise ValueError(f"{info['ref']}: library symbol {info['lib_id']!r} is not embedded in the sheet")
        ref = info["ref"] or "?"
        power = S.first(lib, "power") is not None
        p = Part(len(parts), s, e, t, ref, info["unit"], info["lib_id"], info["x_mm"], info["y_mm"],
                 info["rotation_deg"], info["mirror"], info["value"] or "", lib, power=power,
                 naming=power and "power_in" in _lib_pin_types(lib))
        p.pins = _local_pins(lib, p.unit, p.rot, p.mirror)
        parts.append(p)
    wires = []
    for s, e in S.top_level_blocks(text, "wire"):
        t = S.parse(text[s:e])
        pts = [(float(xy[1]), float(xy[2])) for xy in S.find(S.first(t, "pts") or [], "xy")]
        for a, b in zip(pts, pts[1:]):
            wires.append((s, e, a, b))
        if len(pts) < 2:
            wires.append((s, e, pts[0], pts[0])) if pts else None
    labels = []
    for kind in ("label", "global_label", "hierarchical_label"):
        for s, e in S.top_level_blocks(text, kind):
            t = S.parse(text[s:e])
            at = S.first(t, "at")
            shape = S.first(t, "shape")
            labels.append((s, e, kind, str(t[1]), str(shape[1]) if shape else None, (float(at[1]), float(at[2]))))
    pts = lambda h: [(s, e, (float(S.first(S.parse(text[s:e]), "at")[1]), float(S.first(S.parse(text[s:e]), "at")[2])))
                     for s, e in S.top_level_blocks(text, h)]
    return Scan(sch, parts, wires, labels, pts("junction"), pts("no_connect"))


# ============================================================================= connectivity
class _UF:
    def __init__(self):
        self.p = {}

    def find(self, a):
        self.p.setdefault(a, a)
        while self.p[a] != a:
            self.p[a] = self.p[self.p[a]]
            a = self.p[a]
        return a

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            lo, hi = sorted((ra, rb), key=lambda v: (isinstance(v, tuple), str(v)))
            self.p[hi] = lo


@dataclass
class Group:
    pins: list = field(default_factory=list)       # (part index, pin index)
    names: set = field(default_factory=set)        # ('power', lib_id, value) / ('global_label'|..., text, shape)
    flags: set = field(default_factory=set)        # ('flag', lib_id, value): PWR_FLAG and other non-naming power syms
    wires: set = field(default_factory=set)        # spans
    items: set = field(default_factory=set)        # spans of labels / junctions / power symbols
    power_parts: list = field(default_factory=list)


def _connect(scan: Scan) -> tuple[list[Group], dict]:
    """Connected pieces of the sheet. Returns (groups, pin -> group index); every pin of a non-power
    part is in exactly one group (alone if nothing touches it)."""
    uf = _UF()
    at: dict = defaultdict(list)
    for p in scan.parts:
        for j, pin in enumerate(p.pins):
            node = ("p", p.i, j)
            uf.find(node)
            at[_k(p.x + pin["lx"], p.y + pin["ly"])].append(node)
    for i, (s, e, a, b) in enumerate(scan.wires):
        uf.find(("w", i))
        at[_k(*a)].append(("w", i))
        at[_k(*b)].append(("w", i))
        uf.union(("w", i), ("ws", s))  # segments of one polyline wire are one item
    for i, (_, _, _, _, _, pt) in enumerate(scan.labels):
        at[_k(*pt)].append(("l", i))
        uf.find(("l", i))
    for i, (_, _, pt) in enumerate(scan.junctions):
        at[_k(*pt)].append(("j", i))
        uf.find(("j", i))
    for nodes in at.values():
        for n in nodes[1:]:
            uf.union(nodes[0], n)
    # labels and junctions on the middle of a wire
    for kind, items in (("l", [lab[5] for lab in scan.labels]), ("j", [j[2] for j in scan.junctions])):
        for i, pt in enumerate(items):
            for w, (_, _, a, b) in enumerate(scan.wires):
                if _on_segment(pt, a, b):
                    uf.union((kind, i), ("w", w))
    groups: dict = {}
    pin_group = {}

    def g(node):
        r = uf.find(node)
        return groups.setdefault(r, Group())

    for p in scan.parts:
        for j, _ in enumerate(p.pins):
            grp = g(("p", p.i, j))
            if p.power:
                grp.items.add((p.s, p.e))
                grp.power_parts.append(p.i)
                if p.naming:
                    grp.names.add(("power", p.lib_id, p.value))
                else:
                    grp.flags.add(("flag", p.lib_id, p.value))
            else:
                grp.pins.append((p.i, j))
        if p.power and not p.pins:  # a pin-less power symbol: keep it, alone
            grp = groups.setdefault(("pp", p.i), Group())
            grp.items.add((p.s, p.e))
            grp.power_parts.append(p.i)
            grp.flags.add(("flag", p.lib_id, p.value))
    for i, (s, e, *_r) in enumerate(scan.wires):
        g(("w", i)).wires.add((s, e))
    for i, (s, e, kind, text, shape, _) in enumerate(scan.labels):
        grp = g(("l", i))
        grp.items.add((s, e))
        grp.names.add((kind, text, shape))
    for i, (s, e, _) in enumerate(scan.junctions):
        g(("j", i)).items.add((s, e))
    out = list(groups.values())
    index = {id(x): n for n, x in enumerate(out)}
    for p in scan.parts:
        if not p.power:
            for j, _ in enumerate(p.pins):
                pin_group[(p.i, j)] = index[id(g(("p", p.i, j)))]
    return out, pin_group


def _net_key(name) -> tuple:
    kind, a, b = name
    if kind == "power":
        return ("G", b)
    if kind == "global_label":
        return ("G", a)
    if kind == "hierarchical_label":
        return ("H", a)
    return ("L", a)


def _partition(scan: Scan) -> tuple[set, set]:
    """(set of pin sets, set of (pin set, external names)) of the sheet: groups joined by their names. On one sheet KiCad joins
    what has one name, whichever kinds of label and supply symbol say it."""
    groups, pin_group = _connect(scan)
    uf = _UF()
    for gi, grp in enumerate(groups):
        uf.find(gi)
        for n in grp.names:
            uf.union(gi, ("N", _net_key(n)[1]))
    for (pi, j), gi in pin_group.items():       # a hidden supply pin is on the net of its name, drawn or not
        pin = scan.parts[pi].pins[j]
        if pin["hidden"] and pin["type"] == "power_in":
            uf.union(gi, ("N", pin["name"]))
    nets: dict = defaultdict(set)
    ext: dict = defaultdict(set)
    for (pi, j), gi in pin_group.items():
        p, pin = scan.parts[pi], scan.parts[pi].pins[j]
        nets[("alone", pi, j) if pin["type"] == "no_connect" else uf.find(gi)].add(f"{p.ref}.{pin['number']}")     # KiCad joins such a pin to nothing
    for gi, grp in enumerate(groups):
        for n in grp.names:
            if _net_key(n)[0] in ("G", "H"):
                ext[uf.find(gi)].add(_net_key(n))
    return ({frozenset(v) for v in nets.values()},
            {(frozenset(nets.get(r, ())), frozenset(v)) for r, v in ext.items()})
