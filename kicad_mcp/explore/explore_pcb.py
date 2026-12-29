"""explore_layouts: many placement and routing candidates for a board, scored, best kept.

Board side of the candidate search (explore_core.py has the engine and the constraints). This file
registers the board's terms, the measurers that count them, and the ways candidates are made:

  stage "place"   needs only the placement: decaps by their pins, crystal by its chip, connectors on an
                  edge, part spacing, group separation, heat sources apart, and two routability proxies
                  for ranking placements before any routing (crossings of the ratsnest lines, its length)
  stage "routed"  the copper: KiCad DRC, unrouted connections, vias, length, crossings, spacing, copper
                  under silkscreen text, corners, keep-outs, return paths, diff-pair skew, fab minimums

  variants "place" auto_place runs (seed, effort); "route" router plans (via / bend cost, effort, ...)

The search, cheapest first: `placements` placer runs plus the current placement are scored on the place
stage and the best `keep` are routed with the route variants; every routed candidate is scored on every
term. The idea follows what Quilter describes publicly (generate many candidate boards, rank them against
design rules and physics); the code is boardman's own and drives its own placer and router.
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import tempfile
import time
from collections import defaultdict
from pathlib import Path

import pcbnew

from . import explore_core as E
from ..kicad.files import save_board, write_text
from ..app import check_not_open, cli, forget, mcp
from ..pcb.courtyard import courtyard_poly
from ..pcb.fabs import DEFAULT, fabs
from ..pcb.placer import SIDES

SIDE = "pcb"
GROUND = re.compile(r"^(GND|AGND|DGND|PGND|GNDA|GNDD|GNDPWR|VSS|VSSA|0V|EARTH|CHASSIS)\w*$", re.I)
POWER = re.compile(r"^(\+?\d+V\d*\w*|\+\d+\.\d+V\w*|VCC\w*|VDD\w*|VBUS|VBAT\w*|VIN|V\+|AVDD|DVDD|VDDA)$", re.I)

# ----------------------------------------------------------------------------- terms (the fixed rules)
T = E.term
T(SIDE, "drc_errors", 100, True, "KiCad DRC errors with a track or via in them (clearance, short, width, annular "
                                 "ring, hole, ...), at the severity the project gives each rule: a rule the project rates as a "
                                 "warning or ignores isn't counted", fixed=True)
T(SIDE, "fab_minimums", 100, True, "track widths, gaps between nets (track, via, pad), via drills, via pads and "
                                   "annular rings below the fab's minimums (params.fab)", fixed=True)
T(SIDE, "keepout_copper", 20, True, "tracks and vias inside params.keepouts (rectangles [x0, y0, x1, y1] mm, "
                                    "e.g. under an antenna) or within params.hole_keepout_mm of a mounting hole of "
                                    "another net, plus each pour layer filled into a keep-out")
T(SIDE, "courtyard_overlap", 30, True, "pairs of parts on one side whose courtyards overlap", fixed=True)
T(SIDE, "off_board", 30, True, "parts whose courtyard's middle is outside the board outline", fixed=True)
T(SIDE, "unrouted", 50, True, "connections left open (KiCad's ratsnest); hard, so the search never trades a "
                              "finished connection for a lower score elsewhere", fixed=True)
T(SIDE, "vias", 1, False, "vias")
T(SIDE, "length", 0.05, False, "track length, mm")
T(SIDE, "crossings", 2, False, "places where tracks of two nets cross each other on different layers (each one "
                               "costs a layer change somewhere)")
T(SIDE, "copper_over_text", 3, False, "tracks and vias under a reference, value or other silkscreen text on their "
                                      "side")
T(SIDE, "tight_spacing", 0.5, False, "gaps between nets (track, via, pad) that are legal but below "
                                     "params.preferred_gap_mm (to a pad's own outline)")
T(SIDE, "part_spacing", 1, False, "pairs of parts on one side whose courtyards are closer than params.part_gap_mm")
T(SIDE, "decap_distance", 2, False, "mm beyond params.decap_max_mm from each decoupling cap to the nearest power "
                                    "pin of a chip on its rail")
T(SIDE, "crystal", 3, False, "mm beyond params.crystal_max_mm from each crystal to its chip, plus the length "
                             "mismatch of its two oscillator nets once routed")
T(SIDE, "connector_edge", 1, False, "mm from each connector's courtyard to the nearest board edge beyond "
                                    "params.connector_edge_mm")
T(SIDE, "return_path", 4, False, "mm of high-speed track (params.high_speed, diff pairs) with no ground pour on the "
                                 "next copper layer under it")
T(SIDE, "acute_angles", 2, False, "track corners sharper than 90 degrees")
T(SIDE, "right_angles", 0.2, False, "90-degree track corners (45-degree bends preferred)")
T(SIDE, "diff_pair_skew", 5, False, "mm of length mismatch in each differential pair, plus 1 per via one side has "
                                    "more than the other")
T(SIDE, "zone_separation", 1, False, "mm by which parts of different params.groups (default: switching vs analog "
                                     "sheets) come closer than params.group_gap_mm")
T(SIDE, "hot_spacing", 1, False, "mm by which two params.hot parts come closer than params.hot_gap_mm")
T(SIDE, "silk_on_pads", 0.5, False, "silkscreen on exposed copper (KiCad's silk_over_copper)")
T(SIDE, "impedance_mismatch", 2, False, "mm of track whose impedance is more than params.impedance_tolerance_pct off "
                                        "its params.impedance target (check_impedance)")
T(SIDE, "copper_overload", 20, True, "tracks, vias and thermal spokes carrying more current than IPC-2221 allows, and "
                                     "loads seeing more voltage drop than the intent allows (check_copper; needs the "
                                     "schematic and the intent's loads)")
T(SIDE, "airwire_crossings", 0, False, "placement proxy: crossings of the ratsnest lines (scored in the placement "
                                       "stage with params.proxy_weights)")
T(SIDE, "ratsnest_mm", 0, False, "placement proxy: ratsnest length, mm (placement stage)")

for _k, _v in {"fab": DEFAULT, "preferred_gap_mm": 0.3, "part_gap_mm": 0.25, "decap_max_mm": 3.0,
               "crystal_max_mm": 5.0, "connector_edge_mm": 1.0, "group_gap_mm": 5.0, "hot_gap_mm": 8.0,
               "hole_keepout_mm": 0.5, "high_speed": ["*USB*D*", "*CLK*", "*SCK*"], "groups": {}, "hot": [],
               "keepouts": [], "impedance": {}, "impedance_tolerance_pct": 10.0, "hot_w": 0.25,
               "proxy_weights": {"airwire_crossings": 2.0, "ratsnest_mm": 0.05}}.items():
    E.param(SIDE, _k, _v, {"fab": lambda v: v in FABS, "high_speed": E.is_names, "hot": E.is_names,
                           "groups": E.is_groups, "keepouts": E.is_rects,
                           "impedance": lambda v: E.is_amounts(v, True),
                           "proxy_weights": lambda v: E.is_amounts(v) and set(v) <= set(E.REGISTRY[SIDE].terms)
                           }.get(_k))

# each fab's minimums (mm) at its normal price, as set_design_rules' preset sets them: the default never asks for a
# premium option
FABS = {n: {"track": p["min_track_width_mm"], "gap": p["min_clearance_mm"], "via_drill": p["min_through_hole_mm"],
            "via_pad": p["min_via_diameter_mm"], "annular": p["min_via_annular_width_mm"]}
        for n, e in fabs().items() if (p := e.get("preset"))}
COPPER_DRC = {"clearance", "shorting_items", "tracks_crossing", "copper_edge_clearance", "hole_clearance",
              "hole_to_hole", "annular_width", "via_diameter", "track_width", "drill_out_of_range",
              "items_not_allowed", "holes_co_located", "connection_width", "diff_pair_gap_out_of_range",
              "length_out_of_range"}

# ----------------------------------------------------------------------------- variants (ways to make candidates)
for _n, _s in (("seed0", {"seed": 0, "effort": 1.0}), ("seed1", {"seed": 1, "effort": 2.0}),
               ("seed2", {"seed": 2, "effort": 0.5}), ("seed3", {"seed": 3, "effort": 1.0}),
               ("seed4", {"seed": 4, "effort": 2.0}), ("seed5", {"seed": 5, "effort": 0.5})):
    E.variant(SIDE, "place", _n, _s)
for _n, _s in (("default", {}), ("cheap_vias", {"via_cost": 2}), ("few_vias", {"via_cost": 12}),
               ("avoid_text", {"avoid_text": True}), ("straight", {"bend_cost": 1.0}),
               ("thorough", {"effort": 2}),
               ("cheap_vias_thorough", {"via_cost": 2, "effort": 2}),
               ("hv_layers", {"layer_directions": {"F.Cu": "h", "B.Cu": "v"}})):
    E.variant(SIDE, "route", _n, _s)


# ----------------------------------------------------------------------------- geometry
def mm(v) -> float:
    return v / 1e6


def _short(n: str) -> str:
    return n.lstrip("/").split("/")[-1]


def is_ground(n: str) -> bool:
    return bool(n) and bool(GROUND.match(_short(n)))


def is_power(n: str) -> bool:
    return bool(n) and not is_ground(n) and bool(POWER.match(_short(n)))


def _cross(a, b) -> bool:
    """Proper crossing of segments (x1, y1, x2, y2): touching or shared ends don't count."""
    def o(px, py, qx, qy, rx, ry):
        v = (qx - px) * (ry - py) - (qy - py) * (rx - px)
        return 0 if abs(v) < 1e-9 else (1 if v > 0 else -1)
    return (o(a[0], a[1], a[2], a[3], b[0], b[1]) * o(a[0], a[1], a[2], a[3], b[2], b[3]) < 0
            and o(b[0], b[1], b[2], b[3], a[0], a[1]) * o(b[0], b[1], b[2], b[3], a[2], a[3]) < 0)


