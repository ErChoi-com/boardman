"""Automatic schematic layout: place every part, then draw power, wires and labels.

The algorithm:
1. Anchors and satellites. ICs, connectors and anything with 5+ pins are anchors. Every small part
   (resistor, capacitor, diode, LED, ...) is a satellite of the anchor pin it serves:
   - it shares a signal net with an anchor pin: it sits in line with that pin ("series");
   - it only sits between a rail and ground (a decoupling or bulk cap): it hangs off the anchor pin
     on that rail, rail on top, ground below ("decap");
   - it only connects to another satellite (LED after its resistor): it continues that chain.
2. Each anchor and its satellites form a block. Inside the block every satellite is placed at the
   cheapest candidate spot near its pin (rotated so its connecting pin faces the anchor) where it
   collides with nothing: outlines keep 2.54 mm apart, text never covers anything, and every anchor
   pin keeps a free 5.08 mm lane for its wire or power symbol.
3. Blocks are ordered by how many signal nets they share (a greedy linear arrangement starting at
   the busiest connector) and packed in rows, left to right; the paper grows (A4 -> A0) when needed.
4. Then the wiring: no-connect flags, hierarchical/global labels back on their pins, power rails
   with wire_power (nearby pins wired together, one symbol per group), the signal nets with the
   router (long detours become labels).

It owns the drawing of the sheet: wires, junctions, local labels, no-connects and power symbols
that were there are removed first, so running it again gives the same sheet.
"""
from __future__ import annotations

import math
import re
from pathlib import Path

from . import nets_kept
from . import schematic as SC
from ..kicad.files import held_back, read_text
from ..kicad import sexpr as S
from . import sch_router as R
from ..app import mcp
from ..kicad.sexpr import NEAR
from .sch_drawing_check import _DRIVES, _GROUND as _CHECK_GROUND, _serves, ANCHOR_PREFIXES, _label_boxes, _wires_and_labels, ref_prefix

G = SC.GRID


class Spacing:
    """Every distance the layout keeps, in mm (defaults give a clean, even look).
    clearance: gap between part outlines; text_clearance: margin round reference/value text;
    pin_lane: free run in front of each IC/connector pin; sat_lane: the same for small parts;
    block_gap: gap between blocks; margin: page border; label_length: a wire longer than this
    becomes a pair of net labels (0: never); decap_max: how far from its pin the drawing check lets a
    capacitor to ground stand (0: any)."""
    FIELDS = (("clearance", 5.08, 0, 50.8), ("text_clearance", 1.27, 0, 25.4), ("pin_lane", 5.08, 0, 50.8),
              ("sat_lane", 2.54, 0, 50.8), ("block_gap", 12.7, 0, 101.6), ("margin", 25.4, 0, 101.6),
              ("label_length", 63.5, 0, 2000), ("decap_max", 38.1, 0, 254))

    def __init__(self, **kw):
        for name, default, lo, hi in self.FIELDS:
            v = kw.pop(name, None)
            if v is None:
                v = default
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not lo <= v <= hi:
                raise ValueError(f"{name} must be a number of mm from {lo} to {hi}, got {v!r}")
            setattr(self, name, float(v))
        if kw:
            raise ValueError(f"unknown spacing setting(s): {sorted(kw)}")

    @property
    def clear(self):  # each outline grows by half the gap
        return self.clearance / 2


DEFAULT = Spacing()
TRIES = 24      # how often the satellites of a crowded chip go down again while a capacitor stands too far out
RISES = 1.25, 0.6, 2.0, 0.9, 3.0     # what a step up costs a capacitor over an upward pin, against one across: the first, then the retries'
PAPERS = [("A4", 297, 210), ("A3", 420, 297), ("A2", 594, 420), ("A1", 841, 594), ("A0", 1189, 841)]
_GROUND = re.compile(r"GND|VSS|VEE|0V|COM|RTN", re.I)


def _snap(v: float) -> float:
    return round(round(v / G) * G, 4)


def _snap_half(v: float) -> float:
    return round(v / (G / 2)) * (G / 2)


def _ov(a, b) -> bool:
    e = 1e-6
    return a[0] < b[2] - e and b[0] < a[2] - e and a[1] < b[3] - e and b[1] < a[3] - e


def _grow(b, d):
    return (b[0] - d, b[1] - d, b[2] + d, b[3] + d)


def _shift(b, dx, dy):
    return (b[0] + dx, b[1] + dy, b[2] + dx, b[3] + dy)


# ----------------------------------------------------------------------------- parts
class _Part:
    def __init__(self, sch, t):
        info = SC._sym_summary(t)
        self.ref, self.unit, self.lib_id = info["ref"], info["unit"], info["lib_id"]
        self.value = info["value"] or ""
        self.rot, self.mirror = info["rotation_deg"], info["mirror"]
        self.uuid = (S.first(t, "uuid") or [None, None])[1]
        self.lib = sch.lib_symbol_tree(SC._lib_key(t))
        self.libpins = SC._lib_pins(self.lib, self.unit)
        self.numbers = [p["number"] for p in self.libpins]
        total = len({p["number"] for u in range(1, 9) for p in SC._lib_pins(self.lib, u)})
        self.anchor = total >= 5 or ref_prefix(self.ref) in ANCHOR_PREFIXES
        self.key = (self.ref, self.unit)
        self.near = SC._prop(t, NEAR) or ""     # "REF.number" of the pin it belongs at, where the user said so
        self.room: dict = {}        # {pin number: mm a port label at that pin takes, straight out}

    def pins(self):
        return [f"{self.ref}.{n}" for n in self.numbers]

    def geom(self, rot, mirror):
        """Pin ends {number: (x, y, out)}, outline box and text boxes relative to the origin."""
        pins = {}
        for p in self.libpins:
            x, y = SC._xform(p["x"], p["y"], 0, 0, rot, mirror)
            a = math.radians(p["angle"] + 180)
            ox, oy = SC._xform(math.cos(a), math.sin(a), 0, 0, rot, mirror)
            pins[p["number"]] = (x, y, (round(ox), round(oy)))
        pts = [SC._xform(px, py, 0, 0, rot, mirror) for box in R._shape_boxes(self.lib, self.unit) for px, py in box]
        pts += [(x, y) for x, y, _ in pins.values()] or [(0.0, 0.0)]
        outline = (min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts))
        spots = SC._field_spots(self.lib, self.unit, 0, 0, rot, mirror, self.ref, self.value)
        texts = []
        for name, (sx, sy) in spots.items():
            txt = self.ref if name == "Reference" else self.value
            w = len(txt) * SC._CH
            texts.append((sx - w / 2, sy - 0.75, sx + w / 2, sy + 0.75))
        return pins, outline, texts, spots


