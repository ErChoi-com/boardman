"""Room for the vias under a chip whose pads are a grid (BGA): what has to leave its inner pads can only go down between them.

    places   the middle of every four pads, and every spot of the grid that has no pad. A via goes there if
             pitch / sqrt(2) >= half a pad + clearance + half a via; with a finer pitch than that there are none, and nothing to keep
    who      a supply or ground pad that isn't on the outer row (neighbours of one net share: one via for two), and each signal pad
             too far in to leave between the others on its own side: rows that get out = 1 + tracks that fit between two pads
    shut     a place that a pad of a part on the other side covers, with the clearance. A pad of the same net only shuts what lies under it
    lost     pads left without a place when every other has one of its own: the largest matching (Kuhn), so that no two count on the same place

A pad that is lost can't be routed, so each counts as LOST_MM of a limit. Every place that is shut costs `via_weight` besides: the more
that stay open, the more ways the router has."""
from __future__ import annotations

import math

from . import part as P
from . import place_limits as L

LOST_MM = 1.0           # mm of a missed limit that one pad without a via comes to
ROWS = 4                # a grid of at least so many rows and columns


@L.upper("escape", "the pitch and pads of the chip and the board's via: pitch / sqrt(2) >= half a pad + clearance + half a via", "via place")
def rows(bd):
    """No distance between two parts, so no row: ViaRoom counts the pads that are left without a place."""
    return ()


class Under:
    """One chip's via places, in its own coordinates, and which of its pads want one."""
    def __init__(self, q, tech: dict):
        self.q, half, self._at = q, tech["via"] / 2, (None, [])
        at = {}
        for pd in q.pads:
            at.setdefault((round(pd["lx"], 2), round(pd["ly"], 2)), pd)
        xs, ys = sorted({x for x, _ in at}), sorted({y for _, y in at})
        self.places, self.want = [], []
        if min(len(xs), len(ys)) < ROWS or len(at) < 0.4 * len(xs) * len(ys) or any(pd.get("type") == "tht" for pd in q.pads):
            return
        step = min(b - a for v in (xs, ys) for a, b in zip(v, v[1:]))
        if any(abs(round((b - a) / step) - (b - a) / step) > 0.1 for v in (xs, ys) for a, b in zip(v, v[1:])):
            return
        pad = max(max(pd.get("w", 0), pd.get("h", 0)) for pd in at.values())
        spare = step / math.sqrt(2) - pad / 2 - tech["clearance"] - half
        if spare < -1e-6:
            return
        nx, ny = round((xs[-1] - xs[0]) / step) + 1, round((ys[-1] - ys[0]) / step) + 1
        has = {(round((x - xs[0]) / step), round((y - ys[0]) / step)): pd for (x, y), pd in at.items()}
        spot = {}
        for i in range(-1, nx):         # between four, the row outside the last pads too
            for j in range(-1, ny):
                if any((i + a, j + b) in has for a in (0, 1) for b in (0, 1)):
                    spot[i + .5, j + .5] = len(self.places)
                    self.places.append((xs[0] + (i + .5) * step, ys[0] + (j + .5) * step))
        for i in range(nx):
            for j in range(ny):
                if (i, j) not in has:
                    spot[i, j] = len(self.places)
                    self.places.append((xs[0] + i * step, ys[0] + j * step))
        self.near = half + tech["clearance"] - min(spare, tech["clearance"])     # a via may stand off the middle by what is to spare
        self.over = half - min(spare, half)
        out = 1 + max(0, math.floor((step - pad - tech["clearance"]) / (tech["track"] + tech["clearance"]) + 1e-6))
        seen = set()
        for (i, j), pd in sorted(has.items()):
            net, deep = pd.get("net") or "", min(i, j, nx - 1 - i, ny - 1 - j)
            if not net or net.startswith("unconnected-") or (i, j) in seen:
                continue
            fed = P.is_ground(net) or P.is_power(net)
            if deep < (1 if fed else out):
                continue
            group, todo = [], [(i, j)]
            while todo:
                k = todo.pop()
                if k in seen or k not in has or has[k].get("net") != net or not fed and k != (i, j):
                    continue
                seen.add(k)
                group.append(k)
                todo += [(k[0] + 1, k[1]), (k[0] - 1, k[1]), (k[0], k[1] + 1), (k[0], k[1] - 1)]
            ways = sorted({spot[a + u, b + v] for a, b in group for u, v in ((.5, .5), (.5, -.5), (-.5, .5), (-.5, -.5), (1, 0), (-1, 0), (0, 1), (0, -1)) if (a + u, b + v) in spot})
            self.want += [(net, ways, pd.get("num"))] * math.ceil(len(group) / 2)
        self.useful = {s for _, ways, _ in self.want for s in ways}
        self.reach = max(math.hypot(x, y) for x, y in self.places) + self.near

    def stand(self) -> list:
        q = self.q
        at = q.x, q.y, q.rot, q.side
        if self._at[0] != at:
            self._at = at, [(q.x + dx, q.y + dy) for dx, dy in (q.ltf(x, y, q.rot) for x, y in self.places)]
        return self._at[1]

    def shuts(self, p, x=None, y=None, rot=None, side=None, at=None) -> dict:
        """{place: the net that may still use it, or None for nobody} of part p there."""
        side = side or p.side
        x, y, rot = (p.x, p.y, p.rot) if x is None else (x, y, rot)
        if p is self.q or not self.want or side == self.q.side and not p.through():
            return {}
        r = p.solid_rect(x, y, rot, side)
        q, far = self.q, self.reach
        if r[0] > q.x + far or r[2] < q.x - far or r[1] > q.y + far or r[3] < q.y - far:
            return {}
        out: dict = {}
        at = at or self.stand()
        for pd in p.pads:
            if side == q.side and pd.get("type") not in ("tht", "npth"):
                continue
            cx, cy = p.pad_pos(pd, x, y, rot, side)
            w, h = pd.get("w", 0) / 2, pd.get("h", 0) / 2
            if rot % 180 == 90:
                w, h = h, w
            for s in self.useful:
                sx, sy = at[s]
                dx, dy = max(abs(sx - cx) - w, 0.0), max(abs(sy - cy) - h, 0.0)
                if dx >= self.near or dy >= self.near:
                    continue
                d = math.hypot(dx, dy)
                if d < self.over - 1e-6:
                    out[s] = None
                elif d < self.near - 1e-6:
                    net = pd.get("net")
                    out[s] = net if net and out.get(s, net) == net else None
        return out

    def lost(self, shut: dict) -> list:
        """The pads that get no place of their own. shut: {place: net that may still use it, or None}."""
        own: dict = {}
        ways = [[s for s in w if s not in shut or shut[s] is not None and shut[s] == net] for net, w, _ in self.want]

        def give(k, seen) -> bool:
            for s in ways[k]:
                if s not in own:
                    own[s] = k
                    return True
            for s in ways[k]:
                if s not in seen:
                    seen.add(s)
                    if give(own[s], seen):
                        own[s] = k
                        return True
            return False
        return [self.want[k] for k in sorted(range(len(ways)), key=lambda k: len(ways[k])) if not give(k, set())]


