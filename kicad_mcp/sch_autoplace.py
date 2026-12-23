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

from . import schematic as SC
from . import sexpr as S
from . import sch_router as R
from .app import mcp
from .sch_drawing_check import _DRIVES, _GROUND as _CHECK_GROUND, _serves, ANCHOR_PREFIXES, refuse_label_on_label, _label_boxes, _wires_and_labels, ref_prefix
from .sch_text import frame_and_title, text_width

G = SC.GRID


class Spacing:
    """Every distance the layout keeps, in mm (defaults give a clean, even look).
    clearance: gap between part outlines; text_clearance: margin round reference/value text;
    pin_lane: free run in front of each IC/connector pin; sat_lane: the same for small parts;
    block_gap: gap between blocks; margin: page border; label_length: a wire longer than this
    becomes a pair of net labels (0: never)."""
    FIELDS = (("clearance", 5.08, 0, 50.8), ("text_clearance", 1.27, 0, 25.4), ("pin_lane", 5.08, 0, 50.8),
              ("sat_lane", 2.54, 0, 50.8), ("block_gap", 12.7, 0, 101.6), ("margin", 25.4, 0, 101.6),
              ("label_length", 63.5, 0, 2000))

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
        # Placing uses the flat per-character estimate the spacing numbers were tuned with: KiCad's own
        # widths are a little larger, and a row of decoupling capacitors laid out with them reaches past
        # the style's decap_max. The fields are set right against their true boxes after routing
        # (_tidy_fields), and the drawing check measures the true boxes.
        est = lambda t: len(t) * SC._CH   # noqa: E731
        spots = SC._field_spots(self.lib, self.unit, 0, 0, rot, mirror, self.ref, self.value, width=est)
        texts = []
        for name, (sx, sy) in spots.items():
            txt = self.ref if name == "Reference" else self.value
            w = est(txt)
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
        self.ntext = len(texts)
        self.body = _shift(outline, x, y)
        self.lane_gap = min(sp.clear, 1.27)  # a pin run only needs room for a wire
        self.lanes = {}
        lane = sp.pin_lane if lanes else sp.sat_lane
        # a pin of a chip or connector that carries a port flag keeps the flag's length free (not a small
        # part's pin: a capacitor with a long free run in front of it cannot stand at the pin it serves)
        room = getattr(part, "port_room", {}) if lanes else {}
        for n, (px, py, (ox, oy)) in self.pins.items():
            run = max(lane, room.get(n, 0.0))
            ex, ey = px + ox * run, py + oy * run
            self.lanes[n] = (min(px, ex) - 0.6, min(py, ey) - 0.6, max(px, ex) + 0.6, max(py, ey) + 0.6)

    def boxes(self, skip_lane=None, texts=True):
        core = self.core if texts else self.core[:1] + self.core[1 + self.ntext:]
        return core + [b for n, b in self.lanes.items() if n != skip_lane]

    def clashes(self, other, my_skip=None, their_skip=None, their_texts=True):
        """Body/text against body/text with the full gap; bodies against pin runs with a small one."""
        mine = self.core
        theirs = other.core if their_texts else other.core[:1] + other.core[1 + other.ntext:]
        if any(_ov(a, b) for a in mine for b in theirs):
            return True
        my_body = [_grow(self.body, self.lane_gap)] + self.core[1:]
        their_body = [_grow(other.body, other.lane_gap)] + theirs[1:]
        if any(_ov(a, b) for a in my_body for n, b in other.lanes.items() if n != their_skip):
            return True
        return any(_ov(a, b) for n, a in self.lanes.items() if n != my_skip for b in their_body)

    def retext(self, others, sp):
        """Move Reference / Value to the first spot round the body clear of `others` (boxes), of the
        body and of its own pin runs. Keeps the library spots when nothing is clear."""
        if not self.ntext or not self.spots:
            return
        l, t, r, b = self.body
        cx, g, h = (l + r) / 2, sp.text_clearance + 0.75, 1.905  # stacked fields: 3 half-steps, a clear gap after snapping
        names = [n for n in ("Reference", "Value") if n in self.spots]
        txt = {"Reference": self.part.ref, "Value": self.part.value}
        w = {n: len(txt[n]) * SC._CH for n in names}     # the placing estimate (see geom)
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
        it.lanes = {n: _shift(b, dx, dy) for n, b in self.lanes.items()}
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
    refs = {part.ref for part in parts}
    for ref in anchors:
        if ref not in refs:
            raise KeyError(f"anchors: no part {ref!r} on this sheet")
    return sch, nets, power, no_connect, anchors, parts


# ----------------------------------------------------------------------------- placement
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


