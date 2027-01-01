"""Push and pull: where the bodies come to rest when nets draw them together and their own size pushes them apart, all at once. The way of
analytic chip placers (ePlace, DREAMPlace), as Cypress (Zhang, Agnesina and others, ISPD 2025) took it to circuit boards, for problems
small enough to look at every pair.

    start   the nets as springs: how that graph can swing. The two slowest ways give each body its x and y (Hall 1970), and that picture can
            be laid on the area in eight ways, mirrored and turned; all eight are followed. With a seed: eight chance mixes of all its
            ways to swing, each as wide as its springs let it, so that what is joined lies near each other every time
    wire    each net's width and height, smoothed (weighted average), the more so the more still overlaps
    push    two bodies that overlap, grown by the gap they should have, away from each other by the overlap. It starts weak and doubles in
            the time a body needs to cross the area
    rules   one that is missed pulls harder with every step it goes on being missed (the method of multipliers)
    turn    each body the way round in which its pins lie where they are pulled
    end     when twice that time brought neither less overlap nor less missed

Each step takes time that grows with bodies x bodies + pins."""
from __future__ import annotations

import math

import numpy as np

from .data import Places, Problem, box_at, cell, turned


class Field:
    def __init__(self, pb: Problem):
        bs, self.pb = pb.bodies, pb
        n = self.n = len(bs)
        self.fixed = np.array([b.at is not None for b in bs])
        self.mid = np.array([[_middle(box_at(b.box, t)) for t in range(4)] for b in bs])               # [body, turn] the box's middle from the origin
        self.half = np.array([[_half(box_at(b.box, t)) for t in range(4)] for b in bs])
        lo, hi = np.array(pb.box[:2]), np.array(pb.box[2:])
        self.lo = np.array([b.inside[:2] if b.inside else lo for b in bs])
        self.hi = np.array([b.inside[2:] if b.inside else hi for b in bs])
        self.turn0 = np.array([int(b.at[2]) if b.at else b.turns[0] for b in bs])
        self.at0 = np.array([np.add(b.at[:2], _middle(box_at(b.box, b.at[2], b.at[3]))) if b.at else (0, 0) for b in bs], float)
        self.ok = np.array([[t in b.turns for t in range(4)] for b in bs])
        reach = np.zeros((n, n)) if pb.need is None else pb.need
        self.reach = reach if pb.want is None else np.maximum(reach, pb.want)
        meet = np.ones((n, n)) - np.eye(n)                   # how much of two bodies is in each other's way: half where one may still change sides
        for i, a in enumerate(bs):
            for j, b in enumerate(bs):
                sa, sb = ({x.at[3]} if x.at else set(x.sides) for x in (a, b))
                if not a.back and not b.back:
                    meet[i, j] *= len(sa & sb) / (len(sa) * len(sb))
        meet[np.ix_(self.fixed, self.fixed)] = 0
        self.meet = meet
        nets: dict = {}
        for i, b in enumerate(bs):
            for net, x, y in b.pins:
                if net is not None:
                    nets.setdefault(net, []).append((i, x, y))
        nets = {k: v for k, v in nets.items() if len({i for i, *_ in v}) > 1}
        rows = [(i, x, y, k) for k, v in enumerate(nets.values()) for i, x, y in v]
        self.pin = np.array([r[0] for r in rows], int)
        self.off = self._offsets([(r[0], r[1], r[2]) for r in rows])
        self.net = np.array([r[3] for r in rows], int)
        self.size = np.bincount(self.net, minlength=len(nets)).astype(float)
        self.first = np.concatenate([[0], np.cumsum(self.size)[:-1]]).astype(int)
        self.heavy = np.array([pb.heavy.get(k, 1.0) for k in nets])
        at = {b.name: i for i, b in enumerate(bs)}
        own = [(at[r.a[0]], at[r.b[0]], r) for r in pb.rules]
        self.tie = np.array([(a, b) for a, b, _ in own], int).reshape(-1, 2)
        ends = [[(at[e[0]], *(bs[at[e[0]]].pins[e[1]][1:] if e[1] is not None else self.mid[at[e[0]], 0])) for e in ((r.a, r.b)[s] for *_, r in own)] for s in (0, 1)]
        self.tie_off = [self._offsets(e) for e in ends]
        self.boxes = np.array([r.a[1] is None for r in pb.rules], float)[:, None]        # a rule between boxes, not between pins
        self.lower, self.upper = (np.array([getattr(r, k) for r in pb.rules]) for k in ("lower", "upper"))

    def _offsets(self, rows) -> np.ndarray:
        """[pin, turn] each pin from the middle of its body."""
        return np.array([[turned((x, y), t) - self.mid[i, t] for t in range(4)] for i, x, y in rows]).reshape(-1, 4, 2)

    def start(self, rng=None) -> np.ndarray:
        """[8, body, 2]"""
        n, w = self.n, np.zeros((self.n, self.n))
        for k in range(len(self.size)):
            of = np.unique(self.pin[self.net == k])
            w[np.ix_(of, of)] += self.heavy[k] / (len(of) - 1)          # a net of many holds each of them less
        for a, b in self.tie[np.isfinite(self.upper)]:      # what only has to stay apart isn't joined
            w[a, b] += 1
            w[b, a] += 1
        np.fill_diagonal(w, 0)
        w += 1e-3 / n * (1 - np.eye(n))         # what is joined to nothing swings with the rest
        d = w.sum(1)
        slow, v = np.linalg.eigh(np.diag(d ** -.5) @ (np.diag(d) - w) @ np.diag(d ** -.5))
        v, slow = v[:, 1:] * d[:, None] ** -.5, slow[1:]
        if v.shape[1] < 2:
            v, slow = np.column_stack([np.linspace(-1, 1, n)] * 2), np.ones(2)
        if rng is None:
            xy = np.array([np.stack([sx * v[:, k], sy * v[:, 1 - k]], -1) for k in (0, 1) for sx in (1, -1) for sy in (1, -1)])
        else:           # every swing at once, each as wide as its spring lets it: what is joined lies near each other, and no two are alike
            v = v * np.sign(v[np.abs(np.round(v, 9)).argmax(0), np.arange(v.shape[1])])
            xy = np.stack([(v * slow ** -.5) @ rng.normal(size=(len(slow), 2)) for _ in range(8)])
        order = np.argsort(np.round(xy, 6), axis=1, kind="stable")          # evenly over the area: only the order along each axis is taken
        even = (np.argsort(order, axis=1, kind="stable") + .5) / n - .5
        return even * (self.hi - self.lo) + (self.lo + self.hi) / 2

    def wire(self, xy, smooth) -> np.ndarray:
        """[start, pin, 2] where to each pin's net gets shorter."""
        pull, smooth = np.zeros_like(xy), smooth[:, None, None]
        for sign in (1, -1):
            v = sign * xy
            e = np.exp((v - np.maximum.reduceat(v, self.first, axis=1)[:, self.net]) / smooth)
            s = np.add.reduceat(e, self.first, axis=1)
            mean = np.add.reduceat(v * e, self.first, axis=1) / s
            pull -= sign * e * (1 + (v - mean[:, self.net]) / smooth) / s[:, self.net]
        return pull * self.heavy[self.net][:, None]

    def overlap(self, at, half):
        """([start] the area that overlaps, [start, body, 2] how each body is pushed out of it)"""
        d, k = at[:, :, None] - at[:, None], np.arange(self.n)
        over = np.maximum(half[:, :, None] + half[:, None] + self.reach[None, :, :, None] - np.abs(d), 0) * (self.meet[None, ..., None] > 0)
        over = over * (over.min(-1, keepdims=True) > 0)
        sign = np.where(d > 0, 1.0, np.where(d < 0, -1.0, np.sign(k[:, None] - k[None])[None, ..., None]))
        return (over.prod(-1) * self.meet).sum((1, 2)) / 2, (sign * over[..., ::-1] * self.meet[None, ..., None]).sum(2)


