"""render(board=...): a flat picture of a layout to look at, both sides on one: outline, courtyards with their references, pads, tracks and
vias by layer, and a line for every connection that is still open. Pours are left out: they cover what one wants to see."""
from __future__ import annotations

from pathlib import Path

import pcbnew

from ..app import load, mcp
from .courtyard import courtyard_poly

BACK, EDGE, OPEN, VIA = (22, 26, 34), (236, 214, 92), (255, 240, 70), (230, 230, 230)
TOP, BOTTOM = (205, 62, 62), (74, 128, 214)
INNER = ((104, 190, 104), (206, 125, 62), (170, 100, 200), (80, 190, 190))
MARGIN = 0.03           # of the longer side, round the board


def _colour(b, lid) -> tuple:
    if lid in (pcbnew.F_Cu, pcbnew.B_Cu):
        return TOP if lid == pcbnew.F_Cu else BOTTOM
    return INNER[(list(b.GetEnabledLayers().CuStack()).index(lid) - 1) % len(INNER)]


@mcp.tool()
def render_board(board_path: str, output: str | None = None, side: str = "both", labels: bool = True, width_px: int = 1400,
                 region_mm: list[float] | None = None, show: bool = True):
    """A flat picture of the layout, seen from above: parts with their references, pads, tracks and vias (red the top, blue the bottom), a
    yellow line for each connection still open; pours are left out. side: 'both', 'top' or 'bottom'. region_mm [x0, y0, x1, y1] looks
    closer at a part of the board. show=false only writes the file (PNG)."""
    from PIL import Image, ImageDraw, ImageFont
    if side not in ("both", "top", "bottom"):
        raise ValueError(f"side must be 'both', 'top' or 'bottom', got {side!r}")
    if isinstance(width_px, bool) or not isinstance(width_px, int) or not 200 <= width_px <= 4000:
        raise ValueError(f"width_px must be 200 to 4000, got {width_px!r}")
    b = load(board_path)
    if region_mm is None:
        r = b.GetBoardEdgesBoundingBox()
        if not r.GetWidth():
            r = b.ComputeBoundingBox(False, False)
        box = [r.GetLeft(), r.GetTop(), r.GetRight(), r.GetBottom()]
        pad = MARGIN * max(box[2] - box[0], box[3] - box[1])
        box = [box[0] - pad, box[1] - pad, box[2] + pad, box[3] + pad]
    elif not isinstance(region_mm, (list, tuple)) or len(region_mm) != 4 or region_mm[0] >= region_mm[2] or region_mm[1] >= region_mm[3]:
        raise ValueError(f"region_mm must be [x0, y0, x1, y1], got {region_mm!r}")
    else:
        box = [v * 1e6 for v in region_mm]
    if box[2] <= box[0] or box[3] <= box[1]:
        raise ValueError("the board has no outline and no parts: there is nothing to draw")
    k = min(width_px / (box[2] - box[0]), 2 * width_px / (box[3] - box[1]))
    at = lambda x, y: ((x - box[0]) * k, (y - box[1]) * k)  # noqa: E731
    img = Image.new("RGB", (max(1, round((box[2] - box[0]) * k)), max(1, round((box[3] - box[1]) * k))), BACK)
    d = ImageDraw.Draw(img)
    sides = [s for s in (pcbnew.B_Cu, pcbnew.F_Cu) if side == "both" or (side == "top") == (s == pcbnew.F_Cu)]

    def shape(ps, colour, fill=True, wide=1):
        for i in range(ps.OutlineCount()):
            line = ps.Outline(i)
            pts = [at(line.CPoint(j).x, line.CPoint(j).y) for j in range(line.PointCount())]
            if len(pts) > 2:
                d.polygon(pts, fill=colour if fill else None, outline=colour, width=wide)
    dim = lambda c, f: tuple(int(v * f + w * (1 - f)) for v, w in zip(c, BACK))  # noqa: E731
    fps = [f for f in b.GetFootprints() if (pcbnew.B_Cu if f.IsFlipped() else pcbnew.F_Cu) in sides]
    for f in fps:
        shape(courtyard_poly(f, pcbnew.B_CrtYd if f.IsFlipped() else pcbnew.F_CrtYd), dim(BOTTOM if f.IsFlipped() else TOP, 0.55), fill=False, wide=2)
    layers = [x for x in b.GetEnabledLayers().CuStack() if side == "both" or x in sides]
    for lid in sorted(layers, key=lambda x: (x == pcbnew.F_Cu, x != pcbnew.B_Cu)):
        for t in b.GetTracks():
            if t.Type() != pcbnew.PCB_VIA_T and t.GetLayer() == lid:
                pts = [t.GetStart(), *([t.GetMid()] if t.Type() == pcbnew.PCB_ARC_T else []), t.GetEnd()]
                w = max(1, round(t.GetWidth() * k))
                d.line([at(p.x, p.y) for p in pts], fill=dim(_colour(b, lid), 0.85), width=w, joint="curve")
    for p in b.GetPads():
        on = [s for s in sides if p.IsOnLayer(s)]
        if on:
            ps = pcbnew.SHAPE_POLY_SET()
            p.TransformShapeToPolygon(ps, on[-1], 0, 10000, pcbnew.ERROR_INSIDE)
            shape(ps, dim((214, 178, 84), 0.9) if p.HasHole() else _colour(b, on[-1]))
    for t in b.GetTracks():
        if t.Type() == pcbnew.PCB_VIA_T:
            (x, y), r = at(t.GetPosition().x, t.GetPosition().y), max(1.5, t.GetWidth(pcbnew.F_Cu) * k / 2)
            d.ellipse([x - r, y - r, x + r, y + r], fill=VIA)
    for g in b.GetDrawings():
        if g.GetLayer() == pcbnew.Edge_Cuts and isinstance(g, pcbnew.PCB_SHAPE):
            ps = pcbnew.SHAPE_POLY_SET()
            g.TransformShapeToPolygon(ps, pcbnew.Edge_Cuts, 0, 10000, pcbnew.ERROR_INSIDE)
            shape(ps, EDGE)
    from .pcb_more import get_ratsnest
    open_ = get_ratsnest(board_path, max_airwires=2000)["airwires"]
    many = len(open_) > 40          # a board that isn't routed: thin and dim, or they hide the parts
    for a in open_:
        d.line([at(*(v * 1e6 for v in a[e])) for e in ("from_mm", "to_mm")], fill=dim(OPEN, 0.45 if many else 0.95), width=1 if many else 4)
    if labels:
        for f in sorted(fps, key=lambda f: f.GetReference()):
            r = f.GetBoundingBox(False, False)
            x, y = at(r.GetCenter().x, r.GetCenter().y)
            size = max(11, min(26, int(min(r.GetWidth(), r.GetHeight()) * k * 0.45)))
            d.text((x, y), f.GetReference(), fill=(255, 255, 255), anchor="mm", font=ImageFont.load_default(size), stroke_width=2, stroke_fill=BACK)
    out = Path(output) if output else Path(board_path).resolve().parent / "outputs" / "render" / f"{Path(board_path).stem}-layout.png"
    if out.suffix.lower() != ".png":
        raise ValueError("output must end in .png")
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)
    said = {"file": str(out), "width": img.width, "height": img.height, "mm_per_px": round(1 / (k * 1e6), 4),
            "top_left_mm": [round(box[0] / 1e6, 2), round(box[1] / 1e6, 2)], "open": len(open_)}
    if not show:
        return said
    from mcp.server.fastmcp import Image as Picture
    return [Picture(path=str(out)), said]
