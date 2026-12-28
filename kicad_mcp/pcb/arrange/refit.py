"""Refit: lift some bodies and set them down again, for as long as the layout gets better (ruin and recreate, Schrimpf 2000, with every choice
the best one instead of a lot). For each body in turn, the largest first:

    alone       it goes to its best free place
    make way    it goes where it would stand if nothing smaller were there; what is in its way finds its next best place (an ejection chain)
    together    it is lifted with everything that rules hold to it, and all of them find new places

Each is kept only if the cost falls, so it ends. After a round only bodies joined to what moved are looked at again. When no body does
better and a rule is still missed, the missed ones weigh twice as much and it goes on, until PATIENCE doublings bring nothing."""
from __future__ import annotations

from .data import Places, Problem, gap
from .layout import EPS, Layout

PATIENCE = 4


def refit(pb: Problem, places: Places) -> Places:
    lay = Layout(pb, places)
    best, kept, idle, todo, whole = lay.rank(), list(lay.at), 0, set(lay.falling), True
    while True:
        was = list(lay.at)
        for i in lay.falling:
            if i in todo:
                _again(lay, [i])
                _make_way(lay, i)
                held = [j for k in lay.rules_of[i] if lay.rules[k][1] is not None for j in (lay.rules[k][0], lay.rules[k][2])
                        if not lay.fixed[j] and lay.area[j] < lay.area[i]]
                if held:
                    _again(lay, [i, *held])
        now = lay.rank()
        if now < best:
            best, kept, idle = now, list(lay.at), 0
        moved = [i for i in lay.falling if lay.at[i] != was[i]]
        if moved:
            todo, whole = _joined(lay, moved), False
        elif not whole:         # all are looked at once more before it counts as done
            todo, whole = set(lay.falling), True
        else:
            off = [k for k in range(len(lay.rules)) if lay.rules[k][4].hard and lay.missed(k) > 1e-3]
            idle += 1
            if not off or idle > PATIENCE:
                return kept
            for k in off:
                lay.weight[k] *= 2
            todo, whole = {i for k in off for i in (lay.rules[k][0], lay.rules[k][2])}, False


def _joined(lay, some) -> set:
    return {j for i in some for k in lay.nets_of[i] for j, _ in lay.nets[k]} | {j for i in some for k in lay.rules_of[i] for j in (lay.rules[k][0], lay.rules[k][2])}


def _again(lay, some, first=None) -> bool:
    """Lifts these bodies and sets them down at their best places, the largest first (`first`: {body: place} goes before them). Keeps it if
    that is better."""
    some = sorted(set(some), key=lambda i: (-round(lay.area[i], 3), i))
    was = {i: lay.at[i] for i in some}
    before = sum(a is None for a in was.values()), lay.share(some)
    lay.stand({i: None for i in some})
    lay.stand(first or {})
    for i in some:
        if lay.at[i] is None:
            at = lay.best(i, [j for j in range(lay.n) if lay.at[j]])
            if at:
                lay.stand({i: at})
    after = sum(lay.at[i] is None for i in some), lay.share(some)
    if after[0] < before[0] or after[0] == before[0] and after[1] < before[1] - 1e-4:
        return True
    lay.stand(was)
    return False


def _make_way(lay, i) -> bool:
    was = lay.at[i]
    lay.stand({i: None})
    firm = [j for j in range(lay.n) if lay.at[j] and (lay.fixed[j] or lay.area[j] > lay.area[i] + EPS)]
    at = lay.best(i, firm)
    lay.stand({i: was})
    if at is None or at == was:
        return False
    mine, away = lay.boxes(i, at), []
    for j in set(range(lay.n)) - {i, *firm}:
        for side, box in lay.boxes(j, lay.at[j]).items() if lay.at[j] else ():
            if side in mine and (gap(mine[side], box) < (lay.need[i, j] if side == at[3] == lay.at[j][3] else 0) - EPS or _overlap(mine[side], box)):
                away.append(j)
    return bool(away) and _again(lay, [i, *away], {i: at})


def _overlap(a, b) -> bool:
    return a[0] < b[2] - EPS and b[0] < a[2] - EPS and a[1] < b[3] - EPS and b[1] < a[3] - EPS
