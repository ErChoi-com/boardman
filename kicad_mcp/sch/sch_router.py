"""Schematic wire router: draws real wires between pins instead of straight lines through parts.

How it works:
- The sheet is a 1.27 mm grid. Symbol bodies, pin lines, sheet boxes and everything that would make an
  unwanted connection (another net's pin ends, wire ends, labels, junctions, no-connects) are blocked.
  Another net's wire may be crossed at right angles (no connection without a junction) but never
  followed or bent on.
  With crossings=False (auto_layout_schematic) a wire is a wall too: a net with no other way round is
  a pair of labels, except a short hop (over a rail, or shorter over a signal) and a capacitor that would be left with no
  wire to the pin it serves.
- Each connection is an A* search over (cell, direction) with costs for length, bends, crossings and
  leaving or entering a pin sideways, so routes come out short with few corners.
- A net with several pins is grown as a tree (Prim): the nearest unconnected pin joins the tree,
  landing on a pin or on the middle of a wire already in it (a junction is added there).
- Nets are routed shortest first (half-perimeter of their pins), so short local links do not get
  pushed around by long ones.
- When no path exists, the pin gets a net label instead (with a short stub when there is room).
A connectivity model of the existing sheet (pins, wires, labels by name, power symbols by value)
means pins already connected are left alone, so routing again changes nothing.
"""
from __future__ import annotations

import heapq
import math
import re
from pathlib import Path

from . import schematic as SC
from ..calc.plane import on_segment
from ..kicad import sexpr as S
from ..app import mcp
from . import text_size as T
from .style import FIELDS

TEXT_GAP = FIELDS["text_gap"][0]
G = SC.GRID
DIRS = [(1, 0), (0, 1), (-1, 0), (0, -1)]
BEND, CROSS, SIDEWAYS, STEP, HUG, PAR, FRONT = 4, 3, 2, 1, 1, 3, 4  # HUG: per step beside a body or another net; PAR: alongside another net's wire
CLOSE = 4  # per step nearer to a reference or value than the style's text_gap
SHORT_HOP = 12.7  # mm: with crossings=False, the longest wire that may still cross a power rail's wire
SIGNAL_HOP = 10.16  # mm: and the longest that may cross any other wire
MAX_EXPAND = 250_000
# what KiCad takes for a net's name: {...} only as the bar, the raised and the lowered letters of its markup, since a label with
# others is a bus
_WORD = r"(?:[~^_]\{(?:[^{}\"\s]|\{slash\})+\}|\{slash\}|[^\s\"{}])+"
_NAME_OK = re.compile(rf"{_WORD}(?: {_WORD})*")


def _c(v: float) -> int:
    return SC._cell(v)


def _mm(c: int) -> float:
    return round(c * G, 4)


def _foot(p, a, b) -> tuple:
    """The point of the line from a to b that is nearest to p."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    t = min(max(((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / ((dx * dx + dy * dy) or 1), 0), 1)
    return round(a[0] + t * dx, 4), round(a[1] + t * dy, 4)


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
            self.p[ra] = rb
        return rb


# ----------------------------------------------------------------------------- geometry of symbols
def _shape_boxes(lib_tree, unit: int):
    """One library-space box per drawn shape of the unit (rectangles, lines, circles, arcs)."""
    out = []
    for sub in S.find(lib_tree, "symbol"):
        m = re.search(r"_(\d+)_(\d+)$", sub[1])
        u = int(m.group(1)) if m else 0
        if u not in (0, unit) or (m and int(m.group(2)) > 1):
            continue
        for r in S.find(sub, "rectangle"):
            out.append([(float(S.first(r, k)[1]), float(S.first(r, k)[2])) for k in ("start", "end")])
        for pl in list(S.find(sub, "polyline")) + list(S.find(sub, "bezier")):
            pts = [(float(xy[1]), float(xy[2])) for xy in S.find(S.first(pl, "pts") or [], "xy")]
            out += [[a, b] for a, b in zip(pts, pts[1:])]  # each straight piece on its own
        for c in S.find(sub, "circle"):
            cx, cy = (float(v) for v in S.first(c, "center")[1:3])
            rad = float(S.first(c, "radius")[1])
            out.append([(cx - rad, cy - rad), (cx + rad, cy + rad)])
        for a in S.find(sub, "arc"):
            pts = [(float(S.first(a, k)[1]), float(S.first(a, k)[2])) for k in ("start", "mid", "end") if S.first(a, k)]
            if pts:
                out.append(pts)
    return out


def _placed_shapes(sch, t, lib):
    """Schematic-space (l, t, r, b) boxes of a placed unit's shapes."""
    info = SC._sym_summary(t)
    boxes = []
    for pts in _shape_boxes(lib, info["unit"]):
        xy = [SC._xform(x, y, info["x_mm"], info["y_mm"], info["rotation_deg"], info["mirror"]) for x, y in pts]
        boxes.append((min(p[0] for p in xy), min(p[1] for p in xy), max(p[0] for p in xy), max(p[1] for p in xy)))
    if len(boxes) > 1:  # the whole outline too: nothing threads between a cap's plates or a diode's bars
        l, tp, r, b = (min(q[0] for q in boxes), min(q[1] for q in boxes), max(q[2] for q in boxes), max(q[3] for q in boxes))
        # ...but only between the pins' inner ends: an LED's arrows reach past its pins, and the box
        # must never swallow a pin or the wire that comes to it
        lens = {p["number"]: p.get("length", 0) for p in SC._lib_pins(lib, info["unit"])}
        for p in SC._pin_positions(sch, t):
            ox, oy = (round(v) for v in p["outward"])
            ln = float(lens.get(S.ref_pin(p["pin"])[1], 0) or 0)
            ix, iy = p["x_mm"] - ox * ln, p["y_mm"] - oy * ln
            if ox < 0:
                l = max(l, ix)
            elif ox > 0:
                r = min(r, ix)
            elif oy < 0:
                tp = max(tp, iy)
            elif oy > 0:
                b = min(b, iy)
        if l < r and tp < b:
            boxes.append((l, tp, r, b))
    return boxes


def body_boxes(schematic_path: str) -> dict:
    """ref -> list of (l, t, r, b) boxes in mm, one per drawn shape of the body (all placed units)."""
    sch = SC.Sch(schematic_path)
    out: dict = {}
    for _, _, t in sch.placed():
        info = SC._sym_summary(t)
        try:
            out.setdefault(info["ref"], []).extend(_placed_shapes(sch, t, sch.lib_symbol_tree(SC._lib_key(t))))
        except KeyError:
            continue
    return out


def symbol_boxes(schematic_path: str) -> dict:
    """ref -> (left, top, right, bottom) of the symbol body in mm (all placed units together)."""
    out = {}
    for ref, bs in body_boxes(schematic_path).items():
        if not bs:
            continue
        out[ref] = (min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs))
    return out


