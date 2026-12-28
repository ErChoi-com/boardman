"""Room between parts, for the placer: a least gap that holds, then as much more as the board has to give.

How much, bounds.py works out. The least gap is the most of an assembler's own table by kind of part (rule part_gaps,
data/part_gaps.json), rule min_gap_mm, the copper that has to pass between the two, what the volts between them ask for, and
the distance at which one no longer warms the other too much, or two coils hardly couple. A ceramic capacitor has one to the
board's edges and screws, for the bending there. They are limits, as those that hold parts together are: a place that keeps
them beats one that doesn't, no move of the annealing makes them worse, and a layout that misses one is not called done.
Gaps are taken from the outlines of pads and body, whichever come closer.

The room wished for (rules room_*) is worked out from the board: the gap every part could have if all the free area were
dealt out evenly, as far as the pair has a use for it. A pair closer than that costs more the closer it is, as the density term of chip
placers does with parts grown by a halo (ePlace, Cypress); a full board has nothing to deal out, and the term falls away.
Parts that serve each other are left out: a capacitor and its pin, the parts of one power stage.

Heat counts for what ages or shifts with it: a wet electrolytic capacitor, a crystal, a thermistor, another warm part. Where
a warm part's watts aren't known, heat_gap_mm stands in for a wet capacitor, and the answer names the part. What closes a
regulator's hot loop is left out: it belongs there."""
from __future__ import annotations

import math
import re

from . import bounds as B
from . import place_limits as L
from .part import is_ground
from .part_gaps import CERAMIC, DRIFTS, KINDS, SCREW, WET, coils, exact_gap, half, kind, one_stage, rect_gap, serves, table_gap

GAP_FIRST = 10.0        # a mm of the assembler's gap, or the volts', ranks as this many mm of the limits that hold parts together


def warm(parts, stages, hot=()) -> set[str]:
    out = {p.ref for p in parts if p.role == "regulator"} | set(hot)
    for st in stages:
        out |= {st["regulator"].ref, st["inductor"].ref} | ({st["diode"][0].ref} if st["diode"] else set())
    return out


def free_area(outline: dict, keepouts=(), two: bool = False) -> float:
    """mm2 that parts may stand on: the outline less the keep-outs, both sides of it with two."""
    x0, y0, x1, y1 = outline["bbox"]
    poly = outline.get("polygon") or [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    area = abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(poly, [*poly[1:], poly[0]]))) / 2 * (2 if two else 1)
    for k in keepouts:
        a, b, c, d = k["bbox"]
        area -= max(0.0, min(c, x1) - max(a, x0)) * max(0.0, min(d, y1) - max(b, y0)) * (2 if two and not k.get("side") else 1)
    return max(area, 0.0)


def fair_gap(parts, area: float, share: float, most: float) -> float:
    """The gap (mm) at which the parts, each grown by half of it all round, fill `share` of the area; 0..most."""
    sizes = [(p.solid[2] - p.solid[0], p.solid[3] - p.solid[1]) for p in parts]
    lo, hi = 0.0, most
    if sum((w + hi) * (h + hi) for w, h in sizes) <= share * area:
        return most
    for _ in range(30):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if sum((w + mid) * (h + mid) for w, h in sizes) <= share * area else (lo, mid)
    return round(lo, 2)


def share_out(parts, area: float, rules, inner: float) -> tuple[float, float]:
    """(the gap between groups, the gap inside one) that deal out the room: first `inner` everywhere, then between the groups, then inside."""
    share, most = rules["room_fill_ratio"] * area, rules["room_max_mm"]
    even = fair_gap(parts, area, rules["room_fill_ratio"], most)
    if rules["spread"] == "even" or even <= inner:
        return even, even
    groups: dict = {}
    for p in parts:
        groups.setdefault(id(group(p)), []).append((p.solid[2] - p.solid[0], p.solid[3] - p.solid[1]))

    def takes(between, inside):
        return sum((math.sqrt(sum((w + inside) * (h + inside) for w, h in g)) + between - inside) ** 2 for g in groups.values())

    def widest(f, hi):
        lo = 0.0
        for _ in range(30):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if f(mid) <= share else (lo, mid)
        return round(lo, 2)
    between = max(widest(lambda g: takes(g, inner), most), inner)
    if between <= rules["group_gap_mm"]:
        return between, inner
    return rules["group_gap_mm"], max(inner, min(widest(lambda g: takes(max(rules["group_gap_mm"], g), g), most), rules["group_gap_mm"]))


