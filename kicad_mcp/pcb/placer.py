"""Connectivity-driven automatic placement.

Ported from claynicholson/copper-kicad-mcp (src/copper_kicad/pcb/place.py) and changed here since, MIT License, Copyright (c) 2026 Clay Nicholson.
See THIRD_PARTY_NOTICES.md. Original module docstring follows.

Connectivity-driven automatic placement (pure Python, no pcbnew).

Input is ``board.read(pr, what=['geom'])`` — footprints with their local
(unrotated, front-side) courtyard box and pads. Output is a list of
``{ref, x, y, rot, side}`` moves for the worker's ``place`` op.

Strategy (what a careful human does first):
  1. roles: connectors, main MCU/IC, regulators, crystals, decoupling caps
     (attached to the IC power pin they serve), crystal load caps,
     pull-ups / series parts (attached to their IC pin), everything else;
  2. connectors go on the board edge, mouth facing out, power input first;
  3. the main IC goes to the centre of the free area, other ICs and
     regulators by wirelength;
  4. attached parts hug the pin they serve; the rest are placed greedily by
     wirelength to what is already placed; then two refinement passes;
  5. courtyard-legal everywhere (no overlaps, inside the outline with edge
     clearance, around mounting holes), 0.5 mm grid, rotations 0/90/180/270.

Score = total ratsnest length (sum of per-net minimum spanning trees).
"""
from __future__ import annotations

import math
import re

from ..kicad.sexpr import NEAR



class _holes:  # from copper's pcb/holes.py
    _HOLE_RE = re.compile(r"(^|:)\s*mounting_?hole", re.I)

    @staticmethod
    def is_hole(footprint_id, ref: str = "") -> bool:
        return bool(_holes._HOLE_RE.search(footprint_id or ""))

GROUND_RE = re.compile(r"^/?(.*/)?(GND\w*|\w*GND|VSS\w*|0V|EARTH|COM)$", re.I)
POWER_RE = re.compile(r"^/?(.*/)?(\+.*|.*VCC.*|.*VDD.*|.*VBUS.*|.*VIN.*|.*VBAT.*|.*VSYS.*|.*3V3.*|.*5V.*|.*12V.*|"
                      r".*1V8.*|.*VOUT.*|.*VREG.*|.*VMOT.*|.*PWR.*)$", re.I)
REG_RE = re.compile(r"(1117|LDO|78\d\d|79\d\d|LM317|AP21\d\d|XC62\d\d|MCP17\d\d|TLV7\d|RT9\d|ME6211|HT7\d|"
                    r"REG|BUCK|BOOST|MP1584|MP2\d\d\d|TPS\d|LM2596|SY8\d|AP3\d\d\d|LP29\d\d|NCP1\d\d)", re.I)


MOUNT_PAD = re.compile(r"M(P|\d+)?$")       # a pad that holds a connector down and carries nothing, as KiCad's library names it
SIDES = ("top", "both")     # auto_place's sides: the top only, or both


def is_hole(fpid: str, ref: str = "") -> bool:
    """A mounting hole: nothing can stand under or over it."""
    return _holes.is_hole(fpid) or bool(re.match(r"M?H\d", ref))


def is_crystal(ref: str, fpid: str) -> bool:
    fpl = fpid.lower()
    return re.sub(r"\d.*$", "", ref).upper() == "Y" or "crystal" in fpl or "oscillator" in fpl or "resonator" in fpl


def is_ground(net: str) -> bool:
    return bool(net) and bool(GROUND_RE.match(net))


def is_power(net: str) -> bool:
    return bool(net) and not is_ground(net) and bool(POWER_RE.match(net))


def cap_farads(v: str) -> float | None:
    m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*([pnuµm]?)(\d*)\s*F?", v or "", re.I)
    if not m:
        return None
    num = float(m.group(1) + ("." + m.group(3) if m.group(3) else ""))
    mult = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "m": 1e-3, "": 1e-6}[m.group(2).lower() if m.group(2) else ""]
    return num * mult


def tf(lx, ly, rot):
    """local → board offset for KiCad rotation (deg, CCW on screen, y down)."""
    r = int(round(rot)) % 360
    if r == 0:
        return lx, ly
    if r == 90:
        return ly, -lx
    if r == 180:
        return -lx, -ly
    if r == 270:
        return -ly, lx
    a = math.radians(rot)
    c, s = math.cos(a), math.sin(a)
    return lx * c + ly * s, -lx * s + ly * c


def snap(v, g=0.5):
    return round(round(v / g) * g, 4)