def text_boxes(sch, owners: bool = False) -> list:
    """(l, t, r, b) of every visible Reference / Value as KiCad draws it. owners=True gives (ref, field, box) instead."""
    out = [(SC._prop(sym, "Reference") or "?", name, box) for _, _, sym in sch.placed() for name, _, box in T.fields(sym)]
    return out if owners else [box for _, _, box in out]


def label_boxes(sch) -> list:
    """(l, t, r, b) of every net / global / hierarchical label's text (and flag), starting just past
    its connection point, so wires keep off the text but can still reach the label's end."""
    out = []
    for head in ("label", "global_label", "hierarchical_label"):
        for lb in S.find(sch.tree, head):
            at = S.first(lb, "at")
            if at:
                out.append(_label_box(head, str(lb[1]), float(at[1]), float(at[2]),
                                      round(float(at[3]) if len(at) > 3 else 0) % 360))
    return out


def _label_box(head, text, x, y, ang):
    l, t, r, b = T.label_box(head, text, x, y, ang)
    d = 0.6             # just past the connection point
    return {0: (x + d, t, r, b), 90: (l, t, r, y - d), 180: (l, t, x - d, b)}.get(round(ang) % 360, (l, y + d, r, b))


def _box_cells(box):
    l, t, r, b = box
    # a cell strictly inside on one axis and on/inside the edge on the other: a wire through it
    # would cut the text (a text exactly one grid cell tall has no strictly-inside cell at all)
    e = 1e-6
    return [(cx, cy) for cx in range(math.ceil((l - e) / G), math.floor((r + e) / G) + 1)
            for cy in range(math.ceil((t - e) / G), math.floor((b + e) / G) + 1)
            if (l < cx * G < r and t - e <= cy * G <= b + e) or (t < cy * G < b and l - e <= cx * G <= r + e)]


def _label_cells(box):
    """Cells a label's text keeps: its box grown by just under half a step along the text, so two
    labels end to end can not overlap in between grid points. Across the text the box is kept as
    drawn: labels on neighbouring pins (2.54 mm apart) must both fit, and a label one step (1.27 mm)
    from another is caught by the box test in label_spot."""
    if box[2] - box[0] >= box[3] - box[1]:
        return _box_cells((box[0] - G / 2 + 0.01, box[1], box[2] + G / 2 - 0.01, box[3]))
    return _box_cells((box[0], box[1] - G / 2 + 0.01, box[2], box[3] + G / 2 - 0.01))


