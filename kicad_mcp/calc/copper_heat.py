"""How warm a net's tracks and vias get once the copper they are joined to is counted.

IPC-2221 gives the current of a long track, and check_copper takes a via's barrel for one. Measured, a via is about as
warm as the tracks it joins: 95.6 to 109.9 % of their temperature over 27 and 200 mil tracks at 4.75 to 8.55 A through
one 10 mil via (D. Brooks and J. Adam, "Vias are cooler than we think", Signal Integrity Journal, Nov 2019), as its
heat leaves by them. A short thin stretch of track is the same thing lying down: Monolithic Power Systems ("Motor-driver
PCB layout guidelines, part 1") says IPC-2221 is for a long trace of constant width, that a short section at a pin gives
its heat to the wider copper, and shows a driver whose 0.4 mm pads pass 3 A all the time, 2.4 times what IPC-2221 gives
0.4 mm of 1 oz copper. How short is short enough is what the sum answers. This is that sum for a net: each track is a fin that makes I^2 R, loses to the board what makes its
own IPC-2221 current give the allowed rise, and passes the rest along the copper. A long track comes out exactly at its
IPC-2221 figure; pads, parts and fills are left out, though they can only cool it. Heat that enters a wide track from a
thin one has to spread across it first, and the current with it, which makes heat of its own there:
ln(wide / thin) / (pi k t) stands between the two for the one, rho ln(wide / thin) / (pi t) for the other."""
from __future__ import annotations

import math

import numpy as np

K_CU = 385.0        # W/(m K), copper: what passes heat along a track
MOST_OVER = 2.0     # times its IPC-2221 current a via or stretch may carry on this sum's word: vias were measured at 3.4
MAX_NODES = 3000


def rises(net, amps: dict[int, float], rho: float, rise: float) -> dict[int, float]:
    """{element: hottest point, C over ambient} for each track and via of a copper_check net with a current in amps
    ({element index: A}). rise is what an element's IPC-2221 limit stands for."""
    pieces, row, joints = [], {}, {}
    widest: dict[int, float] = {}
    for u, v, _, i in net.res:
        if i in amps and "w" in net.elements[i]:
            for n in (net.find(u), net.find(v)):
                widest[n] = max(widest.get(n, 0.0), net.elements[i]["w"])

    def end(n, i):
        """The row of an element's end: the joint itself, or a point of its own before a wider track there."""
        n, el = net.find(n), net.elements[i]
        at = row.setdefault(n, len(row))
        if "w" not in el or widest[n] <= el["w"] * 1.001:
            return at
        own = row.setdefault((n, el["w"], el["t"]), len(row))
        g = math.pi * K_CU * el["t"] * 1e-3 / math.log(widest[n] / el["w"])
        joints[own] = (at, g, max(joints.get(own, (0, 0, 0))[2], amps[i] ** 2 * rho * K_CU / g))
        return own
    for u, v, ohm, i in net.res:
        if i not in amps or net.elements[i]["check"] not in ("track_current", "via_current"):
            continue
        a, b = (end(n, i) for n in (u, v))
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
    for a, (b, g, heat) in joints.items():
        q[a] += heat
        G[a, a] += g
        G[b, b] += g
        G[a, b] -= g
        G[b, a] -= g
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
