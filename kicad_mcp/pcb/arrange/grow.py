"""Grow: a body that more wires cross than is usual wants more room round it, half on each side, for the tracks they will become (Cypress and
DREAMPlace let crowded cells grow for the same reason). What all of them gain is no more than the area that is free."""
from __future__ import annotations

from dataclasses import replace

import numpy as np

from .data import Problem
from .layout import Layout


def grow(pb: Problem, places) -> Problem:
    """The same problem, with the gaps that are wished for as wide as the wires of this layout ask."""
    lay = Layout(pb, places)
    wires, box = lay.wires, np.array(pb.box)
    all_of, there = _along(wires, box[None])[0], (box[2] - box[0]) * (box[3] - box[1])
    size = np.maximum(lay.around[:, 2:] - lay.around[:, :2], 0)
    area = np.maximum(size.prod(1), 1e-9)
    more = np.maximum(_along(wires, lay.around) / area - all_of / there, 0) * np.sqrt(area) * pb.wire       # mm of wire on a mm2: so many cross a mm
    near = np.median(np.maximum(lay.want, lay.need), axis=1)[:, None] / 2       # its half of the gap wished already
    taken = [(np.minimum(b[:, 2:], box[2:]) - np.maximum(b[:, :2], box[:2])) for b in lay.solid]
    full = sum(np.maximum(np.where(np.isfinite(t), t, 0) + 2 * near * np.isfinite(t), 0).prod(1).sum() for t in taken)
    asked = ((size + 2 * near + more[:, None]).prod(1) - (size + 2 * near).prod(1)).sum()
    free = there * max(len(b.sides) for b in pb.bodies) - full
    half = more / 2 * min(1.0, max(free, 0.0) / asked) if asked > 0 else more
    out = replace(pb, want=np.maximum(lay.want, lay.need) + half[:, None] + half[None])
    out.grids = pb.grids
    return out


def _along(wires, boxes) -> np.ndarray:
    """[box] mm of wire in each, every wire taken along both its bends, half on each."""
    xa, ya, xb, yb = wires.T
    x0, y0, x1, y1 = (boxes[:, k, None] for k in range(4))

    def lies(lo, hi, a, b):
        return np.clip(np.minimum(hi, np.maximum(a, b)) - np.maximum(lo, np.minimum(a, b)), 0, None)
    flat = lies(x0, x1, xa, xb) * sum((y0 <= y) & (y <= y1) for y in (ya, yb)) / 2
    return (flat + lies(y0, y1, ya, yb) * sum((x0 <= x) & (x <= x1) for x in (xa, xb)) / 2).sum(1)