# ----------------------------------------------------------------------------- the sheet as a model
class _Model:
    """Grid occupancy plus connectivity of everything already on the sheet."""

    def __init__(self, sch: SC.Sch, by_name: bool = True):
        """by_name=False: only drawn connections count (wires, pins, junctions); labels and power
        symbols of the same name are not joined, so pins on one rail can still be wired together."""
        self.sch = sch
        self.uf = _UF()
        self.geo: set = set()           # cells no wire may touch (bodies, pin lines, sheet boxes)
        self.close: set = set()         # cells nearer to a reference or value than TEXT_GAP
        self.geo_edges: set = set()     # grid steps that would cross a drawn shape
        self.occ: dict = {}             # cell -> list of (kind, node, orient)
        self.pins: dict = {}            # 'R1.1' -> {'cell', 'out', 'node'}
        self.bounds = [10**9, 10**9, -10**9, -10**9]
        self.n = 0
        self.beside: dict = {}          # cell -> [(node, (x, y))] of the ends that stand beside the grid point they count at
        self.onto: dict = {}            # cell -> nodes that stand on it
        self.slant: list = []           # (node, a, b) of the wires that run beside the grid
        self.tips: set = set()          # ends of what was drawn since
        apart: set = set()              # pins KiCad joins to nothing, whatever touches them (type "no connect")
        tree = sch.tree
        attach: set = set()
        wires = []
        for w in S.find(tree, "wire"):
            real = [(float(p[1]), float(p[2])) for p in S.find(S.first(w, "pts"), "xy")]
            for u, v in zip(real, real[1:]):
                a, b = (_c(u[0]), _c(u[1])), (_c(v[0]), _c(v[1]))
                wires.append((a, b, u, v))
                attach |= {a, b}
        self._labels, where = [], []
        for kind, head in (("L", "label"), ("G", "global_label"), ("H", "hierarchical_label")):
            for lb in S.find(tree, head):
                at = S.first(lb, "at")
                cell = (_c(float(at[1])), _c(float(at[2])))
                self._labels.append((kind, str(lb[1]), cell))
                where.append((float(at[1]), float(at[2])))
                attach.add(cell)
        for j in S.find(tree, "junction"):
            at = S.first(j, "at")
            cell = (_c(float(at[1])), _c(float(at[2])))
            attach.add(cell)
            node = self._node("J")
            self._put(cell, "junc", node)
            self._stands(cell, node, float(at[1]), float(at[2]))
        for nc in S.find(tree, "no_connect"):
            at = S.first(nc, "at")
            self._put((_c(float(at[1])), _c(float(at[2]))), "nc", self._node("NC"))
        # symbols: bodies, pin lines, pin ends
        for _, _, t in sch.placed():
            info = SC._sym_summary(t)
            try:
                lib = sch.lib_symbol_tree(SC._lib_key(t))
            except KeyError:
                continue
            for box in _placed_shapes(sch, t, lib):
                self._block_box(box)
            libpins = {p["number"]: p for p in SC._lib_pins(lib, info["unit"])}
            for p in SC._pin_positions(sch, t):
                cell = (_c(p["x_mm"]), _c(p["y_mm"]))
                ox, oy = p["outward"]
                length = _c(libpins.get(S.ref_pin(p["pin"])[1], {}).get("length", 0))
                for k in range(1, length + 1):
                    self.geo.add((cell[0] - ox * k, cell[1] - oy * k))
                node = self._node("P")
                line = T.lead(p, libpins.get(S.ref_pin(p["pin"])[1], {}))
                if line and not (info["ref"] or "").startswith("#"):
                    for _, box in T.pin_texts(lib, line, S.ref_pin(p["pin"])[1], p["name"]):
                        self.geo.update(_box_cells(box))
                if (info["ref"] or "").startswith("#"):  # power symbol: a net by its value
                    if by_name and info["value"] != "PWR_FLAG":  # a flag marks a rail, it isn't one
                        self._called(node, "PWR", info["value"])
                else:
                    if (twin := self.pins.get(p["pin"])) and "no_connect" not in (p["type"], twin["type"]) \
                            and "?" not in S.ref_pin(p["pin"])[0]:
                        self.uf.union(node, twin["node"])       # one pin drawn twice, as a chip's heat pad on two sides
                    self.pins[p["pin"]] = {"cell": cell, "out": (ox, oy), "node": node, "name": p["name"], "type": p["type"]}
                    if p["type"] == "no_connect":
                        apart.add(node)
                    elif by_name and p["type"] == "power_in" and libpins.get(S.ref_pin(p["pin"])[1], {}).get("hidden"):
                        self._called(node, "PWR", p["name"])
                self._put(cell, "pin", node)
                self._stands(cell, node, p["x_mm"], p["y_mm"])
                attach.add(cell)
        # reference / value text: no wire runs through it
        d = TEXT_GAP - 0.01
        for box in text_boxes(sch):
            self.geo.update(_box_cells(box))
            self.close.update(_box_cells((box[0] - d, box[1] - d, box[2] + d, box[3] + d)))
        self.label_boxes = label_boxes(sch)     # to the hundredth: a cell is too coarse to tell a label just above another
        for box in self.label_boxes:
            self.geo.update(_label_cells(box))
        # sheets: box blocked, pins are connection points
        for sh in S.find(tree, "sheet"):
            at, size = S.first(sh, "at"), S.first(sh, "size")
            x0, y0 = _c(float(at[1])), _c(float(at[2]))
            x1, y1 = _c(float(at[1]) + float(size[1])), _c(float(at[2]) + float(size[2]))
            for cx in range(x0, x1 + 1):
                for cy in range(y0, y1 + 1):
                    self.geo.add((cx, cy))
            name = next((str(p[2]) for p in S.find(sh, "property") if p[1] in ("Sheetname", "Sheet name")), "")
            for sp in S.find(sh, "pin"):
                pat = S.first(sp, "at")
                cell = (_c(float(pat[1])), _c(float(pat[2])))
                node = self._node("SP")
                out = (-1, 0) if len(pat) > 3 and float(pat[3]) == 180 else (1, 0)
                self.pins[f"{name}.{sp[1]}"] = {"cell": cell, "out": out, "node": node}
                self._put(cell, "pin", node)
                self._stands(cell, node, float(pat[1]), float(pat[2]))
                attach.add(cell)
        for (kind, text, cell), real in zip(self._labels, where):
            node = self._node("LB")
            if by_name:
                self._called(node, kind, text)
            self._put(cell, "label", node)
            self._stands(cell, node, *real)
        runs = {}
        for a, b, u, v in wires:
            node = self._add_wire(a, b, attach)
            runs[node] = u, v
            beside = [self._stands(a, node, *u), self._stands(b, node, *v)]
            if any(beside):
                self.slant.append((node, u, v))
        # buses: never part of a wire net. A wire may cross one at right angles (no connection),
        # never run along it or end on it, exactly like another net's wire.
        for bus in S.find(tree, "bus"):
            pts = [(_c(float(p[1])), _c(float(p[2]))) for p in S.find(S.first(bus, "pts"), "xy")]
            for a, b in zip(pts, pts[1:]):
                self._add_wire(a, b, bus=True)
        # bus entries: both ends are connection points (the wire end joins a wire), so foreign to all
        for be in S.find(tree, "bus_entry"):
            at, size = S.first(be, "at"), S.first(be, "size")
            a = (_c(float(at[1])), _c(float(at[2])))
            b = (_c(float(at[1]) + float(size[1])), _c(float(at[2]) + float(size[2])))
            node = self._node("BE")
            for cell in (a, b):
                self._put(cell, "entry", node)
                attach.add(cell)
        slanting = {node for node, _, _ in self.slant}
        for cell, items in self.occ.items():  # everything with a connection point at one cell joins
            if cell in self.beside or slanting and any(n in slanting for _, n, _ in items):
                self._join_by_place(cell, [x for x in items if x[1] not in apart], runs)
                continue
            for kind, node, _ in items:
                if kind in ("bend", "bint", "entry") or node in apart:
                    continue
                if kind != "wint" or cell in attach:
                    self.uf.union(node, ("C", cell))
        self.geo -= {p["cell"] for p in self.pins.values()}  # a pin end is always reachable
        for cell in list(self.occ) + list(self.geo):
            self._grow(cell)
        self.tips.clear()

    def _join_by_place(self, cell, items, runs) -> None:
        """What joins at a cell where not everything is right on the grid point: what is at one place, and a wire that runs through it. The
        cell itself stands for all of it when that is one net, else for what is on the grid point."""
        here = (_mm(cell[0]), _mm(cell[1]))
        nodes = {n for _, n, _ in items}
        at = [(n, here) for n in self.onto.get(cell, ()) if n in nodes] + [(n, pt) for n, pt in self.beside.get(cell, ()) if n in nodes]
        for i, (n, pt) in enumerate(at):
            for n2, pt2 in at[:i]:
                if math.dist(pt, pt2) < 0.01:
                    self.uf.union(n, n2)
            for kind, w, _ in items:
                if (kind == "wint" or kind == "wend" and n[0] in ("LB", "J")) and on_segment(pt, *runs[w]):
                    self.uf.union(n, w)
        nets = {self.comp(n) for n, _ in at}
        for n, pt in at:
            if len(nets) == 1 or pt == here:
                self.uf.union(n, ("C", cell))

    def meets(self, cell, node) -> None:
        """node has come to this cell and joins what is there, save another net that stands beside the grid point."""
        beside = {n for n, _ in self.beside.get(cell, ())}
        self.uf.union(node, ("C", cell))
        for _, n, _ in self.occ.get(cell, []):
            if n not in beside or self.comp(n) == self.comp(node):
                self.uf.union(n, node)

    def _stands(self, cell, node, x: float, y: float) -> bool:
        """Notes whether what counts at this cell is on its grid point or beside it; True for beside."""
        if beside := abs(x - _mm(cell[0])) > 1e-3 or abs(y - _mm(cell[1])) > 1e-3:
            self.beside.setdefault(cell, []).append((node, (x, y)))
        else:
            self.onto.setdefault(cell, []).append(node)
        return beside

    def to_things(self) -> list[str]:
        """The wires (and dots) from the ends of what was drawn to what they join there, where that stands beside the grid: a part that
        another maker drew about its middle, a sheet on half steps. Without them a wire ends next to the pin."""
        out = []
        for cell in sorted(self.tips) if self.beside else ():
            comp, here = self.comp(("C", cell)), (_mm(cell[0]), _mm(cell[1]))
            if any(self.comp(n) == comp for n in self.onto.get(cell, ())):
                continue
            ends = sorted({pt for n, pt in self.beside.get(cell, ()) if self.comp(n) == comp})
            feet = [] if ends else [f for n, a, b in self.slant if self.comp(n) == comp and math.dist(f := _foot(here, a, b), here) < G][:1]
            for x, y in ends + feet:
                turns = [here, (x, here[1]), (x, y)]
                out += [SC._wire([a, b]) for a, b in zip(turns, turns[1:]) if math.dist(a, b) > 1e-3]
            out += [SC._junction_block(f) for f in feet]
        return out

    def _block_box(self, box, eps=1e-3):
        l, t, r, b = box
        x0, x1 = math.floor(l / G) - 1, math.ceil(r / G) + 1
        y0, y1 = math.floor(t / G) - 1, math.ceil(b / G) + 1
        for cx in range(x0, x1 + 1):
            for cy in range(y0, y1 + 1):
                X, Y = cx * G, cy * G
                if l - eps <= X <= r + eps and t - eps <= Y <= b + eps:
                    self.geo.add((cx, cy))
                if t - eps <= Y <= b + eps and l < X + G - eps and r > X + eps:   # step to (cx+1, cy)
                    self.geo_edges.add(((cx, cy), (cx + 1, cy)))
                if l - eps <= X <= r + eps and t < Y + G - eps and b > Y + eps:   # step to (cx, cy+1)
                    self.geo_edges.add(((cx, cy), (cx, cy + 1)))

    def label_clear(self, box) -> bool:
        """No label drawn so far reaches into this one's text box."""
        return not any(box[0] < b[2] and b[0] < box[2] and box[1] < b[3] and b[1] < box[3] for b in self.label_boxes)

    def add_label_box(self, box):
        self.label_boxes.append(box)
        self.geo.update(_label_cells(box))      # later wires keep off

    def _called(self, node, kind: str, name: str) -> None:
        """A name on a node: on one sheet KiCad joins what has one name, whichever kinds of label and supply symbol say it."""
        self.uf.union(node, (kind, name))
        self.uf.union(node, ("N", name))

    def _node(self, kind):
        self.n += 1
        return (kind, self.n)

    def _grow(self, cell):
        b = self.bounds
        b[0], b[1] = min(b[0], cell[0]), min(b[1], cell[1])
        b[2], b[3] = max(b[2], cell[0]), max(b[3], cell[1])

    def _put(self, cell, kind, node, orient=None):
        self.occ.setdefault(cell, []).append((kind, node, orient))

    def _add_wire(self, a, b, attach=None, bus=False):
        """Occupy the cells of a straight wire (or bus: kinds 'bend'/'bint', which take no part in
        wire connectivity: what taps a bus through an entry is still its own net)."""
        node = self._node("B" if bus else "W")
        if not bus:
            self.tips |= {a, b}
        end, mid = ("bend", "bint") if bus else ("wend", "wint")
        if a[0] != b[0] and a[1] != b[1]:  # diagonal: only its ends are known connection points
            self._put(a, end, node)
            self._put(b, end, node)
            return node
        dx, dy = (b[0] > a[0]) - (b[0] < a[0]), (b[1] > a[1]) - (b[1] < a[1])
        n = abs(b[0] - a[0]) + abs(b[1] - a[1])
        orient = "H" if dy == 0 else "V"
        for k in range(n + 1):
            cell = (a[0] + dx * k, a[1] + dy * k)
            self._put(cell, end if k in (0, n) else mid, node, orient)
        return node

    def drawn(self, a, b):
        """A wire from cell a, where it joins what is there, to b."""
        node = self._add_wire(a, b)
        for _, n, _ in self.occ.get(a, []):
            self.uf.union(n, ("C", a))
        self.uf.union(node, ("C", b))

    def comp(self, node):
        return self.uf.find(node)

    def comps_at(self, cell):
        return {self.comp(n) for _, n, _ in self.occ.get(cell, [])}


