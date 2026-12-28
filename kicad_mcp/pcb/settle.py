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
MOST, SETTLED = 2000, 0.05      # steps at most, a safeguard; an overlap at which turns and sides are left as they are
BATCH, MOST_STARTS = 6, 60
SIDE_EVERY, CROSS_EVERY, TREE_EVERY = 10, 2, 8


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
        tech = pl.tech or {}
        cell = pl.rules["settle_room"] * (tech.get("via", 0.6) + tech.get("clearance", 0.2)) ** 2
        for i, p in enumerate(parts):
            for c in (pl.blocks.of.get(p.ref, ()) if pl.blocks else ()):
                size[i] *= math.sqrt(1 + (c.area() + fair) / (size[i][0] * size[i][1]))
            joined = sum(1 for pd in p.pads if pd.get("net") and not pd["net"].startswith("unconnected-") and not P.is_ground(pd["net"]))
            if joined > 2 and cell:         # a via and its clearance for each pin that has to get away
                size[i] *= math.sqrt(1 + joined * cell / (size[i][0] * size[i][1]))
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
        self.through = np.array([bool(p.through()) for p in parts])
        self.either = np.array([pl.two and len(p.sides) > 1 and not p.fixed for p in parts])
        self.side = np.array([p.side == "bottom" for p in parts])
        self.choose = pl.two and pl.rules["settle_sides"] == "chosen" and self.either.any()
        if pl.two and not self.choose:          # half of what may stand on either side ends up on the other
            self.pair[self.either[:, None] | self.either[None, :]] *= 0.5
        if pl.sided:
            apart = (self.side[:, None] != self.side[None, :]) & ~(self.through[:, None] | self.through[None, :])
            self.pair[apart & ~(self.either[:, None] | self.either[None, :])] = 0
        self.below = np.array([pl.rules["below_weight"] * (p.lbox[2] - p.lbox[0]) * (p.lbox[3] - p.lbox[1]) for p in parts])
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

    def trees(self, at, turn):
        """The two pins each wire joins, for every start: each net's shortest tree (Prim), all starts at once. (starts, wires, 2)."""
        xy = at[:, self.pin_body] + _turned(self.pin_off[None], turn[:, self.pin_body])
        starts, ends, out = np.arange(len(at)), np.append(self.starts[1:], len(self.pin_net)), []
        for a, z in zip(self.starts, ends):
            m = z - a
            if m == 2:
                out.append(np.broadcast_to(np.array([[a, a + 1]]), (len(at), 1, 2)))
                continue
            p = xy[:, a:z]
            near = np.abs(p - p[:, :1]).sum(-1)
            to, near[:, 0] = np.zeros((len(at), m), int), np.inf
            for _ in range(m - 1):
                j = near.argmin(1)
                out.append(np.stack([a + to[starts, j], a + j], -1)[:, None])
                d = np.abs(p - p[starts, j][:, None]).sum(-1)
                nearer = (d < near) & np.isfinite(near)
                to[nearer] = np.broadcast_to(j[:, None], to.shape)[nearer]
                near = np.where(nearer, d, near)
                near[starts, j] = np.inf
        return np.concatenate(out, 1)

    def cross(self, at, turn, wires, soft):
        """(how many pairs of wires cross in each start, the slope at every part of what it takes to undo them). A crossing ends when the
        nearest of the four wire ends has been drawn back over the other wire: that end is pulled back and the other wire pushed the
        same way, the harder the less is missing (soft, mm), for what is far across is not undone by a small step."""
        xy = at[:, self.pin_body] + _turned(self.pin_off[None], turn[:, self.pin_body])
        many, slope, net = np.zeros(len(at)), np.zeros_like(at), self.pin_net
        for b in range(len(at)):
            w = wires[b]
            p, q = xy[b, w[:, 0]], xy[b, w[:, 1]]
            d = q - p
            size = np.sqrt((d ** 2).sum(-1)) + 1e-9
            normal = np.stack([-d[:, 1], d[:, 0]], -1) / size[:, None]
            # height of every wire's two ends over every other wire's line
            base = (normal * p).sum(-1)
            hp, hq = p @ normal.T - base, q @ normal.T - base
            i, j = np.nonzero((hp * hq < 0) & (hp * hq < 0).T & (net[w[:, 0]][:, None] < net[w[:, 0]][None, :]))
            many[b] = len(i)
            if not len(i):
                continue
            deep = np.stack([np.abs(hp[i, j]), np.abs(hq[i, j]), np.abs(hp[j, i]), np.abs(hq[j, i])])
            k = deep.argmin(0)
            mover, other = np.where(k < 2, i, j), np.where(k < 2, j, i)
            first = k % 2 == 0
            end = np.where(first, w[mover, 0], w[mover, 1])
            h = np.where(first, hp[mover, other], hq[mover, other])
            g = np.exp(-deep.min(0) / soft)[:, None] / soft * np.sign(h)[:, None] * normal[other]
            s = np.abs(hp[other, mover]) / (np.abs(hp[other, mover]) + np.abs(hq[other, mover]) + 1e-9)       # where along the other wire it is
            np.add.at(slope[b], self.pin_body[end], g)
            np.add.at(slope[b], self.pin_body[w[other, 0]], -g * (1 - s)[:, None])
            np.add.at(slope[b], self.pin_body[w[other, 1]], -g * s[:, None])
        return many, slope

    def meets(self, down):
        """The weight of each pair's push with the parts on these sides: none across the board, unless one goes through it."""
        same = down[:, :, None] == down[:, None]
        return self.pair[None] * (same | self.through[None, :, None] | self.through[None, None, :])

    def change_sides(self, at, half, down, force, rng):
        """Each part that may stand on either side goes where it overlaps less, once that saves more than it costs to stand below."""
        d = at[:, :, None] - at[:, None]
        over = np.maximum(half[:, :, None] + half[:, None] + self.need[None, :, :, None] - np.abs(d), 0)
        area = over[..., 0] * over[..., 1] * self.pair[None]
        here = lambda side: (area * ((down == side)[:, None, :] | self.through[None, None, :])).sum(-1) * force  # noqa: E731
        top, bottom = here(False), here(True) + self.below
        want = np.where(np.abs(top - bottom) < 1e-9, down, bottom < top)
        return np.where(self.either[None] & (rng.random(down.shape) < 0.5), want, down)

    def push(self, at, half, pair=None):
        """(mm2 the grown parts overlap by in each start, its slope at every part)."""
        d = at[:, :, None] - at[:, None]
        over = half[:, :, None] + half[:, None] + self.need[None, :, :, None] - np.abs(d)
        o = np.maximum(over, 0)
        both = (over[..., 0] > 0) & (over[..., 1] > 0)
        both = both * (self.pair[None] if pair is None else pair)
        area = o[..., 0] * o[..., 1] * both
        way = np.where(d >= 0, 1.0, -1.0)
        slope = np.stack([-way[..., 0] * o[..., 1] * both, -way[..., 1] * o[..., 0] * both], -1).sum(2)
        return area.sum((1, 2)) / 2, slope

    def better_turns(self, turn, slope):
        """Each part turned the way round whose pins lie the way they are pulled."""
        want = np.zeros((4, *turn.shape))
        for r in range(4):
            o = _turned(self.pin_off, np.full(len(self.pin_body), r))
            for b in range(len(turn)):
                np.add.at(want[r, b], self.pin_body, (slope[b] * o).sum(-1))
        return np.where(self.free & ~self.flat, want.argmin(0), turn)

    def ties(self, at, turn, held=None, cell=1.0):
        """(mm the limits are missed by, slope at every part). held: each limit's own weight, which grows here by what it is missed by."""
        slope = np.zeros_like(at)
        if not len(self.tie):
            return np.zeros(len(at)), slope
        a, b = self.tie.T
        d = at[:, a] + _turned(self.tie_off[None, :, 0], turn[:, a]) - at[:, b] - _turned(self.tie_off[None, :, 1], turn[:, b])
        r = np.sqrt((d ** 2).sum(-1)) + 1e-6
        off = np.maximum(r - self.tie_most, 0)
        if held is None:
            g = d / r[..., None] * np.minimum(off, 1)[..., None]
        else:
            held += off / cell * 0.1
            g = d / r[..., None] * (np.where(off > 0, held, 0) + np.minimum(off / cell, 1))[..., None]
        for k in range(len(a)):
            slope[:, a[k]] += g[:, k]
            slope[:, b[k]] -= g[:, k]
        return off.sum(1), slope