def _middle(b):
    return (b[0] + b[2]) / 2, (b[1] + b[3]) / 2


def _half(b):
    return (b[2] - b[0]) / 2, (b[3] - b[1]) / 2


def starts(pb: Problem, seed: int = 0) -> list[Places]:
    f = Field(pb)
    at = f.start(np.random.default_rng(seed) if seed else None)
    return [[(*(at[s, i] - f.mid[i, t]).tolist(), int(t), b.sides[0]) for i, (b, t) in enumerate(zip(pb.bodies, f.turn0))] for s in range(8)]


def settle(pb: Problem, places: list[Places]) -> list[Places]:
    """Each of these followed until it is at rest."""
    f, many = Field(pb), len(places)
    n, one, body = f.n, cell(pb), np.arange(f.n)
    turn = np.array([[a[2] for a in p] for p in places])
    at = np.array([[a[:2] for a in p] for p in places]) + f.mid[body, turn]
    at = np.where(f.fixed[None, :, None], f.at0, at)
    own = 4 * f.half[:, 0].prod(1)[~f.fixed].sum() or 1.0
    across = math.ceil(math.sqrt(n))        # so many cells, or steps, from one side of the area to the other
    push, held, least, since, step = None, np.zeros((many, len(f.tie))), np.full(many, np.inf), 0, 0
    while since <= 2 * across:
        area, away = f.overlap(at, f.half[body, turn])
        full = np.minimum(area / own, 1)
        pull = f.wire(at[:, f.pin] + f.off[np.arange(len(f.pin)), turn[:, f.pin]], np.maximum(one * full, pb.step))
        ends = [f.tie_off[k][np.arange(len(f.tie)), turn[:, f.tie[:, k]]] for k in (0, 1)]
        t = at[:, f.tie[:, 1]] + ends[1] - at[:, f.tie[:, 0]] - ends[0]
        clear = np.maximum(np.abs(t) - f.boxes * (f.half[f.tie[:, 0], turn[:, f.tie[:, 0]]] + f.half[f.tie[:, 1], turn[:, f.tie[:, 1]]]), 0)
        far = np.sqrt((clear ** 2).sum(-1))
        t = np.where(far[..., None] > 0, np.sign(t) * clear, t)
        out = np.maximum(far - f.upper, 0) - np.maximum(f.lower - far, 0)          # too far apart, or, below nought, too near
        held += np.abs(out) / one if push is None else np.abs(out) * push[:, None]
        t = t / (np.sqrt((t ** 2).sum(-1, keepdims=True)) + 1e-9) * (np.sign(out) * (held + np.abs(out) / one))[..., None]
        toward = _by_body(f.pin, pull, n) + _by_body(f.tie[:, 0], t, n) - _by_body(f.tie[:, 1], t, n)
        if push is None:        # at first all of it is as strong as what pulls at one body
            push = np.abs(toward).sum((1, 2)) / np.maximum(np.abs(away).sum((1, 2)), 1e-9) / n
        if step % across == across - 1:
            turn = _turns(f, turn, pull, t)
        way = toward + push[:, None, None] * away
        long = np.sqrt((way ** 2).sum(-1, keepdims=True)) + 1e-12
        stride = np.maximum(one * full / 2, pb.step)[:, None, None]         # wide while they lie on a heap, a grid step in the end
        at = np.where(f.fixed[None, :, None], at, np.round(at + stride * way / (long + long.mean(1, keepdims=True)), 4))
        at, turn = _held(f, at, turn)
        push = push * 2 ** (1 / across)
        now = np.round(full + np.abs(out).sum(1) / one / n, 2)
        since = 0 if (now < least).any() else since + 1
        least, step = np.minimum(least, now), step + 1
    at = at - f.mid[body, turn]
    return [[(*at[s, i].tolist(), int(turn[s, i]), b.sides[0]) for i, b in enumerate(pb.bodies)] for s in range(many)]