# ----------------------------------------------------------------------------- search
def _astar(m: _Model, src: dict, ok_comps: set, tree_comp, goals: set, goal_bbox, lim, crossings=True):
    """Cheapest path of cells from the source pin to any goal cell, or None. crossings=False: another
    net's wire is a wall, not a cost; 'rails': only a power rail's wire may be crossed."""
    rails = {m.comp(k) for k in m.uf.p if isinstance(k, tuple) and k and k[0] == "PWR"} if crossings == "rails" else ()
    sx, sy = src["cell"]
    gl, gt, gr, gb = goal_bbox
    x0, y0, x1, y1 = lim

    def h(x, y):
        return max(gl - x, 0, x - gr) + max(gt - y, 0, y - gb)

    def foreign(cell):
        items = m.occ.get(cell)     # most cells are empty, and this is asked for a dozen times a step
        return [(k, o) for k, n, o in items if m.comp(n) not in ok_comps] if items else ()

    front = getattr(m, "_front", None)
    if front is None:  # the two cells straight out of every pin: its own wire (or power symbol) goes there
        front = m._front = {}
        for pp in m.pins.values():
            for k in (1, 2):
                front.setdefault((pp["cell"][0] + pp["out"][0] * k, pp["cell"][1] + pp["out"][1] * k), []).append((pp["node"], k))

    start = (sx, sy, -1)
    best = {start: 0}
    prev = {}
    heap = [(h(sx, sy), 0, start, False)]
    expanded = 0
    while heap:
        f, g, st, is_goal = heapq.heappop(heap)
        if is_goal:
            path = [st]
            while st in prev:
                st = prev[st]
                path.append(st)
            return [(x, y) for x, y, _ in reversed(path)]
        if g > best.get(st, 1e18):
            continue
        expanded += 1
        if expanded > MAX_EXPAND:
            return None
        x, y, d = st
        here_foreign = foreign((x, y)) if d >= 0 else []
        for nd, (dx, dy) in enumerate(DIRS):
            if d >= 0 and nd == (d + 2) % 4:
                continue
            bend = d >= 0 and nd != d
            if bend and here_foreign:  # a corner on another net's wire would join it
                continue
            nx, ny = x + dx, y + dy
            if not (x0 <= nx <= x1 and y0 <= ny <= y1):
                continue
            cell = (nx, ny)
            if (min((x, y), cell), max((x, y), cell)) in m.geo_edges:
                continue
            cost = g + STEP + (BEND if bend else 0)
            if d < 0 and (dx, dy) != src["out"]:
                cost += SIDEWAYS
            fr = foreign(cell)
            comps = m.comps_at(cell)
            if cell in goals and not fr:
                pin_pen = 0
                for k, n, _ in m.occ.get(cell, []):
                    if k == "pin" and m.comp(n) == tree_comp:
                        tgt = next((p for p in m.pins.values() if p["cell"] == cell), None)
                        if tgt and (dx, dy) != (-tgt["out"][0], -tgt["out"][1]):
                            pin_pen = SIDEWAYS
                ns = (nx, ny, nd)
                prev[ns] = st
                heapq.heappush(heap, (cost + pin_pen, cost + pin_pen, ns, True))
                continue
            if cell in m.geo or tree_comp in comps:
                continue
            if fr:
                if not crossings or (crossings == "rails" and any(
                        m.comp(n) not in ok_comps and m.comp(n) not in rails for _, n, _ in m.occ.get(cell, []))):
                    continue
                orient = "H" if dy == 0 else "V"
                if any(k not in ("wint", "bint") or o == orient for k, o in fr):
                    continue
                cost += CROSS
                ax, ay = dy, dx  # along the crossed wire
                if any(k not in ("wint", "bint")
                       for j in (1, 2, -1, -2) for k, _ in foreign((nx + ax * j, ny + ay * j))):
                    cost += CROSS  # a crossing next to a branch or pin of that net reads as a joint
            if any((nx + ax, ny + ay) in m.geo or foreign((nx + ax, ny + ay)) for ax, ay in DIRS):
                cost += HUG
            if cell in m.close:
                cost += CLOSE
            near = [k for n, k in front.get(cell, ()) if m.comp(n) not in ok_comps]
            if 1 in near:  # right on another net's pin end: it would have no room for its own stub or label
                continue
            if near:
                cost += FRONT  # in front of another net's pin: leave its way out free
            mo = "H" if dy == 0 else "V"
            if any(k in ("wint", "wend") and o == mo for sx_, sy_ in ((dy, dx), (-dy, -dx))
                   for k, o in foreign((nx + sx_, ny + sy_))):
                cost += PAR  # running right alongside another net's wire: hard to tell apart
            ns = (nx, ny, nd)
            if cost < best.get(ns, 1e18):
                best[ns] = cost
                prev[ns] = st
                heapq.heappush(heap, (cost + h(nx, ny), cost, ns, False))
    return None


