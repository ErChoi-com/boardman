"""Silkscreen that a part draws past the board edge (a USB-C socket hangs its mouth over it, outline and all). The
fab cuts such lines off anyway, KiCad reports each one and fab_package refuses the order, so the lines are cut to the
board here: what is left is what would have been printed."""
from __future__ import annotations

import pcbnew

STEP_MM = 0.05      # a line is followed in steps this long to find where it leaves the board
KEEP_MM = 0.3       # a stub of a line shorter than this is dropped


def outline_of(b):
    """The board's area as a SHAPE_POLY_SET, or None when it has no closed outline."""
    edge = pcbnew.SHAPE_POLY_SET()
    return edge if b.GetBoardPolygonOutlines(edge, False) and edge.OutlineCount() else None


def stands_on(edge, fp) -> bool:
    """The part has a pad (or, with none, its own middle) on the board: it may hang over the edge, it isn't parked."""
    return any(edge.Contains(p) for p in [q.GetPosition() for q in fp.Pads()] or [fp.GetPosition()])


def trim_edge_silk(b) -> list[str]:
    """Cut the parts' silkscreen lines to the board, and drop the shapes wholly outside it. Returns the parts changed;
    a curved or filled shape that crosses the edge is left as it is, and so is a part parked beside the board."""
    edge = outline_of(b)
    if edge is None:
        return []
    gap = b.GetDesignSettings().m_SilkClearance + pcbnew.FromMM(0.01)
    inside = {}     # line width -> the board less the room such a line needs to its edge

    def board_for(width):
        if width not in inside:
            p = pcbnew.SHAPE_POLY_SET(edge)
            p.Deflate(width // 2 + gap, pcbnew.CORNER_STRATEGY_ALLOW_ACUTE_CORNERS, pcbnew.FromMM(0.005))
            inside[width] = p
        return inside[width]
    changed = set()
    for fp in b.GetFootprints():
        if not stands_on(edge, fp):
            continue
        for g in [g for g in fp.GraphicalItems() if g.GetClass() == "PCB_SHAPE"
                  and g.GetLayer() in (pcbnew.F_SilkS, pcbnew.B_SilkS)]:
            room = board_for(g.GetWidth())
            if g.GetShape() == pcbnew.SHAPE_T_SEGMENT:
                a, z = g.GetStart(), g.GetEnd()
                n = max(1, round(g.GetLength() / pcbnew.FromMM(STEP_MM)))
                at = [pcbnew.VECTOR2I(a.x + (z.x - a.x) * i // n, a.y + (z.y - a.y) * i // n) for i in range(n + 1)]
                kept = _runs([room.Contains(q) for q in at])
                if kept == [(0, n)]:
                    continue
                kept = [k for k in kept if (k[1] - k[0]) * STEP_MM >= KEEP_MM]
                for i, j in kept[1:]:       # a slot in the middle leaves a piece on each side
                    more = pcbnew.PCB_SHAPE(fp, pcbnew.SHAPE_T_SEGMENT)
                    more.SetLayer(g.GetLayer())
                    more.SetWidth(g.GetWidth())
                    more.SetStart(at[i])
                    more.SetEnd(at[j])
                    fp.Add(more)
                if kept:
                    g.SetStart(at[kept[0][0]])
                    g.SetEnd(at[kept[0][1]])
                else:
                    fp.Delete(g)
            else:
                box = g.GetBoundingBox()
                corners = [pcbnew.VECTOR2I(x, y) for x in (box.GetLeft(), box.GetRight())
                           for y in (box.GetTop(), box.GetBottom())]
                if any(edge.Contains(q) for q in corners) or edge.Collide(box.GetCenter(), 0):
                    continue
                fp.Delete(g)
            changed.add(fp.GetReference())
    return sorted(changed)


def _runs(inside: list[bool]) -> list[tuple[int, int]]:
    """(first, last) of each run of True."""
    out, start = [], None
    for i, x in enumerate([*inside, False]):
        if x and start is None:
            start = i
        elif not x and start is not None:
            out.append((start, i - 1))
            start = None
    return out