def relax(f, rng, starts: int, cross: float):
    """One batch of random starts brought to rest. Every weight and length follows the board and the state it is in:

        length    `cell`, the side of the square each part would have if the area were dealt out evenly
        over      how full it still is: the overlap over the parts' own area, 1 when all lie on a heap, 0 when none touch
        smooth    the nets are smoothed over cell x (over + a tenth): coarse while parts still pass through each other, fine at the end
        push      begins at a twentieth of the pull and grows, faster while the wires don't suffer and slower when they do (ePlace)
        limits    each has its own weight, which grows by what it is still missed by, in cells: the method of multipliers
        stop      when neither the overlap nor what the limits are missed by has come down for as many steps again as a tenth of those done

    Returns (at, turn, down, steps)."""
    n, lo, hi = len(f.parts), f.box[:2], f.box[2:]
    cell = math.sqrt(float(np.prod(hi - lo)) / n)
    own = float((f.size[:, 0] * f.size[:, 1])[f.free].sum()) or 1.0
    at = lo + (hi - lo) * rng.random((starts, n, 2))
    turn = np.where(f.free, rng.integers(0, 4, (starts, n)), f.fixed_turn)
    turn[:, f.flat & f.free] = 0
    down = np.where(f.either & f.choose, rng.random((starts, n)) < 0.3, f.side)
    at = f.held(at, f.halves(turn), False)
    m, v = np.zeros_like(at), np.zeros_like(at)
    force, held, before, wires, back = None, np.zeros((starts, len(f.tie))), None, None, 0.0
    best, since, k = np.full(starts, np.inf), 0, 0
    over = np.ones(starts)
    while k < MOST:
        half = f.halves(turn)
        loose = float(np.clip(over.mean(), 0, 1))
        wire, slope, _ = f.pull(at, turn, cell * (0.1 + loose))
        g = np.zeros_like(at)
        for b in range(starts):
            np.add.at(g[b], f.pin_body, slope[b])
        if f.choose and force is not None and k % TURN_EVERY == TURN_EVERY // 2 and loose > SETTLED:
            down = f.change_sides(at, half, down, force[:, None], rng)
        area, away = f.push(at, half, f.meets(down) if f.choose else None)
        over = area / own
        missed, near = f.ties(at, turn, held, cell)
        if force is None:
            force = 0.05 * np.abs(g).sum((1, 2)) / np.maximum(np.abs(away).sum((1, 2)), 1e-9)
        else:           # ePlace: up by a tenth while the wires hold, hardly when they grow by as much as a part's cell for each net
            worse = (wire - before) / (cell * max(len(f.starts), 1) * 0.01)
            force = force * np.clip(1.05 ** (1 - worse), 0.98, 1.05)
        before = wire
        if cross and k % CROSS_EVERY == 0:
            if wires is None or k % TREE_EVERY == 0:
                wires = f.trees(at, turn)
            back = cross * cell * f.cross(at, turn, wires, cell * (0.3 + loose))[1]
        g += force[:, None, None] * away + near + back
        m, v = 0.9 * m + 0.1 * g, 0.99 * v + 0.01 * g ** 2
        step = cell * (0.02 + 0.3 * loose)
        at = at - np.where(f.free[None, :, None], step * (m / (1 - 0.9 ** (k + 1))) / (np.sqrt(v / (1 - 0.99 ** (k + 1))) + 1e-9), 0)
        at = f.held(at, half, loose < 0.5)
        if k % TURN_EVERY == TURN_EVERY - 1 and loose > SETTLED:
            turn = f.better_turns(turn, slope)
        k += 1
        now = over + missed / (cell * max(len(f.tie), 1))
        gained = now < best * 0.98 - 1e-4
        best = np.minimum(best, now)
        since = 0 if gained.any() else since + 1
        if since > 20 + k // 10:
            break
    return at, turn, down, k


