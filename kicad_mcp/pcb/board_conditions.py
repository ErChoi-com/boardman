"""A board as arrange() takes it: its parts as bodies, and the conditions that follow from its circuit.

    of_board(board)         one Condition (conditions.py) for each figure below, written the way a user would write it
    problem(board, extra)   those and the user's, overlapped, as arrange.Problem

One function for each kind of condition, listed in SOURCES. The figures are the formulas' in bounds.py and the assembler's table in
part_gaps.py. What a part is there for goes by its nets, its pins' types and its value; its name says only what sort it is (C, R, L, U ...).
To add a condition, add a function here; the search changes for none of them."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace

import numpy as np

from . import bounds as B
from . import conditions as C
from . import part as P
from . import part_gaps as G
from . import via_room as V
from .arrange.data import Body, Problem, Rule, box_at, gap, moved, turned
from .arrange.layout import Layout
from .pairs import lines
from .place_rules import RULES

GUARD = re.compile(r"ESD|TVS|USBLC|PRTR\d|TPD\d|SRV05|SP05\d|IP42\d\d|RCLAMP|SM[FBA]J?\d|NUP\d", re.I)     # what clamps a plug's lines
EDGES = {"left": (0, 0, (-1, 0)), "right": (0, 2, (1, 0)), "top": (1, 1, (0, -1)), "bottom": (1, 3, (0, 1))}      # axis, corner of the box, way out


@dataclass
class Item:
    """A footprint, and what can be read off it."""
    d: dict

    def __post_init__(self):
        d = self.d
        self.ref, self.value, self.fpid = d["ref"], d.get("value") or "", d.get("footprint") or ""
        self.kind = re.match(r"[A-Za-z]*", self.ref)[0].upper()
        self.pads = [p for p in d.get("pad_list", ()) if "lx" in p]
        drawn = self.box = tuple(d.get("lbbox") or (-.5, -.5, .5, .5))
        self.far = []           # screw holes of a display or a module, well away from what its courtyard shows
        for p in self.pads:     # many a footprint's pads reach over the courtyard that was drawn for it
            b = _foot(p)
            if b[0] < drawn[2] and b[2] > drawn[0] and b[1] < drawn[3] and b[3] > drawn[1]:
                self.box = (min(self.box[0], b[0]), min(self.box[1], b[1]), max(self.box[2], b[2]), max(self.box[3], b[3]))
            else:
                self.far.append(p)
        solids = d.get("lsolids") or [self.box]
        self.solid = tuple(f(s[k] for s in solids) for k, f in enumerate((min, min, max, max)))
        self.nets = {p["net"] for p in self.pads if live(p.get("net"))}
        self.sheet = (d.get("sch") or [None])[0]
        self.hole = P.is_hole(self.fpid, self.ref)
        self.fixed = bool(d.get("locked")) or self.hole or "board_only" in (d.get("flags") or ())
        self.plug = self.kind in ("J", "P", "CN", "USB", "X", "BT") and len(self.pads) > 1
        self.crystal = P.is_crystal(self.ref, self.fpid)
        self.chip = self.kind in ("U", "IC", "Q", "M", "T") and len(self.pads) > 2
        self.guard = self.kind in ("U", "IC", "D") and len(self.pads) > 1 and bool(GUARD.search(f"{self.value} {self.fpid}"))
        self.role = "crystal" if self.crystal else "other"        # what the formulas ask for
        self.farad = P.cap_farads(self.value) if self.kind == "C" else None
        self.wide = max(self.solid[2] - self.solid[0], self.solid[3] - self.solid[1])
        self.slim = min(self.solid[2] - self.solid[0], self.solid[3] - self.solid[1])
        self.area = (self.box[2] - self.box[0]) * (self.box[3] - self.box[1])
        # as far as nothing may come nearer than the courtyards touching, the gap asked between pads and bodies is partly there already
        self.skin = max(0.0, min(self.solid[0] - self.box[0], self.solid[1] - self.box[1], self.box[2] - self.solid[2], self.box[3] - self.solid[3]))

        xy = sorted({_xy(p) for p in self.pads}) if self.chip else []
        self.pitch = min((math.dist(p, q) for k, p in enumerate(xy) for q in xy[k + 1:k + 60]), default=math.inf)

    def on(self, net) -> list[int]:
        return [k for k, p in enumerate(self.pads) if p.get("net") == net]


def ohms(value: str) -> float | None:
    m = re.match(r"\s*(\d+(?:\.\d+)?)\s*([RkKM]?)(\d*)", value or "")
    return float(m[1] + ("." + m[3] if m[3] else "")) * {"": 1, "R": 1, "k": 1e3, "K": 1e3, "M": 1e6}[m[2]] if m else None


def live(net) -> bool:
    return bool(net) and not net.startswith("unconnected-")


class Board:
    """What the wishes may look at."""

    def __init__(self, snapshot: dict, figures: dict | None = None):
        self.items = [Item(d) for d in snapshot["footprints"]]
        self.by = {i.ref: i for i in self.items}
        refs = [i.ref for i in self.items]
        self.alike = sorted({r for r in refs if refs.count(r) > 1})     # which of them is meant can't be told, so they stay
        for i in self.items:
            i.fixed = i.fixed or i.ref in self.alike
        self.fig = {**{k: v[0] for k, v in RULES.items()}, **(figures or {})}
        self.tech, self.facts = snapshot.get("tech") or B.TECH, snapshot.get("facts") or {}
        self.outline = (snapshot.get("outline") or {}).get("bbox")
        self.rim = max((max(i.box[2] - i.box[0], i.box[3] - i.box[1]) for i in self.items), default=1.0)
        self.nets: dict = {}
        for i in self.items:
            for k, p in enumerate(i.pads):
                if live(p.get("net")):
                    self.nets.setdefault(p["net"], []).append((i, k))
        self.served: dict = {}          # ref -> (item, pin) it is there for: close is right between those two
        self.watts = B.losses(self.facts)

    def name(self, i, k) -> str:
        """A pad as conditions name it: by its number, or by its place where that isn't the only one of its number."""
        num = str(i.pads[k].get("num") or "")
        return f"{i.ref}.{num}" if num and sum(str(p.get("num")) == num for p in i.pads) == 1 else f"{i.ref}#{k}"

    def pin(self, name: str) -> tuple:
        """(item, pad index) of "REF.PIN" or "REF#k"."""
        ref, mark, num = re.fullmatch(r"(.+?)([.#])(\w+)", name).groups() if re.fullmatch(r"(.+?)([.#])(\w+)", name) else (name, "", "")
        i = self.by.get(ref)
        ks = [] if i is None or not mark else [int(num)] if mark == "#" and int(num) < len(i.pads) else [k for k, p in enumerate(i.pads) if mark == "." and str(p.get("num")) == num]
        if not ks:
            raise ValueError(f"no pad {name!r} on this board" if i else f"no part {ref!r} on this board")
        return i, ks[0]

    def near(self, a, i, b, k, mm, why, level=False):
        self.served.setdefault(a.ref, (b, k))
        # never closer than the pads can come with a track between the two
        least = B._apart(a, a.pads[i], b, b.pads[k], self.closest(a, b), grid=B.PART_GRID)
        return C.Condition("distance", (self.name(a, i), self.name(b, k)), upper=round(max(mm, least), 2), why=why, by="formula", level=level)

    def gap(self, a, b) -> float:
        """What the assembler, the solder mask and the volts between them ask for."""
        mm = max(G.table_gap(self.fig["part_gaps"], G.kind(a.fpid), G.kind(b.fpid)) or 0.0, self.fig["min_gap_mm"], self.tech.get("dam", 0.0))         # dam: what keeps the solder mask whole between two pads
        if a.hole or b.hole:        # a bare hole is an edge of the board to the rules
            mm = max(mm, self.tech.get("edge", 0.0))
        volts = self.facts.get("volts") or {}
        u, v = ([0.0 if P.is_ground(n) else volts[n.lstrip("/")] for n in x.nets if P.is_ground(n) or n.lstrip("/") in volts] for x in (a, b))
        return max(mm, B.spacing_for_volts(max(max(u) - min(v), max(v) - min(u)))) if u and v else mm

    def beside(self, a, b) -> float:
        """What has to fit between a part and the one it serves: a track, or a via where the pins stand too close for one between them."""
        fine = any(i.chip and i.pitch < self.tech["via"] + self.tech["clearance"] for i in (a, b))
        return max(self.gap(a, b), B.copper_room(fine, self.tech))

    def closest(self, a, b) -> float:
        """How near two bodies come that belong together: what has to fit between them, and no nearer than their courtyards touch."""
        return max(self.beside(a, b), a.skin + b.skin)

    def drawn(self, a, b) -> float:
        """How far apart two parts are drawn; far more on different sheets."""
        s, t = a.d.get("sch"), b.d.get("sch")
        return 0.0 if not s or not t else math.dist(s[1:3], t[1:3]) if s[0] == t[0] else 1e6


