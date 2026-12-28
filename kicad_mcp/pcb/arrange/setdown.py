"""Set down: from where the bodies came to rest to places on the grid that keep every gap. First fit by falling size: the largest first,
each at its best free place near its goal. What finds no place goes to the head of the queue, and all are set down again."""
from __future__ import annotations

from .data import Places, Problem
from .layout import Layout


def set_down(pb: Problem, goals: Places) -> Places:
    lay, first, best = Layout(pb), [], None
    while True:
        lay.stand({i: None for i in lay.falling})
        for i in first + [i for i in lay.falling if i not in first]:
            at = lay.best(i, [j for j in range(lay.n) if lay.at[j]], goals[i])
            if at:
                lay.stand({i: at})
        left = [i for i in lay.falling if lay.at[i] is None]
        if best is None or len(left) < best[0]:
            best = len(left), list(lay.at)
        if set(left) <= set(first):
            return best[1]
        first = [i for i in left if i not in first] + first