def _pt_seg(px, py, s) -> float:
    x1, y1, x2, y2 = s
    dx, dy = x2 - x1, y2 - y1
    L2 = dx * dx + dy * dy
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / L2))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def _seg_dist(a, b) -> float:
    if _cross(a, b):
        return 0.0
    return min(_pt_seg(a[0], a[1], b), _pt_seg(a[2], a[3], b), _pt_seg(b[0], b[1], a), _pt_seg(b[2], b[3], a))


def _seg_box_dist(s, box) -> float:
    x0, y0, x1, y1 = box
    if any(x0 <= x <= x1 and y0 <= y <= y1 for x, y in ((s[0], s[1]), (s[2], s[3]))):
        return 0.0
    return min(_seg_dist(s, e) for e in ((x0, y0, x1, y0), (x1, y0, x1, y1), (x1, y1, x0, y1), (x0, y1, x0, y0)))


def _box_gap(a, b) -> float:
    return math.hypot(max(0.0, max(a[0], b[0]) - min(a[2], b[2])), max(0.0, max(a[1], b[1]) - min(a[3], b[3])))


def _grow(box, d):
    return (box[0] - d, box[1] - d, box[2] + d, box[3] + d)


def _sbox(s, w=0.0):
    return (min(s[0], s[2]) - w, min(s[1], s[3]) - w, max(s[0], s[2]) + w, max(s[1], s[3]) + w)


def _bb(item):
    bb = item.GetBoundingBox()
    return (mm(bb.GetLeft()), mm(bb.GetTop()), mm(bb.GetRight()), mm(bb.GetBottom()))


class Grid:
    """Spatial hash: pairs() yields every pair of items whose boxes share a cell, once; near(box) the items
    whose boxes touch a cell of box."""
    def __init__(self, cell: float = 5.0):
        self.cell, self.cells, self.items = cell, defaultdict(list), []

    def _span(self, box):
        c = self.cell
        for gx in range(int(math.floor(box[0] / c)), int(math.floor(box[2] / c)) + 1):
            for gy in range(int(math.floor(box[1] / c)), int(math.floor(box[3] / c)) + 1):
                yield gx, gy

    def add(self, box, item):
        i = len(self.items)
        self.items.append(item)
        for k in self._span(box):
            self.cells[k].append(i)

    def pairs(self):
        seen = set()
        for ids in self.cells.values():
            for n, i in enumerate(ids):
                for j in ids[n + 1:]:
                    if (i, j) not in seen:
                        seen.add((i, j))
                        yield self.items[i], self.items[j]

    def near(self, box):
        ids = set()
        for k in self._span(box):
            ids.update(self.cells.get(k, ()))
        return [self.items[i] for i in sorted(ids)]