# ----------------------------------------------------------------------------- the conditions
def named(bd):
    """What somebody said a part is there for (the footprint's field Near, "U2.5"): that pin, and no other."""
    for i in bd.items:
        ref, _, num = (i.d.get("near") or "").partition(".")
        u = bd.by.get(ref)
        k = next((k for k, p in enumerate(u.pads) if str(p.get("num")) == num), None) if u else None
        a = i.on(u.pads[k].get("net")) if k is not None else []
        if a:
            far = B.related(True, bd.fig, bd.tech)["at_most_mm"] if i.guard else _hold(bd, i, u, k)
            if i.kind == "C":
                far = bd.fig["reservoir_max_mm" if (i.farad or 0) >= bd.fig["reservoir_uf"] * 1e-6 else "decap_max_mm"]
            yield bd.near(i, a[0], u, k, far, f"it was named for {u.ref}'s pin {num}")


def switchers(bd):
    """A switching regulator: the loop its current jumps round in (input capacitor, switch, diode, ground) and its switch node, both short."""
    f = bd.fig
    for u in bd.items:
        for k, p in enumerate(u.pads) if u.chip else ():
            sw = p.get("net")
            coil = next(((c, i) for c, i in bd.nets.get(sw, ()) if c.kind == "L" and len(c.pads) == 2 and P.henries(c.value)), None)
            if not coil or P.is_ground(sw) or any(c.kind == "C" and any(map(P.is_ground, c.nets)) for c, _ in bd.nets[sw]):
                continue
            out = next((n for n in coil[0].nets if n != sw), None)
            feeds = [n for n in sorted(u.nets - {sw, out}) if not P.is_ground(n) and _to_ground(bd, n)]
            if not feeds:
                continue
            vin = max(feeds, key=lambda n: (P.is_power(n), any(u.pads[i].get("pt") == "power_in" for i in u.on(n))))
            free = [c for c in _to_ground(bd, vin) if c.ref not in bd.served] or _to_ground(bd, vin)
            cap = min(free, key=lambda c: (bd.drawn(c, u), c.farad or 0, c.ref))
            vi, ground = u.on(vin)[0], next((i for i, q in enumerate(u.pads) if P.is_ground(q.get("net"))), None)
            diode = next((d for d, _ in bd.nets[sw] if d.kind == "D" and len(d.pads) == 2 and any(map(P.is_ground, d.nets))), None)
            # the loop's length goes to its open links alike, less what lies inside the parts
            own = math.dist(_xy(u.pads[vi]), _xy(p)) + _span(cap) + (_span(diode) if diode else 0.0)
            size = f["loop_ratio"] * (cap.wide + (diode.wide if diode else 0.0) + math.dist(_xy(u.pads[vi]), _xy(p)))
            size = B.hot_loop(u.ref, size, max(min(p.get("w", 1), p.get("h", 1)), bd.tech["track"]), f, bd.tech, bd.facts)["at_most_mm"]
            links = [(cap, cap.on(vin)[0], u, vi)] + ([(diode, diode.on(sw)[0], u, k), (cap, _ground(cap), diode, _ground(diode))] if diode else
                                                       [(cap, _ground(cap), u, ground)] if ground is not None else [])
            for a, i, b, j in links:
                yield bd.near(a, i, b, j, max(0.0, size - own) / len(links), f"{u.ref}'s switching loop is short: its inductance makes spikes")
            yield bd.near(coil[0], coil[1], u, k, coil[0].wide, f"{u.ref}'s switch node is small: it radiates")
            for c, i in bd.nets[sw]:
                if c.kind == "C" and c.nets & u.nets - {sw}:
                    yield bd.near(c, i, u, k, f["decap_max_mm"], f"{u.ref}'s bootstrap capacitor")
            for c in _to_ground(bd, out) if out else ():
                if c.ref not in bd.served and bd.drawn(c, u) < 1e6:
                    yield bd.near(c, c.on(out)[0], coil[0], coil[0].on(out)[0], max(c.wide, f["reservoir_max_mm"]), f"{u.ref}'s output capacitor stands at its coil")
            break


