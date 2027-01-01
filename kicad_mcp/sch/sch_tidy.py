"""Automatic schematic re-layout: tidy_schematic, arrange_symbols, untangle_labels.

The approach follows claynicholson/copper-kicad-mcp's sch_tidy (src/copper_kicad/sch/layout.py and
sch/ops.py tidy; MIT, Copyright (c) 2026 Clay Nicholson): classify the parts (connectors, ICs, small
two/three-pin parts), attach every small part to the IC or connector pin it shares a signal net with
(transitively through other small parts; decoupling caps to an IC on their rail), lay each anchor's
small parts out beside the pins they connect to, pack the clusters in signal-flow order
(connectors at the edges, ICs in the middle), and re-attach every connection as a short pin stub
ending in a net label or power symbol, so the connectivity can be checked to be identical. Written
fresh for this codebase's text-splicing schematic model; copper's own layout engine is not ported.

Connectivity model (checked against kicad-cli's netlist by tests/test_sch_tidy.py): pins and
power-symbol pins connect only at wire ENDS or by touching another pin/label at the same point;
labels connect anywhere along a wire; a wire end on the middle of another wire connects only
through a junction; junctions join every wire passing through them.
"""
from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from ..kicad import sexpr as S
from ..kicad.files import write_text
from ..calc.plane import on_segment as _on_segment
from ..app import check_not_open, mcp
from . import schematic as SC
from . import sch_router as R
from .symbol_stretch import MADE_FROM

GRID = 1.27
STUB = 2.54           # pin stub length (label_pin's default)
GAP = 2.54            # clearance between boxes inside a cluster
CLUSTER_GAP = 7.62    # clearance between clusters
MARGIN = 12.7         # page border
TITLE_H = 40.0        # strip kept free above the bottom border for the title block
CHAR_W = 1.1          # text advance per character, x font size (measured from kicad-cli SVG)
PAPER = {"A5": (210, 148), "A4": (297, 210), "A3": (420, 297), "A2": (594, 420), "A1": (841, 594),
         "A0": (1189, 841), "A": (279.4, 215.9), "B": (431.8, 279.4), "C": (558.8, 431.8),
         "D": (863.6, 558.8), "E": (1117.6, 863.6), "USLetter": (279.4, 215.9), "USLegal": (355.6, 215.9),
         "USLedger": (431.8, 279.4)}
GROW = ["A4", "A3", "A2", "A1", "A0"]
_DIR_ANGLE = {(1, 0): 0, (0, -1): 90, (-1, 0): 180, (0, 1): 270}
_UNSUPPORTED = ("sheet", "bus", "bus_entry", "netclass_flag", "directive_label", "rule_area")


# ============================================================================= small helpers
def _snap(v: float) -> float:
    return round(round(v / GRID) * GRID, 4)


def _snap_up(v: float) -> float:
    return round(math.ceil(v / GRID - 1e-6) * GRID, 4)


_k = SC._pk


def _union(boxes):
    boxes = [b for b in boxes if b]
    if not boxes:
        return None
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def _shift(b, dx, dy):
    return (b[0] + dx, b[1] + dy, b[2] + dx, b[3] + dy) if b else None


def _overlap(a, b, eps=0.01) -> bool:
    return bool(a and b) and a[0] < b[2] - eps and b[0] < a[2] - eps and a[1] < b[3] - eps and b[1] < a[3] - eps


def _grow(b, d):
    return (b[0] - d, b[1] - d, b[2] + d, b[3] + d)


def _natural(s: str):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", str(s))]


def _is_ground(name: str) -> bool:
    n = name.upper().lstrip("/")
    return n.startswith("GND") or n.startswith("VSS") or n in ("0V", "AGND", "DGND", "PGND", "SGND", "EARTH", "CHASSIS")


def _is_supply(name: str) -> bool:
    n = name.upper().lstrip("/")
    return (not _is_ground(n)) and bool(re.match(r"^[+-]?\d+(\.\d+)?V\d*$|^V(CC|DD|BUS|BAT|IN|SYS|EE|\+|-)|^\+", n))


def _bool(name, v):
    if not isinstance(v, bool):
        raise TypeError(f"{name} must be true or false, got {v!r}")
    return v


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


def _load(path) -> SC.Sch:
    if not isinstance(path, (str, Path)):
        raise TypeError("schematic_path must be a path string")
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"No schematic file at {p}")
    try:
        sch = SC.Sch(str(p))
    except UnicodeDecodeError as e:
        raise ValueError(f"{p.name} is not a text schematic: {e}") from None
    _check_text(sch.text, p.name)
    return sch


def _check_text(text: str, name: str):
    if not text.lstrip().startswith("(kicad_sch"):
        raise ValueError(f"{name} is not a KiCad schematic (no '(kicad_sch' header)")
    try:
        S.block_end(text, text.index("(kicad_sch"))
        tree = S.parse(text)
    except ValueError as e:
        raise ValueError(f"{name} is not a readable schematic: {e}") from None
    if not isinstance(tree, list) or not tree or tree[0] != "kicad_sch":
        raise ValueError(f"{name} is not a readable schematic")
    for head in _UNSUPPORTED:
        if S.find(tree, head):
            what = {"sheet": "hierarchical sheet symbols", "bus": "buses", "bus_entry": "bus entries"}.get(head, head)
            raise ValueError(f"{name} contains {what}; tidy only re-lays leaf sheets without them. "
                             "Tidy each sub-sheet file on its own, or arrange parts with move_schematic_symbol.")


def _lib_pin_types(lib) -> set:
    return {str(p[1]) for p in S.walk(lib, "pin") if len(p) > 1}


def _local_pins(lib, unit, rot, mirror) -> list:
    out = []
    for p in SC._lib_pins(lib, unit):
        lx, ly = SC._xform(p["x"], p["y"], 0, 0, rot, mirror)
        a = math.radians(p["angle"] + 180)
        ox, oy = SC._xform(math.cos(a), math.sin(a), 0, 0, rot, mirror)
        out.append({"number": p["number"], "name": p["name"], "type": p["type"], "hidden": p["hidden"], "lx": lx, "ly": ly,
                    "ox": int(round(ox)), "oy": int(round(oy)), "length": p["length"], "angle": p["angle"]})
    return out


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
        info = SC._sym_summary(t)
        lib = libs.get(SC._lib_key(t))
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


# ============================================================================= geometry
def _effects(tree):
    eff = S.first(tree, "effects") or []
    font = S.first(eff, "font") or []
    size = S.first(font, "size")
    just = S.first(eff, "justify")
    hidden = any(isinstance(c, list) and c and c[0] == "hide" and (len(c) < 2 or c[1] != "no")
                 for c in list(tree) + list(eff)) or "hide" in [str(c) for c in eff if not isinstance(c, list)]
    h = float(size[1]) if size else 1.27
    w = float(size[2]) if size and len(size) > 2 else h
    return h, w, [str(j) for j in just[1:]] if just else [], hidden


def _text_box(x, y, text, h, w, angle, just):
    """Conservative box of a text item. angle is the visual angle (0 = horizontal)."""
    L = max(1, len(text)) * CHAR_W * w + 0.4
    hh = h * 0.75 + 0.3
    if "left" in just or "right" in just:
        along = (-L, L)       # the justification flips with the symbol transform; take both sides
    else:
        along = (-L / 2, L / 2)
    if round(angle) % 180 == 0:
        return (x + along[0], y - hh, x + along[1], y + hh)
    return (x - hh, y + along[0], x + hh, y + along[1])


def _graphics_pts(lib, unit):
    pts = []
    for sub in S.find(lib, "symbol"):
        m = re.search(r"_(\d+)_(\d+)$", str(sub[1]))
        if m and (int(m.group(1)) not in (0, unit) or int(m.group(2)) > 1):
            continue
        for gph in sub:
            if not isinstance(gph, list) or not gph:
                continue
            try:
                if gph[0] == "rectangle":
                    pts += [(float(S.first(gph, k)[1]), float(S.first(gph, k)[2])) for k in ("start", "end")]
                elif gph[0] in ("polyline", "bezier"):
                    pts += [(float(xy[1]), float(xy[2])) for xy in S.find(S.first(gph, "pts"), "xy")]
                elif gph[0] == "circle":
                    c, r = S.first(gph, "center"), float(S.first(gph, "radius")[1])
                    pts += [(float(c[1]) - r, float(c[2]) - r), (float(c[1]) + r, float(c[2]) + r)]
                elif gph[0] == "arc":
                    pts += [(float(S.first(gph, k)[1]), float(S.first(gph, k)[2])) for k in ("start", "mid", "end")]
            except (TypeError, IndexError, ValueError):
                continue
    return pts


