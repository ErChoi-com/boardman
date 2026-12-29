"""Constraint-aware placement: the greedy placer (placer.Placer) as a start, then simulated annealing.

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

Annealing: cost = ratsnest (placer.ratsnest: sum of per-net Euclidean MSTs) + penalties, updated
incrementally (only the nets of the moved parts). Moves: grid shifts whose radius shrinks with the
temperature, relocations anywhere (with sides="both" on either side a part may stand on), rotations 0/90/180/270 about the
courtyard centre, swaps of similar-sized parts; connectors the greedy placer put on an edge only slide along it. Geometric
cooling from a sampled start temperature; the best state seen is kept (so never worse than greedy),
then a short greedy polish. random.Random(seed) only: the same seed gives the same board.
"""
from __future__ import annotations

import math
import random
import re

from . import placer as P

KEYS = ("keepouts", "regions", "side", "together", "apart", "hot", "hot_spacing_mm")
# every weight / share / count is a rule: placer.RULES (auto_place rules=..., kicad_mcp_layout.json)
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


def validate(constraints, refs, outline_bbox) -> dict:
    """Normalised constraints, or ValueError / KeyError naming what is wrong."""
    out = {"keepouts": [], "regions": {}, "side": {}, "together": [], "apart": [], "hot": [], "hot_spacing": 5.0}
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
            r = _rect(r, f"region of {ref}")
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
    hot = constraints.get("hot")
    if hot is not None:
        out["hot"] = _ref_list(hot, refs, "hot")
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