class _Item:
    """A part at a spot: boxes others may not overlap."""

    def __init__(self, part, x, y, rot, mirror, lanes=True, reserve=(), sp=None):
        sp = sp or DEFAULT
        self.part, self.x, self.y, self.rot, self.mirror = part, x, y, rot, mirror
        pins, outline, texts, spots = part.geom(rot, mirror)
        self.pins = {n: (x + px, y + py, o) for n, (px, py, o) in pins.items()}
        self.spots = {k: (x + sx, y + sy) for k, (sx, sy) in spots.items()}
        self.core = [_grow(_shift(outline, x, y), sp.clear)] + [_grow(_shift(t, x, y), sp.text_clearance) for t in texts]
        self.core += [_shift(b, x, y) for b in reserve]
        # capacitors side by side are one bank: half the gap holds them apart, and more of them stand near their pin
        self.bank = [_grow(b, -d / 2) for b, d in zip(self.core, [sp.clear] + [sp.text_clearance] * len(texts) + [0] * len(reserve))] \
            if ref_prefix(part.ref) == "C" else None
        self.ntext = len(texts)
        self.body = _shift(outline, x, y)
        self.lane_gap = min(sp.clear, 1.27)  # a pin run only needs room for a wire
        self.lanes, self.labels = {}, []    # labels: the runs that a port label's text fills
        run = sp.pin_lane if lanes else sp.sat_lane
        for n, (px, py, (ox, oy)) in self.pins.items():
            far = max(run, part.room.get(n, 0.0)) if lanes else run
            ex, ey = px + ox * far, py + oy * far
            self.lanes[n] = (min(px, ex) - 0.6, min(py, ey) - 0.6, max(px, ex) + 0.6, max(py, ey) + 0.6)
            if far > run:
                self.labels.append(n)

    def boxes(self, skip_lane=None, texts=True):
        core = self.core if texts else self.core[:1] + self.core[1 + self.ntext:]
        return core + [b for n, b in self.lanes.items() if n != skip_lane]

    def clashes(self, other, my_skip=None, their_skip=None, their_texts=True):
        """Body/text against body/text with the full gap; bodies against pin runs with a small one."""
        mine, core = (self.bank, other.bank) if self.bank and other.bank else (self.core, other.core)
        theirs = core if their_texts else core[:1] + core[1 + other.ntext:]
        if any(_ov(a, b) for a in mine for b in theirs):
            return True
        my_body = [_grow(self.body, self.lane_gap)] + mine[1:]
        their_body = [_grow(other.body, other.lane_gap)] + theirs[1:]
        if any(_ov(a, b) for a in my_body for n, b in other.lanes.items() if n != their_skip):
            return True
        if any(_ov(a, b) for n, a in self.lanes.items() if n != my_skip for b in their_body):
            return True
        # wires may cross in front of two pins; the text of a label may not stand there
        return any(_ov(one.lanes[n], b) for one, two, s1, s2 in ((self, other, my_skip, their_skip), (other, self, their_skip, my_skip))
                   for n in one.labels if n != s1 for m, b in two.lanes.items())

    def retext(self, others, sp):
        """Move Reference / Value to the first spot round the body clear of `others` (boxes), of the
        body and of its own pin runs. Keeps the library spots when nothing is clear."""
        if not self.ntext or not self.spots:
            return
        l, t, r, b = self.body
        cx, g, h = (l + r) / 2, sp.text_clearance + 0.75, 1.905  # stacked fields: 3 half-steps, a clear gap after snapping
        names = [n for n in ("Reference", "Value") if n in self.spots]
        txt = {"Reference": self.part.ref, "Value": self.part.value}
        w = {n: len(txt[n]) * SC._CH for n in names}
        R_, V_ = "Reference", "Value"
        layouts = [
            {R_: (cx, t - g), V_: (cx, b + g)},                                   # above / below, centred
            {R_: (r + g + w.get(R_, 0) / 2, t - g), V_: (r + g + w.get(V_, 0) / 2, b + g)},  # right corners
            {R_: (l - g - w.get(R_, 0) / 2, t - g), V_: (l - g - w.get(V_, 0) / 2, b + g)},  # left corners
            {R_: (cx, t - g - h), V_: (cx, t - g)},                               # both above
            {R_: (cx, b + g), V_: (cx, b + g + h)},                               # both below
        ]
        cy = (t + b) / 2
        wr, wv = w.get(R_, 0) / 2, w.get(V_, 0) / 2
        layouts += [
            {R_: (r + g + wr, cy - h / 2), V_: (r + g + wv, cy + h / 2)},            # beside, right
            {R_: (l - g - wr, cy - h / 2), V_: (l - g - wv, cy + h / 2)},            # beside, left
        ]
        for k in range(1, 7):  # further out, a grid step at a time
            d = k * 1.27
            layouts += [{R_: (cx, t - g - h - d), V_: (cx, t - g - d)}, {R_: (cx, b + g + d), V_: (cx, b + g + h + d)},
                        {R_: (r + g + wr + d, cy - h / 2), V_: (r + g + wv + d, cy + h / 2)},
                        {R_: (l - g - wr - d, cy - h / 2), V_: (l - g - wv - d, cy + h / 2)}]
        own = [_grow(self.body, sp.clear / 2)] + list(self.lanes.values()) + list(others)
        best = None
        for i, lay in enumerate(layouts):  # first clear layout, else the one with the fewest clashes
            boxes = {n: (lay[n][0] - w[n] / 2, lay[n][1] - 0.75, lay[n][0] + w[n] / 2, lay[n][1] + 0.75) for n in names}
            hits = sum(1 for bx in boxes.values() for o in own if _ov(_grow(bx, sp.text_clearance), o))
            if best is None or (hits, i) < best[:2]:
                best = (hits, i, lay, boxes)
            if hits == 0:
                break
        _, _, lay, boxes = best
        for n in names:
            self.spots[n] = (_snap_half(lay[n][0]), _snap_half(lay[n][1]))
        self.core = self.core[:1] + [_grow(boxes[n], sp.text_clearance) for n in names] + self.core[1 + self.ntext:]
        self.ntext = len(names)

    def shifted(self, dx, dy):
        it = _Item.__new__(_Item)
        it.part, it.x, it.y, it.rot, it.mirror = self.part, self.x + dx, self.y + dy, self.rot, self.mirror
        it.pins = {n: (px + dx, py + dy, o) for n, (px, py, o) in self.pins.items()}
        it.spots = {k: (sx + dx, sy + dy) for k, (sx, sy) in self.spots.items()}
        it.core = [_shift(b, dx, dy) for b in self.core]
        it.ntext, it.body, it.lane_gap = self.ntext, _shift(self.body, dx, dy), self.lane_gap
        it.lanes, it.labels = {n: _shift(b, dx, dy) for n, b in self.lanes.items()}, self.labels
        return it


# ----------------------------------------------------------------------------- validation
def _check(schematic_path, nets, power, no_connect, anchors, seed):
    path = Path(schematic_path) if isinstance(schematic_path, str) else None
    if path is None:
        raise ValueError("schematic_path must be a path to a .kicad_sch file")
    if not path.exists():
        raise FileNotFoundError(f"No schematic at {schematic_path}")
    if path.is_dir():
        raise IsADirectoryError(f"{schematic_path} is a folder, not a .kicad_sch file")
    sch = SC.Sch(schematic_path)
    if not sch.text.lstrip().startswith("(kicad_sch"):
        raise ValueError(f"{schematic_path} is not a KiCad schematic")
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError("seed must be an integer")
    if nets is None:
        raise ValueError("nets is required: {net name: [pin, pin, ...]} (use {} when only power is wired)")
    if not isinstance(nets, dict):
        raise ValueError("nets must be an object {net name: [pin, pin, ...]}")
    if nets:
        R._check_nets(nets)
    power = {} if power is None else power
    if not isinstance(power, dict):
        raise ValueError("power must be an object {rail: [pin, ...]}, e.g. {'GND': ['U1.2']}")
    no_connect = [] if no_connect is None else no_connect
    if not isinstance(no_connect, list) or not all(isinstance(p, str) for p in no_connect):
        raise ValueError("no_connect must be a list of pins like ['U1.4']")
    anchors = {} if anchors is None else anchors
    if not isinstance(anchors, dict):
        raise ValueError("anchors must be an object {ref: [x_mm, y_mm]}")
    for ref, xy in anchors.items():
        if not (isinstance(xy, (list, tuple)) and len(xy) == 2 and
                all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in xy)):
            raise ValueError(f"anchors[{ref!r}] must be [x_mm, y_mm] numbers")
        if not 0 <= xy[0] <= 1189 or not 0 <= xy[1] <= 841:
            raise ValueError(f"anchors[{ref!r}] is off the largest sheet")
    for rail, pins in power.items():
        if not isinstance(rail, str) or not R._NAME_OK.fullmatch(rail):
            raise ValueError(f"Bad rail name {rail!r}")
        if not isinstance(pins, list) or not pins or not all(isinstance(p, str) and "." in p for p in pins):
            raise ValueError(f"power[{rail!r}] must be a non-empty list of pins")
        lib_id = rail if ":" in rail else f"power:{rail}"
        try:
            blk = S.parse(SC._resolve_symbol(lib_id, path.parent))
        except Exception as e:
            raise ValueError(f"{rail!r} is not a power symbol (looked for {lib_id})") from e
        if S.first(blk, "power") is None:
            raise ValueError(f"{lib_id} is not a power symbol")
    seen: dict = {}
    for where, groups in (("net", nets), ("rail", power)):
        for name, pins in groups.items():
            for p in pins:
                if p in seen:
                    raise ValueError(f"Pin {p} is in both {seen[p]} and {where} {name}")
                seen[p] = f"{where} {name}"
    for p in no_connect:
        if p in seen:
            raise ValueError(f"Pin {p} is marked no-connect but is in {seen[p]}")
        seen[p] = "no_connect"
    parts = [_Part(sch, t) for _, _, t in sch.placed() if not (SC._prop(t, "Reference") or "").startswith("#")]
    have = {p for part in parts for p in part.pins()}
    for p in seen:
        if p not in have:
            raise KeyError(f"No pin {p!r} on this sheet")
    sch.asked = seen
    refs = {part.ref for part in parts}
    for ref in anchors:
        if ref not in refs:
            raise KeyError(f"anchors: no part {ref!r} on this sheet")
    return sch, nets, power, no_connect, anchors, parts


# ----------------------------------------------------------------------------- placement
def _ground_net(hit) -> bool:
    """(net, is a rail) of a pin: a ground, by its symbol or, for one without (GNDPLL0), by what the drawing check goes by."""
    return bool(hit) and bool(_GROUND.search(hit[0]) if hit[1] else any(g in hit[0].upper() for g in _CHECK_GROUND))


def _is_conn(part) -> bool:
    return bool(re.match(r"(J|P|CN)\d", part.ref))


def _facing(part, want):
    """(rot, mirror) for a part whose pins all leave on one side, so they point `want`; else None."""
    for rot, mir in ((0, None), (0, "y"), (180, None), (90, None), (270, None)):
        pins, _, _, _ = part.geom(rot, mir)
        outs = {o for _, _, o in pins.values()}
        if outs == {want}:
            return rot, mir
    return None


def _near(s, by_ref, pin_net):
    """Satellite s's attachment to the pin its Near field names, when that is an anchor's and on a net with s."""
    ref, _, num = s.near.partition(".")
    q, hit = by_ref.get((ref, num)), pin_net.get(s.near)
    own = next((n for n in s.numbers if hit and pin_net.get(f"{s.ref}.{n}") == hit), None)
    if q is None or own is None:
        return None
    rest = [pin_net.get(f"{s.ref}.{m}") for m in s.numbers if m != own]
    shunt = len(rest) == 1 and _ground_net(rest[0]) and not _ground_net(hit)
    return ("decap" if shunt else "series"), q.key, num, own


