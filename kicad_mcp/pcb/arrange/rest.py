"""Push and pull: where the bodies come to rest when nets draw them together and their own size pushes them apart.

    start   the nets as springs: the two slowest ways that graph can swing give each body its x and y (Hall 1970), stretched over the area.
            That picture can be laid on the area in eight ways, mirrored and turned, and all eight are followed. With a seed: random places
    pull    each pin towards the middle of its net; a rule that is missed towards being kept, harder with every step it goes on being missed
            (the method of multipliers)
    push    two bodies that overlap, grown by the gap they should have, away from each other by the overlap, a little harder at every step
    turn    each body the way round in which its pins lie where they are pulled
    end     when nothing overlaps any more, or as soon as it no longer gets less

Each step takes time that grows with bodies x bodies + pins."""
from __future__ import annotations

import numpy as np

from .data import Places, Problem, box_at, cell, turned

HARDER = 1.05       # the push at each step, over the last
AGAIN = 10          # steps between two looks at the turns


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
        at = {b.name: i for i, b in enumerate(bs)}
        # a rule between boxes is taken from middle to middle, half their sizes further
        own = [(at[r.a[0]], at[r.b[0]], r, 0.0 if r.a[1] is not None else sum(float(self.half[at[e[0]], 0].mean()) for e in (r.a, r.b))) for r in pb.rules]
        self.tie = np.array([(a, b) for a, b, *_ in own], int).reshape(-1, 2)
        ends = [[(at[e[0]], *(bs[at[e[0]]].pins[e[1]][1:] if e[1] is not None else self.mid[at[e[0]], 0])) for e in ((r.a, r.b)[s] for *_, r, _ in own)] for s in (0, 1)]
        self.tie_off = [self._offsets(e) for e in ends]
        self.lower, self.upper = (np.array([getattr(r, k) + more for *_, r, more in own]) for k in ("lower", "upper"))

    def _offsets(self, rows) -> np.ndarray:
        """[pin, turn] each pin from the middle of its body."""
        return np.array([[turned((x, y), t) - self.mid[i, t] for t in range(4)] for i, x, y in rows]).reshape(-1, 4, 2)

    def start(self) -> np.ndarray:
        """[8, body, 2]"""
        n, w = self.n, np.zeros((self.n, self.n))
        for k in range(len(self.size)):
            of = np.unique(self.pin[self.net == k])
            w[np.ix_(of, of)] += 1 / (len(of) - 1)          # a net of many holds each of them less
        for a, b in self.tie:
            w[a, b] += 1
            w[b, a] += 1
        np.fill_diagonal(w, 0)
        w += 1e-3 / n * (1 - np.eye(n))         # what is joined to nothing swings with the rest
        d = w.sum(1)
        _, v = np.linalg.eigh(np.diag(d ** -.5) @ (np.diag(d) - w) @ np.diag(d ** -.5))
        xy = v[:, 1:3] * d[:, None] ** -.5
        if xy.shape[1] < 2:
            xy = np.column_stack([np.linspace(-1, 1, n)] * 2)
        order = np.argsort(np.round(xy, 6), axis=0, kind="stable")
        even = np.empty_like(xy)                # evenly over the area: only the order along each axis is taken from the picture
        for k in (0, 1):
            even[order[:, k], k] = (np.arange(n) + .5) / n - .5
        out = [np.stack([sx * even[:, k], sy * even[:, 1 - k]], -1) for k in (0, 1) for sx in (1, -1) for sy in (1, -1)]
        mid, span = (self.lo + self.hi) / 2, self.hi - self.lo
        return np.array(out) * span + mid


def _middle(b):
    return (b[0] + b[2]) / 2, (b[1] + b[3]) / 2


def _half(b):
    return (b[2] - b[0]) / 2, (b[3] - b[1]) / 2


def starts(pb: Problem, seed: int = 0) -> list[Places]:
    f = Field(pb)
    at = np.random.default_rng(seed).uniform(f.lo, f.hi, (8, f.n, 2)) if seed else f.start()
    return [[(*(at[s, i] - f.mid[i, t]).tolist(), int(t), b.sides[0]) for i, (b, t) in enumerate(zip(pb.bodies, f.turn0))] for s in range(8)]


