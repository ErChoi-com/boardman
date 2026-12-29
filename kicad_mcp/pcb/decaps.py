"""The decoupling capacitors of one chip as a block of their own, laid out exactly inside the whole board's search.

The outer search (placer.py, place_anneal.py) moves chips and all other parts; a chip's capacitors go where it goes, and which
of them serves which supply pin, where and which way round, is worked out here each time the block is laid out again.

    given    the chip where it stands, everything else round it, the capacitors C of its rails
    choose   for each capacitor c a supply pin p of its rail and a place there that is free
    least    sum over c of  w(c) d(c, p)  +  limit_weight for each mm past the farthest it may stand  +  the room the place
             misses beside its other neighbours  +  SHARED for each capacitor that shares a pin while another of its rail has none
             d: from pin to pad, which the loop's inductance goes by (L' per mm of track over its plane)
             w: decap_max_mm / the most it may stand off (a reservoir stands farther), and sqrt(least farads / its farads)
                among the rest: the smallest resonates highest, so it stands nearest
    where    no two overlap, or come closer than the least gaps allow

Places are a fine grid's round each pin, nearest first. The best choice is found by branch and bound: the cheapest free place of
the kind of capacitor with the least choice is taken, or ruled out, and a branch is dropped once the cheapest places left,
clashes among them forgiven, can't beat the best so far. NODES caps the work; `exact` says whether that cut the last one short, so that a better one may be left."""
from __future__ import annotations

import math

import numpy as np

from . import part as P
from . import part_gaps as SP

PLACES = 6              # free places kept for each pin and each kind of capacitor: the nearest ones,
FARTHER = 12            # ... then that many more, each APART from those kept before
APART = 1.4             # mm
STEP = 2                # their grid is this many times as fine as the placer's
REACH = 2.0             # mm looked at beyond the farthest that a capacitor may stand
SHARED = 3000.0         # mm of wiring that a second capacitor on one pin costs while a pin of the rail has none: as 3 mm of a limit
NODES = 200, 1000, 20000            # branches looked at for one block


def match(cost: list[list[float]]) -> list[int]:
    """The column for each row that makes the sum least, no column twice (rows <= columns): the Hungarian method."""
    n, m = len(cost), len(cost[0]) if cost else 0
    u, v, at, way = [0.0] * (n + 1), [0.0] * (m + 1), [0] * (m + 1), [0] * (m + 1)
    for i in range(1, n + 1):
        at[0], j0 = i, 0
        least, used = [math.inf] * (m + 1), [False] * (m + 1)
        while at[j0]:
            used[j0], i0, d, j1 = True, at[j0], math.inf, 0
            for j in range(1, m + 1):
                if not used[j]:
                    c = cost[i0 - 1][j - 1] - u[i0] - v[j]
                    if c < least[j]:
                        least[j], way[j] = c, j0
                    if least[j] < d:
                        d, j1 = least[j], j
            for j in range(m + 1):
                if used[j]:
                    u[at[j]] += d
                    v[j] -= d
                else:
                    least[j] -= d
            j0 = j1
        while j0:
            at[j0], j0 = at[way[j0]], way[j0]
    out = [0] * n
    for j in range(1, m + 1):
        if at[j]:
            out[at[j] - 1] = j - 1
    return out


def supply_pad(c, net):
    return next(pd for pd in c.pads if pd.get("net") == net)


def blocks_of(parts) -> dict[str, list]:
    """{chip: its decoupling capacitors that may move and whose pin nobody named}."""
    out: dict[str, list] = {}
    for p in parts:
        if p.role == "decap" and p.anchor and not p.fixed and not p.near:
            out.setdefault(p.anchor[0].ref, []).append(p)
    return out