# ----------------------------------------------------------------------------- the constrained greedy placer
class ConstrainedPlacer(P.Placer):
    """placer.Placer whose legal() also keeps region parts inside their region and every part clear
    of polygonal keep-outs (rectangular keep-outs come in as locked #OBST parts, like holes), and whose cost
    knows the wishes `together` and `apart`: on a full board the annealing can't make up for a first layout that didn't."""

    def __init__(self, parts, outline, regions=None, polys=None, together=(), apart=(), **kw):
        self.regions = regions or {}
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

    def legal(self, p, x, y, rot, side=None):
        if not super().legal(p, x, y, rot, side):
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
        self.crossable = {n for n in nets if not P.is_ground(n)} if self.rules["cross_weight"] > 0 else set()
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
            if p.role in ("decap", "xtal_cap") and p.anchor:
                q, qp = p.anchor
                qi = next((i for i, pd in enumerate(q.pads) if pd is qp), None)
                pi = next((i for i, pd in enumerate(p.pads) if pd.get("net") and pd.get("net") == qp.get("net")), None)
                if qi is None or pi is None:
                    continue
                (ax, ay), (bx, by) = self.pp[p.ref][pi], self.pp[q.ref][qi]
                cap = P.decap_limit(p, self.rules) if p.role == "decap" else self.rules["xtal_cap_max_mm"]
                # the rule's limit, tighter where greedy already did better (never looser than the rule)
                self.leash.append((p.ref, pi, q.ref, qi, min(cap, max(1.5, math.hypot(ax - bx, ay - by) + 1.0)),
                                   p.ref in self.soft_refs))
        # layout principles, always on (both chains; not subject to the soft-chain guard)
        self.loops = []     # per power stage: the hot loop as [(ref, pad index)], closed
        for st in pl.stages:
            ring = [(q.ref, _pad_index(q, pd)) for q, pd in st["ring"]]
            if all(i is not None for _, i in ring):
                self.loops.append(ring)
        # hard limits (placer.hard_limits): a move may never raise their total excess
        self.limits = [l for l in pl.limits if all(r in self.by for r in P.limit_refs(l))]
        self.limits_of = {}
        for lim in self.limits:
            for r in P.limit_refs(lim):
                self.limits_of.setdefault(r, []).append(lim)
        # rigid groups the annealer can shift as one: each power stage, the MCU with its crystal + caps
        movable = {p.ref for p in self.mov}
        groups = []
        for st in pl.stages:
            groups.append([st["regulator"].ref] + [q.ref for q in st.get("members", [])])
        if pl.two:           # and each other chip with its own caps: no cap can leave a tight spot alone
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

        self.pen_refs = set(self.soft_refs) | {t[0] for t in self.leash} | {t[2] for t in self.leash} | \
            {r for ring in self.loops for r, _ in ring} | set(self.limits_of)
        self.pen = self.penalty()
        # similar-sized partners for swaps (free-moving parts only)
        free = [p for p in self.mov if not self.edge[p.ref]]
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
        self.rmax = self.rules["move_radius_ratio"] * max(bw, bh)

    # ---- cost
    def _net(self, n) -> tuple[float, list]:
        """A net's weighted wiring length and its wires."""
        pp = self.pp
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
        return sum(P.limit_excess(l, lambda r, i: pp[r][i], lambda r: rects[r], self.pl.apart_mm(l)) for l in lims)

    def principles(self) -> float:
        pp, r = self.pp, self.rules
        pen = r["limit_weight"] * self._excess(self.limits)
        for ring in self.loops:
            pen += r["loop_weight"] * _ring_len([pp[ref][i] for ref, i in ring])
        return pen

    def cost(self) -> float:
        return self.rats + self.pen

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

    def attempt(self, changes, temp) -> bool | None:
        """Try a move: None if illegal, else whether it was accepted (temp=0: improvements only)."""
        if not self._legal(changes):
            return None
        old = [(p, p.x, p.y, p.rot, p.side) for p, *_ in changes]
        lims = list({id(l): l for p, *_ in changes for l in self.limits_of.get(p.ref, ())}.values())
        ex0 = self._excess(lims) if lims else 0.0
        nets = sorted({n for p, *_ in changes for n in self.pnets[p.ref]})
        old_nl = {n: self.nl[n] for n in nets}
        old_pen = self.pen
        for c in changes:
            self._set(*c)
        if lims and self._excess(lims) > ex0 + 1e-9:   # a hard limit got worse: not a legal move
            for c in old:
                self._set(*c)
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
        delta = d_rats + new_pen - old_pen
        if delta <= -1e-9 or (temp > 0 and (delta <= 0 or self.rng.random() < math.exp(-delta / temp))):
            self.nl.update(new_nl)
            self.wires.update(new_wires)
            self.crossed += d_cross
            self.rats += d_rats
            self.pen = new_pen
            return True
        for c in old:
            self._set(*c)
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
        """One random move, tried at this temperature."""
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
        p = self.mov[rng.randrange(len(self.mov))]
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
        if u < sw_ and self.partners[p.ref]:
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
        return [(p, round(p.x + dx, 4), round(p.y + dy, 4), p.rot)]

    def _state(self):
        return {p.ref: (p.x, p.y, p.rot, p.side, self.edge[p.ref], p.overhang) for p in self.mov}

    def _restore(self, st):
        for p in self.mov:
            x, y, rot, side, self.edge[p.ref], p.overhang = st[p.ref]
            self._set(p, x, y, rot, side)
        self._measure_nets()
        self.pen = self.penalty()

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

    def _chain(self, iters: int) -> dict:
        """One annealing run from the current state; ends in its best state (polished), returned."""
        start = self._state()
        # start temperature: half the mean uphill step of a few probes (each probe undone)
        ups = []
        for _ in range(40):
            before = self.cost()
            if self.step(0.0, 1e12):
                if self.cost() > before:
                    ups.append(self.cost() - before)
                self._restore(start)
        t0 = self.rules["temp_start_ratio"] * (sum(ups) / len(ups)) if ups else 1.0
        t_end = t0 * self.rules["temp_end_ratio"]
        best, best_cost = start, self.cost()
        for i in range(iters):
            frac = i / iters
            if self.step(frac, t0 * (t_end / t0) ** frac):
                c = self.cost()
                if c < best_cost - 1e-9:
                    best, best_cost = self._state(), c
        self._restore(best)
        self.polish()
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
            bare = {p.ref: (q.x, q.y, q.rot, q.side, getattr(q, "edge", None), q.overhang) for p in self.mov for q in [blind.by_ref[p.ref]]}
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