def _body_box(lib, unit, rot, mirror, with_pins=True):
    pts = list(_graphics_pts(lib, unit))
    if with_pins:
        for p in SC._lib_pins(lib, unit):
            a = math.radians(p["angle"])
            pts += [(p["x"], p["y"]), (p["x"] + p["length"] * math.cos(a), p["y"] + p["length"] * math.sin(a))]
    if not pts:
        return None
    xy = [SC._xform(x, y, 0, 0, rot, mirror) for x, y in pts]
    return (min(p[0] for p in xy), min(p[1] for p in xy), max(p[0] for p in xy), max(p[1] for p in xy))


def _visible_props(tree):
    """(name, value, tree) of the visible fields of a placed symbol."""
    out = []
    for p in S.find(tree, "property"):
        name, val = str(p[1]), str(p[2]) if len(p) > 2 else ""
        h, w, just, hidden = _effects(p)
        if hidden or not val.strip() or name.startswith("ki_"):
            continue
        out.append((name, val, p))
    return out


def _field_boxes_local(part: Part, tree, rot):
    """Boxes of the visible fields relative to the symbol origin (fields at their current place)."""
    boxes = []
    for name, val, p in _visible_props(tree):
        at = S.first(p, "at")
        if not at:
            continue
        h, w, just, _ = _effects(p)
        ang = (float(at[3]) if len(at) > 3 else 0.0) + rot
        x0, y0 = float(at[1]) - part.x, float(at[2]) - part.y
        text = val + ("A" if name == "Reference" and part.unit > 1 else "")
        boxes.append(_text_box(x0, y0, text, h, w, ang, just))
    return boxes


def _lib_props(lib):
    """name -> (lx, ly, angle) of the library symbol's fields."""
    out = {}
    for p in S.find(lib, "property"):
        at = S.first(p, "at")
        if at:
            out[str(p[1])] = (float(at[1]), float(at[2]), float(at[3]) if len(at) > 3 else 0.0)
    return out


def _reoriented_fields(part: Part, rot, mirror):
    """{field name: (dx, dy, stored angle)} relative to the origin, for a part turned to rot/mirror:
    library field positions, as add_symbol places them."""
    out = {}
    for name, (lx, ly, la) in _lib_props(part.lib).items():
        dx, dy = SC._xform(lx, ly, 0, 0, rot, mirror)
        out[name] = (dx, dy, la)
    return out


def _body_at(lib, rot):
    """Where a power symbol's body lies from its pin on the sheet at rotation rot, or None (no graphics)."""
    pts = _graphics_pts(lib, 1)
    if not pts:
        return None
    return SC._xform(sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts), 0, 0, rot, None)


def _power_rot(lib, toward):
    """Rotation turning a power symbol's body to point along `toward` (its pin stays at the origin)."""
    if _body_at(lib, 0) is None:
        return 0
    return max((0, 90, 180, 270), key=lambda r: (_body_at(lib, r)[0] * toward[0] + _body_at(lib, r)[1] * toward[1], -r))


def _points_back(lib, toward):
    """True when the upright symbol's body points back along `toward`, onto the stub that reaches it."""
    b = _body_at(lib, 0)
    if b is None:
        return False
    along, across = b[0] * toward[0] + b[1] * toward[1], b[0] * toward[1] - b[1] * toward[0]
    return along < 0 and -along > abs(across)


def _power_box(lib, rot, x, y):
    b = _body_box(lib, 1, rot, None, with_pins=False) or (0, 0, 0, 0)
    boxes = [_shift(b, x, y)]
    for p in S.find(lib, "property"):
        if str(p[1]) != "Value":
            continue
        at = S.first(p, "at")
        h, w, just, hidden = _effects(p)
        if at and not hidden:
            dx, dy = SC._xform(float(at[1]), float(at[2]), 0, 0, rot, None)
            boxes.append(_text_box(x + dx, y + dy, str(p[2]), h, w, float(at[3]) if len(at) > 3 else 0, just))
    return _union(boxes)


def _label_box(kind, text, x, y, angle):
    L = len(text) * CHAR_W * 1.27 + 0.8 + (2.6 if kind != "label" else 0)
    d = {0: (1, 0), 90: (0, -1), 180: (-1, 0), 270: (0, 1)}[angle]
    ex, ey = x + d[0] * L, y + d[1] * L
    if d[1] == 0:
        return (min(x, ex), y - 2.0, max(x, ex), y + 1.0 if kind == "label" else y + 2.0)
    return (x - 2.0, min(y, ey), x + (1.0 if kind == "label" else 2.0), max(y, ey))


# ============================================================================= the plan
@dataclass
class Chain:
    """What hangs off one pin (or a free point): wire stub with terminals along it."""
    terms: list            # terminal names, the last is the primary at the stub end
    bare: bool = False     # a dangling stub only
    nc: bool = False       # a no-connect flag on the pin
    free: bool = False     # no pin: the first terminal sits at the start point


@dataclass
class Layout:
    """Placed geometry of a part (or a free chain) relative to its origin."""
    key: tuple
    part: Part | None
    rot: float
    mirror: str | None
    pins: list
    body: tuple | None
    fields: list
    chains: dict             # pin index -> Chain (one per distinct pin point)
    elems: dict = field(default_factory=dict)   # pin index -> (box, wires, labels, powers, ncs)
    box: tuple | None = None
    origin: tuple = (0.0, 0.0)


def _chain_geometry(lay: Layout, j, ch: Chain, libs):
    """Local wires, labels, power symbols and no-connects of one chain, and their box."""
    if j is None:
        px, py, ox, oy = 0.0, 0.0, 1, 0
    else:
        pin = lay.pins[j]
        px, py, ox, oy = pin["lx"], pin["ly"], pin["ox"], pin["oy"]
    wires, labels, powers, ncs, boxes = [], [], [], [], []
    if ch.nc:
        ncs.append((px, py))
    n = len(ch.terms)
    if ch.bare:
        q = (round(px + ox * STUB, 4), round(py + oy * STUB, 4))
        wires.append(((px, py), q))
        boxes.append(_union([(min(px, q[0]), min(py, q[1]), max(px, q[0]), max(py, q[1]))]))
    if n:
        k0 = 0 if ch.free else 1
        pts = [(round(px + ox * STUB * k, 4), round(py + oy * STUB * k, 4)) for k in range(k0, k0 + n)]
        chain_pts = ([] if ch.free else [(px, py)]) + pts
        for a, b in zip(chain_pts, chain_pts[1:]):
            wires.append((a, b))
            boxes.append((min(a[0], b[0]) - 0.3, min(a[1], b[1]) - 0.3, max(a[0], b[0]) + 0.3, max(a[1], b[1]) + 0.3))
        perp = (oy, -ox) if ox else (1, 0)  # horizontal stub: up; vertical: right
        for i, (t, q) in enumerate(zip(ch.terms, pts)):
            last = i == n - 1
            sgn = 1 if i % 2 == 0 else -1
            toward = (ox, oy) if last else (perp[0] * sgn, perp[1] * sgn)
            if t[0] in ("power", "flag"):
                lib = libs[t[1]]
                if t[0] == "flag":
                    rot = _power_rot(lib, toward)
                else:                 # upright, as check_schematic_drawing wants, the way its library draws it
                    rot = 0
                    if last and _points_back(lib, toward):   # it would sit on its own stub:
                        # jog the stub sideways first, clear of the part and of its name and value
                        own = [_grow(b, R.TEXT_GAP - 0.01) for b in [lay.body, *lay.fields] if b]
                        ways = [(round(q[0] + k * STUB, 4), q[1]) for a in range(2, 9) for k in (a, -a)]
                        jog = next((w for w in ways if not any(_overlap(_power_box(lib, rot, *w), b) for b in own)), ways[0])
                        wires.append((q, jog))
                        boxes.append((min(q[0], jog[0]) - 0.3, q[1] - 0.3, max(q[0], jog[0]) + 0.3, q[1] + 0.3))
                        q = jog
                powers.append((t, q, rot))
                boxes.append(_power_box(lib, rot, q[0], q[1]))
            else:
                kind, text, shape = t
                ang = _DIR_ANGLE.get(toward, 0)
                labels.append((kind, text, shape, q, ang))
                boxes.append(_label_box(kind, text, q[0], q[1], ang))
    box = _union(boxes)
    if ch.nc:
        box = _union([box, (px - 1, py - 1, px + 1, py + 1)])
    return box, wires, labels, powers, ncs