def _attach(parts, nets, power, chain_first=True):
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
    for s in sats:
        best = None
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
                        c = (-len(shared[k]), _is_conn(by_key[k]), parts.index(by_key[k]), an)
                        if best is None or c < best[0]:
                            others = [pin_net.get(f"{s.ref}.{m}") for m in s.numbers if m != n]
                            shunt = len(s.numbers) == 2 and others and others[0] and others[0][1]                                 and _GROUND.search(others[0][0])
                            best = (c, ("decap" if shunt else "series", k, an, n))
        if best:
            att[s.key] = best[1]
            served[(best[1][1], best[1][2])] = served.get((best[1][1], best[1][2]), 0) + 1

    def chains():   # a satellite tied to other satellites by a signal net follows them
        changed = True
        while changed:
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

    # The part a small part belongs to is the one it shares a signal net with, before any supply pin:
    # an LED's resistor goes in the LED's chain, not to the nearest chip's supply pin with a label
    # across the sheet (the drawing check's stands_alone).
    if chain_first:
        chains()
    for s in sats:
        if s.key in att:
            continue
        best = None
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
    chains()
    return att, pin_net


def _rotations(part):
    out = []
    for rot in (0, 90, 180, 270):
        out.append((rot, None))
    return out


def _sat_candidates(part, mode, near, P, o, pin_net, sp=None, min_a=5.08, _riser=False, wide=1):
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
                    cost = 1.25 * a + abs(b) + pen  # upward supply pin: the rail is up a, across b; lower wins ties
                else:
                    cost = a + 1.5 * abs(b) + pen
                ox_, oy_ = _snap(tx - nx), _snap(ty - ny)
                cands.append((cost, ox_, oy_, rot, mir, reserve + [_shift(r_, -ox_, -oy_) for r_ in run]))
    if mode == "decap" and o[1] == 0 and not _riser:
        # below the rail may be full of the next pins' parts: the rail can also step out and rise,
        # the cap standing beside the riser as on an upward supply pin (one more bend)
        for c in _sat_candidates(part, mode, near, (P[0] + o[0] * 2.54, P[1]), (0, -1), pin_net, sp, min_a,
                                 _riser=True, wide=wide):
            cands.append((c[0] + 6,) + c[1:])
    cands.sort(key=lambda c: (c[0], c[3], c[1], c[2]))
    return cands


def _place_block(anchor, sats_of, att, by_key, pin_net, sp=None):
    """Anchor at its own origin, satellites around it. Returns items keyed by part key.
    Crowded sides depend on who goes first, so a few sibling orders are tried and the one that keeps
    the satellites closest to their pins wins (an unplaced one counts as very far)."""
    def keys(sk):
        a = att[sk]
        return a[0] == "decap", a[2]
    # A part hanging below its sideways pin (a pull-down, a cap to ground) stands across the rows
    # under that pin. Among such parts on one side of the anchor the lowest pin's goes down first and
    # takes the near spot, so the wire of the pin above runs over it instead of through it: they keep
    # the places they had in each order, only swapped among themselves, lowest pin first. Each order
    # is tried with every hanging part swapped so, and with the capacitors left where they were (a cap
    # sent to the back of the queue can end far from its pin, which matters more than a crossing): the
    # one that keeps as many parts within reach wins, then the one with fewer parts standing in
    # another pin's way.
    apins, _, _, _ = anchor.geom(anchor.rot, anchor.mirror)

    def hangs(sk, caps):
        a = att[sk]
        pin = apins.get(a[2]) if a[1] == anchor.key else None
        return bool(pin) and a[0] == "decap" and pin[2][1] == 0 and (caps or ref_prefix(by_key[sk].ref) != "C")

    def lowest_first(order, caps):
        slots = [i for i, sk in enumerate(order) if hangs(sk, caps)]
        by_side: dict = {}
        for i in slots:
            by_side.setdefault(apins[att[order[i]][2]][2], []).append(i)
        out = list(order)
        for side in by_side.values():
            ranked = sorted((order[i] for i in side), key=lambda sk: -apins[att[sk][2]][1])
            for i, sk in zip(side, ranked):
                out[i] = sk
        return out

    def placed(so):
        """(far, parts in another pin's way, summed distance), the items and attachments of one order."""
        a2 = dict(att)
        items = _place_block_once(anchor, so, a2, by_key, pin_net, sp)
        score, far, blocked = 0.0, 0, 0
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
            ppx, ppy, po = items[a[1]].pins[a[2]]
            sx, sy, _ = items[sk].pins[a[3]]
            dist = math.hypot(sx - ppx, sy - ppy)
            far += dist > 12.7 + 0.01  # past a hand's reach of its pin it reads as unrelated
            score += dist
            reach = (sx - ppx) * po[0] + (sy - ppy) * po[1]   # the straight run out of the pin to its part
            if reach > 0:
                ex, ey = ppx + po[0] * reach, ppy + po[1] * reach
                run = (min(ppx, ex) - 0.1, min(ppy, ey) - 0.1, max(ppx, ex) + 0.1, max(ppy, ey) + 0.1)
                blocked += sum(1 for ok, other in items.items() if ok not in (sk, a[1]) and _ov(run, other.body))
        return (far, blocked, score), items, a2
    orders = [lambda sk: (keys(sk), 0),                      # in-line parts first, then caps
              lambda sk: ((not keys(sk)[0], keys(sk)[1]), 0),  # caps first
              lambda sk: (keys(sk)[1], keys(sk)[0])]           # by parent pin
    best = None
    seen = set()
    for key in orders:
        base = {k: sorted(v, key=key) if k == anchor.key or k in att else list(v) for k, v in sats_of.items()}
        tried = None
        for caps in (False, True):
            so = dict(base)
            if anchor.key in so:
                so[anchor.key] = lowest_first(base[anchor.key], caps)
            sig = tuple((k, tuple(v)) for k, v in sorted(so.items(), key=lambda kv: str(kv[0])))
            if sig in seen:
                continue
            seen.add(sig)
            got = placed(so)
            if tried is None or got[0] < tried[0]:
                tried = got
        if tried is None:
            continue
        (far, _, score), items, a2 = tried
        if best is None or (far, score) < best[0]:
            best = ((far, score), items, a2)
    return best[1]


