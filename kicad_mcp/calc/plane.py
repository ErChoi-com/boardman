"""Points, segments and outlines in the plane. Stdlib only."""
from __future__ import annotations

import math


def on_segment(p, a, b, tol: float = 0.01) -> bool:
    """Whether p lies on the segment from a to b, within tol."""
    (px, py), (ax, ay), (bx, by) = p, a, b
    if abs((bx - ax) * (py - ay) - (by - ay) * (px - ax)) > tol * max(1.0, math.hypot(bx - ax, by - ay)):
        return False
    return min(ax, bx) - tol <= px <= max(ax, bx) + tol and min(ay, by) - tol <= py <= max(ay, by) + tol


def inside(p, ring) -> bool:
    """Whether p lies inside the closed outline that goes through ring's points."""
    x, y = p
    hit, ring = False, list(ring)
    for (x0, y0), (x1, y1) in zip(ring, ring[1:] + ring[:1]):
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
            hit = not hit
    return hit