def _to_ground(bd, net) -> list:
    return [c for c, _ in bd.nets.get(net, ()) if c.kind == "C" and len(c.pads) == 2 and any(map(P.is_ground, c.nets))]


def _ground(i) -> int:
    return next(k for k, p in enumerate(i.pads) if P.is_ground(p.get("net")))


def _xy(p):
    return p["lx"], p["ly"]


def _span(i) -> float:
    return math.dist(_xy(i.pads[0]), _xy(i.pads[-1]))


def crystals(bd):
    """A crystal at its chip's pins and its load capacitors at the crystal: their tracks add to the load."""
    f = bd.fig
    for x in bd.items:
        for i, p in enumerate(x.pads) if x.crystal else ():
            net = p.get("net")
            if not live(net) or P.is_ground(net) or P.is_power(net):
                continue
            for u, k in bd.nets[net]:
                if u.chip:
                    got = B.farthest(x, p, u, u.pads[k], f["crystal_max_mm"], f, bd.tech, bd.facts, bd.closest(x, u))
                    yield bd.near(x, i, u, k, got["at_most_mm"], "the crystal's tracks add to its load", level=True)
                    break
            for c in _to_ground(bd, net):
                c.role = "xtal_cap"
                got = B.farthest(c, c.pads[c.on(net)[0]], x, p, f["xtal_cap_max_mm"], f, bd.tech, bd.facts, bd.closest(c, x))
                yield bd.near(c, c.on(net)[0], x, i, got["at_most_mm"], "a load capacitor's track adds to the load", level=True)


def supplies(bd):
    """Every supply pin its capacitor: the pin draws its current from there while the rail is still too far. Capacitors and pins are
    paired off by how near they are drawn, one for each pin before any gets a second, a regulator's largest first. Then the plugs, where there
    is one for each: what is plugged in draws its first current there."""
    f = bd.fig
    for net in sorted(bd.nets):
        caps = [c for c in _to_ground(bd, net) if c.ref not in bd.served]
        pins = [(u, k) for u, k in bd.nets[net] if u.chip and not u.guard and not (u.pads[k].get("pt") in P.SIGNAL_PINS and (not P.is_power(net) or any(q.kind == "R" for q, _ in bd.nets[net])))]
        if P.is_ground(net) or not caps or not pins:
            continue
        pairs, given, rows = [], set(), {}
        for u, k in pins:
            makes = u.pads[k].get("pt") == "power_out"
            pairs += [(not makes, -(c.farad or 0) if makes else 0, bd.drawn(c, u), c.farad or 0, c.ref, u.ref, k) for c in caps]
        pairs.sort()
        plugs = {j.ref: k for j, k in reversed(bd.nets[net]) if j.plug}
        ports = sorted((bd.drawn(c, bd.by[j]), c.farad or 0, c.ref, j, k) for j, k in plugs.items() for c in caps)
        while len(given) < len(caps):
            round_ = set()
            now = [t[-3:] for t in pairs]
            if rows and plugs and len(caps) - len(given) >= len(plugs):
                now, plugs = [t[-3:] for t in ports], {}
            for c, u, k in now:
                if c not in given and (u, k) not in round_:
                    round_.add((u, k))
                    given.add(c)
                    rows.setdefault((u, k), []).append(c)
        for (u, k), cs in rows.items():
            u, small = bd.by[u], 0.0
            for n, c in enumerate(sorted((bd.by[c] for c in cs), key=lambda c: (c.farad or 0, c.ref))):
                big = (c.farad or 0) >= f["reservoir_uf"] * 1e-6
                got = B.farthest(c, c.pads[c.on(net)[0]], u, u.pads[k], f["reservoir_max_mm"] if big else f["decap_max_mm"], f, bd.tech, bd.facts, bd.closest(c, u), small if big else 0.0)
                small += c.farad or f["unknown_cap_uf"] * 1e-6
                # one behind the other, where a pin has several
                yield bd.near(c, c.on(net)[0], u, k, got["at_most_mm"] + n * (c.slim + B.copper_room(False, bd.tech)), f"{u.ref}'s supply pin draws its current from there first")


def guards(bd):
    """What protects a plug's lines stands at the plug: a discharge must not get past it."""
    for e in bd.items:
        plugs = [(P.is_power(n), j, k, i) for n in sorted(e.nets) if not P.is_ground(n) for j, k in bd.nets[n] if j.plug for i in e.on(n)[:1]] if e.guard else []
        if plugs:
            _, j, k, i = max(plugs, key=lambda t: (not t[0], len(t[1].nets & e.nets), -bd.drawn(e, t[1]), -t[2]))
            yield bd.near(e, i, j, k, B.related(True, bd.fig, bd.tech)["at_most_mm"], "protection stands at the plug")