def _compress(cells):
    pts = [cells[0]]
    for i in range(1, len(cells) - 1):
        a, b, c = cells[i - 1], cells[i], cells[i + 1]
        if (b[0] - a[0], b[1] - a[1]) != (c[0] - b[0], c[1] - b[1]):
            pts.append(b)
    pts.append(cells[-1])
    return pts


# ----------------------------------------------------------------------------- validation
def _check_nets(nets, spaces: bool = False) -> dict:
    """spaces: names that somebody has given already may have them; no new one does."""
    if not isinstance(nets, dict) or not nets:
        raise ValueError("nets must be a non-empty object {net name: [pin, pin, ...]}, e.g. {'VOUT': ['R1.2', 'C1.1']}")
    seen: dict = {}
    for name, pins in nets.items():
        if not isinstance(name, str) or not _NAME_OK.fullmatch(name) or " " in name and not spaces:
            raise ValueError(f"Bad net name {name!r}: no quotes or spaces, and braces only as in ~{{RESET}} (others make a bus)")
        if not isinstance(pins, (list, tuple)) or not all(isinstance(p, str) and "." in p for p in pins):
            raise ValueError(f"Net {name}: pins must be a list like ['R1.1', 'U1.3']")
        if len(set(pins)) != len(pins):
            raise ValueError(f"Net {name} lists a pin twice: {pins}")
        if len(pins) < 2:
            raise ValueError(f"Net {name} needs at least two pins")
        for p in pins:
            if p in seen:
                raise ValueError(f"Pin {p} is in both {seen[p]} and {name}")
            seen[p] = name
    return nets


# ----------------------------------------------------------------------------- routing
def route_schematic(schematic_path: str, nets: dict, fallback: str = "label", label_kind: str = "local",
                    physical: bool = False, max_detour: float = 3.0,
                    max_length: float | None = None, crossings: bool = True, must_wire=(),
                    served_by=(), hop: float = SHORT_HOP, signal_hop: float = SIGNAL_HOP) -> dict:
    """physical=True: pins joined only by name (same power symbol or label) still get a wire.
    max_detour: a wire longer than max_detour x the straight (Manhattan) distance + 10 mm is not
    drawn; the pins get net labels instead (or are reported unrouted with fallback='none').
    Rip-up and reroute: when some connection can't be wired, the whole job is routed again with
    the failed nets first (a few rounds) and the result with the fewest labels wins (see crossings).
    max_length (mm): a wire longer than this becomes a pair of labels too (None: no limit).
    crossings=False: wires keep off other nets' wires. A connection with no other way round crosses
    only as a short hop: the whole wire at most `hop` mm (12.7; 0: never) over a power rail's wire,
    `signal_hop` mm (10.16) over any other;
    otherwise it gets its labels (or stays unrouted). must_wire / served_by: pins that must end up
    wired, not just named, to one of the served_by pins on their net (a capacitor's live side, and
    the chip, crystal and connector pins it is there for; a must_wire pin on a net with no served_by
    pin asks for nothing). On such a net a connection with no clear way waits until the net's other
    pins have had their turn; then, if the wire would give a must_wire pin its first served_by pin,
    it is drawn across whatever is in the way, max_detour aside (max_length still holds).
    The round that leaves the fewest must_wire pins unserved wins, then the fewest such forced
    crossings, then the fewest labels, then short hops.
    """
    nets = _check_nets(nets)
    if max_length is not None and (isinstance(max_length, bool) or not isinstance(max_length, (int, float))
                                   or not math.isfinite(max_length) or max_length <= 0):
        raise ValueError("max_length must be a positive number of mm or None")
    if fallback not in ("label", "none"):
        raise ValueError("fallback must be 'label' or 'none'")
    if label_kind not in ("local", "global"):
        raise ValueError("label_kind must be local or global")
    if isinstance(max_detour, bool) or not isinstance(max_detour, (int, float)) or not math.isfinite(max_detour) \
            or max_detour < 1:
        raise ValueError("max_detour must be a number >= 1")
    path = Path(schematic_path)
    if not path.exists():
        raise FileNotFoundError(f"No schematic at {schematic_path}")
    if path.is_dir():
        raise IsADirectoryError(f"{schematic_path} is a folder, not a .kicad_sch file")
    sch = SC.Sch(schematic_path)
    m = _Model(sch, by_name=not physical)
    for name, pins in nets.items():
        for p in pins:
            if p not in m.pins:
                SC._pin_xy(sch, p)  # raises a KeyError naming the part's real pins
                raise KeyError(f"No pin {p!r}")
            SC._joinable(p, m.pins[p])

    def hpwl(pins):
        cs = [m.pins[p]["cell"] for p in pins]
        return (max(c[0] for c in cs) - min(c[0] for c in cs)) + (max(c[1] for c in cs) - min(c[1] for c in cs))

    # nets surely too long for a wire (the straight distance alone is over max_length) take their labels
    # first, while there is room beside their pins; then the rest, short nets first
    sure = {n for n in nets if max_length is not None and len(nets[n]) == 2 and
            sum(abs(a - b) for a, b in zip(*(m.pins[p]["cell"] for p in nets[n]))) * G > max_length}
    order = sorted(nets, key=lambda n: (n not in sure, hpwl(nets[n]), n))
    text0 = sch.text
    best = None
    tried = set()
    for _ in range(4):
        if tuple(order) in tried:
            break
        tried.add(tuple(order))
        res = _route_pass(schematic_path, text0, nets, order, fallback, label_kind, physical, max_detour, max_length,
                          crossings, frozenset(must_wire), frozenset(served_by), hop, min(signal_hop, hop))
        out, blocks, failed, cost = res
        score = (out.pop("_floating"), out.pop("_forced"), len(failed), len(out.get("label_compromises", ())), out.pop("_hops"), cost)  # then labels with clear text
        if best is None or score < best[0]:
            best = (score, out, blocks)
        if not failed:
            break
        order = failed + [n for n in order if n not in failed]  # rip up: the losers route first
    _, out, blocks = best
    if blocks:
        sch = SC.Sch(schematic_path)
        for blk in blocks:
            sch.insert(blk)
        cut = set(out["unrouted"])
        checked(m, text0, sch, [set(ps) - cut for ps in nets.values()])
        sch.save()
    from .sch_project_more import _not_read
    return out | _not_read(SC.Sch(schematic_path))


