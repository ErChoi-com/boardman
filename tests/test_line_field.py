"""The small field solution behind pair and off-centre impedances agrees with exact answers and known limits.

References that share no code with it: Cohn's exact conformal maps for zero-thickness strips (elliptic integrals,
tests/_validation.py), figures of a separate finite-difference solution of Laplace's equation (a graded grid of
the same cross-sections, extrapolated in the step), and the inequalities physics sets."""
from __future__ import annotations

import math

import _validation as V
from quality import properties as P

from kicad_mcp.calc import calculators as C
from kicad_mcp.calc import line_field as F

# (w, gap (None: one track), below, above (None: air), er, t), ohm by finite differences (a pair's: differential)
FIELD = [((0.15, None, 0.2104, 1.065, 4.5, 0.035), 60.00), ((0.2, None, 0.1, 0.5, 4.2, 0.0175), 39.38),
         ((0.1, None, 0.1, 1.2, 4.5, 0.035), 50.69), ((0.3, None, 0.3, 1.0, 3.5, 0.07), 56.97),
         ((0.5, None, 0.2, 0.2, 4.0, 0.035), 26.05), ((0.2, None, 0.2, None, 4.5, 0.035), 65.39),
         ((0.15, 0.1, 0.2104, 1.065, 4.5, 0.035), 74.78), ((0.1, 0.15, 0.1, 0.5, 4.2, 0.035), 85.77),
         ((0.2, 0.05, 0.2, None, 4.5, 0.035), 73.92), ((0.2, 0.1, 0.2, None, 4.5, 0.035), 90.99),
         ((0.8, 0.15, 1.5, None, 4.5, 0.035), 83.48), ((0.3, 0.1, 1.5, None, 10.0, 0), 75.10),
         ((0.1, 0.1, 0.2, None, 4.5, 0.07), 99.11)]


def test_it_agrees_with_a_finite_difference_solution():
    """Mistake caught: an image of the wrong sign or height, a missing side wall, the dielectric's share wrong."""
    for (w, gap, h, above, er, t), want in FIELD:
        got = F.impedance(w, h, er, t, above, gap) * (1 if gap is None else 2)
        assert abs(got / want - 1) < 0.01, ((w, gap, h, above, er, t), got, want)


def test_it_agrees_with_cohns_exact_strips():
    def gen(rng):
        b = rng.choice([0.2, 1.0, 3.0])
        return b * rng.uniform(0.05, 3), b * rng.uniform(0.05, 2), b, rng.uniform(1, 10)

    near = lambda a, b: abs(a / b - 1) < 0.01  # noqa: E731
    P.matches_reference(lambda g: F.impedance(g[0], g[2] / 2, g[3], 0, g[2] / 2),
                        lambda g: V.cohn_stripline(g[0], g[2], g[3]), gen, eq=near, seeds=range(40))
    P.matches_reference(lambda g: 2 * F.impedance(g[0], g[2] / 2, g[3], 0, g[2] / 2, g[1]),
                        lambda g: V.cohn_coupled(*g), gen, eq=near, seeds=range(40))


def test_the_nearer_plane_sets_an_inner_tracks_impedance():
    """Mistake caught: the distance to the plane ignored or taken from the wrong side; a jump where the centred
    formula takes over. Moving a strip off centre only adds capacitance, so it only lowers Z0."""
    def gen(rng):
        b = rng.uniform(0.3, 2)
        return {"width_mm": rng.uniform(0.1, 1.5) * b, "height_mm": b, "er": rng.uniform(2, 10), "thickness_mm": 0.035}

    def check(g):
        mid = (g["height_mm"] - 0.035) / 2
        z = [C.stripline(**g, to_plane_mm=mid * f)["z0_ohm"] for f in (1.0, 0.97, 0.7, 0.4, 0.2)]
        assert abs(z[0] / z[1] - 1) < 0.015 and z[1:] == sorted(z[1:], reverse=True), z
        far = C.stripline(**g, to_plane_mm=g["height_mm"] - 0.035 - 0.4 * mid)["z0_ohm"]
        assert abs(far / z[3] - 1) < 1e-9, (far, z[3])

    P.for_all(gen, check, seeds=range(40))
    for bad in ({"to_plane_mm": 0.98}, {"to_plane_mm": -1}, {"to_plane_mm": 0.2, "method": "ipc2141"}):
        try:
            C.stripline(0.2, 1.0, 4.5, 0.035, **bad)
        except ValueError:
            continue
        raise AssertionError(f"accepted {bad}")


def test_the_rough_pair_formula_refuses_gaps_it_can_not_answer():
    for kind in ("microstrip", "stripline"):
        C.differential(kind, 0.2, 0.3, 0.15, method="ipc2141")
        try:
            r = C.differential(kind, 0.2, 0.3, 0.1, method="ipc2141")
        except ValueError:
            continue
        raise AssertionError(f"{kind}: {r}")


def _agm(k):
    """Complete elliptic integral K(k)."""
    a, b = 1.0, math.sqrt(1 - k * k)
    while abs(a - b) > 1e-14:
        a, b = (a + b) / 2, math.sqrt(a * b)
    return math.pi / (2 * a)


def _grounded_coplanar(w, g, h, er):
    """The closed form for a track with ground g beside it and under it (conformal mapping: R. N. Simons, "Coplanar
    Waveguide Circuits, Components, and Systems", 2001, conductor-backed CPW); zero thickness, w / 2 + g up to h or so."""
    k, k1 = w / (w + 2 * g), math.tanh(math.pi * w / 4 / h) / math.tanh(math.pi * (w / 2 + g) / 2 / h)
    c = lambda x: math.sqrt(1 - x * x)  # noqa: E731
    r = _agm(c(k)) / _agm(k) * _agm(k1) / _agm(c(k1))
    return 60 * math.pi / math.sqrt((1 + er * r) / (1 + r)) / (_agm(k) / _agm(c(k)) + _agm(k1) / _agm(c(k1)))


def test_ground_beside_the_track_agrees_with_the_closed_form():
    """Mistake caught: a pour beside the track left out (a 2.9 mm track over 1.53 mm is 50 ohm, 42 with GND 0.5 mm
    beside it), held at the track's voltage, its charge counted as the track's, on one side only."""
    def gen(rng):
        h = rng.choice([0.2, 0.5, 1.53])
        w = h * rng.uniform(0.5, 2)
        return w, h * rng.uniform(0.07, 0.35), h, rng.uniform(2, 10)

    def ours(c):
        w, g, h, er = c
        return F.impedance(w, h, er, 0, beside=tuple((s, g, 3 * (h + g)) for s in (-1, 1)))
    P.matches_reference(ours, lambda c: _grounded_coplanar(*c), gen, eq=lambda a, b: abs(a / b - 1) < 0.015, seeds=range(40))
    alone, one, two = (F.impedance(1.2, 1.53, 4.5, 0.035, beside=b)
                       for b in ((), ((1, 0.2, 5),), ((-1, 0.2, 5), (1, 0.2, 5))))
    assert two < one < alone and abs(one - F.impedance(1.2, 1.53, 4.5, 0.035, beside=((-1, 0.2, 5),))) < 1e-6 * one
    pair, closed_in = (F.impedance(0.8, 1.5, 4.5, 0.035, None, 0.15, b) for b in ((), ((1, 0.2, 5),)))
    assert closed_in < pair < alone