# ----------------------------------------------------------------------------- the board, read once
class Board:
    """What the measurers read, loaded lazily from one board file."""
    def __init__(self, path: str):
        self.path = path
        self.b = pcbnew.LoadBoard(path)
        self.fps = sorted(self.b.GetFootprints(), key=lambda f: f.GetReference())
        self.by_ref = {f.GetReference(): f for f in self.fps}
        eb = self.b.GetBoardEdgesBoundingBox()
        self.edge = (mm(eb.GetLeft()), mm(eb.GetTop()), mm(eb.GetRight()), mm(eb.GetBottom()))
        self.copper = list(self.b.GetEnabledLayers().CuStack())
        self._segs = self._vias = self._drc = self._cy = None
        self.side = {}       # side data one measurer leaves for a later one

    @property
    def segs(self):
        """[(net, layer, (x1, y1, x2, y2), width)]; an arc as two chords. Vias in self.vias."""
        if self._segs is None:
            self._segs, self._vias = [], []
            for t in self.b.GetTracks():
                ty = t.Type()
                if ty == pcbnew.PCB_VIA_T:
                    p = t.GetPosition()
                    self._vias.append((t.GetNetname(), mm(p.x), mm(p.y), mm(t.GetWidth(pcbnew.F_Cu)),
                                      mm(t.GetDrillValue())))
                    continue
                pts = [t.GetStart(), t.GetMid(), t.GetEnd()] if ty == pcbnew.PCB_ARC_T else [t.GetStart(), t.GetEnd()]
                for p, q in zip(pts, pts[1:]):
                    self._segs.append((t.GetNetname(), t.GetLayer(), (mm(p.x), mm(p.y), mm(q.x), mm(q.y)),
                                       mm(t.GetWidth())))
        return self._segs

    @property
    def vias(self):
        """[(net, x, y, pad diameter, drill)], mm."""
        self.segs
        return self._vias

    def courtyard(self, ref: str):
        if self._cy is None:
            from ..pcb.courtyard import courtyard_bbox_mm
            self._cy = {}
            for f in self.fps:      # the body's box where a part has no courtyard
                self._cy[f.GetReference()] = tuple(courtyard_bbox_mm(f)[0])
        return self._cy[ref]

    def pads_by_net(self):
        out = defaultdict(list)
        for f in self.fps:
            for p in f.Pads():
                if p.GetNetname():
                    out[p.GetNetname()].append((f.GetReference(), mm(p.GetPosition().x), mm(p.GetPosition().y)))
        return out

    @property
    def drc(self) -> dict:
        if self._drc is None:
            rep = Path(tempfile.mkdtemp(prefix="tw-drc-")) / "drc.json"
            try:   # zones refilled for the check only: the file is not changed
                cli("pcb", "drc", "--format", "json", "--units", "mm", "--severity-all", "--refill-zones",
                    "-o", str(rep), self.path, timeout=900)
                self._drc = json.loads(rep.read_text(encoding="utf-8"))
            finally:
                shutil.rmtree(rep.parent, ignore_errors=True)
        return self._drc


def _lib(f) -> str:
    return str(f.GetFPID().GetLibNickname()).lower()


def is_connector(f) -> bool:
    lib = _lib(f)
    return lib.startswith("connector") or lib.startswith("usb") or \
        (re.match(r"^(J|P|CN|USB)\d", f.GetReference()) is not None and not lib.startswith("testpoint"))


def is_hole(f) -> bool:
    return _lib(f).startswith("mountinghole") or (re.match(r"^H\d", f.GetReference()) is not None and all(
        p.GetAttribute() in (pcbnew.PAD_ATTRIB_NPTH, pcbnew.PAD_ATTRIB_PTH) for p in f.Pads()))


def is_crystal(f) -> bool:
    return _lib(f).startswith("crystal") or re.match(r"^(Y|X|XTAL)\d", f.GetReference()) is not None


def _chip_count(f) -> int:
    return len(list(f.Pads()))


# ----------------------------------------------------------------------------- measurers: placement
@E.measurer(SIDE, "place", "decap_distance")
def m_decaps(B: Board, P: dict) -> dict:
    by_net = B.pads_by_net()
    total = 0.0
    for f in B.fps:
        pads = list(f.Pads())
        if not re.match(r"^C\d", f.GetReference()) or len(pads) != 2:
            continue
        nets = [p.GetNetname() for p in pads]
        g = [i for i, n in enumerate(nets) if is_ground(n)]
        if len(g) != 1 or not is_power(nets[1 - g[0]]):
            continue
        rp = pads[1 - g[0]]
        cx, cy = mm(rp.GetPosition().x), mm(rp.GetPosition().y)
        chips = [(x, y) for ref, x, y in by_net[nets[1 - g[0]]]
                 if ref != f.GetReference() and _chip_count(B.by_ref[ref]) >= 5]
        if chips:
            total += max(0.0, min(math.hypot(cx - x, cy - y) for x, y in chips) - P["decap_max_mm"])
    return {"decap_distance": round(total, 2)}


@E.measurer(SIDE, "place", "crystal")
def m_crystal(B: Board, P: dict) -> dict:
    by_net = B.pads_by_net()
    total, pairs = 0.0, []
    for f in B.fps:
        if not is_crystal(f):
            continue
        sig = [p for p in f.Pads() if p.GetNetname() and not is_ground(p.GetNetname())]
        nets = {p.GetNetname() for p in sig}
        others = sorted({ref for n in nets for ref, _, _ in by_net[n] if ref != f.GetReference()})
        chips = [B.by_ref[r] for r in others if _chip_count(B.by_ref[r]) >= 5]
        if not chips:
            continue
        chip = max(chips, key=lambda c: (_chip_count(c), c.GetReference()))
        cp = [(mm(q.GetPosition().x), mm(q.GetPosition().y)) for q in chip.Pads() if q.GetNetname() in nets]
        if cp:
            d = min(math.hypot(mm(p.GetPosition().x) - x, mm(p.GetPosition().y) - y) for p in sig for x, y in cp)
            total += max(0.0, d - P["crystal_max_mm"])
        if len(nets) == 2:
            pairs.append(sorted(nets))
    B.side["xtal"] = (round(total, 2), pairs)
    return {"crystal": round(total, 2)}


@E.measurer(SIDE, "place", "connector_edge")
def m_connectors(B: Board, P: dict) -> dict:
    ex, total = B.edge, 0.0
    for f in B.fps:
        if is_connector(f):
            bx = B.courtyard(f.GetReference())
            d = min(bx[0] - ex[0], bx[1] - ex[1], ex[2] - bx[2], ex[3] - bx[3])
            total += max(0.0, d - P["connector_edge_mm"])
    return {"connector_edge": round(total, 2)}


