"""Copper check: follow every power net's DC current through the copper actually drawn and judge it.

The power tree comes from the stress check (stress._Tree: regulators, series links, the intent's
loads); the copper from the board: tracks and arcs (rho L / (w t), at the conductor's working
temperature: ambient_c_max + temp_rise_c), vias (barrel between the layers they join), pads (one
node; a through-hole pad joins its layers; pads whose copper overlaps are one conductor; a via
whose copper reaches a pad joins it), filled zones (rastered into square cells of sheet
resistance rho / t; a cell joins its neighbour only along copper; what joins what is read from the
fill as KiCad reads it: one outline is one piece, a track end or via joins the outline it lies in, a
pad the outlines its copper touches) and thermal spokes (rho gap / (w t) each, where the fill shows
a relief: a custom rule's zone_connection is seen in the fill, not read from the rules). Each net is
solved as a resistor network: the feed pad is the reference, every other pad that takes or gives current is an injection:
- a rail's source: a regulator's output pins (a buck: its inductor's rail end), a series link's
  downstream pad (fuse, ferrite, FET...), else copper.feeds / the one connector on the net;
- sinks: regulator inputs (their input current), links' upstream pads (the current they pass),
  loads (intent loads; {net: {ref: amps}} places them; a plain number is put, per check, at
  whichever consumer of the rail is worst for it: an even split would pass a board where one
  part draws the whole budget);
- ground: each load's current comes back at its ground pins (not what a power switch named in copper.feeds hands on), a linear regulator's iq at its GND,
  a buck's diode takes Iout (1 - D) and its IC Iin - Iout D; the feed's ground pin is the reference.
Checks: 'track_current', 'via_current', 'spoke_current' (IPC-2221 at temp_rise_c, outer / inner
constant by layer, for a long track; a via or a short thin stretch over it still passes where the
copper at its ends keeps it within that rise: copper_heat.py), 'ir_drop' (per load: rail drop from
its source + ground rise against its source's ground, each averaged over the part's pins, at most
drop_max x the rail's nominal),
'copper_open' (a pad that must pass current and is not joined to its feed), 'zone_fill' (a fill
that a refill would change: the copper checked is not the copper that would be made).
"""
from __future__ import annotations

import math
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
import pcbnew

from ..calc import calculators as CA
from ..app import find_net, load, mcp
from ..calc.copper_heat import MOST_OVER, rises

DT_DEFAULT = 10.0            # degC rise the copper may take from its own current (IPC-2221)
DT_MAX = 100.0
DROP_MAX = 0.02              # of the rail's nominal volts, lost in copper on the way to a load (rail + return)
VIA_PLATING_MM = 0.025       # barrel plating when nothing says (IPC-6012 class 2 average)
ZONE_MAX_CELLS = 60_000      # raster cells per net, all zone layers together
ZONE_PITCH_MIN_MM = 0.1      # finest raster pitch
PAD_GRID_MM = 5.0        # cell of the grid that finds the pads a via may sit in (a search aid, not a limit)
SLIT_MM = 1e-4               # intervals of a scanline closer than this are one (KiCad's zero-width fracture slits)
PROJECT_FILES = (".kicad_pro", ".kicad_dru")   # copied beside the board for the refill
FILL_TOL = 0.01
FILL_TIMEOUT_S = 600          # longest wait for the refill of the stale-fill check; past it, freshness is not known              # a zone whose filled area a refill changes by more than this is stale
BLOCK = 32                   # nodes that the solver takes out of a network at a time, at the least
PASSIVE_PREFIXES = ("R", "C", "L", "FB", "F", "D", "TP", "H", "MH", "JP", "NT", "Y", "X")
COPPER_KEYS = ("temp_rise_c", "drop_max", "feeds")
NOT_CHECKED = ["how warm a pour gets: its current is followed and its voltage drop counted, but a narrow way through it is not "
               "held to a current as a track is (needs names each supply net this leaves open)",
               "switching (AC) current paths and loop areas: DC averages only",
               "the resistance of zone necks narrower than about two raster cells: joined as KiCad's fill joins "
               "them, at the zone's minimum width (pitch and neck count per net in nets[])",
               "heating from neighbouring copper and parts (IPC-2221 is per conductor)",
               "current shared between a part's pins inside the part (pins are averaged)"]


# ----------------------------------------------------------------------------- intent
def parse_intent(it: dict, net, ref, num, dictv, only) -> dict:
    cu = dictv(it.get("copper", {}), "copper")
    only(cu, COPPER_KEYS, "copper")
    out = {}
    if "temp_rise_c" in cu:
        x = num(cu["temp_rise_c"], "copper.temp_rise_c")
        if not 0 < x <= DT_MAX:
            raise ValueError(f"copper.temp_rise_c: above 0 and at most {DT_MAX} C, got {x}")
        out["temp_rise_c"] = x
    if "drop_max" in cu:
        x = num(cu["drop_max"], "copper.drop_max")
        if not 0 < x < 1:
            raise ValueError(f"copper.drop_max: a fraction of the rail above 0 and below 1, got {x}")
        out["drop_max"] = x
    if "feeds" in cu:
        out["feeds"] = {net(n, "copper"): ref(r, "copper") for n, r in dictv(cu["feeds"], "copper.feeds").items()}
        for n, r in out["feeds"].items():
            if not isinstance(r, str):
                raise TypeError(f"copper.feeds[{n!r}]: a part reference, got {r!r}")
    return {"copper": out}


# ----------------------------------------------------------------------------- geometry helpers
def _mm(v) -> float:
    return v / 1e6


def _seg_dist(p, a, b):
    """(distance from p to segment ab, parameter t in [0, 1] of the nearest point)."""
    ax, ay = a
    dx, dy = b[0] - ax, b[1] - ay
    L2 = dx * dx + dy * dy
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / L2))
    return math.hypot(p[0] - ax - t * dx, p[1] - ay - t * dy), t


def _rings(polyset) -> list[np.ndarray]:
    out = []
    for i in range(polyset.OutlineCount()):
        chains = [polyset.COutline(i)] + [polyset.CHole(i, h) for h in range(polyset.HoleCount(i))]
        for ch in chains:
            n = ch.PointCount()
            if n >= 3:
                out.append(np.array([[ch.CPoint(k).x, ch.CPoint(k).y] for k in range(n)], dtype=float) / 1e6)
    return out


def _edges(rings) -> np.ndarray:
    """(E, 4) x1 y1 x2 y2 of every ring edge, in mm."""
    es = [np.hstack([r, np.roll(r, -1, axis=0)]) for r in rings]
    return np.vstack(es) if es else np.zeros((0, 4))


def _nm(rings) -> np.ndarray:
    """_edges in whole nanometres, as KiCad has them."""
    return np.rint(_edges(rings) * 1e6).astype(np.int64)


def _touch(one, other, P: np.ndarray, Q: np.ndarray) -> bool:
    """Whether two polygons have a point in common; P and Q are their edges (_nm). What one.Collide(other, 0) says, without
    cutting a whole pour into triangles for each pad."""
    near = Q[(np.maximum(Q[:, :2], Q[:, 2:]) >= P.reshape(-1, 2).min(0)).all(1)
             & (np.minimum(Q[:, :2], Q[:, 2:]) <= P.reshape(-1, 2).max(0)).all(1)]
    a, b, c, d = P[:, None, :2], P[:, None, 2:], near[None, :, :2], near[None, :, 2:]

    def side(p, q, r):          # of the line from p to q that r lies on
        return np.sign((q[..., 0] - p[..., 0]) * (r[..., 1] - p[..., 1]) - (q[..., 1] - p[..., 1]) * (r[..., 0] - p[..., 0]))
    cross = (side(a, b, c) * side(a, b, d) <= 0) & (side(c, d, a) * side(c, d, b) <= 0) \
        & ((np.minimum(a, b) <= np.maximum(c, d)) & (np.minimum(c, d) <= np.maximum(a, b))).all(-1)
    return bool(cross.any()) or any(q.Contains(pcbnew.VECTOR2I(*xy)) for q, E in ((other, P), (one, Q)) for xy in E[:1, :2].tolist())


def _crossings(E: np.ndarray, c: float, axis: int) -> np.ndarray:
    """Sorted positions where the line (y = c for axis 0, x = c for axis 1) crosses the edges."""
    if axis == 0:
        a1, b1, a2, b2 = E[:, 1], E[:, 0], E[:, 3], E[:, 2]   # crossing coordinate is x
    else:
        a1, b1, a2, b2 = E[:, 0], E[:, 1], E[:, 2], E[:, 3]
    m = (a1 <= c) != (a2 <= c)
    if not m.any():
        return np.zeros(0)
    t = (c - a1[m]) / (a2[m] - a1[m])
    return np.sort(b1[m] + t * (b2[m] - b1[m]))