def _drives(u, k) -> bool:
    """Whether the pin sends: by its kind, or as the one of an oscillator, a crystal with a supply."""
    return u.pads[k].get("pt") == "output" or u.crystal and any(P.is_power(n) for n in u.nets)


def related(bd):
    """What is left with two pins belongs to the signal pin it is joined to: a series or pull resistor, a filter, a light and its resistor."""
    f, to = bd.fig, {}
    left = [i for i in bd.items if len(i.pads) == 2 and i.kind in ("R", "C", "L", "FB", "D") and i.ref not in bd.served]
    for i in left:
        ends = [(i.sheet != u.sheet, len(bd.nets[n]), not _drives(u, k), u.ref, k, a) for n in sorted(i.nets) if not P.is_ground(n) and not P.is_power(n) for a in i.on(n)[:1] for u, k in bd.nets[n] if u.chip or u.crystal]
        if ends:
            away, *_, u, k, a = min(ends)         # one that lies in a line stands at its source: only there does it damp
            to[i.ref] = not away and (bd.by[u], k, a)
    for i in left:
        if i.ref not in to:             # joined to such a part alone
            for n in sorted(i.nets):
                mates = [(q, k) for q, k in bd.nets[n] if q is not i]
                if len(mates) == 1 and not P.is_ground(n) and to.get(mates[0][0].ref) and i.sheet == mates[0][0].sheet:
                    to[i.ref] = (*mates[0], i.on(n)[0])
                    break
    for ref, got in to.items():
        if got:
            u, k, a = got
            yield bd.near(bd.by[ref], a, u, k, _hold(bd, bd.by[ref], u, k), f"it belongs to {u.ref}")


def _hold(bd, i, u, k) -> float:
    """How far from its pin: nearer where the pin is one that a neighbouring track disturbs (a divider at a regulator, a filter)."""
    f, net = bd.fig, u.pads[k].get("net")
    if u.pads[k].get("pt") == "input":
        ohm = [r for q, _ in bd.nets[net] if q.kind == "R" and (r := ohms(q.value))]
        if i.kind == "C" and any(map(P.is_ground, i.nets)) and i.farad:
            return B.sensitive(None, i.farad, f["rail_volts"], f["pin_edge_ns"], f["sense_max_mm"], f, bd.tech)["at_most_mm"]
        if i.kind == "R" and len(ohm) > 1:
            buck = (bd.facts.get("bucks") or {}).get(u.ref)
            return B.sensitive(1 / sum(1 / r for r in ohm), None, buck["vin"] if buck else f["rail_volts"], f["switch_edge_ns"] if buck else f["pin_edge_ns"],
                               f["sense_max_mm"], f, bd.tech)["at_most_mm"]
    return B.related(False, f, bd.tech)["at_most_mm"]


def feeds(bd):
    """A chip no farther from its regulator than the volts lost on the way allow."""
    for net, source, chip, amps in bd.facts.get("feeds") or ():
        s, c = bd.by.get(source), bd.by.get(chip)
        ends = [[k for k, p in enumerate(q.pads) if (p.get("net") or "").lstrip("/") == net.lstrip("/")] for q in (s, c) if q]
        if len(ends) == 2 and all(ends):
            mm = B.fed_from(net, amps, bd.fig, bd.tech, bd.facts)["at_most_mm"]
            yield C.Condition("distance", (bd.name(c, ends[1][0]), bd.name(s, ends[0][0])), upper=mm, why=f"volts lost on the way from {source}", by="formula")


def warmth(bd):
    """What ages or drifts with heat, away from what is warm; a crystal away from coils."""
    f = bd.fig
    coil = {b["coil"]: b for b in (bd.facts.get("bucks") or {}).values()}
    for a in bd.items:
        for b in bd.items:
            mm = 0.0
            if a.ref in bd.watts and (G.WET.search(b.fpid) or b.crystal or G.DRIFTS.match(b.ref)) and a is not b:
                mm = B.cooler_than(f["heat_rise_k"] if G.WET.search(b.fpid) else f["heat_drift_k"], bd.watts[a.ref][0], f, bd.tech) - G.half(a) - G.half(b)
            if b.crystal and a.kind == "L" and P.henries(a.value):
                mm = max(mm, f["noise_clearance_mm"])
                if a.ref in coil:
                    loop = (b.solid[2] - b.solid[0]) * (b.solid[3] - b.solid[1])
                    mm = max(mm, B.coil_to_loop(math.pi / 4 * a.wide * a.slim * a.slim / 2, P.henries(a.value), coil[a.ref]["vin"], loop, f) - G.half(a) - G.half(b))
            if mm > 0:
                yield C.Condition("gap", (a.ref, b.ref), lower=round(mm, 2), by="formula", why=f"{b.ref} is away from {a.ref}'s heat or field")


def bending(bd):
    """A board bends most at its edges and screws, and a ceramic capacitor cracks: it stands where the strain has faded to what it is tested for."""
    clear = B.bend_clear(bd.fig, bd.tech)
    for c in bd.items:
        if G.CERAMIC.search(c.fpid) and not c.d.get("locked") and clear:
            yield C.Condition("to edge", (c.ref,), lower=round(max(clear - c.skin, 0), 2), by="formula", why="near an edge the board bends and cracks it")
            for h in bd.items:
                if G.SCREW.search(h.fpid):
                    yield C.Condition("gap", (c.ref, h.ref), lower=round(max(clear - c.skin, 0), 2), by="formula", why=f"the screw at {h.ref} bends the board there")