# ============================================================================= planning
class Planner:
    def __init__(self, scan: Scan, orient_passives: bool):
        self.scan = scan
        self.orient = orient_passives
        self.groups, self.pin_group = _connect(scan)
        self.libs = {}
        for p in scan.parts:
            self.libs[p.lib_id] = p.lib
        self.comps = [p for p in scan.parts if not p.power]
        self.generated = {}
        self.used_names = {lab[3] for lab in scan.labels} | {p.value for p in scan.parts if p.power}
        self._net_ids()

    # ----------------------------------------------------------------- nets & classes
    def _net_ids(self):
        uf = _UF()
        for gi, grp in enumerate(self.groups):
            uf.find(gi)
            for n in grp.names:
                uf.union(gi, ("N",) + _net_key(n)[1:])
        self.net_of = {}
        members = defaultdict(set)
        for (pi, j), gi in self.pin_group.items():
            self.net_of[(pi, j)] = uf.find(gi)
            members[uf.find(gi)].add(pi)
        self.net_parts = members
        self.net_class = {}
        for gi, grp in enumerate(self.groups):
            r = uf.find(gi)
            for n in grp.names:
                text = n[2] if n[0] == "power" else n[1]
                if _is_ground(text):
                    self.net_class[r] = "gnd"
                elif (n[0] == "power" or _is_supply(text)) and self.net_class.get(r) != "gnd":
                    self.net_class[r] = "sup"

    def cls(self, pi, j):
        n = self.net_of.get((pi, j))
        return self.net_class.get(n, "sig") if n is not None else None

    def _kind(self, p: Part) -> str:
        ref = p.ref.lstrip("#")
        pre = re.match(r"[A-Za-z_]*", ref).group(0).upper()
        if pre in ("J", "P", "CN", "CON", "X") or (SC._prop(p.lib, MADE_FROM) or p.lib_id).startswith("Connector"):
            return "conn"
        if pre in ("U", "IC", "A", "M") or len({q["number"] for q in p.pins}) > 4:
            return "ic"
        return "small"

    # ----------------------------------------------------------------- chains
    def chains(self, rebuild: set) -> dict:
        """(part index, pin index) or ('free', group index) -> Chain, for the groups in `rebuild`."""
        out = {}
        nc_pts = {_k(*n[2]) for n in self.scan.ncs}
        for gi in sorted(rebuild):
            grp = self.groups[gi]
            names = sorted(grp.names, key=lambda n: ({"power": 0, "global_label": 1, "hierarchical_label": 2}.get(n[0], 3),
                                                     str(n[1]), str(n[2])))
            names = [(("power",) + n[1:]) if n[0] == "power" else n for n in names]
            flags = sorted(grp.flags)
            pins = sorted(grp.pins, key=lambda pj: (_natural(self.scan.parts[pj[0]].ref), self.scan.parts[pj[0]].unit,
                                                    _natural(self.scan.parts[pj[0]].pins[pj[1]]["number"])))
            # one chain per distinct pin point of a part (stacked pins share it)
            seen, heads = set(), []
            for pi, j in pins:
                p = self.scan.parts[pi]
                key = (pi, _k(p.pins[j]["lx"], p.pins[j]["ly"]))
                if key not in seen:
                    seen.add(key)
                    heads.append((pi, j))
            if not pins:
                terms = names + flags
                if not terms:
                    continue
                had_wire = bool(grp.wires)
                single = len(terms) == 1
                out[("free", gi)] = Chain(terms=terms, free=not (single and had_wire))
                continue
            if not names and len(heads) >= 2:
                names = [("label", self._gen_name(pins), None)]
                self.generated[gi] = names[0][1]
            if names:
                primary, extras = names[0], names[1:] + flags
            elif flags:
                primary, extras = flags[0], flags[1:]
            else:
                primary, extras = None, []
            for n, (pi, j) in enumerate(heads):
                p = self.scan.parts[pi]
                nc = _k(p.x + p.pins[j]["lx"], p.y + p.pins[j]["ly"]) in nc_pts
                if primary is None:
                    out[(pi, j)] = Chain(terms=[], bare=bool(grp.wires) and not nc, nc=nc)
                else:
                    out[(pi, j)] = Chain(terms=(extras if n == 0 else []) + [primary], nc=nc)
        return out

    def _gen_name(self, pins) -> str:
        pi, j = pins[0]
        p = self.scan.parts[pi]
        base = re.sub(r"[^A-Za-z0-9_+-]", "_", f"N_{p.ref}_{p.pins[j]['number']}")
        name, k = base, 2
        while name in self.used_names:
            name, k = f"{base}_{k}", k + 1
        self.used_names.add(name)
        return name

    # ----------------------------------------------------------------- one part's geometry
    def layout_of(self, p: Part, rot, mirror, chains: dict) -> Layout:
        pins = _local_pins(p.lib, p.unit, rot, mirror) if (rot, mirror) != (p.rot, p.mirror) else p.pins
        body = _body_box(p.lib, p.unit, rot, mirror)
        if (rot, mirror) == (p.rot, p.mirror):
            fields = _field_boxes_local(p, p.tree, rot)
        else:
            fields = []
            rf = _reoriented_fields(p, rot, mirror)
            for name, val, pt in _visible_props(p.tree):
                if name in rf:
                    dx, dy, la = rf[name]
                    h, w, just, _ = _effects(pt)
                    fields.append(_text_box(dx, dy, val + ("A" if name == "Reference" and p.unit > 1 else ""),
                                            h, w, la + rot, just))
        lay = Layout(("part", p.i), p, rot, mirror, pins, body, fields,
                     {j: ch for (pi, j), ch in chains.items() if pi == p.i})
        self._finish(lay)
        return lay

    def free_layout(self, gi, ch: Chain) -> Layout:
        lay = Layout(("free", gi), None, 0, None, [], None, [], {None: ch})
        self._finish(lay)
        return lay

    def _finish(self, lay: Layout):
        boxes = [lay.body] + lay.fields
        for j, ch in lay.chains.items():
            el = _chain_geometry(lay, j, ch, self.libs)
            lay.elems[j] = el
            boxes.append(el[0])
        lay.box = _union(boxes) or (0, 0, 0, 0)

    # ----------------------------------------------------------------- orientation of small parts
    def orientation(self, p: Part, toward: tuple | None, own_j: int | None):
        """Turn a two-pin part so ground hangs down, a supply points up, else its connecting pin
        faces the part it belongs to. Depends only on the topology, so a second tidy agrees."""
        if not self.orient or self._kind(p) != "small" or len({q["number"] for q in p.pins}) != 2 \
                or len(p.pins) != 2:
            return p.rot, p.mirror
        want = []
        for j in range(2):
            c = self.cls(p.i, j)
            if c == "gnd":
                want.append((j, (0, 1)))
            elif c == "sup":
                want.append((j, (0, -1)))
        if not want and toward is not None and own_j is not None:
            want = [(own_j, toward)]
        if not want:
            return p.rot, p.mirror
        for need in (want, want[:1]):
            for r in (0, 90, 180, 270):
                pins = _local_pins(p.lib, p.unit, r, None)
                if all((pins[j]["ox"], pins[j]["oy"]) == d for j, d in need):
                    return (p.rot, p.mirror) if (r, None) == (p.rot, p.mirror) else (float(r), None)
        return p.rot, p.mirror

    # ----------------------------------------------------------------- who belongs to whom
    def attach(self):
        """parent[small] = (anchor-or-small part index, side, depth, target along that side, own pin j,
        parent pin j); orphans: small parts with no anchor."""
        comps = sorted(self.comps, key=lambda p: (_natural(p.ref), p.unit))
        anchors = [p for p in comps if self._kind(p) != "small"]
        smalls = [p for p in comps if self._kind(p) == "small"]
        sig_pins = defaultdict(list)  # net -> [(pi, j)] for multi-part signal nets
        for (pi, j), n in self.net_of.items():
            if self.net_class.get(n, "sig") == "sig" and len(self.net_parts[n]) >= 2 \
                    and not self.scan.parts[pi].power:
                sig_pins[n].append((pi, j))
        for v in sig_pins.values():
            v.sort(key=lambda pj: (_natural(self.scan.parts[pj[0]].ref), self.scan.parts[pj[0]].unit,
                                   _natural(self.scan.parts[pj[0]].pins[pj[1]]["number"])))
        is_anchor = {p.i for p in anchors}
        parent = {}

        def side_of(a: Part, j):
            o = (a.pins[j]["ox"], a.pins[j]["oy"])
            return {(-1, 0): "L", (1, 0): "R", (0, -1): "T", (0, 1): "B"}.get(o, "R")

        def target(a: Part, j, side):
            return a.pins[j]["ly"] if side in "LR" else a.pins[j]["lx"]

        # level 1: small parts sharing a signal net with an anchor
        for s in smalls:
            best = None
            for j, _ in enumerate(s.pins):
                n = self.net_of.get((s.i, j))
                for (ai, aj) in sig_pins.get(n, []):
                    if ai in is_anchor:
                        a = self.scan.parts[ai]
                        shared = sum(1 for jj, _ in enumerate(s.pins)
                                     if any(x[0] == ai for x in sig_pins.get(self.net_of.get((s.i, jj)), [])))
                        key = (-shared, 0 if self._kind(a) == "ic" else 1, _natural(a.ref), a.unit, j)
                        if best is None or key < best[0]:
                            best = (key, ai, aj, j)
            if best:
                _, ai, aj, j = best
                a = self.scan.parts[ai]
                sd = side_of(a, aj)
                parent[s.i] = (ai, sd, 1, target(a, aj, sd), j, aj, ai)
        # deeper levels: through other small parts
        for depth in range(2, 5):
            for s in smalls:
                if s.i in parent:
                    continue
                for j, _ in enumerate(s.pins):
                    n = self.net_of.get((s.i, j))
                    hit = [(pi, pj) for pi, pj in sig_pins.get(n, []) if pi in parent and parent[pi][2] == depth - 1]
                    if hit:
                        pi, pj = hit[0]
                        _, sd, _, tgt, _, _, root = parent[pi]
                        parent[s.i] = (pi, sd, depth, tgt, j, pj, root)
                        break
        # decoupling / pull parts that only touch rails: share them among the ICs on that rail
        rr = defaultdict(int)
        ics = [a for a in anchors if self._kind(a) == "ic"]
        for s in smalls:
            if s.i in parent:
                continue
            for want in ("sup", "gnd"):
                hit = None
                for j, _ in enumerate(s.pins):
                    n = self.net_of.get((s.i, j))
                    if self.net_class.get(n) != want:
                        continue
                    cands = [(a, aj) for a in ics for aj, _ in enumerate(a.pins) if self.net_of.get((a.i, aj)) == n]
                    if cands:
                        seen, uniq = set(), []
                        for a, aj in cands:
                            if a.i not in seen:
                                seen.add(a.i)
                                uniq.append((a, aj))
                        a, aj = uniq[rr[n] % len(uniq)]
                        rr[n] += 1
                        hit = (a, aj, j)
                        break
                if hit:
                    a, aj, j = hit
                    sd = side_of(a, aj)
                    parent[s.i] = (a.i, sd, 1, target(a, aj, sd), j, aj, a.i)
                    break
        orphans = [s for s in smalls if s.i not in parent]
        return anchors, parent, orphans


