"""One layout: what stands where, what that costs, and the best free place for one more body. The ruler that set_down and redo share.

    cost    mm of wire (each net's shortest tree, a heavy net's counted for more) + crossings and changes of side in mm + what is missing of the wished gaps, in mm
            + how far each rule is outside its bounds x its weight

A place is a point of the grid in one of four turns on one of two sides."""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .data import Places, Problem, box_at, gap, moved, turned

EPS = 1e-6
AT_ONCE = 2 ** 15       # numbers in one go: what the processor keeps near at hand


@dataclass
class Ties:
    """What one body is tied to where the others stand now."""
    to: np.ndarray          # [pair, 2] each pin of its own with each of theirs on the same net: where that one stands,
    x: np.ndarray           # ... [way, pair] from there to its own pin, from its origin on,
    y: np.ndarray
    first: list             # ... and where each net's pairs begin
    heavy: np.ndarray       # [net, 1] what a mm of it counts
    side: np.ndarray        # what it costs to stand on either side
    pin_x: np.ndarray       # [way, rule] its rules between pins, likewise,
    pin_y: np.ndarray
    pin_rules: np.ndarray   # ... each with its bounds and its weight,
    boxes: np.ndarray       # and those between boxes: the other's box, the bounds, the weight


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
        nets = {k: v for k, v in nets.items() if len({i for i, _ in v}) > 1}
        self.nets, self.heavy = list(nets.values()), np.array([pb.heavy.get(k, 1.0) for k in nets])
        self.nets_of: list = [[] for _ in range(n)]
        self.own: list = [{} for _ in range(n)]         # body -> net -> its pins on it
        for k, v in enumerate(self.nets):
            for i, p in v:
                self.own[i].setdefault(k, []).append(p)
        self.nets_of = [sorted(o) for o in self.own]
        self.thru = [bool(b.back) or b.both for b in bs]
        self.rules = [(name[r.a[0]], r.a[1], name[r.b[0]], r.b[1], r) for r in pb.rules]
        self.rules_of = [[k for k, r in enumerate(self.rules) if i in (r[0], r[2])] for i in range(n)]
        self.apart = [r.upper if r.level and not (self.thru[a] or self.thru[b]) else 0.0 for a, _, b, _, r in self.rules]       # mm missed where its two stand on two sides
        # a rule counts for more than all wires that may pull its lighter end away
        self.weight = [1.0 + min(len(self.nets_of[a]), len(self.nets_of[b])) if r.hard else 1.0 for a, _, b, _, r in self.rules]
        self.weigh = tuple(self.weight)         # as they were: a search may raise them
        self.need = np.zeros((n, n)) if pb.need is None else pb.need
        self.want = np.zeros((n, n)) if pb.want is None else pb.want
        ways = [(t, s) for t in range(4) for s in (0, 1)]
        self.off = [np.array([turned([p[1:] for p in b.pins] or [(0, 0)], *w) for w in ways]) for b in bs]     # [way, pin, 2], way = 2 turn + side
        self.box = [np.array([box_at(b.box, *w) for w in ways]) for b in bs]
        self.back = [np.array([box_at(b.back, *w) for w in ways]) if b.back else None for b in bs]
        self.area = [(b.box[2] - b.box[0]) * (b.box[3] - b.box[1]) for b in bs]
        self.open = {i: np.array([turned(b.open, *w) for w in ways]) for i, b in enumerate(bs) if b.open}
        self.pegs = {i: np.array([[box_at(g, *w) for g in b.pegs] for w in ways]) for i, b in enumerate(bs) if b.pegs}       # [way, peg, 4]
        self.fixed = [b.at is not None for b in bs]
        self.falling = sorted((i for i in range(n) if not self.fixed[i]), key=lambda i: (-round(self.area[i], 3), i))
        self.grids: dict = {}
        self.at: Places = [None] * n
        self.pins: list = [None] * n        # [pin] (x, y) where the body stands
        self.around = np.zeros((n, 4))      # each body's box where it stands
        self.solid = np.full((2, n, 4), np.inf)     # [side] what it takes there; nothing: out of the way
        self.on = np.full(n, -1)            # which side it stands on
        ends = np.cumsum([0, *(len(v) - 1 for v in self.nets)]).tolist()
        self.rows = [slice(*e) for e in zip(ends, ends[1:])]
        self.wires = np.zeros((ends[-1], 4))        # [net's rows, 4] each net's tree; a pin that stands nowhere leaves a wire without length
        self.long, self.miss = [0.0] * len(self.nets), [None] * len(self.rules)     # mm of each net, and what each rule misses once it was asked for
        self.stand({i: b.at or (at[i] if at else None) for i, b in enumerate(bs)})

    # ---- what stands where
    def stand(self, places: dict) -> None:
        """Puts these bodies there, or takes them off (None), and draws their nets anew."""
        for i, a in places.items():
            self.at[i], self.solid[:, i], self.on[i] = a, np.inf, a[3] if a else -1
            for k in self.rules_of[i]:
                self.miss[k] = None
            if a:
                self.pins[i] = (self.off[i][2 * a[2] + a[3]] + a[:2]).tolist()
                self.around[i] = moved(self.box[i][2 * a[2] + a[3]], a[0], a[1])
                for side, box in self.boxes(i, a).items():
                    self.solid[side, i] = box
        for k in {k for i in places for k in self.nets_of[i]}:
            w = _tree(np.array([self.pins[j][p] for j, p in self.nets[k] if self.at[j]]))
            row = self.wires[self.rows[k]]
            row[:len(w)], row[len(w):] = w, 0
            self.long[k] = _long(w) * float(self.heavy[k])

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
        return float(gap(self.around[a], self.around[b])) if pa is None else math.dist(self.pins[a][pa], self.pins[b][pb])

    def missed(self, k) -> float:
        if self.miss[k] is None:
            v = self.value(k)
            a, _, b, _, rule = self.rules[k]
            self.miss[k] = 0.0 if v is None else float(rule.off(v) + (self.on[a] != self.on[b]) * self.apart[k])
        return self.miss[k]

    def share(self, some) -> float:
        """What of the cost hangs on where these bodies stand."""
        nets = sorted({k for i in some for k in self.nets_of[i]})
        total = sum(self.long[k] for k in nets)
        if self.pb.crossing:
            mine = self._wires(nets)
            total += self.pb.crossing * (_crossings(mine, self.wires) - _crossings(mine, mine) / 2)
        for k in nets if self.pb.through else ():
            total += self.pb.through * (len({self.at[j][3] for j, _ in self.nets[k] if self.at[j] and not self.thru[j]}) > 1)
        total += sum(self.weight[k] * self.missed(k) for k in sorted({k for i in some for k in self.rules_of[i]}))
        for j in self.open:         # open points are few bodies': all that cover some of them are counted when that body moves, else those that move
            if self.at[j]:
                for i in range(self.n) if j in some else some:
                    total += float(self._covers(i, j)) if i != j and self.at[i] else 0.0
        return total + self._close(list(some))

    def rank(self) -> tuple:
        """What the better of two layouts has less of: bodies without a place, mm outside the rules' bounds, cost."""
        off = sum(self.missed(k) for k, r in enumerate(self.rules) if r[4].hard)
        was, self.weight = self.weight, [0.0 if r[4].hard else w for r, w in zip(self.rules, self.weight)]
        cost, self.weight = self.share(range(self.n)), was
        return sum(a is None for a in self.at), round(off, 3), round(cost, 4)

    def near_rank(self) -> tuple:
        """The same while the search goes on. What is outside by less than a step of the grid in all is for the last step to mend (nudge), so it counts as
        its mm of wire here: a hair less of it is not worth a layout that is worse in everything else."""
        left, off, cost = self.rank()
        return left, int(off / self.pb.step + EPS), round(cost + sum(w * self.missed(k) for k, w in enumerate(self.weigh) if self.rules[k][4].hard), 4)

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

    def _close(self, some) -> float:
        """What all the wished gaps cost that one of these bodies has a part in."""
        here = self.on[some]
        r, j = np.nonzero((self.want[some] > 0) & (here[:, None] == self.on) & (here >= 0)[:, None])
        i, twice = np.array(some, int)[r], np.zeros(self.n, bool)
        i, j = i[i != j], j[i != j]
        twice[some] = True          # a pair of them is met from both its ends
        w = self.want[i, j]
        short = (w - np.minimum(gap(self.around[i].T, self.around[j].T), w)) ** 2 / w
        return float((short * np.where(twice[j], .5, 1)).sum() * self.pb.tight)

    def _wires(self, nets) -> np.ndarray:
        return np.concatenate([self.wires[self.rows[k]] for k in nets] or [np.zeros((0, 4))])

    def _tight(self, i, boxes, side, others) -> np.ndarray:
        """What the wished gaps to the others cost body i in each of `boxes`: nothing when they are there, all their mm when nothing is."""
        js = np.array([j for j in others if self.want[i, j] > 0 and self.at[j][3] == side], int)
        w = self.want[i, js]
        return ((w - np.minimum(gap(boxes[:, :, None], self.around[js].T[:, None]), w)) ** 2 / w).sum(1) * self.pb.tight

    # ---- the best free place
    def best(self, i, others, goal=None, known=None) -> tuple | None:
        """Where body i costs least among the places that keep clear of `others`; with a goal (as in Places) its distance from there counts too.
        known: a place that is good already, where it is free: nothing that costs more is looked at.

        Branch and bound over ever smaller patches of the grid: one mm further, no net and no rule can cost more than its own weight less, so
        a patch is dropped once even that could not beat the best place found. Crossings, wished gaps and covered points only ever add to the
        cost, so they are counted from the cheapest place on, until the next one could not win without them, or until a batch of places,
        each twice the last, brings nothing better."""
        grids = self._free(i, others)
        if not grids:
            return None
        slope = self.heavy[self.nets_of[i]].sum() + sum(self.weight[k] for k in self.rules_of[i]) + (goal is not None)
        rest = self._wires([k for k in range(len(self.nets)) if k not in self.own[i]]) if self.pb.crossing else None
        ties, least, found = self._ties(i), np.inf, None

        def look(few):
            nonlocal least, found
            total = np.round(cost[few] + self._more(i, [v[few] for v in spots], ties, rest, others), 6)
            k = int(total.argmin())
            if total[k] < least:
                least, found = total[k], tuple(v[few[k]] for v in spots)

        if row := known and _row(grids, known):
            cost, spots = self._costs(i, np.array([row]), grids, ties, goal)
            look(np.array([0]))
        patch = 4 ** max(math.ceil(math.log(max(max(g[-1].shape) for g in grids), 4)) - 2, 0)       # four to sixteen patches each way to begin with
        live = [np.ones([-(-n // (4 * patch)) for n in g[-1].shape], bool) for g in grids]
        while True:
            rows = []
            for g, (*_, free) in enumerate(grids):
                p = _first_free(free, patch)
                p = p[live[g][p[:, 0] // (4 * patch), p[:, 1] // (4 * patch)]]
                rows.append(np.column_stack([np.full(len(p), g), p]))
            rows = np.concatenate(rows)
            cost, spots = self._costs(i, rows, grids, ties, goal)
            if patch == 1:
                break
            if cost.min() < least:
                look(np.array([np.round(cost, 6).argmin()]))
            rows = rows[cost - slope * (patch - 1) * self.pb.step * math.sqrt(2) < least + EPS]
            for g, (*_, free) in enumerate(grids):
                live[g] = np.zeros([-(-n // patch) for n in free.shape], bool)
                m = rows[:, 0] == g
                live[g][rows[m, 1] // patch, rows[m, 2] // patch] = True
            patch //= 4
        falling, k, many, was = np.argsort(np.round(cost, 6), kind="stable"), 0, math.isqrt(len(cost)) + 1, np.inf
        while k < len(falling) and (found is None or cost[falling[k]] < least < was):       # where there is but one place, none was looked at yet
            was = least
            look(falling[k:k + many])
            k, many = k + many, 2 * many
        x, y, t, s = found
        return float(x), float(y), int(t), int(s)

    def _more(self, i, spots, ties, rest, others):
        """What crossings, wished gaps and covered open points add at these places."""
        x, y, t, s = spots
        box = np.array(moved(self.box[i][2 * t + s].T, x, y))
        more = np.zeros(len(x))
        if self.pb.crossing and len(ties.first):
            w = 2 * t + s
            d, ends = (x + ties.x[w].T) ** 2 + (y + ties.y[w].T) ** 2, []
            for a, b in zip(ties.first, [*ties.first[1:], len(d)]):
                k = a + d[a:b].argmin(0)
                to = ties.to[k]
                ends.append(np.column_stack([x + ties.x[w, k] + to[:, 0], y + ties.y[w, k] + to[:, 1], to]))
            if len(x) == 1:
                more += self.pb.crossing * _crossings(np.concatenate(ends), rest)
            else:
                for e in ends:
                    more += self.pb.crossing * _cross(e, _near(e, rest)).sum(1)
        for side in self.pb.bodies[i].sides:
            m = s == side
            if m.any():
                more[m] += self._tight(i, box[:, m], side, others)
        for j in self.open:
            if j != i and self.at[j]:
                far, back = 1 - self.at[j][3], np.array(moved(self.back[i][2 * t + s].T, x, y)) if self.back[i] is not None else box
                more += self._covers(i, j, {far: (np.where(s == far, box, back), (s == far) | (self.back[i] is not None))})
        return more

    def _ties(self, i) -> Ties:
        own, to, first, heavy, side, pins, boxes = [], [], [], [], np.zeros(2), [], []
        for k in self.nets_of[i]:
            on = [(j, p) for j, p in self.nets[k] if j != i and self.at[j]]
            if on:
                first.append(sum(map(len, own)))
                heavy.append(self.heavy[k])
                at, mine = np.array([self.pins[j][p] for j, p in on]), self.own[i][k]
                own.append(np.repeat(mine, len(on)))
                to.append(np.tile(at, (len(mine), 1)))
                sides = {self.at[j][3] for j, _ in on}
                if self.pb.through and len(sides) == 1 and not self.thru[i] and not any(self.thru[j] for j, _ in on):
                    side[1 - sides.pop()] += self.pb.through
        for k in self.rules_of[i]:
            a, pa, b, pb, rule = self.rules[k]
            j, mine, its = (b, pa, pb) if a == i else (a, pb, pa)
            if self.at[j]:
                bounds = rule.lower, rule.upper, self.weight[k]
                side[1 - self.at[j][3]] += self.weight[k] * self.apart[k]
                boxes.append((*self.around[j], *bounds)) if mine is None else pins.append((mine, *self.pins[j][its], *bounds))
        own, to, pins, off = np.concatenate([*own, []]).astype(int), np.concatenate([*to, np.zeros((0, 2))]), np.array(pins).reshape(-1, 6), self.off[i]
        mine = pins[:, 0].astype(int)
        return Ties(to, off[:, own, 0] - to[:, 0], off[:, own, 1] - to[:, 1], first, np.array(heavy)[:, None], side,
                    off[:, mine, 0] - pins[:, 1], off[:, mine, 1] - pins[:, 2], pins[:, 3:].T[..., None], np.array(boxes).reshape(-1, 7).T[..., None])

    def _costs(self, i, rows, grids, ties, goal):
        """(what wire, changes of side, rules and goal cost at each of these places, the places as x, y, turn, side)."""
        x, y, t, s = (np.empty(len(rows)) for _ in range(4))
        for g, (turn, side, xs, ys, _) in enumerate(grids):
            m = rows[:, 0] == g
            x[m], y[m], t[m], s[m] = xs[rows[m, 2]], ys[rows[m, 1]], turn, side
        t, s = t.astype(int), s.astype(int)
        way, cost = 2 * t + s, ties.side[s]
        if goal:
            cost += np.hypot(x - goal[0], y - goal[1]) + EPS * 10 * (t != goal[2])
        many = max(AT_ONCE // max(len(ties.to), 1), 1)
        for k in range(0, len(x) if ties.first else 0, many):
            k = slice(k, k + many)
            d = (x[k] + ties.x[way[k]].T) ** 2 + (y[k] + ties.y[way[k]].T) ** 2
            cost[k] += (ties.heavy * np.sqrt(np.minimum.reduceat(d, ties.first))).sum(0)
        lower, upper, weight = ties.pin_rules
        if len(lower):
            v = np.hypot(x + ties.pin_x[way].T, y + ties.pin_y[way].T)
            cost += (weight * np.maximum(np.maximum(lower - v, v - upper), 0)).sum(0)
        *of, lower, upper, weight = ties.boxes
        if len(lower):
            v = gap(moved(self.box[i][way].T, x, y), of)
            cost += (weight * np.maximum(np.maximum(lower - v, v - upper), 0)).sum(0)
        return cost, [x, y, t, s]

    def _free(self, i, others) -> list:
        """[(turn, side, xs, ys, free[y, x])]: where on the grid body i keeps every gap it must to `others`,
        on the side of those it has to be level with: two sides apart no search of a few bodies at a time brings them together again."""
        b, out = self.pb.bodies[i], []
        level = {self.on[j] for k in self.rules_of[i] if self.apart[k] for j in (self.rules[k][0], self.rules[k][2]) if j != i and self.at[j]} & set(b.sides)
        others = np.array(others, int)
        theirs = [self.pegs[j][2 * self.at[j][2] + self.at[j][3]] + (self.at[j][:2] * 2) for j in others if j in self.pegs]
        theirs, full = np.concatenate(theirs) if theirs else None, np.array([j for j in others if not (b.over and self.fixed[j])], int) if i in self.pegs else None
        for side in b.sides if not level else level if len(level) == 1 else ():
            for turn in b.turns:
                mine = self.boxes(i, (0, 0, turn, side))
                for xs, ys, still in self._grid(i, turn, side):
                    free = still
                    for on, box in mine.items():
                        least = self.need[i, others] * (self.on[others] == side) if on == side else 0
                        free = free & ~_covered(xs, ys, box, self.solid[on, others], least)
                        if theirs is not None:
                            free = free & ~_covered(xs, ys, box, theirs, 0)
                    for box in self.pegs[i][2 * turn + side] if i in self.pegs else ():
                        for on in (0, 1):
                            free = free & ~_covered(xs, ys, box, self.solid[on, full], 0)
                    if free.any():
                        out.append((turn, side, xs, ys, free))
        return out

    def _grid(self, i, turn, side) -> list:
        """[(xs, ys, free)] for body i turned so, before any other body is looked at: the border, its lines and what is shut."""
        if (i, turn, side) in self.grids:
            return self.grids[i, turn, side]
        b, pb, step = self.pb.bodies[i], self.pb, self.pb.step
        mine, area = tuple(self.box[i][2 * turn + side].tolist()), b.inside or pb.box
        back = tuple(self.back[i][2 * turn + side].tolist()) if b.back else None
        feet = tuple(box_at(f, turn, side) for f in b.feet) if b.hangs or b.lines or any(on == side or back and deep for on, _, *deep in pb.bare) else ()
        pegs = tuple(box_at(g, turn, side) for g in b.pegs)
        rim = feet if b.hangs else (mine, *pegs)
        reach = tuple(f(r[k] for r in rim) for k, f in enumerate((min, min, max, max)))
        key = mine, back, feet, pegs, b.over, b.hangs, area, b.lines, turn, side
        got = pb.grids.get(key)       # bodies alike share it
        if got is None:
            got = []
            for axis, value in [(a, v) for a, v, t in b.lines if t == turn] if b.lines else [(None, 0)]:
                xs, ys = (np.array([value]) if axis == k else np.arange(math.ceil((area[k] - reach[k]) / step - EPS), math.floor((area[k + 2] - reach[k + 2]) / step + EPS) + 1) * step
                          for k in (0, 1))
                free = np.ones((len(ys), len(xs)), bool)
                inset = pb.inset - EPS if axis is None else -EPS        # what stands on a line at the border reaches over it, but no foot stands in a notch there
                for box in () if not pb.border or not free.size else rim if axis is None else feet:
                    reached = xs[0] + box[0], ys[0] + box[1], xs[-1] + box[2], ys[-1] + box[3]
                    near = [e for ring in (pb.border, *pb.cuts) for e in zip(ring, [*ring[1:], ring[0]])
                            if gap(reached, (min(e[0][0], e[1][0]), min(e[0][1], e[1][1]), max(e[0][0], e[1][0]), max(e[0][1], e[1][1]))) < max(inset, 0) + 2 * EPS]
                    if not near:        # so far from the border that the whole of it is within or none is
                        free &= _within(pb.border, xs[:1] + box[0], (ys[:1] + box[1])[:, None], pb.cuts)
                        continue
                    for cx in box[::2]:
                        for cy in box[1::2]:
                            free &= _within(pb.border, xs + cx, (ys + cy)[:, None], pb.cuts)
                    for p, q in near:         # a notch between its corners, or a border too near
                        free &= ~_meets(p, q, xs, ys, box, inset)
                for on, box in pb.shut:
                    if on in (None, side):
                        _shut(free, xs, ys, mine, box, 0)
                    if back and on in (None, 1 - side):
                        _shut(free, xs, ys, back, box, 0)
                    for peg in pegs if not b.over else ():
                        _shut(free, xs, ys, peg, box, 0)
                for on, box, *deep in pb.bare if feet else ():
                    for foot in feet if on == side and (deep or not b.over) or back and deep else ():
                        _shut(free, xs, ys, foot, box, 0)
                got.append((xs, ys, free))
            pb.grids[key] = got
        self.grids[i, turn, side] = got
        return got

    def answer(self) -> dict:
        w = self._wires(range(len(self.nets)))
        return {"at": {b.name: a for b, a in zip(self.pb.bodies, self.at) if a}, "left": [b.name for b, a in zip(self.pb.bodies, self.at) if not a],
                "off": [(r[4], round(self.value(k), 2), round(self.missed(k), 2)) for k, r in enumerate(self.rules) if self.missed(k) >= 1e-2 and r[4].hard],
                "values": [(r[4], self.value(k)) for k, r in enumerate(self.rules)],
                "wire": round(float(np.hypot(w[:, 0] - w[:, 2], w[:, 1] - w[:, 3]).sum()), 1), "crossings": int(_cross(w, w).sum()) // 2, "rank": self.rank()}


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


def _long(w) -> float:
    return float(np.hypot(w[:, 0] - w[:, 2], w[:, 1] - w[:, 3]).sum())


def _near(a, b) -> np.ndarray:
    """Those wires of b that don't lie wholly beside all of a: the others cross none of them."""
    if not len(a):
        return b[:0]
    x0, y0, x1, y1 = a[:, ::2].min(), a[:, 1::2].min(), a[:, ::2].max(), a[:, 1::2].max()
    ax, ay, bx, by = b.T
    return b[(np.maximum(ax, bx) > x0) & (np.minimum(ax, bx) < x1) & (np.maximum(ay, by) > y0) & (np.minimum(ay, by) < y1)]


def _crossings(a, b) -> int:
    return int(_cross(a, _near(a, b)).sum())


def _cross(a, b) -> np.ndarray:
    """[a, b] whether these wires cross. Ends that touch are no crossing."""
    ax, ay, bx, by = (a[:, None, k] for k in range(4))
    cx, cy, dx, dy = (b[None, :, k] for k in range(4))
    ux, uy, vx, vy = bx - ax, by - ay, dx - cx, dy - cy
    ca, cb = ux * ay - uy * ax, vx * cy - vy * cx
    c, d = ux * cy - uy * cx - ca, ux * dy - uy * dx - ca
    e, f = vx * ay - vy * ax - cb, vx * by - vy * bx - cb
    return (c * d < -EPS) & (e * f < -EPS)


def _row(grids, place) -> tuple | None:
    """Which point of which grid that place is, None where it isn't free."""
    x, y, t, s = place
    for g, (turn, side, xs, ys, free) in enumerate(grids):
        m, n = int(ys.searchsorted(y - EPS)), int(xs.searchsorted(x - EPS))
        if (turn, side) == (t, s) and m < len(ys) and n < len(xs) and math.dist((xs[n], ys[m]), (x, y)) < EPS and free[m, n]:
            return g, m, n
    return None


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


def _covered(xs, ys, mine, others, least) -> np.ndarray:
    """[y, x] the grid points at which box `mine` would be nearer than `least` to one of `others`: each covers a rectangle of them, whose
    corners are counted in and out."""
    x0, x1 = xs.searchsorted(others[:, 0] - least - mine[2] + EPS), xs.searchsorted(others[:, 2] + least - mine[0] - EPS)
    y0, y1 = ys.searchsorted(others[:, 1] - least - mine[3] + EPS), ys.searchsorted(others[:, 3] + least - mine[1] - EPS)
    some = (x0 < x1) & (y0 < y1)
    x0, x1, y0, y1 = x0[some], x1[some], y0[some], y1[some]
    edge = np.zeros((len(ys) + 1, len(xs) + 1), np.int32)
    for y, x, one in ((y0, x0, 1), (y1, x1, 1), (y0, x1, -1), (y1, x0, -1)):
        np.add.at(edge, (y, x), one)
    return edge.cumsum(0).cumsum(1)[:-1, :-1] > 0


def _meets(p, q, xs, ys, mine, far) -> np.ndarray:
    """[y, x] the grid points at which box `mine`, let out by `far`, meets the line from p to q: neither the axes nor the line's own side part them."""
    x0, x1, y0, y1 = xs + mine[0] - far, xs + mine[2] + far, (ys + mine[1] - far)[:, None], (ys + mine[3] + far)[:, None]
    dx, dy = q[0] - p[0], q[1] - p[1]
    near = (x0 < max(p[0], q[0])) & (x1 > min(p[0], q[0])) & (y0 < max(p[1], q[1])) & (y1 > min(p[1], q[1]))
    side = dx * ((y0 + y1) / 2 - p[1]) - dy * ((x0 + x1) / 2 - p[0])
    return near & (np.abs(side) < (np.abs(dx) * (y1 - y0) + np.abs(dy) * (x1 - x0)) / 2)


def _within(border, x, y, cuts=()) -> np.ndarray:
    """Whether the points lie inside the polygon and in none that is cut out of it: a ray from there meets their lines an odd number of times."""
    on = np.zeros(np.broadcast(x, y).shape, bool)
    for (x1, y1), (x2, y2) in (e for ring in (border, *cuts) for e in zip(ring, [*ring[1:], ring[0]])):
        if y1 != y2:
            on ^= ((y1 > y) != (y2 > y)) & (x < (x2 - x1) * (y - y1) / (y2 - y1) + x1)
    return on