SOURCES = [named, switchers, crystals, supplies, guards, related, feeds, warmth, bending]        # in this order: what one has taken the next leaves alone
LIMIT = {named: "related", switchers: "inductance", crystals: "stray", supplies: "inductance", guards: "related", related: "related", feeds: "drop", warmth: "heat", bending: "bending"}   # placement_guide's names


# ----------------------------------------------------------------------------- the bodies
def _lines(i, outline, box) -> tuple:
    """The lines a plug's origin lies on when it stands at an edge with its mouth outwards, one for each edge (two if either end will do)."""
    edge, ant = i.d.get("edge_hint"), i.d.get("antenna")
    x0, y0, x1, y1 = i.box
    pads = [p for p in i.pads if not P.MOUNT_PAD.match(str(p.get("num") or ""))] or i.pads
    back = [(sum(p[c] for p in pads) / len(pads) - (lo + hi) / 2) / max(hi - lo, 1e-6) for c, lo, hi in (("lx", x0, x1), ("ly", y0, y1))]
    if ant:
        mouth = EDGES[ant["side"]][2]
    elif edge:
        off = edge[0] - (x0 + x1) / 2, edge[1] - (y0 + y1) / 2
        mouth = (math.copysign(1, off[0]), 0) if abs(off[0]) > abs(off[1]) else (0, math.copysign(1, off[1]))
    elif max(map(abs, back)) > .18 and "vertical" not in i.fpid.lower():        # the pads sit at its back
        mouth = (-math.copysign(1, back[0]), 0) if abs(back[0]) > abs(back[1]) else (0, -math.copysign(1, back[1]))
    else:
        mouth = None
    out = []
    for axis, corner, way in EDGES.values():
        for t in range(4):
            b = box_at(i.box, t)
            if mouth is None:           # no mouth: its long side along the edge
                fits = (b[2] - b[0] >= b[3] - b[1]) == (axis == 1)
            else:
                m = box_at((0, 0, *mouth), t)
                fits = (round(m[0] + m[2]), round(m[1] + m[3])) == way
            if fits:
                if edge:
                    h = box_at((*edge, *edge), t)
                    out.append((axis, round(outline[corner] - h[axis], 4), t))
                else:
                    out.append((axis, round(box[corner] - b[corner], 4), t))
    return tuple(out)


def _reached(lines, outline, region) -> tuple:
    """Those of the lines at edges that a plug's region reaches: it stands at one of them, along that region. None: it may stand anywhere in it."""
    if region is None:
        return lines
    far = lambda a, v: v > (outline[a] + outline[a + 2]) / 2       # noqa: E731
    return tuple((a, v, t) for a, v, t in lines if (region[a + 2] > outline[a + 2] - 1e-3 if far(a, v) else region[a] < outline[a] + 1e-3))


def _behind(i) -> tuple | None:
    """The box it takes on the other side: what goes through the board there."""
    if i.hole:
        return i.box
    r = [(p["lx"], p["ly"], max(p.get("w", 0), p.get("h", 0)) / 2) for p in i.pads if p.get("type") in ("tht", "npth") and p not in i.far] + \
        [(p["lx"], p["ly"], max(p.get("w", 0), p.get("h", 0)) / 2) for p in i.pads if p.get("far")]
    return (min(x - h for x, _, h in r), min(y - h for _, y, h in r), max(x + h for x, _, h in r), max(y + h for _, y, h in r)) if r else None


def _set_down(i, box) -> tuple:
    """A box of a part that stays, as it lies on the board."""
    x, y, rot, far = i.d["x"], i.d["y"], i.d.get("rot", 0), i.d.get("side") == "bottom"
    xy = [P.tf(a, -b if far else b, rot) for a in box[::2] for b in box[1::2]]
    return x + min(a for a, _ in xy), y + min(b for _, b in xy), x + max(a for a, _ in xy), y + max(b for _, b in xy)


def _foot(p, more: float = 0.0) -> tuple:
    w, h = p.get("w", 0) / 2 + more, p.get("h", 0) / 2 + more
    return p["lx"] - w, p["ly"] - h, p["lx"] + w, p["ly"] + h


def _flat(i) -> bool:
    """A logo or a mark: no pads and no courtyard, only a drawing. A part may stand over it, but not with a pad on it."""
    return i.fixed and not i.pads and not i.d.get("courtyard") and not i.hole


def frames(bd, out) -> list:
    """Parts that stay and are no solid body, though their pins reach round half the board: the headers of an Arduino shield drawn as one part. What tells
    them: no courtyard is drawn, and with their whole box taken, the parts that still need a place would fill more of what is left than parts ever do."""
    wide = lambda b: max(b[2] - b[0], 0) * max(b[3] - b[1], 0)      # noqa: E731
    loose = sum(wide(i.box) for i in bd.items if i.pads and not i.fixed)
    inner = lambda b: (max(b[0], out[0]), max(b[1], out[1]), min(b[2], out[2]), min(b[3], out[3]))     # noqa: E731
    return [i for i in bd.items if i.fixed and len(i.pads) > 1 and not i.d.get("courtyard") and bd.fig["room_fill_ratio"] * (wide(out) - wide(inner(_set_down(i, i.box)))) < loose]


def fair(sizes, area, share) -> float:
    """The gap all bodies could have alike: sum of (w + g)(h + g) = share x area."""
    a, b, c = len(sizes), sum(w + h for w, h in sizes), sum(w * h for w, h in sizes) - share * area
    return max(0.0, (math.sqrt(b * b - 4 * a * c) - b) / (2 * a)) if c < 0 and a else 0.0