@E.measurer(SIDE, "place", "part_spacing", "courtyard_overlap", "off_board")
def m_part_spacing(B: Board, P: dict) -> dict:
    """Overlaps and spacing on courtyard boxes, so neither can be waved off by a DRC exclusion; off the
    board: the middle of the courtyard box outside the board outline (parts made to hang over an edge still
    count as on it)."""
    g = Grid()
    for f in B.fps:
        if not is_hole(f):
            g.add(_grow(B.courtyard(f.GetReference()), P["part_gap_mm"]), f)
    close = sum(1 for a, b in g.pairs() if a.IsFlipped() == b.IsFlipped() and
                0 < _box_gap(B.courtyard(a.GetReference()), B.courtyard(b.GetReference())) < P["part_gap_mm"] - 1e-6)
    over = 0
    for a, b in g.pairs():
        if a.IsFlipped() == b.IsFlipped():
            lid = pcbnew.B_CrtYd if a.IsFlipped() else pcbnew.F_CrtYd
            pa, pb = courtyard_poly(a, lid), courtyard_poly(b, lid)
            if pa.OutlineCount() and pb.OutlineCount():
                pa.BooleanIntersection(pb)
                over += pa.OutlineCount() > 0 and pa.Area() / 1e12 > 1e-6
    outline = pcbnew.SHAPE_POLY_SET()
    off = 0
    if B.b.GetBoardPolygonOutlines(outline, False) and outline.OutlineCount():
        for f in B.fps:
            if not is_hole(f):
                x0, y0, x1, y1 = B.courtyard(f.GetReference())
                off += not outline.Contains(pcbnew.VECTOR2I(pcbnew.FromMM((x0 + x1) / 2), pcbnew.FromMM((y0 + y1) / 2)))
    return {"part_spacing": close, "courtyard_overlap": over, "off_board": off}


def _groups(B: Board, P: dict) -> dict:
    if P.get("groups"):
        return P["groups"]
    g = defaultdict(list)
    for f in B.fps:
        s = (f.GetSheetname() or "").lower()
        if re.search(r"power|motor|switch|buck|boost|smps|driver", s):
            g["switching"].append(f.GetReference())
        elif re.search(r"analog|adc|audio|sensor", s):
            g["analog"].append(f.GetReference())
    return dict(g) if len(g) == 2 else {}


def _members(B: Board, P: dict) -> dict:
    """{ref: its group}; a part two groups' patterns match belongs to the first by name."""
    member = {}
    for name, pats in sorted(_groups(B, P).items()):
        for r in B.by_ref:
            if r not in member and E.matches(r, pats):
                member[r] = name
    return member


@E.measurer(SIDE, "place", "zone_separation", "hot_spacing")
def m_groups_heat(B: Board, P: dict) -> dict:
    member = _members(B, P)
    gap = float(P["group_gap_mm"])
    g = Grid(max(5.0, gap))
    for r in sorted(member):                   # boxes grown by half the gap: a pair closer than it shares a cell
        g.add(_grow(B.courtyard(r), gap / 2), r)
    sep = sum(max(0.0, gap - _box_gap(B.courtyard(a), B.courtyard(b))) for a, b in g.pairs() if member[a] != member[b])
    hot = sorted(r for r in B.by_ref if E.matches(r, P.get("hot") or []))
    hs = 0.0
    for i, a in enumerate(hot):
        for b in hot[i + 1:]:
            pa, pb = B.by_ref[a].GetPosition(), B.by_ref[b].GetPosition()
            hs += max(0.0, P["hot_gap_mm"] - math.hypot(mm(pa.x - pb.x), mm(pa.y - pb.y)))
    return {"zone_separation": round(sep, 2), "hot_spacing": round(hs, 2)}


@E.measurer(SIDE, "place", "airwire_crossings", "ratsnest_mm")
def m_ratsnest(B: Board, P: dict) -> dict:
    """Routability proxies: a minimum spanning tree per signal net (ground left to its pour); its length and
    how often its lines cross lines of other nets."""
    lines, total = [], 0.0
    for net, pts in sorted(B.pads_by_net().items()):
        if len(pts) < 2 or is_ground(net):
            continue
        tree, rest = [0], list(range(1, len(pts)))
        best = {j: (math.hypot(pts[0][1] - pts[j][1], pts[0][2] - pts[j][2]), 0) for j in rest}
        while rest:
            j = min(rest, key=lambda k: best[k][0])
            d, i = best[j]
            rest.remove(j)
            tree.append(j)
            total += d
            lines.append((net, (pts[i][1], pts[i][2], pts[j][1], pts[j][2])))
            for k in rest:
                dk = math.hypot(pts[j][1] - pts[k][1], pts[j][2] - pts[k][2])
                if dk < best[k][0]:
                    best[k] = (dk, j)
    g = Grid(10.0)
    for net, s in lines:
        g.add(_sbox(s), (net, s))
    return {"airwire_crossings": sum(1 for (na, a), (nb, b) in g.pairs() if na != nb and _cross(a, b)),
            "ratsnest_mm": round(total, 1)}


# ----------------------------------------------------------------------------- measurers: copper
@E.measurer(SIDE, "routed", "drc_errors", "unrouted", "silk_on_pads")
def m_drc(B: Board, P: dict) -> dict:
    d = B.drc
    errs = sum(1 for v in d.get("violations", []) if v.get("severity") == "error" and v.get("type") in COPPER_DRC
               and any(str(i.get("description", "")).startswith(("Track", "Via", "Arc")) for i in v.get("items", [])))
    silk = sum(1 for v in d.get("violations", []) if v.get("type") == "silk_over_copper")
    return {"drc_errors": errs, "unrouted": len(d.get("unconnected_items", [])), "silk_on_pads": silk}


