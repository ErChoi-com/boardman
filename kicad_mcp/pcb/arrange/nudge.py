"""Nudge: what a rule still misses at the end is often less than a step of the grid. Its two bodies, alone or with one that stands in their way,
look for a better place on a grid so much finer, no farther from where they stand than their neighbours are, and the layout that misses less stays."""
from __future__ import annotations

from dataclasses import replace

from .data import Places, Problem, gap
from .layout import Layout

FINER = 5           # parts of a step: 0.1 mm on a grid of half a millimetre, as people set by hand
STEPS = 2           # and as many of the coarse steps to each side


def nudge(pb: Problem, places: Places) -> Places:
    lay = Layout(replace(pb, step=pb.step / FINER, bodies=[replace(b) for b in pb.bodies]), places)
    best, more = lay.rank(), True
    while more:
        more = False
        for k in sorted((k for k, r in enumerate(lay.rules) if r[4].hard and lay.missed(k) > 0), key=lambda k: (-lay.missed(k), k)):
            for some in _groups(lay, k):
                if lay.missed(k) <= 0:
                    break
                was = {i: lay.at[i] for i in some}
                for i in some:
                    lay.pb.bodies[i].inside = _window(pb, lay, i)
                    for w in [w for w in lay.grids if w[0] == i]:
                        del lay.grids[w]
                lay.stand({i: None for i in some})
                for i in some:
                    at = lay.best(i, [j for j in range(lay.n) if lay.at[j]], known=was[i])
                    if at:
                        lay.stand({i: at})
                if (now := lay.rank()) < best:
                    best, more = now, True
                else:
                    lay.stand(was)
    return list(lay.at)


def _groups(lay, k) -> list:
    """The bodies of rule k to lift, those that find their place first in front."""
    ends = [i for i in lay.rules[k][0:3:2] if not lay.fixed[i]]
    beside = [(i, j) for i in ends for j in lay.falling if j not in ends and lay.at[j] and lay.on[j] == lay.on[i] and
              gap(lay.around[i], lay.around[j]) < max(lay.need[i, j], 0) + lay.pb.step * FINER]
    return [(i,) for i in ends] + ([tuple(ends)] if len(ends) > 1 else []) + beside


def _window(pb, lay, i) -> tuple:
    """Where it stands and STEPS of the coarse grid round it, within its own area."""
    area, b = pb.bodies[i].inside or pb.box, lay.around[i].tolist()
    return tuple(f(v + s * STEPS * pb.step, a) for v, a, s, f in zip(b, area, (-1, -1, 1, 1), (max, max, min, min)))
