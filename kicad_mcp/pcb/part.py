"""A footprint as the placer sees it (Part), and the small things that are read off names and values: which net is ground, how many
farads '4u7' is. What every stage of auto_place starts from; it knows none of them.

Taken from claynicholson/copper-kicad-mcp's place.py, MIT License, Copyright (c) 2026 Clay Nicholson, with what boardman added since.
See THIRD_PARTY_NOTICES.md."""
from __future__ import annotations

import math
import re


class _holes:  # from copper's pcb/holes.py
    _HOLE_RE = re.compile(r"(^|:)\s*mounting_?hole", re.I)

    @staticmethod
    def is_hole(footprint_id, ref: str = "") -> bool:
        return bool(_holes._HOLE_RE.search(footprint_id or ""))


def spare_pads(pads, pins) -> list[str]:
    """The numbered pads of a footprint that the symbol has no pin for: joined to nothing, whatever the part has there. Shields and lugs have letters (MP, SH)."""
    return sorted({p for p in map(str, pads) if p.isdigit()} - set(map(str, pins)), key=int) if pins else []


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


def _micro(v: str | None) -> str:
    """The value with its micro sign as u: there are two of them, the Greek letter and the sign on a keyboard."""
    return (v or "").replace("\u03bc", "u").replace("\u00b5", "u")


def cap_farads(v: str) -> float | None:
    if code := re.fullmatch(r"\s*(\d\d)([1-6])\s*[JKMZ]?\s*", v or ""):       # 104 is 100 nF, as it is printed on the part
        return int(code[1]) * 10 ** int(code[2]) * 1e-12
    m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*([pnum]?)(\d*)\s*F?", _micro(v), re.I)
    if not m:
        return None
    num = float(m.group(1) + ("." + m.group(3) if m.group(3) else ""))
    mult = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3, "": 1e-6}[m.group(2).lower() if m.group(2) else ""]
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
        self.solids = d.get("lsolids") or [lb]        # its pads and its body, without the courtyard's margin
        self.solid = [f(b[i] for b in self.solids) for i, f in enumerate((min, min, max, max))]
        self.pads = [p for p in d.get("pad_list", []) if "lx" in p]
        self.x, self.y, self.rot = d["x"], d["y"], d.get("rot", 0)
        self.side = self.stood = d.get("side", "top")       # stood: before anything was placed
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
        self._all = None                      # the same for each of its boxes
        self._solid = None                    # (where it stood, its solid box there)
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

    def solid_rect(self, x=None, y=None, rot=None, side=None):
        """The box round its pads and body on the board: what the gap to the next part is taken from."""
        at = (self.x, self.y, self.rot, self.side) if x is None else (x, y, rot, side or self.side)
        if self._solid and self._solid[0] == at:
            return self._solid[1]
        x, y, *key = at
        key = (*key, "solid")
        o = self._boxes.get(key)
        if o is None:
            x0, y0, x1, y1 = self.solid
            pts = [self.ltf(cx, cy, *key[:2]) for cx, cy in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
            o = self._boxes[key] = min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)
        self._solid = at, (x + o[0], y + o[1], x + o[2], y + o[3])
        return self._solid[1]

    def solid_rects(self, x=None, y=None, rot=None, side=None) -> list:
        """Each of its pads, and its body, as a box on the board."""
        x, y, rot, side = at = (self.x, self.y, self.rot, self.side) if x is None else (x, y, rot, side or self.side)
        if self._all and self._all[0] == at:
            return self._all[1]
        o = self._boxes.get((rot, side, "solids"))
        if o is None:
            o = self._boxes[rot, side, "solids"] = []
            for x0, y0, x1, y1 in self.solids:
                pts = [self.ltf(cx, cy, rot, side) for cx, cy in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
                o.append((min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)))
        self._all = at, [(x + a, y + b, x + c, y + d) for a, b, c, d in o]
        return self._all[1]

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
    m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*([pnum])(\d*)\s*H?\s*$", _micro(v), re.I)
    if not m:
        return None
    num = float(m.group(1) + ("." + m.group(3) if m.group(3) else ""))
    return num * {"p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3}[m.group(2).lower()]


SIGNAL_PINS = {"input", "output", "bidirectional", "tri_state", "open_collector", "open_emitter"}   # KiCad's pin types that feed nothing


def decap_limit(p, rules) -> float:
    """How far (mm) a decoupling cap's pad may be from the pin it serves."""
    big = (cap_farads(p.value) or 0) >= rules["reservoir_uf"] * 1e-6
    return rules["reservoir_max_mm"] if big else rules["decap_max_mm"]


def drawn_on(p: Part):
    """The schematic sheet a part is drawn on, None when that isn't known."""
    return (p.d.get("sch") or [None])[0]
