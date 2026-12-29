"""Pad rows: the pads of a part that stand on a line."""
from __future__ import annotations

import math

MIN_ROW = 3                 # pads on a line before it counts as a row
LINE_TOL = 0.01             # mm: pads this close to a common line are on it


def _support(pad, d, layer=None) -> float:
    """How far the pad's copper reaches from the pad position along the unit direction ``d`` (exact for
    boxes: support function of a rounded rectangle; polygons by their vertices)."""
    best = None
    for l in (sorted(pad.shapes) if layer is None else (layer,)):
        for s in pad.shapes.get(l, ()):
            if s.kind == "box":
                cx, cy, ux, uy, ihw, ihh, r = s.g
                v = (cx - pad.x) * d[0] + (cy - pad.y) * d[1] + abs(d[0] * ux + d[1] * uy) * ihw \
                    + abs(d[1] * ux - d[0] * uy) * ihh + r
            else:
                v = max((x - pad.x) * d[0] + (y - pad.y) * d[1] for x, y in s.g)
            if best is None or v > best:
                best = v
    return best or 0.0


def _fp_pads(board) -> dict:
    m = getattr(board, "_v2_fp_pads", None)
    if m is None:
        m = {}
        for p in board.pads:
            if p.shapes and p.layers:
                m.setdefault(p.ref, []).append(p)
        board._v2_fp_pads = m
    return m


class Row:
    """Pads of one footprint on a line. ``grid`` rows are lines of a pad matrix (BGA)."""
    __slots__ = ("pads", "pitch", "pad_w", "grid")


def _cluster(items, tol=LINE_TOL):
    """[(value, payload)] -> [[payload, ...]] of values chained within ``tol`` (input order kept inside)."""
    out = []
    last = None
    for v, x in sorted(items, key=lambda it: it[0]):
        if last is None or v - last > tol:
            out.append([])
        out[-1].append(x)
        last = v
    return out


def footprint_rows(board, ref: str) -> list:
    """Pad rows of footprint ``ref`` (cached on the board). A row is >= 3 pads of the same extent along the
    line, with collinear centres, in the footprint's own axes; pads that sit on a row in both axes form a
    grid. The exposed pad of a QFN, mounting pads and 2-pad parts are in no row."""
    cache = getattr(board, "_v2_rows", None)
    if cache is None:
        cache = board._v2_rows = {}
    hit = cache.get(ref)
    if hit is not None:
        return hit
    pads = _fp_pads(board).get(ref) or []
    rows = cache[ref] = []
    if len(pads) < MIN_ROW:
        return rows
    # footprint axes: the pads' own box orientation modulo 90 degrees (most common), else the nearest pad pair
    angs = {}
    for p in pads:
        for l in sorted(p.shapes):
            for s in p.shapes[l]:
                if s.kind == "box" and (s.g[4] > 1e-9 or s.g[5] > 1e-9):
                    a = round(math.degrees(math.atan2(s.g[3], s.g[2])) % 90.0, 1) % 90.0
                    angs[a] = angs.get(a, 0) + 1
            break
    if angs:
        theta = min(angs, key=lambda a: (-angs[a], a))
    else:
        p0 = pads[0]
        near = min(pads[1:], key=lambda p: (round(math.hypot(p.x - p0.x, p.y - p0.y), 6), p.num, p.x, p.y))
        theta = math.degrees(math.atan2(near.y - p0.y, near.x - p0.x)) % 90.0
    th = math.radians(theta)
    u = (math.cos(th), math.sin(th))
    v = (-math.sin(th), math.cos(th))
    u = tuple(round(c, 12) for c in u)
    v = tuple(round(c, 12) for c in v)
    recs = []
    for p in pads:
        a = p.x * u[0] + p.y * u[1]
        b = p.x * v[0] + p.y * v[1]
        eu = _support(p, u) + _support(p, (-u[0], -u[1]))
        ev = _support(p, v) + _support(p, (-v[0], -v[1]))
        recs.append((p, a, b, eu, ev))

    def lines(coord, ext, along):
        groups = {}
        for r in recs:
            groups.setdefault((r[0].layers, round(r[ext], 2)), []).append(r)
        out, size, pitch = [], {}, {}
        for gk in sorted(groups):
            for cl in _cluster([(r[coord], r) for r in groups[gk]]):
                out.append(cl)
                xs = sorted(r[along] for r in cl)
                steps = [b2 - b1 for b1, b2 in zip(xs, xs[1:]) if b2 - b1 > 1e-6]
                for r in cl:
                    size[id(r[0])] = len(cl)
                    pitch[id(r[0])] = min(steps) if steps else 0.0
        return out, size, pitch

    ulines, hn, hp = lines(2, 3, 1)     # along u: constant b, same extent along u
    vlines, vn, vp = lines(1, 4, 2)     # along v: constant a, same extent along v

    def kind(pad):
        """'u' / 'v': the pad is on a row along that axis; 'g': a pad matrix (both ways, similar pitch)."""
        H, V = hn.get(id(pad), 0), vn.get(id(pad), 0)
        if H >= MIN_ROW and V >= MIN_ROW:
            pu, pv = hp[id(pad)], vp[id(pad)]
            if pu > 0 and pv > 0 and max(pu, pv) <= 1.5 * min(pu, pv):
                return "g"
            return "u" if pu <= pv else "v"             # a multi-row connector: the row is the denser line
        if H >= MIN_ROW:
            return "u"
        return "v" if V >= MIN_ROW else ""

    def make(members, coord, grid):
        if len(members) < MIN_ROW:
            return
        members = sorted(members, key=lambda r: (r[coord], r[0].num, r[0].x, r[0].y))
        row = Row()
        row.pads, row.grid = [r[0] for r in members], grid
        row.pitch = min((s for s in (b[coord] - a[coord] for a, b in zip(members, members[1:])) if s > 1e-6), default=0.0)
        row.pad_w = max(r[3] if coord == 1 else r[4] for r in members)
        rows.append(row)

    gridlines = []
    for ln in ulines:
        if len(ln) < MIN_ROW:
            continue
        g = [r for r in ln if kind(r[0]) == "g"]
        if len(g) >= MIN_ROW:
            gridlines.append(g)
        make([r for r in ln if kind(r[0]) == "u"], 1, False)
    for ln in vlines:
        if len(ln) < MIN_ROW:
            continue
        make([r for r in ln if kind(r[0]) == "v"], 2, False)
    for g in gridlines:
        make(g, 1, True)
    return rows
