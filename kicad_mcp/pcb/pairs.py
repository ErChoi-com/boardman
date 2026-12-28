"""The two lines of a fast pair (USB, HDMI, LVDS, CAN): they should run side by side and come out equally long.

    lines     nets named as a pair the way KiCad pairs them (X+ and X-, XP and XN, X_P and X_N), CAN's _H and _L, and the pairs
              that define_diff_pair wrote into the board's rules
    uneven    how much longer one line's wires are than the other's: the router has to make up each mm with a mm of detour
    strayed   how far apart like parts stand that sit one in each line (two series resistors, two capacitors): each mm is a mm of
              track that runs alone, on both lines half of it out and half back

Both are mm of track, so they count as wiring does and need no weight of their own."""
from __future__ import annotations

import math
import re

from . import part as P

NAMED = (("[+]", "-"), ("P", "N"), ("(?<=_)H", "L"))


def lines(nets, defined=()) -> dict[str, str]:
    """{net: the other line of its pair}, both ways round."""
    have, out = set(nets), {}
    for a, b in list(defined) + [(n, f"{m[1]}{o}{m[3]}") for n in sorted(have) for e, o in NAMED if (m := re.fullmatch(rf"(.+)({e})(\d*)", n))]:
        if a in have and b in have and a not in out and b not in out and not any(P.is_power(x) or P.is_ground(x) for x in (a, b)):
            out[a], out[b] = b, a
    return out


def mates(parts, other: dict[str, str]) -> list[tuple]:
    """[(ref, pad index, ref, pad index)]: like parts of which one stands in one line and one in the other, by the pads in those lines."""
    def seen(p):
        return {pd.get("net") for pd in p.pads if pd.get("net")}

    out, taken = [], set()
    by = sorted(parts, key=lambda p: p.ref)
    for p in by:
        own = sorted(n for n in seen(p) if n in other and other[n] not in seen(p))
        if not own or p.ref in taken:
            continue
        mirror = {other.get(n, n) for n in seen(p)}
        like = [q for q in by if q.ref != p.ref and q.ref not in taken and q.fpid == p.fpid and other[own[0]] in seen(q) and own[0] not in seen(q)]
        q = next((q for q in like if seen(q) == mirror), like[0] if like else None)
        if q is None:
            continue
        taken |= {p.ref, q.ref}
        for n in own:
            i, j = (next((k for k, pd in enumerate(x.pads) if pd.get("net") == m), None) for x, m in ((p, n), (q, other[n])))
            if i is not None and j is not None:
                out.append((p.ref, i, q.ref, j))
    return out


class Pairs:
    """What the pairs cost where the parts stand; at: {ref: [pad positions]}, length: {net: mm of wire}, both the annealer's own."""

    def __init__(self, parts, nets, defined=()):
        self.other = lines(nets, defined)
        self.once = sorted({tuple(sorted(x)) for x in self.other.items()})
        self.mates = mates(parts, self.other)

    def cost(self, at, length) -> float:
        return sum(abs(length[a] - length[b]) for a, b in self.once) + sum(math.dist(at[r][i], at[q][j]) for r, i, q, j in self.mates)

    def touched(self, nets) -> bool:
        return any(n in self.other for n in nets)

    def measure(self, at, length) -> list[dict]:
        return [{"pair": [a, b], "uneven_mm": round(abs(length[a] - length[b]), 2)} for a, b in self.once]