def _attach(parts, nets, power):
    """Who serves whom: satellite key -> (mode, parent key, parent pin number, own pin number)."""
    pin_net = {}
    for name, pins in nets.items():
        for p in pins:
            pin_net[p] = (name, False)
    for rail, pins in power.items():
        for p in pins:
            pin_net[p] = (rail, True)
    by_key = {p.key: p for p in parts}
    anchors = [p for p in parts if p.anchor]
    if not anchors and parts:
        deg = {p.key: sum(1 for q in p.pins() if q in pin_net) for p in parts}
        best = max(parts, key=lambda p: (deg[p.key], -parts.index(p)))
        best.anchor = True
        anchors = [best]
    on_net: dict = {}
    for p in parts:
        for n in p.numbers:
            hit = pin_net.get(f"{p.ref}.{n}")
            if hit:
                on_net.setdefault(hit, []).append((p.key, n))
    att = {}
    served: dict = {}  # (anchor key, pin) -> satellites hung on it
    sats = [p for p in parts if not p.anchor]
    by_ref = {(p.ref, n): p for p in anchors for n in p.numbers}
    for s in sats:
        best = _near(s, by_ref, pin_net)
        if best:
            att[s.key] = best
            served[best[1:3]] = served.get(best[1:3], 0) + 1
            continue
        shared: dict = {}
        for n in s.numbers:
            hit = pin_net.get(f"{s.ref}.{n}")
            if hit and not hit[1]:
                for k, an in on_net[hit]:
                    if by_key[k].anchor:
                        shared.setdefault(k, set()).add(hit[0])
        for n in s.numbers:
            hit = pin_net.get(f"{s.ref}.{n}")
            if hit and not hit[1]:
                for k, an in on_net[hit]:
                    if by_key[k].anchor:
                        # most shared nets, then an IC over a connector (feedback and input parts
                        # belong to the chip), then sheet order
                        others = [pin_net.get(f"{s.ref}.{m}") for m in s.numbers if m != n]
                        two = len(s.numbers) == 2 and others[0]
                        # (a part to ground hangs by its other end)
                        c = (bool(two and _ground_net(hit) and not _ground_net(others[0])),
                             -len(shared[k]), _is_conn(by_key[k]), parts.index(by_key[k]), an)
                        if best is None or c < best[0]:
                            shunt = two and _ground_net(others[0]) and not _ground_net(hit)
                            best = (c, ("decap" if shunt else "series", k, an, n))
        if best is None:
            rails = [(pin_net[f"{s.ref}.{n}"][0], n) for n in s.numbers if pin_net.get(f"{s.ref}.{n}", (0, False))[1]]
            supply = [(r, n) for r, n in rails if not _GROUND.search(r)]
            for r, n in supply:
                for k, an in on_net.get((r, True), []):
                    if by_key[k].anchor:
                        # caps on a rail are shared out over its chips' supply pins: the pin with the
                        # fewest caps so far, then sheet order
                        c = (served.get((k, an), 0), parts.index(by_key[k]), an)
                        if best is None or c < best[0]:
                            mode = "decap" if len(s.numbers) == 2 and any(_GROUND.search(x) for x, _ in rails) else "series"
                            best = (c, (mode, k, an, n))
        if best:
            att[s.key] = best[1]
            served[(best[1][1], best[1][2])] = served.get((best[1][1], best[1][2]), 0) + 1
    changed = True
    while changed:  # chains: a satellite tied only to other satellites follows them
        changed = False
        for s in sats:
            if s.key in att:
                continue
            for n in s.numbers:
                hit = pin_net.get(f"{s.ref}.{n}")
                if not hit or hit[1]:
                    continue
                for k, an in on_net[hit]:
                    if k != s.key and k in att and not by_key[k].anchor:
                        att[s.key] = ("series", k, an, n)
                        changed = True
                        break
                if s.key in att:
                    break
    return att, pin_net


def _rotations(part):
    out = []
    for rot in (0, 90, 180, 270):
        out.append((rot, None))
    return out


def _sat_candidates(part, mode, near, P, o, pin_net, sp=None, min_a=5.08, _riser=False, wide=1, rise=1.25):
    sp = sp or DEFAULT
    """(cost, x, y, rot, reserve boxes) spots for a satellite whose pin `near` connects at point P,
    where o is the direction away from what it serves. wide: how many times further out to look."""
    cands = []
    perp = (o[1], o[0])
    for rot, mir in _rotations(part):
        pins, _, _, _ = part.geom(rot, mir)
        nx, ny, no = pins[near]
        if mode == "decap":
            if no != (0, -1):
                continue
            pen = 0
        else:
            pen = 0 if no == (-o[0], -o[1]) else 6
        reserve = []
        for n, (px, py, po) in pins.items():  # room for a power symbol on its other rail pins
            hit = pin_net.get(f"{part.ref}.{n}")
            if n != near and hit and hit[1]:
                ex, ey = px + po[0] * 5.08, py + po[1] * 5.08
                reserve.append((min(px, ex) - 1.9, min(py, ey) - 1.9, max(px, ex) + 1.9, max(py, ey) + 1.9))
        reach = wide * (12 if mode == "decap" and o[1] == 0 else 6) + math.ceil(sp.clearance / 2.54)  # cap banks line up along a sideways rail
        for a in [2.54 * i for i in range(1, reach + 1)]:
            for b in [0.0] + [s * 2.54 * i for i in range(1, 8 * wide + 1) for s in (1, -1)]:
                if mode == "decap" and o == (0, -1) and abs(b) < 5.08:
                    continue  # beside the wire up from its pin, so the rail runs across into its top
                if mode == "series" and a < min_a:
                    continue
                tx, ty = P[0] + o[0] * a + perp[0] * b, P[1] + o[1] * a + perp[1] * b
                run = []
                if mode == "decap" and o[1] == 0 and abs(ty - P[1]) > 0.01:
                    # the wire dropping from the rail to the cap's top is drawn too: keep it out of the
                    # chip's other pin runs
                    run = [(tx - 0.6, min(P[1], ty), tx + 0.6, max(P[1], ty))]
                if _riser and ty + max(py - ny for px, py, _ in pins.values()) > P[1] - 2.54:
                    continue  # the whole cap stands above the rail it steps up from
                if mode == "decap" and o[1] == 0:
                    # sideways supply pin: caps hang below the rail, side by side along it
                    if ty < P[1] - 0.01:
                        continue
                    cost = a + 1.2 * (ty - P[1]) + pen
                elif mode == "decap" and o == (0, -1):
                    cost = rise * a + abs(b) + pen  # upward supply pin: the rail is up a, across b; lower wins ties
                else:
                    cost = a + 1.5 * abs(b) + pen
                ox_, oy_ = _snap(tx - nx), _snap(ty - ny)
                cands.append((cost, ox_, oy_, rot, mir, reserve + [_shift(r_, -ox_, -oy_) for r_ in run]))
    if mode == "decap" and o[1] == 0 and not _riser:
        # below the rail may be full of the next pins' parts: the rail can also step out and rise,
        # the cap standing beside the riser as on an upward supply pin (one more bend)
        for c in _sat_candidates(part, mode, near, (P[0] + o[0] * 2.54, P[1]), (0, -1), pin_net, sp, min_a,
                                 _riser=True, wide=wide, rise=rise):
            cands.append((c[0] + 6,) + c[1:])
    cands.sort(key=lambda c: (c[0], c[3], c[1], c[2]))
    return cands