def _interval_ids(E, lines, centers, axis):
    """For each line: interval id (>= 0) of each center along it, -1 outside copper. A filled
    polygon with holes is stored fractured, each hole joined to the outline by a zero-width slit:
    intervals that meet across one (gap <= SLIT_MM) are the same copper and share an id."""
    ids = np.full((len(lines), len(centers)), -1, dtype=np.int64)
    nxt = 0
    for i, c in enumerate(lines):
        xs = _crossings(E, c, axis)
        if len(xs) < 2:
            continue
        n = len(xs) // 2
        gaps = xs[2:2 * n:2] - xs[1:2 * n - 1:2]          # end of interval j to the start of j + 1
        grp = np.concatenate([[0], np.cumsum(gaps > SLIT_MM)])
        k = np.searchsorted(xs, centers, side="right")
        inn = (k % 2) == 1
        ids[i, inn] = nxt + grp[np.minimum(k[inn] // 2, n - 1)]
        nxt += n + 1
    return ids


# ----------------------------------------------------------------------------- the network
class _Net:
    """Nodes (union-find over ids), resistors and the elements they belong to."""

    def __init__(self):
        self.parent: dict = {}
        self.res: list = []          # (u, v, ohm, element index or -1)
        self.elements: list = []     # {"check", "item", "layer", "at", "limit", "unit"}
        self.cells: list = []        # per zone layer: {"layer", "x0", "y0", "p", "mask idx -> node", "rs"}
        self._n = 0

    def node(self) -> int:
        self._n += 1
        self.parent[self._n] = self._n
        return self._n

    def find(self, x):
        p = self.parent
        while p[x] != x:
            p[x] = p[p[x]]
            x = p[x]
        return x

    def tie(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[ra] = rb

    def add(self, u, v, ohm, element=None):
        if element is not None:
            self.elements.append(element)
            idx = len(self.elements) - 1
        else:
            idx = -1
        if ohm <= 0:
            self.tie(u, v)
        else:
            self.res.append((u, v, ohm, idx))
        return idx


class _Copper:
    def __init__(self, board, net: str, T: float, dT: float, stack: list):
        bn = find_net(board, net)          # the netlist's VSUPPLY is the board's /VSUPPLY
        self.b, self.net, self.T, self.dT = board, (bn.GetNetname() if bn else net), T, dT
        self.rho = CA.RHO_CU * (1 + CA.ALPHA_CU * (T - 20))
        self.N = _Net()
        self.stack = stack
        self.t = {s["name"]: s["thickness_mm"] for s in stack if s["type"] == "copper"}
        self.order = [s["name"] for s in stack if s["type"] == "copper"]
        self.pads: dict = {}          # (ref, pad number) -> [node]
        self.pad_objs: list = []      # (ref, number, pad, node, layers)
        self.pitch = None
        self.spokes = 0
        self.necks = 0
        self.problems: list = []

    def lname(self, lid):
        return self.b.GetLayerName(lid)

    def k_layer(self, name):
        return "external" if name in ("F.Cu", "B.Cu") else "internal"

    def ipc(self, w, layer):
        return CA.ipc2221_current_a(w * self.t[layer] / CA.MIL ** 2, self.dT, self.k_layer(layer))

    def _tie_overlapping_pads(self):
        """Pads whose copper overlaps or touches on a shared layer are one conductor (a split
        exposed pad: one big pad and small ones over it). Pads that only share a number are not."""
        items = []
        for ref, num, pad, n, layers, _ in self.pad_objs:
            bb = pad.GetBoundingBox()
            items.append((bb.GetLeft(), bb.GetRight(), bb.GetTop(), bb.GetBottom(), pad, n, layers))
        items.sort(key=lambda it: it[0])
        polys: dict = {}

        def poly(pad, layer):
            k = (id(pad), layer)
            if k not in polys:
                polys[k] = pad.GetEffectivePolygon(self.b.GetLayerID(layer), pcbnew.ERROR_INSIDE)
            return polys[k]

        for i, (l0, r0, t0, b0, pad0, n0, lay0) in enumerate(items):
            for l1, r1, t1, b1, pad1, n1, lay1 in items[i + 1:]:
                if l1 > r0:
                    break
                if t1 > b0 or b1 < t0 or self.N.find(n0) == self.N.find(n1):
                    continue
                for layer in set(lay0) & set(lay1):
                    if poly(pad0, layer).Collide(poly(pad1, layer), 0):
                        self.N.tie(n0, n1)
                        break

    def _vias_in_pads(self, vias, vnode):
        """A via whose copper reaches a pad on a layer both have is joined to it there (thermal vias
        under an exposed pad, via-in-pad): no track end needs to sit on either."""
        grid: dict = {}
        for ref, num, pad, pn, layers, c in self.pad_objs:
            bb = pad.GetBoundingBox()
            for i in range(math.floor(_mm(bb.GetLeft()) / PAD_GRID_MM), math.floor(_mm(bb.GetRight()) / PAD_GRID_MM) + 1):
                for j in range(math.floor(_mm(bb.GetTop()) / PAD_GRID_MM), math.floor(_mm(bb.GetBottom()) / PAD_GRID_MM) + 1):
                    grid.setdefault((i, j), []).append((pad, pn, layers))
        for v in vias:
            (x, y), r = v["at"], v["r"]
            cand = {id(c[0]): c for i in range(math.floor((x - r) / PAD_GRID_MM), math.floor((x + r) / PAD_GRID_MM) + 1)
                    for j in range(math.floor((y - r) / PAD_GRID_MM), math.floor((y + r) / PAD_GRID_MM) + 1)
                    for c in grid.get((i, j), [])}
            at = pcbnew.VECTOR2I(round(x * 1e6), round(y * 1e6))
            for pad, pn, layers in cand.values():
                shared = [l for l in v["layers"] if l in layers]
                if shared and pad.HitTest(at, round(v["r"] * 1e6)):
                    for layer in shared:
                        self.N.tie(pn, vnode(v, layer))

    def build(self):
        b, N, net = self.b, self.N, self.net
        cu_layers = set(self.order)
        # pads
        for fp in b.GetFootprints():
            ref = fp.GetReference()
            for pad in fp.Pads():
                if pad.GetNetname() != net:
                    continue
                layers = [self.lname(l) for l in pad.GetLayerSet().CuStack() if self.lname(l) in cu_layers]
                if not layers:
                    continue
                n = N.node()
                self.pads.setdefault((ref, str(pad.GetNumber())), []).append(n)
                p = pad.GetPosition()
                self.pad_objs.append((ref, str(pad.GetNumber()), pad, n, layers, (_mm(p.x), _mm(p.y))))
        self._tie_overlapping_pads()
        # tracks, arcs, vias
        segs, vias = [], []
        for t in b.GetTracks():
            if t.GetNetname() != net:
                continue
            if t.GetClass() == "PCB_VIA":
                p = t.GetPosition()
                lay = [self.lname(l) for l in t.GetLayerSet().CuStack() if self.lname(l) in cu_layers]
                vias.append({"at": (_mm(p.x), _mm(p.y)), "r": _via_width(t) / 2, "drill": _mm(t.GetDrillValue()), "layers": lay,
                             "nodes": {}, "uuid": t.m_Uuid.AsString()})
                continue
            s, e = t.GetStart(), t.GetEnd()
            L = None
            if t.GetClass() == "PCB_ARC":
                L = _mm(t.GetRadius()) * abs(t.GetAngle().AsRadians())
            segs.append({"a": (_mm(s.x), _mm(s.y)), "b": (_mm(e.x), _mm(e.y)), "w": _mm(t.GetWidth()),
                         "layer": self.lname(t.GetLayer()), "arc_len": L, "mid": (_mm(t.GetMid().x), _mm(t.GetMid().y)) if L else None, "uuid": t.m_Uuid.AsString(), "cuts": []})
        pts: dict = {}

        def pnode(layer, xy):
            k = (layer, round(xy[0] * 1e6), round(xy[1] * 1e6))
            if k not in pts:
                pts[k] = N.node()
            return pts[k]

        def vnode(v, layer):
            if layer not in v["nodes"]:
                v["nodes"][layer] = N.node()
            return v["nodes"][layer]
        # contacts of track ends and of pad / via centres lying on a track
        for i, s in enumerate(segs):
            for end in (s["a"], s["b"]):
                me = pnode(s["layer"], end)
                for ref, num, pad, pn, layers, c in self.pad_objs:
                    if s["layer"] in layers and pad.HitTest(pcbnew.VECTOR2I(round(end[0] * 1e6), round(end[1] * 1e6)), 0):
                        N.tie(me, pn)
                for v in vias:
                    if s["layer"] in v["layers"] and math.dist(end, v["at"]) <= v["r"] + 1e-6:
                        N.tie(me, vnode(v, s["layer"]))
                for j, o in enumerate(segs):
                    if j == i or o["layer"] != s["layer"] or o["arc_len"] is not None:
                        continue
                    d, tt = _seg_dist(end, o["a"], o["b"])
                    if d > o["w"] / 2 + 1e-6:
                        continue
                    if math.dist(end, o["a"]) <= o["w"] / 2 + 1e-6:
                        N.tie(me, pnode(o["layer"], o["a"]))
                    elif math.dist(end, o["b"]) <= o["w"] / 2 + 1e-6:
                        N.tie(me, pnode(o["layer"], o["b"]))
                    else:
                        o["cuts"].append((tt, me))
            if s["arc_len"] is None:
                for ref, num, pad, pn, layers, c in self.pad_objs:
                    if s["layer"] in layers:
                        d, tt = _seg_dist(c, s["a"], s["b"])
                        if d <= s["w"] / 2 + 1e-6 and 0 < tt < 1:
                            s["cuts"].append((tt, pn))
                for v in vias:
                    if s["layer"] in v["layers"]:
                        d, tt = _seg_dist(v["at"], s["a"], s["b"])
                        if d <= s["w"] / 2 + 1e-6 and 0 < tt < 1:
                            s["cuts"].append((tt, vnode(v, s["layer"])))
        self._vias_in_pads(vias, vnode)
        self.segs, self.vias, self.pnode, self.vnode = segs, vias, pnode, vnode
        # zones: raster, ties, spokes
        self._zones()
        # resistors: tracks (split at their cuts), vias (between the layers something joins)
        laid: dict = {}

        def same_copper(lay, u, v, mid, w):
            """A track over another between the same two points is no more copper: drawn twice, it counts once. Widest first."""
            k = (lay, *sorted((N.find(u), N.find(v))))
            if any(math.dist(mid, m) <= w / 2 for m in laid.get(k, ())):
                return True
            laid.setdefault(k, []).append(mid)
            return False
        for s in sorted(segs, key=lambda s: -s["w"]):
            lay, w = s["layer"], s["w"]
            lim = self.ipc(w, lay)
            el = {"check": "track_current", "item": f"track {s['uuid'][:8]}", "layer": lay, "w": w, "t": self.t[lay],
                  "at": [round((s["a"][0] + s["b"][0]) / 2, 3), round((s["a"][1] + s["b"][1]) / 2, 3)],
                  "limit": lim, "unit": "A",
                  "formula": f"IPC-2221 {self.k_layer(lay)}: {w:g} mm x {self.t[lay]:g} mm at +{self.dT:g} C"}
            if s["arc_len"] is not None:
                if same_copper(lay, pnode(lay, s["a"]), pnode(lay, s["b"]), s["mid"], w):
                    continue
                N.add(pnode(lay, s["a"]), pnode(lay, s["b"]), self.rho * s["arc_len"] * 1e-3 / (w * 1e-3 * self.t[lay] * 1e-3), el)
                continue
            L = math.dist(s["a"], s["b"])
            stops = [(0.0, pnode(lay, s["a"]))] + sorted(s["cuts"], key=lambda c: c[0]) + [(1.0, pnode(lay, s["b"]))]
            idx = None
            for (t0, n0), (t1, n1) in zip(stops, stops[1:]):
                r = self.rho * (t1 - t0) * L * 1e-3 / (w * 1e-3 * self.t[lay] * 1e-3)
                if r > 0 and same_copper(lay, n0, n1, [a + (z - a) * (t0 + t1) / 2 for a, z in zip(s["a"], s["b"])], w):
                    continue
                if idx is None:
                    idx = N.add(n0, n1, r, el)
                else:
                    N.res.append((n0, n1, r, idx)) if r > 0 else N.tie(n0, n1)
        z_of = {}
        acc = 0.0
        for s in self.stack:
            z_of[s["name"]] = acc
            acc += s["thickness_mm"]
        for v in vias:
            used = [l for l in self.order if l in v["nodes"]]
            if len(used) < 2:
                continue
            area = CA.via_barrel_area_mm2(v["drill"], VIA_PLATING_MM) if v["drill"] > 2 * VIA_PLATING_MM else None
            if area is None:
                continue
            el = {"check": "via_current", "item": f"via {v['uuid'][:8]}", "layer": f"{used[0]}-{used[-1]}",
                  "at": [round(v["at"][0], 3), round(v["at"][1], 3)],
                  "limit": CA.via_current_a(v["drill"], VIA_PLATING_MM, self.dT), "unit": "A",
                  "formula": f"IPC-2221 barrel: drill {v['drill']:g} mm, plating {VIA_PLATING_MM} mm at +{self.dT:g} C"}
            idx = None
            for la, lb in zip(used, used[1:]):
                h = z_of[lb] - (z_of[la] + self.t[la])
                r = self.rho * h * 1e-3 / (area * 1e-6)
                if idx is None:
                    idx = N.add(v["nodes"][la], v["nodes"][lb], r, el)
                else:
                    N.res.append((v["nodes"][la], v["nodes"][lb], r, idx))
        # a through-hole pad joins its layers: already one node

    # ------------------------------------------------------------------ zones
    def _zones(self):
        """Each filled zone layer is rastered for its resistance. Which copper joins which is taken
        from the fill itself, as KiCad's connectivity takes it: each outline of a fill is one piece of
        copper (cells of one outline that the raster left apart are joined across the neck), an item
        joins the outline its anchor lies in, a pad the outlines its copper touches."""
        b, N = self.b, self.N
        layers: dict = {}
        for z in b.Zones():
            if z.GetIsRuleArea() or z.GetNetname() != self.net:
                continue
            for lid in z.GetLayerSet().CuStack():
                name = self.lname(lid)
                if name not in self.t or not z.HasFilledPolysForLayer(lid):
                    continue
                ps = z.GetFilledPolysList(lid)
                outs = [pcbnew.SHAPE_POLY_SET(ps.COutline(i)) for i in range(ps.OutlineCount())]
                own = [_rings(o) for o in outs]
                rings = _rings(ps) if any(ps.HoleCount(i) for i in range(len(outs))) else [r for o in own for r in o]
                if rings:
                    layers.setdefault(name, []).append((z, _edges(rings), ps.Area() / 1e12, [(o, _nm(r)) for o, r in zip(outs, own)]))
        if not layers:
            return
        area = sum(zz[2] for zs in layers.values() for zz in zs)
        p = max(ZONE_PITCH_MIN_MM, math.sqrt(area / ZONE_MAX_CELLS))
        self.pitch = p
        for name, zs in layers.items():
            E = np.vstack([zz[1] for zz in zs])
            x0, y0 = E[:, [0, 2]].min() - p, E[:, [1, 3]].min() - p
            x1, y1 = E[:, [0, 2]].max() + p, E[:, [1, 3]].max() + p
            nc, nr = int(math.ceil((x1 - x0) / p)), int(math.ceil((y1 - y0) / p))
            xc = x0 + (np.arange(nc) + 0.5) * p
            yc = y0 + (np.arange(nr) + 0.5) * p
            mask = np.zeros((nr, nc), bool)
            hlink = np.zeros((nr, nc - 1), bool)
            vlink = np.zeros((nr - 1, nc), bool)
            for _, Ez, _, _ in zs:      # each zone on its own (even-odd), then together
                rid = _interval_ids(Ez, yc, xc, 0)
                cid = _interval_ids(Ez, xc, yc, 1).T
                m = (rid >= 0) & (cid >= 0)
                mask |= m
                hlink |= m[:, :-1] & m[:, 1:] & (rid[:, :-1] == rid[:, 1:])
                vlink |= m[:-1, :] & m[1:, :] & (cid[:-1, :] == cid[1:, :])
            ids = np.full((nr, nc), -1, dtype=np.int64)
            rr, cc = np.nonzero(mask)
            for r, c_ in zip(rr.tolist(), cc.tolist()):
                ids[r, c_] = N.node()
            rs = self.rho / (self.t[name] * 1e-3)       # ohm per square
            outs = [(z, o, o.BBox(), edges) for z, _, _, os_ in zs for o, edges in os_]
            grid = {"layer": name, "ids": ids, "xc": xc, "yc": yc, "p": p, "rs": rs, "outs": outs,
                    "onode": {}, "ocells": {}}
            self.N.cells.append(grid)
            a = ids[:, :-1][hlink]
            bq = ids[:, 1:][hlink]
            N.res.extend((int(u), int(v), rs, -2) for u, v in zip(a.tolist(), bq.tolist()))
            a = ids[:-1, :][vlink]
            bq = ids[1:, :][vlink]
            N.res.extend((int(u), int(v), rs, -3) for u, v in zip(a.tolist(), bq.tolist()))
            self._outlines(grid, mask, hlink, vlink)
            # tracks and vias on this layer: joined to the outline their anchor lies in
            for s in self.segs:
                if s["layer"] == name:
                    for end in (s["a"], s["b"]):
                        self._join_point(grid, self.pnode(name, end), end)
            for v in self.vias:
                if name in v["layers"]:
                    self._join_point(grid, self.vnode(v, name), v["at"])
            # pads: joined to the outlines their copper touches, solid or through thermal spokes
            lid = b.GetLayerID(name)
            for ref, num, pad, pn, players, c in self.pad_objs:
                if name not in players:
                    continue
                poly = pad.GetEffectivePolygon(lid, pcbnew.ERROR_INSIDE)
                pbb = pad.GetBoundingBox()
                shape = _nm(_rings(poly))
                touched = [k for k, (_, o, bb, edges) in enumerate(outs) if bb.Intersects(pbb) and _touch(poly, o, shape, edges)]
                if not touched:
                    continue
                zone = outs[touched[0]][0]
                conn = _connection(pad, zone)
                ws = _mm(_spoke_width(pad, zone))
                solid = self._solid_in_fill(grid, pad, c, ws)
                if solid is not None:          # the fill shows what KiCad made (custom rules included)
                    conn = "full" if solid else "thermal"
                elif conn == "none":           # asked for none, yet the fill touches it
                    conn = "full"
                if conn == "thermal":
                    self._spokes(grid, ref, num, pad, pn, zone, ws)
                    continue
                hit = set()
                r0, r1 = _rows(yc, _mm(pbb.GetTop()), _mm(pbb.GetBottom()))
                c0, c1 = _rows(xc, _mm(pbb.GetLeft()), _mm(pbb.GetRight()))
                for r in range(r0, r1):
                    for cc_ in range(c0, c1):
                        if ids[r, cc_] >= 0 and pad.HitTest(pcbnew.VECTOR2I(round(xc[cc_] * 1e6), round(yc[r] * 1e6)), 0):
                            N.tie(pn, int(ids[r, cc_]))
                            hit.add(int(grid["out"][r, cc_]))
                for k in touched:
                    if grid["canon"][k] not in hit:
                        N.tie(pn, self._outline_node(grid, grid["canon"][k], c))

    def _outlines(self, grid, mask, hlink, vlink):
        """Map each raster cell to its fill outline (outlines of two zones that touch are one), and
        join the cells of one outline that the raster left in pieces: a neck narrower than about
        two cells, or one at an angle. The join is the zone's minimum width over the gap."""
        ids, xc, yc, outs, N = grid["ids"], grid["xc"], grid["yc"], grid["outs"], self.N
        canon = list(range(len(outs)))

        def cf(k):
            while canon[k] != k:
                k = canon[k]
            return k
        for i in range(len(outs)):
            for j in range(i + 1, len(outs)):
                if outs[i][0] is not outs[j][0] and outs[i][2].Intersects(outs[j][2]) and _touch(outs[i][1], outs[j][1], outs[i][3], outs[j][3]):
                    canon[cf(j)] = cf(i)
        grid["canon"] = [cf(k) for k in range(len(outs))]
        root = _components(mask, hlink, vlink)
        reps = np.unique(root[mask])
        k_of = np.array([k if (k := self._outline_at(grid, (xc[rep % mask.shape[1]], yc[rep // mask.shape[1]])))
                         is not None else -1 for rep in reps.tolist()], dtype=np.int64)
        out_of = np.full(mask.shape, -1, dtype=np.int64)
        out_of[mask] = k_of[np.searchsorted(reps, root[mask])]
        grid["out"] = out_of
        minw = {k: _mm(outs[k][0].GetMinThickness()) for k in range(len(outs))}
        for k in set(grid["canon"]):
            parts = [rep for rep in reps.tolist() if out_of.ravel()[rep] == k]
            if len(parts) < 2:
                continue
            pts = {rep: np.argwhere(root == rep) for rep in parts}
            parts.sort(key=lambda rep: -len(pts[rep]))
            done = pts[parts[0]]
            for rep in parts[1:]:
                mine = pts[rep]
                best = None
                for chunk in range(0, len(mine), 256):
                    m = mine[chunk:chunk + 256]
                    d2 = (xc[m[:, 1]][:, None] - xc[done[:, 1]][None, :]) ** 2 + (yc[m[:, 0]][:, None] - yc[done[:, 0]][None, :]) ** 2
                    i, j = np.unravel_index(int(np.argmin(d2)), d2.shape)
                    if best is None or d2[i, j] < best[0]:
                        best = (d2[i, j], m[i], done[j])
                d = math.sqrt(best[0])
                N.res.append((int(ids[tuple(best[1])]), int(ids[tuple(best[2])]), grid["rs"] * d / max(minw[k], 1e-3), -4))
                self.necks += 1
                done = np.vstack([done, mine])

    def _outline_at(self, grid, xy):
        """The (merged) outline of the fill that holds the point, or None."""
        P = pcbnew.VECTOR2I(round(xy[0] * 1e6), round(xy[1] * 1e6))
        for k, (_, o, bb, _) in enumerate(grid["outs"]):
            if bb.Contains(P) and o.Contains(P):
                return grid["canon"][k]
        return None

    def _outline_node(self, grid, k, xy):
        """The node of outline k nearest the point: its nearest cell, else (an outline too small for
        any cell) one node for the whole outline."""
        cells = grid["ocells"].get(k)
        if cells is None:
            cells = grid["ocells"][k] = np.argwhere(grid["out"] == k)
        if not len(cells):
            if k not in grid["onode"]:
                grid["onode"][k] = self.N.node()
            return grid["onode"][k]
        d2 = (grid["xc"][cells[:, 1]] - xy[0]) ** 2 + (grid["yc"][cells[:, 0]] - xy[1]) ** 2
        return int(grid["ids"][tuple(cells[int(np.argmin(d2))])])

    def _join_point(self, grid, node, xy):
        k = self._outline_at(grid, xy)
        if k is not None:
            self.N.tie(node, self._outline_node(grid, k, xy))

    def _solid_in_fill(self, grid, pad, c, ws):
        """Whether the fill covers the pad's copper away from where thermal spokes would run: the
        connection KiCad made, whatever set it (a custom rule's zone_connection is not readable
        from pcbnew). None when the pad is too small beside its spokes to tell."""
        hole = _mm(max(pad.GetDrillSize().x, pad.GetDrillSize().y)) / 2 if pad.HasHole() else 0.0
        a0 = pad.GetOrientation().AsDegrees() + _spoke_angle(pad) + 45
        told = False
        for k in range(4):
            a = math.radians(a0 + 90 * k)
            d = (math.cos(a), -math.sin(a))
            r0 = max(ws / math.sqrt(2), hole)
            edge = _pad_edge(pad, c, d, grid["p"])
            if edge <= r0 + 0.02:
                continue
            told = True
            r = (r0 + edge) / 2
            if self._outline_at(grid, (c[0] + d[0] * r, c[1] + d[1] * r)) is not None:
                return True
        return False if told else None

    def _spokes(self, grid, ref, num, pad, pn, zone, ws):
        name, p = grid["layer"], grid["p"]
        gap = _mm(_thermal_gap(pad, zone))
        c = (_mm(pad.GetPosition().x), _mm(pad.GetPosition().y))
        ang0 = pad.GetOrientation().AsDegrees() + _spoke_angle(pad)
        for k in range(4):
            a = math.radians(ang0 + 90 * k)
            d = (math.cos(a), -math.sin(a))
            edge = _pad_edge(pad, c, d, p)
            mid = (c[0] + d[0] * (edge + gap / 2), c[1] + d[1] * (edge + gap / 2))
            out = (c[0] + d[0] * (edge + gap + p), c[1] + d[1] * (edge + gap + p))
            o = self._outline_at(grid, mid)
            if o is None:
                continue
            self.spokes += 1
            el = {"check": "spoke_current", "item": f"spoke {ref}.{num} #{k}", "layer": name,
                  "at": [round(mid[0], 3), round(mid[1], 3)], "limit": self.ipc(ws, name), "unit": "A",
                  "formula": f"IPC-2221 {self.k_layer(name)}: spoke {ws:g} mm x {self.t[name]:g} mm at +{self.dT:g} C"}
            self.N.add(pn, self._outline_node(grid, o, out), self.rho * gap * 1e-3 / (ws * 1e-3 * self.t[name] * 1e-3), el)


def _components(mask, hlink, vlink) -> np.ndarray:
    """Connected pieces of the raster (cells joined by links): per cell the flat index of its piece's
    smallest cell, -1 outside copper."""
    nr, nc = mask.shape
    idx = np.arange(nr * nc).reshape(nr, nc)
    a = np.concatenate([idx[:, :-1][hlink], idx[:-1, :][vlink]])
    b = np.concatenate([idx[:, 1:][hlink], idx[1:, :][vlink]])
    par = idx.ravel().copy()
    while True:
        pa, pb = par[a], par[b]
        if (pa == pb).all():
            break
        np.minimum.at(par, np.maximum(pa, pb), np.minimum(pa, pb))
        while True:
            nxt = par[par]
            if (nxt == par).all():
                break
            par = nxt
    out = par.reshape(nr, nc)
    out[~mask] = -1
    return out


def _rows(centers, lo, hi):
    return int(np.searchsorted(centers, lo)), int(np.searchsorted(centers, hi, side="right"))


def _via_width(via) -> float:
    try:
        return _mm(via.GetWidth(pcbnew.F_Cu))
    except TypeError:
        return _mm(via.GetWidth())


_CONN = {pcbnew.ZONE_CONNECTION_FULL: "full", pcbnew.ZONE_CONNECTION_THERMAL: "thermal",
         pcbnew.ZONE_CONNECTION_NONE: "none", pcbnew.ZONE_CONNECTION_THT_THERMAL: "tht_thermal"}


def _connection(pad, zone) -> str:
    c = pcbnew.ZONE_CONNECTION_INHERITED
    for get in (lambda: pad.GetLocalZoneConnection(), lambda: pad.GetParentFootprint().GetLocalZoneConnection()):
        try:
            c = get()
        except (AttributeError, TypeError):
            continue
        if c != pcbnew.ZONE_CONNECTION_INHERITED:
            break
    if c == pcbnew.ZONE_CONNECTION_INHERITED:
        c = zone.GetPadConnection()
    k = _CONN.get(c, "thermal")
    if k == "tht_thermal":
        k = "thermal" if pad.GetAttribute() == pcbnew.PAD_ATTRIB_PTH else "full"
    return k


def _override(pad, name):
    try:
        v = getattr(pad, name)()
    except (AttributeError, TypeError):
        return None
    if v is None:
        return None
    try:
        return int(v) if not hasattr(v, "value") else int(v.value())
    except (TypeError, ValueError):
        return None


def _thermal_gap(pad, zone) -> int:
    v = _override(pad, "GetLocalThermalGapOverride")
    return v if v else zone.GetThermalReliefGap()


def _spoke_width(pad, zone) -> int:
    v = _override(pad, "GetLocalSpokeWidthOverride")
    return v if v else zone.GetThermalReliefSpokeWidth()


def _spoke_angle(pad) -> float:
    try:
        return pad.GetThermalSpokeAngle().AsDegrees()
    except AttributeError:
        return 0.0


def _pad_edge(pad, c, d, p) -> float:
    """Distance from the pad's centre to its edge along d (mm)."""
    step = min(p / 4, 0.02)
    r = 0.0
    while r < 50 and pad.HitTest(pcbnew.VECTOR2I(round((c[0] + d[0] * r) * 1e6), round((c[1] + d[1] * r) * 1e6)), 0):
        r += step
    return r


# ----------------------------------------------------------------------------- solving
def _solve(N: _Net, ref_nodes: list, columns: list[dict]):
    """columns: [{node: amps in}]. Returns (node -> row index, V (rows x cols, volts against the reference), reached set of
    roots, the reference's root)."""
    for n in ref_nodes[1:]:
        N.tie(ref_nodes[0], n)
    ref = N.find(ref_nodes[0])
    root = np.array([0, *N.parent.values()])        # of every node: the nodes are numbered from 1 on
    while (up := root[root]).tolist() != root.tolist():
        root = up
    u, v, ohm = (np.array([r[k] for r in N.res], dtype=t) for k, t in ((0, np.int64), (1, np.int64), (2, float)))
    ia, ib = root[u], root[v]
    far = ia != ib
    ia, ib, g = ia[far], ib[far], 1.0 / ohm[far]
    reached = np.zeros(len(root), bool)
    for _ in _walk(*_neighbours(len(root), ia, ib), ref, reached):
        pass
    nodes = np.flatnonzero(reached).tolist()
    row = {n: i for i, n in enumerate(n for n in nodes if n != ref)}
    B = np.zeros((len(row), len(columns)))
    for j, col in enumerate(columns):
        for nd, amps in col.items():
            if (r := N.find(nd)) in row:
                B[row[r], j] += amps
    if not row:
        return row, B, set(nodes), ref
    place = np.full(len(root), -1)
    place[list(row)] = np.arange(len(row))
    ia, ib = place[ia], place[ib]
    diag = sum(np.bincount(i[i >= 0], g[i >= 0], len(row)) for i in (ia, ib))
    both = (ia >= 0) & (ib >= 0)
    return row, _sheet_by_sheet(diag, ia[both], ib[both], g[both], B), set(nodes), ref


def _sheet_by_sheet(diag, ia, ib, g, B):
    """Solves the network for every column of B. The nodes are ordered by their steps from one far end, so that each group of them
    touches only the one before and the one after it; then one group after another is solved for the next (block elimination).
    Copper is flat: its groups are about as large as a pour is wide, and the work grows with their cubes, not with the whole's."""
    n = len(diag)
    groups, some = [], []
    for step in _steps(n, ia, ib):
        some.append(step)
        if sum(map(len, some)) >= BLOCK:
            groups.append(np.concatenate(some))
            some = []
    if some:
        groups.append(np.concatenate(some))
    of, at = np.empty(n, dtype=np.int64), np.empty(n, dtype=np.int64)      # each node's group, and its place in it
    for i, nodes in enumerate(groups):
        of[nodes], at[nodes] = i, np.arange(len(nodes))
    turn = of[ia] > of[ib]
    a, b = np.where(turn, ib, ia), np.where(turn, ia, ib)
    order = np.argsort(of[a], kind="stable")
    a, b, g = a[order], b[order], g[order]
    ends = np.searchsorted(of[a], np.arange(len(groups) + 1))
    left, rhs, kept = np.zeros((len(groups[0]),) * 2), B[groups[0]], []
    for i, nodes in enumerate(groups):
        pa, pb, ge = (x[ends[i]:ends[i + 1]] for x in (at[a], at[b], g))
        on = of[b[ends[i]:ends[i + 1]]] > i
        left[np.diag_indices(len(nodes))] += diag[nodes]
        for u, v in ((pa, pb), (pb, pa)):
            np.subtract.at(left, (u[~on], v[~on]), ge[~on])
        pa, pb, ge = pa[on], pb[on], ge[on][:, None]
        m = len(groups[i + 1]) if i + 1 < len(groups) else 0
        to_next = np.zeros((len(nodes), m))
        np.add.at(to_next, (pa, pb), ge[:, 0])
        got = np.linalg.solve(left, np.hstack([to_next, rhs]))
        kept.append((got[:, :m], got[:, m:]))
        if m:
            left, rhs = np.zeros((m, m)), B[groups[i + 1]]
            np.subtract.at(left, pb, ge * got[pa, :m])
            np.add.at(rhs, pb, ge * got[pa, m:])
    X, x = np.empty_like(B), np.zeros((0, B.shape[1]))
    for nodes, (by_next, own) in zip(reversed(groups), reversed(kept)):
        X[nodes] = x = own + by_next @ x
    return X


def _neighbours(n: int, ia, ib) -> tuple:
    """(where each of n nodes' neighbours begin, all the neighbours in a row)"""
    near = np.concatenate([ib, ia])[np.argsort(np.concatenate([ia, ib]), kind="stable")]
    return np.concatenate([[0], np.cumsum(np.bincount(ia, minlength=n) + np.bincount(ib, minlength=n))]), near


def _walk(first, near, node: int, seen):
    """The nodes joined to this one, as sets of equal distance from it. seen: marked as it goes, and not entered again."""
    step = np.array([node])
    while len(step):
        seen[step] = True
        yield step
        at, count = first[step], first[step + 1] - first[step]
        to = near[np.repeat(at - np.cumsum(count) + count, count) + np.arange(count.sum())]
        step = np.unique(to[~seen[to]])


def _steps(n: int, ia, ib):
    """Every node, in sets that touch only the one before and the one after: each piece of the network from one end to the other."""
    joined, seen = _neighbours(n, ia, ib), np.zeros(n, bool)
    while not seen.all():
        *_, last = _walk(*joined, int(np.argmin(seen)), seen.copy())
        yield from _walk(*joined, last[0], seen)        # from an end rather than the middle: the sets are smaller


# ----------------------------------------------------------------------------- the check
def _stale_zones(pcb: Path) -> list[dict]:
    """Zones whose fill a refill would change (refilled on a copy, in a child process)."""
    b0 = load(str(pcb))
    zones = [z for z in b0.Zones() if not z.GetIsRuleArea()]
    if not zones:
        return []

    def areas(b):
        """{key: (area mm2, zone)}. A zone is known by what a refill leaves alone (net, layer, outline):
        old boards give every zone the same UUID, and a saved copy may issue new ones."""
        out, seen = {}, {}
        for z in b.Zones():
            if z.GetIsRuleArea():
                continue
            bb, o = z.GetBoundingBox(), z.Outline()
            shape = (z.GetNetname(), bb.GetX(), bb.GetY(), bb.GetWidth(), bb.GetHeight(), o.TotalVertices())
            for lid in z.GetLayerSet().CuStack():
                k = shape + (lid,)
                seen[k] = seen.get(k, -1) + 1
                a = z.GetFilledPolysList(lid).Area() / 1e12 if z.HasFilledPolysForLayer(lid) else 0.0
                out[k + (seen[k],)] = (a, z)
        return out
    before = areas(b0)
    with tempfile.TemporaryDirectory(prefix="kicad_cu_") as tmp:
        cp = Path(tmp) / pcb.name
        shutil.copy2(pcb, cp)
        for ext in PROJECT_FILES:        # net class clearances and custom rules shape the fill
            side = pcb.with_suffix(ext)
            if side.is_file():
                shutil.copy2(side, cp.with_suffix(ext))
        worker = Path(__file__).parents[1] / "kicad" / "_fill_worker.py"
        r = subprocess.run([sys.executable, str(worker), str(cp)], capture_output=True, text=True,
                           stdin=subprocess.DEVNULL, timeout=FILL_TIMEOUT_S, env={**os.environ})
        if r.returncode != 0:
            raise RuntimeError(f"refill for the stale-fill check failed: {r.stderr or r.stdout}")
        after = areas(pcbnew.LoadBoard(str(cp)))
    out = []
    for k, (a0, z) in before.items():
        a1 = after[k][0] if k in after else 0.0
        if abs(a1 - a0) > FILL_TOL * max(a0, a1, 1e-9):
            out.append({"net": z.GetNetname(), "zone": z.GetZoneName() or z.m_Uuid.AsString()[:8],
                        "layer": b0.GetLayerName(k[-2]), "filled_mm2": round(a0, 3), "refilled_mm2": round(a1, 3)})
    return out


def _is_passive(ref: str) -> bool:
    head = "".join(ch for ch in ref if ch.isalpha()).upper()
    return head in PASSIVE_PREFIXES


def check_copper_board(sch: Path, pcb: Path, it: dict) -> dict:
    from . import stress as ST
    from ..calc.calculators import board_stackup
    from .design_check import _Board
    b = _Board(str(sch), it)
    tree = ST._Tree(b)
    cu = it.get("copper", {}) or {}
    dT = cu.get("temp_rise_c", DT_DEFAULT)
    drop_max = cu.get("drop_max", DROP_MAX)
    ta = it["ambient_c_max"] if it.get("ambient_c_max") is not None else ST.AMBIENT_C_MAX
    T = ta + dT
    feeds = dict(cu.get("feeds", {}))
    load_parts = b.it.get("load_parts", {})
    findings, needs, warnings = [], [], [{"check": "load", "why": w} for w in b.not_drawn]

    try:
        stale = _stale_zones(pcb)
    except subprocess.TimeoutExpired:
        stale = []
        needs.append({"check": "zone_fill", "net": "", "power_path": False,
                      "why": f"the refill to check fill freshness took over {FILL_TIMEOUT_S:g} s: not known whether the "
                             f"saved fills are current (refill the zones, then check)"})
    for z in stale:
        findings.append({"check": "zone_fill", "net": z["net"], "item": f"zone {z['zone']} {z['layer']}",
                         "value": z["filled_mm2"], "limit": z["refilled_mm2"], "unit": "mm2", "ok": False,
                         "formula": "filled area now vs after a refill: refill the zones before trusting the copper"})
    board = load(str(pcb))
    stack = board_stackup(str(pcb))
    warnings += [{"check": "stackup", "why": x} for x in
                 dict.fromkeys(x for layer in stack for x in layer.get("assumed", ()) if "epsilon_r" not in x)]
    pins = b.pins                       # ref -> {pin: net}
    ground = [n for n in b.nets if b.ground(n)]

    def pins_on(ref, net):
        return [p for p, n in pins.get(ref, {}).items() if n == net]

    # ---- where each rail's current comes from
    regs = tree.regs
    power_nets = sorted({n for comp in tree.power for n in comp if not b.ground(n)})
    if not power_nets:       # nothing to solve is not a clean board
        needs.append({"check": "rails", "net": "", "power_path": True,
                      "why": "no power net has a known voltage, so no copper was checked: name the rails in the "
                             "intent (rails {net: {nom, min, max}}, sources, loads)"})
    source: dict = {}         # net -> ("reg"|"link"|"feed"|"ind", ref, upstream net or None)
    unsure_of = set()
    for comp in sorted(tree.power, key=sorted):
        two = tree.unsure(comp)
        if two:             # taking the wrong one leaves the way in at 0 A: an unknown is never a pass
            needs.append({"check": "feed", "net": ", ".join(two), "power_path": True, "why": ST.which_supply(two)})
            unsure_of |= comp
    power_nets = [n for n in power_nets if n not in tree.switched]
    for net in power_nets:
        if net in unsure_of:
            continue
        cands = []
        if net in feeds:
            cands = [("feed", feeds[net], None)]
        else:
            for ref, r in regs.items():
                if r["kind"] == "buck" and r["vout"] == net:
                    cands.append(("ind", r["ind"], r["sw"]))
                elif r["vout"] == net or (r.get("sw") == net):
                    cands.append(("reg", ref, None))
            for ref, (a, c, kind) in tree.links.items():
                if net in (a, c):
                    up = _upstream(tree, ref)
                    if up is not None and up != net:
                        cands.append(("link", ref, up))
            if not cands:
                conns = tree.inlets(net, loaded=True)
                if len(conns) == 1:
                    cands = [("feed", conns[0], None)]
                elif conns:
                    needs.append({"check": "feed", "net": net, "power_path": True,
                                  "why": f"several connectors on {net} ({', '.join(conns)}): name the one power "
                                         f"enters by in copper.feeds"})
                    continue
        if len(cands) != 1:
            if cands:
                needs.append({"check": "feed", "net": net, "power_path": True,
                              "why": f"{net} is fed from {len(cands)} places ({', '.join(c[1] for c in cands)}): "
                                     f"how they share the current is not known; name one in copper.feeds"})
            continue
        source[net] = cands[0]

    def top(net, seen=()):
        """The part whose ground pins are this rail's ground reference: its regulator or feed."""
        s = source.get(net)
        if s is None or net in seen:
            return None
        if s[0] == "link":
            return top(s[2], seen + (net,))
        if s[0] == "ind":
            return s[2] and next((r for r, x in regs.items() if x.get("sw") == s[2]), None)
        return s[1]

    def above(net, seen=()):
        """The rails this one's current comes down from, nearest first: through links, regulators and parts that feed it."""
        s = source.get(net)
        if s is None or net in seen:
            return []
        up = {"feed": [n for n, at in load_parts.items() if s[1] in at and n != net], "link": [s[2]],
              "reg": [regs.get(s[1], {}).get("vin")], "ind": [x["vin"] for x in regs.values() if x.get("sw") == s[2]]}[s[0]]
        return [m for u in up if u for m in [u, *above(u, (*seen, net))]]

    # a feed that is itself a load on a rail above, as a power switch is: {part: that rail}. No way in to the board; a
    # connector that brings one rail in and takes another out is one, as the other comes down from the first
    onward = {s[1]: n for m, s in source.items() if s[0] == "feed" for n, at in load_parts.items()
              if n != m and s[1] in at and m not in above(n)}

    def root(net, seen=()):
        """The connector this rail's current comes in by, through the links and regulators before it."""
        s = source.get(net)
        if s is None or net in seen:
            return None
        up = {"feed": onward.get(s[1]), "link": s[2], "reg": regs.get(s[1], {}).get("vin"),
              "ind": next((x["vin"] for x in regs.values() if x.get("sw") == s[2]), None)}[s[0]]
        return s[1] if s[0] == "feed" and not up else up and root(up, seen + (net,))

    # ---- where ground current leaves the board: gref {ground net: connector}, home {rail: its own supply's}
    named = next((feeds[g] for g in ground if g in feeds), None)
    guessed = {n for n, s in source.items() if s[0] == "feed" and n not in feeds and n not in it.get("sources", [])}
    roots = sorted({s[1] for n, s in source.items() if s[0] == "feed"} - set(onward))
    withg = [r for r in roots if any(n in ground for n in pins.get(r, {}).values())]
    unsure = sorted(n for n in guessed if source[n][1] in withg) if named is None and len(withg) > 1 else []
    if unsure:      # a connector that is alone on its net can as well be an output: an unknown is never a pass
        needs.append({"check": "feed", "net": ", ".join(ground), "power_path": True,
                      "why": f"ground could return by {', '.join(withg)}. If power enters the board on "
                             f"{' and on '.join(sorted(n for n, s in source.items() if s[0] == 'feed'))}, list those nets in "
                             "the intent's sources; else name the way back for the ground net in copper.feeds"})
    gref, home = {}, {}
    for g in ground if not unsure else ():
        gref[g] = feeds.get(g) or named or next((r for r in withg if pins_on(r, g)), None)
    if named is None and len(withg) > 1 and not unsure:
        home = {n: root(n) for n in power_nets}
        warnings.append({"check": "feed", "why": f"supplies come in by {', '.join(withg)}: each one's ground current is "
                         "taken to go back by its own connector. If their grounds are joined off the board too, name the "
                         "way back in copper.feeds and check again"})

    # ---- injections: fixed ones per net, and per rail with an unplaced load the candidate consumers
    fixed: dict = {}          # net -> {(ref, pin-tuple): amps in} expressed by part pins later
    groups: dict = {}         # rail -> {"amps", "cands": [ref]}

    def inj(net, ref, amps, pinlist=None):
        ps = pinlist if pinlist is not None else pins_on(ref, net)
        # a chip takes its supply by its supply pins, not by an enable tied to the same rail
        ps = [p for p in ps if (b.parts.get(ref, {}).get("pins", {}).get(p) or {}).get("type") in ST.POWER_PIN_TYPES] or ps
        if not ps or amps == 0:
            return
        d = fixed.setdefault(net, {})
        for p in ps:
            d[(ref, p)] = d.get((ref, p), 0.0) + amps / len(ps)

    def back(g, ref, amps, pinlist, rail):
        """What ref puts on the ground net g for a rail, and where it leaves the board."""
        ps = pinlist if pinlist is not None else pins_on(ref, g)
        inj(g, ref, amps, ps)
        if ps and home.get(rail) not in (None, gref.get(g)):
            inj(g, home[rail], -amps)

    # ---- what comes back by a transistor to ground: {net: (rail, points it enters by, points it leaves by)}
    hops, homeward = {}, {}         # homeward: (rail, part it left the rail by) -> its switched net
    for net, x in tree.switched.items():
        hops[net] = (x["rail"], net, x["enters"], x["exits"])
        for behind, (enters, exits) in x["sense"].items():
            hops[behind] = (x["rail"], net, enters, exits)
        for r in x["off"]:
            homeward.setdefault((x["rail"], r), net)

    def pads_of(net, rail, ref):
        """Where ref's share of a rail's current passes net: [(ref, pin)], and which way (-1: out of the net)."""
        way = homeward.get((rail, ref))
        if net == rail:
            return [(ref, p) for p in pins_on(ref, rail)], -1.0
        if net in hops:
            return hops[net][2] if hops[net][1] == way else [], 1.0
        own = [(ref, p) for p in pins_on(ref, net)]
        if own or any(pins_on(ref, g) for g in ground) or way is None:
            return own, 1.0
        return [(r, p) for r, p in tree.switched[way]["home"] if pins[r].get(p) == net], 1.0

    consumers: dict = {}
    for net in power_nets:
        s = source.get(net)
        skip = {s[1]} if s else set()
        skip |= set(tree.links)
        skip |= {r for r, x in regs.items() if x["vin"] == net or x["vout"] == net or x.get("sw") == net}
        skip |= {x["ind"] for x in regs.values() if x.get("ind")} | {x["diode"] for x in regs.values() if x.get("diode")}
        consumers[net] = sorted({r for r, _ in b.nets.get(net, []) if not r.startswith("#") and r not in skip
                                 and not _is_passive(r)} | {r for rail, r in homeward if rail == net})
        named = load_parts.get(net)
        if named:
            for r, a in named.items():
                if r not in pins or net not in pins[r].values():
                    raise ValueError(f"loads[{net!r}] names {r}, which has no pin on {net}")
                if s and s[0] == "feed" and s[1] == r:
                    needs.append({"check": "feed", "net": net, "power_path": True,
                                  "why": f"{r} is the load on {net} and the only connector there, so nothing is known to "
                                         f"feed {net}: name the part it comes from in copper.feeds"})
                inj(net, r, -a)
        else:
            amps = tree.loads.get(net, 0.0)
            if amps > 0:
                if not consumers[net]:
                    needs.append({"check": "load", "net": net, "power_path": True,
                                  "why": f"{amps} A on {net} and no part on it to draw it: name it in loads"})
                else:
                    groups[net] = {"amps": amps, "cands": consumers[net]}
    for ref, r in regs.items():
        iin = tree.iin(ref)
        inj(r["vin"], ref, -iin)
        data, _ = ST._data(b, ref)
        gnd_pins = {g: pins_on(ref, g) for g in ground}
        ng = max(len([x for x in gnd_pins.values() if x]), 1)
        if r["kind"] == "linear":
            for g, ps in gnd_pins.items():
                back(g, ref, data.get("iq", 0.0) / ng, ps, r["vin"])
        else:
            io = tree.iout(ref)
            v_in, v_out = tree.volts(r["vin"]), tree.volts(r["vout"])
            dd, _ = ST._data(b, r["diode"]) if r.get("diode") else ({}, {})
            vf = dd.get("vf", ST._SS_VF)
            D = (v_out[0] + vf) / (v_in[1] + vf) if v_in and v_out else 1.0
            inj(r["sw"], ref, io * D)                      # the switch, averaged
            if r.get("diode"):
                inj(r["sw"], r["diode"], io * (1 - D), pins_on(r["diode"], r["sw"]))
                for g in ground:
                    back(g, r["diode"], -io * (1 - D), None, r["vin"])
            for g, ps in gnd_pins.items():
                back(g, ref, (iin - io * D) / ng, ps, r["vin"])
            inj(r["sw"], r["ind"], -io, pins_on(r["ind"], r["sw"]))
    for ref, (a, c, kind) in tree.links.items():
        up = _upstream(tree, ref)
        if up is None:
            continue
        inj(up, ref, -tree.link_current(ref))
    def kept(r, a):
        """The part of a load's current that comes back at its own ground pins: not what it hands on to a rail it feeds,
        whose loads bring that back at theirs."""
        if r not in onward:
            return a
        onto = [n for n, s in source.items() if s[0] == "feed" and s[1] == r]
        taken = sum(at.get(r, 0.0) for n, at in load_parts.items() if n not in onto)
        out = sum(-x for n in onto for x in fixed.get(n, {}).values() if x < 0) + sum(groups[n]["amps"] for n in onto if n in groups)
        return a * (taken - out) / taken if taken else a

    for net in power_nets:          # attributed loads come back on ground
        for r, a in (load_parts.get(net) or {}).items():
            a = kept(r, a)
            for on in [h for h in hops if hops[h][0] == net]:
                for q, p in (pts := pads_of(on, net, r)[0]):
                    inj(on, q, a / len(pts), [p])
            gs = [g for g in ground if pads_of(g, net, r)[0]]
            for g in gs:
                for q, p in (pts := pads_of(g, net, r)[0]):
                    back(g, q, a / len(gs) / len(pts), [p], net)
        for r in load_parts.get(net) or (consumers[net] if tree.loads.get(net) and len(consumers[net]) == 1 else ()):
            if ground and not any(pads_of(g, net, r)[0] for g in ground):
                needs.append({"check": "ground", "net": net, "power_path": False,
                              "why": f"the current that leaves {net} by {r} has no way back here: {r} has no ground pin and no "
                                     "transistor to ground switches it, so the ground copper is judged without it"})

    for net, amps in sorted(ST.driven_currents(tree).items()):
        if net not in hops and net not in source:
            needs.append({"check": "driven", "net": net, "power_path": False,
                          "why": f"{net} may carry up to {amps:g} A, passed on by a chip: route_board lays it for that, "
                                 "nothing here judges it"})

    # ---- solve each net
    nets_out, drops, elements_res = {}, {}, []
    resp: dict = {}           # net -> (copper, row, V, colmap, seen)
    for net in power_nets + [h for h in hops if h not in power_nets] + ground:
        if net in hops:
            ref_part, src_pins = hops[net][3][0][0], None
        elif net in ground:
            ref_part = gref.get(net)
            if ref_part is None:
                if (fixed.get(net) or groups) and not unsure_of and not any(x["check"] == "feed" and net in x["net"].split(", ") for x in needs):
                    needs.append({"check": "feed", "net": net, "power_path": True,
                                  "why": f"no feed for {net}: the ground reference is not known (copper.feeds)"})
                continue
            src_pins = pins_on(ref_part, net)
        else:
            s = source.get(net)
            if s is None:
                continue
            ref_part = s[1]
            src_pins = pins_on(ref_part, net)
        C = _Copper(board, net, T, dT, stack)
        C.build()
        if not C.pads:
            needs.append({"check": "board", "net": net, "power_path": True,
                          "why": f"{net} carries current but has no pads on the board: not checked (sync the board?)"})
            continue
        ends = hops[net][3] if net in hops else [(ref_part, p) for p in src_pins]
        ref_nodes = [nd for x in ends for nd in C.pads.get(x, [])]
        if not ref_nodes:
            why = "is not fitted (do not populate)" if ref_part in b.not_fitted else f"has no pad on {net} on the board"
            findings.append({"check": "copper_open", "net": net, "item": f"{ref_part} (feed)", "value": 0, "limit": 0,
                             "unit": "", "ok": False, "formula": f"the feed {ref_part} {why}"})
            continue
        cols = [{}]
        colmap = {"fixed": 0}
        for (r, p), a in fixed.get(net, {}).items():
            if r == ref_part:
                continue
            for nd in C.pads.get((r, p), []):
                cols[0][nd] = cols[0].get(nd, 0.0) + a / len(C.pads[(r, p)])
        for rail, g in groups.items():
            if net != rail and net not in ground and (net not in hops or hops[net][0] != rail):
                continue
            for cand in g["cands"]:
                ps, sign = pads_of(net, rail, cand)
                ps_n = (len([x for x in ground if pads_of(x, rail, cand)[0]]) or 1) if net in ground else 1
                col = {}
                for p in ps:
                    for nd in C.pads.get(p, []):
                        col[nd] = col.get(nd, 0.0) + sign / ps_n / len(ps) / len(C.pads[p])
                if net in ground and ps and home.get(rail) not in (None, gref.get(net)):
                    out = pins_on(home[rail], net)
                    for p in out:
                        for nd in C.pads.get((home[rail], p), []):
                            col[nd] = col.get(nd, 0.0) - 1.0 / ps_n / len(out) / len(C.pads[(home[rail], p)])
                colmap[(rail, cand)] = len(cols)
                cols.append(col)
        row, V, seen, refroot = _solve(C.N, ref_nodes, cols)
        # opens: a pad that takes current and is not reached
        for col in cols:
            for nd in col:
                if C.N.find(nd) not in seen:
                    who = next((f"{r}.{p}" for (r, p), ns in C.pads.items() if nd in ns), "?")
                    if not any(f["check"] == "copper_open" and f["item"] == who for f in findings):
                        findings.append({"check": "copper_open", "net": net, "item": who, "value": 0, "limit": 0,
                                         "unit": "", "ok": False,
                                         "formula": f"{who} must pass current on {net} and is not joined to {ref_part} through copper"})
        resp[net] = (C, row, V, colmap, refroot)
        nets_out[net] = {"feed": ref_part, "pads": len(C.pads), "elements": len(C.N.elements),
                         **({"pitch_mm": round(C.pitch, 4), "necks": C.necks} if C.pitch else {}), "spokes": C.spokes}
        if C.pitch and net not in ground and any(cols):
            needs.append({"check": "pour_current", "net": net, "power_path": False,
                          "why": f"part of {net} is a pour: what its current warms in a narrow way through it isn't judged"})
        # element currents, worst over the load placements
        el_i: dict = {}
        mine: dict = {}
        for u, v, r, idx in C.N.res:
            if idx < 0:
                continue
            fu, fv = C.N.find(u), C.N.find(v)
            vu = V[row[fu]] if fu in row else np.zeros(V.shape[1])
            vv = V[row[fv]] if fv in row else np.zeros(V.shape[1])
            i = (vu - vv) / r
            el_i.setdefault(idx, []).append(i)
        for idx, parts_i in el_i.items():
            # parallel pieces of one element (a via's barrel segments, a split track): the largest
            i = max(parts_i, key=lambda x: _worst_abs(x, colmap, groups, net, ground))
            el = C.N.elements[idx]
            val = _worst_abs(i, colmap, groups, net, ground)
            mine[idx] = {**el, "net": net, "value": float(val), "ok": bool(val <= el["limit"])}
        if any(not e["ok"] and e["check"] in ("track_current", "via_current") for e in mine.values()):
            for idx, t in rises(C.N, {k: e["value"] for k, e in mine.items()}, C.rho, dT).items():
                e = mine[idx]
                if e["ok"] or t > dT:
                    continue
                if e["value"] <= MOST_OVER * e["limit"]:
                    why = "a via is about as warm as its tracks (Brooks and Adam, measured)" if e["check"] == "via_current" else \
                        "a short thin stretch gives its heat to the copper at its ends (MPS, motor driver layout guidelines)"
                    e.update(ok=True, formula=f"{e['formula']} for a long one; {why}: +{t:.1f} C")
        elements_res += mine.values()

    # ---- drops at each load: rail from its source + ground against its source's ground
    def avg(net, ref, ps, vec_net_col):
        C, row, V, colmap, refroot = resp[net]
        nodes = [nd for p in ps for nd in C.pads.get((ref, p), [])]
        vals = [V[row[C.N.find(nd)]] if C.N.find(nd) in row else np.zeros(V.shape[1]) for nd in nodes
                if C.N.find(nd) in row or C.N.find(nd) == refroot]
        if not vals:
            return None
        return np.mean(vals, axis=0)

    def rail_drop(net, ref, depth=0):
        """(fixed volts, {group: [per candidate]}) of the drop from the net's ultimate source to ref's pins."""
        if net not in resp or depth > 20:
            return None
        v = avg(net, ref, pins_on(ref, net), None)
        if v is None:
            return None
        C, row, V, colmap, _ = resp[net]
        out = _split(-v, colmap)
        s = source.get(net)
        if s and s[0] == "link":
            up = rail_drop(s[2], s[1], depth + 1)
            if up is None:
                return None
            out = _add(out, up)
        return out

    def gnd_rise(ref, top_ref):
        acc = {"fixed": 0.0}
        for g in ground:
            if g not in resp:
                continue
            a = avg(g, ref, pins_on(ref, g), None)
            if a is None:
                continue
            bref = avg(g, top_ref, pins_on(top_ref, g), None) if top_ref else None
            C, row, V, colmap, _ = resp[g]
            vec = a - (bref if bref is not None else 0.0)
            acc = _add(acc, _split(vec, colmap))
        return acc

    for net in power_nets:
        if net not in resp:
            continue
        rail = tree.volts(net)
        nom = rail[0] if rail else None
        users = set(consumers.get(net, [])) | set((load_parts.get(net) or {}))
        users |= {r for r, x in regs.items() if x["vin"] == net}
        for ref in sorted(users):
            rd = rail_drop(net, ref)
            if rd is None:
                continue
            gr = gnd_rise(ref, top(net))
            r_fix, r_grp = rd.get("fixed", 0.0), {k: v for k, v in rd.items() if k != "fixed"}
            g_fix, g_grp = gr.get("fixed", 0.0), {k: v for k, v in gr.items() if k != "fixed"}
            total = r_fix + g_fix
            rail_w, gnd_w = r_fix, g_fix
            for rail_g, g in groups.items():
                rv = np.array([r_grp.get((rail_g, c), 0.0) for c in g["cands"]])
                gv = np.array([g_grp.get((rail_g, c), 0.0) for c in g["cands"]])
                j = int(np.argmax(rv + gv))
                total += g["amps"] * (rv[j] + gv[j])
                rail_w += g["amps"] * rv[j]
                gnd_w += g["amps"] * gv[j]
            lim = drop_max * nom if nom else None
            d = {"net": net, "rail_v": _r(rail_w), "gnd_v": _r(gnd_w), "total_v": _r(total),
                 "limit_v": _r(lim) if lim is not None else None, "ok": bool(lim is None or total <= lim + 1e-15)}
            if ref in drops and drops[ref]["total_v"] >= d["total_v"]:
                continue
            drops[ref] = d
            if lim is None:
                needs.append({"check": "ir_drop", "net": net, "power_path": False,
                              "why": f"{net} has no voltage (intent rails): drop at {ref} not judged"})
            findings.append({"check": "ir_drop", "net": net, "item": ref, "value": d["total_v"], "limit": d["limit_v"],
                             "unit": "V", "ok": d["ok"], "formula": f"rail {d['rail_v']} V + ground {d['gnd_v']} V "
                                                                    f"<= {drop_max:g} x {nom} V"})
    # ---- keep failures and the worst element per (check, net)
    worst: dict = {}
    for e in elements_res:
        k = (e["check"], e["net"])
        if not e["ok"]:
            findings.append(_fmt(e))
        # the first of equals: several tracks in a row carry the same current, give or take the last digits
        if k not in worst or e["value"] / e["limit"] > (1 + 1e-6) * worst[k]["value"] / worst[k]["limit"]:
            worst[k] = e
    for e in worst.values():
        if e["ok"]:
            findings.append(_fmt(e))
    failed = [f for f in findings if not f["ok"]]
    return {"passed": not failed and not [n for n in needs if n["power_path"]], "findings": findings,
            "needs": needs, "warnings": warnings, "drops": drops, "nets": nets_out,
            "settings": {"temp_rise_c": dT, "conductor_c": T, "drop_max": drop_max, "via_plating_mm": VIA_PLATING_MM},
            "not_checked": NOT_CHECKED}


def _r(x, n=6):
    return float(f"{x:.{n}g}") if x is not None else None


def _fmt(e):
    return {"check": e["check"], "net": e["net"], "item": e["item"], "layer": e["layer"], "at": e["at"],
            "value": _r(e["value"]), "limit": _r(e["limit"]), "unit": e["unit"], "ok": e["ok"], "formula": e["formula"]}


def _split(vec, colmap) -> dict:
    out = {}
    for k, j in colmap.items():
        out[k] = float(vec[j])
    return out


def _add(a: dict, b: dict) -> dict:
    out = dict(a)
    for k, v in b.items():
        out[k] = out.get(k, 0.0) + v
    return out


def _worst_abs(i, colmap, groups, net, ground) -> float:
    hi = lo = float(i[colmap["fixed"]])
    for rail, g in groups.items():
        js = [colmap[(rail, c)] for c in g["cands"] if (rail, c) in colmap]
        if not js:
            continue
        xs = g["amps"] * np.array([i[j] for j in js])
        hi += xs.max()
        lo += xs.min()
    return max(abs(hi), abs(lo))


def _upstream(tree, ref):
    """The net on the supply side of a series link; None when that isn't known."""
    a, c, _ = tree.links[ref]
    comp = tree.comp_of[a]
    if tree.unsure(comp):
        return None
    sup = set(tree.supply(comp))
    side_a, side_c = tree.sides(ref)
    if sup & side_a:
        return a
    if sup & side_c:
        return c
    return None


@mcp.tool()
def check_copper(path: str, intent: dict | str | None = None) -> dict:
    """Follow each power net's DC current through the copper drawn (tracks, vias, thermal spokes,
    filled zones) and judge it: IPC-2221 current per track / via / spoke at copper.temp_rise_c, the
    drop at each load (rail + ground return) against copper.drop_max x the rail, pads not joined
    to their feed, stale zone fills. Currents come from the stress power tree and intent loads
    ({net: amps} is placed at the worst consumer; {net: {ref: amps}} where named).
    path: project folder, .kicad_pro or .kicad_sch. intent: dict, JSON path, or the project's
    intent.json. Returns {passed, findings, needs, drops {ref: {net, rail_v, gnd_v, total_v,
    limit_v, ok}}, nets, settings, not_checked}."""
    from .design_check import _project, load_intent
    sch, pcb = _project(path)
    if not pcb.exists():
        raise FileNotFoundError(f"No board at {pcb}")
    it = load_intent(intent, str(sch))
    return check_copper_board(sch, pcb, it)
