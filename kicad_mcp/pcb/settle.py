"""Where the parts of a board come to rest when all of them move at once: the start auto_place lays out from.

Every part pushes and is pulled at the same time, from many random starts side by side:

    push    two parts closer than the gap they ask for (spacing.py: the board's fair gap, heat, volts, coils) push apart by the
            area they overlap by when each is grown by half that gap, so a big part pushes hardest
    pull    each net draws its pins together, by the width and height of the box round them, smoothed (weighted average);
            what a limit holds together is drawn until it is as near as the limit says
    stay    what is locked pushes and pulls but doesn't move; a connector slides along the nearest edge; a part with a region
            stays in it; a chip carries its decoupling capacitors along as so much more area

It starts loose, so that nets sort the parts, and the push grows step by step until they stand clear of each other. Now
and then each part turns the way its pins are pulled. The best few are handed on as goals: placer.py puts every part on the
free place nearest its goal, and the annealing goes on from there.

This is how analytic chip placers work (pull: the weighted-average wire length of Hsu, Chang and Balabanov; push by a grown overlap
with a rising weight: ePlace and its followers, for boards Cypress), written anew for 20 to 300 parts, where all pairs can
be looked at and no density grid is needed."""
from __future__ import annotations

import math

import numpy as np

from . import part as P

STARTS, STEPS = 12, 320
TURN_EVERY = 40


def _turned(xy, k):
    """Offsets turned by k quarter turns, as placer.tf turns a footprint."""
    c, s = np.array([1, 0, -1, 0])[k], np.array([0, 1, 0, -1])[k]
    return np.stack([xy[..., 0] * c + xy[..., 1] * s, -xy[..., 0] * s + xy[..., 1] * c], -1)