# ============================================================================= cluster layout
_FACE = {"L": (1, 0), "R": (-1, 0), "T": (0, 1), "B": (0, -1)}


def _cluster(anchor: Layout, members: list) -> list:
    """Anchor at (0, 0); members (layout, side, depth, target, own pin j) beside the anchor pins they
    connect to: columns left/right, rows above/below, deeper parts further out. Returns
    [(layout, (x, y))]."""
    placed = [(anchor, (0.0, 0.0))]
    A = anchor.box
    by = defaultdict(list)
    for m in members:
        by[(m[1], m[2])].append(m)
    side_boxes = {"L": [], "R": [], "T": [], "B": []}
    for side in "LRTB":
        edge = {"L": A[0], "R": A[2], "T": A[1], "B": A[3]}[side]
        for depth in range(1, 6):
            items = sorted(by.get((side, depth), []), key=lambda m: (m[3], _natural(m[0].part.ref if m[0].part else "")))
            if not items:
                continue
            cursor = -1e9
            far = edge
            for lay, _, _, tgt, j in items:
                b = lay.box
                pin = lay.pins[j] if j is not None and j < len(lay.pins) else {"lx": 0, "ly": 0}
                if side in "LR":
                    ox = SC._snap(edge - GAP - b[2]) if side == "L" else _snap_up(edge + GAP - b[0])
                    if side == "L" and ox + b[2] > edge - GAP + 1e-6:
                        ox = round(ox - GRID, 4)
                    oy = _snap(tgt - pin["ly"])
                    if oy + b[1] < cursor:
                        oy = _snap_up(cursor - b[1])
                    cursor = oy + b[3] + GAP
                    far = min(far, ox + b[0]) if side == "L" else max(far, ox + b[2])
                else:
                    oy = SC._snap(edge - GAP - b[3]) if side == "T" else _snap_up(edge + GAP - b[1])
                    if side == "T" and oy + b[3] > edge - GAP + 1e-6:
                        oy = round(oy - GRID, 4)
                    ox = _snap(tgt - pin["lx"])
                    if ox + b[0] < cursor:
                        ox = _snap_up(cursor - b[0])
                    cursor = ox + b[2] + GAP
                    far = min(far, oy + b[1]) if side == "T" else max(far, oy + b[3])
                placed.append((lay, (ox, oy)))
                side_boxes[side].append(len(placed) - 1)
            edge = far
    # rows above/below must clear the side columns: push them outward
    cols = [i for i in side_boxes["L"] + side_boxes["R"]] + [0]
    for side, step in (("T", -STUB), ("B", STUB)):
        idx = side_boxes[side]
        for _ in range(400):
            clash = any(_overlap(_grow(_shift(placed[i][0].box, *placed[i][1]), GAP / 2 - 0.01),
                                 _shift(placed[c][0].box, *placed[c][1])) for i in idx for c in cols)
            if not clash:
                break
            for i in idx:
                lay, (x, y) = placed[i]
                placed[i] = (lay, (x, round(y + step, 4)))
    return placed


def _row(lays: list) -> list:
    out, x = [], 0.0
    for lay in lays:
        b = lay.box
        ox = _snap_up(x - b[0])
        out.append((lay, (ox, 0.0)))
        x = ox + b[2] + GAP
    return out


def _placed_box(cl):
    return _union([_shift(l.box, *o) for l, o in cl])


def _paper_of(text):
    m = re.search(r'\(paper\s+"([^"]+)"((?:\s+[-\d.]+){0,2})(\s+portrait)?\s*\)', text)
    if not m:
        return "A4", 297.0, 210.0, False
    name = m.group(1)
    if name == "User":
        nums = [float(v) for v in m.group(2).split()]
        if len(nums) == 2:
            return name, nums[0], nums[1], False
    w, h = PAPER.get(name, (297, 210))
    return (name, h, w, True) if m.group(3) else (name, w, h, False)


def _anchor_axis(cl) -> float:
    """x of the middle of a cluster's first (main) part."""
    a = _shift(cl[0][0].box, *cl[0][1])
    return (a[0] + a[2]) / 2


def _pack(clusters: list, text: str, grow: bool):
    """Place the clusters [(band, placed list)] in columns: left connectors, ICs, right connectors,
    loose parts. Returns ({layout key: absolute origin}, paper name or None if unchanged)."""
    name, W0, H0, portrait = _paper_of(text)
    sizes = [(name, W0, H0)]
    if grow:
        area0 = W0 * H0
        sizes += [(n, *PAPER[n]) for n in GROW if PAPER[n][0] * PAPER[n][1] > area0 + 1]
    for pname, W, H in sizes:
        uw, uh = W - 2 * MARGIN, H - 2 * MARGIN - TITLE_H
        columns, ok = [], True
        for band in ("L", "M", "R", "O"):
            col, hgt = [], 0.0
            for b, cl in clusters:
                if b != band:
                    continue
                bx = _placed_box(cl)
                w, h = bx[2] - bx[0], bx[3] - bx[1]
                if w > uw or h > uh:
                    ok = False
                if col and hgt + CLUSTER_GAP + h > uh:
                    columns.append(col)
                    col, hgt = [], 0.0
                hgt += (CLUSTER_GAP if col else 0) + h
                col.append(cl)
            if col:
                columns.append(col)
        # each column lines its clusters' main parts up on one vertical axis, so the parts around
        # one IC don't drift under the next IC down the column; centred boxes if that is too wide
        for aligned in (True, False):
            axis = _anchor_axis if aligned else (lambda c: (_placed_box(c)[0] + _placed_box(c)[2]) / 2)
            reach = [(max(axis(c) - _placed_box(c)[0] for c in col), max(_placed_box(c)[2] - axis(c) for c in col))
                     for col in columns]
            widths = [lft + rgt for lft, rgt in reach]
            total = sum(widths) + CLUSTER_GAP * max(0, len(widths) - 1)
            if total <= uw:
                break
        if not ok or total > uw:
            continue
        out = {}
        x = MARGIN + max(0.0, (uw - total) / 2)
        for col, cw, (lft, _) in zip(columns, widths, reach):
            hs = [_placed_box(c)[3] - _placed_box(c)[1] for c in col]
            y = MARGIN + max(0.0, (uh - (sum(hs) + CLUSTER_GAP * (len(hs) - 1))) / 2)
            for cl, h in zip(col, hs):
                bx = _placed_box(cl)
                ax = _snap_up(x + lft - axis(cl))
                ay = _snap_up(y - bx[1])
                for lay, (ox, oy) in cl:
                    out[lay.key] = (round(ax + ox, 4), round(ay + oy, 4))
                y = ay + bx[3] + CLUSTER_GAP
            x += cw + CLUSTER_GAP
        return out, (None if pname == name else pname)
    raise ValueError(f"the drawing does not fit on {'an A0' if grow else 'the ' + name} sheet; "
                     + ("split it into hierarchical sheets" if grow else "pass grow_paper=True"))