def _place_block_once(anchor, sats_of, att, by_key, pin_net, sp=None):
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
                                                                 wide=wide):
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


def _layout(parts, nets, power, anchors, sp=None, chain_first=True):
    sp = sp or DEFAULT
    for p in parts:  # a part pinned in place heads its own block, so nothing else can move it
        if p.ref in anchors:
            p.anchor = True
        elif p.anchor:  # chips stand upright as drawn in the library (connectors are faced below)
            p.rot, p.mirror = 0, None
    att, pin_net = _attach(parts, nets, power, chain_first)
    by_key = {p.key: p for p in parts}
    sats_of: dict = {}
    for sk, a in att.items():
        sats_of.setdefault(a[1], []).append(sk)
        # only a part with nothing hung on it (a connector with a row of flags) keeps its flags' length
        # free: round a chip the small parts belong right at their pins, and a long free run in front of
        # a neighbouring pin pushes a capacitor too far from its own (the flags find their place after)
        if getattr(by_key.get(a[1]), "port_room", None):
            by_key[a[1]].port_room = {}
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
        links = [pins for pins in nets.values() if len(pins) > 1]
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
            for x, y in want:
                # the grid snap may pull the block into the margin or the gap: try the next grid steps
                sx, sy = _snap(x - bb[0]), _snap(y - bb[1])
                for dx, dy in sorted(((sx + a * G, sy + b * G) for a in (0, 1, -1) for b in (0, 1, -1)),
                                     key=lambda v: abs(v[0] - sx) + abs(v[1] - sy)):
                    dx, dy = round(dx, 4), round(dy, 4)
                    cand = _shift(bb, dx, dy)
                    if cand[0] < sp.margin - 0.01 or cand[1] < sp.margin - 0.01 or cand[2] > pw - sp.margin                         or cand[3] > ph - sp.margin:
                        continue
                    if any(_ov(_grow(cand, g / 2 - 0.01), _grow(f, g / 2 - 0.01)) for f in boxes.values()):
                        continue
                    out.append((dx, dy, cand))
                    break
            return out

        def wire_len(res, only=None):
            """Per net, a spanning tree over its blocks: each block's nearest hop to the others already
            counted (Manhattan, pin to pin). only=i: just the nets that touch block i."""
            tot = 0.0
            for pins in links:
                at = {}
                for j in res:
                    for p in pins:
                        if p in pins_of[j]:
                            px, py = pins_of[j][p]
                            at.setdefault(j, []).append((px + res[j][0], py + res[j][1]))
                if len(at) < 2 or (only is not None and only not in at):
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
            if fits:
                # the title block's corner stays free: a block that came to lie in it moves to the free
                # place on this page where its nets come out shortest; the others stay where they are
                tb = _grow(frame_and_title(pw, ph)["title_block"], G)
                for i in [k for k in order if k not in placed and _ov(boxes[k], tb)]:
                    keep = (res.pop(i), boxes.pop(i))
                    bb = _bbox(blocks[i])
                    bw, bh = bb[2] - bb[0], bb[3] - bb[1]
                    best = None
                    spots = [(x, y) for x, y, _ in ((dx + bb[0], dy + bb[1], 0) for dx, dy, _ in spots_for(i, boxes, pw, ph))]
                    spots += [(sp.margin + a * 2 * G, sp.margin + b * 2 * G)
                              for b in range(int((ph - 2 * sp.margin - bh) / (2 * G)) + 1)
                              for a in range(int((pw - 2 * sp.margin - bw) / (2 * G)) + 1)]
                    for room in (g, g / 2):       # the full gap between blocks first; half of it before a bigger paper
                        for x, y in spots:
                            dx, dy = round(_snap(x - bb[0]), 4), round(_snap(y - bb[1]), 4)
                            cand = _shift(bb, dx, dy)
                            if cand[0] < sp.margin - 0.01 or cand[1] < sp.margin - 0.01 or cand[2] > pw - sp.margin                                     or cand[3] > ph - sp.margin or _ov(cand, tb):
                                continue
                            if any(_ov(_grow(cand, room / 2 - 0.01), _grow(f, room / 2 - 0.01)) for f in boxes.values()):
                                continue
                            res[i], boxes[i] = (dx, dy), cand
                            sc = wire_len(res, i) + 0.25 * spread(boxes)
                            if best is None or sc < best[0]:
                                best = (sc, (dx, dy), cand)
                            res.pop(i), boxes.pop(i)
                        if best is not None:
                            break
                    if best is None:
                        res[i], boxes[i] = keep
                        fits = False          # no room beside the title block on this paper: the next size
                        break
                    res[i], boxes[i] = best[1], best[2]
            if fits or name == "A0":
                if not fits:  # even A0 is full: stack the rest below everything
                    y = max((b[3] for b in boxes.values()), default=sp.margin) + sp.block_gap
                    for i in order:
                        if i not in res:
                            bb = _bbox(blocks[i])
                            res[i] = (_snap(sp.margin - bb[0]), _snap(y - bb[1]))
                            y += bb[3] - bb[1] + sp.block_gap
                if fits and not placed and boxes:
                    # use the sheet: the drawing stands in the middle of the page's free area, not in its top
                    # left corner beside an empty half (every block moves by the same grid step)
                    tb = _grow(frame_and_title(pw, ph)["title_block"], G)
                    u = (min(b[0] for b in boxes.values()), min(b[1] for b in boxes.values()),
                         max(b[2] for b in boxes.values()), max(b[3] for b in boxes.values()))
                    cx = _snap((pw - (u[2] - u[0])) / 2 - u[0])
                    cy = _snap((ph - (u[3] - u[1])) / 2 - u[1])
                    low = _snap(tb[1] - G - u[3])            # as far down as the title block allows
                    for dx, dy in ((cx, cy), (cx, min(cy, low)), (0.0, cy), (0.0, 0.0)):
                        moved = {i: _shift(b, dx, dy) for i, b in boxes.items()}
                        if all(m[0] >= sp.margin - 0.01 and m[1] >= sp.margin - 0.01 and m[2] <= pw - sp.margin + 0.01
                               and m[3] <= ph - sp.margin + 0.01 and not _ov(m, tb) for m in moved.values()):
                            res = {i: (round(res[i][0] + dx, 4), round(res[i][1] + dy, 4)) for i in res}
                            boxes = moved
                            break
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
    # mirrored left to right, and keep that if the sheet's wiring comes out shorter
    for i in list(order):
        a = next((k for k in blocks[i] if by_key[k].anchor), None)
        if a is None or a[0] in anchors or _is_conn(by_key[a]) or len(order) < 2:
            continue
        p = by_key[a]
        old_blk, old_m, old_score = blocks[i], p.mirror, pack.score
        p.mirror = None if p.mirror == "y" else "y"
        new_blk = _place_block(p, sats_of, dict(att), by_key, pin_net, sp)
        if set(new_blk) == set(old_blk):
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
                m.lanes = {n: box(b) for n, b in it.lanes.items()}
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
            touching = [(ray(info), abs(info["cell"][0] - cell[0]) + abs(info["cell"][1] - cell[1]), p)
                        for p, info in sorted(m.pins.items()) if m.comp(info["node"]) == comp]
            pin = min(touching)[2] if touching else None
            shape = S.first(lb, "shape")
            if pin:
                out.append((kind, str(lb[1]), str(shape[1]) if shape else "bidirectional", pin))
    return out