def _beyond(bd, a, b, conditions) -> float:
    """How far these distances between the pins of two parts are missed where they stand best to each other."""
    a, b, best = bd.by[a], bd.by[b], math.inf
    reach = max(c.upper for c in conditions) + sum(math.hypot(i.box[2] - i.box[0], i.box[3] - i.box[1]) for i in (a, b))
    x, y = np.meshgrid(*[np.arange(-math.ceil(reach / B.PART_GRID), math.ceil(reach / B.PART_GRID) + 1) * B.PART_GRID] * 2)
    pins = [sorted((bd.pin(o) for o in c.of), key=lambda e: e[0] is not a) for c in conditions]
    for t in range(4):
        near = gap(moved(box_at(a.box, t), x, y), b.box)
        free = (near > 0) & (near >= bd.gap(a, b) - a.skin - b.skin - 1e-6)
        far = [np.hypot(*(np.stack([x, y]) + (turned(_xy(a.pads[i]), t) - _xy(b.pads[k]))[:, None, None])) - c.upper for c, ((_, i), (_, k)) in zip(conditions, pins)]
        best = min(best, np.maximum.reduce(far)[free].min())
    return max(float(best), 0.0)


def _farthest(bd, a, b, conditions) -> float:
    """The widest gap between two parts that these distances between their pins leave."""
    best = math.inf
    for c in conditions:
        inner = 0.0
        for o in c.of:
            i, k = bd.pin(o)
            x, y = _xy(i.pads[k])
            inner += min(x - i.box[0], i.box[2] - x, y - i.box[1], i.box[3] - y)
        best = min(best, max(c.upper - inner, 0.0))
    return best


def of_board(bd) -> list:
    out = [replace(c, limit=LIMIT.get(f, "")) for f in SOURCES for c in f(bd)]
    crowd: dict = {}
    for c in out:
        if c.quantity == "distance" and bd.pin(c.of[0])[0].ref in bd.served:
            crowd.setdefault(c.of[1], []).append(c)
    for u, cs in crowd.items():         # what shares a pin stands side by side there: none can be asked to be nearer than that lets it
        for c in cs if len(cs) > 1 else ():
            (a, i), (b, k) = bd.pin(c.of[0]), bd.pin(u)
            c.upper = max(c.upper, round(B._apart(a, a.pads[i], b, b.pads[k], bd.closest(a, b), len(cs) - 1, grid=B.PART_GRID), 2))
    pairs: dict = {}
    for c in out:
        if c.quantity == "distance" and c.upper is not None:
            pairs.setdefault(frozenset(bd.pin(o)[0].ref for o in c.of), []).append(c)
    for refs, cs in pairs.items():      # what holds two parts at two pins can't ask for more than the two together let it
        more = _beyond(bd, *sorted(refs), cs) if len(refs) == 2 and len(cs) > 1 else 0
        for c in cs:
            c.upper = round(c.upper + more, 2)
    for c in out:       # what is held near a part for its current can't be as far from its heat as the rest: as far as that lets it is a wish
        held = pairs.get(frozenset(c.of)) if c.quantity == "gap" and c.lower else None
        if held and (most := _farthest(bd, *c.of, held)) < c.lower:
            c.lower, c.hard = round(most, 2), False
    return out


def _light(i) -> bool:
    """A resistor, a bead or a ceramic capacitor."""
    return len(i.pads) == 2 and (i.kind in ("R", "FB") or i.kind == "C" and bool(G.CERAMIC.search(i.fpid)))


def rims(bd) -> list[Body]:
    """The board's four edges as bodies that stay: as far outside as the longest part reaches, so that none of them is in a plug's way."""
    x0, y0, x1, y1, d = *bd.outline, bd.rim
    return [Body(f"\0edge{k}", b, at=(0, 0, 0, 0)) for k, b in enumerate(((x0 - 2 * d, y0, x0 - d, y1), (x1 + d, y0, x1 + 2 * d, y1), (x0, y0 - 2 * d, x1, y0 - d), (x0, y1 + d, x1, y1 + 2 * d)))]


def rules(bd, conditions) -> list:
    """arrange's rules: every range a layout can hold, in mm."""
    out = []
    for g in C.overlap(conditions):
        c, q = g.first, C.QUANTITIES[g.first.quantity]
        if q.on not in ("distance", "gap", "edge") or "*" in c.of:        # what holds against all other parts goes into the gaps between every two
            continue
        lo, hi = (q.mm(bd, c.of, v) if v is not None and v < math.inf else None for v in (g.lower if g.low else None, g.upper))
        lo, hi = (hi, lo) if q.falls else (lo, hi)
        if q.on == "edge":
            out += [Rule((bd.pin(c.of[0] + "#0")[0].ref, None), (r.name, None), lo or 0.0, math.inf if hi is None else hi, c.hard, tag=g) for r in rims(bd)]
            continue
        ends = [((i.ref, k) if q.on == "distance" else (i, None)) for i, k in ((bd.pin(o) if q.on == "distance" else (bd.pin(o + "#0")[0].ref, 0)) for o in c.of)]
        out.append(Rule(*ends, lo or 0.0, math.inf if hi is None else hi, c.hard, g.level, tag=g))
    return out


