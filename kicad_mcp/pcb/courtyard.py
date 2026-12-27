"""Footprint courtyards, shared by pcb_more (overlap checks, properties) and layout (placement).

KiCad builds a footprint's courtyard polygons from its F/B.CrtYd drawings (BuildCourtyardCaches);
these helpers are the one place that reads them.
"""
from __future__ import annotations

import pcbnew

from ..app import iu, mm


def courtyard_poly(fp, lid) -> "pcbnew.SHAPE_POLY_SET":
    """A copy of the footprint's courtyard on layer lid (F_CrtYd / B_CrtYd), board coordinates."""
    fp.BuildCourtyardCaches()
    return pcbnew.SHAPE_POLY_SET(fp.GetCourtyard(lid))


def virtual_courtyard(fp, lid, pos) -> "pcbnew.SHAPE_POLY_SET":
    """The courtyard as it would be with the footprint at pos ([x, y] or [x, y, rotation_deg], mm),
    without moving it. pos None: where it is now."""
    ps = courtyard_poly(fp, lid)
    if pos is None or not ps.OutlineCount():
        return ps
    cur = fp.GetPosition()
    if len(pos) == 3:
        d = pos[2] - fp.GetOrientationDegrees()
        if d % 360:
            ps.Rotate(pcbnew.EDA_ANGLE(d, pcbnew.DEGREES_T), cur)
    ps.Move(pcbnew.VECTOR2I(iu(pos[0]) - cur.x, iu(pos[1]) - cur.y))
    return ps


def _bbox_mm(bb) -> list[float]:
    return [mm(bb.GetLeft()), mm(bb.GetTop()), mm(bb.GetRight()), mm(bb.GetBottom())]


def courtyard_bbox_mm(fp) -> tuple[list[float], bool]:
    """(bbox [l, t, r, b] mm, has_courtyard): the courtyard on the footprint's own side, or the body
    without text when it has none. The box includes the outline's stroke (placement clearance)."""
    try:
        cy = courtyard_poly(fp, pcbnew.B_CrtYd if fp.IsFlipped() else pcbnew.F_CrtYd)
        if cy.OutlineCount() > 0:
            bb = cy.BBox()
            if bb.GetWidth() > 0:
                return _bbox_mm(bb), True
    except Exception:
        pass
    return _bbox_mm(fp.GetBoundingBox(False, False)), False


def courtyard_rects_mm(fp) -> list[list[float]]:
    """The courtyard on the footprint's own side cut into [l, t, r, b] boxes (mm), when it is one shape of horizontal and
    vertical edges (a chip with its corners cut out, a connector with a step); [] for a plain box or any other shape."""
    ps = courtyard_poly(fp, pcbnew.B_CrtYd if fp.IsFlipped() else pcbnew.F_CrtYd)
    if ps.OutlineCount() != 1:
        return []
    o = ps.Outline(0)
    pts = [(round(mm(o.CPoint(i).x), 4), round(mm(o.CPoint(i).y), 4)) for i in range(o.PointCount())]
    edges = [(a, b) for a, b in zip(pts, pts[1:] + pts[:1]) if a != b]
    if len(edges) <= 4 or any(a[0] != b[0] and a[1] != b[1] for a, b in edges):
        return []
    out, ys = [], sorted({y for _, y in pts})
    for top, low in zip(ys, ys[1:]):
        at = sorted(a[0] for a, b in edges if a[0] == b[0] and min(a[1], b[1]) <= top and max(a[1], b[1]) >= low)
        for left, right in zip(at[::2], at[1::2]):
            above = next((r for r in out if r[3] == top and r[0] == left and r[2] == right), None)
            if above:
                above[3] = low
            else:
                out.append([left, top, right, low])
    return out if len(out) > 1 else []
