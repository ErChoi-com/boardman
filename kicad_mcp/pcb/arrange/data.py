"""What the search is given and what it gives back: bodies with pins, nets, and conditions. Lengths are mm, turns are quarters."""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace

import numpy as np

# Where a round of the search still leaves rules missed, bodies stand in each other's way. Then the next best of the eight starts gets such a round too, and the
# better of them goes through further ones, until all are kept: on a drone's 36 x 36 mm that leaves a fifth of the mm missed. A board with room for its parts is
# done after the first.
STARTS, ROUNDS = 2, 3

# Where every body stands: [(x, y, turn, side) of each body's origin, or None], in the order of Problem.bodies. All three steps take and give this.
Places = list


@dataclass
class Body:
    name: str
    box: tuple                      # x0, y0, x1, y1 it takes, about its origin, unturned, on the side it stands on
    pins: list = field(default_factory=list)        # (net or None, x, y) about its origin
    back: tuple | None = None       # the box it takes on the other side, if it goes through
    sides: tuple = (0,)             # where it may stand: 0 the near side, 1 the far one, mirrored in y
    turns: tuple = (0, 1, 2, 3)
    at: tuple | None = None         # (x, y, turn, side): it stays there
    lines: tuple = ()               # (axis, value, turn): its origin has to lie on one of these, turned so, and it may reach over the border there
    inside: tuple | None = None     # the box it has to stay in
    open: tuple = ()                # (x, y) points under it, on the other side, that are better left free,
    clear: float = 0.0              # ... with so much round them
    feet: tuple = ()                # boxes of its pins about its origin: what may stand on nothing of Problem.bare
    hangs: bool = False             # only its feet have to stay within the border
    pegs: tuple = ()                # boxes it takes on both sides away from the rest of it: the screw holes of a display
    over: bool = False              # its pegs may come to lie on what stays: on the board's own screw holes, or where nothing else is left for it
    both: bool = False              # its pins are reached from both sides, though it takes no room on the other


@dataclass
class Rule:
    """a and b are (body, pin): the distance between the two pins; or both with pin None: the gap between the two boxes. It should lie
    between the bounds."""
    a: tuple
    b: tuple
    lower: float = 0.0
    upper: float = math.inf
    hard: bool = True               # one that isn't is a wish: it counts as so many mm of wire and no more
    level: bool = False             # the two stand on one side: on two, its upper bound is missed once more, however near they are
    tag: object = None              # the caller's own, given back with the answer

    def off(self, value):
        """How far a value lies outside the bounds."""
        return np.maximum(np.maximum(self.lower - value, value - self.upper), 0)


@dataclass
class Problem:
    box: tuple                      # x0, y0, x1, y1 to stay in
    bodies: list
    rules: list = field(default_factory=list)
    need: np.ndarray | None = None  # [body, body] the gap between their boxes that must be kept on the same side
    want: np.ndarray | None = None  # ... and the one that is wished for where there is room
    shut: list = field(default_factory=list)        # (side or None for both, box) nothing may stand on
    bare: list = field(default_factory=list)        # (side, box) a body may cover, but not with its feet; (side, box, True): nor with pins that come through there
    border: list | None = None      # corners of the area to stay in, where that is no rectangle,
    inset: float = 0.0              # ... and how far off it to stay
    step: float = 0.5               # origins lie on a grid this fine
    wire: float = 0.0               # the width one wire takes up, with what keeps it from the next
    heavy: dict = field(default_factory=dict)       # net -> mm of thin wire that one mm of it counts as, where that isn't one
    crossing: float = 0.0           # what two wires crossing cost, in mm of wire,
    through: float = 0.0            # ... a net that is on both sides
    tight: float = 1.0              # ... each mm that is missing of a wished gap,
    shuts: float = 0.0              # ... and each open point that a body covers
    cuts: list = field(default_factory=list)        # what is cut out within the border, each again a list of corners: to stay off as far
    grids: dict = field(default_factory=dict, init=False, repr=False, compare=False)    # Layout's own: where a body of one shape may stand before any other is looked at


def turned(xy, turn: int, side: int = 0) -> np.ndarray:
    """Offsets about the origin after `turn` quarter turns, mirrored in y first on the far side."""
    x, y = np.asarray(xy, float)[..., 0], np.asarray(xy, float)[..., 1] * (-1 if side else 1)
    return np.stack([(x, y), (y, -x), (-x, -y), (-y, x)][turn % 4], -1)


def box_at(box, turn: int, side: int = 0) -> tuple:
    p = turned([(box[0], box[1]), (box[2], box[3])], turn, side)
    return (*p.min(0).tolist(), *p.max(0).tolist())