def _by_body(who, pulls, n) -> np.ndarray:
    return np.stack([np.stack([np.bincount(who, v[:, k], n) for k in (0, 1)], 1) for v in pulls])


def _turns(f, turn, v, t):
    want = np.zeros((4, len(turn), f.n))
    for r in range(4):
        for s in range(len(turn)):
            want[r, s] = np.bincount(f.pin, (v[s] * f.off[:, r]).sum(-1), f.n) + np.bincount(f.tie[:, 0], (t[s] * f.tie_off[0][:, r]).sum(-1), f.n) \
                - np.bincount(f.tie[:, 1], (t[s] * f.tie_off[1][:, r]).sum(-1), f.n)
    want = np.where(f.ok.T[:, None], np.round(want, 6), -np.inf)
    return np.where(f.fixed, turn, want.argmax(0))


def _held(f, at, turn):
    """Everything inside, and what has lines on the nearest of them."""
    half = f.half[np.arange(f.n), turn]
    lo, hi = f.lo + half, f.hi - half
    out = np.where(f.fixed[None, :, None], at, np.clip(at, np.minimum(lo, (lo + hi) / 2), np.maximum(hi, (lo + hi) / 2)))
    for i, b in enumerate(f.pb.bodies):
        for s in range(len(at)) if b.lines and b.at is None else ():
            _, axis, value, r = min((round(abs(at[s, i, axis] - value - f.mid[i, r, axis]), 4), axis, value, r) for axis, value, r in b.lines)
            out[s, i, axis], turn[s, i] = value + f.mid[i, r, axis], r
    return out, turn