def _place_block(anchor, sats_of, att, by_key, pin_net, sp=None):
    """Anchor at its own origin, satellites around it. Returns items keyed by part key.
    Crowded sides depend on who goes first, so a few sibling orders are tried and the one that keeps
    the satellites closest to their pins wins (an unplaced one counts as very far). Capacitors to ground that still
    stand further out than decap_max go first in another try, up to TRIES times."""
    def keys(sk):
        a = att[sk]
        return a[0] == "decap", a[2]
    # A pull-down hanging below its sideways pin stands across the rows under that pin. Among such
    # resistors on one side of the anchor the lowest pin's goes down first and takes the near spot, so
    # the wire of the pin above runs over it instead of through it: they keep the places they had in
    # each order, only swapped among themselves, lowest pin first. Capacitors are left in their order:
    # which of them stands nearest its pin matters more (the drawing check's decap_max) than a crossing.
    apins, _, _, _ = anchor.geom(anchor.rot, anchor.mirror)

    def hangs(sk):
        a = att[sk]
        pin = apins.get(a[2]) if a[1] == anchor.key else None
        return bool(pin) and a[0] == "decap" and pin[2][1] == 0 and ref_prefix(by_key[sk].ref) != "C"

    def lowest_first(order):
        slots = [i for i, sk in enumerate(order) if hangs(sk)]
        by_side: dict = {}
        for i in slots:
            by_side.setdefault(apins[att[order[i]][2]][2], []).append(i)
        out = list(order)
        for side in by_side.values():
            ranked = sorted((order[i] for i in side), key=lambda sk: -apins[att[sk][2]][1])
            for i, sk in zip(side, ranked):
                out[i] = sk
        return out
    orders = [lambda sk: (keys(sk), 0),                      # in-line parts first, then caps
              lambda sk: ((not keys(sk)[0], keys(sk)[1]), 0),  # caps first
              lambda sk: (keys(sk)[1], keys(sk)[0])]           # by parent pin
    reach = (sp or DEFAULT).decap_max

    def astray(items, a2, sk):
        """A capacitor to ground further than decap_max from every pin of the anchor on its net, or left without a place."""
        a = att[sk]
        if a[0] != "decap" or not reach or ref_prefix(by_key[sk].ref) != "C":
            return False
        if a2.get(sk) is None or sk not in items:
            return True
        x, y, _ = items[sk].pins[a[3]]
        net = pin_net.get(f"{sk[0]}.{a[3]}")
        at = [p for n, p in items[anchor.key].pins.items() if pin_net.get(f"{anchor.ref}.{n}") == net]
        return bool(at) and min(abs(x - px) + abs(y - py) for px, py, _ in at) > reach + 0.01
    best = None
    seen = set()
    off, last, more = set(), [], 0
    while orders or off and more < TRIES:
        # after the set orders: those the last try left astray go down before the rest, in rows higher or lower over the chip
        more += not orders
        rise = RISES[more % len(RISES)]
        key = orders.pop(0) if orders else lambda sk: (sk not in off, last.index(sk) if sk in last else 0)
        so = {k: sorted(v, key=key) if k == anchor.key or k in att else list(v) for k, v in sats_of.items()}
        if anchor.key in so:
            so[anchor.key] = lowest_first(so[anchor.key])
        sig = rise, *((k, tuple(v)) for k, v in sorted(so.items(), key=lambda kv: str(kv[0])))
        if sig in seen:
            continue
        seen.add(sig)
        a2 = dict(att)
        items = _place_block_once(anchor, so, a2, by_key, pin_net, sp, rise)
        score, far = 0.0, 0
        stack, mine = [anchor.key], []
        while stack:
            for c in so.get(stack.pop(), []):
                mine.append(c)
                stack.append(c)
        for sk in mine:
            a = att[sk]
            if sk not in items or a[1] not in items:
                score += 1000.0
                far += 1
                continue
            ppx, ppy, _ = items[a[1]].pins[a[2]]
            sx, sy, _ = items[sk].pins[a[3]]
            dist = math.hypot(sx - ppx, sy - ppy)
            far += dist > 12.7 + 0.01  # past a hand's reach of its pin it reads as unrelated
            score += dist
        off = {sk for sk in mine if astray(items, a2, sk)}
        score = (len(off), far, score)
        if best is None or score < best[0]:
            best = (score, items, a2)
        last = so.get(anchor.key, [])
    return best[1]


def _place_block_once(anchor, sats_of, att, by_key, pin_net, sp=None, rise=1.25):
    items = {anchor.key: _Item(anchor, 0.0, 0.0, anchor.rot, anchor.mirror, sp=sp)}
    order = []

    def walk(k):
        for s in sats_of.get(k, []):
            order.append(s)
            walk(s)
    walk(anchor.key)
    for sk in order:
        if att.get(sk) is None or att[sk][1] not in items:
            att[sk] = None
            continue
        mode, pk, pn, near = att[sk]
        parent = items[pk]
        px, py, po = parent.pins[pn]
        part = by_key[sk]
        placed = False
        # an in-line part stands back when a cap to ground also hangs off that pin, so the cap fits
        # at the junction between them
        shunt_too = any(a and a[0] == "decap" and a[1] == pk and a[2] == pn and k != sk and mode == "series"
                        for k, a in att.items())
        min_a = 10.16 + (sp or DEFAULT).clearance / 2 if shunt_too else 5.08
        # a decap with no room by its pin looks twice as far out along its rail before it is parked
        for wide in (1, 2) if mode == "decap" else (1,):
            for cost, x, y, rot, mir, reserve in _sat_candidates(part, mode, near, (px, py), po, pin_net, sp, min_a,
                                                                 wide=wide, rise=rise):
                it = _Item(part, x, y, rot, mir, lanes=False, reserve=reserve, sp=sp)
                clash = False
                for ok, other in items.items():
                    skip = pn if ok == pk else None
                    # the anchor's own text moves out of the way afterwards (retext)
                    if it.clashes(other, near, skip, their_texts=ok != anchor.key):
                        clash = True
                        break
                if not clash:
                    items[sk] = it
                    placed = True
                    break
            if placed:
                break
        if not placed:  # no room near its pin: an orphan spot on the block's edge, found below
            att[sk] = None
    head = items[anchor.key]
    head.retext([b for k, it in items.items() if k != anchor.key for b in it.boxes()], sp or DEFAULT)
    return items


def _bbox(items):
    bs = [b for it in items.values() for b in it.boxes()]
    return (min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs))