class Part:
    def __init__(self, d):
        self.ref = d["ref"]
        self.d = d
        self.value = d.get("value", "")
        self.fpid = d.get("footprint", "")
        lb = d.get("lbbox") or d.get("lbody") or [-1, -1, 1, 1]
        if lb[2] - lb[0] <= 0 or lb[3] - lb[1] <= 0:
            lb = [-0.5, -0.5, 0.5, 0.5]
        self.lbox = lb
        self.cut = d.get("lrects") or []      # the courtyard as boxes, where it is less than its whole box
        self.pads = [p for p in d.get("pad_list", []) if "lx" in p]
        self.x, self.y, self.rot = d["x"], d["y"], d.get("rot", 0)
        self.side = d.get("side", "top")
        self.fixed = bool(d.get("locked")) or "board_only" in (d.get("flags") or [])
        self.role = "other"
        self.anchor = None          # (Part, pad dict) this part should hug
        self.near = d.get("near")   # "REF.number" the user gave (field NEAR)
        self.nets = {p["net"] for p in self.pads if p.get("net")}
        self.placed = False
        self.edge_hint = d.get("edge_hint")   # local [x,y] of the footprint's "PCB Edge" marker
        self.overhang = None                  # board edge this part may overhang (connector mouths)
        self.antenna = d.get("antenna")       # RF module antenna region {'side','rect'} (local mm)
        self.stage = None                     # ref of the switching regulator whose power stage this is
        self._fine = None
        self.pinned = False                   # constraints.side says which side
        self.both = is_hole(self.fpid, self.ref)    # blocks both sides whole: a hole, a keep-out of both
        self.sides = (self.side,)             # the sides the search may put it on
        self.if_no_room = False               # big: the other side is its last resort
        self._thru = None
        self._boxes = {}
        self.avoid = set()                    # refs this part must not be anchored to (an explicit 'apart')

    def prefix(self):
        return re.sub(r"\d.*$", "", self.ref).upper()

    def through(self) -> list:
        """(x, y, half its larger side) of each pad that goes through the board."""
        if self._thru is None:
            self._thru = [(p["lx"], p["ly"], max(p.get("w", 0), p.get("h", 0)) / 2) for p in self.pads
                          if p.get("type") in ("tht", "npth")]
        return self._thru

    def far(self) -> list:
        """(x, y, half its width, half its height) of each pad on the other side alone: the copper opposite a chip's thermal pad, joined to it by vias."""
        return [(p["lx"], p["ly"], p.get("w", 0) / 2, p.get("h", 0) / 2) for p in self.pads if p.get("far")]

    def leads(self) -> bool:
        """Whether a pin of it goes through the board. The vias under a chip's thermal pad are none: they are drawn as
        pads of its number, and turn over with the chip."""
        flat = {p.get("num") for p in self.pads if p.get("type") == "smd"}
        return any(p.get("type") == "npth" or p.get("type") == "tht" and p.get("num") not in flat for p in self.pads)

    def shape(self, x, y, rot, side) -> list:
        """The courtyard as boxes on the board, for a part at that place."""
        key = rot, side, "cut"
        o = self._boxes.get(key)
        if o is None:
            o = self._boxes[key] = []
            for x0, y0, x1, y1 in self.cut or [self.lbox]:
                (ax, ay), (bx, by) = self.ltf(x0, y0, rot, side), self.ltf(x1, y1, rot, side)
                o.append((min(ax, bx), min(ay, by), max(ax, bx), max(ay, by)))
        return [(x + a, y + b, x + c, y + d) for a, b, c, d in o]

    def meets(self, o, g, x, y, rot, side) -> bool:
        """Whether its courtyard, at that place, comes within g of part o's: their own shapes, their boxes being close."""
        if not self.cut and not o.cut or rot % 90 or o.rot % 90:
            return True
        return any(a[0] < b[2] + g and a[2] + g > b[0] and a[1] < b[3] + g and a[3] + g > b[1]
                   for a in self.shape(x, y, rot, side) for b in o.shape(o.x, o.y, o.rot, o.side))

    def through_hits(self, r, gap, x=None, y=None, rot=None, side=None) -> bool:
        """Whether one of its through pads, or its copper there, comes within gap of rect r: what stops a part on the other side."""
        x = self.x if x is None else x
        y = self.y if y is None else y
        rot = self.rot if rot is None else rot
        lies = rot % 180 == 90
        for lx, ly, w, h in (*((a, b, c, c) for a, b, c in self.through()), *self.far()):
            dx, dy = self.ltf(lx, ly, rot, side)
            w, h = (h, w) if lies else (w, h) if rot % 180 == 0 else (max(w, h),) * 2
            if x + dx - w < r[2] + gap and r[0] < x + dx + w + gap and y + dy - h < r[3] + gap and r[1] < y + dy + h + gap:
                return True
        return False

    def rect(self, x=None, y=None, rot=None, side=None):
        x = self.x if x is None else x
        y = self.y if y is None else y
        rot = self.rot if rot is None else rot
        key = rot, side or self.side
        o = self._boxes.get(key)
        if o is None:
            # all four corners: two opposite corners are only enough for right angles (a locked part
            # at 30° was modelled too small and the placer put parts on top of its pads)
            x0, y0, x1, y1 = self.lbox
            pts = [self.ltf(cx, cy, *key) for cx, cy in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            o = self._boxes[key] = min(xs), min(ys), max(xs), max(ys)
        return x + o[0], y + o[1], x + o[2], y + o[3]

    def pad_pos(self, p, x=None, y=None, rot=None, side=None):
        x = self.x if x is None else x
        y = self.y if y is None else y
        rot = self.rot if rot is None else rot
        dx, dy = self.ltf(p["lx"], p["ly"], rot, side)
        return x + dx, y + dy

    def ltf(self, lx, ly, rot, side=None):
        """Local (front-side, unrotated) offset → board offset. A bottom-side footprint is the
        front geometry mirrored in local y, then rotated (checked against pcbnew pad positions)."""
        return tf(lx, -ly if (side or self.side) == "bottom" else ly, rot)

    def fine_pitch(self) -> bool:
        """A chip (6 pads or more) with pads 0.65 mm apart or closer, middle to middle."""
        if self._fine is None:
            pts = sorted({(round(p["lx"], 3), round(p["ly"], 3)) for p in self.pads})
            self._fine = len(pts) >= 6 and any(
                math.dist(a, b) <= 0.651 for i, a in enumerate(pts) for b in pts[i + 1:i + 200] if b[0] - a[0] <= 0.651)
        return self._fine

    def area(self):
        return (self.lbox[2] - self.lbox[0]) * (self.lbox[3] - self.lbox[1])


def mst_length(points) -> float:
    n = len(points)
    if n < 2:
        return 0.0
    inf = float("inf")
    dist = [inf] * n
    used = [False] * n
    dist[0] = 0
    total = 0.0
    for _ in range(n):
        u = min((i for i in range(n) if not used[i]), key=lambda i: dist[i])
        used[u] = True
        total += dist[u]
        ux, uy = points[u]
        for v in range(n):
            if not used[v]:
                d = math.hypot(points[v][0] - ux, points[v][1] - uy)
                if d < dist[v]:
                    dist[v] = d
    return total


def ratsnest(parts, only_placed=False, skip_nets=()) -> float:
    nets = {}
    for p in parts:
        if only_placed and not p.placed:
            continue
        for pad in p.pads:
            n = pad.get("net")
            if n and n not in skip_nets and not n.startswith("unconnected-"):
                nets.setdefault(n, []).append(p.pad_pos(pad))
    return round(sum(mst_length(v) for v in nets.values()), 1)


def henries(v: str) -> float | None:
    """'33u', '4.7uH', '2u2', '100nH' -> henries; None for anything else (a '600R' ferrite bead)."""
    m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*([pnuµm])(\d*)\s*H?\s*$", v or "", re.I)
    if not m:
        return None
    num = float(m.group(1) + ("." + m.group(3) if m.group(3) else ""))
    return num * {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "m": 1e-3}[m.group(2).lower()]


# ── layout principles: limits and weights (auto_place `rules`) ───────────
# Defaults from the layout sections of switching-regulator datasheets (TI LMR33630 / LM25149,
# ADI AN-136: hot loop of minimum area, switch-node copper minimal), MCU oscillator guidance
# (Microchip, Arrow: crystal and load caps as close as possible to the oscillator pins) and
# decoupling practice (cap at the pin), plus zoning noisy power stages away from clocks.
# name: (default, kind, lowest, highest, what). kind: "mm" / "ratio" / "weight" / "count" (int) /
# "table" ([[fill_below, mm], ...]). A range written (lo, hi) is inclusive; LO_OPEN names exclude lo.
RULES = {
    # hard limits (placement never accepts a state that breaks one more; principles_report lists any left)
    "decap_max_mm": (3.0, "mm", 0, 100, "a decoupling cap's pad to the IC supply pin it serves, at most"),
    "side_change_mm": (1.6, "mm", 0, 50, "sides='both': a change of board side counts as this many mm of wiring"),
    "small_part_mm2": (6.0, "mm2", 0, 500, "sides='both': parts with a bigger courtyard than this, and power stages, are "
                                           "placed before the rest"),
    "crystal_max_mm": (5.0, "mm", 0, 100, "a crystal pad to the MCU oscillator pin, at most"),
    "xtal_cap_max_mm": (3.0, "mm", 0, 100, "a crystal load cap's pad to the crystal pad, at most"),
    "noise_clearance_mm": (10.0, "mm", 0, 500, "switcher inductors / catch diodes to the crystal and its load caps, "
                                               "at least (0 = off)"),
    "stage_ratio": (1.0, "ratio", 0, 20, "a power-stage part's pad to its regulator pin (Cin -> VIN, diode / inductor "
                                         "-> SW), at most this x the part's larger courtyard side"),
    "sw_ratio": (1.0, "ratio", 0, 20, "a switch node's wiring (MST over its pads) at most this x the inductor's larger "
                                      "courtyard side"),
    "loop_ratio": (2.0, "ratio", 0, 20, "a hot-loop perimeter (through the pads) at most this x (input cap's + catch "
                                        "diode's larger courtyard side + the VIN-to-SW pin distance)"),
    "fill_max_ratio": (0.85, "ratio", 0, 1, "fit: the top-side courtyards may take at most this share of the board"),
    "corner_zone_ratio": (0.12, "ratio", 0, 0.5, "fit: a locked part within this share of the board's smaller side "
                                                 "of two edges belongs to that corner and keeps its corner offset"),
    # spacing between courtyards
    "spacing_table": ([[0.2, 1.5], [0.35, 1.0], [0.5, 0.6], [1.01, 0.3]], "table", 0, 50,
                      "default part spacing (mm) by board fill share: first row whose fill_below exceeds the fill"),
    "anchor_gap_mm": (0.25, "mm", 0, 10, "gap between a part and the chip pin it hugs (decap -> IC, Cin -> regulator)"),
    "fine_gap_mm": (0.8, "mm", 0, 10, "that gap round a fine-pitch chip (pads 0.65 mm apart or closer): room for its "
                                      "other pins' tracks and vias to get out between it and its caps"),
    "cluster_gap_mm": (0.4, "mm", 0, 10, "gap inside one cluster (a power stage, parts hugging one chip); never more "
                                         "than the default spacing"),
    "track_clearance_mm": (0.2, "mm", 0, 10, "partial placement: a new part's courtyard clear of existing tracks"),
    # greedy cost
    "ground_weight": (0.25, "weight", 0, 10, "wiring weight of a ground net (it is poured, not routed)"),
    "anchor_weight": (4.0, "weight", 0, 1000, "cost per mm a hugging part's pad is from its anchor pin"),
    "target_weight": (0.02, "weight", 0, 10, "tie-break cost per mm from the part's wiring target"),
    "decap_balance_weight": (30.0, "weight", 0, 1000, "decap sharing: cost of giving an IC pin a second cap while "
                                                      "another supply pin has none"),
    "reservoir_uf": (22.0, "uF", 0, 1e6, "a cap this big or bigger is the rail's reservoir: it is kept near the pin it "
                                         "serves (reservoir_max_mm), not against it"),
    "reservoir_max_mm": (15.0, "mm", 0, 1000, "a reservoir cap's pad at most this far from its pin"),
    "bulk_cap_uf": (1.0, "uF", 0, 1e6, "a cap this big or bigger counts as bulk (one goes to each regulator rail)"),
    "unknown_cap_uf": (0.1, "uF", 0, 1e6, "value assumed for a cap whose value can't be read"),
    "reg_bulk_bonus": (8.0, "weight", 0, 1000, "decap assignment: pull of a regulator's first bulk cap per rail"),
    "reg_small_penalty": (12.0, "weight", 0, 1000, "decap assignment: push of small / extra caps away from regulators"),
    "big_part_ratio": (0.04, "ratio", 0, 1, "a part with more than this share of the board area is placed early"),
    "retry_unplaced": (4, "count", 0, 50, "how often to start over when a part finds no room, with that part "
                                          "choosing its place first"),
    "refine_min_gain": (0.5, "weight", 0, 100, "refinement re-places a part only if its cost drops by more"),
    "lookahead_sites": (10, "count", 1, 100, "candidate spots tried for a regulator with its power stage"),
    "lookahead_first": (3, "count", 0, 20, "candidate spots tried for a cluster's first member"),
    "site_sep_mm": (2.0, "mm", 0, 100, "candidate spots of one part at least this far apart"),
    # annealing
    "loop_weight": (3.0, "weight", 0, 1000, "cost per mm of a switching regulator's hot-loop perimeter (0 = off)"),
    "sw_weight": (5.0, "weight", 0, 1000, "wiring weight of a switch-node net, relative to an ordinary net's 1"),
    "limit_weight": (1000.0, "weight", 0, 1e9, "cost per mm a hard limit is broken (annealing repairs it first)"),
    "together_weight": (2.0, "weight", 0, 1000, "constraints.together: cost per mm of group spread"),
    "apart_weight": (10.0, "weight", 0, 1000, "constraints.apart: cost per mm short of min_mm"),
    "hot_weight": (10.0, "weight", 0, 1000, "constraints.hot: cost per mm short of hot_spacing_mm, per pair"),
    "cross_weight": (2.0, "weight", 0, 1000, "cost of two signal nets' wiring crossing (each crossing tends to be a "
                                             "pair of vias), in mm of wiring; ground is left out"),
    "leash_weight": (5.0, "weight", 0, 1000, "cost per mm a decap / load cap drifts past its greedy distance"),
    "group_move_share": (0.12, "ratio", 0, 1, "share of annealing moves that shift a whole cluster"),
    "group_turn_share": (0.25, "ratio", 0, 1, "... of those, the ones that turn the cluster by 90 degrees instead"),
    "edge_hop_share": (0.3, "ratio", 0, 1, "share of a connector's annealing moves that put it on another board edge "
                                           "(the rest slide it along its own)"),
    "edge_turn_share": (0.1, "ratio", 0, 1, "share of a pin header's moves along its board edge that turn it end for end"),
    "swap_share": (0.15, "ratio", 0, 1, "share of single-part annealing moves that swap two similar parts"),
    "rotate_share": (0.15, "ratio", 0, 1, "... that rotate a part in place"),
    "relocate_share": (0.06, "ratio", 0, 1, "... that drop a part anywhere on the board (the rest are shifts)"),
    "temp_start_ratio": (0.5, "ratio", 0, 100, "start temperature: this x the mean uphill step of a few probes"),
    "temp_end_ratio": (1e-3, "ratio", 0, 1, "end temperature: this x the start temperature"),
    "swap_area_ratio": (0.6, "ratio", 0, 1, "parts swap places only if their areas are within this ratio"),
    "move_radius_ratio": (0.3, "ratio", 0, 1, "largest annealing shift, as a share of the board's larger side"),
    "iterations_base": (2000, "count", 0, 10_000_000, "annealing iterations per chain at effort 1: base"),
    "iterations_per_part": (1200, "count", 0, 1_000_000, "... plus this per movable part"),
    "iterations_max": (200_000, "count", 1, 100_000_000, "... at most this per chain"),
}
LO_OPEN = {"decap_max_mm", "reservoir_uf", "reservoir_max_mm", "bulk_cap_uf", "unknown_cap_uf", "crystal_max_mm", "xtal_cap_max_mm", "stage_ratio", "sw_ratio", "loop_ratio",
           "fill_max_ratio", "big_part_ratio", "swap_area_ratio", "temp_start_ratio", "temp_end_ratio"}


def _rule_value(k, v):
    default, kind, lo, hi, _ = RULES[k]
    if kind == "table":
        ok = isinstance(v, (list, tuple)) and v and all(
            isinstance(r, (list, tuple)) and len(r) == 2 and all(
                not isinstance(x, bool) and isinstance(x, (int, float)) and math.isfinite(x) and lo <= x <= hi
                for x in r) for r in v)
        if not ok or [r[0] for r in v] != sorted(r[0] for r in v):
            raise ValueError(f"rule {k} must be [[fill_below, mm], ...] sorted by fill_below, values {lo}..{hi}, "
                             f"got {v!r}")
        return [[float(a), float(b)] for a, b in v]
    if kind == "count":
        if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
            raise ValueError(f"rule {k} must be a whole number {lo}..{hi}, got {v!r}")
        return v
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not lo <= v <= hi \
            or (k in LO_OPEN and v <= lo):
        raise ValueError(f"rule {k} ({kind}) must be a number {'>' if k in LO_OPEN else '>='} {lo} and <= {hi}, "
                         f"got {v!r}")
    return float(v)


def validate_rules(rules) -> dict:
    """Rules with defaults filled in, or ValueError naming the bad key / value."""
    out = {k: (json_copy(d) if isinstance(d, list) else d) for k, (d, *_ ) in RULES.items()}
    if rules is None:
        return out
    if not isinstance(rules, dict):
        raise ValueError(f"rules must be a dict with keys {sorted(RULES)}, got {type(rules).__name__}")
    for k, v in rules.items():
        if k not in RULES:
            raise ValueError(f"unknown rule {k!r}; known: {sorted(RULES)}")
        out[k] = _rule_value(k, v)
    return out


def json_copy(v):
    return [list(r) for r in v]


def spacing_for(fill, rules) -> float:
    for below, mm_ in rules["spacing_table"]:
        if fill < below:
            return mm_
    return rules["spacing_table"][-1][1]


def _pad_of(p, net):
    return next((pd for pd in p.pads if pd.get("net") == net), None)


def near_pin(p, by_ref):
    """(part, pad) that p's Near field names, when they are on one net; else None."""
    ref, _, num = (p.near or "").partition(".")
    q = by_ref.get(ref)
    pads = [pd for pd in q.pads if pd.get("net") in p.nets and num in ("", str(pd.get("num")))] if q and q is not p else []
    return (q, min(pads, key=lambda pd: is_ground(pd["net"]))) if pads else None


def power_stages(parts, net_parts) -> list[dict]:
    """Switching regulators found from the netlist, not from names: an IC pin whose net also holds an
    inductor (a value in H - a ferrite bead does not count) is a switch node. A buck built from parts
    counts too: a transistor whose channel pin (not its gate / base) is on such a net, with a catch
    diode there and input caps on its other channel pin, stands as the regulator. Per stage: the SW pad,
    the catch diode (other pad on ground) if any, the inductor, input caps (cap to ground on an IC
    supply-input net that is not the output: smallest first - the high-frequency one closes the hot
    loop), output caps (on the inductor's other net) and the hot loop as an ordered ring of
    (part, pad): Cin+ -> VIN -> SW -> D.K -> D.A -> Cin- (no diode: Cin+ -> VIN -> GND -> Cin-)."""
    stages = []
    for u in parts:
        fet = u.prefix() in ("Q", "M", "T")   # a buck built from parts: the switch FET / BJT is the regulator
        if u.prefix() not in ("U", "IC") and not fet or len(u.pads) < 3:
            continue
        for sp in u.pads:
            sw = sp.get("net")
            if not sw or is_ground(sw):
                continue
            ind = [(q, qp) for q, qp in net_parts.get(sw, []) if q is not u and q.prefix() in ("L",)
                   and len(q.pads) == 2 and henries(q.value)]
            if not ind:
                continue
            # a switch node never carries a cap to ground (that net is a regulator output / input rail)
            if any(q.prefix() == "C" and any(is_ground(pd.get("net")) for pd in q.pads) for q, _ in net_parts.get(sw, [])):
                continue
            if any(st["regulator"] is u for st in stages):
                break
            L, lp = ind[0]
            out_net = next((pd.get("net") for pd in L.pads if pd is not lp), None)
            diode = None
            for q, qp in net_parts.get(sw, []):
                if q.prefix() == "D" and len(q.pads) == 2:
                    other = next(pd for pd in q.pads if pd is not qp)
                    if is_ground(other.get("net")):
                        diode = (q, qp, other)   # cathode on SW, anode on GND: buck catch diode
                        break

            def caps_on(net):
                cs = []
                for q, qp in net_parts.get(net, []):
                    if q.prefix() == "C" and len(q.pads) == 2:
                        g = next((pd for pd in q.pads if pd is not qp and is_ground(pd.get("net"))), None)
                        if g is not None:
                            cs.append((q, qp, g))
                return sorted(cs, key=lambda c: (cap_farads(c[0].value) or 1e-7, c[0].area(), c[0].ref))

            vin = None
            for pd in u.pads:
                n = pd.get("net")
                if not n or n in (sw, out_net) or is_ground(n):
                    continue
                fn = (pd.get("fn") or "").upper()
                if fet and fn in ("G", "GATE", "B", "BASE"):
                    continue          # the drive, not the channel: only S / D (E / C) carry the input
                score = (2 if fn in ("VIN", "VI", "IN", "PVIN", "VCC") or pd.get("pt") == "power_in" else 0) + \
                        (1 if caps_on(n) else 0) + (1 if is_power(n) else 0)
                if caps_on(n) and (vin is None or score > vin[0]):
                    vin = (score, pd, n)
            gnd = next((pd for pd in u.pads if is_ground(pd.get("net"))), None)
            if vin is None or gnd is None and not (fet and diode):   # a high-side switch has no ground pin
                continue
            _, vp, vnet = vin
            stages.append({"regulator": u, "sw_net": sw, "sw_pad": sp, "vin_pad": vp, "vin_net": vnet,
                           "inductor": L, "l_sw_pad": lp, "out_net": out_net, "diode": diode, "gnd_pad": gnd,
                           "_cin": caps_on(vnet), "_cout": caps_on(out_net) if out_net else []})
            break
    # regulators on one input rail share its caps: deal them out smallest first, each to the stage with
    # the fewest so far (schematic proximity breaks ties), so every stage gets its own small input cap
    for key in ("_cin", "_cout"):
        by_net = {}
        for st in stages:
            by_net.setdefault(st["vin_net" if key == "_cin" else "out_net"], []).append(st)
        for net, sts in by_net.items():
            for st in sts:
                st[key[1:]] = []
            here = {_sheet(st["regulator"]) for st in sts}
            # a cap of the rail that is drawn on a sheet with none of these regulators belongs to what is drawn there
            pool = [c for c in sts[0][key] if _sheet(c[0]) in here] or sts[0][key]
            theirs = {r for st in sts for r in (st["regulator"].ref, st["inductor"].ref)}
            pool = [c for c in pool if not c[0].near or c[0].near.split(".")[0] in theirs]
            for c in pool:
                st = min([t for t in sts if _sheet(t["regulator"]) == _sheet(c[0])] or sts, key=lambda t: (len(t[key[1:]]), _sch_cost(c[0], t["regulator"]), t["regulator"].ref))
                st[key[1:]].append(c)
    out = []
    for st in stages:
        if not st["cin"]:
            continue
        c0 = st["cin"][0]
        ring = [(c0[0], c0[1]), (st["regulator"], st["vin_pad"]), (st["regulator"], st["sw_pad"])]
        d = st["diode"]
        ring += [(d[0], d[1]), (d[0], d[2])] if d else [(st["regulator"], st["gnd_pad"])]
        ring += [(c0[0], c0[2])]
        st["ring"] = ring
        # a bootstrap cap: from the switch node to another pin of the regulator, charged and discharged at each cycle
        st["boot"] = [(q, own) for q, qp in net_parts.get(st["sw_net"], []) if q.prefix() == "C" and len(q.pads) == 2
                      for far in q.pads if far is not qp
                      for own in st["regulator"].pads if own is not st["sw_pad"] and own.get("net") == far.get("net")][:1]
        st["cin"] = [c[0] for c in st["cin"]]
        st["cout"] = [c[0] for c in st["cout"]]
        del st["_cin"], st["_cout"]
        out.append(st)
    return out


def decap_limit(p, rules) -> float:
    """How far (mm) a decoupling cap's pad may be from the pin it serves."""
    big = (cap_farads(p.value) or 0) >= rules["reservoir_uf"] * 1e-6
    return rules["reservoir_max_mm"] if big else rules["decap_max_mm"]


def hard_limits(parts, stages, rules) -> list[tuple]:
    """Every hard layout limit as (name, a, a_pad_index, b, b_pad_index, kind, limit):
    kind "max": pad a to pad b at most `limit` mm; kind "gap": courtyards of a and b at least `limit`
    apart (pad indexes None). Decaps -> their pin, load caps -> the crystal, crystal -> the MCU osc
    pin, power-stage parts -> their regulator pin (stage_ratio x the part's larger courtyard side),
    inductors / catch diodes -> crystal and load caps (noise clearance)."""
    def idx(p, pad):
        return next((i for i, pd in enumerate(p.pads) if pd is pad), None)

    def same_net(p, pad):
        return next((i for i, pd in enumerate(p.pads) if pd.get("net") and pd.get("net") == pad.get("net")), None)

    out = []
    boots = [b for st in stages for b in st["boot"]]
    for p in parts:
        if p.fixed or not p.anchor or p.role not in ("decap", "xtal_cap", "crystal", "stage"):
            continue
        q, qp = p.anchor
        pi, qi = same_net(p, qp), idx(q, qp)
        if pi is None or qi is None:
            continue
        if p.role == "crystal":   # every oscillator pad, not just the anchor pin
            for i, pd in enumerate(p.pads):
                n = pd.get("net")
                if not n or is_ground(n):
                    continue
                pins = [j for j, qd in enumerate(q.pads) if qd.get("net") == n]
                if pins:
                    out.append(("crystal", p.ref, i, q.ref, pins[0], "max", rules["crystal_max_mm"]))
            continue
        if p.role == "decap":
            lim, name = decap_limit(p, rules), "decap"
        elif p.role == "xtal_cap":
            lim, name = rules["xtal_cap_max_mm"], "crystal load cap"
        elif p.role == "crystal":
            lim, name = rules["crystal_max_mm"], "crystal"
        else:
            w, h = p.lbox[2] - p.lbox[0], p.lbox[3] - p.lbox[1]
            lim, name = round(rules["stage_ratio"] * max(w, h), 3), "power stage"
            if (p, qp) in boots:
                lim, name = max(lim, rules["decap_max_mm"]), "bootstrap cap"
        out.append((name, p.ref, pi, q.ref, qi, "max", lim))
    for st in stages:   # kind "ring": a = the hot loop [(ref, pad index), ...], closed
        ring = [(q.ref, idx(q, pd)) for q, pd in st["ring"]]
        if any(i is None for _, i in ring) or all(q.fixed for q, _ in st["ring"]):
            continue
        u, c0 = st["regulator"], st["ring"][0][0]
        ref = max(c0.lbox[2] - c0.lbox[0], c0.lbox[3] - c0.lbox[1]) + math.dist(
            (st["vin_pad"]["lx"], st["vin_pad"]["ly"]), (st["sw_pad"]["lx"], st["sw_pad"]["ly"]))
        if st["diode"]:
            d = st["diode"][0]
            ref += max(d.lbox[2] - d.lbox[0], d.lbox[3] - d.lbox[1])
        out.append(("hot loop", tuple(ring), None, None, None, "ring", round(rules["loop_ratio"] * ref, 3)))
    for st in stages:   # kind "mst": a = [(ref, pad index), ...] of the switch-node net, b unused
        L = st["inductor"]
        pads = [(q.ref, i) for q in parts for i, pd in enumerate(q.pads) if pd.get("net") == st["sw_net"]]
        if len(pads) >= 2 and not all(next(q for q in parts if q.ref == r).fixed for r, _ in pads):
            side = max(L.lbox[2] - L.lbox[0], L.lbox[3] - L.lbox[1])
            out.append(("switch node", tuple(pads), None, None, None, "mst", round(rules["sw_ratio"] * side, 3)))
    if rules["noise_clearance_mm"] > 0:
        noisy = [st["inductor"] for st in stages] + [st["diode"][0] for st in stages if st["diode"]]
        quiet = [p for p in parts if p.role in ("crystal", "xtal_cap")]
        for a in noisy:
            for b in quiet:
                if not (a.fixed and b.fixed):
                    out.append(("noise clearance", a.ref, None, b.ref, None, "gap", rules["noise_clearance_mm"]))
    return out


def limit_refs(lim) -> list[str]:
    return sorted({r for r, _ in lim[1]}) if lim[5] in ("mst", "ring") else [lim[1], lim[3]]


def limit_excess(lim, pos, rect, more=0.0) -> float:
    """How far (mm) one hard limit is broken; pos(ref, i) -> pad xy, rect(ref) -> courtyard."""
    _, a, ai, b, bi, kind, v = lim
    if kind == "ring":
        pts = [pos(r, i) for r, i in a]
        return max(0.0, sum(math.dist(pts[k], pts[k - 1]) for k in range(len(pts))) - v)
    if kind == "mst":
        pts = [pos(r, i) for r, i in a]
        left, tot, best = pts[1:], 0.0, {k: math.dist(pts[0], q) for k, q in enumerate(pts[1:])}
        while best:
            k = min(best, key=best.get)
            tot += best.pop(k)
            for j in best:
                best[j] = min(best[j], math.dist(pts[1:][k], pts[1:][j]))
        return max(0.0, tot - v)
    if kind == "max":
        (ax, ay), (bx, by) = pos(a, ai), pos(b, bi)
        return max(0.0, math.hypot(ax - bx, ay - by) + more - v)
    ra, rb = rect(a), rect(b)
    dx = max(0.0, max(ra[0], rb[0]) - min(ra[2], rb[2]))
    dy = max(0.0, max(ra[1], rb[1]) - min(ra[3], rb[3]))
    return max(0.0, v - math.hypot(dx, dy))


# ── role analysis ─────────────────────────────────────────────────────────
ESD_RE = re.compile(r"(ESD|TVS|USBLC|PRTR\d|TPD\d|SRV05|SP05\d|IP42\d\d|PESD|RCLAMP|SMF\d|SMBJ|SMAJ|ULC\d|"
                    r"LXES|CDSOT|NUP\d|PUSB)", re.I)
XTAL_FN = re.compile(r"(X(TAL)?_?(IN|OUT|I|O)\b|XI\b|XO\b|OSC|XTAL|HSE|LSE|XIN|XOUT|CLKIN)", re.I)


CONNECTOR_PREFIXES = ("J", "P", "CN", "CON", "USB")   # J and P are IEEE 315's jack and plug; X is a crystal as often


def classify(parts: list[Part], stages_out: list | None = None, rules: dict | None = None):
    """Roles: connector / crystal / ic / mcu / regulator / esd / switch, and the anchor (part + pin) that
    decoupling caps, crystal load caps, pull-ups, series parts and ESD arrays should hug. Fixed parts
    (locked, keep=[...], parts not in refs=[...]) get their real role too, so a new decap still finds
    the existing IC it belongs to."""
    net_parts = {}
    for p in parts:
        for pad in p.pads:
            if pad.get("net"):
                net_parts.setdefault(pad["net"], []).append((p, pad))
    for p in parts:
        pre = p.prefix()
        fpl = p.fpid.lower()
        text = p.value + " " + p.fpid
        if p.ref.startswith("#OBST") or _holes.is_hole(p.fpid) or pre in ("H", "MH"):
            p.role = "fixed"
            p.fixed = True
        elif len(p.pads) >= 2 and (pre in CONNECTOR_PREFIXES or
                                   pre == "X" and any(w in fpl for w in ("conn", "usb", "header", "jst", "terminal"))):
            p.role = "connector"
        elif is_crystal(p.ref, p.fpid):
            p.role = "crystal"
        elif pre in ("U", "IC", "D") and len(p.pads) >= 3 and ESD_RE.search(text):
            p.role = "esd"
        elif pre in ("U", "IC") and len(p.pads) >= 3:
            p.role = "regulator" if REG_RE.search(text) else "ic"
        elif pre in ("SW", "S", "BTN"):
            p.role = "switch"
        elif pre in ("BT",):
            p.role = "connector"
        elif p.fixed:
            p.role = "fixed"
    ics = [p for p in parts if p.role in ("ic", "regulator")]
    mcu = max((p for p in ics if p.role == "ic"), key=lambda p: len(p.pads), default=None)
    if mcu is not None and len(mcu.pads) >= 6:
        mcu.role = "mcu"
    crystals = [p for p in parts if p.role == "crystal"]
    conns = [p for p in parts if p.role == "connector"]
    caps = []
    by_ref = {p.ref: p for p in parts}
    # two-terminal parts
    for p in parts:
        if p.role != "other" or len(p.pads) not in (2, 3) or p.fixed:
            continue
        nets = [pad.get("net") for pad in p.pads]
        pre = p.prefix()
        gnd = [n for n in nets if is_ground(n)]
        oth = [n for n in nets if n and not is_ground(n)]
        said = near_pin(p, by_ref)
        if said:
            p.role = "decap" if pre == "C" and gnd and said[0].role in ("ic", "mcu", "regulator") else "attached"
            p.anchor = said
            continue
        if pre == "C" and gnd and oth:
            n = oth[0]
            xt = [c for c in crystals if n in c.nets]
            if xt:
                p.role, p.anchor = "xtal_cap", (xt[0], next(pd for pd in xt[0].pads if pd.get("net") == n))
                continue
            chips = [q for q, _ in net_parts.get(n, []) if q.role in ("ic", "mcu", "regulator")]
            if chips and _sheet(p) not in {_sheet(q) for q in chips}:
                # drawn beside a connector, with none of the rail's chips: it is for what is plugged in there
                here = next(((q, pd) for q, pd in net_parts[n] if q.role == "connector" and _sheet(q) == _sheet(p)), None)
                if here:
                    p.role, p.anchor = "attached", here
                    continue
            if chips:
                caps.append((p, n))
                continue
        if pre in ("R", "C", "L", "FB", "D") and oth:
            # pull-ups / series parts → attach to the IC signal pin they touch
            best = None
            for n in oth:
                if is_power(n):
                    continue
                for q, pad in net_parts.get(n, []):
                    if q is not p and q.role in ("mcu", "ic", "regulator", "crystal"):
                        score = len(net_parts.get(n, []))
                        if best is None or score < best[0]:
                            best = (score, q, pad)
            if best:
                p.role, p.anchor = "attached", (best[1], best[2])
    stages = power_stages(parts, net_parts)
    staged = {c.ref for st in stages for c in st["cin"] + st["cout"]}
    _assign_decaps([(p, n) for p, n in caps if p.ref not in staged], net_parts, rules or validate_rules(None))
    for st in stages:
        u = st["regulator"]
        if u.role not in ("regulator", "mcu", "fixed", "connector"):
            u.role = "regulator"
        members = []
        for c in st["cin"]:
            members.append((c, st["vin_pad"]))
        if st["diode"]:
            members.append((st["diode"][0], st["sw_pad"]))
        members += st["boot"]
        members.append((st["inductor"], st["sw_pad"]))
        for c in st["cout"]:
            members.append((c, None))
        for q, pad in members:
            if q.fixed or q.role in ("connector", "mcu", "ic", "regulator"):
                continue
            q.role = "stage"
            q.anchor = (u, pad) if pad is not None else (st["inductor"], _pad_of(st["inductor"], st["out_net"]))
            q.stage = u.ref
        st["members"] = [q for q, _ in members if q.role == "stage"]
    if stages_out is not None:
        stages_out.extend(stages)
    # ESD arrays sit at the connector whose signal lines they clamp
    for e in [p for p in parts if p.role == "esd"]:
        best = None
        for c in conns:
            shared = [pd for pd in c.pads if pd.get("net") in e.nets and not is_ground(pd["net"]) and not is_power(pd["net"])]
            if shared and (best is None or len(shared) > best[0]):
                best = (len(shared), c, shared[0])
        said = near_pin(e, by_ref)
        if said or best:
            e.anchor = said or (best[1], best[2])
    # crystals hug the MCU's oscillator pins (a shared GND/TESTEN pin is not an anchor)
    for c in crystals:
        if mcu is not None:
            sig = [pd for pd in mcu.pads if pd.get("net") in c.nets and not is_ground(pd["net"]) and not is_power(pd["net"])]
            sig.sort(key=lambda pd: 0 if XTAL_FN.search(pd.get("fn") or "") else 1)
            if sig:
                c.anchor = (mcu, sig[0])
    # an explicit 'apart' beats any inferred hug: the part keeps its role's other duties, no anchor
    for p in parts:
        if p.anchor and p.anchor[0].ref in p.avoid:
            p.anchor = None
            if p.role in ("decap", "xtal_cap", "attached", "stage"):
                p.role, p.stage = "other", None
    return mcu


def _assign_decaps(caps, net_parts, rules):
    """Spread decoupling caps over the ICs on their supply net. Cost per (cap, IC): schematic
    distance when both symbols are on one sheet (the designer drew the cap next to its IC), plus the
    IC's load (caps already given / its pins on that net) so every IC gets one before any gets a
    second, plus a role bias (small caps at ICs, one bulk cap at a regulator)."""
    balance = rules["decap_balance_weight"]
    bulk, unknown = rules["bulk_cap_uf"] * 1e-6, rules["unknown_cap_uf"] * 1e-6
    load, reg_bulk, pin_load = {}, set(), {}
    caps = sorted(caps, key=lambda cn: (cap_farads(cn[0].value) or unknown, cn[0].ref))
    for p, n in caps:
        f = cap_farads(p.value) or unknown
        best = None
        on_net = {q for q, _ in net_parts.get(n, []) if q.role in ("ic", "mcu", "regulator") and q.ref not in p.avoid}
        # the chips drawn on its own sheet come first: which of a rail's many chips a cap is for is said nowhere else
        for q in sorted({q for q in on_net if _sheet(q) == _sheet(p)} or on_net, key=lambda q: q.ref):
            pins = [pd for pd in q.pads if pd.get("net") == n]
            if not pins:
                continue
            ld = load.get((q.ref, n), 0)
            # every supply pin of an IC gets a cap before any pin gets a second one
            cost = balance * (ld - len(pins) + 1) / len(pins) if ld >= len(pins) else 0.0
            cost += _sch_cost(p, q)
            if q.role == "regulator":
                cost += -rules["reg_bulk_bonus"] if (f >= bulk and (q.ref, n) not in reg_bulk) else rules["reg_small_penalty"]
            if best is None or cost < best[0]:
                best = (cost, q, pins)
        if best is None:
            continue
        _, q, pins = best
        pin = min(pins, key=lambda pd: (pin_load.get((q.ref, pd.get("num")), 0), str(pd.get("num"))))
        pin_load[(q.ref, pin.get("num"))] = pin_load.get((q.ref, pin.get("num")), 0) + 1
        load[(q.ref, n)] = load.get((q.ref, n), 0) + 1
        if q.role == "regulator" and f >= bulk:
            reg_bulk.add((q.ref, n))
        p.role, p.anchor = "decap", (q, pin)


def _sch_cost(a: Part, b: Part) -> float:
    """Schematic affinity: 0..20 when both symbols sit on the same sheet instance (closer = lower),
    30 on different sheets (another instance of a multi-instance sheet is a different IC), 10 unknown."""
    sa, sb = a.d.get("sch"), b.d.get("sch")
    if not sa or not sb:
        return 10.0
    if sa[0] != sb[0]:
        return 30.0
    return min(math.hypot(sa[1] - sb[1], sa[2] - sb[2]), 80.0) / 4.0


def _sheet(p: Part):
    """The schematic sheet a part is drawn on, None when that isn't known."""
    return (p.d.get("sch") or [None])[0]


def _root(p):
    """The chip a hugging part ultimately serves (a load cap -> its crystal -> the MCU), else None."""
    seen = 0
    while p.anchor is not None and p.role in ("decap", "xtal_cap", "crystal", "attached", "esd", "stage") and seen < 4:
        p = p.anchor[0]
        seen += 1
    return p if seen else None


EITHER_SIDE = {"R", "RN", "C", "L", "FB", "D", "Q", "U", "IC"}   # reference prefixes the search may put below
STAYS = ("mcu", "connector", "switch", "crystal", "fixed")       # roles that keep the side they are on
_SEEN = re.compile(r"LED", re.I)                                 # a part someone looks at


def assign_sides(parts, want: dict) -> None:
    """The sides each part may stand on. want: {ref: side} the user gave. What is meant to be reached or seen stays on
    the side it is on, and so does a part whose pads go through the board: that takes room on both sides anyway."""
    for p in parts:
        p.pinned = p.ref in want and not p.fixed
        if p.pinned:
            p.side = want[p.ref]
        may = not (p.fixed or p.pinned or p.role in STAYS or p.leads() or p.antenna or _SEEN.search(p.fpid + p.value)) \
            and p.prefix() in EITHER_SIDE
        free = may and p.area() < BIG_MM2
        p.if_no_room = may and not free
        if free:
            p.side = "top"      # where it stood before must not matter
        p.sides = ("top", "bottom") if free else (p.side,)


SAME_SIDE = ("crystal", "xtal_cap", "stage", "esd")     # roles bound to the side of the part they hug


def _same_side(p) -> bool:
    """Whether p belongs on the side of the part it hugs: a regulator's own caps too, as its loop is not to run through vias."""
    return p.anchor is not None and (p.role in SAME_SIDE or p.role == "decap" and p.anchor[0].role == "regulator")


BIG_MM2 = 60.0          # a courtyard this big goes to the other side only when its own has no room for it


# ── the placer ────────────────────────────────────────────────────────────
NO_ROOM = 1e3       # what a member that finds no room costs its group, in mm of broken limits
SPREAD_MM = 3.0        # limits a group of parts may miss, added up, before its chip looks over the whole board for a better place


class Placer:
    def __init__(self, parts, outline, spacing=None, edge=0.5, grid=0.5, ground_weight=None, tracks=None,
                 rules=None, two_sided=False, want=None, first=()):
        self.together: list[list[str]] = []     # groups of refs the user wants close to each other
        self.two = two_sided            # parts on both sides; want: {ref: side} the user gave
        self.parts = parts
        self.first = frozenset(first)   # refs that found no room last time: they choose before the rest do
        self.rules = validate_rules(rules)
        self.stages = []
        self.mcu = classify(parts, self.stages, self.rules)   # also marks mounting holes etc. as fixed obstacles
        if two_sided:
            assign_sides(parts, want or {})
        self.bound = {}     # ref -> the parts that must be on its side
        for q in parts:
            if _same_side(q):
                for t in {q.anchor[0].ref, _root(q).ref}:
                    self.bound.setdefault(t, []).append(q)
        self.limits = hard_limits(parts, self.stages, self.rules)
        self.limits_of = {}
        for lim in self.limits:
            for r in limit_refs(lim):
                self.limits_of.setdefault(r, []).append(lim)
        self.by_ref = {p.ref: p for p in parts}
        self.ol = outline
        x0, y0, x1, y1 = outline["bbox"]
        self.box = (x0 + edge, y0 + edge, x1 - edge, y1 - edge)
        self.poly = outline.get("polygon")
        self.rect_outline = self._is_rect(self.poly, outline["bbox"]) if self.poly else True
        self._corner_in = {}        # (x, y) -> inside the outline: the same few thousand grid places are asked again and again
        self.grid = grid
        self.edge = edge
        self.gw = self.rules["ground_weight"] if ground_weight is None else ground_weight
        free = (x1 - x0) * (y1 - y0) * (2 if two_sided else 1)
        # every part on the board counts (placing 6 new parts on a full board is still a full board)
        used = sum(p.area() * (2 if two_sided and p.both else 1) for p in parts if not p.ref.startswith("#OBST") and
                   (not p.fixed or (x0 - 1 <= p.x <= x1 + 1 and y0 - 1 <= p.y <= y1 + 1))) or 1
        fill = used / max(free, 1)
        self.fill = fill
        self.spacing = spacing if spacing is not None else spacing_for(fill, self.rules)
        self.placed_rects = {}
        # the widest gap _gap can ask for: parts further apart than that need no closer look
        self.gmax = max(self.spacing, *(self.rules[k] for k in ("anchor_gap_mm", "fine_gap_mm", "track_clearance_mm")))
        self._pts = {}          # net -> where its placed pads are (_net_pts)
        self.net_parts = {}
        for p in parts:
            for n in p.nets:
                self.net_parts.setdefault(n, []).append((p, [pd for pd in p.pads if pd.get("net") == n]))
        self.unplaced_refs = []
        self.tracks = tracks or []   # existing copper [x1,y1,x2,y2,half_width,layer] new parts must not land on
        for p in parts:
            if p.fixed:
                p.placed = True
                self.placed_rects[p.ref] = p.rect()

    @staticmethod
    def _is_rect(poly, bbox):
        if not poly:
            return True
        x0, y0, x1, y1 = bbox
        for x, y in poly:
            if not (abs(x - x0) < 0.01 or abs(x - x1) < 0.01) and not (abs(y - y0) < 0.01 or abs(y - y1) < 0.01):
                return False
        return True

    def _inside(self, r):
        b = self.box
        if r[0] < b[0] - 1e-6 or r[1] < b[1] - 1e-6 or r[2] > b[2] + 1e-6 or r[3] > b[3] + 1e-6:
            return False
        if not self.rect_outline and self.poly:
            for (x, y) in ((r[0], r[1]), (r[2], r[1]), (r[2], r[3]), (r[0], r[3])):
                ok = self._corner_in.get((x, y))
                if ok is None:
                    ok = self._corner_in[x, y] = _pip(self.poly, x, y)
                if not ok:
                    return False
        return True

    def _gap(self, a, b):
        if (a.anchor and a.anchor[0] is b) or (b.anchor and b.anchor[0] is a):
            part, chip = (a, b) if a.anchor and a.anchor[0] is b else (b, a)
            r = self.rules
            if chip.fine_pitch() and part.role in ("decap", "attached"):    # but never at the cost of decap_max_mm
                return max(r["anchor_gap_mm"], min(r["fine_gap_mm"], r["decap_max_mm"] - 2.2))
            return r["anchor_gap_mm"]
        if a.role in ("decap", "xtal_cap", "attached", "esd") and b.role in ("decap", "xtal_cap", "attached", "esd"):
            return min(self.spacing, self.rules["cluster_gap_mm"])
        if a.stage and (a.stage == b.stage or a.stage == b.ref) or b.stage and b.stage == a.ref:
            return min(self.spacing, self.rules["cluster_gap_mm"])   # a power stage is packed tight
        ra, rb = _root(a), _root(b)
        if ra is not None and ra is rb:
            return min(self.spacing, self.rules["cluster_gap_mm"])   # parts hugging one chip pack tight
        return self.spacing

    def legal(self, p, x, y, rot, side=None):
        side = side or p.side
        r = p.rect(x, y, rot, side)
        if p.overhang:
            # a connector mouth may stick out past its own edge; clip that side for the inside test
            r2 = list(r)
            b = self.box
            k = {"left": 0, "top": 1, "right": 2, "bottom": 3}[p.overhang]
            r2[k] = max(r2[k], b[k]) if k < 2 else min(r2[k], b[k])
            if not self._inside(tuple(r2)):
                return False
        elif not self._inside(r):
            return False
        G, two, tg = self.gmax, self.two, self.rules["track_clearance_mm"]
        for ref, q in self.placed_rects.items():
            if r[0] >= q[2] + G or r[2] + G <= q[0] or r[1] >= q[3] + G or r[3] + G <= q[1] or ref == p.ref:
                continue
            o = self.by_ref[ref]
            if two and o.side != side and not o.both and not p.both:
                if o.through_hits(r, tg) or p.through_hits(q, tg, x, y, rot, side):
                    return False
                continue
            g = self._gap(p, o)
            if r[0] < q[2] + g and r[2] + g > q[0] and r[1] < q[3] + g and r[3] + g > q[1] \
                    and (not two or p.meets(o, g, x, y, rot, side)):
                return False
        if self.tracks:
            tht = any(pd.get("type") in ("tht", "npth") for pd in p.pads)
            for x1, y1, x2, y2, hw, lay in self.tracks:
                if (tht or lay == ("B.Cu" if side == "bottom" else "F.Cu") or lay == "*") \
                        and _seg_hits_rect(x1, y1, x2, y2, hw + self.rules["track_clearance_mm"], r):
                    return False
        return True

    def _net_pts(self, n) -> list:
        """[(part, [(x, y) of its pads on net n])] of the placed parts, kept until a part is placed or lifted."""
        got = self._pts.get(n)
        if got is None:
            got = self._pts[n] = [(q, [q.pad_pos(pd) for pd in pads]) for q, pads in self.net_parts.get(n, []) if q.placed]
        return got

    def cost(self, p, x, y, rot, side=None):
        c = 0.0
        side = side or p.side
        via = self.rules["side_change_mm"] if self.two else 0.0
        for pad in p.pads:
            n = pad.get("net")
            if not n or n.startswith("unconnected-"):
                continue
            px, py = p.pad_pos(pad, x, y, rot, side)
            best = None
            for q, pts in self._net_pts(n):
                if q is p:
                    continue
                extra = via if via and q.side != side and not q.through() else 0.0
                for qx, qy in pts:
                    d = abs(qx - px) + abs(qy - py) + extra
                    if best is None or d < best:
                        best = d
            if best is not None:
                c += best * (self.gw if is_ground(n) else 1.0)
        if p.anchor and p.anchor[0].placed:
            q, qp = p.anchor
            qx, qy = q.pad_pos(qp)
            # distance from the anchor pin to this part's pad on the same net (else its centre)
            mine = [pd for pd in p.pads if pd.get("net") and pd.get("net") == qp.get("net")]
            if mine:
                px, py = p.pad_pos(mine[0], x, y, rot, side)
            else:
                px, py = x, y
            c += self.rules["anchor_weight"] * (math.hypot(qx - px, qy - py) + (via if via and q.side != side else 0.0))
        return c

    def target(self, p):
        pts = []
        if p.anchor and p.anchor[0].placed:
            return p.anchor[0].pad_pos(p.anchor[1])
        for pad in p.pads:
            n = pad.get("net")
            if not n or is_ground(n):
                continue
            for q in self.parts:
                if q is p or not q.placed or n not in q.nets:
                    continue
                for qp in q.pads:
                    if qp.get("net") == n:
                        pts.append(q.pad_pos(qp))
        if not pts:
            b = self.box
            return ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)
        return (sum(x for x, _ in pts) / len(pts), sum(y for _, y in pts) / len(pts))

    def rotations(self, p):
        if len(p.pads) <= 1:
            return [0]
        return [0, 90, 180, 270]

    def excess(self, p, x, y, rot, side=None) -> float:
        """Total hard-limit excess of p's limits against already placed parts, p at (x, y, rot)."""
        lims = self.limits_of.get(p.ref)
        if not lims:
            return 0.0
        by = self.by_ref

        def pos(ref, i):
            q = by[ref]
            return q.pad_pos(q.pads[i], x, y, rot, side) if q is p else q.pad_pos(q.pads[i])

        def rect(ref):
            q = by[ref]
            return q.rect(x, y, rot, side) if q is p else q.rect()
        tot = 0.0
        for lim in lims:
            if all(by[r].placed for r in limit_refs(lim) if r != p.ref):
                tot += limit_excess(lim, pos, rect, self.apart_mm(lim, p, side))
        return tot

    def apart_mm(self, lim, p=None, side=None):
        """What the board between the two pads of a "max" limit adds to their distance."""
        if not self.two or lim[5] != "max":
            return 0.0
        a, b = self.by_ref[lim[1]], self.by_ref[lim[3]]
        sa, sb = (side or a.side) if a is p else a.side, (side or b.side) if b is p else b.side
        return self.rules["side_change_mm"] if sa != sb else 0.0

    def search(self, p, rots=None, max_legal=60):
        """Best legal spot; a spot meeting p's hard limits always beats one that breaks them (the
        excess, in mm, ranks first), so a limit is only broken when no legal spot meets it."""
        tx, ty = self.target(p)
        g = self.grid
        b = self.box
        step = max(g, round(math.sqrt((b[2] - b[0]) * (b[3] - b[1])) / 70 / g) * g)
        cands = []
        xs = _frange(b[0], b[2], step)
        ys = _frange(b[1], b[3], step)
        for x in xs:
            for y in ys:
                cands.append((abs(x - tx) + abs(y - ty), x, y))
        cands.sort()
        turns = [(rot, side) for side in self.sides_of(p) for rot in rots or self.rotations(p)]
        best = None
        legal_found = 0
        for d, x, y in cands:
            if best is not None and d > best[0] + 6 * step + 4 and legal_found >= 8:
                break
            for rot, side in turns:
                # align the courtyard to the grid rather than the origin
                cx, cy = self._grid_pos(p, x, y, rot)
                if not self.legal(p, cx, cy, rot, side):
                    continue
                legal_found += 1
                c = self.cost(p, cx, cy, rot, side) + self.rules["target_weight"] * d + 1e6 * self.excess(p, cx, cy, rot, side)
                if best is None or c < best[1]:
                    best = (d, c, cx, cy, rot, side)
            if legal_found >= max_legal:
                break
        if best is None:
            return None
        # local refinement on the fine grid
        _, c0, bx, by, br, bs = best
        if step > g:
            for dx in _frange(-step, step, g):
                for dy in _frange(-step, step, g):
                    for rot, side in turns:
                        cx, cy = snap(bx + dx, g), snap(by + dy, g)
                        if self.legal(p, cx, cy, rot, side):
                            c = self.cost(p, cx, cy, rot, side) + 1e6 * self.excess(p, cx, cy, rot, side)
                            if c < c0:
                                c0, bx, by, br, bs = c, cx, cy, rot, side
        return bx, by, br, bs, c0

    def search_below(self, p):
        """search() for a big part its own side has no room for, now on the other side too."""
        if not (self.two and p.if_no_room and len(p.sides) == 1):
            return None
        p.sides = ("top", "bottom")
        return self.search(p)

    def sides_of(self, p):
        """The sides p may stand on now: what is bound to a part goes where that one is, and holds it there."""
        if self.two and _same_side(p) and not p.pinned and not p.leads():
            return (p.anchor[0].side,)
        if self.two and len(p.sides) > 1 and any(q.placed for q in self.bound.get(p.ref, ())):
            return (p.side,)
        return p.sides

    def sites(self, p, n=None, sep=None, rots=None, everywhere=False):
        """Up to n legal spots for p, cheapest first (wiring cost), at least sep mm apart; everywhere: from the whole
        board, not only from round where its nets want it."""
        n = self.rules["lookahead_sites"] if n is None else n
        sep = self.rules["site_sep_mm"] if sep is None else sep
        tx, ty = self.target(p)
        b, g = self.box, self.grid
        step = max(g, round(math.sqrt((b[2] - b[0]) * (b[3] - b[1])) / 70 / g) * g)
        cands = sorted((abs(x - tx) + abs(y - ty), x, y) for x in _frange(b[0], b[2], step) for y in _frange(b[1], b[3], step))
        found = []
        turns = [(rot, side) for side in self.sides_of(p) for rot in rots or self.rotations(p)]
        for d, x, y in cands if everywhere else cands[:4000]:
            for rot, side in turns:
                cx, cy = self._grid_pos(p, x, y, rot)
                if self.legal(p, cx, cy, rot, side):
                    found.append((self.cost(p, cx, cy, rot, side) + self.rules["target_weight"] * d
                                  + 1e6 * self.excess(p, cx, cy, rot, side), cx, cy, rot, side))
            if len(found) >= 12 * n and not everywhere:
                break
        found.sort()
        out = []
        for c, x, y, rot, side in found:
            if all(math.hypot(x - ox, y - oy) >= sep or rot != orot or side != oside for _, ox, oy, orot, oside in out):
                out.append((c, x, y, rot, side))
            if len(out) >= n:
                break
        return [t[1:] for t in out]

    def _place_members(self, members, first=None):
        """Greedy-place members in order (the first at `first` if given); returns (total hard-limit
        excess, wiring cost, placed)."""
        ex = cost = 0.0
        placed = []
        for k, q in enumerate(members):
            if q.placed:
                continue
            if k == 0 and first is not None:
                r = (*first, self.cost(q, *first) + 1e6 * self.excess(q, *first))
            else:
                r = self.search(q)
            if not r:
                ex += NO_ROOM
                continue
            self.commit(q, *r[:4])
            placed.append(q)
            e = self.excess(q, q.x, q.y, q.rot)
            ex += e
            cost += r[4] - 1e6 * e
        return ex, cost, placed

    def _unplace(self, parts):
        for q in parts:
            self.placed_rects.pop(q.ref, None)
            q.placed = False
        self._pts.clear()

    def place_cluster(self, a, orders, spots):
        """Lookahead for a part and the parts that must hug it (a power stage, the MCU's crystal and
        decaps): for each candidate spot of `a` and each member order, place the members greedily,
        score (hard-limit excess first, then wiring), undo; then commit the best for real."""
        orders = [[q for q in o if not q.placed and not q.fixed] for o in orders]
        best, spots = None, list(spots)
        near = len(spots)
        for i, spot in enumerate(spots):        # grows while it runs, once: see its last lines
            self.commit(a, *spot)
            for k, o in enumerate(orders):
                # the first member's 3 best spots, not only its greedy one: it shapes the room the rest get
                firsts = [None] + (self.sites(o[0], n=self.rules["lookahead_first"], sep=self.grid) if o else [])
                for fs in firsts:
                    ex, cost, placed = self._place_members(o, fs)
                    key = (round(ex, 3), cost)
                    if best is None or key < best[0]:
                        best = (key, spot, k, fs)
                    self._unplace(placed)
            self._unplace([a])
            if i + 1 == near and best[0][0] > SPREAD_MM:    # torn apart, or no room for one of them, at every spot: look farther off
                b = self.box
                if self.two and a.if_no_room:
                    a.sides = ("top", "bottom")
                spots += self.sites(a, n=2 * self.rules["lookahead_sites"], sep=max(b[2] - b[0], b[3] - b[1]) / 6,
                                    everywhere=True)
        if best is None:
            return False
        self.commit(a, *best[1])
        self._place_members(orders[best[2]], best[3])
        return True

    def _grid_pos(self, p, x, y, rot):
        return snap(x, self.grid), snap(y, self.grid)

    def pin_in_place(self, p):
        """No legal spot: leave the part where it is, but as an obstacle for everything placed after it."""
        p.p_unplaced = True
        p.fixed = True
        p.placed = True
        p.overhang = None
        self.placed_rects[p.ref] = p.rect()
        self.unplaced_refs.append(p.ref)
        self._pts.clear()

    def commit(self, p, x, y, rot, side=None):
        p.x, p.y, p.rot, p.side = x, y, rot, side or p.side
        self._pts.clear()
        p.placed = True
        self.placed_rects[p.ref] = p.rect()

    # ── connectors on the edges ────────────────────────────────────────
    def place_connectors(self, conns, power_in):
        b = self.box
        order = sorted(conns, key=lambda p: (p.ref not in self.first, 0 if p in power_in else 1, -len(p.pads), p.ref))
        edges = ["left", "right", "top", "bottom"]
        slots = {e: [] for e in edges}
        for i, p in enumerate(order):
            e = edges[0] if p in power_in else edges[(i if not power_in else i) % 4]
            if p not in power_in and e == "left" and power_in:
                e = "right"
            slots[e].append(p)
        for e, lst in slots.items():
            n = len(lst)
            for k, p in enumerate(lst):
                rot = self._edge_rot(p, e)
                frac = (k + 1) / (n + 1)
                r0 = p.rect(0, 0, rot)
                w, h = r0[2] - r0[0], r0[3] - r0[1]
                if e == "left":
                    x = b[0] - r0[0]
                    y = b[1] + frac * (b[3] - b[1]) - (r0[1] + h / 2)
                elif e == "right":
                    x = b[2] - r0[2]
                    y = b[1] + frac * (b[3] - b[1]) - (r0[1] + h / 2)
                elif e == "top":
                    y = b[1] - r0[1]
                    x = b[0] + frac * (b[2] - b[0]) - (r0[0] + w / 2)
                else:
                    y = b[3] - r0[3]
                    x = b[0] + frac * (b[2] - b[0]) - (r0[0] + w / 2)
                if p.edge_hint:
                    # put the footprint's "PCB Edge" marker on the real board edge (mouth flush / overhanging)
                    hx, hy = p.ltf(p.edge_hint[0], p.edge_hint[1], rot)
                    ob = self.ol["bbox"]
                    if e == "left":
                        x = ob[0] - hx
                    elif e == "right":
                        x = ob[2] - hx
                    elif e == "top":
                        y = ob[1] - hy
                    else:
                        y = ob[3] - hy
                    p.overhang = e
                # snap inward so we never cross the edge
                g = self.grid
                if e in ("left", "right"):
                    if not p.edge_hint:   # edge-marked connectors stay exactly on the edge
                        x = math.ceil(x / g) * g if e == "left" else math.floor(x / g) * g
                    y = snap(y, g)
                else:
                    if not p.edge_hint:
                        y = math.ceil(y / g) * g if e == "top" else math.floor(y / g) * g
                    x = snap(x, g)
                if self.legal(p, x, y, rot):
                    self.commit(p, round(x, 4), round(y, 4), rot)
                    p.edge = e
                else:
                    # slide along the edge until legal
                    done = False
                    for off in _offsets(max(b[2] - b[0], b[3] - b[1]), self.grid):
                        xx, yy = (x, y + off) if e in ("left", "right") else (x + off, y)
                        if self.legal(p, xx, yy, rot):
                            self.commit(p, round(xx, 4), round(yy, 4), rot)
                            p.edge = e
                            done = True
                            break
                    if not done:
                        # doesn't fit along this edge (e.g. a long header vs. a short edge between holes):
                        # try the other edges before giving up on edge placement
                        for e2 in [x for x in ("top", "bottom", "right", "left") if x != e]:
                            if self._place_on_edge(p, e2):
                                done = True
                                break
                    if not done:
                        r = self.search(p)
                        if r:
                            self.commit(p, *r[:4])
                        else:
                            self.pin_in_place(p)

    def _place_antenna(self, p) -> bool:
        """Put the antenna strip flush with a board edge, facing out; pick the cheapest legal edge."""
        out_vec = {"top": (0, -1), "bottom": (0, 1), "left": (-1, 0), "right": (1, 0)}
        lv = out_vec[p.antenna["side"]]
        b, g = self.box, self.grid
        best = None
        for e, ev in out_vec.items():
            rot = next((r for r in (0, 90, 180, 270)
                        if tuple(round(v) for v in p.ltf(lv[0], lv[1], r)) == ev), None)
            if rot is None:
                continue
            r0 = p.rect(0, 0, rot)
            w, h = r0[2] - r0[0], r0[3] - r0[1]
            if e == "left":
                x, y = math.ceil((b[0] - r0[0]) / g) * g, snap((b[1] + b[3]) / 2 - (r0[1] + h / 2), g)
            elif e == "right":
                x, y = math.floor((b[2] - r0[2]) / g) * g, snap((b[1] + b[3]) / 2 - (r0[1] + h / 2), g)
            elif e == "top":
                x, y = snap((b[0] + b[2]) / 2 - (r0[0] + w / 2), g), math.ceil((b[1] - r0[1]) / g) * g
            else:
                x, y = snap((b[0] + b[2]) / 2 - (r0[0] + w / 2), g), math.floor((b[3] - r0[3]) / g) * g
            for off in _offsets(max(b[2] - b[0], b[3] - b[1]) / 2, g):
                xx, yy = (x, y + off) if e in ("left", "right") else (x + off, y)
                if self.legal(p, xx, yy, rot):
                    c = self.cost(p, xx, yy, rot) + 0.5 * abs(off)
                    if best is None or c < best[0]:
                        best = (c, xx, yy, rot, e)
                    break
        if best is None:
            return False
        self.commit(p, round(best[1], 4), round(best[2], 4), best[3])
        p.edge = best[4]
        return True

    def _place_on_edge(self, p, e) -> bool:
        b, g = self.box, self.grid
        rot = self._edge_rot(p, e)
        r0 = p.rect(0, 0, rot)
        w, h = r0[2] - r0[0], r0[3] - r0[1]
        if e == "left":
            x, y = math.ceil((b[0] - r0[0]) / g) * g, snap((b[1] + b[3]) / 2 - (r0[1] + h / 2), g)
        elif e == "right":
            x, y = math.floor((b[2] - r0[2]) / g) * g, snap((b[1] + b[3]) / 2 - (r0[1] + h / 2), g)
        elif e == "top":
            x, y = snap((b[0] + b[2]) / 2 - (r0[0] + w / 2), g), math.ceil((b[1] - r0[1]) / g) * g
        else:
            x, y = snap((b[0] + b[2]) / 2 - (r0[0] + w / 2), g), math.floor((b[3] - r0[3]) / g) * g
        if p.edge_hint:   # the mouth on the real board edge, as on the first edge tried
            hx, hy = p.ltf(p.edge_hint[0], p.edge_hint[1], rot)
            ob = self.ol["bbox"]
            if e in ("left", "right"):
                x = (ob[0] if e == "left" else ob[2]) - hx
            else:
                y = (ob[1] if e == "top" else ob[3]) - hy
            was, p.overhang = getattr(p, "overhang", None), e   # legal() lets it overhang that edge only
        for off in _offsets(max(b[2] - b[0], b[3] - b[1]), g):
            xx, yy = (x, y + off) if e in ("left", "right") else (x + off, y)
            if self.legal(p, xx, yy, rot):
                self.commit(p, round(xx, 4), round(yy, 4), rot)
                p.edge = e
                return True
        if p.edge_hint:
            p.overhang = was
        return False

    @staticmethod
    def _behind(p) -> tuple[float, float]:
        """Where the pads that carry something sit from the middle of the body, as a part of the body's own size that way:
        a long plug's pads are at its back though they are near its middle for its length, and its mounting tabs stand
        on the other side."""
        lb, pads = p.lbox, [d for d in p.pads if not MOUNT_PAD.match(str(d.get("num") or ""))] or p.pads
        if not pads:
            return 0.0, 0.0
        return ((sum(d["lx"] for d in pads) / len(pads) - (lb[0] + lb[2]) / 2) / max(lb[2] - lb[0], 1e-6),
                (sum(d["ly"] for d in pads) / len(pads) - (lb[1] + lb[3]) / 2) / max(lb[3] - lb[1], 1e-6))

    def either_way(self, p) -> bool:
        """A connector that shows no mouth: that would be a "PCB Edge" marker, or pads at the back of the body. One that
        takes its plug from above has none."""
        if p.edge_hint or not p.pads:
            return False
        return "vertical" in (p.fpid or "").lower() or max(map(abs, self._behind(p))) <= 0.18

    def _edge_rot(self, p, edge):
        lb = p.lbox
        cx, cy = (lb[0] + lb[2]) / 2, (lb[1] + lb[3]) / 2
        w, h = lb[2] - lb[0], lb[3] - lb[1]
        out = {"left": (-1, 0), "right": (1, 0), "top": (0, -1), "bottom": (0, 1)}[edge]
        if p.edge_hint:
            mx, my = p.edge_hint[0] - cx, p.edge_hint[1] - cy
            if abs(mx) > abs(my):
                my = 0
            else:
                mx = 0
            return max((0, 90, 180, 270), key=lambda r: p.ltf(mx, my, r)[0] * out[0] + p.ltf(mx, my, r)[1] * out[1])
        if not self.either_way(p):
            px, py = self._behind(p)
            mx, my = (-px, 0) if abs(px) > abs(py) else (0, -py)
            best = max((0, 90, 180, 270), key=lambda r: p.ltf(mx, my, r)[0] * out[0] + p.ltf(mx, my, r)[1] * out[1])
            return best
        # symmetric header: long axis along the edge
        along_x = edge in ("top", "bottom")
        return 0 if (w >= h) == along_x else 90

    def missed(self) -> tuple[float, dict]:
        """(mm by which the hard limits are missed, all together; {regulator: mm, of its power stage alone})."""
        pos = lambda ref, i: self.by_ref[ref].pad_pos(self.by_ref[ref].pads[i])  # noqa: E731
        whole, stage = 0.0, {st["regulator"].ref: 0.0 for st in self.stages}
        for lim in {id(x): x for lims in self.limits_of.values() for x in lims}.values():
            on = [self.by_ref[r] for r in limit_refs(lim)]
            if not all(q.placed for q in on):
                continue
            mm_off = limit_excess(lim, pos, lambda r: self.by_ref[r].rect(), self.apart_mm(lim))
            whole += mm_off
            of = {q.stage or q.ref for q in on}
            if len(of) == 1 and of <= set(stage):
                stage[of.pop()] += mm_off
        return whole, stage

    def run(self, head=()):
        """head: the regulators whose power stage goes down before everything else of a board placed on both sides."""
        parts = [p for p in self.parts if not p.fixed]
        mcu = self.mcu
        conns = [p for p in parts if p.role == "connector"]
        regs = [p for p in parts if p.role == "regulator"]
        reg_in_nets = set()
        for r in regs:
            for pad in r.pads:
                fn = (pad.get("fn") or "").upper()
                if pad.get("net") and not is_ground(pad["net"]) and (fn in ("VI", "VIN", "IN", "VCC") or pad.get("pt") == "power_in"):
                    reg_in_nets.add(pad["net"])
        power_in = [c for c in conns if c.nets & reg_in_nets] or \
                   [c for c in conns if any(is_power(n) for n in c.nets) and len(c.pads) <= 4][:1]
        self.place_connectors(conns, power_in)
        # RF modules: antenna on a board edge, pointing out (before anything else takes the edges)
        for p in sorted([q for q in parts if q.antenna and not q.placed], key=lambda q: -q.area()):
            self._place_antenna(p)
        for p in sorted([q for q in parts if q.ref in self.first and not q.placed], key=lambda q: (-q.area(), q.ref)):
            r = self.search(p)
            if r:
                self.commit(p, r[0], r[1], r[2])
        if mcu is not None and not mcu.fixed and not mcu.placed:
            b = self.box
            cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            best = None
            for rot in (0, 90):
                r0 = mcu.rect(0, 0, rot)
                for off in _offsets(max(b[2] - b[0], b[3] - b[1]) / 2, self.grid):
                    for dx, dy in ((off, 0), (0, off)):
                        x = snap(cx - (r0[0] + r0[2]) / 2 + dx)
                        y = snap(cy - (r0[1] + r0[3]) / 2 + dy)
                        if self.legal(mcu, x, y, rot):
                            c = self.cost(mcu, x, y, rot) + abs(dx) + abs(dy)
                            if best is None or c < best[0]:
                                best = (c, x, y, rot)
                    if best is not None and abs(off) > 6:
                        break
            if best:
                self.commit(mcu, best[1], best[2], best[3])
            else:
                r = self.search(mcu, rots=(0, 90, 180, 270), max_legal=400)
                if r:
                    self.commit(mcu, *r[:4])
        if mcu is not None and mcu.placed and not mcu.fixed:
            # the MCU's crystal, load caps and decaps: try its four rotations on the spot it got and
            # both orders (crystal first / decaps first); keep what meets the hard limits best
            xt = [p for p in parts if p.role == "crystal" and p.anchor and p.anchor[0] is mcu]
            xc = [p for p in parts if p.role == "xtal_cap" and p.anchor and p.anchor[0] in xt]
            dc = sorted([p for p in parts if p.role == "decap" and p.anchor and p.anchor[0] is mcu], key=lambda p: p.ref)
            if xt or dc:
                cx, cy = (mcu.rect()[0] + mcu.rect()[2]) / 2, (mcu.rect()[1] + mcu.rect()[3]) / 2
                spots = []
                home = (mcu.x, mcu.y, mcu.rot)
                self._unplace([mcu])
                for dx, dy in ((0, 0), (2, 0), (-2, 0), (0, 2), (0, -2)):
                    for rot in (0, 90, 180, 270):
                        r0 = mcu.rect(0, 0, rot)
                        x = snap(cx + dx - (r0[0] + r0[2]) / 2, self.grid)
                        y = snap(cy + dy - (r0[1] + r0[3]) / 2, self.grid)
                        if self.legal(mcu, x, y, rot):
                            spots.append((x, y, rot))
                self.commit(mcu, *home)
                if spots:
                    self._unplace([mcu])
                    self.place_cluster(mcu, [xt + xc + dc, dc + xt + xc], spots)
        rest = [p for p in parts if not p.placed]
        # anchors first (ICs/regulators/crystals), each followed by the parts that hug it
        prio = {"mcu": 0, "regulator": 1, "ic": 2, "crystal": 3, "switch": 5, "other": 6,
                "decap": 4, "xtal_cap": 4, "attached": 4, "esd": 2}
        bx = self.box
        big_area = self.rules["big_part_ratio"] * (bx[2] - bx[0]) * (bx[3] - bx[1])
        for p in rest:
            if p.role in ("other", "switch") and not p.anchor and (p.area() > big_area or self.two and len(p.sides) == 1):
                p.role = "big"      # sockets, modules, displays… hard to fit: place them early
        prio["big"] = 0.5
        # the crystal goes in right after the MCU, before its decaps take the room by the osc pins
        xtals = [p for p in rest if p.role == "crystal" and p.anchor and mcu is not None and p.anchor[0] is mcu]
        anchors = sorted([p for p in rest if p.role in ("regulator", "ic", "crystal", "big", "esd") and
                          not (p.role == "esd" and p.anchor) and p not in xtals],
                         key=lambda p: (prio[p.role], -p.area() if p.role == "big" else -len(p.pads)))
        followers = {}
        for p in rest:
            if p.anchor and p.role in ("decap", "xtal_cap", "attached", "esd"):
                followers.setdefault(p.anchor[0].ref, []).append(p)
        seq = []
        for c in [q for q in self.parts if q.role == "connector"]:
            seq += sorted(followers.get(c.ref, []), key=lambda p: p.ref)
        for x in sorted(xtals, key=lambda p: p.ref):
            seq.append(x)
            seq += sorted(followers.get(x.ref, []), key=lambda p: p.ref)
        if mcu is not None:
            seq += sorted(followers.get(mcu.ref, []), key=lambda p: (p.role != "decap", p.ref))
        stage_of = {st["regulator"].ref: st for st in self.stages}
        for a in anchors:
            seq.append(a)
            if a.ref in stage_of:   # its power stage, hot-loop parts first: Cin, diode, inductor, Cout
                seq += [q for q in stage_of[a.ref]["members"] if not q.placed and q not in seq]
            seq += sorted(followers.get(a.ref, []), key=lambda p: (p.role != "xtal_cap", p.role != "decap", p.ref))
        for p in rest:
            if p not in seq and not (p.anchor and p.anchor[0].ref in followers and p in followers[p.anchor[0].ref]):
                seq.append(p)
        for p in rest:
            if p not in seq:
                seq.append(p)
        hug = {}        # two sides: a chip's own caps go down with it, before parts that may stand anywhere take the room
        if self.two:    # a dense board: what is big finds room only while the small parts are not down yet
            small = self.rules["small_part_mm2"]
            for q in seq:
                if q.role == "decap" and q.anchor[0].role in ("ic", "regulator", "esd"):
                    hug.setdefault(q.anchor[0].ref, []).append(q)
            theirs = {c.ref: ref for ref, cs in hug.items() for c in cs}
            group = {q.ref: q.stage or theirs.get(q.ref, q.ref) for q in seq}      # a power stage goes down whole
            wished = set()
            for flock in self.together:         # and so do parts the user wants together
                mine = [r for r in flock if group.get(r) == r and r not in hug]
                group.update({r: mine[0] for r in mine})
                wished.update(mine)
            size = {}
            for q in seq:
                size[group[q.ref]] = size.get(group[q.ref], 0.0) + q.area()
            seq.sort(key=lambda q: q.ref in theirs)         # the chip before its caps
            first = [q for q in seq if q.area() > small or q.stage or q.ref in stage_of or q.ref in hug or q.ref in theirs or q.ref in wished]
            turn = {ref: k for k, ref in enumerate(head)}
            first.sort(key=lambda q: (turn.get(group[q.ref], len(turn)), -size[group[q.ref]]))     # head, then the largest; a stage keeps its order
            seq = first + [q for q in seq if q not in first]
        # generic parts: most-connected-to-placed first
        fixed_seq = [p for p in seq if p.role != "other" and p.role != "switch"]
        generic = [p for p in seq if p.role in ("other", "switch")]
        unplaced = []
        for p in fixed_seq:
            if p.placed:
                continue
            if p.ref in stage_of or p.ref in hug:   # a switching regulator with its power stage: lookahead
                mem = (stage_of[p.ref]["members"] if p.ref in stage_of else []) + hug.get(p.ref, [])
                if self.place_cluster(p, [mem], self.sites(p)):
                    continue
            r = self.search(p) or self.search_below(p)
            if r:
                self.commit(p, *r[:4])
            else:
                unplaced.append(p.ref)
                self.pin_in_place(p)
        b = self.box
        big_area = self.rules["big_part_ratio"] * (b[2] - b[0]) * (b[3] - b[1])
        while generic:
            # big parts first (they are the hard ones to fit), then most-connected-to-what-is-placed
            generic.sort(key=lambda p: (0 if p.area() > big_area else 1, -p.area() if p.area() > big_area else 0,
                                        -sum(1 for n in p.nets if any(q.placed and n in q.nets for q in self.parts if q is not p))))
            p = generic.pop(0)
            r = self.search(p) or self.search_below(p)
            if r:
                self.commit(p, *r[:4])
            else:
                unplaced.append(p.ref)
                self.pin_in_place(p)
        # refinement: re-place each movable non-connector part with the others fixed
        for _ in range(2):
            improved = 0
            for p in parts:
                if not p.placed or p.fixed or p.role in ("connector", "fixed", "mcu") or p.antenna:
                    continue
                cur = self.cost(p, p.x, p.y, p.rot) + 1e6 * self.excess(p, p.x, p.y, p.rot)
                del self.placed_rects[p.ref]
                p.placed = False
                self._pts.clear()
                r = self.search(p)
                if r and r[4] < cur - self.rules["refine_min_gain"]:
                    self.commit(p, *r[:4])
                    improved += 1
                else:
                    self.commit(p, p.x, p.y, p.rot)
            if not improved:
                break
        return unplaced