def problem(snapshot: dict, conditions=(), both: bool | str = False, edge: float = .5, step: float = .5, figures: dict | None = None, together=(), keep=()) -> Problem:
    """conditions: those besides the board's own; together: groups of parts to be drawn to each other; keep: parts that stay where they are.
    both: whether chips and small parts may stand on either side; "small": only what a second soldering holds up by itself, the rest on top."""
    bd = Board(snapshot, figures)
    for r in keep:
        if r not in bd.by:
            raise ValueError(f"no part {r!r} on this board")
        bd.by[r].fixed = True           # a logo has no pads and stays all the same
    off = lambda i: bd.tech["clearance"] if i.d.get("bared") else 0.0      # noqa: E731
    bare = [(int(i.d.get("side") == "bottom"), _set_down(i, (i.box[0] - off(i), i.box[1] - off(i), i.box[2] + off(i), i.box[3] + off(i))), *([True] if i.d.get("bared") else []))
            for i in bd.items if _flat(i)]
    bd.items = [i for i in bd.items if not _flat(i)]
    ol = snapshot["outline"]
    out, tech = ol["bbox"], bd.tech
    box = (out[0] + edge, out[1] + edge, out[2] - edge, out[3] - edge)
    conditions = [*(c for c in of_board(bd) if c.limit not in bd.fig["without"]), *conditions]
    areas = [c for c in conditions if c.quantity == "area"]
    regions: dict = {}
    for c in areas:
        if c.inside:
            a = regions.get(c.of[0], c.inside)
            regions[c.of[0]] = (max(a[0], c.inside[0]), max(a[1], c.inside[1]), min(a[2], c.inside[2]), min(a[3], c.inside[3]))
    row = rules(bd, conditions)
    # ground is poured, and so is what has an inner layer, so they need no wires; the like parts in the two lines of a pair are joined by one more
    joined: dict = {i.ref: [] for i in bd.items}
    other = lines(bd.nets, bd.facts.get("pairs") or ())
    for i in bd.items:
        for a, p in enumerate(i.pads) if len(i.pads) == 2 and not i.fixed else ():
            m = other.get(p.get("net"))
            q = next((q for q, _ in bd.nets.get(m, ()) if q.fpid == i.fpid and q is not i and not q.nets & {p["net"]} and i.ref < q.ref), None) if m else None
            if q:
                joined[i.ref].append((f"\0{i.ref}", *_xy(p)))
                joined[q.ref].append((f"\0{i.ref}", *_xy(q.pads[q.on(m)[0]])))
    for g, group in enumerate(together):
        for r in group:
            joined[r].append((f"\0together{g}", (bd.by[r].box[0] + bd.by[r].box[2]) / 2, (bd.by[r].box[1] + bd.by[r].box[3]) / 2))
    hollow = frames(bd, out)
    bodies, pegs, wired = [], [], lambda n: live(n) and not P.is_ground(n) and n not in tech.get("planes", ())
    for i in bd.items:
        side = int(i.d.get("side") == "bottom")
        small = _light(i) if both == "small" else i.kind in ("R", "C", "L", "FB", "D", "Q", "RN") or i.chip
        told = next((c.side for c in areas if c.of == (i.ref,) and c.side), None)
        sides = (int(told == "bottom"),) if told else (0, 1) if both and (small or i.crystal and both != "small") else (side if both else 0,)
        bodies.append(Body(i.ref, i.box, [(p["net"] if wired(p.get("net")) else None, *_xy(p)) for p in i.pads] + joined[i.ref],
                           back=_behind(i), sides=sides, turns=(0,) if len(i.pads) < 2 else (0, 1, 2, 3),
                           lines=_reached(_lines(i, out, box), out, regions.get(i.ref)) if i.plug or i.d.get("antenna") else (), inside=regions.get(i.ref),
                           at=(i.d["x"], i.d["y"], round(i.d.get("rot", 0) / 90) % 4, side) if i.fixed else None))
        bodies[-1].feet = tuple(_foot(p) for p in i.pads)
        if i.fixed and not i.hole and bodies[-1].back:       # each peg and each pin shuts its own spot on the other side, not all that lies between them
            pegs += [(1 - side, _set_down(i, _foot(p, max(tech["clearance"], tech.get("edge", 0.0) if p.get("type") == "npth" else 0)))) for p in i.pads if p.get("type") in ("tht", "npth") or p.get("far")]
            bodies[-1].back, bodies[-1].both = None, any(p.get("type") == "tht" and p.get("net") for p in i.pads)
        if i.fixed and i.far and i not in hollow:
            pegs += [(s, _set_down(i, _foot(p, tech["clearance"]))) for p in i.far for s in ((0, 1) if p.get("type") in ("tht", "npth") else (side,))]
        elif i.far and not i.fixed:
            bodies[-1].pegs = tuple(_foot(p, tech["clearance"]) for p in i.far if p.get("type") in ("tht", "npth"))
        got = V.Under(P.Part(i.d), tech)        # a grid of balls gets its inner ones out by vias, whose places the other side should leave open
        if got.want:
            bodies[-1].open, bodies[-1].clear = tuple(got.places[k] for k in sorted(got.useful)), got.near
        if i in hollow:             # all its pins shut their own spots, and nothing else of it is in the way
            pegs += [(s, _set_down(i, _foot(p, bd.tech["clearance"]))) for p in i.pads for s in ((0, 1) if p.get("type") in ("tht", "npth") or p.get("far") else (side,))]
            bodies[-1].box, bodies[-1].back = (*_xy(i.pads[0]), *_xy(i.pads[0])), None
        elif i.fixed and i.d.get("rot", 0) % 90:          # it stands askew: its box as it lies there
            x0, y0, x1, y1 = (v - i.d["xy"[k % 2]] for k, v in enumerate(_set_down(i, i.box)))
            back = -1 if side else 1            # on the far side the search mirrors it once more
            bodies[-1].box, bodies[-1].at = (x0, y0, x1, y1) if back > 0 else (x0, -y1, x1, -y0), (i.d["x"], i.d["y"], 0, side)
            bodies[-1].pins = [(n, u, back * v) for n, x, y in bodies[-1].pins for u, v in (P.tf(x, back * y, i.d["rot"]),)]
    bodies += rims(bd) if any(r.b[0].startswith("\0") for r in row) else []
    n = len(bodies)
    need, want = np.zeros((n, n)), np.zeros((n, n))
    loose = [i for i in bd.items if i.pads and (both or i.d.get("side") != "bottom")]
    even = fair([(i.box[2] - i.box[0], i.box[3] - i.box[1]) for i in loose], ((out[2] - out[0]) * (out[3] - out[1])) * (2 if both else 1), bd.fig["room_fill_ratio"])
    if both == "small":         # what has to stay on top has that side alone
        even = min(even, fair([(i.box[2] - i.box[0], i.box[3] - i.box[1]) for i in loose if not _light(i)], (out[2] - out[0]) * (out[3] - out[1]), bd.fig["room_fill_ratio"]))
    pins = [B.side_pins(i) for i in bd.items]
    for a, i in enumerate(bd.items):
        for b, j in enumerate(bd.items[:a]):
            if i in hollow or j in hollow:
                continue
            need[a, b] = need[b, a] = max(0.0, bd.gap(i, j) - i.skin - j.skin)
            own = bd.served.get(i.ref, (0,))[0] is j or bd.served.get(j.ref, (0,))[0] is i
            use = 0.0 if not i.pads or not j.pads else min(even, bd.beside(i, j)) if own else min(even, B.of_use(pins[a], pins[b], tech, bd.fig["label_mm"]))
            want[a, b] = want[b, a] = max(need[a, b], use)
    shut = [(None if k.get("side") is None else int(k["side"] == "bottom"), tuple(k["bbox"])) for k in [*(snapshot.get("keepouts") or ()), *(snapshot.get("copper_texts") or ())]] + [(None if c.side is None else int(c.side == "bottom"), c.outside) for c in areas if c.outside] + pegs
    for g in C.overlap(conditions):
        if g.first.quantity == "gap" and "*" in g.first.of:
            a = next(k for k, i in enumerate(bd.items) if i.ref in g.first.of)
            for b, j in enumerate(bd.items):
                if b != a and j.pads and bd.items[a].ref not in (bd.served.get(j.ref, (j,))[0].ref, j.ref) and bd.served.get(bd.items[a].ref, (None,))[0] is not j:
                    m = need if g.first.hard else want
                    m[a, b] = m[b, a] = max(m[a, b], g.lower)
    via, lane = B.copper_room(True, tech), tech["track"] + tech["clearance"]
    poly = ol.get("polygon")
    if poly and all(min(abs(x - out[0]), abs(x - out[2])) < .01 and min(abs(y - out[1]), abs(y - out[3])) < .01 for x, y in poly):
        poly = None
    poly, cuts = poly and plain(poly, edge / 10), [plain(c, edge / 10) for c in ol.get("openings") or ()]
    if cuts and not poly:
        poly = [(out[0], out[1]), (out[2], out[1]), (out[2], out[3]), (out[0], out[3])]
    # a track that finds no room between two parts has to change sides to get past, as one that meets another does
    out = Problem(box, bodies, row, need, want, shut, bare, poly, edge, step, wire=lane, crossing=2 * via, through=2 * via, shuts=2 * via, tight=2 * via / lane,
                   heavy={n: (w + tech["clearance"]) / lane for n, w in (bd.facts.get("widths") or {}).items()}, cuts=cuts)       # a wide track takes that much more of the board
    lay, fits = Layout(out), (0.0, 0.0)
    for k in lay.falling:       # the body of a battery holder or a module may be larger than the board between its notches: its pins stand on it all the same
        b = bodies[k]
        size = sorted((b.box[2] - b.box[0], b.box[3] - b.box[1]))
        if size[0] > fits[0] or size[1] > fits[1] or b.lines or b.inside or b.back or b.pegs:
            stay = [j for j in range(n) if lay.fixed[j]]
            for b.pegs, b.hangs, b.over in [(b.pegs, False, False), (b.pegs, False, True), (b.pegs, bool(b.feet), False), (b.pegs, bool(b.feet), True), ((), False, False), ((), bool(b.feet), True)]:
                lay.grids.clear()       # the first of these that leaves it a place, else the last
                if not b.pegs:
                    lay.pegs.pop(k, None)
                if lay._free(k, stay):
                    break
            fits = fits if b.hangs or b.over else max(fits, tuple(size))
    return out