def _layout(parts, nets, power, anchors, sp=None):
    sp = sp or DEFAULT
    for p in parts:  # a part pinned in place heads its own block, so nothing else can move it
        if p.ref in anchors:
            p.anchor = True
        elif p.anchor:  # chips stand upright as drawn in the library (connectors are faced below)
            p.rot, p.mirror = 0, None
    att, pin_net = _attach(parts, nets, power)
    by_key = {p.key: p for p in parts}
    sats_of: dict = {}
    for sk, a in att.items():
        sats_of.setdefault(a[1], []).append(sk)
    for k in sats_of:
        # in-line parts first (they have one good spot), then caps (anywhere along their rail)
        sats_of[k].sort(key=lambda sk: (att[sk][0] == "decap", att[sk][2], parts.index(by_key[sk])))
    blocks = []
    done = set()
    for p in parts:
        if p.anchor:
            items = _place_block(p, sats_of, dict(att), by_key, pin_net, sp)
            blocks.append(items)
            done |= set(items)
    for p in parts:  # satellites with nothing to hang on, or no room: blocks of their own
        if p.key not in done:
            blocks.append({p.key: _Item(p, 0.0, 0.0, 0 if not p.anchor else p.rot, None if not p.anchor else p.mirror, sp=sp)})
            done.add(p.key)
    # order blocks: greedy linear arrangement by shared signal nets
    owner = {k: i for i, b in enumerate(blocks) for k in b}
    pin_key = {f"{p.ref}.{n}": p.key for p in parts for n in p.numbers}
    w = [[0] * len(blocks) for _ in blocks]
    for name, pins in nets.items():
        bl = sorted({owner[pin_key[p]] for p in pins if p in pin_key})
        for i in bl:
            for j in bl:
                if i != j:
                    w[i][j] += 1
    total = [sum(r) for r in w]

    def is_conn(i):
        return any(re.match(r"(J|P|CN)\d", k[0]) for k in blocks[i])
    first = min(range(len(blocks)), key=lambda i: (not is_conn(i), -total[i], i)) if blocks else None
    order = [first] if blocks else []
    left = set(range(len(blocks))) - set(order)
    while left:
        nxt = min(left, key=lambda i: (-sum(w[i][j] for j in order), -total[i], i))
        order.append(nxt)
        left.discard(nxt)
    # connectors face the circuit: the first half of the row points right, the rest left
    for pos, i in enumerate(order):
        a = next((k for k in blocks[i] if by_key[k].anchor), None)
        if a is None or not _is_conn(by_key[a]) or a[0] in anchors:
            continue
        f = _facing(by_key[a], (1, 0) if pos < max(1, len(order)) / 2 else (-1, 0))
        if f and f != (by_key[a].rot, by_key[a].mirror):
            by_key[a].rot, by_key[a].mirror = f
            members = set(blocks[i])
            blocks[i] = _place_block(by_key[a], sats_of, dict(att), by_key, pin_net, sp)
            for k in sorted(members - set(blocks[i]), key=lambda k: parts.index(by_key[k])):
                blocks.append({k: _Item(by_key[k], 0.0, 0.0, 0, None, sp=sp)})
                order.append(len(blocks) - 1)
    def pack():
        # fixed blocks (anchors given) go where asked; the rest are packed in rows
        fixed, placed = [], {}
        for i in order:
            hit = [k for k in blocks[i] if k[0] in anchors]
            if hit:
                k = hit[0]
                ax, ay = anchors[k[0]]
                it = blocks[i][k]
                dx, dy = _snap(ax) - it.x, _snap(ay) - it.y
                placed[i] = (dx, dy)
                fixed.append(_shift(_bbox(blocks[i]), dx, dy))
        # every block's pins (relative to the block) for the wire-length score
        pins_of = []
        for b in blocks:
            d = {}
            for k, it in b.items():
                for n, (x, y, _) in it.pins.items():
                    d[f"{k[0]}.{n}"] = (x, y)
            pins_of.append(d)
        # each net's pins by block: {block: [pin positions, relative to the block]}
        links = [{j: at for j, d in enumerate(pins_of) if (at := [d[p] for p in pins if p in d])}
                 for pins in nets.values() if len(pins) > 1]
        g = sp.block_gap
        # Manhattan undercounts the routed path (it bends round bodies): leave some slack
        lim = 0.8 * sp.label_length if sp.label_length else None

        def spots_for(i, boxes, pw, ph):
            """Grid offsets that put block i beside a block already down (edges aligned), on the page and
            a full block gap from everything."""
            bb = _bbox(blocks[i])
            bw, bh = bb[2] - bb[0], bb[3] - bb[1]
            want = [(sp.margin, sp.margin)] if not boxes else []
            # line up with any block's edge (or the margin), not only the neighbour's: the neighbour's own
            # edges may be blocked by a third block
            ys = {sp.margin} | {v for f in boxes.values() for v in (f[1], f[3] - bh, (f[1] + f[3] - bh) / 2,
                                                                    f[3] + g, f[1] - g - bh)}
            xs = {sp.margin} | {v for f in boxes.values() for v in (f[0], f[2] - bw, (f[0] + f[2] - bw) / 2,
                                                                    f[2] + g, f[0] - g - bw)}
            for f in boxes.values():
                want += [(x, y) for y in ys for x in (f[2] + g, f[0] - g - bw)]
                want += [(x, y) for x in xs for y in (f[3] + g, f[1] - g - bh)]
            want = list(dict.fromkeys((round(x, 3), round(y, 3)) for x, y in want))
            out = []
            taken = [_grow(f, g / 2 - 0.01) for f in boxes.values()]
            for x, y in want:
                # the grid snap may pull the block into the margin or the gap: try the next grid steps
                sx, sy = _snap(x - bb[0]), _snap(y - bb[1])
                for dx, dy in sorted(((sx + a * G, sy + b * G) for a in (0, 1, -1) for b in (0, 1, -1)),
                                     key=lambda v: abs(v[0] - sx) + abs(v[1] - sy)):
                    dx, dy = round(dx, 4), round(dy, 4)
                    cand = _shift(bb, dx, dy)
                    if cand[0] < sp.margin - 0.01 or cand[1] < sp.margin - 0.01 or cand[2] > pw - sp.margin                         or cand[3] > ph - sp.margin:
                        continue
                    room = _grow(cand, g / 2 - 0.01)
                    if any(_ov(room, f) for f in taken):
                        continue
                    out.append((dx, dy, cand))
                    break
            return out

        def wire_len(res, only=None):
            """Per net, a spanning tree over its blocks: each block's nearest hop to the others already
            counted (Manhattan, pin to pin). only=i: just the nets that touch block i."""
            tot = 0.0
            for link in links:
                if len(link) < 2 or (only is not None and only not in link):
                    continue
                at = {j: [(px + dx, py + dy) for px, py in link[j]] for j, (dx, dy) in res.items() if j in link}
                if len(at) < 2:
                    continue
                js = list(at)
                done = [js[0]]
                rest = js[1:]
                while rest:
                    hop = min((min(abs(a[0] - b[0]) + abs(a[1] - b[1]) for a in at[r] for b in at[d]), r)
                              for r in rest for d in done)
                    tot += hop[0]
                    # past label_length the router gives up and labels the net: steer clear of that
                    if lim and hop[0] > lim:
                        tot += 4 * (hop[0] - lim)
                    done.append(hop[1])
                    rest.remove(hop[1])
            return tot

        def spread(boxes):
            bs = list(boxes.values())
            return (max(b[2] for b in bs) - min(b[0] for b in bs)) + (max(b[3] for b in bs) - min(b[1] for b in bs))

        for name, pw, ph in PAPERS:
            res = dict(placed)
            boxes = {i: _shift(_bbox(blocks[i]), *placed[i]) for i in placed}
            fits = True
            for i in order:  # greedy: each block where its nets to the blocks already down are shortest
                if i in res:
                    continue
                best = None
                for dx, dy, cand in spots_for(i, boxes, pw, ph):
                    res[i] = (dx, dy)
                    boxes[i] = cand
                    score = (wire_len(res, i) + 0.25 * spread(boxes), cand[1], cand[0])
                    if best is None or score < best[0]:
                        best = (score, dx, dy, cand)
                res.pop(i, None)
                boxes.pop(i, None)
                if best is None:
                    fits = False
                    break
                res[i] = (best[1], best[2])
                boxes[i] = best[3]
            if fits:
                # then lift each block out and drop it back where the whole sheet's nets come out shortest,
                # until nothing moves (an early block may have taken the spot a later one needed)
                for _ in range(4):
                    moved = False
                    for i in order:
                        if i in placed or len(res) < 2:
                            continue
                        cur = wire_len(res) + 0.25 * spread(boxes)
                        keep = (res.pop(i), boxes.pop(i))
                        best = None
                        for dx, dy, cand in spots_for(i, boxes, pw, ph):
                            res[i], boxes[i] = (dx, dy), cand
                            sc = wire_len(res) + 0.25 * spread(boxes)
                            if sc < cur - 0.5 and (best is None or sc < best[0]):
                                best = (sc, (dx, dy), cand)
                        res[i], boxes[i] = (best[1], best[2]) if best else keep
                        moved |= best is not None
                    if not moved:
                        break
            if fits or name == "A0":
                if not fits:  # even A0 is full: stack the rest below everything
                    y = max((b[3] for b in boxes.values()), default=sp.margin) + sp.block_gap
                    for i in order:
                        if i not in res:
                            bb = _bbox(blocks[i])
                            res[i] = (_snap(sp.margin - bb[0]), _snap(y - bb[1]))
                            y += bb[3] - bb[1] + sp.block_gap
                pack.score = (not fits, PAPERS.index((name, pw, ph)), wire_len(res) + 0.25 * spread(boxes))
                return res, name
        raise AssertionError("unreachable")

    res, name = pack()
    # connectors face where their nets actually went (the first guess came from the block order)
    at = {}
    for i, (dx, dy) in res.items():
        for k, it in blocks[i].items():
            for n, (x, y, o) in it.pins.items():
                at[f"{k[0]}.{n}"] = (x + dx, y + dy, o, i)
    flipped = False
    for i in order:
        a = next((k for k in blocks[i] if by_key[k].anchor), None)
        if a is None or not _is_conn(by_key[a]) or a[0] in anchors:
            continue
        mine = [f"{a[0]}.{n}" for n in by_key[a].numbers]
        outs = {at[p][2] for p in mine if p in at}
        if len(outs) != 1 or next(iter(outs))[1] != 0:
            continue
        dxs = [at[q][0] - at[p][0] for p in mine for pins in nets.values() if p in pins
               for q in pins if q in at and at[q][3] != i]
        if not dxs:
            continue
        want = (1, 0) if sum(dxs) > 0 else (-1, 0)
        f = _facing(by_key[a], want)
        if want != next(iter(outs)) and f:
            by_key[a].rot, by_key[a].mirror = f
            members = set(blocks[i])
            blocks[i] = _place_block(by_key[a], sats_of, dict(att), by_key, pin_net, sp)
            for k in sorted(members - set(blocks[i]), key=lambda k: parts.index(by_key[k])):
                blocks.append({k: _Item(by_key[k], 0.0, 0.0, 0, None, sp=sp)})
                order.append(len(blocks) - 1)
            flipped = True
    if flipped:
        res, name = pack()
    # a chip whose nets leave from the side away from where they go: try it (with its satellites)
    # mirrored left to right, and keep that if the sheet's wiring comes out shorter and none of its satellites
    # lands further from the pin it serves (its texts don't mirror, so there may be less room on the other side)
    def reach(block):
        return max((math.dist(it.pins[own][:2], block[parent].pins[num][:2]) for k, it in block.items()
                    if k in att for _, parent, num, own in (att[k],) if parent in block), default=0.0)
    for i in list(order):
        a = next((k for k in blocks[i] if by_key[k].anchor), None)
        if a is None or a[0] in anchors or _is_conn(by_key[a]) or len(order) < 2:
            continue
        p = by_key[a]
        old_blk, old_m, old_score = blocks[i], p.mirror, pack.score
        p.mirror = None if p.mirror == "y" else "y"
        new_blk = _place_block(p, sats_of, dict(att), by_key, pin_net, sp)
        if set(new_blk) == set(old_blk) and reach(new_blk) <= reach(old_blk) + 0.01:
            blocks[i] = new_blk
            r2, n2 = pack()
            if pack.score < old_score:
                res, name = r2, n2
                continue
        blocks[i], p.mirror = old_blk, old_m
        pack.score = old_score
    plan = [(blocks[i], res[i]) for i in order]
    if not anchors:
        plan = _power_enters_left(plan, parts, nets, pin_net, sp)
    return plan, name


def _centres(plan) -> dict:
    return {k: ((it.body[0] + it.body[2]) / 2 + dx, (it.body[1] + it.body[3]) / 2 + dy)
            for items, (dx, dy) in plan for k, it in items.items()}