# ============================================================================= writing
def _lib_block_text(text: str, lib_id: str) -> str:
    s0 = text.find("(lib_symbols")
    for a, b in S.top_level_blocks(text, "symbol", s0):
        if text.startswith(f"(symbol {S.q(lib_id)}", a):
            return text[a:b]
    raise KeyError(lib_id)


class Writer:
    def __init__(self, sch, scan: Scan, planner: Planner):
        self.sch, self.scan, self.pl = sch, scan, planner
        from .hierarchy import instance_paths, used_refs
        try:
            self.project, self.paths = instance_paths(sch.path)
        except Exception:  # noqa: BLE001 - a stand-alone file
            self.project, self.paths = sch.path.stem, ["/" + SC.Sch.root_uuid(sch)]
        try:
            used = set(used_refs(sch.path))
        except Exception:  # noqa: BLE001
            used = set()
        self.used = used
        self.counters = defaultdict(int)
        self.blocks = []

    def free_ref(self, prefix):
        while True:
            self.counters[prefix] += 1
            r = f"{prefix}0{self.counters[prefix]}"
            if r not in self.used:
                self.used.add(r)
                return r

    def power_block(self, lib_id, value, x, y, rot):
        lib_text = _lib_block_text(self.sch.text, lib_id)
        lib = self.pl.libs[lib_id]
        prefix = (SC._prop(lib, "Reference") or "#PWR").rstrip("?")
        ref = self.free_ref(prefix if prefix.startswith("#") else "#" + prefix)
        props = []
        for s, e in S.top_level_blocks(lib_text, "property"):
            ptext = lib_text[s:e]
            pt = S.parse(ptext)
            name = str(pt[1])
            if name.startswith("ki_"):
                continue
            val = {"Reference": ref, "Value": value}.get(name, str(pt[2]) if len(pt) > 2 else "")
            at = S.first(pt, "at")
            px, py = SC._xform(float(at[1]), float(at[2]), x, y, rot, None)
            pa = ((float(at[3]) if len(at) > 3 else 0) + rot) % 180
            ptext = re.sub(r'^\(property\s+"(?:[^"\\]|\\.)*"\s+"(?:[^"\\]|\\.)*"',
                           lambda m: f"(property {S.q(name)} {S.q(val)}", ptext, count=1)
            ptext = re.sub(r"\(at\s+[-\d.]+\s+[-\d.]+(?:\s+[-\d.]+)?\)",
                           f"(at {S.fmt(px)} {S.fmt(py)} {S.fmt(pa)})", ptext, count=1)
            props.append(ptext)
        pins = "".join(f"\n\t\t(pin {S.q(p['number'])}\n\t\t\t(uuid {S.q(SC._uuid())})\n\t\t)"
                       for p in SC._lib_pins(lib, 1))
        inst = "".join(f"\n\t\t\t\t(path {S.q(p)}\n\t\t\t\t\t(reference {S.q(ref)})\n\t\t\t\t\t(unit 1)\n\t\t\t\t)"
                       for p in self.paths[:1])
        return (f"(symbol\n\t\t(lib_id {S.q(lib_id)})\n\t\t(at {S.fmt(x)} {S.fmt(y)} {S.fmt(rot)})\n\t\t(unit 1)\n"
                f"\t\t(exclude_from_sim no)\n\t\t(in_bom no)\n\t\t(on_board no)\n\t\t(dnp no)\n"
                f"\t\t(uuid {S.q(SC._uuid())})\n\t\t" + "\n\t\t".join(props) + pins +
                f"\n\t\t(instances\n\t\t\t(project {S.q(self.project)}{inst}\n\t\t\t)\n\t\t)\n\t)")

    def chain_blocks(self, el, ox, oy):
        _, wires, labels, powers, ncs = el
        out = []
        for a, b in wires:
            out.append(SC._wire([(round(a[0] + ox, 4), round(a[1] + oy, 4)), (round(b[0] + ox, 4), round(b[1] + oy, 4))]))
        for kind, text, shape, q, ang in labels:
            k = {"label": "local", "global_label": "global", "hierarchical_label": "hierarchical"}[kind]
            blk = SC._label_block(k, text, round(q[0] + ox, 4), round(q[1] + oy, 4), ang)
            if shape and k != "local":
                blk = blk.replace("(shape bidirectional)", f"(shape {shape})", 1)
            out.append(blk)
        for t, q, rot in powers:
            out.append(self.power_block(t[1], t[2], round(q[0] + ox, 4), round(q[1] + oy, 4), rot))
        for q in ncs:
            out.append(f"(no_connect\n\t\t(at {S.fmt(q[0] + ox)} {S.fmt(q[1] + oy)})\n\t\t(uuid {S.q(SC._uuid())})\n\t)")
        return out


def _moved_block(text: str, p: Part, X, Y, rot, mirror) -> str:
    block = text[p.s:p.e]
    if (rot, mirror) == (p.rot, p.mirror):
        return SC._shift_block(block, X - p.x, Y - p.y)
    rf = _reoriented_fields(p, rot, mirror)
    out, last = [], 0
    for s, e in S.top_level_blocks(block, "property"):
        out.append(block[last:s])
        ptext = block[s:e]
        name = str(S.parse(ptext)[1])
        if name in rf:
            dx, dy, la = rf[name]
            ptext = re.sub(r"\(at\s+[-\d.]+\s+[-\d.]+(?:\s+[-\d.]+)?\)",
                           f"(at {S.fmt(X + dx)} {S.fmt(Y + dy)} {S.fmt(la)})", ptext, count=1)
        else:
            ptext = SC._shift_block(ptext, X - p.x, Y - p.y)
        out.append(ptext)
        last = e
    out.append(block[last:])
    block = "".join(out)
    # the symbol's own position, rotation and mirror (the first (at ...) before any property)
    first_prop = block.find("(property")
    head, tail = (block[:first_prop], block[first_prop:]) if first_prop >= 0 else (block, "")
    head = re.sub(r"\(at\s+[-\d.]+\s+[-\d.]+(?:\s+[-\d.]+)?\)", f"(at {S.fmt(X)} {S.fmt(Y)} {S.fmt(rot)})", head, count=1)
    head = re.sub(r"\n?[ \t]*\(mirror\s+\w+\)", "", head)
    if mirror in ("x", "y"):
        head = re.sub(r"(\(at [^)]*\))", lambda m: m.group(1) + f"\n\t\t(mirror {mirror})", head, count=1)
    return head + tail


def _splice(text: str, edits: dict, deletes: set, inserts: list) -> str:
    """Replace spans (edits), delete spans with their line, insert blocks before sheet_instances."""
    ops = [(s, e, new) for (s, e), new in edits.items()]
    for s, e in deletes:
        ls = text.rfind("\n", 0, s) + 1
        if text[ls:s].strip() == "":
            s = ls
            if text[e:e + 1] == "\n":
                e += 1
        ops.append((s, e, ""))
    ops.sort(key=lambda o: o[0], reverse=True)
    for s, e, new in ops:
        text = text[:s] + new + text[e:]
    if inserts:
        m = re.search(r"\n\t\(sheet_instances", text)
        i = m.start() + 1 if m else text.rstrip().rfind(")")
        text = text[:i] + "".join("\t" + b.strip() + "\n" for b in inserts) + text[i:]
    return text