def _seg_hits_rect(x1, y1, x2, y2, pad, r):
    """Segment (x1,y1)-(x2,y2) comes within ``pad`` of rect r (Liang-Barsky clip on the grown rect)."""
    rx0, ry0, rx1, ry1 = r[0] - pad, r[1] - pad, r[2] + pad, r[3] + pad
    dx, dy = x2 - x1, y2 - y1
    t0, t1 = 0.0, 1.0
    for p_, q_ in ((-dx, x1 - rx0), (dx, rx1 - x1), (-dy, y1 - ry0), (dy, ry1 - y1)):
        if abs(p_) < 1e-12:
            if q_ < 0:
                return False
            continue
        t = q_ / p_
        if p_ < 0:
            t0 = max(t0, t)
        else:
            t1 = min(t1, t)
        if t0 > t1:
            return False
    return True


def _frange(a, b, step):
    out = []
    n = int(math.floor((b - a) / step + 1e-9))
    for i in range(n + 1):
        out.append(round(a + i * step, 4))
    return out


def _offsets(maxd, step):
    yield 0.0
    k = 1
    while k * step <= maxd:
        yield k * step
        yield -k * step
        k += 1


def _pip(poly, x, y):
    c = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / ((y2 - y1) or 1e-12) + x1:
            c = not c
    return c


