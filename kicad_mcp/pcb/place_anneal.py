"""Constraint-aware placement: a start (settle.py, placer.Placer), then simulated annealing.

Pure Python, no pcbnew: input is layout.snapshot() (plus its rule-area "keepouts"), output is the
same move list placer.auto_place returns, plus a constraints report.

Hard constraints (never broken by any accepted state - illegal moves are rejected, not penalised):
  * courtyards inside the outline (edge clearance), no overlaps (the greedy placer's spacing rules),
  * keep-outs: constraints["keepouts"] rects and the board's footprint rule areas,
  * regions: constraints["regions"] {ref: rect}, the courtyard entirely inside,
  * sides: constraints["side"] {ref: "top" | "bottom"} (with sides="both"),
  * locked / keep / out-of-scope parts never move, nor do bottom-side parts unless sides="both".
Soft constraints (weighted penalties added to the ratsnest):
  * together [[refs]]: small courtyard-centre spread,
  * apart [{"refs":[a,b], "min_mm":d}]: centres at least d apart,
  * hot [refs] + hot_spacing_mm: every pair of hot parts at least that far apart,
  * always: decoupling / crystal load caps no farther from the pin they serve than greedy put them
    plus 1 mm (min 3 mm), so shorter total wiring does not cost decoupling.

Limits (place_limits.py, spacing.py): a start may miss some; no move of the annealing makes them worse, and what is still
missed is looked for by moves of the parts that miss it.

Annealing: cost = wiring (per-net Euclidean MSTs, ground left out: it is poured) + crossings + room missed (spacing.Room), crowding
(spacing.Even), track room (track_room.py), wires across a crystal, hot loops, capacitors off their pins (decaps.py) + the soft
constraints, each by a weight of place_rules.py and updated incrementally. Moves: grid shifts whose radius shrinks with the
temperature, relocations anywhere (with sides="both" on either side a part may stand on), rotations 0/90/180/270 about the
courtyard centre, swaps of similar-sized parts, whole groups, a chip with its block of capacitors; connectors on an edge slide along
it or hop to another. Each start gets a short run (trial_share), the best a long one; the best state seen is kept, then polished.
random.Random(seed) only: the same seed gives the same board. docs/auto-place.md says it in simple words.
"""
from __future__ import annotations

import functools
import math
import random
import re

from . import bounds as B
from . import choices as CH
from . import decaps as D
from . import kept as G
from . import place_limits as L
from . import placer as P
from . import legalize as Z
from . import pairs as PR
from . import settle as S
from . import spacing as SP
from . import track_room as TR
from . import via_room as V

KEYS = ("keepouts", "regions", "side", "together", "apart", "hot", "hot_spacing_mm", "room", "edge", "at_pin", "rotation")
# every weight / share / count is a rule: place_rules.RULES (auto_place rules=..., kicad_mcp_layout.json)
TOL = 1e-6


# ----------------------------------------------------------------------------- validation
def _num(v, what) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise ValueError(f"{what} must be a finite number, got {v!r}")
    return float(v)


def _rect(v, what) -> list[float]:
    if not isinstance(v, (list, tuple)) or len(v) != 4:
        raise ValueError(f"{what} must be [x0, y0, x1, y1] (mm), got {v!r}")
    r = [_num(c, what) for c in v]
    if r[2] <= r[0] or r[3] <= r[1]:
        raise ValueError(f"{what} {v!r} has no area: need x1 > x0 and y1 > y0")
    return r


def _ref(v, refs, what) -> str:
    if not isinstance(v, str) or not v:
        raise ValueError(f"{what}: a reference must be a non-empty string, got {v!r}")
    if v not in refs:
        raise KeyError(f"{what}: no footprint {v!r} on the board")
    return v


def _ref_list(v, refs, what, min_n=2) -> list[str]:
    if not isinstance(v, (list, tuple)):
        raise ValueError(f"{what} must be a list of references, got {v!r}")
    out = list(dict.fromkeys(_ref(r, refs, what) for r in v))
    if len(out) < min_n:
        raise ValueError(f"{what} needs at least {min_n} different references, got {v!r}")
    return out