class Field:
    """The bodies, pins and pushes of one board as arrays. A body is a part with its courtyard's middle as its place."""

    def __init__(self, pl, cons: dict):
        inside = pl.blocks.refs if pl.blocks else set()
        parts = [p for p in pl.parts if p.ref not in inside]
        self.parts, self.at = parts, {p.ref: i for i, p in enumerate(parts)}
        n = len(parts)
        self.free = np.array([not p.fixed for p in parts])
        self.box = np.array(pl.box)
        mid = lambda b: ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)  # noqa: E731
        self.off = np.array([p.ltf(*mid(p.lbox), 0) for p in parts])       # from a part's origin to its middle, unturned, as it lies on its side
        size = np.array([(p.lbox[2] - p.lbox[0], p.lbox[3] - p.lbox[1]) for p in parts])
        room, fair = pl.room, pl.room.fair
        for i, p in enumerate(parts):
            for c in (pl.blocks.of.get(p.ref, ()) if pl.blocks else ()):
                size[i] *= math.sqrt(1 + (c.area() + fair) / (size[i][0] * size[i][1]))
        self.size = size
        self.fixed_at = np.array([mid(p.rect()) for p in parts])
        self.fixed_turn = np.array([int(round(p.rot / 90)) % 4 for p in parts])
        for i, p in enumerate(parts):
            if p.fixed:         # its box as it stands: a locked part may stand at any angle
                r = p.rect()
                self.size[i] = (r[2] - r[0], r[3] - r[1]) if self.fixed_turn[i] % 2 == 0 else (r[3] - r[1], r[2] - r[0])
        need = np.zeros((n, n))
        for ref, rows in room.near.items():
            for q, *_, reach, _ in rows:
                if ref in self.at and q.ref in self.at:
                    need[self.at[ref], self.at[q.ref]] = reach
        for lim in pl.limits:
            if lim[5] == "gap" and lim[1] in self.at and lim[3] in self.at:
                i, j = self.at[lim[1]], self.at[lim[3]]
                need[i, j] = need[j, i] = max(need[i, j], lim[6])
        self.need = need
        np.fill_diagonal(self.need, 0)
        self.pair = np.ones((n, n)) - np.eye(n)
        self.pair[np.ix_(~self.free, ~self.free)] = 0
        if pl.two:              # half of what may stand on either side ends up on the other
            either = np.array([len(p.sides) > 1 for p in parts])
            self.pair[either[:, None] | either[None, :]] *= 0.5
        nets: dict = {}
        for p in parts:
            for pd in p.pads:
                net = pd.get("net")
                if net and not net.startswith("unconnected-") and not P.is_ground(net):
                    x, y = p.ltf(pd["lx"], pd["ly"], 0)
                    nets.setdefault(net, []).append((self.at[p.ref], x - self.off[self.at[p.ref]][0], y - self.off[self.at[p.ref]][1]))
        sw = {st["sw_net"] for st in pl.stages}
        rows = [(k, v) for k, v in sorted(nets.items()) if len({b for b, *_ in v}) > 1]
        self.pin_body = np.array([b for _, v in rows for b, *_ in v], int)
        self.pin_off = np.array([(x, y) for _, v in rows for _, x, y in v]).reshape(-1, 2)
        self.pin_net = np.array([i for i, (_, v) in enumerate(rows) for _ in v], int)
        self.starts = np.cumsum([0] + [len(v) for _, v in rows])[:-1]
        self.weight = np.array([pl.rules["sw_weight"] if k in sw else 1.0 for k, _ in rows])
        ties = [lim for lim in pl.limits if lim[5] == "max" and lim[1] in self.at and lim[3] in self.at]
        pad = lambda ref, i: np.array(pl.by_ref[ref].ltf(*(pl.by_ref[ref].pads[i][k] for k in ("lx", "ly")), 0)) - self.off[self.at[ref]]  # noqa: E731
        self.tie = np.array([(self.at[t[1]], self.at[t[3]]) for t in ties], int).reshape(-1, 2)
        self.tie_off = np.array([(pad(t[1], t[2]), pad(t[3], t[4])) for t in ties]).reshape(-1, 2, 2)
        self.tie_most = np.array([t[6] for t in ties])
        self.edgy = np.array([p.role == "connector" and not p.fixed and p.ref not in cons["regions"] for p in parts])
        self.region = {self.at[r]: np.array(b) for r, b in cons["regions"].items() if r in self.at and not pl.by_ref[r].fixed}
        self.flat = np.array([len(p.pads) <= 1 for p in parts])

    def halves(self, turn):
        return np.where((turn % 2 == 0)[..., None], self.size, self.size[:, ::-1]) / 2

    def held(self, at, half, edges: bool):
        """Every part inside the board or its region, connectors on the edge nearest them."""
        lo, hi = self.box[:2] + half, self.box[2:] - half
        for i, b in self.region.items():
            lo[:, i], hi[:, i] = b[:2] + half[:, i], b[2:] - half[:, i]
        mid = (lo + hi) / 2
        lo, hi = np.minimum(lo, mid), np.maximum(hi, mid)
        out = np.clip(at, lo, hi)
        if edges and self.edgy.any():
            to = np.stack([at[..., 0] - lo[..., 0], hi[..., 0] - at[..., 0], at[..., 1] - lo[..., 1], hi[..., 1] - at[..., 1]], -1)
            e = to.argmin(-1)
            for k, (axis, v) in enumerate(((0, lo), (0, hi), (1, lo), (1, hi))):
                m = self.edgy & (e == k)
                out[..., axis] = np.where(m, v[..., axis], out[..., axis])
        return np.where(self.free[None, :, None], out, self.fixed_at)

    def pull(self, at, turn, gamma):
        """(smooth wire length of each start, its slope at every pin, the pins' offsets)."""
        off = _turned(self.pin_off[None], turn[:, self.pin_body])
        xy = at[:, self.pin_body] + off
        total, slope = 0.0, np.zeros_like(xy)
        for sign in (1, -1):
            v = sign * xy
            top = np.maximum.reduceat(v, self.starts, axis=1)[:, self.pin_net]
            e = np.exp((v - top) / gamma)
            s = np.add.reduceat(e, self.starts, axis=1)
            m = np.add.reduceat(v * e, self.starts, axis=1) / s
            total = total + (m.sum(-1) * self.weight).sum(1)
            slope += sign * e * (1 + (v - m[:, self.pin_net]) / gamma) / s[:, self.pin_net] * self.weight[self.pin_net][None, :, None]
        return total, slope, off

    def push(self, at, half):
        """(mm2 the grown parts overlap by in each start, its slope at every part)."""
        d = at[:, :, None] - at[:, None]
        over = half[:, :, None] + half[:, None] + self.need[None, :, :, None] - np.abs(d)
        o = np.maximum(over, 0) * self.pair[None, :, :, None]
        both = (over[..., 0] > 0) & (over[..., 1] > 0)
        area = np.where(both, o[..., 0] * o[..., 1], 0)
        way = np.where(d >= 0, 1.0, -1.0)
        slope = np.stack([-way[..., 0] * o[..., 1] * both, -way[..., 1] * o[..., 0] * both], -1).sum(2)
        return area.sum((1, 2)) / 2, slope

    def ties(self, at, turn):
        """(mm the limits are missed by, slope at every part)."""
        slope = np.zeros_like(at)
        if not len(self.tie):
            return np.zeros(len(at)), slope
        a, b = self.tie.T
        d = at[:, a] + _turned(self.tie_off[None, :, 0], turn[:, a]) - at[:, b] - _turned(self.tie_off[None, :, 1], turn[:, b])
        r = np.sqrt((d ** 2).sum(-1)) + 1e-6
        off = np.maximum(r - self.tie_most, 0)
        g = d / r[..., None] * np.minimum(off, 1)[..., None]
        for k in range(len(a)):
            slope[:, a[k]] += g[:, k]
            slope[:, b[k]] -= g[:, k]
        return off.sum(1), slope