def _join(sets) -> dict:
    out: dict = {}
    for one in sets:
        for s, net in one.items():
            out[s] = net if s not in out or out[s] == net else None
    return out


class ViaRoom:
    """The via places under all grid chips of a board, kept up as parts move."""
    def __init__(self, parts, rules: dict, tech: dict | None):
        self.parts, self.weight = parts, rules["via_weight"]
        on = tech is not None and rules["bounds"] == "formula" and "escape" not in rules["without"]
        self.chips = {u.q.ref: u for u in (Under(q, tech) for q in parts) if u.want} if on else {}
        self.measure()

    def measure(self) -> None:
        """All of it again from the parts as they stand."""
        self.shut, self.off = {}, {}
        for ref, u in self.chips.items():
            at = u.stand() if u.q.placed else None
            self.shut[ref] = {p.ref: s for p in self.parts if p.placed and at and (s := u.shuts(p, at=at))}
            self.off[ref] = self._sum(u, self.shut[ref])

    def _sum(self, u, shut) -> tuple[int, int]:
        one = _join(shut.values())
        return len(u.lost(one)), len(one)

    @property
    def lost(self) -> int:
        return sum(n for n, _ in self.off.values())

    @property
    def cost(self) -> float:
        return self.weight * sum(n for _, n in self.off.values())

    def by(self, moved) -> dict | None:
        """{chip: (what each part shuts, (lost, shut))} where these parts, which stand where they are to go, change it."""
        new = {}
        for ref, u in self.chips.items():
            was = self.shut[ref]
            if any(p is u.q for p in moved):
                at = u.stand()
                now = {p.ref: s for p in self.parts if p.placed and (s := u.shuts(p, at=at))}
            else:
                now = None
                for p in moved:
                    s = u.shuts(p)
                    if s != was.get(p.ref, {}):
                        now = dict(was) if now is None else now
                        now.pop(p.ref, None)
                        if s:
                            now[p.ref] = s
            if now is not None and now != was:
                new[ref] = now, self._sum(u, now)
        return new or None

    def change(self, new) -> tuple[int, float]:
        """(pads lost, cost) more than before."""
        return (sum(o[0] - self.off[r][0] for r, (_, o) in new.items()), self.weight * sum(o[1] - self.off[r][1] for r, (_, o) in new.items())) if new else (0, 0.0)

    def keep(self, new) -> None:
        for ref, (shut, off) in (new or {}).items():
            self.shut[ref], self.off[ref] = shut, off

    def beside(self, p, x, y, rot, side) -> float:
        """What part p would shut there, by the weight: for a choice among places before the whole is looked at."""
        return self.weight * sum(len(u.shuts(p, x, y, rot, side)) for u in self.chips.values()) if self.chips else 0.0

    def misses(self) -> set[str]:
        """The parts that stand on the places which the pads left without one could use."""
        return {r for ref, u in self.chips.items() if self.off[ref][0]
                for want in (set().union(*(ways for _, ways, _ in u.lost(_join(self.shut[ref].values())))),) for r, s in self.shut[ref].items() if want & s.keys()}

    def short(self, ref: str) -> list:
        """[(net, pad)] of that chip without a via's place."""
        return [(net, num) for net, _, num in self.chips[ref].lost(_join(self.shut[ref].values()))]

    def missed(self) -> list[dict]:
        """As kept.missed says a missed limit: one for each chip with pads that no via can reach."""
        return [{"bound": "escape", "what": f"no room for a via at pad{'s' if len(gone) > 1 else ''} " + ", ".join(str(num) for _, num in gone),
                 "parts": [ref, *sorted(r for r in self.misses() if r in self.shut[ref])], "wanted_mm": round(self.chips[ref].near, 2), "reached_mm": 0.0,
                 "means": "the parts on the other side cover the places between its pads; what isn't on its outer rows can't be joined"}
                for ref in self.chips for gone in (self.short(ref),) if gone]