def weights(caps, rules) -> dict[str, float]:
    """{ref: how much its distance counts} of one chip's capacitors."""
    small: dict = {}
    farads = {c.ref: P.cap_farads(c.value) or rules["unknown_cap_uf"] * 1e-6 for c in caps}
    for c in caps:
        net = c.anchor[1]["net"]
        small[net] = min(small.get(net, farads[c.ref]), farads[c.ref])
    out = {}
    for c in caps:
        most = P.decap_limit(c, rules)
        out[c.ref] = rules["decap_max_mm"] / most if most > rules["decap_max_mm"] else math.sqrt(small[c.anchor[1]["net"]] / farads[c.ref])
    return out


def toll(d: float, w: float, most: float, rules) -> float:
    """What it costs a capacitor to stand d mm off its pin, in mm of wiring: more for each mm past the farthest it may."""
    return rules["anchor_weight"] * w * d + rules["limit_weight"] * max(0.0, d - most)


def pair_up(parts, rules) -> None:
    """Give each capacitor of a placed board the pin it serves best where it stands, by the same sum as Blocks."""
    for caps in blocks_of(parts).values():
        w = weights(caps, rules)
        for net in sorted({c.anchor[1]["net"] for c in caps}):
            mine = sorted((c for c in caps if c.anchor[1]["net"] == net), key=lambda c: c.ref)
            q = mine[0].anchor[0]
            pins = [pd for pd in q.pads if pd.get("net") == net]
            fair = math.ceil(len(mine) / len(pins))
            cost = [[toll(math.dist(c.pad_pos(supply_pad(c, net)), q.pad_pos(pd)), w[c.ref], P.decap_limit(c, rules), rules) + (SHARED * w[c.ref] if k >= fair else 0.0)
                     for k in range(len(mine)) for pd in pins] for c in mine]
            for c, j in zip(mine, match(cost)):
                c.anchor = q, pins[j % len(pins)]