def _reattach_port(path, kind, name, shape, pin, peers=()):
    """Put a port label back on its pin after the layout moved the part: straight out when the text clears
    everything, else a dog-leg aside that keeps off the cells straight out of every other pin, else a
    longer straight stub on a run clear of parts, connections, those cells and the label's own text, else
    a dog-leg that may cross another pin's first cells, else any straight stub onto free cells (never on
    top of a part in line with the pin, never onto a cell another net connects at)."""
    from .sch_drawing_check import label_claimer
    from .sch_power import label_spot
    spot = label_spot(path, pin, kind, name, 1, peers=peers)
    sch = SC.Sch(path)
    pi = SC._pin_xy(sch, pin)
    ox, oy = pi["outward"]
    ang = SC._DIR_ANGLE.get((ox, oy), 0)
    run = None
    head = {"local": "label", "global": "global_label"}.get(kind, "hierarchical_label")
    claim = label_claimer(sch)
    if spot and not claim(head, name, (R._mm(spot[0][-1][0]), R._mm(spot[0][-1][1])), spot[1]):
        spot = None            # the cells were free, but the flag as KiCad draws it lies on something
    if not spot:
        # a straight stub out of this pin to the first end where the flag as KiCad draws it clears every
        # body, text, pin and the page's frame: the drawing check's own measure
        m = R._Model(sch, by_name=False)
        fronts = {}
        for n_, q in m.pins.items():
            for i in (1, 2):
                fronts.setdefault((q["cell"][0] + q["out"][0] * i, q["cell"][1] + q["out"][1] * i), set()).add(n_)
        for k in range(1, 13):
            for q_ in [pin]:      # its own pin only: a port label stays on the pin it was put on
                if q_ not in m.pins:
                    continue
                c0, (qx, qy) = m.pins[q_]["cell"], m.pins[q_]["out"]
                cells = [(c0[0] + qx * i, c0[1] + qy * i) for i in range(1, k + 1)]
                if any(c in m.occ or c in m.geo or fronts.get(c, {q_}) - {q_} for c in cells):
                    continue
                end = (R._mm(cells[-1][0]), R._mm(cells[-1][1]))
                if claim(head, name, end, SC._DIR_ANGLE.get((qx, qy), 0)):
                    pin, pi = q_, SC._pin_xy(sch, q_)
                    ox, oy = qx, qy
                    ang = SC._DIR_ANGLE.get((qx, qy), 0)
                    run = cells
                    break
            if run:
                break
        if run is None and pin in m.pins:
            # no stub fits: a point on the net's own wire (a label joins a wire anywhere along it)
            comp = m.comp(m.pins[pin]["node"])
            own = sorted(c for c, items in m.occ.items()
                         if items and all(it[0] in ("wint", "wend") and m.comp(it[1]) == comp for it in items))
            for c in own:
                for a_ in (0, 180, 90, 270):
                    if claim(head, name, (R._mm(c[0]), R._mm(c[1])), a_):
                        on_wire = ((R._mm(c[0]), R._mm(c[1])), a_)
                        break
                else:
                    continue
                break
            else:
                on_wire = None
            tap = None
            if not on_wire:   # then a short stub off that wire, out to the first clear end
                for k in range(1, 9):
                    for c in own + [m.pins[pin]["cell"]]:
                        for d in ((1, 0), (-1, 0), (0, -1), (0, 1)):
                            cells = [(c[0] + d[0] * i, c[1] + d[1] * i) for i in range(1, k + 1)]
                            if any(q in m.occ or q in m.geo or fronts.get(q, {pin}) - {pin} for q in cells):
                                continue
                            a_ = SC._DIR_ANGLE.get(d, 0)
                            if claim(head, name, (R._mm(cells[-1][0]), R._mm(cells[-1][1])), a_):
                                tap = (c, cells[-1], a_)
                                break
                        if tap:
                            break
                    if tap:
                        break
            if tap:
                c, end, a_ = tap
                u, v = (R._mm(c[0]), R._mm(c[1])), (R._mm(end[0]), R._mm(end[1]))
                refuse_label_on_label(sch.text, name, *v)
                sch.insert(SC._wire([u, v]))
                if c != m.pins[pin]["cell"]:
                    sch.insert(SC._junction_block(u))
                on_wire = (v, a_)
            if on_wire:
                refuse_label_on_label(sch.text, name, *on_wire[0])
                sch.insert(SC._label_block(kind, name, on_wire[0][0], on_wire[0][1], on_wire[1]).replace(
                    "(shape bidirectional)", f"(shape {shape})"))
                sch.save()
                return
    if not spot and run is None:
        m = R._Model(sch, by_name=False)
        c0 = m.pins[pin]["cell"] if pin in m.pins else (R._c(pi["x_mm"]), R._c(pi["y_mm"]))
        fronts = {(q["cell"][0] + q["out"][0] * i, q["cell"][1] + q["out"][1] * i)
                  for n, q in m.pins.items() if n != pin for i in (1, 2)}

        def clear(r):
            text = R._label_cells(R._label_box(head, name, R._mm(r[-1][0]), R._mm(r[-1][1]), ang))
            return not any(c in m.occ or c in m.geo or c in fronts for c in r) and \
                not any(c in m.occ or c in m.geo for c in text)
        runs = [[(c0[0] + ox * i, c0[1] + oy * i) for i in range(1, k + 1)] for k in range(2, 21)]
        run = next((r for r in runs if clear(r)), None)
        if run is None:
            spot = label_spot(path, pin, kind, name, 1, peers=peers, strict=False)
        if run is None and not spot:     # last: any straight run onto free cells (never joining another net)
            run = next((r for r in runs if not any(c in m.occ or c in m.geo for c in r)), None)
            if run is None:
                # nowhere at all: the flag goes on the pin's own end, pointing out. The connection is
                # right and the drawing check names what the flag lies on; raising here would leave a
                # finished sheet without its port
                refuse_label_on_label(sch.text, name, pi["x_mm"], pi["y_mm"])
                sch.insert(SC._label_block(kind, name, pi["x_mm"], pi["y_mm"], ang).replace(
                    "(shape bidirectional)", f"(shape {shape})"))
                sch.save()
                return "no_room"
    if spot:
        cells, ang, junction = spot
        pts = [(R._mm(c[0]), R._mm(c[1])) for c in cells]
        if not junction and cells[0] == (R._c(pi["x_mm"]), R._c(pi["y_mm"])):
            pts[0] = (pi["x_mm"], pi["y_mm"])     # (a spot found from another pin of the net starts at that pin)
        if junction:
            sch.insert(SC._junction_block(pts[0]))
    else:
        pts = [(pi["x_mm"], pi["y_mm"]), (R._mm(run[-1][0]), R._mm(run[-1][1]))]
    refuse_label_on_label(sch.text, name, pts[-1][0], pts[-1][1])   # never two names on one point
    for u, v in zip(pts, pts[1:]):
        sch.insert(SC._wire([u, v]))
    sch.insert(SC._label_block(kind, name, pts[-1][0], pts[-1][1], ang).replace("(shape bidirectional)",
                                                                              f"(shape {shape})"))
    sch.save()