def named_region(name: str, bbox) -> list[float]:
    """The rect of a part of the board by name: left, right, top, bottom (that half), center (the middle half both ways), or two of
    them, as in 'top left'."""
    x0, y0, x1, y1 = bbox
    mx, my, w, h = (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 4, (y1 - y0) / 4
    of = {"left": (x0, y0, mx, y1), "right": (mx, y0, x1, y1), "top": (x0, y0, x1, my), "bottom": (x0, my, x1, y1), "center": (mx - w, my - h, mx + w, my + h)}
    words = name.lower().replace("-", " ").split()
    if not words or len(words) > 2 or any(k not in of for k in words):
        raise ValueError(f"region {name!r}: name it by one or two of {sorted(of)}, or give [x0, y0, x1, y1]")
    r = [max(v) if k < 2 else min(v) for k, v in enumerate(zip(*(of[k] for k in words)))]
    if r[0] >= r[2] or r[1] >= r[3]:
        raise ValueError(f"region {name!r}: there is no such part of the board")
    return [round(v, 4) for v in r]


def validate(constraints, refs, outline_bbox) -> dict:
    """Normalised constraints, or ValueError / KeyError naming what is wrong."""
    out = {"keepouts": [], "regions": {}, "side": {}, "together": [], "apart": [], "hot": [], "hot_spacing": 5.0, "room": {}, "edge": {}, "rotation": {}}
    if constraints is None:
        return out
    if not isinstance(constraints, dict):
        raise ValueError(f"constraints must be a dict with keys {list(KEYS)}, got {type(constraints).__name__}")
    bad = [k for k in constraints if k not in KEYS]
    if bad:
        raise ValueError(f"unknown constraint keys {bad}; known: {list(KEYS)}")
    ko = constraints.get("keepouts")
    if ko is not None:
        if not isinstance(ko, (list, tuple)):
            raise ValueError(f"keepouts must be a list of [x0,y0,x1,y1] rects, got {ko!r}")
        out["keepouts"] = [_rect(r, "keepout") for r in ko]
    rg = constraints.get("regions")
    if rg is not None:
        if not isinstance(rg, dict):
            raise ValueError(f"regions must be a dict {{ref: [x0,y0,x1,y1]}}, got {rg!r}")
        x0, y0, x1, y1 = outline_bbox
        for ref, r in rg.items():
            ref = _ref(ref, refs, "regions")
            r = named_region(r, outline_bbox) if isinstance(r, str) else _rect(r, f"region of {ref}")
            if r[0] < x0 - 1e-3 or r[1] < y0 - 1e-3 or r[2] > x1 + 1e-3 or r[3] > y1 + 1e-3:
                raise ValueError(f"region of {ref} {r} is not inside the board outline {outline_bbox}")
            out["regions"][ref] = r
    sd = constraints.get("side")
    if sd is not None:
        if not isinstance(sd, dict):
            raise ValueError(f"side must be a dict {{ref: 'top' | 'bottom'}}, got {sd!r}")
        for ref, s in sd.items():
            if s not in ("top", "bottom"):
                raise ValueError(f"side of {ref} must be 'top' or 'bottom', got {s!r}")
            out["side"][_ref(ref, refs, "side")] = s
    tg = constraints.get("together")
    if tg is not None:
        if not isinstance(tg, (list, tuple)):
            raise ValueError(f"together must be a list of groups (lists of references), got {tg!r}")
        out["together"] = [_ref_list(g, refs, "together group") for g in tg]
    ap = constraints.get("apart")
    if ap is not None:
        if not isinstance(ap, (list, tuple)):
            raise ValueError(f"apart must be a list of {{'refs':[a,b],'min_mm':d}}, got {ap!r}")
        for a in ap:
            if not isinstance(a, dict) or "refs" not in a or "min_mm" not in a:
                raise ValueError(f"apart entries need 'refs' [a, b] and 'min_mm', got {a!r}")
            pair = _ref_list(a["refs"], refs, "apart refs")
            if len(pair) != 2:
                raise ValueError(f"apart refs must be exactly two parts, got {a['refs']!r}")
            d = _num(a["min_mm"], "apart min_mm")
            if d <= 0:
                raise ValueError(f"apart min_mm must be > 0, got {d}")
            out["apart"].append((pair[0], pair[1], d))
    room = constraints.get("room")
    if room is not None:
        if not isinstance(room, dict):
            raise ValueError(f"room must be a dict {{ref: mm}}, got {room!r}")
        out["room"] = {_ref(r, refs, "room"): _num(v, f"room of {r}") for r, v in room.items()}
        if any(v < 0 for v in out["room"].values()):
            raise ValueError(f"room must be 0 mm or more, got {room!r}")
    hot = constraints.get("hot")
    if hot is not None:
        out["hot"] = _ref_list(hot, refs, "hot", 1)
    if constraints.get("edge") is not None:
        out["edge"] = CH.edges(constraints["edge"], refs, _ref)
    if constraints.get("rotation") is not None:
        out["rotation"] = CH.turns(constraints["rotation"], refs, _ref)
    if constraints.get("hot_spacing_mm") is not None:
        s = _num(constraints["hot_spacing_mm"], "hot_spacing_mm")
        if s <= 0:
            raise ValueError(f"hot_spacing_mm must be > 0, got {s}")
        out["hot_spacing"] = s
    return out


# ----------------------------------------------------------------------------- geometry
def _overlap(a, b) -> bool:
    """Interiors of two rects overlap (touching is fine)."""
    return a[0] < b[2] - TOL and b[0] < a[2] - TOL and a[1] < b[3] - TOL and b[1] < a[3] - TOL


def _inside(r, box) -> bool:
    return r[0] >= box[0] - TOL and r[1] >= box[1] - TOL and r[2] <= box[2] + TOL and r[3] <= box[3] + TOL


def _rect_hits_poly(r, poly) -> bool:
    """Rect interior meets the polygon interior (an edge crosses the shrunk rect, or the rect sits inside)."""
    n = len(poly)
    for i in range(n):
        (x1, y1), (x2, y2) = poly[i], poly[(i + 1) % n]
        if P._seg_hits_rect(x1, y1, x2, y2, -1e-3, r):
            return True
    return P._pip(poly, (r[0] + r[2]) / 2, (r[1] + r[3]) / 2)


def _centre(p, rects):
    r = rects.get(p.ref) or p.rect()
    return (r[0] + r[2]) / 2, (r[1] + r[3]) / 2


def _mst_edges(pts) -> tuple[float, list]:
    """The shortest tree over the points: its length and its edges [(x1, y1, x2, y2)]."""
    n = len(pts)
    if n < 2:
        return 0.0, []
    if n == 2:
        (ax, ay), (bx, by) = pts
        return math.hypot(ax - bx, ay - by), [(ax, ay, bx, by)]
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    dist = [math.inf] * n
    parent = [0] * n
    left = list(range(1, n))
    u = 0
    total = 0.0
    edges = []
    while left:
        ux, uy = xs[u], ys[u]
        bi, bd = -1, math.inf
        for k, v in enumerate(left):
            d = math.hypot(xs[v] - ux, ys[v] - uy)
            if d < dist[v]:
                dist[v] = d
                parent[v] = u
            if dist[v] < bd:
                bd, bi = dist[v], k
        u = left.pop(bi)
        total += bd
        q = parent[u]
        edges.append((xs[q], ys[q], xs[u], ys[u]))
    return total, edges


def _mst(pts) -> float:
    return _mst_edges(pts)[0]


def _crossings(some, others) -> int:
    """How many pairs, one segment from each list, cross (segments that only touch at an end don't)."""
    n = 0
    for ax, ay, bx, by in some:
        dx, dy = bx - ax, by - ay
        lx, hx = (ax, bx) if ax < bx else (bx, ax)
        ly, hy = (ay, by) if ay < by else (by, ay)
        for cx, cy, ex, ey in others:
            if (cx < lx and ex < lx) or (cx > hx and ex > hx) or (cy < ly and ey < ly) or (cy > hy and ey > hy):
                continue
            if (dx * (cy - ay) - dy * (cx - ax)) * (dx * (ey - ay) - dy * (ex - ax)) < 0:
                fx, fy = ex - cx, ey - cy
                if (fx * (ay - cy) - fy * (ax - cx)) * (fx * (by - cy) - fy * (bx - cx)) < 0:
                    n += 1
    return n


def _inside_mm(wires, box) -> float:
    """How many mm of the wires run inside the box."""
    x0, y0, x1, y1 = box
    tot = 0.0
    for ax, ay, bx, by in wires:
        if (ax <= x0 and bx <= x0) or (ax >= x1 and bx >= x1) or (ay <= y0 and by <= y0) or (ay >= y1 and by >= y1):
            continue
        lo, hi, dx, dy = 0.0, 1.0, bx - ax, by - ay
        for d, a, near, far in ((dx, ax, x0, x1), (dy, ay, y0, y1)):
            if d:
                u, v = (near - a) / d, (far - a) / d
                lo, hi = max(lo, min(u, v)), min(hi, max(u, v))
        if hi > lo:
            tot += (hi - lo) * math.hypot(dx, dy)
    return tot


# ----------------------------------------------------------------------------- the constrained greedy placer
class ConstrainedPlacer(P.Placer):
    """placer.Placer whose legal() also keeps region parts inside their region and every part clear
    of polygonal keep-outs (rectangular keep-outs come in as locked #OBST parts, like holes), and whose cost
    knows the wishes `together` and `apart`: on a full board the annealing can't make up for a first layout that didn't."""

    def __init__(self, parts, outline, regions=None, polys=None, together=(), apart=(), turned=None, **kw):
        self.regions = regions or {}
        self.turned = turned or {}      # {ref: the one angle it may stand at}
        self.polys = polys or []        # (bbox, polygon, the side it is on or None for both)
        super().__init__(parts, outline, **kw)
        self.together = [list(g) for g in together]
        self.apart: dict[str, list] = {}
        for a, b, d in apart:
            self.apart.setdefault(a, []).append((b, d))
            self.apart.setdefault(b, []).append((a, d))
        self.mates = {r: [q for g in self.together if r in g for q in g if q != r] for g in self.together for r in g}

    def _middle(self, q, *at):
        r = q.rect(*at)
        return (r[0] + r[2]) / 2, (r[1] + r[3]) / 2

    def cost(self, p, x, y, rot, side=None):
        c = super().cost(p, x, y, rot, side)
        near = [q for q in map(self.by_ref.get, self.mates.get(p.ref, ())) if q.placed]
        far = [(q, d) for q, d in ((self.by_ref[r], d) for r, d in self.apart.get(p.ref, ())) if q.placed]
        if near or far:
            mx, my = self._middle(p, x, y, rot, side)
            off = lambda q: math.hypot(mx - self._middle(q)[0], my - self._middle(q)[1])  # noqa: E731
            c += self.rules["together_weight"] * max(map(off, near), default=0.0)
            c += self.rules["apart_weight"] * sum(max(0.0, d - off(q)) for q, d in far)
        return c

    def target(self, p):
        near = [self._middle(q) for q in map(self.by_ref.get, self.mates.get(p.ref, ())) if q.placed]
        if near and not (p.anchor and p.anchor[0].placed):
            return sum(x for x, _ in near) / len(near), sum(y for _, y in near) / len(near)
        return super().target(p)

    def rotations(self, p):
        return [self.turned[p.ref]] if p.ref in self.turned else super().rotations(p)

    def _edge_rot(self, p, edge):
        return self.turned.get(p.ref, None) if p.ref in self.turned else super()._edge_rot(p, edge)

    def legal(self, p, x, y, rot, side=None):
        if rot != self.turned.get(p.ref, rot) or not super().legal(p, x, y, rot, side):
            return False
        if p.ref in self.regions or self.polys:
            r = p.rect(x, y, rot, side)
            reg = self.regions.get(p.ref)
            if reg is not None and not _inside(r, reg):
                return False
            for bb, poly, on in self.polys:
                if _blocks(on, p, side) and _overlap(r, bb) and _rect_hits_poly(r, poly):
                    return False
        return True

    def edge_pose(self, p, e, frac) -> tuple[float, float, int]:
        """(x, y, rotation) of connector p on board edge e, facing out, frac (0..1) of the way along it."""
        b, g = self.box, self.grid
        rot = self._edge_rot(p, e)
        r = p.rect(0, 0, rot)
        if e in ("left", "right"):
            x = math.ceil((b[0] - r[0]) / g) * g if e == "left" else math.floor((b[2] - r[2]) / g) * g
            y = P.snap(b[1] - r[1] + frac * max(b[3] - b[1] - (r[3] - r[1]), 0), g)
        else:
            x = P.snap(b[0] - r[0] + frac * max(b[2] - b[0] - (r[2] - r[0]), 0), g)
            y = math.ceil((b[1] - r[1]) / g) * g if e == "top" else math.floor((b[3] - r[3]) / g) * g
        if p.edge_hint:         # the footprint's "PCB Edge" marker goes on the real board edge
            hx, hy = p.ltf(p.edge_hint[0], p.edge_hint[1], rot)
            ob = self.ol["bbox"]
            if e in ("left", "right"):
                x = (ob[0] if e == "left" else ob[2]) - hx
            else:
                y = (ob[1] if e == "top" else ob[3]) - hy
        return round(x, 4), round(y, 4), rot


def _blocks(on, p, side=None) -> bool:
    """Whether a keep-out of board side `on` (None: both) concerns p, standing on `side`."""
    return on is None or p.both or bool(p.through()) or on == (side or p.side)


def _region_feasible(p, region, box, rects, polys, grid) -> bool:
    """Some grid position puts p's courtyard inside region and the board, clear of every keep-out
    (other parts ignored)."""
    lo = (max(region[0], box[0]), max(region[1], box[1]), min(region[2], box[2]), min(region[3], box[3]))
    for rot in ([0] if len(p.pads) <= 1 else [0, 90, 180, 270]):
        r0 = p.rect(0, 0, rot)
        xa, xb = lo[0] - r0[0], lo[2] - r0[2]
        ya, yb = lo[1] - r0[1], lo[3] - r0[3]
        if xb < xa - TOL or yb < ya - TOL:
            continue
        xs = [round(k * grid, 4) for k in range(math.ceil((xa - TOL) / grid), math.floor((xb + TOL) / grid) + 1)]
        ys = [round(k * grid, 4) for k in range(math.ceil((ya - TOL) / grid), math.floor((yb + TOL) / grid) + 1)]
        for x in xs:
            for y in ys:
                r = (x + r0[0], y + r0[1], x + r0[2], y + r0[3])
                if any(_overlap(r, k) for k in rects):
                    continue
                if any(_overlap(r, bb) and _rect_hits_poly(r, poly) for bb, poly, _ in polys):
                    continue
                return True
    return False


# ----------------------------------------------------------------------------- annealing
def _ring_len(pts) -> float:
    return sum(math.hypot(pts[k][0] - pts[k - 1][0], pts[k][1] - pts[k - 1][1]) for k in range(len(pts)))


def _rect_gap(a, b) -> float:
    dx = max(0.0, max(a[0], b[0]) - min(a[2], b[2]))
    dy = max(0.0, max(a[1], b[1]) - min(a[3], b[3]))
    return math.hypot(dx, dy)


def _same_pad(p, q):
    """(chip, pad) that p serves when it serves what q does, the same part in another set of parts; what it serves now where their chips differ."""
    if not p.anchor or not q.anchor or p.anchor[0].ref != q.anchor[0].ref:
        return p.anchor
    return p.anchor[0], next(own for own, pad in zip(p.anchor[0].pads, q.anchor[0].pads) if pad is q.anchor[1])


def _pad_index(p, pad):
    return next((i for i, pd in enumerate(p.pads) if pd is pad), None)


def _noise_pairs(pl) -> list[tuple[str, str]]:
    """(noisy, quiet) part pairs that must keep rules['noise_clearance_mm'] apart: each power stage's
    inductor and catch diode x every crystal and crystal load cap."""
    noisy = []
    for st in pl.stages:
        noisy.append(st["inductor"].ref)
        if st["diode"]:
            noisy.append(st["diode"][0].ref)
    quiet = [p.ref for p in pl.parts if p.role in ("crystal", "xtal_cap")]
    return [(a, b) for a in noisy for b in quiet]


class Annealer:
    def __init__(self, pl: ConstrainedPlacer, cons: dict, rng: random.Random):
        self.pl, self.cons, self.rng = pl, cons, rng
        self.rules = pl.rules
        self.g = pl.grid
        self.box = pl.box
        self.by = pl.by_ref
        self.mov = sorted([p for p in pl.parts if not p.fixed and p.placed and not p.ref.startswith("#")
                           and not p.antenna and not getattr(p, "p_unplaced", False)], key=lambda p: p.ref)
        self.edge = {p.ref: getattr(p, "edge", None) for p in self.mov}
        self.pp = {p.ref: [p.pad_pos(pd) for pd in p.pads] for p in pl.parts}
        nets = {}
        for p in pl.parts:
            for i, pd in enumerate(p.pads):
                n = pd.get("net")
                if n and not n.startswith("unconnected-"):
                    nets.setdefault(n, []).append((p.ref, i))
        self.nets = nets
        self.pnets = {p.ref: sorted({pd["net"] for pd in p.pads if pd.get("net") in nets}) for p in pl.parts}
        self.net_w = {st["sw_net"]: self.rules["sw_weight"] for st in pl.stages}
        if pl.tech:             # poured: its pads need no wires
            self.net_w.update({n: self.rules["ground_wire_weight"] for n in nets if P.is_ground(n)})
        # each crystal with its capacitors, and the nets that have business there
        self.quiet_of, self.calm = {}, []
        for x in pl.parts if self.rules["quiet_weight"] > 0 else ():
            if x.role == "crystal" and x.placed:
                own = [x] + [p for p in pl.parts if p.role == "xtal_cap" and p.anchor and p.anchor[0] is x and p.placed]
                self.calm.append((own, {n for p in own for n in p.nets}))
                self.quiet_of.update({p.ref: True for p in own})
        self.crossable = {n for n in nets if not P.is_ground(n)} if self.rules["cross_weight"] > 0 else set()
        self.tiles = TR.Tiles(pl.ol, pl.tech or B.TECH, self.rules) if self.rules["track_weight"] > 0 else None
        self.jam, self.jammed, self.asks = 0.0, False, {}
        self.even = SP.Even(pl.ol, pl.parts, self.rules) if self.rules["even_weight"] > 0 else None
        self.pairs = PR.Pairs([p for p in pl.parts if p.placed], nets, pl.facts.get("pairs") or ())
        self._measure_nets()
        for p in pl.parts:
            pl.placed_rects.setdefault(p.ref, p.rect())
        self.soft_refs = set()
        for grp in cons["together"]:
            self.soft_refs |= set(grp)
        for a, b, _ in cons["apart"]:
            self.soft_refs |= {a, b}
        self.soft_refs |= set(cons["hot"])
        self.soft_on = True
        # decoupling / crystal load caps stay as close to the pin they serve as greedy put them
        # (+1 mm, at least 3 mm): a soft leash, so the IC can still move and its caps follow. A cap
        # named in a together / apart / hot constraint follows that instead (while soft_on).
        self.leash = []
        for p in self.mov:
            if p.role in ("decap", "xtal_cap") and p.anchor and not (pl.blocks and p.ref in pl.blocks.refs):
                q, qp = p.anchor
                qi = next((i for i, pd in enumerate(q.pads) if pd is qp), None)
                pi = next((i for i, pd in enumerate(p.pads) if pd.get("net") and pd.get("net") == qp.get("net")), None)
                if qi is None or pi is None:
                    continue
                (ax, ay), (bx, by) = self.pp[p.ref][pi], self.pp[q.ref][qi]
                cap = pl.most.get(p.ref) or P.decap_limit(p, self.rules) if p.role == "decap" else self.rules["xtal_cap_max_mm"]
                # the rule's limit, tighter where greedy already did better (never looser than the rule)
                self.leash.append((p.ref, pi, q.ref, qi, min(cap, max(1.5, math.hypot(ax - bx, ay - by) + 1.0)),
                                   p.ref in self.soft_refs))
        # layout principles, always on (both chains; not subject to the soft-chain guard)
        self.loops = []     # per power stage: the hot loop as [(ref, pad index)], closed
        for st in pl.stages:
            ring = [(q.ref, _pad_index(q, pd)) for q, pd in st["ring"]]
            if all(i is not None for _, i in ring):
                self.loops.append(ring)
        # hard limits (place_limits.py): a move may never raise their total excess
        self.limits, self.limits_of = pl.limits, pl.limits_of
        # rigid groups the annealer can shift as one: each power stage, the MCU with its crystal + caps
        movable = {p.ref for p in self.mov}
        groups = []
        for st in pl.stages:
            groups.append([st["regulator"].ref] + [q.ref for q in st.get("members", [])])
        if pl.two or pl.blocks:           # and each other chip with its own caps: no cap can leave a tight spot alone
            of = {}
            for q in pl.parts:
                if q.role == "decap" and q.anchor and q.anchor[0] is not pl.mcu:
                    of.setdefault(q.anchor[0].ref, []).append(q.ref)
            staged = {g[0]: g for g in groups}
            for ref, caps in of.items():
                if ref in staged:
                    staged[ref] += caps
                else:
                    groups.append([ref] + caps)
        for x in pl.parts:   # a crystal with its load caps
            if x.role == "crystal":
                groups.append([x.ref] + [p.ref for p in pl.parts if p.role == "xtal_cap" and p.anchor and p.anchor[0] is x])
        if pl.mcu is not None:
            groups.append([pl.mcu.ref] + [p.ref for p in pl.parts if p.anchor and (
                p.anchor[0] is pl.mcu or (p.role == "xtal_cap" and p.anchor[0].anchor and p.anchor[0].anchor[0] is pl.mcu))])
        self.groups = [[self.by[r] for r in g] for g in groups
                       if len(g) > 1 and all(r in movable and not self.edge.get(r) for r in g)]

        self.blocks: dict = {}  # chip -> whether its capacitors' best places are proven to be the best where it stands
        self.capped = []        # chips whose capacitors are laid out as a block, and the capacitors
        if pl.blocks:
            self.capped = [(self.by[r], caps) for r, caps in sorted(pl.blocks.of.items()) if self.by[r].placed and all(c.placed and not c.fixed for c in caps)]
        inside = {c.ref for _, caps in self.capped for c in caps}
        with_caps = {q.ref for q, _ in self.capped}
        self.single = [p for p in self.mov if p.ref not in inside]      # what a move picks one of: a chip then takes its block along
        self.block_of = {q.ref: caps for q, caps in self.capped}
        self.pen_refs = inside | with_caps | set(self.soft_refs) | {t[0] for t in self.leash} | {t[2] for t in self.leash} | \
            {r for ring in self.loops for r, _ in ring} | set(self.limits_of)
        self.lw, self.strict = self.rules["limit_weight"], True
        self.trial = False      # a short run, to see which start is worth a long one,
        self.warm = False       # ... and one that goes on from such a run: it starts cooler
        self.pen = self.penalty()
        self.tight, self.crowd = pl.room.around(pl.parts)       # least gaps broken (mm), cost of the room missed
        self.vias = pl.vias
        self.vias.measure()
        # similar-sized partners for swaps (free-moving parts only)
        free = [p for p in self.single if not self.edge[p.ref] and p.ref not in self.block_of]
        self.partners = {}
        for p in free:
            ap = p.area()
            self.partners[p.ref] = [q for q in free if q is not p and min(ap, q.area()) >= self.rules["swap_area_ratio"] * max(ap, q.area())]
        self.hoppers = [p for p in self.mov if self.edge[p.ref]]
        # an upright pin header takes its plug from above, so it may stand either way round; a terminal block may not
        self.turns = {p.ref: self.pl.either_way(p) and re.search(r"Pin(Header|Socket).*Vertical", p.fpid) is not None
                      for p in self.mov}
        self.hop_rate = self.rules["edge_hop_share"] * len(self.hoppers) / max(len(self.mov), 1)
        bw, bh = self.box[2] - self.box[0], self.box[3] - self.box[1]
        self.cell = math.sqrt(bw * bh / max(len(pl.parts), 1))       # the side of the square each part would have if the area were dealt out evenly
        self.rmax = self.rules["move_radius_ratio"] * max(bw, bh)

    # ---- cost
    def _net(self, n) -> tuple[float, list]:
        """A net's weighted wiring length and its wires."""
        pp = self.pp
        if self.net_w.get(n) == 0:
            return 0.0, []
        length, wires = _mst_edges([pp[r][i] for r, i in self.nets[n]])
        if self.pl.two and n in self.crossable:
            by = self.by
            if len({by[r].side for r, _ in self.nets[n] if not by[r].through()}) > 1:
                length += self.rules["side_change_mm"]
        return self.net_w.get(n, 1.0) * length, wires

    def _cross(self, nets, wires) -> int:
        """Crossings between the wires given for nets and those of every other net, and among nets themselves."""
        nets = [n for n in nets if n in self.crossable]
        rest = [e for n, es in self.wires.items() if n in self.crossable and n not in wires for e in es]
        total = 0
        for k, n in enumerate(nets):
            total += _crossings(wires[n], rest)
            for m in nets[k + 1:]:
                total += _crossings(wires[n], wires[m])
        return total

    def _measure_nets(self):
        """Every net's length and wires, and the whole board's crossings, from the parts as they stand."""
        got = {n: self._net(n) for n in self.nets}
        self.nl = {n: v[0] for n, v in got.items()}
        self.wires = {n: v[1] for n, v in got.items()}
        self.crossed = self._cross(sorted(self.nets), self.wires)
        self.rats = sum(self.nl.values()) + self.rules["cross_weight"] * self.crossed
        self.noisy = self._noisy(self.wires)
        self.unequal = self.pairs.cost(self.pp, self.nl)
        self._measure_tiles()

    def _noisy(self, wires) -> float:
        """How many mm of these nets' wires cross the ground of a crystal they don't belong to."""
        tot = 0.0
        for own, nets in self.calm:
            r = [p.solid_rect() for p in own]
            box = min(b[0] for b in r), min(b[1] for b in r), max(b[2] for b in r), max(b[3] for b in r)
            tot += sum(_inside_mm(es, box) for n, es in wires.items() if n not in nets and n in self.crossable)
        return tot

    def _measure_tiles(self):
        """What each tile has room for with the pads where they stand, and what the nets ask of it; self.jam is what is over."""
        if not self.tiles:
            return
        wires = {n: es for n, es in self.wires.items() if n in self.crossable or not P.is_ground(n)}
        t = self.tiles.measure([p for p in self.pl.parts if p.placed], [e for es in wires.values() for e in es])
        self.jammed = bool((t.full() > 0.7 * t.most).any())        # else no single move fills one: not looked at until the next time
        self.asks = {n: t.trace(es) for n, es in wires.items()} if self.jammed else {}
        self.asked, self.can = t.asked.tolist(), (t.most * t.there).tolist()
        self.jam = t.over() if self.jammed else 0.0

    def _jam_by(self, new_wires) -> tuple[float, dict, dict]:
        """(mm more, or less, that find no room with these nets' wires, each net's new tiles, what each tile is asked for then)."""
        asks, more = {}, {}
        for n, es in new_wires.items():
            if n in self.asks:
                asks[n] = self.tiles.trace(es)
                for at, mm in asks[n].items():
                    more[at] = more.get(at, 0.0) + mm
                for at, mm in self.asks[n].items():
                    more[at] = more.get(at, 0.0) - mm
        off, now = 0.0, {}
        for (i, j), mm in more.items():
            was, can = self.asked[i][j], self.can[i][j]
            now[i, j] = was + mm
            off += max(0.0, was + mm - can) - max(0.0, was - can)
        return off, asks, now

    def penalty(self) -> float:
        c = self.cons
        pen = 0.0
        pp = self.pp
        soft = self.soft_on and self.soft_refs
        for a, ai, b, bi, lim, exempt in self.leash:
            if exempt and soft:
                continue
            (ax, ay), (bx, by) = pp[a][ai], pp[b][bi]
            pen += self.rules["leash_weight"] * max(0.0, math.hypot(ax - bx, ay - by) - lim)
        if self.capped:
            pen += sum(self.pl.blocks.off(c) for _, caps in self.capped for c in caps) + D.SHARED * self.pl.blocks.unserved()
        pen += self.principles()
        if not self.soft_refs or not self.soft_on:
            return pen
        rects = self.pl.placed_rects
        cen = {r: _centre(self.by[r], rects) for r in self.soft_refs}
        for grp in c["together"]:
            pts = [cen[r] for r in grp]
            mx = sum(x for x, _ in pts) / len(pts)
            my = sum(y for _, y in pts) / len(pts)
            spread = max(math.hypot(a[0] - b[0], a[1] - b[1]) for i, a in enumerate(pts) for b in pts[i + 1:])
            pen += self.rules["together_weight"] * (spread + 0.5 * sum(math.hypot(x - mx, y - my) for x, y in pts) / len(pts))
        for a, b, d in c["apart"]:
            (ax, ay), (bx, by) = cen[a], cen[b]
            pen += self.rules["apart_weight"] * max(0.0, d - math.hypot(ax - bx, ay - by))
        hot, s = c["hot"], c["hot_spacing"]
        for i, a in enumerate(hot):
            for b in hot[i + 1:]:
                (ax, ay), (bx, by) = cen[a], cen[b]
                pen += self.rules["hot_weight"] * max(0.0, s - math.hypot(ax - bx, ay - by))
        return pen

    def _excess(self, lims) -> float:
        pp, rects = self.pp, self.pl.placed_rects
        return sum(L.limit_excess(l, lambda r, i: pp[r][i], lambda r: rects[r], self.pl.apart_mm(l)) for l in lims)

    def principles(self) -> float:
        pp, r = self.pp, self.rules
        pen = self.lw * self._excess(self.limits)
        for ring in self.loops:
            pen += r["loop_weight"] * _ring_len([pp[ref][i] for ref, i in ring])
        return pen

    def cost(self) -> float:
        return self.rats + self.unequal + self.pen + self.crowd + self.rules["quiet_weight"] * self.noisy + (self.even.cost if self.even else 0.0) + self.rules["track_weight"] * self.jam + self.lw * (self.tight + V.LOST_MM * self.vias.lost) + self.vias.cost

    # ---- moves
    def _set(self, p, x, y, rot, side=None):
        p.x, p.y, p.rot, p.side = x, y, rot, side or p.side
        self.pp[p.ref] = [p.pad_pos(pd) for pd in p.pads]
        self.pl.placed_rects[p.ref] = p.rect()

    def _legal(self, changes) -> bool:
        pl = self.pl
        if len(changes) == 1:
            return pl.legal(*changes[0])
        old = [(p, p.x, p.y, p.rot, p.side, pl.placed_rects.pop(p.ref)) for p, *_ in changes]
        ok = True
        for p, x, y, rot, *side in changes:
            if not pl.legal(p, x, y, rot, *side):
                ok = False
                break
            p.x, p.y, p.rot, p.side = x, y, rot, side[0] if side else p.side
            pl.placed_rects[p.ref] = p.rect()
        for p, x, y, rot, side, r in old:
            p.x, p.y, p.rot, p.side = x, y, rot, side
            pl.placed_rects[p.ref] = r
        return ok

    def attempt(self, changes, temp, serve=None, worth=0.0) -> bool | None:
        """Try a move: None if illegal, else whether it was accepted (temp=0: improvements only). worth: what else it brings, in mm of wiring."""
        if not self._legal(changes):
            return None
        old = [(p, p.x, p.y, p.rot, p.side) for p, *_ in changes]
        lims = list({id(l): l for p, *_ in changes for l in self.limits_of.get(p.ref, ())}.values())
        ex0 = self._excess(lims) if lims else 0.0
        moved = [c[0] for c in changes]
        tight0, crowd0 = self.pl.room.around(moved)
        nets = sorted({n for p, *_ in changes for n in self.pnets[p.ref]})
        old_nl = {n: self.nl[n] for n in nets}
        old_pen = self.pen
        stirs = bool(self.calm) and any(p.ref in self.quiet_of for p in moved)
        noisy0 = self.noisy if stirs else self._noisy({n: self.wires[n] for n in nets}) if self.calm else 0.0
        for c in changes:
            self._set(*c)
        if serve:
            serve = self._serve(serve)      # from here on what they served before
            lims = list({id(l): l for p, *_ in changes for l in self.limits_of.get(p.ref, ())}.values())
        tight, crowd = self.pl.room.around(moved)
        shut = self.vias.by(moved)
        d_lost, d_vias = self.vias.change(shut)
        d_lost *= V.LOST_MM
        if self.strict and tight - tight0 + d_lost + (self._excess(lims) - ex0 if lims else 0.0) > 1e-9:   # the limits are kept worse than before: not a legal move
            for c in old:
                self._set(*c)
            if serve:
                self._serve(serve)
            return None
        new = {n: self._net(n) for n in nets}
        new_nl = {n: v[0] for n, v in new.items()}
        d_rats = sum(new_nl[n] - old_nl[n] for n in nets)
        moved_soft = any(p.ref in self.pen_refs for p, *_ in changes)
        new_pen = self.penalty() if moved_soft else old_pen
        new_wires, d_cross = {n: v[1] for n, v in new.items()}, 0
        if self.crossable:
            d_cross = self._cross(nets, new_wires) - self._cross(nets, {n: self.wires[n] for n in nets})
            d_rats += self.rules["cross_weight"] * d_cross
        d_jam, asks, now = self._jam_by(new_wires) if self.jammed else (0.0, {}, {})
        d_noisy = (self._noisy({**self.wires, **new_wires} if stirs else new_wires) - noisy0) if self.calm else 0.0
        unequal = self.pairs.cost(self.pp, {**self.nl, **new_nl}) if self.pairs.touched(nets) else self.unequal
        d_even, filled = self.even.by(old, moved) if self.even else (0.0, None)
        delta = self.rules["quiet_weight"] * d_noisy + d_even + d_rats + unequal - self.unequal + new_pen - old_pen + crowd - crowd0 + self.lw * (tight - tight0 + d_lost) + d_vias + self.rules["track_weight"] * d_jam - worth
        if delta <= -1e-9 or (temp > 0 and (delta <= 0 or self.rng.random() < math.exp(-delta / temp))):
            self.nl.update(new_nl)
            self.wires.update(new_wires)
            self.crossed += d_cross
            self.rats += d_rats
            self.noisy += d_noisy
            self.unequal = unequal
            if filled:
                self.even.keep(filled, d_even)
            if self.jammed:
                self.jam += d_jam
                self.asks.update(asks)
                for (i, j), mm in now.items():
                    self.asked[i][j] = mm
            self.pen = new_pen
            self.tight += tight - tight0
            self.vias.keep(shut)
            self.crowd += crowd - crowd0
            return True
        for c in old:
            self._set(*c)
        if serve:
            self._serve(serve)
        return False

    def hop(self, p, temp) -> bool | None:
        """Try a connector on another board edge, facing out of it, anywhere along it (as attempt)."""
        was = self.edge[p.ref], p.overhang
        e = self.rng.choice([x for x in ("left", "right", "top", "bottom") if x != was[0]])
        x, y, rot = self.pl.edge_pose(p, e, self.rng.random())
        self.edge[p.ref] = e
        p.overhang = e if p.edge_hint else None
        if self.turns[p.ref] and self.rng.random() < 0.5:
            x, y, rot = self._turned_round(p, x, y, rot)
        ok = self.attempt([(p, x, y, rot)], temp)
        if not ok:
            self.edge[p.ref], p.overhang = was
        return ok

    def step(self, frac, temp) -> bool | None:
        """One random move, tried at this temperature. Nothing but capacitors to move: laying their block out again does that (_chain)."""
        if not self.single:
            return None
        if self.hoppers and self.rng.random() < self.hop_rate:
            return self.hop(self.rng.choice(self.hoppers), temp)
        return self.attempt(self.propose(frac), temp)

    def _turned_round(self, p, x, y, rot):
        """(x, y, rotation) of a header standing the other way round in the same place."""
        r, back = p.rect(x, y, rot), (int(round(rot)) + 180) % 360
        r0 = p.rect(0, 0, back)
        return round(r[0] - r0[0], 4), round(r[1] - r0[1], 4), back

    def _snap(self, v):
        return P.snap(v, self.g)

    def _at_centre(self, p, cx, cy, rot, side=None):
        r0 = p.rect(0, 0, rot, side)
        return self._snap(cx - (r0[0] + r0[2]) / 2), self._snap(cy - (r0[1] + r0[3]) / 2)

    def propose(self, frac):
        rng, g, b = self.rng, self.g, self.box
        p = self.single[rng.randrange(len(self.single))]
        rot = int(round(p.rot)) % 360
        radius = max(g, self.rmax * (1.0 - frac) ** 2)
        k = max(1, int(radius / g))
        e = self.edge[p.ref]
        if e and self.turns[p.ref] and rng.random() < self.rules["edge_turn_share"]:
            return [(p, *self._turned_round(p, p.x, p.y, p.rot))]
        if e:  # an edge connector slides along its edge
            d = rng.randint(-k, k) * g or g * rng.choice((-1, 1))
            if e in ("left", "right"):
                return [(p, p.x, round(p.y + d, 4), p.rot)]
            return [(p, round(p.x + d, 4), p.y, p.rot)]
        if self.groups and rng.random() < self.rules["group_move_share"]:   # shift a whole cluster: its tight layout survives
            grp = self.groups[rng.randrange(len(self.groups))]
            if rng.random() < self.rules["group_turn_share"]:   # turn it about its chip, a quarter or a half
                turn, (cx, cy) = rng.choice((90, 180, 270)), (grp[0].x, grp[0].y)
                out = []
                for q in grp:
                    dx, dy = P.tf(q.x - cx, q.y - cy, turn)
                    out.append((q, round(cx + dx, 4), round(cy + dy, 4), (q.rot + turn) % 360))
                return out
            dx, dy = rng.randint(-k, k) * g, rng.randint(-k, k) * g
            if dx == 0 and dy == 0:
                dx = g * rng.choice((-1, 1))
            return [(q, round(q.x + dx, 4), round(q.y + dy, 4), q.rot) for q in grp]
        u = rng.random()
        sw_, rt_, rl_ = self.rules["swap_share"], self.rules["rotate_share"], self.rules["relocate_share"]
        if p.ref in self.block_of and u < sw_ + rt_ + rl_:      # a chip with its capacitors turns, or goes elsewhere, whole
            turn, (dx, dy) = rng.choice((90, 180, 270)), (0.0, 0.0)
            if u >= sw_ + rt_:
                turn = rng.choice((0, 90, 180, 270))
                dx, dy = self._snap(rng.uniform(b[0], b[2]) - p.x), self._snap(rng.uniform(b[1], b[3]) - p.y)
            out = []
            for q in [p, *self.block_of[p.ref]]:
                ax, ay = P.tf(q.x - p.x, q.y - p.y, turn)
                out.append((q, round(p.x + ax + dx, 4), round(p.y + ay + dy, 4), (q.rot + turn) % 360))
            return out
        if u < sw_ and self.partners.get(p.ref):
            q = self.partners[p.ref][rng.randrange(len(self.partners[p.ref]))]
            if p.side != q.side and not (q.side in self.pl.sides_of(p) and p.side in self.pl.sides_of(q)):
                return [(p, p.x, p.y, p.rot)]
            (ax, ay), (bx, by) = _centre(p, self.pl.placed_rects), _centre(q, self.pl.placed_rects)
            pa = self._at_centre(p, bx, by, rot, q.side)
            qb = self._at_centre(q, ax, ay, int(round(q.rot)) % 360, p.side)
            return [(p, *pa, rot, q.side), (q, *qb, q.rot, p.side)]
        if u < sw_ + rt_ and len(p.pads) > 1:
            nrot = rng.choice([r for r in (0, 90, 180, 270) if r != rot])
            cx, cy = _centre(p, self.pl.placed_rects)
            x, y = self._at_centre(p, cx, cy, nrot)
            return [(p, x, y, nrot)]
        if u < sw_ + rt_ + rl_:
            nrot = rng.choice([0, 90, 180, 270]) if len(p.pads) > 1 else rot
            on = self.pl.sides_of(p)
            to = rng.choice(on) if len(on) > 1 else p.side      # no draw for one: a one-sided run keeps its numbers
            x, y = self._at_centre(p, rng.uniform(b[0], b[2]), rng.uniform(b[1], b[3]), nrot, to)
            return [(p, x, y, nrot, to)]
        dx, dy = rng.randint(-k, k) * g, rng.randint(-k, k) * g
        if dx == 0 and dy == 0:
            dx = g * rng.choice((-1, 1))
        return [(q, round(q.x + dx, 4), round(q.y + dy, 4), q.rot) for q in [p, *self.block_of.get(p.ref, ())]]

    def relay(self, q, temp=0.0, last=False) -> bool | None:
        """Lay chip q's block out again for where the chip and its neighbours stand now; kept as any other move is."""
        caps, rects = self.block_of[q.ref], self.pl.placed_rects
        was = [(c, rects.pop(c.ref)) for c in caps]
        for c in caps:
            c.placed = False
        got = self.pl.blocks.solve(q, 2 if last else 1)
        for c, r in was:
            c.placed, rects[c.ref] = True, r
        if not got:
            self.pl.blocks.exact = False
            return None
        return self.attempt([t[:5] for t in got], temp, {t[0].ref: t[5] for t in got})

    def _serve(self, serve):
        return {r: self.pl.serve(self.by[r], pad) for r, pad in serve.items()}

    def _state(self):
        return {p.ref: (p.x, p.y, p.rot, p.side, self.edge[p.ref], p.overhang, p.anchor) for p in self.mov}

    def _restore(self, st):
        for p in self.mov:
            x, y, rot, side, self.edge[p.ref], p.overhang, anchor = st[p.ref]
            self._set(p, x, y, rot, side)
            if anchor is not p.anchor and anchor and p.ref in self.pl.blocks.refs:
                self.pl.serve(p, anchor[1])
        self._measure_nets()
        self.pen = self.penalty()
        self.tight, self.crowd = self.pl.room.around(self.pl.parts)
        self.vias.measure()
        if self.even:
            self.even.measure(self.pl.parts)

    def polish(self, passes=4):
        g = self.g
        for _ in range(passes):
            improved = False
            for p in self.mov:
                e = self.edge[p.ref]
                steps = [(s * g, 0) for s in (1, -1, 2, -2)] if e in ("top", "bottom") else \
                    [(0, s * g) for s in (1, -1, 2, -2)] if e else \
                    [(dx * g, dy * g) for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1), (2, 0), (-2, 0), (0, 2), (0, -2),
                                                     (1, 1), (1, -1), (-1, 1), (-1, -1))]
                for dx, dy in steps:
                    if self.attempt([(p, round(p.x + dx, 4), round(p.y + dy, 4), p.rot)], 0):
                        improved = True
                if not e and len(p.pads) > 1:
                    for nrot in (0, 90, 180, 270):
                        if nrot != int(round(p.rot)) % 360:
                            cx, cy = _centre(p, self.pl.placed_rects)
                            x, y = self._at_centre(p, cx, cy, nrot)
                            if self.attempt([(p, x, y, nrot)], 0):
                                improved = True
            if not improved:
                break

    def missed(self) -> float:
        """mm of the limits missed, all together; a supply pin without its capacitor as so many too."""
        return self._excess(self.limits) + self.tight + V.LOST_MM * self.vias.lost + (D.SHARED / self.rules["limit_weight"] * self.pl.blocks.unserved() if self.pl.blocks else 0.0)

    def rank(self) -> tuple[float, float]:
        """What the better of two layouts has less of: limits missed, then cost."""
        return round(self.missed(), 2), self.cost()

    def _find_limits(self, iters: int, local: bool = False):
        """From a layout that misses limits, one that misses fewer: moves may break one on the way (at limit_weight_loose), half of
        them are of the parts that miss one, and as many as half of the rest of what stands round those. local: small moves, for
        a layout that is good but for these. Takes over the best it saw only if that is better than the start."""
        if not self.single:
            return
        start = best = self._state()
        least = was = self.missed(), self.cost()
        self.strict, self.lw = False, self.rules["limit_weight_loose"]
        self._restore(start)
        t0, whole = self.rules["loose_mm"] * self.lw, self.single
        for i in range(iters):
            frac = i / iters
            if i % 200 == 0:
                off = {r for lim in self.limits if self._excess([lim]) > 1e-6 for r in L.limit_refs(lim)} | self.pl.room.misses(self.pl.parts) | self.vias.misses()
                torn = [p for p in whole if p.ref in off]
                boxes = [self.by[r].rect() for r in off]
                round_ = [p for p in whole if p.ref not in off and any(_rect_gap(p.rect(), b) < self.cell for b in boxes)] or whole
            u = self.rng.random()
            self.single = torn if torn and u < 0.5 else round_ if u < 0.75 or local else whole
            if self.attempt(self.propose(0.6 + 0.4 * frac if local else frac), t0 * 0.01 ** frac):
                got = self.missed(), self.cost()
                if got < least:
                    least, best = got, self._state()
                    if least[0] < 1e-6 and frac > 0.5:
                        break
        self.single, self.strict, self.lw = whole, True, self.rules["limit_weight"]
        self._restore(best if least[0] < was[0] - 1e-6 else start)

    def line_up(self, passes=3) -> int:
        """Small parts into rows: a part whose middle is a little off the middle of a neighbour is moved level with it, where that costs
        less wire than one step of the grid, which is as near as a place is chosen anyway, and keeps every limit as well. A little: less
        than half its own width. Returns how many moved."""
        moved = 0
        small = [p for p in self.mov if len(p.pads) == 2 and not self.edge[p.ref]]
        reach = self.cell
        for _ in range(passes):
            was = moved
            for p in small:
                r = p.rect()
                x, y, off = (r[0] + r[2]) / 2, (r[1] + r[3]) / 2, min(r[2] - r[0], r[3] - r[1]) / 2
                near = sorted((math.hypot(a - x, b - y), a - x, b - y) for q in small if q is not p and q.side == p.side and (q.rot - p.rot) % 90 < 1
                              for s in (q.rect(),) for a, b in (((s[0] + s[2]) / 2, (s[1] + s[3]) / 2),) if abs(a - x) < reach + off and abs(b - y) < reach + off)
                if not near or any(min(abs(a), abs(b)) < 1e-3 for _, a, b in near):       # level with one already
                    continue
                for _, a, b in near:
                    dx, dy = (a, 0.0) if abs(a) < abs(b) else (0.0, b)
                    if abs(dx + dy) < off and self.attempt([(p, round(p.x + dx, 4), round(p.y + dy, 4), p.rot)], 0, worth=self.g):
                        moved += 1
                        break
            if moved == was:
                break
        return moved

    def _draw_in(self, passes=8):
        """Small steps, finer than the grid, for the parts that miss a limit to another: the grid may keep them off it."""
        for _ in range(passes):
            near = [p for p in self.mov if not self.edge[p.ref] and any(self._excess([lim]) > 1e-6 for lim in self.limits_of.get(p.ref, ()))]
            moved = [self.attempt([(p, round(p.x + a * d, 4), round(p.y + b * d, 4), p.rot)], 0)
                     for p in near for d in (0.2, 0.1, 0.05) for a, b in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1))]
            if not any(moved):
                break

    def _chain(self, iters: int) -> dict:
        """One annealing run from the current state; ends in its best state (polished), returned."""
        start, R = self._state(), self.rules
        # start temperature: half the mean uphill step of a few probes (each probe undone)
        ups = []
        for _ in range(40):
            before = self.cost()
            if self.step(0.0, 1e12):
                if self.cost() > before:
                    ups.append(self.cost() - before)
                self._restore(start)
        t0 = R["temp_start_ratio"] * (sum(ups) / len(ups)) if ups else 1.0
        if self.warm:
            t0 *= R["reheat_ratio"]
        t_end = t0 * R["temp_end_ratio"]
        best, best_cost = start, self.cost()
        torn = []
        every = max(1, iters // (R["block_turns"] * len(self.capped))) if self.capped else iters + 1
        for i in range(iters):
            frac = i / iters
            if i % 1000 == 999:
                self._measure_tiles()
                torn = [q for q, caps in self.capped if self.pl.blocks.missed(caps)]
            now = t0 * (t_end / t0) ** frac
            if torn and i % 100 == 99:      # a block that misses a limit gets its turn sooner: what stood in its way may have moved
                self.relay(torn.pop(), now)
            if i % every == every - 1:
                self.relay(self.capped[i // every % len(self.capped)][0], now)
            if self.step(frac, now):
                c = self.cost()
                if c < best_cost - 1e-9:
                    best, best_cost = self._state(), c
        self._restore(best)
        self.polish()
        off = [self.missed()]
        for k in range(1 if self.trial else R["limits_rounds"]):
            if off[-1] < 1e-6 or k > 1 and off[-1] > 0.8 * off[-3]:        # all kept, or two rounds that gained little
                break
            self._find_limits(int(min(iters * R["limits_share"], R["limits_tries"])), local=k % 2 == 0)
            off.append(self.missed())
        if self.capped:
            done = [(q.ref, self.relay(q, last=True), self.pl.blocks.exact) for q, _ in self.capped]
            self.blocks = {ref: exact for ref, _, exact in done}
        self.polish()
        self._draw_in()
        if not self.trial:
            self.line_up()
        return self._state()

    def metrics(self):
        """Soft-constraint measures of the current state: (together spreads, apart distances, hot min)."""
        rects = self.pl.placed_rects
        cen = {r: _centre(self.by[r], rects) for r in self.soft_refs}

        def d(a, b):
            return math.hypot(cen[a][0] - cen[b][0], cen[a][1] - cen[b][1])
        c = self.cons
        tog = [max(d(a, b) for i, a in enumerate(g) for b in g[i + 1:]) for g in c["together"]]
        apart = [d(a, b) for a, b, _ in c["apart"]]
        hot = c["hot"]
        hmin = min(d(a, b) for i, a in enumerate(hot) for b in hot[i + 1:]) if len(hot) >= 2 else None
        return tog, apart, hmin

    def run(self, effort: float, blind=None) -> dict:
        """Anneal from the greedy state. Without soft constraints: one chain on the wiring.
        With them: first a wiring-only chain (W), then a chain with the penalties (S); S wins only if its total cost
        is lower AND no soft measure is worse than W's, or further from what was asked than W's - so a soft constraint
        only ever moves the board its way. A distance beyond the one asked for is not held on to: parts that happened
        to stand 19 mm apart where 9 was asked were locked by it. S starts from the greedy state, and again from W where
        that led nowhere. The greedy start is kept unless something beats it.
        blind: the greedy placement that didn't know the wishes. W then starts there, so that what comes out is held
        against the board as it would have been without them."""
        start = self._state()
        bare = start
        if blind and {p.ref for p in self.mov} <= {p.ref for p in blind.parts if p.placed}:
            bare = {p.ref: (q.x, q.y, q.rot, q.side, getattr(q, "edge", None), q.overhang, _same_pad(p, q)) for p in self.mov for q in [blind.by_ref[p.ref]]}
        info = {"iterations": 0, "chains": 0}
        if not self.mov or effort <= 0:
            info["best_cost"] = round(self.cost(), 2)
            return info
        n = len(self.mov)
        R = self.rules
        iters = int(min(R["iterations_max"], effort * (R["iterations_base"] + R["iterations_per_part"] * n)))
        if not self.soft_refs:
            start_cost = self.cost()
            self._chain(iters)
            if self.cost() > start_cost - 1e-9:
                self._restore(start)
            info.update(iterations=iters, chains=1, best_cost=round(self.cost(), 2))
            return info
        # chain W: wiring (+ leash) only
        self.soft_on = False
        self._restore(bare)
        start_w = self.cost()
        w = self._chain(iters)
        if self.cost() > start_w - 1e-9:
            w = bare
            self._restore(w)
        w_tog, w_apart, w_hot = self.metrics()
        c = self.cons
        self.soft_on = True
        self._restore(w)
        w_cost = self.cost()
        # from the greedy start; where that ends no better than W, once more from W itself, which can only improve on it
        used, chains = False, 1
        for begin in (start, w):
            self._restore(begin)
            self._chain(iters)
            chains += 1
            s_tog, s_apart, s_hot = self.metrics()
            ok = (all(a <= b + 1e-6 for a, b in zip(s_tog, w_tog)) and all(a >= min(b, m) - 1e-6 for a, b, (_, _, m) in zip(s_apart, w_apart, c["apart"]))
                  and (s_hot is None or s_hot >= min(w_hot, c["hot_spacing"]) - 1e-6))
            used = ok and self.cost() < w_cost - 1e-9
            if used:
                break
        if not used:
            self._restore(w)
        info.update(iterations=chains * iters, chains=chains, best_cost=round(self.cost(), 2), soft_chain_used=used)
        return info


# ----------------------------------------------------------------------------- report
def report(parts, cons, keepouts, polys, rects=None) -> dict:
    """constraints_report for a placement (parts at their final positions)."""
    rects = rects if rects is not None else {}
    by = {p.ref: p for p in parts}
    ko_bad, reg_bad = [], []
    for p in parts:
        if p.ref.startswith("#") or p.fixed and not getattr(p, "p_unplaced", False):
            continue  # fixed parts are not ours to move (a hole may sit in its own keep-out)
        r = p.rect()
        for k in keepouts:
            if _blocks(k.get("side"), p) and _overlap(r, k["bbox"]):
                ko_bad.append({"ref": p.ref, "keepout": k.get("name") or [round(v, 3) for v in k["bbox"]]})
        for bb, poly, name, on in polys:
            if _blocks(on, p) and _overlap(r, bb) and _rect_hits_poly(r, poly):
                ko_bad.append({"ref": p.ref, "keepout": name})
    for ref, reg in cons["regions"].items():
        if not _inside(by[ref].rect(), reg):
            reg_bad.append({"ref": ref, "region": reg, "courtyard": [round(v, 3) for v in by[ref].rect()]})

    def cen(r):
        return _centre(by[r], rects)

    def dist(a, b):
        (ax, ay), (bx, by_) = cen(a), cen(b)
        return math.hypot(ax - bx, ay - by_)

    together = [{"refs": g, "spread_mm": round(max(dist(a, b) for i, a in enumerate(g) for b in g[i + 1:]), 2)}
                for g in cons["together"]]
    apart = [{"refs": [a, b], "min_mm": d, "distance_mm": round(dist(a, b), 2), "ok": dist(a, b) >= d - 0.01}
             for a, b, d in cons["apart"]]
    hot = cons["hot"]
    hot_min = round(min(dist(a, b) for i, a in enumerate(hot) for b in hot[i + 1:]), 2) if len(hot) >= 2 else None
    return {"hard_ok": not ko_bad and not reg_bad, "keepout_violations": ko_bad, "region_violations": reg_bad,
            "together_spread_mm": together, "apart_distance_mm": apart, "hot_min_distance_mm": hot_min,
            "hot_spacing_mm": cons["hot_spacing"] if hot else None}


def principles_report(snapshot, moves, rules, two: bool = False, hot=(), keepouts=(), unplaced=(), stay=(), apart=()) -> dict:
    """The layout principles measured on the final placement (fresh parts, moves applied): per
    power stage its hot-loop perimeter and switch-node length (MST over the SW-net pads), the
    crystal's worst pad-to-oscillator-pin distance, the worst decap pad-to-pin distance, the
    smallest inductor/diode-to-crystal courtyard gap, the gaps between parts (room), and the rules in force.
    stay: parts that were not to move, like locked ones; apart: pairs the caller wants apart, so neither is there for the other."""
    parts = [P.Part(d) for d in snapshot["footprints"]]
    mv = {m["ref"]: m for m in moves}
    for p in parts:
        if p.ref in mv:
            p.x, p.y, p.rot, p.side = (mv[p.ref][k] for k in ("x", "y", "rot", "side"))
        p.placed = True
        p.fixed = p.fixed or p.ref in stay
        p.avoid |= {r for pair in apart for r in pair[:2] if p.ref in pair[:2] and r != p.ref}
    stages = []
    mcu = P.classify(parts, stages, rules)
    if rules["decap_blocks"] == "on":
        D.pair_up(parts, rules)

    def pos(q, pd):
        return q.pad_pos(pd)

    out = {"rules": dict(rules), "power_stages": [], "crystal_mm": None, "decap_worst_mm": None, "noise_min_mm": None}
    by = {p.ref: p for p in parts}
    tech, facts, bounds = snapshot.get("tech"), snapshot.get("facts"), []
    lims = L.hard_limits(parts, stages, rules, tech, facts, bounds)
    broken = []
    for lim in lims:
        through = rules["side_change_mm"] if two and lim[5] == "max" and by[lim[1]].side != by[lim[3]].side else 0.0
        ex = L.limit_excess(lim, lambda r, i: by[r].pad_pos(by[r].pads[i]), lambda r: by[r].rect(), through)
        if ex > 0.01:
            name, a, _, b, _, kind, v = lim
            broken.append({"rule": name, "parts": L.limit_refs(lim), "limit_mm": v,
                           "kind": "at least" if kind == "gap" else "at most",
                           "off_by_mm": round(ex, 2)})
    out["bounds"] = bounds
    area = SP.free_area(snapshot["outline"], keepouts, two)
    room = SP.Room(parts, stages, rules, area, hot, tech, facts, snapshot["outline"], two)
    out["room"] = room.report()
    if (facts or {}).get("not_known"):
        out["room"]["not_known"] = facts["not_known"]
    nets: dict = {}
    for p in parts:
        for pd in p.pads:
            n = pd.get("net")
            if n and not n.startswith("unconnected-") and not P.is_ground(n):
                nets.setdefault(n, []).append(p.pad_pos(pd))
    out["track_room"] = TR.Tiles(snapshot["outline"], tech or B.TECH, rules).measure(parts, [e for at in nets.values() for e in _mst_edges(at)[1]]).report(parts)
    out["limits_checked"] = len(lims)
    out["limits_broken"] = broken
    named = {(b["part"], b.get("what", "")): b for b in bounds}
    out["limits_missed"] = G.missed([{**b, "bound": next((named[k] for k in ((r, b["rule"]) for r in b["parts"]) if k in named), None)} for b in broken],
                                room, rules, tech or B.TECH, facts or {})
    vias = V.ViaRoom(parts, rules, tech)
    out["limits_checked"] += len(vias.chips)
    out["via_places"] = {ref: {"pads_that_need_one": len(u.want), "places": len(u.useful), "covered": vias.off[ref][1], "pads_without": vias.off[ref][0]}
                         for ref, u in vias.chips.items()}
    out["limits_missed"] += vias.missed()
    out["would_help"] = G.would_help(room, sorted(unplaced), snapshot["outline"], area, two, rules["fill_max_ratio"]) if unplaced or out["limits_missed"] else None
    for st in sorted(stages, key=lambda s_: s_["regulator"].ref):
        loops = []      # through each input cap: the current takes the tightest
        for c in st["cin"]:
            mine = {pd.get("net"): pd for pd in c.pads}
            ring = [(c, mine.get(pd.get("net"))) if q is st["cin"][0] else (q, pd) for q, pd in st["ring"]]
            if all(pd is not None for _, pd in ring):
                loops.append((_ring_len([pos(q, pd) for q, pd in ring]), c.ref))
        loop, cap = min(loops)
        sw = [q.pad_pos(pd) for q in parts for pd in q.pads if pd.get("net") == st["sw_net"]]
        out["power_stages"].append({
            "regulator": st["regulator"].ref, "inductor": st["inductor"].ref,
            "diode": st["diode"][0].ref if st["diode"] else None, "input_cap": cap,
            "loop_mm": round(loop, 2), "sw_mm": round(_mst(sw), 2)})
    xs = [p for p in parts if p.role == "crystal" and p.anchor and p.anchor[0] is mcu]
    if xs:
        worst = 0.0
        for x in xs:
            for pd in x.pads:
                n = pd.get("net")
                if n and not P.is_ground(n):
                    pins = [qp for qp in mcu.pads if qp.get("net") == n]
                    if pins:
                        worst = max(worst, min(math.dist(x.pad_pos(pd), mcu.pad_pos(qp)) for qp in pins))
        out["crystal_mm"] = round(worst, 2)
    dec = []
    for p in parts:
        if p.role == "decap" and p.anchor:
            q, qp = p.anchor
            mine = [pd for pd in p.pads if pd.get("net") == qp.get("net")]
            if mine:
                dec.append(math.dist(p.pad_pos(mine[0]), q.pad_pos(qp)))
    out["decap_worst_mm"] = round(max(dec), 2) if dec else None

    class _PL:
        pass
    pl = _PL()
    pl.stages, pl.parts = stages, parts
    pairs = _noise_pairs(pl)
    if pairs:
        by = {p.ref: p for p in parts}
        out["noise_min_mm"] = round(min(_rect_gap(by[a].rect(), by[b].rect()) for a, b in pairs), 2)
    return out


# ----------------------------------------------------------------------------- entry point
def grown(start, two: bool, retries: int):
    """The parts set down one by one, chips first, each round what it belongs to; again with what came out torn first."""
    pl, head = start(()), []
    rank = lambda q: (len(q.unplaced_refs), q.missed()[0])  # noqa: E731
    while two and len(head) < TURNS:    # what goes down first takes the good place: a power stage torn apart goes before it next time
        torn = [r for r, off in sorted(pl.missed()[1].items(), key=lambda x: -x[1]) if off > P.SPREAD_MM and r not in head]
        if not torn:
            break
        head.insert(0, torn[0])
        pl = min(pl, start(head), key=rank)
    if pl.unplaced_refs and not two:        # no room for one: once more with the biggest first
        pl = min(pl, start((), True), key=rank)
    early = []
    while pl.unplaced_refs and not set(pl.unplaced_refs) <= set(early) and len(early) < EARLY and retries > 0:      # what found no room goes down first next time
        retries -= 1
        early += [r for r in pl.unplaced_refs if r not in early]
        pl = min(pl, start(head, early=early), key=rank)
    return pl


def place(snapshot: dict, refs=None, keep=None, spacing=None, edge_clearance=0.5, grid=0.5, constraints=None,
          optimize="anneal", seed=0, effort=1.0, rules=None, sides="top") -> dict:
    """Validate constraints, place (greedy start, then annealing unless optimize="greedy"), check.
    Returns placer.auto_place's dict plus 'constraints_report' and 'anneal'. Raises ValueError /
    KeyError on bad or infeasible constraints (nothing is written by this module)."""
    ol = snapshot.get("outline")
    if not ol:
        raise ValueError("no outline")
    fps = snapshot["footprints"]
    board_refs = {d["ref"] for d in fps}
    cons = validate(constraints, board_refs, ol["bbox"])
    if at := (constraints or {}).get("at_pin"):
        at = CH.pins(at, fps)
        fps = [{**d, "near": at[d["ref"]]} if d["ref"] in at else d for d in fps]
        snapshot = {**snapshot, "footprints": fps}
    rules = P.validate_rules(rules)
    snapshot = {**snapshot, "facts": {**(snapshot.get("facts") or {}), "room": cons["room"]}} if cons["room"] else snapshot
    two = sides == "both"
    stay = set(keep or ()) | (board_refs - set(refs) if refs else set())
    if cons["side"] and not two:
        raise ValueError("constraints.side needs sides='both'")
    x0, y0, x1, y1 = ol["bbox"]
    box = (x0 + edge_clearance, y0 + edge_clearance, x1 - edge_clearance, y1 - edge_clearance)

    # hard keep-outs: board footprint rule areas (rect -> #OBST, other polygons -> exact test) + constraints
    keepouts, polys = [], []
    for z in snapshot.get("keepouts") or []:
        on = z.get("side") if two else None
        if not two and z.get("side") == "bottom":
            continue
        if z.get("polygon") and not _is_rect_poly(z["polygon"], z["bbox"]):
            polys.append((z["bbox"], z["polygon"], z.get("name") or "rule area", on))
        else:
            keepouts.append({"bbox": z["bbox"], "kind": "rule_area", "name": z.get("name") or "rule area", "side": on})
    keepouts += [{"bbox": r, "kind": "keepout"} for r in cons["keepouts"]]
    for k in keepouts:
        b = k["bbox"]
        if k.get("side") is None and b[0] <= box[0] + TOL and b[1] <= box[1] + TOL and b[2] >= box[2] - TOL and b[3] >= box[3] - TOL:
            raise ValueError(f"keep-out {b} covers the whole board: nothing can be placed")
    # what is printed in copper stays where it is and parts go round it, but a part left out would be worse than a text
    # to move: then they may stand on it, and DRC names the text
    texts = [{**t, "kind": "text"} for t in snapshot.get("copper_texts") or []
             if two or t.get("side") != "bottom" or any(P.Part(d).through() for d in snapshot["footprints"])]
    hard = bool(keepouts or polys or cons["regions"] or texts)
    if optimize == "greedy" and not hard and not two:
        # one part after another by the set figures, as it always was: nothing to anneal a miss of the formulas away
        res = P.auto_place({**snapshot, "tech": None, "facts": None}, refs=refs, keep=keep, spacing=spacing, edge_clearance=edge_clearance, grid=grid,
                           rules=rules)
        parts = P.build_parts(snapshot, refs, keep, [])
        mv = {m["ref"]: m for m in res["moves"]}
        for p in parts:
            if p.ref in mv:
                p.x, p.y, p.rot, p.side = mv[p.ref]["x"], mv[p.ref]["y"], mv[p.ref]["rot"], "top"
        res["constraints_report"] = report(parts, cons, [], [])
        res["anneal"] = None
        res["principles_report"] = principles_report(snapshot, res["moves"], rules, hot=cons["hot"], unplaced=res["unplaced"], stay=stay, apart=cons["apart"])
        return res

    def build(around=texts):
        out = P.build_parts(snapshot, refs, keep, keepouts + around, two)
        ref_of = {p.ref: p for p in out}
        for x, y, _ in cons["apart"]:   # an explicit apart pair is never an inferred decap / pull-up hug
            ref_of[x].avoid.add(y)
            ref_of[y].avoid.add(x)
        return out

    parts = build()
    by = {p.ref: p for p in parts}
    poly2 = [(bb, poly, on) for bb, poly, _, on in polys]
    if cons["edge"]:
        bare = ConstrainedPlacer(build(), ol, rules=rules, turned=cons["rotation"])
        for ref, e in cons["edge"].items():
            along = [round(v, 4) for v in CH.strip(by[ref], e, ol["bbox"], bare._edge_rot(by[ref], e), edge_clearance + grid)]
            cons["regions"][ref] = CH.both(ref, e, along, cons["regions"].get(ref))
        hard = True
    cons["regions"] = {ref: CH.over_the_edge(by[ref], reg, ol["bbox"]) for ref, reg in cons["regions"].items()}
    for ref, s in cons["side"].items():
        if by[ref].fixed and by[ref].side != s:
            raise ValueError(f"{ref} is fixed (locked / keep / a hole / not in refs) on the {by[ref].side} side, "
                             f"constraints.side wants it on the {s}")
    for ref, reg in cons["regions"].items():
        p = by[ref]
        if p.fixed:
            if not _inside(p.rect(), reg):
                raise ValueError(f"{ref} is fixed (locked / keep / bottom side / not in refs) and its courtyard "
                                 f"{[round(v, 2) for v in p.rect()]} is outside its region {reg}")
        elif not p.edge_hint and not _region_feasible(p, reg, box, [k["bbox"] for k in keepouts if k.get("side") is None],
                                  [q for q in poly2 if q[2] is None], grid):
            raise ValueError(f"region {reg} cannot hold {ref}: its courtyard does not fit inside the region and the "
                             "board clear of the keep-outs in any rotation")
    before = P.ratsnest(parts)

    def start(head, big_first=False, goals=None, sides=None, early=(), around=texts, wishes=True):
        got = ConstrainedPlacer(build(around), ol, regions=cons["regions"], polys=poly2, spacing=spacing, edge=edge_clearance,
                                grid=grid, tracks=snapshot.get("track_segs") if refs else None, rules=rules, first=early,
                                two_sided=two, want=cons["side"], hot=cons["hot"], keepouts=keepouts + around, tech=snapshot.get("tech"), facts=snapshot.get("facts"),
                                together=cons["together"] if wishes else (), apart=cons["apart"] if wishes else (), turned=cons["rotation"])
        if head is None:        # nothing set down yet
            return got
        got.goals, got.goal_sides = goals or {}, sides or {}
        got.big_first = big_first
        if head == "here":
            Z.stay_put(got)
            got.goals = {}
            return got
        if goals:
            left = Z.set_down(got, early, tied=big_first)
            if left and not set(left) <= set(early):
                again = start(head, big_first, goals, sides, [*(x for x in left if x not in early), *early], around)
                got = min(got, again, key=lambda q: len(q.unplaced_refs))
            got.goals = {}
            return got
        got.run(head)
        got.goals = {}
        return got

    def starts_among(around):
        """[(how, the placer with its parts set down)], those that leave the fewest parts out."""
        at, starts = functools.partial(start, around=around), []
        if rules["start"] == "here":
            starts.append(("here", at("here")))
        elif rules["start"] != "settled":
            starts.append(("grown", grown(at, two, rules["retry_unplaced"])))
        if rules["start"] not in ("grown", "here"):
            for rest in S.settle(at(None), cons, seed)[:rules["settled_starts"]]:
                q = at((), goals=rest["at"], sides=rest["side"])
                q = min(q, at((), True, rest["at"], rest["side"]), key=lambda q: (len(q.unplaced_refs), Annealer(q, cons, random.Random(seed)).rank()))      # both orders, and the one that keeps the limits better
                starts.append(("settled", q))
        if rules["start"] == "settled" and all(q.unplaced_refs for _, q in starts):
            starts.append(("grown", grown(at, two, rules["retry_unplaced"])))
        fewest = min(len(q.unplaced_refs) for _, q in starts)
        return [(how, q) for how, q in starts if len(q.unplaced_refs) == fewest]

    around, starts = texts, starts_among(texts)
    if texts and starts[0][1].unplaced_refs:
        free = starts_among([])
        if len(free[0][1].unplaced_refs) < len(starts[0][1].unplaced_refs):
            around, starts = [], free
    # what the wishes are held against: the board as it would have been without them
    blind = start((), around=around, wishes=False) if optimize == "anneal" and not two and effort > 0 and (cons["together"] or cons["apart"]) else None
    if optimize != "anneal":
        starts = [min(starts, key=lambda t: Annealer(t[1], cons, random.Random(seed)).rank())]
    tried = []
    for how, q in starts:
        an = Annealer(q, cons, random.Random(seed))
        greedy = {"start": how, "greedy_ratsnest_mm": P.ratsnest(q.parts)}
        an.trial, an.warm = len(starts) > 1, how == "here"
        share = rules["trial_share"] if an.trial else 1.0
        tried.append((an, greedy, an.run(effort * share, blind if how == "grown" else None) if optimize == "anneal" else None))
    # the start with the least cost gets the long run, for a longer one mends what limits it still misses; when that fails, so does a
    # start that had missed less
    tried.sort(key=lambda t: t[0].cost() + (rules["limit_weight_loose"] - rules["limit_weight"]) * t[0].missed())
    an, greedy, info = tried[0]
    if info:
        runs = [{"start": g["start"], "missed_mm": round(a.rank()[0], 2), "cost": round(a.rank()[1], 1)} for a, g, _ in tried]
        tries = sum(t["iterations"] for *_, t in tried)
        done = []
        for a, g, _ in tried if an.trial else ():
            if done and a.missed() > done[0][0].missed() - 0.05:
                continue
            if len(done) == 2:
                break
            a.trial, a.warm = False, True
            done.append((a, g, a.run(effort)))
            tries += done[-1][2]["iterations"]
        if done:
            an, greedy, info = min(done, key=lambda t: t[0].rank())
        info = {**info, **greedy, "starts": runs, "iterations": tries, "capacitors_proven_best": an.blocks}
    pl = an.pl
    parts = pl.parts
    unplaced = sorted(set(pl.unplaced_refs))
    rep = report(parts, cons, keepouts, polys, pl.placed_rects)
    if not rep["hard_ok"]:
        raise ValueError("hard constraints cannot be met (nothing was changed): "
                         f"keep-out violations {rep['keepout_violations']}, region violations "
                         f"{rep['region_violations']}; unplaced {unplaced}{CH.crowded(cons['regions'], [v['ref'] for v in rep['region_violations']] + unplaced)}")
    moves = [{"ref": p.ref, "x": p.x, "y": p.y, "rot": p.rot % 360, "side": p.side}
             for p in parts if not p.fixed and p.placed and not p.ref.startswith("#OBST")]
    roles = {}
    for p in parts:
        if p.ref.startswith("#OBST"):
            continue
        roles.setdefault(p.role, []).append(p.ref + (f"→{p.anchor[0].ref}.{p.anchor[1]['num']}" if p.anchor else ""))
    return {"moves": moves, "score_before": before, "score_after": P.ratsnest(parts), "unplaced": unplaced,
            "spacing": pl.spacing, "fill_ratio": round(pl.fill, 3), "roles": roles, "constraints_report": rep,
            "anneal": info, "principles_report": principles_report(snapshot, moves, rules, two, cons["hot"], keepouts, unplaced, stay, cons["apart"])}


EARLY = 6       # as many parts at most are put down before the main chip because an earlier try had no room for them
TURNS = 3       # how often a power stage that came out torn is put first and the board placed again


def _is_rect_poly(poly, bbox) -> bool:
    if len(poly) != 4:
        return False
    x0, y0, x1, y1 = bbox
    return all((abs(x - x0) < 1e-4 or abs(x - x1) < 1e-4) and (abs(y - y0) < 1e-4 or abs(y - y1) < 1e-4)
               for x, y in poly)
