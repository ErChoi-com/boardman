"""Redo: a few bodies that stand near each other or hang together are lifted and set down again one after the other, each at its best free
place, and that is kept if the layout got no worse (ruin and recreate, Schrimpf 2000). At first a little worse will do too, less and less
as time goes on, so that it finds its way out of dead ends (annealing).

A rule that is still missed when every body has had its turn twice weighs double from then on, until what it misses, a step of the
grid at most, costs as much as an average body with all its wires. More than that and one rule that can't hold would drown out the rest."""
from __future__ import annotations

import math

import numpy as np

from .data import Places, Problem
from .layout import EPS, Layout


def redo(pb: Problem, places: Places, seed: int = 0, tries: int = 0) -> Places:
    """The best layout met in so many tries, from this one on. In the beginning one that is worse by what a crossing costs still passes now and
    then, in the end none is."""
    lay, rng = Layout(pb, places), np.random.default_rng(seed)
    best, kept, off = lay.near_rank(), list(places), _off(lay)
    for k in range(tries if lay.falling else 0):
        some = _some(lay, rng)
        was, before = {i: lay.at[i] for i in some}, _cost(lay, some)
        lay.stand({i: None for i in some})
        for i in some if rng.random() < .5 else sorted(some, key=lambda i: (-lay.area[i], i)):
            at = lay.best(i, [j for j in range(lay.n) if lay.at[j]], known=was[i])
            if at:
                lay.stand({i: at})
        after = _cost(lay, some)
        if after > before + EPS - (pb.crossing or pb.step) * (1 - k / tries) * math.log(1 - rng.random()):
            lay.stand(was)
        elif after < before - EPS and lay.near_rank() < best:
            best, kept = lay.near_rank(), list(lay.at)
        if k % (2 * len(lay.falling)) == 2 * len(lay.falling) - 1:
            still, off = off, _off(lay)
            for r in still & off:
                if lay.weight[r] * min(lay.missed(r), pb.step) < best[2] / len(lay.falling):
                    lay.weight[r] *= 2
    return kept


def _some(lay, rng) -> list:
    """A body, and by the toss of a coin another and another: its nearest, or what nets and rules join to it."""
    i = lay.falling[rng.integers(len(lay.falling))]
    if rng.random() < .5 and lay.at[i]:
        far = {j: math.dist(lay.at[i][:2], lay.at[j][:2]) if lay.at[j] else 0 for j in lay.falling if j != i}
        others = sorted(far, key=lambda j: (round(far[j], 3), j))
    else:
        others = {j for k in lay.nets_of[i] for j, _ in lay.nets[k]} | {j for k in lay.rules_of[i] for j in (lay.rules[k][0], lay.rules[k][2])}
        others = sorted(j for j in others if j != i and not lay.fixed[j])
        rng.shuffle(others)
    return [i, *others[:rng.geometric(.5) - 1]]


def _cost(lay, some) -> float:
    """What hangs on them. A body without a place costs more than all else there is."""
    return lay.share(some) + sum(1e6 for i in some if lay.at[i] is None)


def _off(lay) -> set:
    return {k for k, r in enumerate(lay.rules) if r[4].hard and lay.missed(k) > 1e-3}
