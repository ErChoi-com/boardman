"""Which pads of a net hang together and which are cut off from the rest: KiCad names an open piece of a pour by the zone alone, at a corner of the
board, and that says neither where it is nor what is in it.

A piece is all that touches: pads, vias, tracks, and each separate area of a filled pour on its own."""
from __future__ import annotations

from functools import lru_cache

from ..app import mm
from . import outlines

NAMED = 6               # pads of a piece that are named; the rest are counted


def pieces(b, net: str) -> list[dict]:
    """[{pads, more, mm2, layers, at}] of a net, the largest piece first. The pours have to be filled."""
    code, layers = b.FindNet(net), list(b.GetEnabledLayers().CuStack())
    if code is None:
        return []
    code = code.GetNetCode()
    things = []         # (kind, name, {layer: shape}, where, mm2, the zone)
    for p in b.GetPads():
        if p.GetNetCode() == code and p.IsOnCopperLayer():
            things.append(("pad", f"{p.GetParentFootprint().GetReference()}.{p.GetNumber()}", {x: p.GetEffectiveShape(x) for x in layers if p.IsOnLayer(x)}, p.GetPosition(), 0.0, None))
    for t in b.GetTracks():
        if t.GetNetCode() == code:
            things.append(("track", "", {x: t.GetEffectiveShape(x) for x in layers if t.IsOnLayer(x)}, t.GetPosition(), 0.0, None))
    for z in b.Zones():
        if z.GetNetCode() != code or z.GetIsRuleArea():
            continue
        for x in layers:
            fill = z.GetFilledPolysList(x) if z.IsOnLayer(x) and z.HasFilledPolysForLayer(x) else None
            for k in range(fill.OutlineCount() if fill else 0):
                one = fill.UnitSet(k)
                things.append(("area", "", {x: one}, one.COutline(0).CPoint(0), one.Area() / 1e12, z))
    up = list(range(len(things)))

    def root(i):
        while up[i] != i:
            up[i] = up[up[i]]
            i = up[i]
        return i
    corners = lru_cache(maxsize=None)(lambda i: outlines.nm(outlines.rings(next(iter(things[i][2].values())))))       # of an area

    def joined(i, j, x) -> bool:
        a, c = things[i][2][x], things[j][2][x]
        if things[i][0] == things[j][0] == "area":      # two areas of one zone are two because they don't touch
            return things[i][5] is not things[j][5] and outlines.touch(a, c, corners(i), corners(j))
        return bool(c.Collide(a, 0) if things[i][0] == "area" else a.Collide(c, 0))
    boxes = [[s.BBox() for s in t[2].values()] for t in things]
    for i, one in enumerate(things):
        for j in range(i):
            if root(i) == root(j) or not any(p.Intersects(q) for p in boxes[i] for q in boxes[j]):
                continue
            if any(joined(i, j, x) for x in one[2].keys() & things[j][2].keys()):
                up[root(i)] = root(j)
    got: dict = {}
    for i, t in enumerate(things):
        got.setdefault(root(i), []).append(t)
    out = []
    for g in got.values():
        pads = sorted({t[1] for t in g if t[0] == "pad"})
        big = max(g, key=lambda t: (t[0] == "pad", t[4]))
        out.append({"pads": pads[:NAMED], "more": max(0, len(pads) - NAMED), "mm2": round(sum(t[4] for t in g), 1),
                    "layers": sorted({b.GetLayerName(x) for t in g for x in t[2]}), "at": [round(mm(big[3].x), 2), round(mm(big[3].y), 2)], "_n": len(pads)})
    out.sort(key=lambda p: (-p["_n"], -p["mm2"], p["at"]))
    return [{k: v for k, v in p.items() if k != "_n" and v not in (0, 0.0, [])} for p in out]


def cut_off(b, nets) -> list[dict]:
    """[{net, pads, ...}] of each piece with pads in it that isn't joined to its net's largest."""
    return [{"net": n, **p} for n in sorted(nets) for p in pieces(b, n)[1:] if p.get("pads")]