def _power_enters_left(plan, parts, nets, pin_net, sp):
    """Power enters where the flow starts: when a connector that brings a rail onto the board (no part
    on the sheet makes that rail: no power_out pin of a real part on it) came out past the first quarter
    of the sheet left to right, draw the whole sheet mirrored left to right. Every block keeps its
    shape, so the satellites stay beside the pins they serve. Kept as placed when mirroring would turn
    more driver-to-input hops against the flow than it puts with it."""
    made = {pin_net[f"{p.ref}.{lp['number']}"][0] for p in parts if not _is_conn(p) for lp in p.libpins
            if lp["type"] == "power_out" and f"{p.ref}.{lp['number']}" in pin_net}
    entry = [p.key for p in parts if _is_conn(p) and any(
        pin_net.get(f"{p.ref}.{n}", ("", False))[1] and not _GROUND.search(pin_net[f"{p.ref}.{n}"][0])
        and pin_net[f"{p.ref}.{n}"][0] not in made for n in p.numbers)]
    c = _centres(plan)
    if not entry or len(c) < 2:
        return plan
    lo, hi = min(x for x, _ in c.values()), max(x for x, _ in c.values())
    if not any(k in c and c[k][0] > lo + 0.25 * (hi - lo) + 0.01 for k in entry):
        return plan
    if any(k in c and c[k][0] < lo + 0.25 * (hi - lo) - 0.01 for k in entry):
        return plan          # another entry connector already sits at the start: mirroring only swaps them
    typ = {f"{p.ref}.{lp['number']}": (p.key, lp["type"]) for p in parts for lp in p.libpins}
    fwd = back = 0
    for pins in nets.values():
        drv = [typ[q][0] for q in pins if q in typ and typ[q][1] in _DRIVES]
        lds = [typ[q][0] for q in pins if q in typ and typ[q][1] == "input"]
        for a in drv:
            for b in lds:
                if a != b and a in c and b in c:
                    fwd += c[b][0] - c[a][0] > 0.01
                    back += c[b][0] - c[a][0] < -0.01
    if back < fwd:
        return plan
    boxes = [_shift(b, dx, dy) for items, (dx, dy) in plan for it in items.values() for b in it.core + [it.body]]
    C = _snap(min(b[0] for b in boxes) + max(b[2] for b in boxes))
    out = []
    for items, (dx, dy) in plan:
        new = {}
        for k, it in items.items():
            m = _reflected(it.shifted(dx, dy), C)
            if m is None:
                return plan
            new[k] = m
        out.append((new, (0.0, 0.0)))
    return out


def _reflected(it, C):
    """The item drawn mirrored left to right about x = C/2: the (rotation, mirror) whose pins land on
    the reflected pins, its boxes and field spots reflected. None when no orientation fits."""
    def box(b):
        return (round(C - b[2], 4), b[1], round(C - b[0], 4), b[3])
    X = round(C - it.x, 4)
    want = {n: (C - px, py, (-o[0], o[1])) for n, (px, py, o) in it.pins.items()}
    for mir in (None, "y", "x"):
        for rot in (0, 90, 180, 270):
            pins = it.part.geom(rot, mir)[0]
            if all(n in pins and abs(X + pins[n][0] - w[0]) < 0.01 and abs(it.y + pins[n][1] - w[1]) < 0.01
                   and pins[n][2] == w[2] for n, w in want.items()):
                m = _Item.__new__(_Item)
                m.part, m.x, m.y, m.rot, m.mirror = it.part, X, it.y, rot, mir
                m.pins = {n: (X + pins[n][0], it.y + pins[n][1], pins[n][2]) for n in want}
                m.spots = {k: (round(C - sx, 4), sy) for k, (sx, sy) in it.spots.items()}
                m.core = [box(b) for b in it.core]
                m.ntext, m.body, m.lane_gap = it.ntext, box(it.body), it.lane_gap
                m.lanes, m.labels = {n: box(b) for n, b in it.lanes.items()}, it.labels
                return m
    return None


# ----------------------------------------------------------------------------- writing
def _strip(text: str, heads) -> tuple[str, int]:
    spans = []
    for h in heads:
        spans += list(S.top_level_blocks(text, h))
    for s, e in sorted(spans, reverse=True):
        ls = text.rfind("\n", 0, s) + 1
        le = e + 1 if text[e:e + 1] == "\n" else e
        if text[ls:s].strip() == "":
            s, e = ls, le
        text = text[:s] + text[e:]
    return text, len(spans)


def _rewrite_symbol(blk: str, it: _Item) -> str:
    blk = re.sub(r"\(at\s+[-\d.]+\s+[-\d.]+(?:\s+[-\d.]+)?\)", f"(at {S.fmt(it.x)} {S.fmt(it.y)} {S.fmt(it.rot)})", blk, count=1)
    head_end = blk.find("(property")
    head, tail = blk[:head_end], blk[head_end:]
    head = re.sub(r"\s*\(mirror [xy]\)", "", head)
    if it.mirror in ("x", "y"):
        head = re.sub(r"(\(at [^()]*\))", rf"\1\n\t\t(mirror {it.mirror})", head, count=1)
    blk = head + tail
    props = list(S.top_level_blocks(blk, "property"))
    for s, e in reversed(props):
        pt = blk[s:e]
        name = S.parse(pt)[1]
        if name in it.spots:
            x, y = it.spots[name]
            ang = 90 if round(it.rot) % 180 == 90 else 0
            pt = re.sub(r"\s*\(justify[^()]*\)", "", pt)
        else:
            x, y, ang = it.x, it.y, 0
        pt = re.sub(r"\(at\s+[-\d.]+\s+[-\d.]+(?:\s+[-\d.]+)?\)", f"(at {S.fmt(x)} {S.fmt(y)} {S.fmt(ang)})", pt, count=1)
        blk = blk[:s] + pt + blk[e:]
    return blk


def _seg_cuts(seg, box, e=0.1) -> bool:
    """A wire runs through the inside of a box (running along its edge is fine)."""
    l, t, r, b = box[0] + e, box[1] + e, box[2] - e, box[3] - e
    (x1, y1), (x2, y2) = seg
    if x1 == x2:
        return l < x1 < r and min(y1, y2) < b and max(y1, y2) > t
    if y1 == y2:
        return t < y1 < b and min(x1, x2) < r and max(x1, x2) > l
    return False


def _tidy_fields(path: str, sp) -> int:
    """Last pass: a Reference / Value that a wire crosses, or that lies on another text, a label or a
    body, moves to the first clear spot round its own symbol (any step before may have crowded it)."""
    sch = SC.Sch(path)
    tree = S.parse(sch.text)
    segs = []
    for w in S.find(tree, "wire"):
        pts = [(float(q[1]), float(q[2])) for q in S.find(S.first(w, "pts"), "xy")]
        segs += list(zip(pts, pts[1:]))
    for _, _, t in sch.placed():  # pin lines too: no text on a part's own leads
        try:
            lib = sch.lib_symbol_tree(SC._lib_key(t))
        except KeyError:
            continue
        lens = {q["number"]: q.get("length", 0) for q in SC._lib_pins(lib, SC._sym_summary(t)["unit"])}
        for q in SC._pin_positions(sch, t):
            ln = float(lens.get(q["pin"].rsplit(".", 1)[1], 0) or 0)
            ox, oy = q["outward"]
            if ln > 0:
                segs.append(((q["x_mm"], q["y_mm"]), (q["x_mm"] - ox * ln, q["y_mm"] - oy * ln)))
    texts = R.text_boxes(sch, owners=True)
    # the router's label boxes and the drawing check's (a little longer for long names): a field
    # clear of both passes the check's text_overlap
    labels = R.label_boxes(sch) + [b for _, _, b in _label_boxes(_wires_and_labels(tree)[1])]
    bodies = R.body_boxes(path)
    gap = sp.text_clearance / 2

    def bad(ref, field, box, others):
        if any(_seg_cuts(sg, _grow(box, gap)) for sg in segs):  # a clear gap to wires, not just no cut
            return True
        if any(_ov(_grow(box, gap), o) for o in others + labels):
            return True
        return any(_ov(box, b) for r, bs in bodies.items() if r != ref or not ref.startswith("#") for b in bs)

    moves = {}
    for i, (ref, field, box) in enumerate(texts):
        others = [b for j, (_, _, b) in enumerate(texts) if j != i]
        if not bad(ref, field, box, others):
            continue
        own = bodies.get(ref) or [box]
        l, t, r, b = (min(q[0] for q in own), min(q[1] for q in own), max(q[2] for q in own), max(q[3] for q in own))
        w, h = box[2] - box[0], box[3] - box[1]
        w, h = max(w, h), min(w, h)  # laid out horizontally
        cx, cy = (l + r) / 2, (t + b) / 2
        g0 = sp.text_clearance + h / 2
        cands = []
        for k in range(0, 8):
            d = k * G
            cands += [(cx, t - g0 - d), (cx, b + g0 + d), (r + g0 + w / 2 + d, cy), (l - g0 - w / 2 - d, cy),
                      (r + g0 + w / 2 + d, t - g0 - d), (l - g0 - w / 2 - d, b + g0 + d)]
        for x, y in cands:
            x, y = _snap_half(x), _snap_half(y)
            nb = (x - w / 2, y - h / 2, x + w / 2, y + h / 2)
            if not bad(ref, field, nb, others + [mv[2] for mv in moves.values()]):
                moves[(ref, field)] = (x, y, nb)
                texts[i] = (ref, field, nb)
                break
    if not moves:
        return 0
    text = sch.text
    for s, e in reversed(list(S.top_level_blocks(text, "symbol"))):
        blk = text[s:e]
        t = S.parse(blk)
        ref = SC._prop(t, "Reference") or ""
        if not any(k[0] == ref for k in moves):
            continue
        at = S.first(t, "at")
        rot = round(float(at[3]) if len(at) > 3 else 0) % 360
        for ps, pe in reversed(list(S.top_level_blocks(blk, "property"))):
            pt = blk[ps:pe]
            name = S.parse(pt)[1]
            if (ref, name) not in moves:
                continue
            x, y, _ = moves[(ref, name)]
            ang = 90 if rot in (90, 270) else 0  # reads horizontally whatever the symbol's turn
            pt = re.sub(r"\s*\(justify[^()]*\)", "", pt)
            pt = re.sub(r"\(at\s+[-\d.]+\s+[-\d.]+(?:\s+[-\d.]+)?\)", f"(at {S.fmt(x)} {S.fmt(y)} {S.fmt(ang)})", pt, count=1)
            blk = blk[:ps] + pt + blk[pe:]
        text = text[:s] + blk + text[e:]
    sch.text = text
    sch.save()
    return len(moves)