def _signature_text(text: str):
    tree = S.parse(text)
    syms = sorted((str(SC._prop(t, "Reference")), str(S.first(t, "lib_id")[1]),
                   tuple(str(v) for v in S.first(t, "at")[1:]), str(S.first(t, "mirror")),
                   str(S.first(t, "unit")), str(SC._prop(t, "Value")),
                   tuple(sorted((str(p[1]), tuple(str(v) for v in (S.first(p, "at") or [])[1:]))
                                for p in S.find(t, "property"))))
                  for t in S.find(tree, "symbol") if S.first(t, "lib_id"))
    wires = sorted(tuple(sorted((float(xy[1]), float(xy[2])) for xy in S.find(S.first(w, "pts"), "xy")))
                   for w in S.find(tree, "wire"))
    labels = sorted((k, str(l[1]), tuple(str(v) for v in S.first(l, "at")[1:]), str(S.first(l, "shape")))
                    for k in ("label", "global_label", "hierarchical_label") for l in S.find(tree, k))
    pts = lambda h: sorted(tuple(str(v) for v in S.first(j, "at")[1:]) for j in S.find(tree, h))
    paper = re.search(r"\(paper [^)]*\)", text)
    return syms, wires, labels, pts("junction"), pts("no_connect"), paper.group(0) if paper else ""


def _sch_from_text(path, text):
    s = SC.Sch.__new__(SC.Sch)
    s.path, s.text = Path(path), text
    return s


def _netlist_partition(path) -> set:
    from .netlist import read
    return {frozenset(f"{r}.{p}" for r, p in n["nodes"]) for n in read(str(path))[1]}


def _commit(sch, original: str, new: str, verify: bool, dry_run: bool):
    """Write `new` unless it changes nothing; with verify, compare kicad-cli netlists and restore
    the file on any difference."""
    changed = _signature_text(new) != _signature_text(original)
    if not changed or dry_run:
        return changed
    check_not_open(sch.path)
    before = _netlist_partition(sch.path) if verify else None
    sch.text = new
    sch.save()
    try:
        from .hierarchy import fix_instances, instance_paths
        if len(instance_paths(sch.path)[1]) > 1:
            fix_instances(sch.path)
    except Exception:  # noqa: BLE001 - best effort, as add_symbol does
        pass
    if verify:
        try:
            after = _netlist_partition(sch.path)
        except BaseException:           # not looked at is not kept
            write_text(sch.path, original)
            raise
        if after != before:
            write_text(sch.path, original)
            raise RuntimeError(f"connectivity would change (lost {sorted(map(sorted, before - after))}, "
                               f"gained {sorted(map(sorted, after - before))}); the file was restored")
    return changed


# ============================================================================= shared plumbing
def _abs_points(lay: Layout, origin):
    """Connection points of a placed layout: pins and chain wire ends / label / power points."""
    X, Y = origin
    pts = [_k(X + p["lx"], Y + p["ly"]) for p in lay.pins]
    for el in lay.elems.values():
        for a, b in el[1]:
            pts += [_k(X + a[0], Y + a[1]), _k(X + b[0], Y + b[1])]
    return pts


def _inline_pairs(pl: Planner, lays: dict, pos: dict, chains: dict) -> list:
    """Two-pin nets that got a made-up label name, whose pins face each other on one line with
    nothing in between: draw them as one straight wire instead. Returns [(key1, j1, key2, j2, P1, P2)]."""
    by_group = defaultdict(list)
    for (pi, j), ch in chains.items():
        if pi == "free" or not ch.terms or ch.nc:
            continue
        gi = pl.pin_group.get((pi, j))
        if gi is not None and ch.terms == [ch.terms[-1]] and ch.terms[-1][1] in pl.generated.values() \
                and pl.generated.get(gi) == ch.terms[-1][1]:
            by_group[gi].append((pi, j))
    out = []
    obstacles = []
    for key, lay in lays.items():
        o = pos[key]
        for b in [lay.body] + lay.fields:
            if b:
                obstacles.append((key, None, _shift(b, *o)))
        for j, el in lay.elems.items():
            if el[0]:
                obstacles.append((key, j, _shift(el[0], *o)))
    allpts = []
    for key, lay in lays.items():
        allpts += _abs_points(lay, pos[key])
    for gi, heads in sorted(by_group.items()):
        if len(heads) != 2 or len(pl.groups[gi].pins) != 2:
            continue
        (p1, j1), (p2, j2) = heads
        k1, k2 = ("part", p1), ("part", p2)
        if k1 == k2:
            continue
        a, b = lays[k1].pins[j1], lays[k2].pins[j2]
        P1 = (round(pos[k1][0] + a["lx"], 4), round(pos[k1][1] + a["ly"], 4))
        P2 = (round(pos[k2][0] + b["lx"], 4), round(pos[k2][1] + b["ly"], 4))
        dx, dy = P2[0] - P1[0], P2[1] - P1[1]
        if abs(dx) > 1e-6 and abs(dy) > 1e-6 or (abs(dx) < 1e-6 and abs(dy) < 1e-6):
            continue
        d = (int(math.copysign(1, dx)) if abs(dx) > 1e-6 else 0, int(math.copysign(1, dy)) if abs(dy) > 1e-6 else 0)
        if (a["ox"], a["oy"]) != d or (b["ox"], b["oy"]) != (-d[0], -d[1]):
            continue
        seg = (min(P1[0], P2[0]), min(P1[1], P2[1]), max(P1[0], P2[0]), max(P1[1], P2[1]))
        segb = _grow(seg, 0.3)
        segb = (segb[0] + (0.31 if d[0] else 0), segb[1] + (0.31 if d[1] else 0),
                segb[2] - (0.31 if d[0] else 0), segb[3] - (0.31 if d[1] else 0))
        if any(_overlap(segb, ob) for key, j, ob in obstacles
               if not ((key == k1 and j == j1) or (key == k2 and j == j2))):
            continue
        own = {_k(*P1), _k(*P2)}
        mine = set(_abs_points(Layout(None, None, 0, None, [], None, [], {}, {j1: lays[k1].elems[j1]}), pos[k1])) | \
            set(_abs_points(Layout(None, None, 0, None, [], None, [], {}, {j2: lays[k2].elems[j2]}), pos[k2]))
        if any(_on_segment(q, P1, P2) for q in allpts if q not in own and q not in mine):
            continue
        out.append((k1, j1, k2, j2, P1, P2))
    return out


def _emit(sch, scan: Scan, pl: Planner, lays: dict, pos: dict, orient: dict, rebuild: set,
          inline: list, paper: str | None, drop_ncs: set) -> tuple[str, dict]:
    text = sch.text
    w = Writer(sch, scan, pl)
    removed_pwr = {scan.parts[i].ref for gi in rebuild for i in pl.groups[gi].power_parts}
    w.used -= removed_pwr
    edits, deletes, inserts = {}, set(), []
    for key, lay in lays.items():
        if key[0] == "part":
            p = lay.part
            X, Y = pos[key]
            rot, mir = orient.get(p.i, (p.rot, p.mirror))
            if (X, Y, rot, mir) != (p.x, p.y, p.rot, p.mirror):
                edits[(p.s, p.e)] = _moved_block(text, p, X, Y, rot, mir)
    for gi in rebuild:
        deletes |= pl.groups[gi].wires | pl.groups[gi].items
    deletes |= drop_ncs
    skip = {(k1, j1) for k1, j1, *_ in inline} | {(k2, j2) for _, _, k2, j2, *_ in inline}
    stats = {"labels": 0, "power_symbols": 0, "wires_direct": len(inline)}
    for key in sorted(lays, key=lambda k: (k[0], k[1])):
        lay = lays[key]
        for j in sorted(lay.elems, key=lambda j: -1 if j is None else j):
            if (key, j) in skip:
                ch = lay.chains[j]
                if ch.nc:
                    inserts += w.chain_blocks((None, [], [], [], lay.elems[j][4]), *pos[key])
                continue
            el = lay.elems[j]
            stats["labels"] += len(el[2])
            stats["power_symbols"] += len(el[3])
            inserts += w.chain_blocks(el, *pos[key])
    for *_, P1, P2 in inline:
        inserts.append(SC._wire([P1, P2]))
    new = _splice(text, edits, deletes, inserts)
    if paper:
        new = re.sub(r'\(paper\s+"[^"]*"[^)]*\)', lambda m: f'(paper "{paper}")', new, count=1)
    return new, stats


def _self_check(sch, scan: Scan, new: str):
    """My own connectivity model on the result must give the same nets and sheet interface."""
    after = _scan_text(_sch_from_text(sch.path, new))
    a, b = _partition(scan), _partition(after)
    return a == b, a, b