def checked(m: _Model, before: str, sch, asked: list[set]) -> None:
    """Where something stands beside the grid, what was drawn is read again before it is kept: a ValueError when it joins other than asked."""
    if not m.beside:
        return
    from .nets_kept import joins, other_than
    from .sheet_nets import _sch_from_text
    if wrong := other_than(joins(_sch_from_text(sch.path, before)), joins(sch), asked):
        raise ValueError(f"this sheet is not drawn on the 1.27 mm grid, and the new wires would {wrong}; nothing was written. "
                         "Give the pins a name instead (label_pin), or put the sheet on the grid first (snap_schematic_to_grid)")


def _route_pass(schematic_path, text0, nets, order, fallback, label_kind, physical, max_detour, max_length=None,
                crossings=True, must_wire=frozenset(), served_by=frozenset(), hop=SHORT_HOP, signal_hop=SIGNAL_HOP):
    """One routing of every net in the given order on a fresh model. Returns (report, blocks,
    nets that needed a label or stayed unrouted, total cost)."""
    sch = SC.Sch(schematic_path)
    sch.text = text0
    m = _Model(sch, by_name=not physical)
    b = m.bounds
    lim = (max(b[0] - 12, 1), max(b[1] - 12, 1), b[2] + 12, b[3] + 12)
    slack = 10 / G
    out = {"nets": len(nets), "connections": 0, "wired": 0, "labelled": 0, "unrouted": [],
           "skipped_already_connected": [], "segments": [], "junctions": [], "why_labelled": {}, "_hops": 0, "_forced": 0, "_floating": 0}
    new_ends: set = set()
    blocks: list = []
    failed: list = []
    cost = 0
    for name in order:
        pins = nets[name]
        if len({m.comp(m.pins[p]["node"]) for p in pins}) == 1:
            out["skipped_already_connected"].append(name)
            continue
        cx = sum(m.pins[p]["cell"][0] for p in pins) / len(pins)
        cy = sum(m.pins[p]["cell"][1] for p in pins) / len(pins)
        first = min(pins, key=lambda p: abs(m.pins[p]["cell"][0] - cx) + abs(m.pins[p]["cell"][1] - cy))
        tree = m.comp(m.pins[first]["node"])
        # which of the net's pins are joined by wire (a label joins by name only): piece id per pin,
        # and per cell of the wires drawn here
        piece = {p: m.comp(m.pins[p]["node"]) for p in pins}
        owner = {m.pins[p]["cell"]: p for p in pins}
        waited: set = set()
        aside: set = set()      # fallback='none': pins no wire reached; they are tried among themselves afterwards

        # only where the net has a pin to serve it: a cap with none is nobody's decap
        musts = must_wire & set(pins) if served_by & set(pins) else frozenset()

        def group(pp):
            return {q for q in pins if piece[q] == piece[pp]}

        def needy(pp):  # a piece with a pin that must be wired and no pin it would be wired to yet
            return bool(group(pp) & musts) and not group(pp) & served_by

        def serves(a, b):  # joining a's piece to b's gives a must_wire pin the served_by pin it lacks
            return (needy(a) and bool(group(b) & served_by)) or (needy(b) and bool(group(a) & served_by))
        def draw(p, cells, hopped, left=()):
            nonlocal tree, cost, new_ends
            src = m.pins[p]
            pts = _compress(cells)
            cost += len(cells) - 1 + BEND * (len(pts) - 2)
            for a, c in zip(pts, pts[1:]):
                node = m._add_wire(a, c)
                m.uf.union(node, ("C", a))
                m.uf.union(node, ("C", c))
                m.uf.union(node, src["node"])
                blocks.append(SC._wire([(_mm(a[0]), _mm(a[1])), (_mm(c[0]), _mm(c[1]))]))
                out["segments"].append([[_mm(a[0]), _mm(a[1])], [_mm(c[0]), _mm(c[1])]])
                new_ends |= {a, c}
            m.uf.union(src["node"], tree)
            for cell in (pts[0], pts[-1]):  # the ends join whatever is there
                m.meets(cell, src["node"])
            tree = m.comp(tree)
            out["wired"] += 1
            if hopped:
                out[hopped] += 1
            far = owner.get(cells[-1])
            if far is None:
                far = min((q for q in pins if q not in left), key=lambda q: abs(
                    m.pins[q]["cell"][0] - cells[-1][0]) + abs(m.pins[q]["cell"][1] - cells[-1][1]))
            old, new = piece[p], piece[far]
            for q in pins:
                if piece[q] == old:
                    piece[q] = new
            for cell in cells:
                owner.setdefault(cell, far)

        while True:
            left = [p for p in pins if p not in aside and m.comp(m.pins[p]["node"]) != tree]
            if not left:
                rest = [p for p in pins if p in aside and m.comp(m.pins[p]["node"]) != tree]
                aside = set()
                if len({m.comp(m.pins[p]["node"]) for p in rest}) < 2:
                    break
                tree, pins, waited = m.comp(m.pins[rest[0]]["node"]), rest, set()
                continue
            goals = {c for c, items in m.occ.items() if any(m.comp(n) == tree for _, n, _ in items)}
            tree_pins = [m.pins[p]["cell"] for p in pins if p not in left]

            def dist(p):
                c = m.pins[p]["cell"]
                return min(abs(c[0] - t[0]) + abs(c[1] - t[1]) for t in tree_pins or list(goals))
            last_turn = all(q in waited for q in left)
            # on the last turn the pins whose wire would serve go first, whichever side the needy piece
            # is on (the pin's own, or one already in the tree): wired across, the rest of the net can
            # then reach them by a clear way instead of taking labels
            joined = [q for q in pins if q not in left]

            def helps(q):
                return needy(q) or (bool(group(q) & served_by) and any(needy(t) for t in joined))
            p = min([q for q in left if q not in waited] or left, key=lambda q: (not (last_turn and helps(q)), dist(q)))
            hopped = None
            src = m.pins[p]
            srcc = m.comp(src["node"])
            out["connections"] += 1
            gx = [c[0] for c in goals]
            gy = [c[1] for c in goals]
            d0 = min(abs(src["cell"][0] - g[0]) + abs(src["cell"][1] - g[1]) for g in goals)
            if max_length is not None and d0 * G > max_length:
                cells, why = None, f"{d0 * G:.1f} mm apart, over max_length"
            else:
                cells = _astar(m, src, {tree, srcc}, tree, goals, (min(gx), min(gy), max(gx), max(gy)), lim, crossings)
                why = ("no clear path" if crossings else "no path without crossing a wire") if not cells else None
                long = cells and (len(cells) - 1 > max_detour * d0 + slack or
                                  (max_length is not None and (len(cells) - 1) * G > max_length))
                box = (min(gx), min(gy), max(gx), max(gy))
                if (not cells or long) and not crossings and hop > 0:
                    # a short hop reads better than a pair of labels (shorter still over a signal than
                    # over a rail); a long run across others does not
                    over = _astar(m, src, {tree, srcc}, tree, goals, box, lim)
                    if not over or (len(over) - 1) * G > signal_hop + 0.01:
                        over = _astar(m, src, {tree, srcc}, tree, goals, box, lim, "rails")
                    if over and (len(over) - 1) * G <= hop + 0.01:
                        cells, why, long, hopped = over, None, False, "_hops"
                if (not cells or long) and not crossings and musts:
                    if not last_turn:
                        # the net's other pins first: one of them may reach the cap by a clear way, or
                        # the cap's piece may only form once they are wired
                        waited.add(p)
                        out["connections"] -= 1
                        continue
                    # aim at the piece that makes the wire serve: a needy pin goes for a served_by
                    # piece, a served_by pin for a needy one (the nearest cell of the tree may be neither)
                    aim = {c for c in goals if c in owner and serves(p, owner[c])}
                    over = _astar(m, src, {tree, srcc}, tree, aim, (min(c[0] for c in aim), min(c[1] for c in aim),
                                  max(c[0] for c in aim), max(c[1] for c in aim)), lim) if aim else None
                    if over:
                        cells, why, hopped = over, None, "_forced"
            if cells and len(cells) > 1:
                d = min(abs(src["cell"][0] - g[0]) + abs(src["cell"][1] - g[1]) for g in goals)
                # a long way round reads worse than a pair of labels; a cap's forced wire has no such
                # choice, so only max_length holds it
                detour = len(cells) - 1 > max_detour * d + slack and hopped != "_forced"
                too_long = max_length is not None and (len(cells) - 1) * G > max_length
                why = (f"detour {(len(cells) - 1) * G:.1f} mm for {d * G:.1f} mm" if detour
                       else f"{(len(cells) - 1) * G:.1f} mm, over max_length" if too_long else None)
                if detour or too_long:
                    cells = None
            if cells and len(cells) > 1:
                draw(p, cells, hopped, left)
            else:
                if name not in failed:
                    failed.append(name)
                if fallback == "label":
                    out["why_labelled"][name] = why or "no clear path"
                    _label(m, sch, name, label_kind, src, tree, blocks)
                    tree = m.comp(tree)
                    out["labelled"] += 1
                else:
                    if p not in out["unrouted"]:
                        out["unrouted"].append(p)
                    aside.add(p)
        pins = nets[name]
        out["_floating"] += sum(1 for q in musts if needy(q))
    # junctions where three or more things meet at a new wire end, or a wire ends mid-wire
    have = {c for c, items in m.occ.items() if any(k == "junc" for k, _, _ in items)}
    for cell in sorted(new_ends - have):
        items = m.occ.get(cell, [])
        deg = sum(1 for k, _, _ in items if k in ("wend", "pin")) + 2 * sum(1 for k, _, _ in items if k == "wint")
        if deg >= 3:
            blocks.append(f"(junction\n\t\t(at {S.fmt(_mm(cell[0]))} {S.fmt(_mm(cell[1]))})\n\t\t(diameter 0)\n"
                          f"\t\t(color 0 0 0 0)\n\t\t(uuid {S.q(SC._uuid())})\n\t)")
            out["junctions"].append([_mm(cell[0]), _mm(cell[1])])
    blocks += m.to_things()
    if getattr(m, "_label_issues", None):
        out["label_compromises"] = m._label_issues
    return out, blocks, failed, cost