_MOVES = ("symbol", "wire", "bus", "bus_entry", "junction", "no_connect", "label", "global_label",
          "hierarchical_label", "text", "text_box", "sheet", "polyline", "rectangle", "circle", "arc", "image",
          "netclass_flag", "directive_label", "rule_area", "bezier", "table")


def shift_sheet(schematic_path: str, dx_mm: float, dy_mm: float) -> dict:
    """Move everything drawn on one sheet by the same whole number of grid steps: for a saved drawing
    that is fine as it is but stands in the title block or off centre. Nothing moves relative to
    anything else, so the connections are the same. Refused when anything would leave the frame."""
    from .sch_text import page
    dx, dy = _snap(float(dx_mm)), _snap(float(dy_mm))
    sch = SC.Sch(schematic_path)
    text = sch.text
    # a quoted string is matched first and left as it is: a note that reads "(start 41 42)" is text
    pat = re.compile(r'"(?:\\.|[^"\\])*"|\((at|xy|start|end|mid|center)\s+(-?[\d.]+)\s+(-?[\d.]+)')
    frame = page(text)["frame"]
    out_of = []

    def move(m):
        if m.group(1) is None:
            return m.group(0)
        x, y = float(m.group(2)) + dx, float(m.group(3)) + dy
        if not (frame[0] <= x <= frame[2] and frame[1] <= y <= frame[3]):
            out_of.append((round(x, 2), round(y, 2)))
        return f"({m.group(1)} {S.fmt(x)} {S.fmt(y)}"
    n = 0
    for head in _MOVES:
        for s_, e_ in reversed(list(S.top_level_blocks(text, head))):
            text = text[:s_] + pat.sub(move, text[s_:e_]) + text[e_:]
            n += 1
    if out_of:
        raise ValueError(f"moving the sheet by ({dx}, {dy}) mm would put {len(out_of)} points outside the frame, "
                         f"e.g. {out_of[0]}; nothing was written")
    sch.text = text
    sch.save()
    return {"moved_items": n, "dx_mm": dx, "dy_mm": dy}