def settle(pl, cons: dict, seed: int, starts: int = STARTS, steps: int = STEPS) -> list[dict]:
    """[{"at": {ref: (x, y) of its courtyard's middle}, "turn": {ref: degrees}, "wire", "overlap", "missed"}], the best start first."""
    f, rng = Field(pl, cons), np.random.default_rng(seed)
    n = len(f.parts)
    if not f.free.any() or not len(f.pin_net):
        return []
    lo, hi = f.box[:2], f.box[2:]
    span = float(max(hi - lo))
    at = lo + (hi - lo) * rng.random((starts, n, 2))
    turn = np.where(f.free, rng.integers(0, 4, (starts, n)), f.fixed_turn)
    turn[:, f.flat & f.free] = 0
    at = f.held(at, f.halves(turn), False)
    m, v, force, hold = np.zeros_like(at), np.zeros_like(at), None, 4.0
    for k in range(steps):
        t = k / steps
        half = f.halves(turn)
        gamma = span * (0.08 * (1 - t) ** 2 + 0.003)
        wire, slope, off = f.pull(at, turn, gamma)
        g = np.zeros_like(at)
        for b in range(starts):
            np.add.at(g[b], f.pin_body, slope[b])
        over, away = f.push(at, half)
        missed, near = f.ties(at, turn)
        if force is None:
            force = 0.05 * np.abs(g).sum() / max(np.abs(away).sum(), 1e-9)
        force *= 1.02 if t < 0.9 else 1.04
        g += force * away + hold * near
        m = 0.9 * m + 0.1 * g
        v = 0.99 * v + 0.01 * g ** 2
        step = span * (0.03 * (1 - t) + 0.001)
        at = at - np.where(f.free[None, :, None], step * (m / (1 - 0.9 ** (k + 1))) / (np.sqrt(v / (1 - 0.99 ** (k + 1))) + 1e-9), 0)
        at = f.held(at, half, t > 0.4)
        if k % TURN_EVERY == TURN_EVERY - 1 and t < 0.85:
            want = np.zeros((4, starts, n))
            for r in range(4):          # the way round whose pins lie the way they are pulled
                o = _turned(f.pin_off[None], np.full((1, len(f.pin_body)), r))
                for b in range(starts):
                    np.add.at(want[r, b], f.pin_body, (slope[b] * o[0]).sum(-1))
            best = want.argmin(0)
            turn = np.where(f.free & ~f.flat, best, turn)
    wire, _, _ = f.pull(at, turn, span * 0.003)
    over, _ = f.push(at, f.halves(turn))
    missed, _ = f.ties(at, turn)
    order = np.argsort(wire + pl.rules["limit_weight"] * missed + over / max(pl.room.fair, 1.0))
    return [{"at": {p.ref: tuple(float(c) for c in at[b, i]) for i, p in enumerate(f.parts) if f.free[i]},
             "turn": {p.ref: int(turn[b, i]) * 90 for i, p in enumerate(f.parts) if f.free[i]},
             "wire": round(float(wire[b]), 1), "overlap": round(float(over[b]), 1), "missed": round(float(missed[b]), 1)} for b in order]