def tidy_fields(schematic_path: str) -> int:
    """_tidy_fields at the sheet's own style spacing, for whoever adds labels after a layout (naming
    the nets puts a label on each wired net, and a short net has room for it only over a field).
    Returns how many fields moved."""
    from .style import load as _style
    st = _style(schematic_path)
    return _tidy_fields(schematic_path, Spacing(**{name: st[name] for name, *_ in Spacing.FIELDS}))


def _whose_label(kind: str, name: str, pins: list, asked: dict) -> str | None:
    """Which of the pins on one point the label belongs to, by what is asked of each ({pin: 'net B', 'rail GND',
    'no_connect'}): one on the net of the label's name, else one that is not on a rail of another name. Still pins of
    different nets: only the user knows."""
    pool = [p for p in pins if asked.get(p) in (f"net {name}", f"rail {name}")] \
        or [p for p in pins if asked.get(p) != "no_connect" and not asked.get(p, "").startswith("rail ")] \
        or [p for p in pins if asked.get(p) != "no_connect"] or pins
    if len({asked.get(p, p) for p in pool}) > 1:
        raise ValueError(f"the {kind} label {name!r} lies where pins of different nets meet: "
                         + ", ".join(f"{p} ({asked.get(p, 'in no net given')})" for p in pool)
                         + ". Move these parts apart (move_schematic_symbol), or take the label off and put it back "
                           "afterwards with label_pin")
    return pool[0] if pool else None


def _port_labels(sch):
    """Global / hierarchical labels touching a pin: (kind, text, shape, pin)."""
    m = R._Model(sch, by_name=False)
    tree = sch.tree
    out = []
    stub_ends: dict = {}
    for w in S.find(tree, "wire"):
        pts = [(R._c(float(q[1])), R._c(float(q[2]))) for q in S.find(S.first(w, "pts"), "xy")]
        if len(pts) == 2:
            stub_ends.setdefault(pts[0], set()).add(pts[1])
            stub_ends.setdefault(pts[1], set()).add(pts[0])
    for kind, head in (("global", "global_label"), ("hierarchical", "hierarchical_label")):
        for lb in S.find(tree, head):
            at = S.first(lb, "at")
            cell = (R._c(float(at[1])), R._c(float(at[2])))
            comp = m.comp(("C", cell))
            # the pin the label was put on: stray wire (or parts piled on one point) may join it to
            # other pins too, so first the pin whose straight stub reaches the label, then the nearest
            # label_pin draws a stub wire from the pin to the label: a pin at the far end of a wire
            # ending at the label is the one it was put on, even when parts piled on one point
            # put other pins on the label itself
            def ray(info):
                if info["cell"] in stub_ends.get(cell, ()):
                    return -1
                (px, py), (ox, oy) = info["cell"], info["out"]
                return next((k for k in range(0, 5) if (px + ox * k, py + oy * k) == cell), 9)
            def aside(info):      # 0: the label lies straight out of the pin, as label_pin puts it
                (px, py), (ox, oy) = info["cell"], info["out"]
                dx, dy = cell[0] - px, cell[1] - py
                return 0 if dx * oy == dy * ox and dx * ox + dy * oy >= 0 else 1
            touching = [((ray(info), abs(info["cell"][0] - cell[0]) + abs(info["cell"][1] - cell[1]), aside(info)), p)
                        for p, info in sorted(m.pins.items()) if m.comp(info["node"]) == comp]
            best = min(touching)[0] if touching else None
            pin = _whose_label(kind, str(lb[1]), [p for k, p in touching if k == best], getattr(sch, "asked", {}))
            shape = S.first(lb, "shape")
            if pin:
                out.append((kind, str(lb[1]), str(shape[1]) if shape else "bidirectional", pin))
    return out


def _reattach_ports(path, ports, nets):
    """Every port label back on its pin: first each one that has a clear way, then the others. One that goes round
    others takes the cells it finds free, and those may be the only way out of a pin whose label is still to come. One with
    no clear way at its own pin goes to another pin of its net that has one, before anything is drawn over."""
    left = [(*port, next((ps for ps in nets.values() if port[3] in ps), [])) for port in ports]
    left.sort(key=lambda p: len(p[4]) > 1)      # a pin alone on its net has one place for its label, the others can wait
    left = [p for p in left if not _port_at(path, *p, clear_only=True)]
    left = [(k, name, shape, pin, peers) for k, name, shape, pin, peers in left
            if not any(_port_at(path, k, name, shape, q, peers, clear_only=True) for q in peers if q != pin)]
    for port in left:
        _reattach_port(path, *port)


def _reattach_port(path, kind, name, shape, pin, peers=()):
    """Put a port label back on its pin; where that has no room, on another pin of the net (peers), which the sheet's
    wiring joins to it."""
    why = None
    for q in (pin, *(p for p in peers if p != pin)):
        try:
            return _port_at(path, kind, name, shape, q, peers)
        except ValueError as e:
            why = why or e
    raise why


def _port_at(path, kind, name, shape, pin, peers=(), clear_only=False) -> bool:
    """Put a port label on this pin after the layout moved the part: straight out when the text clears
    everything, else a dog-leg aside that keeps off the cells straight out of every other pin, else a
    longer straight stub on a run clear of parts, connections, those cells and the label's own text, else
    a dog-leg that may cross another pin's first cells, else any straight stub onto free cells (never on
    top of a part in line with the pin, never onto a cell another net connects at). clear_only: only one of the first
    three, else nothing is drawn and the answer is False."""
    from .sch_power import label_spot
    spot = label_spot(path, pin, kind, name, 1, peers=peers)
    sch = SC.Sch(path)
    pi = SC._pin_xy(sch, pin)
    ox, oy = pi["outward"]
    ang = SC._DIR_ANGLE.get((ox, oy), 0)
    run = None
    if not spot:
        m = R._Model(sch, by_name=False)
        c0 = m.pins[pin]["cell"] if pin in m.pins else (R._c(pi["x_mm"]), R._c(pi["y_mm"]))
        head = {"local": "label", "global": "global_label"}.get(kind, "hierarchical_label")
        fronts = {(q["cell"][0] + q["out"][0] * i, q["cell"][1] + q["out"][1] * i)
                  for n, q in m.pins.items() if n != pin for i in (1, 2)}

        def clear(r):
            box = R._label_box(head, name, R._mm(r[-1][0]), R._mm(r[-1][1]), ang)
            return not any(c in m.occ or c in m.geo or c in fronts for c in r) and m.label_clear(box) and \
                not any(c in m.occ or c in m.geo for c in R._label_cells(box))
        runs = [[(c0[0] + ox * i, c0[1] + oy * i) for i in range(1, k + 1)] for k in range(2, 21)]
        run = next((r for r in runs if clear(r)), None)
        if run is None and clear_only:
            return False
        if run is None:
            spot = label_spot(path, pin, kind, name, 1, peers=peers, strict=False)
        if run is None and not spot:     # last: any straight run onto free cells (never joining another net)
            run = next((r for r in runs if not any(c in m.occ or c in m.geo for c in r)), None)
            if run is None:
                raise ValueError(f"no free room to re-attach the {kind} label {name!r} on {pin}: "
                                 f"give the layout more room (block_gap, pin_lane) or move the label")
    if spot:
        cells, ang, junction = spot
        pts = [(R._mm(c[0]), R._mm(c[1])) for c in cells]
        pts[0] = (pi["x_mm"], pi["y_mm"]) if not junction else pts[0]
        if junction:
            sch.insert(SC._junction_block(pts[0]))
    else:
        pts = [(pi["x_mm"], pi["y_mm"]), (R._mm(run[-1][0]), R._mm(run[-1][1]))]
    for u, v in zip(pts, pts[1:]):
        sch.insert(SC._wire([u, v]))
    sch.insert(SC._label_block(kind, name, pts[-1][0], pts[-1][1], ang).replace("(shape bidirectional)",
                                                                              f"(shape {shape})"))
    sch.save()
    return True


