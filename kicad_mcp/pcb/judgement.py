"""The placer's own judgement of a layout, for whoever chooses the next one: which parts got less room than their pins ask for, whose lines cross,
and which chips that share many lines stand far apart. The figures are those that the search weighs (arrange/layout.py), told part by part."""
from __future__ import annotations

import math
from collections import Counter

import numpy as np

from .arrange.data import gap
from .arrange.layout import _cross

SHOWN = 5
SHORT = 0.3             # a gap is told when so much of what was wished is missing, summed over a part's neighbors, in mm
LINES = 3               # so many lines make two chips a pair worth naming


def of(lay, heads: list[str]) -> dict:
    """{wants_room, lines_cross, far_apart} of the layout lay (arrange.layout.Layout). heads: the parts to speak of, the chips and plugs."""
    name = [b.name for b in lay.pb.bodies]
    big = {i for i, n in enumerate(name) if n in set(heads) and lay.at[i]}
    out = {"wants_room": _short(lay, name, big), "lines_cross": _crossed(lay, name, big), "far_apart": _far(lay, name, big)}
    return {k: v for k, v in out.items() if v}


def _short(lay, name, big) -> list[dict]:
    rows = []
    for i in big:
        js = np.array([j for j in range(lay.n) if j != i and lay.at[j] and lay.on[j] == lay.on[i] and lay.want[i, j] > 0 and not name[j].startswith("\0")], int)
        if not len(js):
            continue
        less = lay.want[i, js] - np.minimum(gap(lay.around[i][:, None], lay.around[js].T), lay.want[i, js])
        if less.sum() >= SHORT:
            worst = np.argsort(-less)
            rows.append({"part": name[i], "short_mm": round(float(less.sum()), 1), "beside": [name[js[k]] for k in worst[:4] if less[k] > .05]})
    return sorted(rows, key=lambda r: (-r["short_mm"], r["part"]))[:SHOWN]


def _between(lay, name, big, k) -> tuple:
    """The two chips or plugs that net k is there for: those on it with the most pins of their own."""
    on = sorted({i for i, _ in lay.nets[k]} & big, key=lambda i: (-len(lay.pb.bodies[i].pins), name[i]))[:2]
    return tuple(sorted(name[i] for i in on))


def _crossed(lay, name, big) -> list[dict]:
    pairs, wires, whose = [_between(lay, name, big, k) for k in range(len(lay.nets))], [], []
    for k, w in enumerate(lay.wires):
        wires.append(w)
        whose += [pairs[k]] * len(w)
    if not whose:
        return []
    many: Counter = Counter()
    w = np.concatenate(wires)
    for a, b in np.argwhere(np.triu(_cross(w, w), 1)):
        if whose[a] and whose[b]:
            many[tuple(sorted((whose[a], whose[b])))] += 1
    return [{"lines_of": ["-".join(a), "-".join(b)] if a != b else ["-".join(a)], "times": n} for (a, b), n in many.most_common(SHOWN) if n > 1]


def _far(lay, name, big) -> list[dict]:
    lines: dict = {}
    for k in range(len(lay.nets)):
        two = _between(lay, name, big, k)
        if len(two) == 2:
            lines.setdefault(two, []).append(k)
    at = {name[i]: i for i in big}
    rows = []
    for (a, b), ks in lines.items():
        if len(ks) >= LINES:
            mm = float(gap(lay.around[at[a]], lay.around[at[b]]))
            size = math.sqrt(min(lay.area[at[a]], lay.area[at[b]]))
            if mm > size:           # further than the smaller of them is wide: there is a place for another chip between
                rows.append({"parts": [a, b], "lines": len(ks), "apart_mm": round(mm, 1)})
    return sorted(rows, key=lambda r: (-r["lines"] * r["apart_mm"], r["parts"]))[:SHOWN]
