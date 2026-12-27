"""How warm a net's tracks and vias get once the copper they are joined to is counted.

IPC-2221 gives the current of a long track. A short thin stretch, such as the last millimetre into a fine-pitch pin,
hands its heat to the wide copper at its ends. Each track is taken here as a fin: it makes I^2 R, loses to the board
what makes its own IPC-2221 current give the allowed rise, and passes the rest along the copper. A long track comes
out exactly at its IPC-2221 figure; pads, parts and fills are left out, though they can only cool it."""
from __future__ import annotations

import math

import numpy as np

K_CU = 385.0        # W/(m K), copper: what passes heat along a track
MAX_NODES = 3000


def rises(net, amps: dict[int, float], rho: float, rise: float) -> dict[int, float]:
    """{element: hottest point, C over ambient} for each track and via of a copper_check net with a current in amps
    ({element index: A}). rise is what an element's IPC-2221 limit stands for."""
    pieces, row = [], {}
    for u, v, ohm, i in net.res:
        if i not in amps or net.elements[i]["check"] not in ("track_current", "via_current"):
            continue
        a, b = (row.setdefault(net.find(n), len(row)) for n in (u, v))
        along = K_CU * rho / ohm                                    # k A / L, from R = rho L / A
        ml = math.sqrt(net.elements[i]["limit"] ** 2 * ohm / rise / along)
        far = rise * (amps[i] / net.elements[i]["limit"]) ** 2      # what it would settle at if it were endless
        pieces.append((i, a, b, along * ml, ml, far))
    if not pieces or len(row) > MAX_NODES:
        return {}
    G, q = np.zeros((len(row), len(row))), np.zeros(len(row))
    for _, a, b, g, ml, far in pieces:
        if a == b:
            continue
        own, other = g / math.tanh(ml), g / math.sinh(min(ml, 500))
        for m, n in ((a, b), (b, a)):
            G[m, m] += own
            G[m, n] -= other
            q[m] += (own - other) * far
    lone = np.diag(G) == 0
    G[lone, lone] = 1.0
    T = np.linalg.solve(G, q)
    out: dict[int, float] = {}
    for i, a, b, _, ml, far in pieces:
        x = np.linspace(0, 1, 17) * ml
        bend = math.sinh(min(ml, 500))
        t = far + ((T[a] - far) * np.sinh(ml - x) + (T[b] - far) * np.sinh(x)) / bend if ml < 500 else np.array([far])
        out[i] = max(out.get(i, -math.inf), float(t.max()))
    return out