def _ports_on_something(path, ports) -> list[str]:
    """The port labels whose flag, on the finished sheet, lies on something (no clear spot was found):
    named in the layout's result, and reported by the drawing check."""
    from .sch_drawing_check import _sheet
    names = {name for _, name, _, _ in ports}
    out = set()
    for i in _sheet(Path(path)):
        if i["kind"] in ("text_overlap", "text_too_close"):
            out |= {n for n in names if f"_label {n} label" in i["what"]}
    return sorted(out)


def _replace_port_if_bad(path, kind, name, shape, pin, peers=(), at=None) -> bool:
    """Take the port label `name` off and attach it again when, on the sheet as it now is, its flag
    lies on a body, another text, a foreign wire or pin, or within the style's text_room of one. Its
    old stub stays (it is on the net; the new spot may be a point on it). Returns whether it moved."""
    from .sch_drawing_check import label_claimer
    head = {"local": "label", "global": "global_label"}.get(kind, "hierarchical_label")
    sch = SC.Sch(path)
    text = sch.text
    hits = [(s_, e_, S.parse(text[s_:e_])) for s_, e_ in S.top_level_blocks(text, head)]
    hits = [h for h in hits if str(h[2][1]) == name]
    if at is not None:    # the label at this point, whatever other labels carry its name
        hits = [h for h in hits if abs(float(S.first(h[2], "at")[1]) - at[0]) < 0.01
                and abs(float(S.first(h[2], "at")[2]) - at[1]) < 0.01][:1]
    if len(hits) != 1:
        return False      # the name is on several pins of this sheet: which flag is this pin's is not told by
        #                   the name, and moving the wrong one would take a pin off its net
    s_, e_, t = hits[0]
    at = S.first(t, "at")
    ls = text.rfind("\n", 0, s_) + 1
    sch.text = (text[:ls] + text[e_:].lstrip("\n")) if text[ls:s_].strip() == "" else text[:s_] + text[e_:]
    sch.save()
    ok = label_claimer(SC.Sch(path))(head, name, (float(at[1]), float(at[2])), round(float(at[3]) if len(at) > 3 else 0) % 360)
    if ok:
        sch = SC.Sch(path)
        sch.text = text
        sch.save()
        return False
    try:
        _reattach_port(path, kind, name, shape, pin, peers)
    except Exception:
        sch = SC.Sch(path)       # whatever went wrong, the port is not lost: back where it was
        sch.text = text
        sch.save()
        return False
    return True