def build_parts(snapshot: dict, refs=None, keep=None, obstacles=None, two=False) -> list[Part]:
    """The board's Parts plus an #OBST part per obstacle (default: the snapshot's own). Parts in keep, outside
    refs or, unless two, on the bottom side are fixed. A part takes the room of its courtyard and of its printed marks."""
    parts = [Part({**d, "lbbox": d["room"]} if d.get("room") else d) for d in snapshot["footprints"]]
    for i, o in enumerate((snapshot.get("obstacles") or []) if obstacles is None else obstacles):
        x0, y0, x1, y1 = o["bbox"]
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        ob = Part({"ref": f"#OBST{i + 1}", "x": cx, "y": cy, "rot": 0, "locked": True, "pad_list": [],
                   "lbbox": [x0 - cx, y0 - cy, x1 - cx, y1 - cy], "footprint": o.get("kind", "")})
        ob.role = "fixed"
        ob.both, ob.side = o.get("side") is None, o.get("side") or "top"
        parts.append(ob)
    keep = set(keep or [])
    if refs:
        keep |= {p.ref for p in parts if p.ref not in set(refs)}
    for p in parts:
        if p.ref in keep or p.side == "bottom" and not two:
            p.fixed = True
    return parts


def place_all(build, head=()):
    """Run the placer build(first) makes, the regulators in head first (Placer.run); while some part finds no room, start over with those parts
    choosing first (rules' retry_unplaced times). Returns the run that left the fewest out."""
    first, best = [], None
    while True:
        pl = build(first)
        pl.run(head)
        if best is None or len(set(pl.unplaced_refs)) < len(set(best.unplaced_refs)):
            best = pl
        tried = 0 if not first else tried + 1
        left = [r for r in pl.unplaced_refs if r not in first]
        if not left or tried >= pl.rules["retry_unplaced"]:
            return best
        first += left