@E.measurer(SIDE, "routed", "vias", "length", "crossings", "tight_spacing", "fab_minimums")
def m_copper(B: Board, P: dict) -> dict:
    fab = FABS[P["fab"]]
    segs = B.segs
    bad = sum(1 for *_, w in segs if w < fab["track"] - 1e-6)
    bad += sum(1 for _, _, _, d, drill in B.vias if drill < fab["via_drill"] - 1e-6 or d < fab["via_pad"] - 1e-6
               or (d - drill) / 2 < fab["annular"] - 1e-6)
    pref = P["preferred_gap_mm"]
    reach = max(pref, fab["gap"]) / 2      # boxes grown by half the gap on each side: a close pair shares a cell
    g = Grid()
    for s in segs:
        g.add(_sbox(s[2], s[3] / 2 + reach), s)
    for net, x, y, d, _ in B.vias:         # a via is a dot on every copper layer (layer None)
        g.add(_sbox((x, y, x, y), d / 2 + reach), (net, None, (x, y, x, y), d))
    crossings = tight = 0
    for (na, la, a, wa), (nb, lb, b, wb) in g.pairs():
        if na == nb:
            continue
        if la != lb and la is not None and lb is not None:
            crossings += _cross(a, b)
            continue
        gap = _seg_dist(a, b) - wa / 2 - wb / 2
        if gap < fab["gap"] - 1e-6:
            bad += 1
        elif gap < pref - 1e-6:
            tight += 1
    far = max(pref, fab["gap"])            # pads past this gap can't count either way
    gp = Grid()
    for f in B.fps:
        for p in f.Pads():
            gp.add(_grow(_bb(p), far), p)
    shapes = {}
    vias = [(net, None, (x, y, x, y), d) for net, x, y, d, _ in B.vias]   # a via meets a pad on any layer
    for net, on, s, w in segs + vias:
        for p in gp.near(_sbox(s, w / 2 + far)):
            lay = on if on is not None else next((c for c in (pcbnew.F_Cu, pcbnew.B_Cu) if p.IsOnLayer(c)), None)
            if p.GetNetname() == net or lay is None or not p.IsOnLayer(lay):
                continue
            if _seg_box_dist(s, _bb(p)) - w / 2 >= far - 1e-6:
                continue
            k = (id(p), lay)                           # the pad's own outline: round corners are not copper
            if k not in shapes:
                shapes[k] = p.GetEffectivePolygon(lay, pcbnew.ERROR_INSIDE)
            seg = pcbnew.SEG(pcbnew.VECTOR2I(pcbnew.FromMM(s[0]), pcbnew.FromMM(s[1])),
                             pcbnew.VECTOR2I(pcbnew.FromMM(s[2]), pcbnew.FromMM(s[3])))
            gap = math.sqrt(shapes[k].SquaredDistanceToSeg(seg)) / 1e6 - w / 2
            if gap < fab["gap"] - 1e-6:
                bad += 1
            elif gap < pref - 1e-6:
                tight += 1
    return {"vias": len(B.vias), "length": round(sum(math.hypot(s[2] - s[0], s[3] - s[1]) for _, _, s, _ in segs), 1),
            "crossings": crossings, "tight_spacing": tight, "fab_minimums": bad}


def silk_texts(B: Board) -> list:
    """[(silk layer, box)] of visible reference / value texts and board texts on silkscreen."""
    out = []
    for f in B.fps:
        for t in (f.Reference(), f.Value()):
            if t.IsVisible() and t.GetLayer() in (pcbnew.F_SilkS, pcbnew.B_SilkS):
                out.append((t.GetLayer(), _bb(t)))
    for d in B.b.GetDrawings():
        if d.GetClass() in ("PCB_TEXT", "PCB_TEXTBOX") and d.GetLayer() in (pcbnew.F_SilkS, pcbnew.B_SilkS):
            out.append((d.GetLayer(), _bb(d)))
    return out


@E.measurer(SIDE, "routed", "copper_over_text")
def m_text(B: Board, P: dict) -> dict:
    g = Grid()
    for lay, box in silk_texts(B):
        g.add(box, (lay, box))
    n = 0
    for net, lay, s, w in B.segs:
        side = {pcbnew.F_Cu: pcbnew.F_SilkS, pcbnew.B_Cu: pcbnew.B_SilkS}.get(lay)
        if side is not None and any(tl == side and _seg_box_dist(s, box) < w / 2 for tl, box in g.near(_sbox(s, w))):
            n += 1
    for net, x, y, d, _ in B.vias:
        r = d / 2
        if any(box[0] - r <= x <= box[2] + r and box[1] - r <= y <= box[3] + r for _, box in g.near(_sbox((x, y, x, y), r))):
            n += 1
    return {"copper_over_text": n}


@E.measurer(SIDE, "routed", "acute_angles", "right_angles")
def m_corners(B: Board, P: dict) -> dict:
    ends = defaultdict(list)
    for net, lay, s, _ in B.segs:
        a, b = (round(s[0], 3), round(s[1], 3)), (round(s[2], 3), round(s[3], 3))
        if a != b:
            ends[(net, lay, a)].append(b)
            ends[(net, lay, b)].append(a)
    acute = right = 0
    for (_, _, p), o in ends.items():
        if len(o) != 2:
            continue
        v1, v2 = (o[0][0] - p[0], o[0][1] - p[1]), (o[1][0] - p[0], o[1][1] - p[1])
        c = (v1[0] * v2[0] + v1[1] * v2[1]) / (math.hypot(*v1) * math.hypot(*v2))
        ang = math.degrees(math.acos(max(-1.0, min(1.0, c))))
        acute += ang < 89.5
        right += 89.5 <= ang < 90.5
    return {"acute_angles": acute, "right_angles": right}


@E.measurer(SIDE, "routed", "keepout_copper")
def m_keepouts(B: Board, P: dict) -> dict:
    rects = [tuple(map(float, r)) for r in P.get("keepouts") or []]
    holes = []                               # (net, the hole's centre line, its radius), slots included
    for f in B.fps:
        for p in f.Pads() if is_hole(f) else ():
            if p.GetDrillSize().x > 0:
                h = p.GetEffectiveHoleShape()
                a, b = h.GetSeg().A, h.GetSeg().B
                holes.append((p.GetNetname(), (mm(a.x), mm(a.y), mm(b.x), mm(b.y)), mm(h.GetWidth()) / 2))
    hk = P["hole_keepout_mm"]

    def hit(s, half, net):
        return any(_seg_box_dist(s, r) < half for r in rects) or \
            any((not hn or hn != net) and _seg_dist(s, hs) - hr < half + hk for hn, hs, hr in holes)
    n = sum(1 for net, _, s, w in B.segs if hit(s, w / 2, net))
    n += sum(1 for net, x, y, d, _ in B.vias if hit((x, y, x, y), d / 2, net))
    for z in B.b.Zones():                    # a pour reaching into a keep-out (filled area as saved)
        if z.GetIsRuleArea():
            continue
        for lid in z.GetLayerSet().CuStack():
            for r in rects:
                box = pcbnew.SHAPE_POLY_SET()
                box.NewOutline()
                for x, y in ((r[0], r[1]), (r[2], r[1]), (r[2], r[3]), (r[0], r[3])):
                    box.Append(pcbnew.FromMM(x), pcbnew.FromMM(y))
                fill = pcbnew.SHAPE_POLY_SET(z.GetFilledPolysList(lid))
                fill.BooleanIntersection(box)
                n += fill.Area() / 1e12 > 0.01
    return {"keepout_copper": n}


def _pairs(B: Board) -> list:
    from .._copper.pcb.guided.model import dp_complement
    names = sorted({n for n, *_ in B.segs})
    seen, out = set(), []
    for n in names:
        m = dp_complement(n)
        if m and m in names and n not in seen:
            seen |= {n, m}
            out.append((n, m))
    return out