def _free(m: _Model, cell) -> bool:
    return cell not in m.geo and cell not in m.occ


def _label(m: _Model, sch, name, kind, src, tree, blocks):
    """Join the source pin to the tree with a net label on each side (stub wire when there is room)."""
    lname = name
    k = "L" if kind == "local" else "G"
    srcc = m.comp(src["node"])
    # the net already carries a global / sheet label on one side: use that name on the other
    named = [(kk, t, m.comp(("C", c))) for kk, t, c in m._labels if kk in ("G", "H")
             and m.comp(("C", c)) in (tree, srcc)]
    if named:
        k, lname = named[0][0], named[0][1]
        kind = "global" if k == "G" else "hierarchical"
    else:
        i = 1
        while True:  # never reuse a label name that already belongs to some other net
            owner = m.comp((k, lname)) if (k, lname) in m.uf.p else None
            if owner in (None, tree, srcc):
                break
            i += 1
            lname = f"{name}_{i}"
    front1: dict = {}
    for q in m.pins.values():
        front1.setdefault((q["cell"][0] + q["out"][0], q["cell"][1] + q["out"][1]), []).append(q["node"])
    has = {side for kk, t, side in ((kk, t, m.comp(("C", c))) for kk, t, c in m._labels) if kk == k and t == lname}
    targets = [] if srcc in has else [src]
    if tree not in has:
        anchor = next((p for p in m.pins.values() if m.comp(p["node"]) == tree), None)
        if anchor:
            targets.append(anchor)
    head = {"local": "label", "global": "global_label"}.get(kind, "hierarchical_label")
    for p in targets:
        at = None
        # this pin first, then any other pin already joined to it; straight out, then the label
        # turned sideways at the stub's end
        comp = m.comp(p["node"])

        def ok(c, comp=comp):  # free, and not the cell right at another net's pin end (its way out)
            return _free(m, c) and all(m.comp(n) == comp for n in front1.get(c, ()))
        pins = [p] + [q for q in m.pins.values() if q is not p and m.comp(q["node"]) == comp]
        tries = [(q, j, None) for q in pins for j in (2, 3, 4, 1, 6, 8)]
        # the rows other nets' pins leave by (no-connects leave nothing): a text or a branch across one walls that pin in
        lanes = {(q["cell"][0] + q["out"][0] * i, q["cell"][1] + q["out"][1] * i)
                 for q in m.pins.values() if m.comp(q["node"]) != comp
                 and not any(kk == "nc" for kk, _, _ in m.occ.get(q["cell"], ())) for i in range(1, 9)}
        turned = [(q, j, d) for q in pins for j in (1, 2, 3) for d in DIRS
                  if d not in (tuple(q["out"]), (-q["out"][0], -q["out"][1]))]

        def shuts(q, j, d):
            end = (q["cell"][0] + q["out"][0] * j, q["cell"][1] + q["out"][1] * j)
            box = _label_box(head, lname, _mm(end[0]), _mm(end[1]), SC._DIR_ANGLE.get(d, 0))
            return any(c in lanes for c in _label_cells(box))
        # between the longer labels of its neighbours (a local label's text stands above its line, in their way): past them,
        # before it is turned across their rows
        tries += [t for t in turned if not shuts(*t)] + [(q, j, None) for q in pins for j in range(10, 25, 2)] + turned
        least = None
        for q, j, d in tries:
            qc, (ox, oy) = q["cell"], q["out"]
            a_ = SC._DIR_ANGLE.get(d or (ox, oy), 0)
            stub = [(qc[0] + ox * i, qc[1] + oy * i) for i in range(1, j + 1)]
            if not all(ok(c) for c in stub):
                continue
            end = stub[-1]
            box = _label_box(head, lname, _mm(end[0]), _mm(end[1]), a_)
            bad = sum(1 for c in _label_cells(box) if not ok(c)) + (not m.label_clear(box))
            if least is None or bad < least[0]:
                least = (bad, end, q, qc, a_)
            if bad == 0:
                break
        if least is None or least[0] > 0:  # walk out over free cells (bends allowed) to a clear spot
            from collections import deque
            found = None
            for q in pins:
                first = (q["cell"][0] + q["out"][0], q["cell"][1] + q["out"][1])
                if not ok(first):
                    continue
                prev_ = {first: q["cell"]}
                todo = deque([(first, tuple(q["out"]), 1)])
                while todo and not found:
                    c, d, n = todo.popleft()
                    path = [c]
                    while path[-1] in prev_:
                        path.append(prev_[path[-1]])
                    path_set = set(path)
                    for td in DIRS:
                        if td == (-d[0], -d[1]):
                            continue
                        a_ = SC._DIR_ANGLE.get(td, 0)
                        box = _label_box(head, lname, _mm(c[0]), _mm(c[1]), a_)
                        if n >= 2 and all(ok(t) and t not in path_set for t in _label_cells(box)) and m.label_clear(box):
                            found = (list(reversed(path)), a_)
                            break
                    if found or n >= 12:
                        continue
                    for nd in DIRS:
                        nc = (c[0] + nd[0], c[1] + nd[1])
                        if nd == (-d[0], -d[1]) or nc in prev_ or not ok(nc):
                            continue
                        prev_[nc] = c
                        todo.append((nc, nd, n + 1))
                if found:
                    break
            if found:
                cells_, ang = found
                at = cells_[-1]
                pts = _compress(cells_)
                for a1, b1 in zip(pts, pts[1:]):
                    node = m._add_wire(a1, b1)
                    m.uf.union(node, q["node"])
                    m.uf.union(node, ("C", a1))
                    m.uf.union(node, ("C", b1))
                    blocks.append(SC._wire([(_mm(a1[0]), _mm(a1[1])), (_mm(b1[0]), _mm(b1[1]))]))
                lnode = m._node("LB")
                m._put(at, "label", lnode)
                m._labels.append((k, lname, at))
                m.uf.union(lnode, ("C", at))
                m.uf.union(lnode, q["node"])
                m.uf.union(lnode, (k, lname))
                blocks.append(SC._label_block(kind, lname, _mm(at[0]), _mm(at[1]), ang))
                m.add_label_box(_label_box(head, lname, _mm(at[0]), _mm(at[1]), ang))
                continue
        if least is None or least[0] > 0:  # tap the net's own wire with a short branch instead
            wires = sorted((abs(c[0] - p["cell"][0]) + abs(c[1] - p["cell"][1]), c) for c, items in m.occ.items()
                           if any(k in ("wint", "wend") and m.comp(n) == comp for k, n, _ in items))
            hit = None
            for clear in (True, False):     # a spot clear of the other pins' rows first
                for _, w in wires[:40]:
                    for d in DIRS:
                        for j in (2, 3):
                            stub = [(w[0] + d[0] * i, w[1] + d[1] * i) for i in range(1, j + 1)]
                            if not all(ok(c) for c in stub):
                                continue
                            a_ = SC._DIR_ANGLE.get(d, 0)
                            box = _label_box(head, lname, _mm(stub[-1][0]), _mm(stub[-1][1]), a_)
                            text = _label_cells(box)
                            if all(ok(c) for c in text) and m.label_clear(box) and not (clear and lanes & (set(stub) | set(text))):
                                hit = (stub[-1], a_)
                                break
                        if hit:
                            break
                    if hit:
                        break
                if hit:
                    break
            if hit:
                at, ang = hit
                node = m._add_wire(w, at)
                m.uf.union(node, ("C", w))
                for _, n, _ in m.occ.get(w, []):
                    m.uf.union(node, n)
                blocks.append(SC._wire([(_mm(w[0]), _mm(w[1])), (_mm(at[0]), _mm(at[1]))]))
                here = m.occ.get(w, [])
                if any(kk == "wint" for kk, _, _ in here) or sum(1 for kk, _, _ in here if kk in ("wend", "pin")) >= 3:
                    blocks.append(SC._junction_block((_mm(w[0]), _mm(w[1]))))
                lnode = m._node("LB")
                m._put(at, "label", lnode)
                m._labels.append((k, lname, at))
                m.uf.union(lnode, ("C", at))
                m.uf.union(lnode, node)
                m.uf.union(lnode, (k, lname))
                blocks.append(SC._label_block(kind, lname, _mm(at[0]), _mm(at[1]), ang))
                m.add_label_box(_label_box(head, lname, _mm(at[0]), _mm(at[1]), ang))
            if at is not None:
                continue
        if least is not None and least[0] > 0 or least is None:
            m.__dict__.setdefault("_label_issues", []).append(
                f"{lname} at {p['cell'][0] * G:.2f},{p['cell'][1] * G:.2f}: "
                + ("no free stub, label on the pin" if least is None else f"{least[0]} text cell(s) covered"))
        if least is not None:  # clear text, else the spot where the least of it is covered
            _, at, p, cell, ang = least
        if at is None:  # no free stub anywhere: label on the pin itself
            cell = p["cell"]
            ang = SC._DIR_ANGLE.get(tuple(p["out"]), 0)
            at = cell
            m.tips.add(cell)
        else:
            node = m._add_wire(cell, at)
            m.uf.union(node, p["node"])
            blocks.append(SC._wire([(_mm(cell[0]), _mm(cell[1])), (_mm(at[0]), _mm(at[1]))]))
        lnode = m._node("LB")
        m._put(at, "label", lnode)
        m._labels.append((k, lname, at))
        m.uf.union(lnode, ("C", at))
        m.uf.union(lnode, p["node"])
        m.uf.union(lnode, (k, lname))
        blocks.append(SC._label_block(kind, lname, _mm(at[0]), _mm(at[1]), ang))
        m.add_label_box(_label_box(head, lname, _mm(at[0]), _mm(at[1]), ang))
    m.uf.union(src["node"], tree)


@mcp.tool()
def route_schematic_nets(schematic_path: str, nets: dict, fallback: str = "label", label_kind: str = "local",
                         max_detour: float = 3.0) -> dict:
    """Draw real wires for whole nets: {'VOUT': ['U1.1', 'R2.1', 'C3.1'], 'FB': ['R2.2', 'U1.2']}.
    Wires go around symbol bodies on the 1.27 mm grid (A* search, few bends, crossing other nets only
    at right angles with no junction), multi-pin nets grow as a tree with junctions, short nets first.
    Where no path exists the pin gets a net label instead (fallback='none' leaves it and reports it).
    A wire longer than max_detour x the straight distance + 10 mm becomes a pair of labels instead.
    Nets that can't be wired are ripped up and routed first in a new round (best round wins).
    Pins already connected are left alone, so it is safe to run again. Returns counts and segments."""
    return route_schematic(schematic_path, nets, fallback, label_kind, max_detour=max_detour)