def auto_place(snapshot: dict, refs: list[str] | None = None, keep: list[str] | None = None,
               spacing: float | None = None, edge_clearance: float = 0.5, grid: float = 0.5, rules=None) -> dict:
    """Compute an automatic placement. Returns {'moves': [...], 'score_before', 'score_after', ...}."""
    ol = snapshot.get("outline")
    if not ol:
        raise ValueError("no outline")
    before = ratsnest(build_parts(snapshot, refs, keep))
    pl = place_all(lambda first: Placer(
        build_parts(snapshot, refs, keep), ol, spacing=spacing, edge=edge_clearance, grid=grid, first=first,
        tracks=snapshot.get("track_segs") if refs else None, rules=rules))   # partial placement keeps routing
    parts = pl.parts
    unplaced = sorted(set(pl.unplaced_refs))
    after = ratsnest(parts)
    moves = [{"ref": p.ref, "x": p.x, "y": p.y, "rot": p.rot % 360, "side": "top"}
             for p in parts if not p.fixed and p.placed and not p.ref.startswith("#OBST")]
    roles = {}
    for p in parts:
        if p.ref.startswith("#OBST"):
            continue
        roles.setdefault(p.role, []).append(p.ref + (f"→{p.anchor[0].ref}.{p.anchor[1]['num']}" if p.anchor else ""))
    return {"moves": moves, "score_before": before, "score_after": after, "unplaced": unplaced,
            "spacing": pl.spacing, "fill_ratio": round(pl.fill, 3), "roles": roles}