@E.measurer(SIDE, "routed", "return_path")
def m_return_path(B: Board, P: dict) -> dict:
    zones = defaultdict(list)
    for z in B.b.Zones():
        if not z.GetIsRuleArea() and is_ground(z.GetNetname()):
            for lay in z.GetLayerSet().CuStack():
                zones[lay].append(z)
    fast = {n for p in _pairs(B) for n in p}
    bad = 0.0
    for net, lay, s, _ in B.segs:
        if (net not in fast and not E.matches(net, P.get("high_speed") or [])) or lay not in B.copper:
            continue
        i = B.copper.index(lay)
        refs = [B.copper[j] for j in (i - 1, i + 1) if 0 <= j < len(B.copper)]
        L = math.hypot(s[2] - s[0], s[3] - s[1])
        n = max(1, int(L / 0.5))
        for k in range(n):
            t = (k + 0.5) / n
            pt = pcbnew.VECTOR2I(pcbnew.FromMM(s[0] + t * (s[2] - s[0])), pcbnew.FromMM(s[1] + t * (s[3] - s[1])))
            if not any(z.HitTestFilledArea(rl, pt) for rl in refs for z in zones.get(rl, [])):
                bad += L / n
    return {"return_path": round(bad, 2)}


@E.measurer(SIDE, "routed", "diff_pair_skew", "crystal")
def m_lengths(B: Board, P: dict) -> dict:
    length, vias = defaultdict(float), defaultdict(int)
    for net, _, s, _ in B.segs:
        length[net] += math.hypot(s[2] - s[0], s[3] - s[1])
    for net, *_ in B.vias:
        vias[net] += 1
    skew = sum(abs(length[a] - length[b]) + abs(vias[a] - vias[b]) for a, b in _pairs(B))
    if "xtal" not in B.side:
        m_crystal(B, P)
    base, xnets = B.side["xtal"]
    mismatch = sum(abs(length[a] - length[b]) for a, b in xnets)
    return {"diff_pair_skew": round(skew, 2), "crystal": round(base + mismatch, 2)}


@E.measurer(SIDE, "routed", "impedance_mismatch")
def m_impedance(B: Board, P: dict) -> dict:
    if not P.get("impedance"):
        return {"impedance_mismatch": 0.0}
    from .layout_checks import impedance_findings
    r = impedance_findings(B.path, B.segs, P["impedance"], float(P["impedance_tolerance_pct"]))
    # a candidate's pours may not be made yet: a track with no plane under it counts by the figure it would have
    return {"impedance_mismatch": round(sum(f["length_mm"] for f in r["findings"]
                                            if not (f["ok"] if f["ok"] is not None else f["if_plane_ok"])), 2)}


COPPER_CHECKS = ("track_current", "via_current", "spoke_current", "ir_drop")


def _schematic(pcb: str):
    sch = Path(pcb).with_suffix(".kicad_sch")
    return sch if sch.exists() and Path(pcb).with_suffix(".kicad_pro").exists() else None


@E.measurer(SIDE, "routed", "copper_overload")
def m_copper_current(B: Board, P: dict) -> dict:
    sch = _schematic(B.path)
    if sch is None:
        return {"copper_overload": 0}
    from ..checks.copper_check import check_copper
    r = check_copper(str(sch))
    return {"copper_overload": sum(1 for f in r["findings"] if f["check"] in COPPER_CHECKS and not f["ok"])}


def with_part_heat(pcb: str, cons: dict) -> tuple[dict, dict | None]:
    """The constraints with the parts check_part_heat finds dissipating params.hot_w or more added to
    params.hot (so the placer and hot_spacing keep them apart), and that check's result."""
    if _schematic(pcb) is None:
        return cons, None
    from .layout_checks import check_part_heat
    try:
        heat = check_part_heat(pcb, hot_w=float(cons["params"]["hot_w"]))
    except (ValueError, KeyError, FileNotFoundError) as e:
        return cons, {"error": f"{type(e).__name__}: {e}"}
    if heat["hot"]:
        cons = {**cons, "params": {**cons["params"], "hot": sorted(set(cons["params"]["hot"]) | set(heat["hot"]))}}
    return cons, heat


def measure(board_path: str, cons: dict, routed: bool = True) -> dict:
    B = Board(board_path)
    return E.measure(SIDE, B, cons, ("place", "routed") if routed else ("place",))