def settle(pl, cons: dict, seed: int, starts: int = STARTS, steps: int = STEPS) -> list[dict]:
    """[{"at": {ref: (x, y) of its courtyard's middle}, "turn", "side", "wire", "crossings", "overlap", "missed", "steps"}], the best start
    first. Batches of random starts, until one brings nothing better than those before it."""
    if pl.rules["settle"] == "fixed":
        return settle_fixed(pl, cons, seed, starts, steps)
    f, rng = Field(pl, cons), np.random.default_rng(seed)
    if not f.free.any() or not len(f.pin_net):
        return []
    cross, out, last = pl.rules["settle_cross"], [], np.inf
    cell = math.sqrt(float(np.prod(f.box[2:] - f.box[:2])) / len(f.parts))
    while len(out) < MOST_STARTS:
        at, turn, down, steps = relax(f, rng, BATCH, cross)
        wire, _, _ = f.pull(at, turn, cell * 0.01)
        over, _ = f.push(at, f.halves(turn), f.meets(down) if f.choose else None)
        missed, _ = f.ties(at, turn)
        many = f.cross(at, turn, f.trees(at, turn), cell)[0]
        score = wire + pl.rules["cross_weight"] * many + (f.below * down).sum(1) * f.choose + pl.rules["limit_weight_loose"] * missed + over / cell
        out += [{"at": {p.ref: tuple(float(c) for c in at[b, i]) for i, p in enumerate(f.parts) if f.free[i]},
                 "side": {p.ref: "bottom" if down[b, i] else "top" for i, p in enumerate(f.parts) if f.either[i]} if f.choose else {},
                 "turn": {p.ref: int(turn[b, i]) * 90 for i, p in enumerate(f.parts) if f.free[i]}, "crossings": int(many[b]), "score": round(float(score[b]), 1),
                 "wire": round(float(wire[b]), 1), "overlap": round(float(over[b]), 1), "missed": round(float(missed[b]), 1), "steps": steps} for b in range(len(at))]
        if score.min() > last * 0.99:
            break
        last = min(last, score.min())
    return sorted(out, key=lambda r: r["score"])


