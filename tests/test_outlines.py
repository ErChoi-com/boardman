"""Two polygons touch or they don't: pcb/outlines says what KiCad says.

Why: KiCad cuts a whole pour into triangles again each time it is asked, 0.3 s on a small board: a try with pcb_apply that left
something open took up to 30 s to name what was cut off.
"""
from __future__ import annotations

import math
import random

import pcbnew

from kicad_mcp.pcb import outlines as O


def _poly(points, hole=()) -> pcbnew.SHAPE_POLY_SET:
    p = pcbnew.SHAPE_POLY_SET()
    for ring, new in ((points, p.NewOutline), (hole, p.NewHole)):
        if ring:
            new()
            for x, y in ring:
                p.Append(int(x), int(y))
    return p


def _star(rng, n, r, at=(0, 0)) -> list:
    return [(at[0] + math.cos(6.283 * k / n) * q, at[1] + math.sin(6.283 * k / n) * q) for k in range(n) for q in [rng.uniform(0.4, 1) * r]]


def _said(a, b) -> bool:
    return O.touch(a, b, O.nm(O.rings(a)), O.nm(O.rings(b)))


def test_as_kicad_says_of_any_two_shapes():
    rng, seen = random.Random(7), set()
    for _ in range(150):
        a = _poly(_star(rng, rng.choice((3, 8, 700)), 5e6))
        b = _poly(_star(rng, rng.choice((3, 12, 400)), rng.choice((1e6, 4e6)), (rng.uniform(-9e6, 9e6), rng.uniform(-9e6, 9e6))))
        want = bool(a.Collide(b, 0))
        assert _said(a, b) == _said(b, a) == want
        seen.add(want)
    assert seen == {True, False}


def test_inside_in_a_hole_and_at_an_edge():
    box = lambda x0, y0, x1, y1: [(x * 1e6, y * 1e6) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]     # noqa: E731
    ring = _poly(box(0, 0, 10, 10), box(2, 2, 8, 8))
    for other, want in ((box(0.5, 0.5, 1, 1), True), (box(4, 4, 6, 6), False), (box(10, 3, 12, 4), True), (box(10.000001, 3, 12, 4), False),
                        (box(-5, -5, 20, 20), True), (box(8, 8, 9, 9), True)):
        assert _said(ring, _poly(other)) == _said(_poly(other), ring) == want, other
    assert not _said(ring, pcbnew.SHAPE_POLY_SET())