# ----------------------------------------------------------------------------- candidates
def strip_tracks(pcb: str) -> int:
    """Delete every unlocked track and arc, the vias they end on, and the teardrops that went with them. A via
    no track reaches (stitching, a shield fence, a thermal via under a pad) stays: the router would not put it
    back."""
    b = pcbnew.LoadBoard(pcb)
    ends = defaultdict(list)                 # track ends by 1 mm cell
    for t in b.GetTracks():
        if t.GetClass() != "PCB_VIA" and not t.IsLocked():
            for q in (t.GetStart(), t.GetEnd()):
                ends[(q.x // 1000000, q.y // 1000000)].append(q)

    def reached(v):
        c, r = v.GetPosition(), v.GetWidth(pcbnew.F_Cu) / 2
        return any(math.hypot(q.x - c.x, q.y - c.y) <= r for dx in (-1, 0, 1) for dy in (-1, 0, 1)
                   for q in ends[(c.x // 1000000 + dx, c.y // 1000000 + dy)])
    n = 0
    for t in list(b.GetTracks()):
        if not t.IsLocked() and (t.GetClass() != "PCB_VIA" or reached(t)):
            b.Delete(t)
            n += 1
    for z in list(b.Zones()):
        if z.IsTeardropArea():
            b.Delete(z)
    save_board(b, pcb)
    return n


def _reach(pcb: str) -> float:
    """Half the widest track or via the project's net classes draw, mm (0.3 if the project doesn't say)."""
    try:
        classes = json.loads(Path(pcb).with_suffix(".kicad_pro").read_text(encoding="utf-8"))["net_settings"]["classes"]
    except (OSError, ValueError, KeyError, TypeError):
        return 0.3
    sizes = [c[k] for c in classes if isinstance(c, dict) for k in ("via_diameter", "track_width")
             if isinstance(c.get(k), (int, float))] if isinstance(classes, list) else []
    return max(sizes, default=0.6) / 2


def router_regions(pcb: str, P: dict, avoid_text: bool) -> list:
    """The constraints as router regions: keep-outs and mounting-hole clearance forbidden (grown by half the
    widest track or via, as the router keeps only track centres out); with avoid_text,
    silkscreen text on an outer layer made 4x as expensive to cross on that layer."""
    B = Board(pcb)
    reach = _reach(pcb)      # the router keeps track centres out: grown so no track or via edge gets in
    out = [{"rect": list(_grow([float(v) for v in r], reach)), "forbid": True, "name": f"keepout {i}"}
           for i, r in enumerate(P.get("keepouts") or [])]
    hk = float(P["hole_keepout_mm"])
    for f in B.fps:
        if is_hole(f) and hk > 0:
            for p in f.Pads():
                r = {"rect": list(_grow(_bb(p), hk + reach)), "forbid": True, "name": f"hole {f.GetReference()}"}
                if p.GetNetname():
                    r["except"] = [p.GetNetname()]
                out.append(r)
    if avoid_text:
        for lay, box in silk_texts(B):
            out.append({"rect": list(box), "cost": 4.0, "layers": ["F.Cu" if lay == pcbnew.F_SilkS else "B.Cu"],
                        "name": "silkscreen text"})
    return out


def place_worker(spec: dict) -> dict:
    from ..pcb.layout import auto_place
    strip_tracks(spec["pcb"])
    r = auto_place(spec["pcb"], constraints=spec.get("placer_constraints") or None, optimize="anneal",
                   rules=spec.get("placer_rules") or None, **spec["settings"])
    return {"placer": {"unplaced": r.get("unplaced"), "overlaps": r.get("overlaps_after"),
                       "ratsnest_mm": [r.get("ratsnest_before_mm"), r.get("ratsnest_after_mm")]},
            "counts": measure(spec["pcb"], spec["cons"], routed=False)}


def fab_rules(pcb: str, fab: dict) -> int:
    """Raise the project file beside `pcb` (a copy: a candidate, or the board as it is, so both are checked
    under the same rules) to the fab's minimums, so the router never draws what fab_minimums rejects: each net class's track and diff-pair widths, clearance and diff-pair gap,
    via drill and via diameter (drill plus both annular rings at least), and the board's own minimum track,
    clearance, via and annular ring. Returns the number of values raised."""
    pro = Path(pcb).with_suffix(".kicad_pro")
    try:
        d = json.loads(pro.read_text(encoding="utf-8"))
        classes = d["net_settings"]["classes"]
    except (OSError, ValueError, KeyError, TypeError):
        return 0
    n = 0

    def lift(c, k, lo):
        nonlocal n
        if isinstance(c, dict) and isinstance(c.get(k), (int, float)) and c[k] < lo - 1e-9:
            c[k], n = round(lo, 4), n + 1
    classes = [c for c in classes if isinstance(c, dict)] if isinstance(classes, list) else []
    for c in classes:
        for k, lo in (("track_width", fab["track"]), ("diff_pair_width", fab["track"]), ("clearance", fab["gap"]),
                      ("diff_pair_gap", fab["gap"]), ("via_drill", fab["via_drill"])):
            lift(c, k, lo)
    # a class with no drill of its own drills what Default does (KiCad's inheritance), and at least the fab's
    dflt = next((c["via_drill"] for c in classes if c.get("name") == "Default"
                 and isinstance(c.get("via_drill"), (int, float))), fab["via_drill"])
    for c in classes:
        drill = c["via_drill"] if isinstance(c.get("via_drill"), (int, float)) else max(dflt, fab["via_drill"])
        lift(c, "via_diameter", max(fab["via_pad"], drill + 2 * fab["annular"]))
    rules = ((d.get("board") or {}).get("design_settings") or {}).get("rules")
    for k, lo in (("min_track_width", fab["track"]), ("min_clearance", fab["gap"]),
                  ("min_via_diameter", fab["via_pad"]), ("min_via_annular_width", fab["annular"])):
        lift(rules, k, lo)
    if n:
        write_text(pro, json.dumps(d, indent=2))
    return n


def route_worker(spec: dict) -> dict:
    from ..pcb.guided_route import route_board
    s = dict(spec["settings"])
    avoid = bool(s.pop("avoid_text", False))
    plan = {"global": {"time_budget_s": spec["budget_s"], **s}}
    fab_rules(spec["pcb"], FABS[spec["cons"]["params"]["fab"]])
    regions = router_regions(spec["pcb"], spec["cons"]["params"], avoid)
    if regions:
        plan["regions"] = regions
    teardrops = any(z.IsTeardropArea() for z in pcbnew.LoadBoard(spec["pcb"]).Zones())
    strip_tracks(spec["pcb"])
    r = route_board(spec["pcb"], ripup="none", plan=plan)
    if teardrops:                 # the board had them: the candidate gets them on its own tracks
        from ..pcb.pcb_vias_arcs import generate_teardrops
        generate_teardrops(spec["pcb"])
    if any(not z.GetIsRuleArea() for z in pcbnew.LoadBoard(spec["pcb"]).Zones()):
        from ..pcb.routing import _fill
        _fill(spec["pcb"])     # the candidate is measured, and written, with its pours filled
    return {"router": {"routed": r.get("routed"), "total": r.get("total"), "failed": len(r.get("failed") or [])},
            "counts": measure(spec["pcb"], spec["cons"], routed=True)}


def _place_score(counts: dict, cons: dict, base: dict) -> dict:
    """Placement stage ranking: hard limits of the placement terms first, then their penalties plus the
    routability proxies (params.proxy_weights)."""
    s = E.score(counts, cons, base)
    proxy = sum(w * float(counts.get(k) or 0) for k, w in cons["params"]["proxy_weights"].items())
    return {"hard_failures": s["hard_failures"], "worse_than_current": s["worse_than_current"],
            "total": round(s["total"] + proxy, 3)}


def _placer_inputs(pcb: Path, P: dict) -> tuple[dict, dict]:
    """The constraints as the placer's own rules: keep-outs hard; heat sources and function groups (switching /
    analog) soft; decap / crystal limits."""
    pc = {}
    B = Board(str(pcb))
    if P.get("keepouts"):
        pc["keepouts"] = [list(map(float, r)) for r in P["keepouts"]]
    if P.get("hot"):
        refs = sorted(r for r in B.by_ref if E.matches(r, P["hot"]))
        if refs:
            pc["hot"], pc["hot_spacing_mm"] = refs, float(P["hot_gap_mm"])
    member = _members(B, P)
    groups = [sorted(r for r in member if member[r] == n) for n in sorted(set(member.values()))]
    if any(len(g) > 1 for g in groups):        # each group kept together
        pc["together"] = [g for g in groups if len(g) > 1]

    def size(r):
        x0, y0, x1, y1 = B.courtyard(r)
        return math.hypot(x1 - x0, y1 - y0) / 2

    # and every part kept group_gap_mm clear of each other group's biggest part (centre to centre, plus both
    # half-diagonals): parts x groups pairs, not parts x parts
    apart = {}
    for i, g in enumerate(groups):
        anchor = max(g, key=lambda r: (size(r), r))
        for h in groups[:i] + groups[i + 1:]:
            for r in h:
                apart[tuple(sorted((anchor, r)))] = round(float(P["group_gap_mm"]) + size(anchor) + size(r), 3)
    if apart:
        pc["apart"] = [{"refs": list(k), "min_mm": d} for k, d in sorted(apart.items())]
    return pc, {"decap_max_mm": float(P["decap_max_mm"]), "crystal_max_mm": float(P["crystal_max_mm"])}


def _int(name, v, lo, hi):
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise ValueError(f"{name} must be a whole number from {lo} to {hi}, got {v!r}")


@mcp.tool()
def explore_layouts(board_path: str, candidates: int = 8, place: bool = False, placements: int = 6,
                    keep: int = 2, constraints: dict | None = None, budget_s: int = 60, workers: int = 0,
                    apply: bool = False, out_dir: str | None = None, sides: str = "top") -> dict:
    """Make many layout candidates with auto_place and route_board, score each against the layout
    constraints, keep the best. Nothing is written unless apply=True.
    candidates (1..32): routed candidates in all, spread over the kept placements, each routed from scratch
      with one of the router plan variants (default, cheap / few vias, avoid silkscreen text, straight,
      thorough, ...); the constraints' keep-outs and mounting-hole clearances are passed to the router.
    place: also try new placements: `placements` (1..24) auto_place runs (different seeds / efforts, with the
      constraints' keep-outs, heat sources and decap / crystal limits) plus the current placement, ranked on
      the placement terms and routability; the best `keep` (1..8) are routed. sides: "both" lets them use the
      bottom too, as auto_place does.
    constraints: overrides on top of the project's (get_layout_constraints shows them):
      {"weights": {term: w}, "hard": [term], "soft": [term], "params": {...}}.
    budget_s (5..600): router budget per candidate. workers: candidates run at once (0 = CPUs / 2).
    apply: write the best candidate to the board, after a checkpoint, if it makes no hard limit worse than the
      board has it now and scores better than the board as it is.
    Returns each candidate's score with every term on its own, the best one and where its files are."""
    check_not_open(board_path)
    pcb = Path(board_path)
    if pcb.suffix != ".kicad_pcb" or not pcb.exists():
        raise FileNotFoundError(f"{board_path} is not an existing .kicad_pcb")
    for name, v, lo, hi in (("candidates", candidates, 1, 32), ("placements", placements, 1, 24),
                            ("keep", keep, 1, 8), ("budget_s", budget_s, 5, 600), ("workers", workers, 0, 64)):
        _int(name, v, lo, hi)
    for name, v in (("place", place), ("apply", apply)):
        if not isinstance(v, bool):
            raise ValueError(f"{name} must be true or false")
    if sides not in SIDES:
        raise ValueError(f"sides must be 'top' or 'both', got {sides!r}")
    cons, heat = with_part_heat(str(pcb), E.load(str(pcb), SIDE, constraints))
    t0 = time.time()
    work = Path(out_dir).resolve() if out_dir else Path(tempfile.mkdtemp(prefix="tw-explore-"))
    workers = workers or max(1, (os.cpu_count() or 2) // 2)

    p0 = str(E.copy_design(str(pcb), work / "p0-current"))
    fab_rules(p0, FABS[cons["params"]["fab"]])    # the board as it is, checked under the rules candidates get
    if any(not z.GetIsRuleArea() for z in pcbnew.LoadBoard(p0).Zones()):
        from ..pcb.routing import _fill
        _fill(p0)        # scored with its pours filled, as every candidate is
    base = measure(p0, cons)
    cur = E.score(base, cons)
    kept = [{"name": "p0-current", "pcb": p0}]
    place_rows = []
    if place:
        pc, rules = _placer_inputs(pcb, cons["params"])
        vs = E.variants(SIDE, "place")
        specs = [{"worker": "kicad_mcp.explore.explore_pcb:place_worker", "name": f"p{i + 1}-{vs[i % len(vs)][0]}",
                  "pcb": str(E.copy_design(str(pcb), work / f"p{i + 1}-{vs[i % len(vs)][0]}")), "cons": cons,
                  "settings": {**vs[i % len(vs)][1], "sides": sides, "seed": vs[i % len(vs)][1].get("seed", 0) + len(vs) * (i // len(vs))},
                  "placer_constraints": pc, "placer_rules": rules} for i in range(placements)]
        rows = [{"name": "p0-current", "pcb": p0, "counts": measure(p0, cons, routed=False)}]
        for spec, r in zip(specs, E.run_all(specs, workers, work / "_runs")):
            rows.append({**r, "pcb": spec["pcb"]})
        for r in rows:
            if "error" not in r:
                r["place_score"] = _place_score(r["counts"], cons, base)
            place_rows.append({k: r[k] for k in ("name", "place_score", "counts", "placer", "error", "seconds")
                               if k in r})
        ok = sorted((r for r in rows if "error" not in r), key=lambda r: E.rank_key(r["place_score"], r["name"]))
        kept = [{"name": r["name"], "pcb": r["pcb"]} for r in ok[:keep]] or kept

    plans = E.variants(SIDE, "route")
    specs = []
    for j in range(candidates):      # exactly `candidates`, dealt round the kept placements
        p, k = kept[j % len(kept)], j // len(kept)
        vname, settings = plans[k % len(plans)]
        name = f"{p['name']}-{vname}" + (f"-{k // len(plans)}" if k >= len(plans) else "")
        specs.append({"worker": "kicad_mcp.explore.explore_pcb:route_worker", "name": name,
                      "pcb": str(E.copy_design(p["pcb"], work / name)), "cons": cons, "settings": settings,
                      "budget_s": budget_s, "timeout": 10 * budget_s + 1800})
    runs = E.run_all(specs, workers, work / "_runs")
    rows = [E.scored(r, cons, base, pcb=spec["pcb"], router=r.get("router")) for spec, r in zip(specs, runs)]
    return {"constraints": {"sources": cons["sources"], "hard": cons["hard"]}, "part_heat": heat,
            "placements": place_rows,
            **E.choose(rows, cur, pcb, "pcb", apply, after=forget), "work_dir": str(work),
            "seconds": round(time.time() - t0, 1)}


@mcp.tool()
def get_layout_constraints(path: str, side: str = "pcb") -> dict:
    """The layout constraints in force for a board (side='pcb', path: the .kicad_pcb) or its schematic sheets
    (side='schematic'): every term with its weight, whether it is a hard limit (a candidate breaking it is
    rejected) and what it counts, the parameters, and which files set them (built-in defaults, then
    intent.json's "layout" block, then <project>/boardman_constraints.json). explore_layouts and
    explore_schematic score against these."""
    if side == "schematic":
        from . import explore_sch  # noqa: F401  (registers the schematic terms)
    return E.describe(side, E.load(path, side))