def plain(line: list, off: float) -> list:
    """A closed outline with as few corners as leave it within `off` of each that goes (Douglas-Peucker): a rounded corner drawn in twenty strokes
    costs the search twenty times what it is worth."""
    def run(a, b) -> list:
        (x0, y0), (x1, y1) = line[a % len(line)], line[b % len(line)]
        long = math.hypot(x1 - x0, y1 - y0)
        far = [(abs((x1 - x0) * (y - y0) - (y1 - y0) * (x - x0)) / long if long > off else math.hypot(x - x0, y - y0), k) for k in range(a + 1, b) for x, y in (line[k % len(line)],)]
        d, k = max(far, default=(0.0, a))
        return run(a, k) + run(k, b) if d > off else [line[a % len(line)]]
    half = max(range(len(line)), key=lambda k: math.dist(line[0], line[k]))
    return run(0, half) + run(half, len(line)) if half else line


def too_much(pb: Problem) -> list[str]:
    """Where more is asked for than there is, found before anything is placed: an area, the whole board or the one some parts have to stay in,
    that is smaller than the parts that have no other place. No search can mend that. An empty list proves nothing: parts don't pack."""
    out, wide = [], lambda b: (b[2] - b[0]) * (b[3] - b[1])       # noqa: E731
    for area in dict.fromkeys([None, *(b.inside for b in pb.bodies if b.inside)]):
        box = area or pb.box
        there = [b for b in pb.bodies if area in (None, b.inside) and not (b.at or b.lines)]
        sides = {s for b in there for s in ((0, 1) if b.back else b.sides)}
        needs = sum(wide(b.box) + (wide(b.back) if b.back else 0) for b in there)
        if needs > wide(box) * len(sides):
            most = max(there, key=lambda b: wide(b.box))
            out.append(f"{len(there)} parts take {needs:.0f} mm² and have to stand in {wide(box) * len(sides):.0f} mm²"
                       + (f" ({', '.join(b.name for b in there[:6])}{' ...' if len(there) > 6 else ''}: their area condition)" if area else f" ({'both sides' if len(sides) > 1 else 'one side'} of the board)")
                       + (f". {most.name} alone takes {wide(most.box):.0f}: if the board is made to its shape, lock it where it belongs" if 2 * wide(most.box) > wide(box) else ""))
    return out
