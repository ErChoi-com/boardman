"""The edges of KiCad's polygons as arrays, and whether two polygons touch."""
from __future__ import annotations

import numpy as np
import pcbnew

AT_ONCE = 256           # edges of one polygon held against the other's at a time


def rings(polyset) -> list[np.ndarray]:
    """The corners of each outline and hole, in mm."""
    out = []
    for i in range(polyset.OutlineCount()):
        chains = [polyset.COutline(i)] + [polyset.CHole(i, h) for h in range(polyset.HoleCount(i))]
        for ch in chains:
            n = ch.PointCount()
            if n >= 3:
                out.append(np.array([[ch.CPoint(k).x, ch.CPoint(k).y] for k in range(n)], dtype=float) / 1e6)
    return out


def edges(of) -> np.ndarray:
    """(E, 4) x1 y1 x2 y2 of every ring edge, in mm."""
    es = [np.hstack([r, np.roll(r, -1, axis=0)]) for r in of]
    return np.vstack(es) if es else np.zeros((0, 4))


def nm(of) -> np.ndarray:
    """edges in whole nanometres, as KiCad has them."""
    return np.rint(edges(of) * 1e6).astype(np.int64)


def _within(E: np.ndarray, of: np.ndarray) -> np.ndarray:
    """The edges of E that are near those of `of`: in the box around them."""
    lo, hi = of.reshape(-1, 2).min(0), of.reshape(-1, 2).max(0)
    return E[(np.maximum(E[:, :2], E[:, 2:]) >= lo).all(1) & (np.minimum(E[:, :2], E[:, 2:]) <= hi).all(1)]


def touch(one, other, P: np.ndarray, Q: np.ndarray) -> bool:
    """Whether two polygons have a point in common; P and Q are their edges (nm). What one.Collide(other, 0) says, which
    cuts a whole pour into triangles again at each question."""
    def side(p, q, r):          # of the line from p to q that r lies on
        return np.sign((q[..., 0] - p[..., 0]) * (r[..., 1] - p[..., 1]) - (q[..., 1] - p[..., 1]) * (r[..., 0] - p[..., 0]))

    def meet(P, Q) -> bool:
        a, b, c, d = P[:, None, :2], P[:, None, 2:], Q[None, :, :2], Q[None, :, 2:]
        return bool(((side(a, b, c) * side(a, b, d) <= 0) & (side(c, d, a) * side(c, d, b) <= 0)
                     & ((np.minimum(a, b) <= np.maximum(c, d)) & (np.minimum(c, d) <= np.maximum(a, b))).all(-1)).any())
    if not len(P) or not len(Q):
        return False
    mine = _within(P, Q)
    some = (mine[k:k + AT_ONCE] for k in range(0, len(mine), AT_ONCE))
    return any(meet(part, _within(Q, part)) for part in some) or any(
        q.Contains(pcbnew.VECTOR2I(*xy)) for q, E in ((other, P), (one, Q)) for xy in E[:1, :2].tolist())
