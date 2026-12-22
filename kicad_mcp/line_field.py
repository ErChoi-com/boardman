"""Capacitance of a track, or of an edge-coupled pair, from its cross-section: a small two-dimensional field
solution by the method of moments, for the shapes no closed formula covers well (a pair with a narrow gap, an
inner track nearer one plane than the other, a pour beside the track). Pure numpy, a few milliseconds per shape.

The copper's surface is cut into strips of uniform charge, finer towards the corners, and each strip's middle is
held at one volt. R. F. Harrington, "Field Computation by Moment Methods" (1968), ch. 2. The planes and the
dielectric's surface are in the potential of a line charge, so only the copper itself is cut up:

- between two planes b apart: the exact potential between grounded plates (method of images, summed),
  1/2 ln((cosh(pi dx/b) - cos(pi(y+y')/b)) / (cosh(pi dx/b) - cos(pi(y-y')/b))).
- over a plane under a dielectric of height h, copper on top of it: with K = (er-1)/(er+1),
  -ln r + K ln r(2h) - sum over n >= 1 of (-1)^n K^(n-1) (1-K^2) ln r(2h - 2nh). P. Silvester, "TEM wave
  properties of microstrip transmission lines", Proc. IEE 115 (1968).

A pair driven +1 V and -1 V (the odd mode) is one track and its negative mirror image. Grounded copper beside the
track is more strips, held at zero volts.
"""
from __future__ import annotations

import functools
import math

import numpy as np

EPS0 = 8.8541878128e-12     # F/m
C0_M = 299792458.0          # m/s
_FLAT, _SIDE = 24, 6        # strips along a face and along an edge of the copper
_GAUSS = ((-math.sqrt(0.6), 5 / 18), (0.0, 8 / 18), (math.sqrt(0.6), 5 / 18))


def _alternating(n: int = 12):
    """Weights c with sum((-1)^k a_k) = sum(c[k] a_k) to about 1e-9 for smooth a (H. Cohen, F. Rodriguez
    Villegas, D. Zagier, "Convergence acceleration of alternating series", 2000, algorithm 1)."""
    d = (3 + math.sqrt(8)) ** n
    d = (d + 1 / d) / 2
    b, c, out = -1.0, -d, []
    for k in range(n):
        c = b - c
        out.append(c / d)
        b *= (k + n) * (k - n) / ((k + 0.5) * (k + 1))
    return out


_ALT = _alternating()


def _cuts(a: float, b: float, n: int):
    x = (a + b) / 2 - (b - a) / 2 * np.cos(np.pi * np.arange(n + 1) / n)
    return (x[1:] + x[:-1]) / 2, np.diff(x)


def _mean_log(u, v, L):
    """Mean of ln(distance) from points at (u along, v across) to a strip of length L."""
    def f(a):
        r2 = a * a + v * v
        with np.errstate(divide="ignore", invalid="ignore"):
            t = np.where(v == 0, 0.0, v * np.arctan(np.divide(a, np.where(v == 0, 1.0, v))))
            return 0.5 * a * np.where(r2 > 0, np.log(np.where(r2 > 0, r2, 1.0)), 0.0) - a + t
    return (f(u + L / 2) - f(u - L / 2)) / L