def principles_report(snapshot, moves, rules, two: bool = False) -> dict:
    """The layout principles measured on the final placement (fresh parts, moves applied): per
    power stage its hot-loop perimeter and switch-node length (MST over the SW-net pads), the
    crystal's worst pad-to-oscillator-pin distance, the worst decap pad-to-pin distance, the
    smallest inductor/diode-to-crystal courtyard gap, and the rules in force."""
    parts = [P.Part(d) for d in snapshot["footprints"]]
    mv = {m["ref"]: m for m in moves}
    for p in parts:
        if p.ref in mv:
            p.x, p.y, p.rot, p.side = (mv[p.ref][k] for k in ("x", "y", "rot", "side"))
    stages = []
    mcu = P.classify(parts, stages, rules)

    def pos(q, pd):
        return q.pad_pos(pd)

    out = {"rules": dict(rules), "power_stages": [], "crystal_mm": None, "decap_worst_mm": None, "noise_min_mm": None}
    by = {p.ref: p for p in parts}
    lims = P.hard_limits(parts, stages, rules)
    broken = []
    for lim in lims:
        through = rules["side_change_mm"] if two and lim[5] == "max" and by[lim[1]].side != by[lim[3]].side else 0.0
        ex = P.limit_excess(lim, lambda r, i: by[r].pad_pos(by[r].pads[i]), lambda r: by[r].rect(), through)
        if ex > 0.01:
            name, a, _, b, _, kind, v = lim
            broken.append({"rule": name, "parts": P.limit_refs(lim), "limit_mm": v,
                           "kind": "at least" if kind == "gap" else "at most",
                           "off_by_mm": round(ex, 2)})
    out["limits_checked"] = len(lims)
    out["limits_broken"] = broken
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
    rules = P.validate_rules(rules)
    two = sides == "both"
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
        res = P.auto_place(snapshot, refs=refs, keep=keep, spacing=spacing, edge_clearance=edge_clearance, grid=grid,
                           rules=rules)
        parts = P.build_parts(snapshot, refs, keep, [])
        mv = {m["ref"]: m for m in res["moves"]}
        for p in parts:
            if p.ref in mv:
                p.x, p.y, p.rot, p.side = mv[p.ref]["x"], mv[p.ref]["y"], mv[p.ref]["rot"], "top"
        res["constraints_report"] = report(parts, cons, [], [])
        res["anneal"] = None
        res["principles_report"] = principles_report(snapshot, res["moves"], rules)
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
        elif not _region_feasible(p, reg, box, [k["bbox"] for k in keepouts if k.get("side") is None],
                                  [q for q in poly2 if q[2] is None], grid):
            raise ValueError(f"region {reg} cannot hold {ref}: its courtyard does not fit inside the region and the "
                             "board clear of the keep-outs in any rotation")
    before = P.ratsnest(parts)

    def start(head, around, wishes=True):
        return P.place_all(lambda first: ConstrainedPlacer(
            build(around), ol, regions=cons["regions"], polys=poly2, spacing=spacing, edge=edge_clearance, grid=grid,
            first=first, tracks=snapshot.get("track_segs") if refs else None, rules=rules, two_sided=two, want=cons["side"],
            together=cons["together"] if wishes else (), apart=cons["apart"] if wishes else ()), head)

    runs = []
    for around in [texts, []] if texts else [[]]:
        pl, head = start((), around), []
        while two and len(head) < TURNS:    # what goes down first takes the good place: a power stage torn apart goes before it next time
            torn = [r for r, off in sorted(pl.missed()[1].items(), key=lambda x: -x[1]) if off > P.SPREAD_MM and r not in head]
            if not torn:
                break
            head.insert(0, torn[0])
            pl = min(pl, start(head, around), key=lambda q: (len(set(q.unplaced_refs)), q.missed()[0]))
        runs.append(pl)
        if not pl.unplaced_refs:
            break
    pl = min(runs, key=lambda r: len(set(r.unplaced_refs)))
    parts = pl.parts
    unplaced = sorted(set(pl.unplaced_refs))
    info = None
    if optimize == "anneal":
        greedy_rats = P.ratsnest(parts)
        info = Annealer(pl, cons, random.Random(seed)).run(
            effort, start((), [texts, []][runs.index(pl)], wishes=False) if not two and effort > 0 and (cons["together"] or cons["apart"]) else None)
        info["greedy_ratsnest_mm"] = greedy_rats
    rep = report(parts, cons, keepouts, polys, pl.placed_rects)
    if not rep["hard_ok"]:
        raise ValueError("hard constraints cannot be met (nothing was changed): "
                         f"keep-out violations {rep['keepout_violations']}, region violations "
                         f"{rep['region_violations']}; unplaced {unplaced}")
    moves = [{"ref": p.ref, "x": p.x, "y": p.y, "rot": p.rot % 360, "side": p.side}
             for p in parts if not p.fixed and p.placed and not p.ref.startswith("#OBST")]
    roles = {}
    for p in parts:
        if p.ref.startswith("#OBST"):
            continue
        roles.setdefault(p.role, []).append(p.ref + (f"→{p.anchor[0].ref}.{p.anchor[1]['num']}" if p.anchor else ""))
    return {"moves": moves, "score_before": before, "score_after": P.ratsnest(parts), "unplaced": unplaced,
            "spacing": pl.spacing, "fill_ratio": round(pl.fill, 3), "roles": roles, "constraints_report": rep,
            "anneal": info, "principles_report": principles_report(snapshot, moves, rules, two)}


TURNS = 3       # how often a power stage that came out torn is put first and the board placed again


def _is_rect_poly(poly, bbox) -> bool:
    if len(poly) != 4:
        return False
    x0, y0, x1, y1 = bbox
    return all((abs(x - x0) < 1e-4 or abs(x - x1) < 1e-4) and (abs(y - y0) < 1e-4 or abs(y - y1) < 1e-4)
               for x, y in poly)
