"""One layout: what stands where, what that costs, and the best free place for one more body. The ruler that set_down and refit share.

    cost    mm of wire (each net's shortest tree) + crossings and changes of side in mm + what is missing of the wished gaps, in mm
            + how far each rule is outside its bounds x its weight

A place is a point of the grid in one of four turns on one of two sides. best() looks at one free point in each patch of the grid, then at
all of them in the best patches, and counts crossings and wished gaps for the best of those."""
from __future__ import annotations

import math

import numpy as np

from .data import Places, Problem, box_at, gap, moved, turned

PATCHES = 4000      # about so many patches the free places of a body are looked at in first,
CLOSER = 40         # ... in the best of which every place is looked at,
CLOSEST = 300       # ... of which so many with crossings and wished gaps
EPS = 1e-6


class Layout:
    def __init__(self, pb: Problem, at: Places | None = None):
        self.pb, bs = pb, pb.bodies
        n = self.n = len(bs)
        name = {b.name: i for i, b in enumerate(bs)}
        nets: dict = {}
        for i, b in enumerate(bs):
            for k, (net, *_) in enumerate(b.pins):
                if net is not None:
                    nets.setdefault(net, []).append((i, k))
        self.nets = [v for v in nets.values() if len({i for i, _ in v}) > 1]
        self.nets_of: list = [[] for _ in range(n)]
        self.own: list = [{} for _ in range(n)]         # body -> net -> its pins on it
        for k, v in enumerate(self.nets):
            for i, p in v:
                self.own[i].setdefault(k, []).append(p)
        self.nets_of = [sorted(o) for o in self.own]
        self.rules = [(name[r.a[0]], r.a[1], name[r.b[0]], r.b[1], r) for r in pb.rules]
        self.rules_of = [[k for k, r in enumerate(self.rules) if i in (r[0], r[2])] for i in range(n)]
        # a rule counts for more than all wires that may pull its lighter end away
        self.weight = [1.0 + min(len(self.nets_of[a]), len(self.nets_of[b])) if r.hard else 1.0 for a, _, b, _, r in self.rules]
        self.need = np.zeros((n, n)) if pb.need is None else pb.need
        self.want = np.zeros((n, n)) if pb.want is None else pb.want
        ways = [(t, s) for t in range(4) for s in (0, 1)]
        self.off = [np.array([turned([p[1:] for p in b.pins] or [(0, 0)], *w) for w in ways]) for b in bs]     # [way, pin, 2], way = 2 turn + side
        self.box = [np.array([box_at(b.box, *w) for w in ways]) for b in bs]
        self.back = [np.array([box_at(b.back, *w) for w in ways]) if b.back else None for b in bs]
        self.area = [(b.box[2] - b.box[0]) * (b.box[3] - b.box[1]) for b in bs]
        self.open = {i: np.array([turned(b.open, *w) for w in ways]) for i, b in enumerate(bs) if b.open}
        self.fixed = [b.at is not None for b in bs]
        self.falling = sorted((i for i in range(n) if not self.fixed[i]), key=lambda i: (-round(self.area[i], 3), i))
        self.grids: dict = {}
        self.at: Places = [None] * n
        self.around = np.zeros((n, 4))      # each body's box where it stands
        self.wires = [np.zeros((0, 4))] * len(self.nets)
        self.stand({i: b.at or (at[i] if at else None) for i, b in enumerate(bs)})

    # ---- what stands where
    def stand(self, places: dict) -> None:
        """Puts these bodies there, or takes them off (None), and draws their nets anew."""
        for i, a in places.items():
            self.at[i] = a
            if a:
                self.around[i] = moved(self.box[i][2 * a[2] + a[3]], a[0], a[1])
        for k in {k for i in places for k in self.nets_of[i]}:
            self.wires[k] = _tree(np.array([self.pin(j, p) for j, p in self.nets[k] if self.at[j]]))

    def pin(self, i, p) -> tuple:
        x, y, t, s = self.at[i]
        dx, dy = self.off[i][2 * t + s, p]
        return x + dx, y + dy

    def boxes(self, i, at) -> dict:
        """{side: the box that body i takes there when it stands at `at`}."""
        x, y, t, s = at
        out = {s: moved(self.box[i][2 * t + s], x, y)}
        if self.back[i] is not None:
            out[1 - s] = moved(self.back[i][2 * t + s], x, y)
        return out

    # ---- what it costs
    def value(self, k) -> float | None:
        a, pa, b, pb, _ = self.rules[k]
        if self.at[a] is None or self.at[b] is None:
            return None
        return float(gap(self.around[a], self.around[b])) if pa is None else math.dist(self.pin(a, pa), self.pin(b, pb))

    def missed(self, k) -> float:
        v = self.value(k)
        return 0.0 if v is None else float(self.rules[k][4].off(v))

    def share(self, some) -> float:
        """What of the cost hangs on where these bodies stand."""
        nets = sorted({k for i in some for k in self.nets_of[i]})
        total = sum(float(np.hypot(w[:, 0] - w[:, 2], w[:, 1] - w[:, 3]).sum()) for w in (self.wires[k] for k in nets))
        if self.pb.crossing:
            mine, rest = self._wires(nets), self._wires(set(range(len(self.nets))) - set(nets))
            total += self.pb.crossing * (int(_cross(mine, rest).sum()) + int(_cross(mine, mine).sum()) / 2)
        for k in nets if self.pb.through else ():
            total += self.pb.through * (len({self.at[j][3] for j, _ in self.nets[k] if self.at[j] and self.back[j] is None}) > 1)
        total += sum(self.weight[k] * self.missed(k) for k in sorted({k for i in some for k in self.rules_of[i]}))
        for j in self.open:         # open points are few bodies': all that cover some of them are counted when that body moves, else those that move
            if self.at[j]:
                for i in range(self.n) if j in some else some:
                    total += float(self._covers(i, j)) if i != j and self.at[i] else 0.0
        others = [j for j in range(self.n) if self.at[j]]
        for i in some:
            if self.at[i]:
                others.remove(i)
                total += float(self._tight(i, self.around[i][:, None], self.at[i][3], others)[0])
        return total

    def rank(self) -> tuple:
        """What the better of two layouts has less of: bodies without a place, mm outside the rules' bounds, cost."""
        off = sum(self.missed(k) for k, r in enumerate(self.rules) if r[4].hard)
        was, self.weight = self.weight, [0.0 if r[4].hard else w for r, w in zip(self.rules, self.weight)]
        cost, self.weight = self.share(range(self.n)), was
        return sum(a is None for a in self.at), round(off, 3), round(cost, 4)

    def _covers(self, i, j, boxes=None):
        """What it costs that body i, where it stands or in each of `boxes` {side: 4 arrays, whether it is there}, covers open points of body j."""
        x, y, t, s = self.at[j]
        r, p = self.pb.bodies[j].clear, self.open[j][2 * t + s] + (x, y)
        if boxes is None:
            b = self.boxes(i, self.at[i]).get(1 - s)
            if b is None:
                return 0.0
            boxes = {1 - s: ([np.array([v]) for v in b], np.array([True]))}
            return self._covers(i, j, boxes)[0]
        b, there = boxes[1 - s]
        a = [np.asarray(v)[:, None] for v in b]
        return self.pb.shuts * there * ((p[:, 0] > a[0] - r) & (p[:, 0] < a[2] + r) & (p[:, 1] > a[1] - r) & (p[:, 1] < a[3] + r)).sum(1)

    def _wires(self, nets) -> np.ndarray:
        return np.concatenate([self.wires[k] for k in sorted(nets)] or [np.zeros((0, 4))])

    def _tight(self, i, boxes, side, others) -> np.ndarray:
        """What the wished gaps to the others cost body i in each of `boxes`: nothing when they are there, all their mm when nothing is."""
        js = np.array([j for j in others if self.want[i, j] > 0 and self.at[j][3] == side], int)
        w = self.want[i, js]
        return ((w - np.minimum(gap(boxes[:, :, None], self.around[js].T[:, None]), w)) ** 2 / w).sum(1) * self.pb.tight

    # ---- the best free place
    def best(self, i, others, goal=None) -> tuple | None:
        """Where body i costs least among the places that keep clear of `others`; with a goal (as in Places) its distance from there counts too."""
        grids = self._free(i, others)
        patch = max(1, int(math.sqrt(sum(f.size for *_, f in grids) / PATCHES)))
        rows = [np.stack([np.full(len(p), g), *p.T], 1) for g, (*_, free) in enumerate(grids) for p in (_first_free(free, patch),)]
        rows = np.concatenate(rows) if rows else np.zeros((0, 3), int)
        if not len(rows):
            return None
        cost, spots, ends = self._costs(i, rows, grids, goal)
        if patch > 1:
            few = np.argsort(np.round(cost, 6), kind="stable")[:CLOSER]
            rows = np.concatenate([[(g, y, x)] + np.argwhere(grids[g][-1][y0:y0 + patch, x0:x0 + patch]) @ [[0, 1, 0], [0, 0, 1]] + [0, y0 - y, x0 - x]
                                   for g, y, x in rows[few] for y0, x0 in ((y // patch * patch, x // patch * patch),)])
            cost, spots, ends = self._costs(i, rows, grids, goal)
        few = np.argsort(np.round(cost, 6), kind="stable")[:CLOSEST]
        cost, spots = cost[few], [v[few] for v in spots]
        if self.pb.crossing and ends:
            rest = self._wires(set(range(len(self.nets))) - set(self.nets_of[i]))
            for e in ends:
                cost += self.pb.crossing * _cross(e[few], rest).sum(1)
        x, y, t, s = spots
        for side in self.pb.bodies[i].sides:
            m = s == side
            cost[m] += self._tight(i, np.stack(moved(self.box[i][2 * t[m] + side].T, x[m], y[m])), side, others)
        k = int(np.round(cost, 6).argmin())
        return float(x[k]), float(y[k]), int(t[k]), int(s[k])

    def _costs(self, i, rows, grids, goal):
        """(what wire, changes of side, rules and goal cost at each of these places, the places as x, y, turn, side, each net's wire there)."""
        x, y, t, s = (np.empty(len(rows)) for _ in range(4))
        for g, (turn, side, xs, ys, _) in enumerate(grids):
            m = rows[:, 0] == g
            x[m], y[m], t[m], s[m] = xs[rows[m, 2]], ys[rows[m, 1]], turn, side
        t, s, every = t.astype(int), s.astype(int), np.arange(len(rows))
        off, box = self.off[i][2 * t + s], moved(self.box[i][2 * t + s].T, x, y)
        cost, ends = np.zeros(len(rows)), []
        if goal:
            cost += np.hypot(x - goal[0], y - goal[1]) + EPS * 10 * (t != goal[2])
        for k in self.nets_of[i]:
            on = [(j, p) for j, p in self.nets[k] if j != i and self.at[j]]
            if on:
                to, own = np.array([self.pin(j, p) for j, p in on]), self.own[i][k]
                px, py = x[:, None] + off[:, own, 0], y[:, None] + off[:, own, 1]
                d = ((px[:, :, None] - to[:, 0]) ** 2 + (py[:, :, None] - to[:, 1]) ** 2).reshape(len(x), -1)
                a = d.argmin(1)
                cost += np.sqrt(d[every, a])
                ends.append(np.column_stack([px[every, a // len(to)], py[every, a // len(to)], to[a % len(to)]]))
                sides = {self.at[j][3] for j, _ in on}
                if self.pb.through and len(sides) == 1 and self.back[i] is None and not any(self.back[j] is not None for j, _ in on):
                    cost += self.pb.through * (s != sides.pop())
        for j in self.open:
            if j != i and self.at[j]:
                back = moved(self.back[i][2 * t + s].T, x, y) if self.back[i] is not None else box
                far = 1 - self.at[j][3]
                cost += self._covers(i, j, {far: ([np.where(s == far, u, v) for u, v in zip(box, back)], (s == far) | (self.back[i] is not None))})
        for k in self.rules_of[i]:
            a, pa, b, pb, rule = self.rules[k]
            j, mine, its = (b, pa, pb) if a == i else (a, pb, pa)
            if self.at[j]:
                if mine is None:
                    v = gap(box, self.around[j])
                else:
                    to = self.pin(j, its)
                    v = np.hypot(x + off[:, mine, 0] - to[0], y + off[:, mine, 1] - to[1])
                cost += self.weight[k] * rule.off(v)
        return cost, [x, y, t, s], ends

    def _free(self, i, others) -> list:
        """[(turn, side, xs, ys, free[y, x])]: where on the grid body i keeps every gap it must to `others`."""
        b, out = self.pb.bodies[i], []
        stands = [(j, side, box) for j in others for side, box in self.boxes(j, self.at[j]).items()]
        for side in b.sides:
            for turn in b.turns:
                mine = self.boxes(i, (0, 0, turn, side))
                for xs, ys, still in self._grid(i, turn, side):
                    free = still.copy()
                    for j, on, box in stands:
                        if on in mine:
                            _shut(free, xs, ys, mine[on], box, self.need[i, j] if on == side == self.at[j][3] else 0)
                    if free.any():
                        out.append((turn, side, xs, ys, free))
        return out

    def _grid(self, i, turn, side) -> list:
        """[(xs, ys, free)] for body i turned so, before any other body is looked at: the border, its lines and what is shut."""
        got = self.grids.get((i, turn, side))
        if got is None:
            b, pb, step, got = self.pb.bodies[i], self.pb, self.pb.step, []
            mine, area = self.box[i][2 * turn + side], b.inside or self.pb.box
            for axis, value in [(a, v) for a, v, t in b.lines if t == turn] if b.lines else [(None, 0)]:
                xs, ys = (np.array([value]) if axis == k else np.arange(math.ceil((area[k] - mine[k]) / step - EPS), math.floor((area[k + 2] - mine[k + 2]) / step + EPS) + 1) * step
                          for k in (0, 1))
                free = np.ones((len(ys), len(xs)), bool)
                if pb.border and axis is None:
                    for cx in mine[::2]:
                        for cy in mine[1::2]:
                            free &= _within(pb.border, xs + cx, (ys + cy)[:, None])
                for on, box in pb.shut:
                    if on in (None, side):
                        _shut(free, xs, ys, mine, box, 0)
                got.append((xs, ys, free))
            self.grids[i, turn, side] = got
        return got

    def answer(self) -> dict:
        w = self._wires(range(len(self.nets)))
        return {"at": {b.name: a for b, a in zip(self.pb.bodies, self.at) if a}, "left": [b.name for b, a in zip(self.pb.bodies, self.at) if not a],
                "off": [(r[4], round(self.value(k), 2), round(self.missed(k), 2)) for k, r in enumerate(self.rules) if self.missed(k) > 1e-3 and r[4].hard],
                "values": [(r[4], self.value(k)) for k, r in enumerate(self.rules)],
                "wire": round(float(np.hypot(w[:, 0] - w[:, 2], w[:, 1] - w[:, 3]).sum()), 1), "crossings": int(_cross(w, w).sum()) // 2}


def _tree(q) -> np.ndarray:
    """The shortest tree over these points (Prim), as [(x, y, x, y)]."""
    if len(q) < 2:
        return np.zeros((0, 4))
    if len(q) == 2:
        return q.reshape(1, 4)
    near, to, out = np.round(np.hypot(*(q - q[0]).T), 9), np.zeros(len(q), int), []
    near[0] = np.inf
    todo = np.ones(len(q), bool)
    todo[0] = False
    while todo.any():
        j = int(np.where(todo, near, np.inf).argmin())
        out.append((*q[to[j]], *q[j]))
        todo[j] = False
        d = np.round(np.hypot(*(q - q[j]).T), 9)
        closer = todo & (d < near)
        near[closer], to[closer] = d[closer], j
    return np.array(out)


def _cross(a, b) -> np.ndarray:
    """[a, b] whether these wires cross. Ends that touch are no crossing."""
    ax, ay, bx, by = (a[:, None, k] for k in range(4))
    cx, cy, dx, dy = (b[None, :, k] for k in range(4))
    ux, uy, vx, vy = bx - ax, by - ay, dx - cx, dy - cy
    c, d = ux * (cy - ay) - uy * (cx - ax), ux * (dy - ay) - uy * (dx - ax)
    e, f = vx * (ay - cy) - vy * (ax - cx), vx * (by - cy) - vy * (bx - cx)
    return (c * d < -EPS) & (e * f < -EPS)


def _first_free(free, patch) -> np.ndarray:
    """[(y, x)] of the first free point in each patch of the grid that has one."""
    if patch == 1:
        return np.argwhere(free)
    h, w = (-(-k // patch) for k in free.shape)
    f = np.zeros((h * patch, w * patch), bool)
    f[:free.shape[0], :free.shape[1]] = free
    f = f.reshape(h, patch, w, patch).transpose(0, 2, 1, 3).reshape(h, w, -1)
    y, x = np.nonzero(f.any(-1))
    k = f[y, x].argmax(-1)
    return np.stack([y * patch + k // patch, x * patch + k % patch], 1)


def _shut(free, xs, ys, mine, other, least):
    """Takes out the grid points at which box `mine` would be nearer than `least` to `other`."""
    x0, x1 = xs.searchsorted((other[0] - least - mine[2] + EPS, other[2] + least - mine[0] - EPS))
    y0, y1 = ys.searchsorted((other[1] - least - mine[3] + EPS, other[3] + least - mine[1] - EPS))
    free[y0:y1, x0:x1] = False


def _within(border, x, y) -> np.ndarray:
    """Whether the points lie inside the polygon: a ray from there meets it an odd number of times."""
    on = np.zeros(np.broadcast(x, y).shape, bool)
    for (x1, y1), (x2, y2) in zip(border, [*border[1:], border[0]]):
        if y1 != y2:
            on ^= ((y1 > y) != (y2 > y)) & (x < (x2 - x1) * (y - y1) / (y2 - y1) + x1)
    return on