class Blocks:
    def __init__(self, pl):
        self.pl = pl
        self.of = blocks_of(pl.parts)
        self.refs = {c.ref for caps in self.of.values() for c in caps}
        self.exact, self.solved = True, 0
        self._near: dict = {}
        self.w = {ref: w for caps in self.of.values() for ref, w in weights(caps, pl.rules).items()}

    def _most(self, c) -> float:
        return self.pl.most.get(c.ref) or P.decap_limit(c, self.pl.rules)

    def off(self, c) -> float:
        """What it costs that c stands off the pin it serves, in mm of wiring."""
        q, pd = c.anchor
        via = self.pl.rules["side_change_mm"] if c.side != q.side else 0.0
        return self.pl.rules["anchor_weight"] * self.w[c.ref] * (math.dist(c.pad_pos(supply_pad(c, pd["net"])), q.pad_pos(pd)) + via)

    def missed(self, caps) -> bool:
        """Whether one of a chip's capacitors stands farther off its pin than it may."""
        return any(math.dist(c.pad_pos(supply_pad(c, c.anchor[1]["net"])), c.anchor[0].pad_pos(c.anchor[1])) > self._most(c) + 1e-6 for c in caps)

    def unserved(self) -> float:
        """How many pins have no capacitor while another of their rail has more than its share, counted by the capacitors' weight."""
        tot = 0.0
        for caps in self.of.values():
            on: dict = {}
            for c in caps:
                on.setdefault(c.anchor[1]["net"], {}).setdefault(id(c.anchor[1]), []).append(self.w[c.ref])
            for net, by in on.items():
                pins = sum(pd.get("net") == net for pd in caps[0].anchor[0].pads)
                fair = math.ceil(sum(map(len, by.values())) / pins)
                tot += sum(sum(sorted(w)[:len(w) - fair]) for w in by.values() if len(w) > fair)
        return tot

    def _around(self, q, c, side) -> list:
        """[(mm, pin index, dx, dy, rotation)] for a capacitor shaped as c round q's pins, clear of q itself, nearest first; from q's
        origin, on a grid STEP times as fine as the placer's."""
        g, net = self.pl.grid / STEP, c.anchor[1]["net"]
        fx, fy = round(q.x % g, 4), round(q.y % g, 4)
        key = q.ref, q.rot % 360, q.side, fx, fy, side, net, c.fpid, c.pads[0].get("net") == net, P.decap_limit(c, self.pl.rules)
        got = self._near.get(key)
        if got is not None:
            return got
        got = []
        pad, reach = supply_pad(c, net), max(self._most(c), P.decap_limit(c, self.pl.rules)) + REACH
        keep = 12 * STEP ** 2 * (PLACES + FARTHER)
        floor = max((f for o, _, f, _ in self.pl.room.held.get(c.ref, ()) if o is q), default=0.0) if side == q.side else 0.0
        gap, body, solid = self.pl._gap(c, q), q.rect(), q.solid_rect()
        notched = side == q.side and (q.cut or len(q.pads) < 6)        # the space beside a small part's leads counts
        n = int(reach / g) + 1
        step = np.arange(-n, n + 1) * g
        for i, pd in enumerate(q.pads):
            if pd.get("net") != net:
                continue
            px, py = q.pad_pos(pd)
            rows = []
            for rot in (0, 90, 180, 270):
                ox, oy = c.ltf(pad["lx"], pad["ly"], rot, side)
                x, y = np.meshgrid(P.snap(px - ox, g) + step, P.snap(py - oy, g) + step, indexing="ij")
                d = np.hypot(x + ox - px, y + oy - py)
                ok = d <= reach
                if side == q.side and not notched:
                    a, b = c.rect(0, 0, rot, side), c.solid_rect(0, 0, rot, side)
                    apart = lambda r, o: (np.maximum(x + r[0] - o[2], o[0] - x - r[2]), np.maximum(y + r[1] - o[3], o[1] - y - r[3]))  # noqa: B023, E731
                    (cx, cy), (sx, sy) = apart(a, body), apart(b, solid)
                    ok &= (cx >= gap - 1e-9) | (cy >= gap - 1e-9)
                    ok &= np.hypot(np.maximum(sx, 0), np.maximum(sy, 0)) >= floor - 1e-6
                rows.append(np.stack([d[ok], x[ok], y[ok], np.full(ok.sum(), rot)], 1))
            rows = np.concatenate(rows)
            rows = np.round(rows[np.lexsort((rows[:, 3], rows[:, 2], rows[:, 1], np.round(rows[:, 0], 4)))], 4)
            kept = 0
            for d, x, y, rot in rows[:keep if not notched else None].tolist():
                if notched:
                    r = c.rect(x, y, rot, side)
                    if r[0] < body[2] + gap and body[0] < r[2] + gap and r[1] < body[3] + gap and body[1] < r[3] + gap and c.meets(q, gap, x, y, rot, side):
                        continue
                    if floor and SP.exact_gap(c.solid_rects(x, y, rot, side), q.solid_rects()) < floor - 1e-6:
                        continue
                got.append((d, i, round(x - q.x, 4), round(y - q.y, 4), int(rot)))
                kept += 1
                if kept >= keep:
                    break
        under = self.pl.vias.chips.get(q.ref) if side != q.side else None
        if under:               # under a BGA: nearest first, a via's place it covers counted as so many mm more
            mm = self.pl.rules["via_weight"] / max(self.pl.rules["anchor_weight"], 1e-6)
            got = [(d + mm * n, i, dx, dy, rot, n) for d, i, dx, dy, rot in got for n in (len(under.shuts(c, q.x + dx, q.y + dy, rot, side)),)]
        got.sort()
        self._near[key] = got
        return got

    def _choices(self, q, c, side) -> list:
        """[(cost, pin index, x, y, rotation, side, box, solid box)], the best first: places free of all that isn't in the block."""
        pl, w, most = self.pl, self.w[c.ref], self._most(c)
        via = pl.rules["side_change_mm"] if side != q.side else 0.0
        out, per = [], {}
        for d, i, dx, dy, rot, *shut in self._around(q, c, side):
            cover = shut[0] * pl.rules["via_weight"] if shut else 0.0
            d -= cover / max(pl.rules["anchor_weight"], 1e-6)
            mine = per.setdefault(i, [])
            if len(mine) >= PLACES + FARTHER or len(mine) >= PLACES and any(abs(dx - a) < APART and abs(dy - b) < APART for a, b in mine):
                continue
            x, y = round(q.x + dx, 4), round(q.y + dy, 4)
            if not pl.legal(c, x, y, rot, side) or pl.room.short(c, x, y, rot, side) > 1e-6:
                continue
            mine.append((dx, dy))
            out.append((toll(d + via, w, most, pl.rules) + cover + pl.room.beside(c, x, y, rot, side), i, x, y, rot, side, c.rect(x, y, rot, side), c.solid_rect(x, y, rot, side)))
        return out

    def solve(self, q, work=1) -> list | None:
        """[(capacitor, x, y, rotation, side, the pad of q it serves)] for q's block, or None when they don't all fit.
        The block's capacitors must be lifted (not in placed_rects). work: 0 while
        a start is looked for, 1 on the way, 2 for a layout that is done."""
        pl, caps = self.pl, self.of[q.ref]
        self.solved, self.exact = self.solved + 1, True
        kinds: dict = {}
        opts = {}
        for c in caps:
            key = c.fpid, c.anchor[1]["net"], c.pads[0].get("net") == c.anchor[1]["net"], self.w[c.ref], self._most(c), c.ref if c.ref in getattr(pl, "regions", {}) else ""
            if key not in kinds:
                kinds[key] = [], sorted((o for s in pl.sides_of(c) for o in self._choices(q, c, s)), key=lambda t: t[:6])
            kinds[key][0].append(c)
            opts[c.ref] = kinds[key][1]
            if not opts[c.ref]:
                return None
        got = None
        for apart in (pl.room.first, 0.0):      # a via's room between them where that goes
            got = got or self._least(q, [(cs, os) for _, (cs, os) in sorted(kinds.items(), key=lambda t: str(t[0]))], NODES[work], apart)
        return got and [(c, s[2], s[3], s[4], s[5], q.pads[s[1]]) for c, s in got]

    def _clashes(self, kinds, least=0.0) -> list[int]:
        """For each place, as a bit mask, the places it leaves no room for. kinds: [(capacitors alike, their places)]."""
        room, pl = self.pl.room, self.pl
        flat = [(k, s) for k, (_, os) in enumerate(kinds) for s in os]
        of = np.array([k for k, _ in flat])
        box, solid = np.array([s[6] for _, s in flat]), np.array([s[7] for _, s in flat])
        low = np.array([s[5] == "bottom" for _, s in flat])
        n = len(kinds)
        gap, floor = np.zeros((n, n)), np.zeros((n, n))
        for i, (cs, _) in enumerate(kinds):
            for j, (ds, _) in enumerate(kinds):
                a, b = cs[0], next((d for d in ds if d is not cs[0]), None)
                if b is not None:
                    gap[i, j] = pl._gap(a, b)
                    floor[i, j] = max(least, next((f for o, _, f, _ in room.held.get(a.ref, ()) if o is b), 0.0))
        apart = lambda b: np.maximum(np.maximum(b[:, None, :2] - b[None, :, 2:], b[None, :, :2] - b[:, None, 2:]), -1e9)  # noqa: E731
        d, e = apart(box), np.maximum(apart(solid), 0)
        bad = (d < gap[of][:, of][..., None] - 1e-9).all(-1) | (np.hypot(e[..., 0], e[..., 1]) < floor[of][:, of] - 1e-6)
        bad &= low[:, None] == low[None]
        np.fill_diagonal(bad, True)
        return [int.from_bytes(np.packbits(row, bitorder="little").tobytes(), "little") for row in bad]

    def _least(self, q, kinds, most, apart=0.0) -> list | None:
        """[(capacitor, place)] of the least cost, by branch and bound: the tightest kind's cheapest free place is taken, or ruled out."""
        flat = [s for _, os in kinds for s in os]
        hit, cost = self._clashes(kinds, apart), [s[0] for s in flat]
        start, groups, need, net, share = 0, [], [], [], []
        for cs, os in kinds:
            by: dict = {}
            for j, s in enumerate(os, start):
                by[s[1]] = by.get(s[1], 0) | 1 << j
            start += len(os)
            groups.append(sorted(by.items()))
            need.append(len(cs))
            net.append(cs[0].anchor[1]["net"])
            share.append(SHARED * self.w[cs[0].ref])
        fair = {n: math.ceil(sum(r for r, m in zip(need, net) if m == n) / sum(pd.get("net") == n for pd in q.pads)) for n in net}
        whole = (0.0, (1 << len(flat)) - 1, tuple(need), (), {})
        best = self._branch(whole, [math.inf, None], most, groups, cost, hit, net, fair, share)
        if best[1] is None:
            return None
        near = lambda m: sorted(range(len(best[1])), key=lambda n: math.dist(flat[best[1][n][1]][2:4], flat[best[1][m][1]][2:4]))[:4]  # noqa: E731
        while not self.exact:       # each rail, then each capacitor and the three nearest it, laid out again among the rest until none gains
            was, sets = best[0], [[n for n, (k, _) in enumerate(best[1]) if net[k] == rail] for rail in sorted(set(net))]
            for pick in sets + list(range(len(best[1]))):
                pick = near(pick) if isinstance(pick, int) else pick
                spent, free, left, on, stay = 0.0, whole[1], [0] * len(kinds), {}, []
                for n, (k, j) in enumerate(best[1]):
                    if n in pick:
                        left[k] += 1
                        continue
                    at = net[k], flat[j][1]
                    spent += cost[j] + (share[k] if on.get(at, 0) >= fair[net[k]] else 0.0)
                    on[at] = on.get(at, 0) + 1
                    free &= ~hit[j]
                    stay.append((k, j))
                best = self._branch((spent, free, tuple(left), tuple(stay), on), best, most, groups, cost, hit, net, fair, share)
            self.exact = False
            if best[0] > was - 1e-6:
                break
        hands = [iter(sorted(cs, key=lambda c: c.ref)) for cs, _ in kinds]
        return [(next(hands[k]), flat[j]) for k, j in best[1]]

    def _branch(self, root, best, most, groups, cost, hit, net, fair, share) -> list:
        """[the least cost, ((kind, place), ...)] from that root on, or `best` when nothing beats it."""
        best, nodes, stack = list(best), 0, [root]
        while stack:
            spent, free, left, taken, on = stack.pop()
            if spent >= best[0] - 1e-9:
                continue
            if not any(left):
                best = [spent, taken]
                continue
            nodes += 1
            if nodes > most and (best[1] is not None or nodes > 5 * most):
                self.exact = False
                break
            bound, pick = spent, None
            for k, r in enumerate(left):
                if not r:
                    continue
                cand = []
                for pin, mask in groups[k]:
                    m, spare = mask & free, fair[net[k]] - on.get((net[k], pin), 0)
                    for t in range(r):
                        if not m:
                            break
                        j = (m & -m).bit_length() - 1
                        cand.append((cost[j] + (share[k] if t >= spare else 0.0), j, pin))
                        m &= m - 1
                if len(cand) < r:
                    bound = math.inf
                    break
                cand.sort()
                bound += sum(c for c, _, _ in cand[:r])
                tight = (len(cand) - r, -cand[-1][0], k)
                if pick is None or tight < pick[0]:
                    pick = tight, k, cand[0]
            if bound >= best[0] - 1e-9:
                continue
            _, k, (c, j, pin) = pick
            stack.append((spent, free & ~(1 << j), left, taken, on))
            stack.append((spent + c, free & ~hit[j], (*left[:k], left[k] - 1, *left[k + 1:]), (*taken, (k, j)), {**on, (net[k], pin): on.get((net[k], pin), 0) + 1}))
        return best