def group(p):
    """The part whose group p is in: the chip, plug or regulator that what it belongs to belongs to in the end; itself when nothing."""
    seen = set()
    while p.anchor is not None and p.role in ("decap", "xtal_cap", "crystal", "attached", "esd", "stage") and id(p) not in seen:
        seen.add(id(p))
        p = p.anchor[0]
    return p


class Even:
    """How evenly the parts lie over the whole board, which no pair of neighbours can tell: the board in tiles about a third of its
    longer side, and in each the share of it that courtyards cover, beside the whole board's share. Cost: even_weight x tile side x
    (share - the board's share)^2, over the tiles that hold more."""

    def __init__(self, outline, parts, rules):
        x0, y0, x1, y1 = outline["bbox"]
        w, h = x1 - x0, y1 - y0
        self.nx, self.ny = (max(1, round(3 * v / max(w, h))) for v in (w, h))
        self.x0, self.y0, self.tw, self.th = x0, y0, w / self.nx, h / self.ny
        self.weight = rules["even_weight"] * math.sqrt(self.tw * self.th)
        self.measure(parts)

    def _on(self, p, at=None) -> dict:
        """{tile: the share of it that p covers}."""
        x0, y0, x1, y1 = p.rect(*at) if at else p.rect()
        out, tw, th = {}, self.tw, self.th
        for i in range(max(0, int((x0 - self.x0) // tw)), min(self.nx - 1, int((x1 - self.x0) // tw)) + 1):
            a = min(x1, self.x0 + (i + 1) * tw) - max(x0, self.x0 + i * tw)
            for j in range(max(0, int((y0 - self.y0) // th)), min(self.ny - 1, int((y1 - self.y0) // th)) + 1):
                b = min(y1, self.y0 + (j + 1) * th) - max(y0, self.y0 + j * th)
                if a > 0 and b > 0:
                    out[i, j] = a * b / (tw * th)
        return out

    def measure(self, parts):
        self.full = {(i, j): 0.0 for i in range(self.nx) for j in range(self.ny)}
        for p in parts:
            if p.placed:
                for t, s in self._on(p).items():
                    self.full[t] += s
        self.mean = sum(self.full.values()) / len(self.full)
        self.cost = self.weight * sum(max(0.0, s - self.mean) ** 2 for s in self.full.values())

    def by(self, old, moved) -> tuple[float, dict]:
        """(what the move costs, the tiles' shares after it); old: [(part, x, y, rot, side)] as they stood."""
        more: dict = {}
        for p, *at in old:
            for t, s in self._on(p, at).items():
                more[t] = more.get(t, 0.0) - s
        for p in moved:
            for t, s in self._on(p).items():
                more[t] = more.get(t, 0.0) + s
        d, now, mean = 0.0, {}, self.mean
        for t, s in more.items():
            was = self.full[t]
            now[t] = was + s
            d += max(0.0, was + s - mean) ** 2 - max(0.0, was - mean) ** 2
        return self.weight * d, now

    def keep(self, now, cost):
        self.full.update(now)
        self.cost += cost


class Room:
    """What the gaps round parts cost, for one board: pairs once, then sums for the parts that move."""

    def __init__(self, parts, stages, rules, area: float, hot=(), tech=None, facts=None, outline=None, two=True):
        self.rules, self.tech, self.facts = rules, tech or B.TECH, facts or {}
        tech, formula = self.tech, rules["bounds"] == "formula" and tech is not None
        off = set(rules["without"])
        real = [p for p in parts if p.pads and not p.ref.startswith("#")]
        shares = [p for p in real if two or p.side == "top" or p.through()]     # who the area is dealt out to: not what lies below a board filled from the top
        self.even = fair_gap(shares, area, rules["room_fill_ratio"], rules["room_max_mm"])
        self.first = min(B.copper_room(True, tech), self.even) if formula and rules["first_weight"] > 0 else 0.0
        self.fair, self.inside = share_out(shares, area, rules, B.copper_room(True, tech)) if rules["room_weight"] > 0 else (0.0, 0.0)
        self.groups = {p.ref: group(p).ref for p in real}
        self.kinds = {p.ref: kind(p.fpid) for p in real}
        self.off = off
        self.watts = B.losses(self.facts) if formula else {}
        self.warm = {p.ref for p in real} & warm(parts, stages, hot)
        self.volume = coils(parts, stages) if formula else {}
        pins = {p.ref: B.side_pins(p) for p in real}
        ring = {p.ref: B.cooling_ring(self.watts[p.ref][0], p.solid[2] - p.solid[0], p.solid[3] - p.solid[1], rules)
                for p in real if p.ref in self.watts}
        self.formula = formula
        self.volts_not_known: dict = {}
        self.volts = self._volts(real) if formula else {}
        self.near: dict[str, list] = {p.ref: [] for p in real}
        self.pairs, self.held = [], {p.ref: [] for p in real}
        self._bends(parts, real, outline, formula and "bending" not in off)
        extra = self.facts.get("room") or {}
        firm, through = {n for n, u in L.LOWER.items() if u[2]}, {n for n, u in L.LOWER.items() if u[3]}
        for i, a in enumerate(real):
            for b in real[:i]:
                if a.fixed and b.fixed:
                    continue
                asks = L.least_gaps(self, a, b)
                hard = max(rules["min_gap_mm"], *(mm for name, mm in asks.items() if name in firm), 0.0)
                least = max(hard, *asks.values())
                wish = self.inside if self.groups[a.ref] == self.groups[b.ref] else self.fair
                if formula:
                    wish = min(wish, B.of_use(pins[a.ref], pins[b.ref], tech, rules["label_mm"]) + max(ring.get(a.ref, 0.0), ring.get(b.ref, 0.0)))
                own = bool(a.anchor and a.anchor[0] is b or b.anchor and b.anchor[0] is a)      # it belongs at that part: close is right
                if own or serves(a, b) or a.role == b.role == "decap" and a.anchor[0] is b.anchor[0]:
                    wish = 0.0 if own else self.first
                at_pin = one_stage(a, b) or own and not {"attached", "esd"} & {a.role, b.role}
                ask = 0.0 if at_pin else max(extra.get(a.ref, 0.0), extra.get(b.ref, 0.0))     # asked for round a part (constraints.room): it comes before the rest
                self.pairs.append((a, b, hard, asks))
                far = max((mm for name, mm in asks.items() if name in through), default=0.0)      # what holds on opposite sides too
                if least or wish or ask:
                    row = (hard, least, max(wish, ask), max(0.0 if own else self.first, ask), max(least, wish, ask), far)
                    self.near[a.ref].append((b, *row))
                    self.near[b.ref].append((a, *row))
                if least:
                    self.held[a.ref].append((b, hard, least, far))
                    self.held[b.ref].append((a, hard, least, far))

    def _volts(self, parts) -> dict:
        """{ref: (lowest, highest volts on its pads)} of the nets whose volts are known; self.volts_not_known names the others."""
        known, out, self.volts_not_known = self.facts.get("volts") or {}, {}, {}
        for p in parts:
            v = [0.0 if is_ground(n) else known.get(n.lstrip("/")) for n in p.nets if not n.startswith("unconnected-")]
            if None in v and known:
                self.volts_not_known[p.ref] = sorted(n for n in p.nets if not n.startswith("unconnected-") and not is_ground(n) and known.get(n.lstrip("/")) is None)
            v = [x for x in v if x is not None]
            if v:
                out[p.ref] = min(v), max(v)
        return out

    def _bends(self, parts, real, outline, on: bool):
        """What keeps ceramic capacitors off the board's edges and its screws: self.bend = {ref: mm}."""
        self.bend, self.screws, self.edges = {}, [], []
        if not on or not outline:
            return
        x0, y0, x1, y1 = outline["bbox"]
        poly = outline.get("polygon") or [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        self.edges = list(zip(poly, [*poly[1:], poly[0]]))
        self.box = x0, y0, x1, y1
        self.screws = [p for p in parts if SCREW.search(p.fpid)]
        clear = B.bend_clear(self.rules, self.tech)
        self.bend = {p.ref: clear for p in real if CERAMIC.search(p.fpid) and not p.fixed}

    def bent(self, p, r) -> float:
        """mm by which a ceramic capacitor at box r is nearer than it may be to an edge or a screw."""
        need = self.bend.get(p.ref)
        if not need:
            return 0.0
        x0, y0, x1, y1 = self.box
        near = [min(r[0] - x0, r[1] - y0, x1 - r[2], y1 - r[3])] + [rect_gap(r, s.rect()) for s in self.screws]
        return sum(need - g for g in near if g < need)

    def allowed(self, p) -> float:
        """How many C a neighbour may warm it; 0 where it doesn't matter."""
        if WET.search(p.fpid) or p.ref in self.warm:
            return self.rules["heat_rise_k"]
        return self.rules["heat_drift_k"] if p.role == "crystal" or DRIFTS.match(p.ref) else 0.0

    def cool(self, source, p) -> float:
        """The gap from a warm part at which p is no longer warmed more than it may be."""
        limit, known = self.allowed(p), self.watts.get(source.ref)
        if not limit:
            return 0.0
        if known:
            return max(0.0, B.cooler_than(limit, known[0], self.rules, self.tech) - half(source) - half(p))
        return self.rules["heat_gap_mm"] if source.ref in self.warm and WET.search(p.fpid) else 0.0

    def short(self, p, x, y, rot, side=None) -> float:
        """mm by which p, standing there, breaks least gaps to the parts that are placed (GAP_FIRST times over for the
        assembler's and the volts'), and to edges and screws that would bend it."""
        r = p.solid_rect(x, y, rot, side)
        tot = self.bent(p, r)
        side = side or p.side
        for q, hard, floor, far in self.held.get(p.ref, ()):
            if q.side != side:
                hard, floor = 0.0, far
            if q.placed and floor:
                o = q.solid_rect()
                if r[0] < o[2] + floor and o[0] < r[2] + floor and r[1] < o[3] + floor and o[1] < r[3] + floor:
                    g = exact_gap(p.solid_rects(x, y, rot, side), q.solid_rects())
                    tot += max(0.0, floor - g) + GAP_FIRST * max(0.0, hard - g)
        return tot

    def beside(self, p, x, y, rot, side) -> float:
        """What it costs p to stand there beside the parts that are placed: the room it misses."""
        r, tot = p.solid_rect(x, y, rot, side), 0.0
        kr, kf = self.rules["room_weight"], self.rules["first_weight"]
        for q, _, _, wish, first, *_ in self.near.get(p.ref, ()):
            if q.placed and q.side == side:
                g = rect_gap(r, q.solid_rect())
                if g < wish:
                    tot += kr * (wish - g) ** 2 / wish + (kf * (first - g) ** 2 / first if g < first else 0.0)
        return tot

    def around(self, moved) -> tuple[float, float]:
        """(mm of least gap broken, as short() counts it, cost of the room missed) between the moved parts and all others,
        each pair once."""
        kr, kf, tight, cost, seen = self.rules["room_weight"], self.rules["first_weight"], 0.0, 0.0, set()
        for p in moved:
            seen.add(p.ref)
            r, side = p.solid_rect(), p.side
            if p.ref in self.bend:
                tight += self.bent(p, r)
            r0, r1, r2, r3 = r
            for q, hard, floor, wish, first, reach, far in self.near.get(p.ref, ()):
                if q.side != side:
                    if not far:
                        continue
                    hard, floor, wish, reach = 0.0, far, 0.0, far
                o = q.solid_rect()
                dx = r0 - o[2] if r0 > o[2] else o[0] - r2
                if dx >= reach:
                    continue
                dy = r1 - o[3] if r1 > o[3] else o[1] - r3
                if dy >= reach or not q.placed or q.ref in seen:
                    continue
                g = math.hypot(dx, dy) if dx > 0 and dy > 0 else max(dx, dy, 0.0)
                if g < floor:
                    x = exact_gap(p.solid_rects(), q.solid_rects())
                    tight += max(0.0, floor - x) + GAP_FIRST * max(0.0, hard - x)
                if g < wish:
                    cost += kr * (wish - g) ** 2 / wish
                    if g < first:
                        cost += kf * (first - g) ** 2 / first
        return tight, cost

    def misses(self, parts) -> set[str]:
        """The parts that miss a least gap, or stand where the board bends."""
        return {p.ref for p in parts if p.placed and p.ref in self.held and self.short(p, p.x, p.y, p.rot, p.side) > 1e-6}

    def gaps(self) -> list:
        """[(gap, part, part, the least that a board can be built with, {unit: mm it asks for})], the closest first."""
        got = []
        for a, b, hard, asks in self.pairs:
            if a.side != b.side:
                hard, asks = 0.0, {n: mm for n, mm in asks.items() if L.LOWER[n][3] and mm}
            if (a.side == b.side or asks) and a.placed and b.placed:
                g = rect_gap(a.solid_rect(), b.solid_rect())
                got.append((exact_gap(a.solid_rects(), b.solid_rects()) if g < max(hard, 0.5, *asks.values()) else g, a, b, hard, asks))
        return sorted(got, key=lambda t: (t[0], t[1].ref, t[2].ref))

    def heats(self, a, b, g: float) -> str:
        """What the warmer of two parts does to the other at that gap, in words; '' when neither is warm."""
        out = []
        for s, p in ((a, b), (b, a)):
            if s.ref in self.watts and self.allowed(p):
                t = B.rise(self.watts[s.ref][0], g + half(s) + half(p), self.rules, self.tech)
                if t > self.allowed(p):
                    out.append(f"{s.ref} warms {p.ref} by {t:.0f} C, {self.allowed(p):g} wanted")
            elif s.ref in self.warm and self.cool(s, p):
                out.append(f"{s.ref}'s loss is not known: heat_gap_mm")
        return "; ".join(out)

    def bending(self) -> list:
        """[(part, how near an edge or a screw it stands, how far it should)] of the ceramics that are nearer."""
        out = []
        for p in {id(p): p for a, b, *_ in self.pairs for p in (a, b) if p.ref in self.bend and p.placed}.values():
            r, (x0, y0, x1, y1) = p.solid_rect(), self.box
            g = min([r[0] - x0, r[1] - y0, x1 - r[2], y1 - r[3], *(rect_gap(r, s.rect()) for s in self.screws)])
            if g < self.bend[p.ref] - 0.005:
                out.append((p, g, self.bend[p.ref]))
        return out

    def least_area(self) -> float:
        """mm2 the parts take with half of the least gap round each that it needs to most others."""
        least: dict = {}
        for a, b, hard, *_ in self.pairs:
            for p in (a, b):
                least.setdefault(p.ref, (p, []))[1].append(hard)
        mid = lambda v: sorted(v)[len(v) // 2]  # noqa: E731
        return sum(max((p.solid[2] - p.solid[0] + mid(v)) * (p.solid[3] - p.solid[1] + mid(v)), p.area()) for p, v in least.values())

    def report(self) -> dict:
        """The gaps as they came out, and what they were worked out from."""
        got = [t for t in self.gaps() if t[1].side == t[2].side]
        near = {}
        for g, a, b, *_ in got:
            near.setdefault(a.ref, g)
            near.setdefault(b.ref, g)
        row = lambda g, a, b, need: {"parts": sorted((a.ref, b.ref)), "gap_mm": round(g, 2), "wanted_mm": round(need, 2)}  # noqa: E731
        mid, who = sorted(near.values()), self.rules["part_gaps"]
        return {"least_from": who, "copper_mm": {k: round(B.copper_room(c, self.tech), 2) for k, c in (("track", False), ("via", True))},
                "fair_mm": self.even, "between_groups_mm": self.fair, "inside_groups_mm": self.inside, "came_out": self._by_group(got), "closest_mm": round(got[0][0], 2) if got else None, "middle_mm": round(mid[len(mid) // 2], 2) if mid else None,
                "too_close": [row(g, a, b, h) for g, a, b, h, _ in got if g < h - 0.005],
                "warmed_c": self.warmed(),
                "bend_clear_mm": round(max(self.bend.values(), default=0.0), 2),
                "watts": {r: {"w": round(w, 2), "from": how} for r, (w, how) in sorted(self.watts.items())},
                "watts_not_known": {**{r: "no load or rail for it in the intent" for r in sorted(self.warm - set(self.watts) - set(self.volume))},
                                    **self.facts.get("unknown", {}),
                                    **{r: "its resistance is not given; its loss is in its chip's" for r in self.volume}},
                "volts_not_known": sorted({n for ns in self.volts_not_known.values() for n in ns}),       # a part on one is held to its other nets' volts
                "no_figure_for": sorted(r for r, k in self.kinds.items() if who != "none" and
                                        all(table_gap(who, k, o) is None for o in (*KINDS, None)))}

    def _by_group(self, got) -> dict:
        """The middle part's gap to the nearest part of another group, and to the nearest of its own that it doesn't belong at."""
        out: dict = {"between": {}, "inside": {}}
        for g, a, b, *_ in got:
            same = self.groups[a.ref] == self.groups[b.ref]
            if same and (a.anchor and a.anchor[0] is b or b.anchor and b.anchor[0] is a):
                continue
            for p in (a, b):
                out["inside" if same else "between"].setdefault(p.ref, g)
        return {k: round(sorted(v.values())[len(v) // 2], 2) if v else None for k, v in out.items()}

    def warmed(self) -> dict:
        """{ref: C its neighbours warm it, all together}, for what heat ages or shifts, the warmest first."""
        by, mid = {p.ref: p for a, b, *_ in self.pairs for p in (a, b)}, lambda p: [(u + v) / 2 for u, v in zip(p.solid_rect(), p.solid_rect()[2:])]  # noqa: E731
        out = {}
        for p in by.values():
            if self.allowed(p) and p.ref not in self.warm:
                t = sum(B.rise(w, max(math.dist(mid(p), mid(by[r])), half(by[r])), self.rules, self.tech)
                        for r, (w, _) in self.watts.items() if r in by and r != p.ref)
                if t >= 1:
                    out[p.ref] = round(t, 1)
        return dict(sorted(out.items(), key=lambda t: -t[1]))