def settle(pb: Problem, places: list[Places]) -> list[Places]:
    """Each of these eight followed until it is at rest, the best first."""
    f = Field(pb)
    n, one, body = f.n, cell(pb), np.arange(f.n)
    turn = np.array([[a[2] for a in p] for p in places])
    at = np.array([[a[:2] for a in p] for p in places]) + f.mid[body, turn]
    at = np.where(f.fixed[None, :, None], f.at0, at)
    own = 4 * f.half[:, 0].prod(1)[~f.fixed].sum() or 1.0
    push, held, least, since, step = None, np.zeros((8, len(f.tie))), np.full(8, np.inf), 0, 0
    while True:
        half = f.half[body, turn]
        d = at[:, :, None] - at[:, None]
        over = np.maximum(half[:, :, None] + half[:, None] + f.reach[None, :, :, None] - np.abs(d), 0) * (f.meet[None, ..., None] > 0)
        over = over * (over.min(-1, keepdims=True) > 0)
        area = over.prod(-1) * f.meet
        full = area.sum((1, 2)) / 2 / own
        sign = np.where(d > 0, 1.0, np.where(d < 0, -1.0, np.sign(body[:, None] - body[None])[None, ..., None]))
        away = (sign * over[..., ::-1] * f.meet[None, ..., None]).sum(2)
        # the nets
        off = f.off[np.arange(len(f.pin)), turn[:, f.pin]]
        xy = at[:, f.pin] + off
        middle = np.stack([[np.bincount(f.net, xy[s, :, k], len(f.size)) for k in (0, 1)] for s in range(8)]).transpose(0, 2, 1) / f.size[None, :, None]
        v = middle[:, f.net] - xy
        smooth = one * float(np.clip(full.mean(), .1, 1))
        v = v / np.sqrt((v ** 2).sum(-1, keepdims=True) + smooth ** 2)
        # the rules
        ends = [f.tie_off[s][np.arange(len(f.tie)), turn[:, f.tie[:, s]]] for s in (0, 1)]
        t = at[:, f.tie[:, 1]] + ends[1] - at[:, f.tie[:, 0]] - ends[0]
        far = np.sqrt((t ** 2).sum(-1)) + 1e-9
        out = np.maximum(far - f.upper, 0) - np.maximum(f.lower - far, 0)          # too far apart, or, below nought, too near
        missed = np.abs(out)
        held += missed / one * (1.0 if push is None else push[:, None] * one)
        t = t / far[..., None] * (np.sign(out) * (held + missed / one))[..., None]
        toward = np.zeros_like(at)
        for s in range(8):
            for k in (0, 1):
                toward[s, :, k] = np.bincount(f.pin, v[s, :, k], n) + np.bincount(f.tie[:, 0], t[s, :, k], n) - np.bincount(f.tie[:, 1], t[s, :, k], n)
        if push is None:
            push = np.abs(toward).sum((1, 2)) / np.maximum(np.abs(away).sum((1, 2)), 1e-9) / 10
        if step % AGAIN == AGAIN - 1 and full.mean() > .02:
            turn = _turns(f, turn, v, t)
        g = toward + push[:, None, None] * away
        long = np.sqrt((g ** 2).sum(-1, keepdims=True))
        stride = one * np.clip(full, .02, .5)[:, None, None]
        at = np.round(np.where(f.fixed[None, :, None], at, at + stride * g / (long + long.mean(1, keepdims=True) + 1e-12)), 4)
        at, turn = _held(f, at, turn, full)
        push = push * HARDER
        now = full + missed.sum(1) / one / max(len(f.tie), 1)
        since = 0 if (now < least * .98 - 1e-4).any() else since + 1
        least, step = np.minimum(least, now), step + 1
        if since > AGAIN + step // 5 or full.max() < 1e-3 and missed.max(initial=0) < 1e-3:
            break
    spread = [np.sqrt(((middle[s][f.net] - xy[s]) ** 2).sum(-1)).sum() + held[s] @ missed[s] for s in range(8)]
    at = at - f.mid[body, turn]
    return [[(*at[s, i].tolist(), int(turn[s, i]), b.sides[0]) for i, b in enumerate(pb.bodies)] for s in np.argsort(np.round(spread, 3), kind="stable")]


def _turns(f, turn, v, t):
    want = np.zeros((4, 8, f.n))
    for r in range(4):
        for s in range(8):
            want[r, s] = np.bincount(f.pin, (v[s] * f.off[:, r]).sum(-1), f.n) + np.bincount(f.tie[:, 0], (t[s] * f.tie_off[0][:, r]).sum(-1), f.n) \
                - np.bincount(f.tie[:, 1], (t[s] * f.tie_off[1][:, r]).sum(-1), f.n)
    want = np.where(f.ok.T[:, None], np.round(want, 6), -np.inf)
    return np.where(f.fixed, turn, want.argmax(0))


def _held(f, at, turn, full):
    """Everything inside, and what has lines on the nearest of them once the heap has loosened."""
    half = f.half[np.arange(f.n), turn]
    lo, hi = f.lo + half, f.hi - half
    out = np.where(f.fixed[None, :, None], at, np.clip(at, np.minimum(lo, (lo + hi) / 2), np.maximum(hi, (lo + hi) / 2)))
    for i, b in enumerate(f.pb.bodies):
        for s in range(8) if b.lines and b.at is None else ():
            if full[s] < .5:
                _, axis, value, r = min((round(abs(at[s, i, axis] - value - f.mid[i, r, axis]), 4), axis, value, r) for axis, value, r in b.lines)
                out[s, i, axis], turn[s, i] = value + f.mid[i, r, axis], r
    return out, turn