def auto_skipped(snapshot: dict, moved, refs=None, keep=None, unplaced=(), sides="top") -> list[dict]:
    """Every part an auto placement was asked to place but left where it was, with the reason and a ready
    fix: [{ref, skipped, fix?}]. ``moved`` = refs the placement produced a position for. With refs=[...]
    only those are in scope (the rest were never asked for); otherwise every footprint is."""
    moved, keep, unplaced = set(moved), set(keep or []), set(unplaced or [])
    by = {f["ref"]: f for f in snapshot.get("footprints") or []}
    out = []
    for ref in (list(dict.fromkeys(refs)) if refs else list(by)):
        f = by.get(ref)
        if f is None:
            out.append({"ref": ref, "skipped": "not on the board",
                        "fix": "pcb_read(what=['footprints']) lists the footprints; pcb_sync() pulls new parts in"})
        elif ref in moved:
            continue
        elif "board_only" in (f.get("flags") or []):
            out.append({"ref": ref, "skipped": "board-only footprint (mounting hole): a fixed obstacle",
                        "fix": "pcb_setup(holes=...) re-seats mounting holes"})
        elif f.get("locked"):
            out.append({"ref": ref, "skipped": "locked", "fix": f"pcb_place(auto=true, moves=[{{\"ref\":\"{ref}\",\"unlock\":true}}])"})
        elif ref in keep:
            out.append({"ref": ref, "skipped": "in keep=[...]"})
        elif f.get("side") == "bottom" and sides != "both":
            out.append({"ref": ref, "skipped": "on the bottom side (sides='both' places parts there too)",
                        "fix": f"pcb_place(moves=[{{\"ref\":\"{ref}\",\"side\":\"top\"}}]) first, or give it x/y in moves=[...]"})
        elif ref in unplaced:
            out.append({"ref": ref, "skipped": "no legal spot" + (
                            ": put a connector or another big part on the bottom (constraints.side), or enlarge the board"
                            if sides == "both" else ": a bigger board, or parts on both sides (sides='both')"),
                        "fix": "a bigger board (pcb_setup(width=..., height=...)) or pcb_place(auto=true, spacing=0.3)"})
        else:
            out.append({"ref": ref, "skipped": "not moved"})
    return out