def moved(b, x, y) -> tuple:
    return b[0] + x, b[1] + y, b[2] + x, b[3] + y


def gap(a, b):
    """Between two boxes; either may hold arrays."""
    return np.hypot(np.maximum(np.maximum(a[0] - b[2], b[0] - a[2]), 0), np.maximum(np.maximum(a[1] - b[3], b[1] - a[3]), 0))


def cell(pb: Problem) -> float:
    """The side of the square each body would have if the area were dealt out evenly: the measure of the problem."""
    return math.sqrt((pb.box[2] - pb.box[0]) * (pb.box[3] - pb.box[1]) / max(len(pb.bodies), 1))


def order(pb: Problem) -> list[int]:
    """The bodies in an order that comes from what they are and what they are joined to, never from their names or their place in the
    list (colour refinement: each round a body's rank takes in the ranks of its nets, and a net's those of its bodies). Bodies that
    still tie are alike in every way, so either may stand for the other."""
    r = lambda v: tuple(round(float(x), 3) for x in v)      # noqa: E731
    k_of = {b.name: k for k, b in enumerate(pb.bodies)}
    ends = [(k_of[u.a[0]], u.a[1] or 0, k_of[u.b[0]], u.b[1] or 0, r((u.lower, min(u.upper, 1e9)))) for u in pb.rules]
    seen = [(r(b.box), r(b.back or ()), b.both, tuple(sorted(r(f) for f in b.feet)), tuple(sorted(r(f) for f in b.pegs)), len(b.pins), r(b.at or ()), b.sides, b.turns, r(b.inside or ()), tuple(sorted(r(x) for x in b.lines)),
             tuple(r((x, y)) for _, x, y in b.pins)) for b in pb.bodies]
    rank: list = [0] * len(seen)
    while True:
        place = {w: k for k, w in enumerate(sorted(set(seen)))}
        new = [place[w] for w in seen]
        if len(place) == len(set(rank)):
            return sorted(range(len(rank)), key=lambda k: (new[k], k))
        rank, nets = new, {}
        tied: list = [[] for _ in rank]
        for k, b in enumerate(pb.bodies):
            for j, (n, *_) in enumerate(b.pins):
                if n is not None:
                    nets.setdefault(n, []).append((rank[k], j))
        for a, i, b, j, mm in ends:
            tied[a].append((0, i, rank[b], j, mm))
            tied[b].append((1, j, rank[a], i, mm))
        nets = {n: tuple(sorted(v)) for n, v in nets.items()}
        seen = [(rank[k], tuple(nets.get(n, ()) for n, *_ in b.pins), tuple(sorted(tied[k]))) for k, b in enumerate(pb.bodies)]


def arrange(pb: Problem, seed: int = 0, places: dict | None = None, effort: int = 50) -> dict:
    """{"at": {name: (x, y, turn, side)}, "left": [names that found no place], "off": [(rule, value, how far outside)], "wire", "crossings",
    "rank": what the better of two answers has less of}.
    The same problem, seed and effort give the same answer, whatever the bodies are called and whichever comes first. Seed 0 starts from the
    nets' own picture (rest.starts); any other from a chance mix of it. effort: tries for each body in the last step; twice as many take
    twice as long. places, {name: (x, y, turn, side)}: nothing is made anew, that layout is worked on."""
    from .grow import grow
    from .layout import Layout
    from .nudge import nudge
    from .redo import redo
    from .rest import settle, starts
    from .setdown import set_down
    to = order(pb)
    ix = np.ix_(to, to)
    grids, pb = pb.grids, replace(pb, bodies=[pb.bodies[k] for k in to], need=None if pb.need is None else pb.need[ix], want=None if pb.want is None else pb.want[ix])
    pb.grids = grids
    down = [set_down(pb, at) for at in ([[places.get(b.name) for b in pb.bodies]] if places else settle(pb, starts(pb, seed)))]
    rank, half = lambda at: Layout(pb, at).near_rank(), math.ceil(effort * len(to) / 2)  # noqa: E731
    kept = lambda at: Layout(pb, at).rank()[1] == 0  # noqa: E731

    def better(at, k):
        """With room round what many wires cross; then what its rules still miss is mended on a finer grid."""
        return nudge(pb, redo(grow(pb, at), at, seed + k, half))
    best = None
    for at in sorted(down, key=rank)[:STARTS]:
        at = better(redo(pb, at, seed, half), 0)
        best = min(best or at, at, key=rank)
        if kept(best):
            break
    for k in range(1, ROUNDS):
        if kept(best):
            break
        best = min(best, better(best, k), key=rank)
    return Layout(pb, best).answer()       # the one it was given: only by that can two answers be compared