# ============================================================================= tools
@mcp.tool()
def tidy_schematic(schematic_path: str, dry_run: bool = False, grow_paper: bool = True,
                   orient_passives: bool = True, verify: bool = True) -> dict:
    """Re-lay out a whole sheet for readability, keeping the connectivity identical.

    Connectors go to the left and right edges, ICs in the middle, and every resistor, capacitor, LED
    etc. beside the IC (or connector) pin it shares a signal net with, lined up with that pin
    (decoupling caps beside an IC on their rail). Two-pin parts are turned so ground hangs down and
    supplies point up (orient_passives). Every connection is redrawn as a short stub from the pin
    ending in the net's label or power symbol (KiCad's label_pin style); a net with no name gets a
    made-up local label (N_<ref>_<pin>), or one straight wire where its two pins face each other.
    PWR_FLAGs, no-connects, global and hierarchical labels are kept. Bodies, fields and labels
    don't overlap; everything is on the 1.27 mm grid inside the page (grow_paper picks a bigger
    sheet when needed). A sheet that is already tidy is left untouched (changed: false).
    nearer_another_ic names the small parts for which there was no room nearer their own IC than another one.
    verify compares kicad-cli netlists before and after and restores the file on any difference.
    Not for sheets holding hierarchical sheet symbols or buses: tidy each sub-sheet instead.
    Ideas from copper-kicad-mcp's sch_tidy (MIT)."""
    for n, v in (("dry_run", dry_run), ("grow_paper", grow_paper), ("orient_passives", orient_passives),
                 ("verify", verify)):
        _bool(n, v)
    sch = _load(schematic_path)
    original = sch.text
    scan = _scan_text(sch)
    pl = Planner(scan, orient_passives)
    rebuild = set(range(len(pl.groups)))
    chains = pl.chains(rebuild)
    anchors, parent, orphans = pl.attach()
    orient = {}
    for p in pl.comps:
        if p.i in parent:
            _, side, _, _, own_j, _, _ = parent[p.i]
            orient[p.i] = pl.orientation(p, _FACE[side], own_j)
        else:
            orient[p.i] = pl.orientation(p, None, None)
    lays = {("part", p.i): pl.layout_of(p, *orient[p.i], chains) for p in pl.comps}
    members = defaultdict(list)
    for si, (_, side, depth, tgt, own_j, _, root) in parent.items():
        members[root].append((lays[("part", si)], side, depth, tgt, own_j))
    conns = [a for a in anchors if pl._kind(a) == "conn"]
    ics = [a for a in anchors if pl._kind(a) == "ic"]
    n_left = math.ceil(len(conns) / 2) if ics else len(conns)
    clusters = []
    for k, a in enumerate(conns):
        clusters.append(("L" if k < n_left else "R", _cluster(lays[("part", a.i)], members[a.i])))
    for a in ics:
        clusters.append(("M", _cluster(lays[("part", a.i)], members[a.i])))
    # loose small parts: one row per set of parts joined by signal nets
    uf = _UF()
    for s in orphans:
        uf.find(s.i)
        for j, _ in enumerate(s.pins):
            n = pl.net_of.get((s.i, j))
            if n is not None and pl.net_class.get(n, "sig") == "sig":
                uf.union(s.i, ("net", n))
    rows = defaultdict(list)
    for s in orphans:
        rows[uf.find(s.i)].append(lays[("part", s.i)])
    for r in sorted(rows.values(), key=lambda ls: (_natural(ls[0].part.ref), ls[0].part.unit)):
        clusters.append(("O", _row(r)))
    for key, ch in sorted(((k, c) for k, c in chains.items() if k[0] == "free"), key=lambda kc: kc[0][1]):
        lay = pl.free_layout(key[1], ch)
        lays[lay.key] = lay
        clusters.append(("O", [(lay, (0.0, 0.0))]))
    pos, paper = _pack(clusters, original, grow_paper)

    def middle(i):
        lay = lays[("part", i)]
        (x, y), b = pos[lay.key], _body_box(lay.part.lib, lay.part.unit, lay.rot, lay.mirror, False) or (0, 0, 0, 0)
        return x + (b[0] + b[2]) / 2, y + (b[1] + b[3]) / 2
    strayed = sorted({pl.scan.parts[m[0].part.i].ref for a in ics for m in members[a.i]
                      if math.dist(middle(m[0].part.i), middle(a.i)) >= min(
                          (math.dist(middle(m[0].part.i), middle(o.i)) for o in ics if o.ref != a.ref), default=math.inf)},
                     key=_natural)
    inline = _inline_pairs(pl, lays, pos, chains)
    drop_ncs = {(s, e) for s, e, _ in scan.ncs}
    new, stats = _emit(sch, scan, pl, lays, pos, orient, rebuild, inline, paper, drop_ncs)
    ok, a, b = _self_check(sch, scan, new)
    if not ok:
        raise RuntimeError(f"tidy_schematic would change the connectivity (internal error; nothing written): "
                           f"lost {sorted(map(sorted, a[0] - b[0]))}, gained {sorted(map(sorted, b[0] - a[0]))}")
    changed = _commit(sch, original, new, verify, dry_run)
    floating = sum(1 for s, e, q in scan.ncs
                   if not any(_k(p.x + pin["lx"], p.y + pin["ly"]) == _k(*q) for p in scan.parts for pin in p.pins))
    return {"changed": changed, "dry_run": dry_run, "symbols": len(pl.comps), "clusters": len(clusters),
            "paper": paper or _paper_of(original)[0], **stats,
            **({"nearer_another_ic": strayed} if strayed else {}),
            **({"dropped_floating_no_connects": floating} if floating else {})}