def score(snapshot: dict) -> float:
    return ratsnest([Part(d) for d in snapshot["footprints"]])


def overlaps(snapshot: dict, gap: float = 0.0) -> list[list[str]]:
    """Pairs of refs in each other's way: courtyards on one side, or a hole of one under the other's courtyard."""
    parts = [Part(d) for d in snapshot["footprints"]]
    out = []
    for i, a in enumerate(parts):
        ra = a.rect()
        for b in parts[i + 1:]:
            rb = b.rect()
            if a.side != b.side and not (a.both or b.both or a.through_hits(rb, gap) or b.through_hits(ra, gap)):
                continue
            if ra[0] < rb[2] + gap and ra[2] + gap > rb[0] and ra[1] < rb[3] + gap and ra[3] + gap > rb[1]:
                out.append([a.ref, b.ref])
    return out


def antenna_polygon(p: Part) -> list[list[float]] | None:
    """Absolute board polygon of a placed RF module's antenna keepout."""
    if not p.antenna:
        return None
    x0, y0, x1, y1 = p.antenna["rect"]
    return [[round(p.x + dx, 4), round(p.y + dy, 4)]
            for dx, dy in (p.ltf(cx, cy, p.rot) for cx, cy in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)))]


def antenna_keepouts(snapshot: dict) -> list[dict]:
    out = []
    for d in snapshot.get("footprints", []):
        p = Part(d)
        poly = antenna_polygon(p)
        if poly:
            out.append({"name": f"copper-antenna-{p.ref}", "polygon": poly, "ref": p.ref, "edge_side": p.antenna["side"]})
    return out