def settle_fixed(pl, cons: dict, seed: int, starts: int = STARTS, steps: int = STEPS) -> list[dict]:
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
    down = np.where(f.either & f.choose, rng.random((starts, n)) < 0.3, f.side)
    crossing, wires, pull_back = pl.rules["settle_cross"], None, 0.0
    for k in range(steps):
        t = k / steps
        half = f.halves(turn)
        gamma = span * (0.08 * (1 - t) ** 2 + 0.003)
        wire, slope, off = f.pull(at, turn, gamma)
        g = np.zeros_like(at)
        for b in range(starts):
            np.add.at(g[b], f.pin_body, slope[b])
        if f.choose and force is not None and k % SIDE_EVERY == 0 and t < 0.85:
            down = f.change_sides(at, half, down, force, rng)
        over, away = f.push(at, half, f.meets(down) if f.choose else None)
        missed, near = f.ties(at, turn)
        if crossing and t > 0.1 and k % CROSS_EVERY == 0:
            if wires is None or k % TREE_EVERY == 0:
                wires = f.trees(at, turn)
            pull_back = crossing * f.cross(at, turn, wires, 1.0 + 0.1 * span * (1 - t))[1]
        g += pull_back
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
    over, _ = f.push(at, f.halves(turn), f.meets(down) if f.choose else None)
    many = f.cross(at, turn, f.trees(at, turn), 1.0)[0]
    missed, _ = f.ties(at, turn)
    order = np.argsort(wire + pl.rules["cross_weight"] * many * (crossing > 0) + (f.below * down).sum(1) * f.choose + pl.rules["limit_weight"] * missed + over / max(pl.room.fair, 1.0))
    return [{"at": {p.ref: tuple(float(c) for c in at[b, i]) for i, p in enumerate(f.parts) if f.free[i]},
             "side": {p.ref: "bottom" if down[b, i] else "top" for i, p in enumerate(f.parts) if f.either[i]} if f.choose else {}, "crossings": int(many[b]),
             "turn": {p.ref: int(turn[b, i]) * 90 for i, p in enumerate(f.parts) if f.free[i]},
             "wire": round(float(wire[b]), 1), "overlap": round(float(over[b]), 1), "missed": round(float(missed[b]), 1)} for b in order]