@mcp.tool()
def arrange_symbols(schematic_path: str, refs: list[str], layout: str = "row", x_mm: float | None = None,
                    y_mm: float | None = None, spacing_mm: float = 2.54, columns: int | None = None,
                    verify: bool = True, dry_run: bool = False) -> dict:
    """Line up the listed parts (every placed unit of each reference, in the order given) in a
    'row' (left to right), 'column' (top to bottom) or 'grid' (columns wide, default about
    square), spacing_mm apart, starting at (x_mm, y_mm) (default: where the parts' top-left
    corner is now). Their connections become pin stubs with net labels (a made-up local name for
    an unnamed net), so nothing is re-routed through other parts; every other part stays put.
    If the spot is taken (another part, wire or label is in the way, or a stub would touch a
    foreign wire), the block is shifted to the nearest free spot (reported as 'at')."""
    if isinstance(refs, str) or not isinstance(refs, (list, tuple)) or not all(isinstance(r, str) for r in refs):
        raise TypeError("refs must be a list of references like ['R1', 'C2']")
    if not refs:
        raise ValueError("refs is empty")
    if len(set(refs)) != len(refs):
        raise ValueError(f"refs lists a reference twice: {refs}")
    if layout not in ("row", "column", "grid"):
        raise ValueError("layout must be 'row', 'column' or 'grid'")
    if isinstance(spacing_mm, bool) or not isinstance(spacing_mm, (int, float)):
        raise TypeError("spacing_mm must be a number")
    if not math.isfinite(spacing_mm) or not 0 <= spacing_mm <= 254:
        raise ValueError("spacing_mm must be between 0 and 254")
    if columns is not None and (isinstance(columns, bool) or not isinstance(columns, int) or columns < 1):
        raise ValueError("columns must be a whole number >= 1")
    for n, v in (("x_mm", x_mm), ("y_mm", y_mm)):
        if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)):
            raise ValueError(f"{n} must be a number")
    _bool("verify", verify)
    _bool("dry_run", dry_run)
    sch = _load(schematic_path)
    original = sch.text
    scan = _scan_text(sch)
    pl = Planner(scan, False)
    targets = []
    for r in refs:
        units = sorted((p for p in pl.comps if p.ref == r), key=lambda p: p.unit)
        if not units:
            if any(p.ref == r for p in scan.parts):
                raise ValueError(f"{r} is a power symbol; power symbols follow the pins they sit on")
            raise KeyError(f"No symbol {r!r} on {sch.path.name}")
        targets += units
    moved = {p.i for p in targets}
    rebuild = {pl.pin_group[(p.i, j)] for p in targets for j in range(len(p.pins))}
    chains = pl.chains(rebuild)
    lays = {}
    for p in pl.comps:
        if p.i in moved or any(k[0] == p.i for k in chains):
            lays[("part", p.i)] = pl.layout_of(p, p.rot, p.mirror, chains)
    tl = [lays[("part", p.i)] for p in targets]
    rel, cur = [], 0.0
    sp = float(spacing_mm)
    if layout == "row":
        for lay in tl:
            ox = _snap_up(cur - lay.box[0])
            rel.append((ox, 0.0))
            cur = ox + lay.box[2] + sp
    elif layout == "column":
        for lay in tl:
            oy = _snap_up(cur - lay.box[1])
            rel.append((0.0, oy))
            cur = oy + lay.box[3] + sp
    else:
        nc = columns or max(1, math.ceil(math.sqrt(len(tl))))
        cw = _snap_up(max(l.box[2] - l.box[0] for l in tl) + sp + GRID)
        chh = _snap_up(max(l.box[3] - l.box[1] for l in tl) + sp + GRID)
        for k, lay in enumerate(tl):
            rel.append((_snap_up((k % nc) * cw - lay.box[0]), _snap_up((k // nc) * chh - lay.box[1])))
    relbox = _union([_shift(l.box, *o) for l, o in zip(tl, rel)])
    if x_mm is None or y_mm is None:
        cb = _union([_shift(lays[("part", p.i)].box, p.x, p.y) for p in targets])
    x0 = SC._snap(x_mm if x_mm is not None else cb[0])
    y0 = SC._snap(y_mm if y_mm is not None else cb[1])
    base = (SC._snap(x0 - relbox[0]), SC._snap(y0 - relbox[1]))
    # what must stay clear: other parts' bodies and fields, kept wires and labels, fixed new stubs
    obstacles = []
    for p in pl.comps:
        if p.i in moved:
            continue
        lay = lays.get(("part", p.i)) or pl.layout_of(p, p.rot, p.mirror, {})
        obstacles += [_shift(b, p.x, p.y) for b in [lay.body] + lay.fields + [el[0] for el in lay.elems.values()] if b]
    for p in scan.parts:
        if p.power and not any((p.s, p.e) in pl.groups[gi].items for gi in rebuild):
            obstacles.append(_shift(_power_box(p.lib, p.rot, 0, 0), p.x, p.y))
    kept_w = {sp_ for gi, g in enumerate(pl.groups) if gi not in rebuild for sp_ in g.wires}
    for s, e, a, b in scan.wires:
        if (s, e) in kept_w:
            obstacles.append(_grow((min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])), 0.3))
    for s, e, kind, text, shape, q in scan.labels:
        if not any((s, e) in pl.groups[gi].items for gi in rebuild):
            obstacles.append(_grow((q[0], q[1], q[0], q[1]), 1.5))
    _, W, H, _ = _paper_of(original)
    pin_pts = {(p.i, j): _k(p.x + q["lx"], p.y + q["ly"]) for p in scan.parts for j, q in enumerate(p.pins)}
    drop_ncs = set()
    for s, e, q in scan.ncs:
        if any(pin_pts.get((pi, j)) == _k(*q) for gi in rebuild for pi, j in pl.groups[gi].pins):
            drop_ncs.add((s, e))
    rings = [(0, 0)] + [(dx, dy) for r in range(1, 41) for dx in range(-r, r + 1) for dy in range(-r, r + 1)
                        if max(abs(dx), abs(dy)) == r]
    rings.sort(key=lambda d: (d[0] ** 2 + d[1] ** 2, d))
    for dx, dy in rings:
        bx, by = base[0] + dx * STUB, base[1] + dy * STUB
        boxes = [_shift(l.box, bx + o[0], by + o[1]) for l, o in zip(tl, rel)]
        allb = _union(boxes)
        if allb[0] < MARGIN - 2.7 or allb[1] < MARGIN - 2.7 or allb[2] > W - MARGIN + 2.7 or allb[3] > H - MARGIN + 2.7:
            continue
        if any(_overlap(b, ob) for b in boxes for ob in obstacles):
            continue
        pos = {k: (l.part.x, l.part.y) for k, l in lays.items()}
        for lay, o in zip(tl, rel):
            pos[lay.key] = (round(bx + o[0], 4), round(by + o[1], 4))
        new, stats = _emit(sch, scan, pl, lays, pos, {}, rebuild, [], None, drop_ncs)
        ok, _, _ = _self_check(sch, scan, new)
        if not ok:
            continue
        changed = _commit(sch, original, new, verify, dry_run)
        top = _union(boxes)
        return {"changed": changed, "dry_run": dry_run, "arranged": [f"{p.ref}" + (f"/{p.unit}" if p.unit > 1 else "")
                                                                     for p in targets],
                "layout": layout, "at": [round(top[0], 2), round(top[1], 2)], "shifted": (dx, dy) != (0, 0),
                "labels": stats["labels"], "power_symbols": stats["power_symbols"]}
    raise ValueError("no free spot on the page for that arrangement; try other x_mm/y_mm, a smaller spacing, "
                     "or tidy_schematic")


# ----------------------------------------------------------------------------- fields
def _visible_fields(sch) -> list[dict]:
    """Visible Reference/Value/... texts of the placed symbols: ref, unit, name, box (sheet mm)."""
    out = []
    for s, e in S.top_level_blocks(sch.text, "symbol"):
        t = S.parse(sch.text[s:e])
        if not S.first(t, "lib_id"):
            continue
        info = SC._sym_summary(t)
        for name, val, p in _visible_props(t):
            at = S.first(p, "at")
            if not at:
                continue
            h, w, just, _ = _effects(p)
            ang = (float(at[3]) if len(at) > 3 else 0.0) + info["rotation_deg"]
            out.append({"ref": info["ref"], "unit": info["unit"], "name": name, "span": (s, e),
                        "box": _text_box(float(at[1]), float(at[2]), val, h, w, ang, just)})
    return out


@mcp.tool()
def untangle_labels(schematic_path: str, dry_run: bool = False) -> dict:
    """Move symbol field texts (Reference, Value, ...) that sit on another symbol's body, another
    field, a net label or a wire to the nearest free spot around their own symbol. Only field
    positions change, never connectivity; a field that is clear already stays where it is."""
    _bool("dry_run", dry_run)
    sch = _load(schematic_path)
    original = sch.text
    scan = _scan_text(sch)
    bodies = {}
    for p in scan.parts:
        b = _body_box(p.lib, p.unit, p.rot, p.mirror, with_pins=not p.power)
        if b:
            bodies[p.s] = _shift(b, p.x, p.y)
    obstacles = [(None, b) for b in []]
    for s, e, a, b in scan.wires:
        obstacles.append(((s, "w"), _grow((min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])), 0.2)))
    for s, e, kind, text, shape, q in scan.labels:
        for ang in (0,):
            pass
        obstacles.append(((s, "l"), _grow((q[0], q[1], q[0], q[1]), 0.8)))
    fields = _visible_fields(sch)

    def clashes(f, box, placed):
        if any(_overlap(box, b) for s, b in bodies.items() if s != f["span"][0]):
            return True
        if any(_overlap(box, b) for _, b in obstacles):
            return True
        return any(_overlap(box, g["box"]) for g in placed if g is not f)

    before = sum(1 for f in fields if clashes(f, f["box"], fields))
    moves = {}
    placed = list(fields)
    for f in sorted(fields, key=lambda f: (_natural(f["ref"] or ""), f["unit"], f["name"])):
        if not clashes(f, f["box"], placed):
            continue
        own = bodies.get(f["span"][0]) or f["box"]
        b = f["box"]
        w, h = b[2] - b[0], b[3] - b[1]
        cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
        cands = []
        for step in range(0, 8):
            d = 0.635 + step * 1.27
            cands += [((own[2] + d + w / 2), cy), ((own[0] - d - w / 2), cy), (cx, own[1] - d - h / 2),
                      (cx, own[3] + d + h / 2)]
        for nx, ny in cands:
            nb = (nx - w / 2, ny - h / 2, nx + w / 2, ny + h / 2)
            if not clashes(f, nb, placed):
                ddx, ddy = round((nx - cx) / 0.635) * 0.635, round((ny - cy) / 0.635) * 0.635
                nb = _shift(b, ddx, ddy)
                if clashes(f, nb, placed):
                    continue
                moves[(f["span"], f["name"])] = (ddx, ddy)
                f["box"] = nb
                break
    left = sum(1 for f in fields if clashes(f, f["box"], fields))
    edits = {}
    for (span, name), (ddx, ddy) in moves.items():
        s, e = span
        block = edits.get(span, original[s:e])
        m = re.search(r'\(property\s+' + re.escape(S.q(name)) + r'\s', block)
        ps = m.start()
        pe = S.block_end(block, ps)
        block = block[:ps] + SC._shift_block(block[ps:pe], ddx, ddy) + block[pe:]
        edits[span] = block
    new = _splice(original, edits, set(), [])
    changed = new != original
    if changed and not dry_run:
        ok, a, b = _self_check(sch, scan, new)
        if not ok:
            raise RuntimeError(f"untangle_labels would change the connectivity (internal error; nothing written): "
                               f"lost {sorted(map(sorted, a[0] - b[0]))}, gained {sorted(map(sorted, b[0] - a[0]))}")
        sch.text = new
        sch.save()
    return {"moved": len(moves), "overlaps_before": before, "overlaps_left": left, "changed": changed,
            "dry_run": dry_run}