@functools.lru_cache(maxsize=4096)
def capacitance(w: float, h: float, er: float, t: float = 0.0, above: float | None = None,
                gap: float | None = None, beside: tuple = ()) -> float:
    """F/m of one track to ground: width w, thickness t, its underside h over the lower plane. above: the
    distance from its top to an upper plane (dielectric er everywhere), None for a track on the surface of a
    dielectric er with air above. gap: a second equal track that far beside it, driven the opposite way. beside:
    grounded copper on the same layer, ((side, gap, width), ...) with side -1 or 1; for a pair only side 1, away from
    the other half, which has the same beside it."""
    if t < 1e-3 * min(w, h):
        t = 0.0                                 # thinner than the strips can tell from nothing
    x0 = 0.0 if gap is None else (gap + w) / 2
    faces = []
    for a, b in [(x0 - w / 2, x0 + w / 2)] + [sorted((x0 + s * (w / 2 + g), x0 + s * (w / 2 + g + wide))) for s, g, wide in beside]:
        x, dx = _cuts(a, b, _FLAT)
        faces.append((x, np.full(_FLAT, h), dx, True))
        if t:
            y, dy = _cuts(h, h + t, _SIDE)
            faces += [(x, np.full(_FLAT, h + t), dx, True)]
            faces += [(np.full(_SIDE, e), y, dy, False) for e in (a, b)]
    own = 2 * (_FLAT + _SIDE) if t else _FLAT     # the track's strips come first
    X, Y, L = (np.concatenate([f[i] for f in faces]) for i in range(3))
    flat = np.concatenate([np.full(len(f[0]), f[3]) for f in faces])

    def log(sx, y_of, off):
        """Mean ln r to every strip's image at x -> sx x, y -> y_of y + off."""
        du, dv = X[:, None] - sx * X[None, :], Y[:, None] - (y_of * Y[None, :] + off)
        return np.where(flat[None, :], _mean_log(du, dv, L[None, :]), _mean_log(dv, du, L[None, :]))

    def plates(sx):
        b = h + t + above
        near = -log(sx, 1, 0.0) + log(sx, -1, 0.0) + log(sx, -1, 2 * b)
        rest = np.zeros_like(near)
        for g, weight in _GAUSS:                # what the three logs leave is smooth
            px = sx * (X + np.where(flat, g * L / 2, 0.0))[None, :]
            py = (Y + np.where(flat, 0.0, g * L / 2))[None, :]
            a = np.pi * np.abs(X[:, None] - px) / b
            e = np.exp(-a)

            def ch(c):
                return 0.5 * np.log(np.maximum(1 - 2 * e * np.cos(np.pi * c / b) + e * e, 1e-300))

            d2 = (X[:, None] - px) ** 2
            tiny = 1e-24 * b * b

            def ln(c):
                return 0.5 * np.log(np.maximum(d2 + c * c, tiny))
            full = ch(Y[:, None] + py) - np.where(d2 + (Y[:, None] - py) ** 2 > 1e-14 * b * b, ch(Y[:, None] - py),
                                                 np.log(np.pi / b) + ln(Y[:, None] - py))
            rest += weight * (full + ln(Y[:, None] - py) - ln(Y[:, None] + py) - ln(Y[:, None] + py - 2 * b))
        return near + rest

    def surface(sx):
        K = (er - 1) / (er + 1)
        out = -log(sx, 1, 0.0) + (K * log(sx, -1, 2 * h) if K else 0.0)
        # sum (-1)^n K^(n-1) (1-K^2) ln r_n, n from 1 = minus the alternating sum from 0
        for k, c in enumerate(_ALT):
            if K or k == 0:
                out = out + (c if K else 1.0) * K ** k * (1 - K * K) * log(sx, -1, 2 * h - 2 * (k + 1) * h)
        return out

    phi = plates if above is not None else surface
    A = phi(1) if gap is None else phi(1) - phi(-1)
    # one conductor at a time, the others' charge held, until nothing moves (the matrix is positive definite, so it
    # settles): a system of over 100 unknowns goes to the BLAS threads, a second each on a busy machine
    V, q = (np.arange(len(X)) < own).astype(float), np.zeros(len(X))
    blocks = [slice(i, i + own) for i in range(0, len(X), own)]
    for _ in range(500):
        last = q.copy()
        for s in blocks:
            q[s] += np.linalg.solve(A[s, s], V[s] - A[s] @ q)
        if len(blocks) == 1 or np.abs(q - last).max() < 1e-9 * np.abs(q).max():
            break
    else:
        raise ValueError("the field solution did not settle")
    return float(2 * math.pi * EPS0 * (er if above is not None else 1.0) * q[:own].sum())


def impedance(w: float, h: float, er: float, t: float = 0.0, above: float | None = None,
              gap: float | None = None, beside: tuple = ()) -> float:
    """Ohm of the track to ground (its odd-mode impedance when gap is given): 1 / (c sqrt(C C_air))."""
    c = capacitance(w, h, er, t, above, gap, beside)
    return 1 / (C0_M * math.sqrt(c * (c / er if above is not None else capacitance(w, h, 1.0, t, None, gap, beside))))