def _replace_net_labels_if_bad(path) -> int:
    """The same for every local net label on the finished sheet (the router's label pairs for nets it
    could not wire, and the names put on wired nets): one the drawing check would fault is taken off
    and attached again to a pin it is wired to, or on its own wire, where the check passes it.
    Each label is told by its place, so a pair of one name is handled one at a time. Returns how
    many moved."""
    sch = SC.Sch(path)
    m = R._Model(sch, by_name=False)
    todo = []
    for lb in S.find(sch.tree, "label"):
        at = S.first(lb, "at")
        x, y = float(at[1]), float(at[2])
        cell = (R._c(x), R._c(y))
        if ("C", cell) not in m.uf.p:
            continue
        comp = m.comp(("C", cell))
        pins = sorted((abs(q["cell"][0] - cell[0]) + abs(q["cell"][1] - cell[1]), n)
                      for n, q in m.pins.items() if m.comp(q["node"]) == comp)
        if pins:
            todo.append((str(lb[1]), (x, y), pins[0][1], [n for _, n in pins]))
    moved = 0
    for name, at, pin, peers in todo:
        moved += bool(_replace_port_if_bad(path, "local", name, "", pin, peers, at=at))
    return moved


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
    The sheet is drawn in two fixed ways (a small part hung on the part it shares a signal with, or
    on its supply pin) and the one the drawing check finds least wrong with is kept; the result says which ("variant") and how many were tried."""
    args = dict(nets=nets, power=power, no_connect=no_connect, anchors=anchors, seed=seed, clearance=clearance,
                text_clearance=text_clearance, pin_lane=pin_lane, sat_lane=sat_lane, block_gap=block_gap,
                margin=margin, label_length=label_length, ground_symbol=ground_symbol)
    original = Path(schematic_path).read_text(encoding="utf-8") if isinstance(schematic_path, str) and         Path(schematic_path).exists() else None
    best = None
    tried = []
    for v in VARIANTS:
        if best is not None:
            _put_back(schematic_path, original)
        try:
            out = _auto_layout_once(schematic_path, **args, _variant=v)
            cost, counts = _drawing_cost(schematic_path)
        except Exception as e:
            if best is None:          # the first way failed (wrong input says so here): the sheet as it was
                if original is not None and Path(schematic_path).read_text(encoding="utf-8") != original:
                    _put_back(schematic_path, original)
                raise
            tried.append({"variant": v["name"], "failed": f"{type(e).__name__}: {e}"[:200]})
            continue                  # a later way failing costs nothing: the best so far is written below
        tried.append({"variant": v["name"], "cost": cost, "findings": counts})
        if best is None or cost < best[0]:
            best = (cost, Path(schematic_path).read_text(encoding="utf-8"), out, v["name"])
        if cost == 0:
            break
    if Path(schematic_path).read_text(encoding="utf-8") != best[1]:
        _put_back(schematic_path, best[1])
    return {**best[2], "variant": best[3], "tried": tried}


# The ways a sheet is drawn, in the order they are tried; the first with nothing for the drawing
# check to find is kept, else the cheaper. Each is a whole layout, so the list is short. (A third
# pair with a grid step more room was tried on the test boards and never came out ahead.)
VARIANTS = (
    {"name": "with_its_signal", "chain_first": True, "roomy": 0},
    {"name": "on_its_supply_pin", "chain_first": False, "roomy": 0},
)
_WEIGHT = {"no_overlap": 100, "connections_shown_true": 100, "decoupling_at_its_pin": 30, "parts_with_their_circuit": 20,
           "spacing": 5, "few_crossings": 3}


def _put_back(path: str, text: str) -> None:
    sch = SC.Sch(path)
    sch.text = text
    sch.save()


def _drawing_cost(path: str) -> tuple[int, dict]:
    """What the drawing check finds on this sheet, weighted by rule (overlaps and wrong connections
    heaviest), leaving out the rules the project switched off: (cost, {finding: count})."""
    from .drawing_rules import RULE_OF, switched_off
    from .sch_drawing_check import _sheet
    from .style import load as _style
    st = _style(path)
    off = set(switched_off(st))
    counts: dict = {}
    cost = 0
    for i in _sheet(Path(path), st["min_clearance"], st["flow"], st["flow_share"], 0, st["decap_max"], st["text_room"]):
        rule = RULE_OF[i["kind"]].name
        if rule in off:
            continue
        counts[i["kind"]] = counts.get(i["kind"], 0) + 1
        cost += _WEIGHT.get(rule, 2)
    return cost, counts


def _auto_layout_once(schematic_path: str, nets: dict, power: dict | None = None,
                          no_connect: list | None = None, anchors: dict | None = None, seed: int = 0,
                          clearance: float | None = None, text_clearance: float | None = None,
                          pin_lane: float | None = None, sat_lane: float | None = None,
                          block_gap: float | None = None, margin: float | None = None,
                          label_length: float | None = None, ground_symbol: str | None = None,
                      _variant: dict | None = None) -> dict:
    """One layout of the sheet, drawn the way `_variant` says (see auto_layout_schematic)."""
    _variant = _variant or VARIANTS[0]
    from .style import load as _style
    st = _style(schematic_path) if isinstance(schematic_path, str) and Path(schematic_path).exists() else _style()
    given = dict(clearance=clearance, text_clearance=text_clearance, pin_lane=pin_lane, sat_lane=sat_lane,
                 block_gap=block_gap, margin=margin, label_length=label_length)
    if label_length is None and not st["long_wires_become_labels"]:
        given["label_length"] = 0.0               # the rule is off: every connection is drawn as a wire
    cross = not st["few_crossings"]               # the rule is off: wires may cross
    sp = Spacing(**{k: (st[k] if v is None else v) for k, v in given.items()})
    if _variant.get("roomy"):      # a grid step more in front of small parts' pins and between outlines
        sp = Spacing(**{**{name: getattr(sp, name) for name, *_ in Spacing.FIELDS},
                        "sat_lane": sp.sat_lane + 2.54 * _variant["roomy"],
                        "clearance": sp.clearance + 2.54 * _variant["roomy"]})
    if ground_symbol is None:
        ground_symbol = st["ground_symbol"]
    sch, nets, power, no_connect, anchors, parts = _check(schematic_path, nets, power, no_connect, anchors, seed)
    from .sch_power import _wire_power, reserve
    ports = _port_labels(sch)
    for kind, name, shape, pin in ports:   # stub, flag and its text, straight out of the pin
        ref, _, num = pin.rpartition(".")
        for p in parts:
            if p.ref == ref and num in p.numbers:
                p.port_room = {**getattr(p, "port_room", {}), num: 2.54 + text_width(name) + 2.6 + 1.27}
    for p in parts:   # only a part that is mostly flags (an expansion header): one flag on a connector that also
        #               carries wires does not move its neighbours apart
        if 2 * len(getattr(p, "port_room", {})) < len(p.numbers):
            p.port_room = {}
    plan, paper = _layout(parts, nets, power, anchors, sp, _variant.get("chain_first", True))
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
        for kind, name, shape, pin in ports:
            _reattach_port(path, kind, name, shape, pin, next((ps for ps in nets.values() if pin in ps), []))
    symbols = 0
    # wires keep off other nets' wires (a net with no other way round is a pair of labels; the
    # router's two exceptions are a short hop and a cap that would else float), and the
    # room in front of the pins that will carry a label is held while the power symbols go down
    with reserve(path, R.label_room(path, nets, sp.label_length or None) if nets else ()):
        for rail in sorted(power):
            r = _wire_power(path, rail, sorted(power[rail]), 15.24, ground_symbol, crossings=cross)
            symbols += sum(1 for s in r["symbols"] if s)
    # what the drawing check's floating_cap asks for: the live side of every capacitor to ground ends
    # up wired (not just named) to a pin of a part it is there for
    grounded = {q for rail, ps in power.items() if any(g in rail.upper() for g in _CHECK_GROUND) for q in ps}
    live = [q for p in parts if len(p.numbers) == 2 and ref_prefix(p.ref) == "C"
            for q, other in zip(p.pins(), reversed(p.pins())) if other in grounded and q not in grounded]
    whole: dict = {}  # the check counts a part's pins over all its units
    for p in parts:
        whole.setdefault(p.ref, {"pins": []})["pins"] += p.pins()
    serve = [q for p in parts if _serves(whole, p.ref) for q in p.pins()]
    routed = R.route_schematic(path, nets, max_detour=3.0, max_length=sp.label_length or None,
                                crossings=cross, must_wire=live, served_by=serve) if nets else {"wired": 0, "labelled": 0, "connections": 0}
    moved = _tidy_fields(path, sp)
    # the port flags went on first, into room the later steps may have filled: on the finished sheet,
    # each flag the drawing check would fault is taken off and put where the check passes it
    for kind, name, shape, pin in ports:
        _replace_port_if_bad(path, kind, name, shape, pin, next((ps for ps in nets.values() if pin in ps), []))
    _replace_net_labels_if_bad(path)
    cramped = _ports_on_something(path, ports)
    return {"placed": len(parts), "blocks": len(plan), "paper": paper,
            "anchors": sorted({p.ref for p in parts if p.anchor}),
            "connections": routed.get("connections", 0), "wired": routed["wired"], "labelled": routed["labelled"],
            "why_labelled": routed.get("why_labelled", {}),
            **({"label_compromises": routed["label_compromises"]} if routed.get("label_compromises") else {}),
            "power_symbols": symbols, "port_labels": len(ports), "fields_moved": moved,
            **({"ports_without_room": cramped} if cramped else {})}