@mcp.tool()
def auto_layout_schematic(schematic_path: str, nets: dict, power: dict | None = None,
                          no_connect: list | None = None, anchors: dict | None = None, seed: int = 0,
                          clearance: float | None = None, text_clearance: float | None = None,
                          pin_lane: float | None = None, sat_lane: float | None = None,
                          block_gap: float | None = None, margin: float | None = None,
                          label_length: float | None = None, ground_symbol: str | None = None) -> dict:
    """Lay out a whole sheet automatically. Add the parts first (add_symbol, anywhere), then give the
    connections: nets {'VOUT': ['U1.5', 'R1.1']}, power {'GND': ['U1.2', 'C1.2'], '+3V3': [...]},
    no_connect ['U1.4'], optionally anchors {'U1': [x_mm, y_mm]} to pin parts in place.
    Every small part goes beside the IC pin it serves (series parts in line, decoupling caps hanging
    off their supply pin, chains continuing), blocks are packed left to right by how much they
    connect, then power is wired (one symbol per group of nearby pins), nets are routed and
    port labels re-attached. No wire is drawn across another net's wire, whatever the style's
    max_crossings allows (that is the drawing check's limit for sheets drawn by hand): a net with no
    clear way is a pair of labels, except a short hop (over a rail, or shorter over a signal) and a capacitor to ground that
    would be left with no wire to the pin it serves. Wires, local labels, no-connects and power symbols already on the sheet
    are replaced; global/hierarchical labels stay on their pins. Same input, same sheet.
    ground_symbol: how GND is drawn: 'earth' (stem and three bars), 'gnd', 'gndref', 'chassis' or a
    power lib_id; the net stays GND. Every spacing and the ground symbol default to the project's
    style (get_schematic_style / set_schematic_style); an argument given here wins for this call.
    Spacing (mm, all adjustable): clearance between part outlines (5.08), text_clearance round
    reference/value text (1.27), pin_lane kept free in front of IC/connector pins (5.08), sat_lane in
    front of small-part pins (2.54), block_gap between blocks (12.7), margin to the page edge (25.4),
    label_length: wires longer than this become net-label pairs (63.5; 0 = always draw the wire).
    The new sheet's nets are read back (KiCad's netlist) before it is written: if one differs from what was asked,
    nothing is written and the error names the pin and both nets. The same when a port label lies where pins of
    different nets meet, as with parts still piled on one point.
    The looks can't always be held on a crowded sheet: not_ideal lists what the drawing check still finds (a capacitor far
    from its pin, a text on a wire); another spacing, explore_schematic or a move by hand mends it."""
    _args = locals()
    with held_back():
        out, sch, rails, ports, sp = _lay_out(**_args)
        nets_kept.check(sch.path, read_text(sch.path), nets, rails, ports)
        from .sch_drawing_check import check_drawing
        left = [f"{i['kind']}: {i['what']}" for i in check_drawing(str(sch.path))["issues"] if i["sheet"] == sch.path.name]
        left += _strayed(SC.Sch(str(sch.path)), nets, sp)
    return {**out, **({"not_ideal": left[:20], **({"not_ideal_more": len(left) - 20} if len(left) > 20 else {})} if left else {})}


def _strayed(sch, nets, sp) -> list[str]:
    """The two-pin parts that stand further from every chip pin they serve than the lane in front of it and their own
    length: something was in the way there."""
    parts = [_Part(sch, t) for _, _, t in sch.placed() if not (SC._prop(t, "Reference") or "").startswith("#")]
    at = {p["pin"]: (p["x_mm"], p["y_mm"]) for _, _, t in sch.placed() for p in SC._pin_positions(sch, t)}
    chips = {q for p in parts if p.anchor and not _is_conn(p) for q in p.pins()}
    out = []
    for p in parts:
        own = p.pins()
        if p.anchor or len(own) != 2:
            continue
        served = [(math.dist(at[a], at[b]), b) for pins in nets.values() for a in pins if a in own for b in pins if b in chips]
        if served and min(served)[0] > sp.pin_lane + math.dist(at[own[0]], at[own[1]]) + 0.01:
            out.append(f"part_far_from_pin: {p.ref} is {min(served)[0]:.1f} mm from {min(served)[1]}")
    return out


def _lay_out(schematic_path, nets, power, no_connect, anchors, seed, clearance, text_clearance, pin_lane, sat_lane,
             block_gap, margin, label_length, ground_symbol) -> tuple:
    from .style import load as _style
    st = _style(schematic_path) if isinstance(schematic_path, str) and Path(schematic_path).exists() else _style()
    given = dict(clearance=clearance, text_clearance=text_clearance, pin_lane=pin_lane, sat_lane=sat_lane,
                 block_gap=block_gap, margin=margin, label_length=label_length, decap_max=None)
    sp = Spacing(**{k: (st[k] if v is None else v) for k, v in given.items()})
    if ground_symbol is None:
        ground_symbol = st["ground_symbol"]
    sch, nets, power, no_connect, anchors, parts = _check(schematic_path, nets, power, no_connect, anchors, seed)
    from .sch_power import _rail_value, _wire_power, reserve
    ports = _port_labels(sch)
    by_ref = {(p.ref, n): p for p in parts for n in p.numbers}
    small = {q for p in parts if not p.anchor for q in p.pins()}
    for kind, name, _, pin in ports:    # the room is kept while parts are placed, not looked for afterwards
        peers = next((ps for ps in nets.values() if pin in ps), [pin])
        if small & set(peers) and len(peers) > 1:   # what is wired to this pin stands there (its capacitor, near), and the label may hang on that
            continue
        box = R._label_box(f"{kind}_label", name, 0.0, 0.0, 0)
        for q in peers:     # another chip's pin on the net takes the same label, where no wire goes that far
            ref, n = q.split(".", 1)
            by_ref[ref, n].room[n] = _snap(box[2] + 3 * G)      # its stub, its text and the steps kept free before what faces it
    plan, paper = _layout(parts, nets, power, anchors, sp)
    text = sch.text
    text, _ = _strip(text, ("wire", "junction", "label", "no_connect", "global_label", "hierarchical_label"))
    # power symbols out, every part to its spot
    spans = [(s, e, S.parse(text[s:e])) for s, e in S.top_level_blocks(text, "symbol")]
    where = {}
    for items, (dx, dy) in plan:
        for k, it in items.items():
            where[k] = it.shifted(dx, dy)
    for s, e, t in reversed(spans):
        ref = SC._prop(t, "Reference") or ""
        if ref.startswith("#"):
            ls = text.rfind("\n", 0, s) + 1
            le = e + 1 if text[e:e + 1] == "\n" else e
            text = text[:ls] + text[le:] if text[ls:s].strip() == "" else text[:s] + text[e:]
            continue
        k = (ref, SC._sym_summary(t)["unit"])
        if k in where:
            text = text[:s] + _rewrite_symbol(text[s:e], where[k]) + text[e:]
    text = re.sub(r'\(paper "[^"]*"\)', f'(paper "{paper}")', text, count=1)
    sch.text = text
    sch.save()
    path = str(sch.path)
    for p in no_connect:
        SC.add_no_connect(path, p)
    if ports:
        _reattach_ports(path, ports, nets)
    symbols = 0
    # wires keep off other nets' wires (a net with no other way round is a pair of labels; the
    # router's two exceptions are a short hop and a cap that would else float), and the
    # room in front of the pins that will carry a label is held while the power symbols go down
    with reserve(path, R.label_room(path, nets, sp.label_length or None) if nets else ()):
        for rail in sorted(power):
            r = _wire_power(path, rail, sorted(power[rail]), 15.24, ground_symbol, crossings=False)
            symbols += sum(1 for s in r["symbols"] if s)
    # what the drawing check's floating_cap asks for: the live side of every capacitor to ground ends
    # up wired (not just named) to a pin of a part it is there for
    grounded = {q for rail, ps in (*power.items(), *nets.items()) if any(g in rail.upper() for g in _CHECK_GROUND) for q in ps}
    live = [q for p in parts if len(p.numbers) == 2 and ref_prefix(p.ref) == "C"
            for q, other in zip(p.pins(), reversed(p.pins())) if other in grounded and q not in grounded]
    whole: dict = {}  # the check counts a part's pins over all its units
    for p in parts:
        whole.setdefault(p.ref, {"pins": []})["pins"] += p.pins()
    serve = [q for p in parts if _serves(whole, p.ref) for q in p.pins()]
    routed = R.route_schematic(path, nets, max_detour=3.0, max_length=sp.label_length or None,
                                crossings=False, must_wire=live, served_by=serve) if nets else {"wired": 0, "labelled": 0, "connections": 0}
    moved = _tidy_fields(path, sp)
    out = {"placed": len(parts), "blocks": len(plan), "paper": paper,
            "anchors": sorted({p.ref for p in parts if p.anchor}),
            "connections": routed.get("connections", 0), "wired": routed["wired"], "labelled": routed["labelled"],
            "why_labelled": routed.get("why_labelled", {}),
            **({"label_compromises": routed["label_compromises"]} if routed.get("label_compromises") else {}),
            "power_symbols": symbols, "port_labels": len(ports), "fields_moved": moved}
    return out, sch, {_rail_value(r if ":" in r else f"power:{r}", sch.path.parent): ps for r, ps in power.items()}, ports, sp
