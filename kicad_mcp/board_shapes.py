"""Board shapes and drawings: outline shapes (circle, polygon, obround, rounded rectangle), cutouts,
DXF outline import, graphics on any layer (list / add / update / delete), dimensions, SVG logos,
and import of other CAD formats. Outline shapes, graphics edit and the SVG and vendor-format imports
follow mixelpixx/KiCAD-MCP-Server (MIT); _mixelpixx/svg_import.py is its file, copied unchanged."""
from __future__ import annotations

import math
import re
import subprocess
from pathlib import Path

import pcbnew

from .app import KICAD_CLI, check_not_open, forget, iu, layer_id, load, mcp, mm, pt, save

_W_EDGE = 0.1


def _shape(b, kind, layer, width_mm):
    s = pcbnew.PCB_SHAPE(b)
    s.SetShape(kind)
    s.SetLayer(layer)
    s.SetWidth(iu(width_mm, "width"))
    return s


def _seg(b, a, c, layer, w):
    s = _shape(b, pcbnew.SHAPE_T_SEGMENT, layer, w)
    s.SetStart(pt(*a))
    s.SetEnd(pt(*c))
    b.Add(s)
    return s


def _arc(b, start, mid, end, layer, w):
    s = _shape(b, pcbnew.SHAPE_T_ARC, layer, w)
    s.SetArcGeometry(pt(*start), pt(*mid), pt(*end))
    b.Add(s)
    return s


def _circle(b, cx, cy, r, layer, w, filled=False):
    if r <= 0:
        raise ValueError("radius must be > 0")
    s = _shape(b, pcbnew.SHAPE_T_CIRCLE, layer, w)
    s.SetCenter(pt(cx, cy))
    s.SetEnd(pt(cx + r, cy))
    s.SetFilled(filled)
    b.Add(s)
    return s


def _poly(b, points, layer, w, filled):
    if len(points) < 3:
        raise ValueError("a polygon needs at least 3 points")
    s = _shape(b, pcbnew.SHAPE_T_POLY, layer, w)
    s.SetPolyPoints([pt(x, y) for x, y in points])
    s.SetFilled(filled)
    b.Add(s)
    return s


def _rounded_rect(b, x, y, w, h, r, layer, lw):
    r = min(r, w / 2, h / 2)
    x0, y0, x1, y1 = x, y, x + w, y + h
    for a, c in [((x0 + r, y0), (x1 - r, y0)), ((x1, y0 + r), (x1, y1 - r)),
                 ((x1 - r, y1), (x0 + r, y1)), ((x0, y1 - r), (x0, y0 + r))]:
        if math.dist(a, c) > 1e-6:
            _seg(b, a, c, layer, lw)
    k = r * (1 - math.sqrt(0.5))
    for s, m, e in [((x0, y0 + r), (x0 + k, y0 + k), (x0 + r, y0)), ((x1 - r, y0), (x1 - k, y0 + k), (x1, y0 + r)),
                    ((x1, y1 - r), (x1 - k, y1 - k), (x1 - r, y1)), ((x0 + r, y1), (x0 + k, y1 - k), (x0, y1 - r))]:
        _arc(b, s, m, e, layer, lw)


def _draw_shape(b, shape: str, p: dict, layer, width_mm: float, filled: bool = False) -> int:
    """Draw one closed shape; returns how many items it made."""
    n0 = len(list(b.GetDrawings()))
    if shape == "rect":
        x, y, w, h = p["x_mm"], p["y_mm"], p["width_mm"], p["height_mm"]
        if w <= 0 or h <= 0:
            raise ValueError("width_mm and height_mm must be > 0")
        r = float(p.get("corner_radius_mm", 0) or 0)
        if r > 0:
            _rounded_rect(b, x, y, w, h, r, layer, width_mm)
        else:
            s = _shape(b, pcbnew.SHAPE_T_RECT, layer, width_mm)
            s.SetStart(pt(x, y))
            s.SetEnd(pt(x + w, y + h))
            s.SetFilled(filled)
            b.Add(s)
    elif shape == "circle":
        _circle(b, p["cx_mm"], p["cy_mm"], p["radius_mm"], layer, width_mm, filled)
    elif shape == "obround":  # stadium / slot
        x, y, w, h = p["x_mm"], p["y_mm"], p["width_mm"], p["height_mm"]
        if w <= 0 or h <= 0:
            raise ValueError("width_mm and height_mm must be > 0")
        _rounded_rect(b, x, y, w, h, min(w, h) / 2, layer, width_mm)
    elif shape == "polygon":
        pts = [tuple(map(float, q[:2])) for q in p["points_mm"]]
        if filled or layer != pcbnew.Edge_Cuts:
            _poly(b, pts, layer, width_mm, filled)
        else:
            if len(pts) < 3:
                raise ValueError("a polygon needs at least 3 points")
            for i in range(len(pts)):
                _seg(b, pts[i], pts[(i + 1) % len(pts)], layer, width_mm)
    else:
        raise ValueError("shape must be rect, circle, obround or polygon")
    return len(list(b.GetDrawings())) - n0


def _shape_params(shape, x_mm, y_mm, width_mm, height_mm, corner_radius_mm, radius_mm, points_mm):
    if shape in ("rect", "obround"):
        if None in (x_mm, y_mm, width_mm, height_mm):
            raise ValueError(f"{shape} needs x_mm, y_mm, width_mm, height_mm")
        return {"x_mm": x_mm, "y_mm": y_mm, "width_mm": width_mm, "height_mm": height_mm,
                "corner_radius_mm": corner_radius_mm}
    if shape == "circle":
        if None in (x_mm, y_mm, radius_mm):
            raise ValueError("circle needs x_mm, y_mm (the centre) and radius_mm")
        return {"cx_mm": x_mm, "cy_mm": y_mm, "radius_mm": radius_mm}
    if shape == "polygon":
        if not points_mm:
            raise ValueError("polygon needs points_mm [[x,y],...]")
        return {"points_mm": points_mm}
    raise ValueError("shape must be rect, circle, obround or polygon")


def _clear_edges(b):
    for d in list(b.GetDrawings()):
        if d.GetLayer() == pcbnew.Edge_Cuts:
            b.Delete(d)


def _outline_check(b) -> dict:
    ps = pcbnew.SHAPE_POLY_SET()
    ok = b.GetBoardPolygonOutlines(ps, False)
    out = {"closed": bool(ok and ps.OutlineCount() > 0), "outlines": ps.OutlineCount() if ok else 0}
    if out["closed"]:
        out["holes"] = sum(ps.HoleCount(i) for i in range(ps.OutlineCount()))
        out["area_mm2"] = round(ps.Area() / 1e12, 2)
        bb = ps.BBox()
        out["bbox_mm"] = [mm(bb.GetLeft()), mm(bb.GetTop()), mm(bb.GetRight()), mm(bb.GetBottom())]
    return out


@mcp.tool()
def set_board_shape(board_path: str, shape: str, x_mm: float | None = None, y_mm: float | None = None,
                    width_mm: float | None = None, height_mm: float | None = None, corner_radius_mm: float = 0,
                    radius_mm: float | None = None, points_mm: list[list[float]] | None = None,
                    replace_existing: bool = True) -> dict:
    """Draw the board outline on Edge.Cuts. shape: 'rect' (x,y,width,height, optional corner_radius_mm),
    'obround' (rect with fully round ends), 'circle' (x,y = centre, radius_mm), or 'polygon'
    (points_mm [[x,y],...], any number of corners, closed for you). Returns whether KiCad sees a closed
    outline, its area and bounding box. Add holes inside it with add_board_cutout."""
    b = load(board_path)
    p = _shape_params(shape, x_mm, y_mm, width_mm, height_mm, corner_radius_mm, radius_mm, points_mm)
    if replace_existing:
        _clear_edges(b)
    _draw_shape(b, shape, p, pcbnew.Edge_Cuts, _W_EDGE)
    save(b, board_path)
    return {"shape": shape, **_outline_check(b)}


@mcp.tool()
def add_board_cutout(board_path: str, shape: str, x_mm: float | None = None, y_mm: float | None = None,
                     width_mm: float | None = None, height_mm: float | None = None, corner_radius_mm: float = 0,
                     radius_mm: float | None = None, points_mm: list[list[float]] | None = None) -> dict:
    """Cut a hole or slot through the board (inside the outline): same shapes as set_board_shape.
    Pours and DRC respect it. Returns the outline check with the hole count."""
    b = load(board_path)
    before = _outline_check(b)
    if not before["closed"]:
        raise ValueError("Draw the board outline first (set_board_shape)")
    p = _shape_params(shape, x_mm, y_mm, width_mm, height_mm, corner_radius_mm, radius_mm, points_mm)
    _draw_shape(b, shape, p, pcbnew.Edge_Cuts, _W_EDGE)
    after = _outline_check(b)
    if not after["closed"] or after.get("holes", 0) <= before.get("holes", 0):
        forget(board_path)  # drop the edit: the cutout is not inside the board or crosses its edge
        raise ValueError("The cutout must lie fully inside the board outline without touching it")
    save(b, board_path)
    return after


# ----------------------------------------------------------------------------- DXF
def _dxf_entities(text: str):
    """Yield (type, {group code: [values]}) for each entity in the ENTITIES section (ASCII DXF)."""
    lines = text.splitlines()
    pairs = [(lines[i].strip(), lines[i + 1].strip()) for i in range(0, len(lines) - 1, 2)]
    in_ent, cur, typ = False, None, None
    for code, val in pairs:
        if code == "0":
            if cur is not None:
                yield typ, cur
                cur = None
            if val == "SECTION":
                continue
            if val == "ENDSEC":
                in_ent = False
                continue
            if in_ent:
                typ, cur = val, {"_seq": []}
        elif code == "2" and val == "ENTITIES" and cur is None:
            in_ent = True
        elif cur is not None:
            cur.setdefault(code, []).append(val)
            cur["_seq"].append((code, val))
    if cur is not None:
        yield typ, cur


def _f(d, code, i=0, default=0.0):
    try:
        return float(d[code][i])
    except (KeyError, IndexError, ValueError):
        return default


@mcp.tool()
def import_dxf_outline(board_path: str, dxf_path: str, layer: str = "Edge.Cuts", offset_x_mm: float = 0,
                       offset_y_mm: float = 0, scale: float = 1.0, replace_existing: bool = True) -> dict:
    """Import a DXF drawing (ASCII DXF from a mechanical CAD tool) as the board outline or onto another
    layer: LINE, ARC, CIRCLE, LWPOLYLINE / POLYLINE (with bulges). DXF Y points up, so it is flipped;
    offset moves the drawing; scale converts units (e.g. 25.4 for an inch drawing)."""
    p = Path(dxf_path)
    if not p.is_file():
        raise FileNotFoundError(f"No DXF at {p}")
    if not (1e-6 < abs(scale) < 1e6):
        raise ValueError("scale out of range")
    text = p.read_text(encoding="utf-8", errors="replace")
    b = load(board_path)
    lid = layer_id(b, layer)
    if replace_existing and lid == pcbnew.Edge_Cuts:
        _clear_edges(b)
    X = lambda x: offset_x_mm + x * scale
    Y = lambda y: offset_y_mm - y * scale
    counts: dict = {}

    def bulge_seg(a, c, bulge):
        if abs(bulge) < 1e-9:
            _seg(b, (X(a[0]), Y(a[1])), (X(c[0]), Y(c[1])), lid, _W_EDGE)
            return
        # arc through the bulge midpoint: sagitta = bulge * chord / 2 (DXF coordinates, before the flip)
        mx, my = (a[0] + c[0]) / 2, (a[1] + c[1]) / 2
        dx, dy = c[0] - a[0], c[1] - a[1]
        s = bulge * math.hypot(dx, dy) / 2
        n = math.hypot(dx, dy) or 1
        mid = (mx + dy / n * s, my - dx / n * s)
        _arc(b, (X(a[0]), Y(a[1])), (X(mid[0]), Y(mid[1])), (X(c[0]), Y(c[1])), lid, _W_EDGE)

    poly_pending = None
    for typ, d in _dxf_entities(text):
        counts[typ] = counts.get(typ, 0) + 1
        if typ == "LINE":
            _seg(b, (X(_f(d, "10")), Y(_f(d, "20"))), (X(_f(d, "11")), Y(_f(d, "21"))), lid, _W_EDGE)
        elif typ == "CIRCLE":
            _circle(b, X(_f(d, "10")), Y(_f(d, "20")), abs(_f(d, "40") * scale), lid, _W_EDGE)
        elif typ == "ARC":
            cx, cy, r = _f(d, "10"), _f(d, "20"), _f(d, "40")
            a0, a1 = math.radians(_f(d, "50")), math.radians(_f(d, "51"))
            if a1 <= a0:
                a1 += 2 * math.pi
            am = (a0 + a1) / 2
            P = lambda a: (X(cx + r * math.cos(a)), Y(cy + r * math.sin(a)))
            _arc(b, P(a0), P(am), P(a1), lid, _W_EDGE)
        elif typ == "LWPOLYLINE":
            vs, bulges = [], []
            for code, val in d["_seq"]:  # 42 (bulge) follows its own vertex's 10/20
                if code == "10":
                    vs.append([float(val), 0.0]); bulges.append(0.0)
                elif code == "20" and vs:
                    vs[-1][1] = float(val)
                elif code == "42" and vs:
                    bulges[-1] = float(val)
            closed = int(_f(d, "70")) & 1
            for i in range(len(vs) - (0 if closed else 1)):
                bulge_seg(vs[i], vs[(i + 1) % len(vs)], bulges[i])
        elif typ == "POLYLINE":
            poly_pending = {"closed": int(_f(d, "70")) & 1, "v": []}
        elif typ == "VERTEX" and poly_pending is not None:
            poly_pending["v"].append(((_f(d, "10"), _f(d, "20")), _f(d, "42")))
        elif typ == "SEQEND" and poly_pending is not None:
            v = poly_pending["v"]
            for i in range(len(v) - (0 if poly_pending["closed"] else 1)):
                bulge_seg(v[i][0], v[(i + 1) % len(v)][0], v[i][1])
            poly_pending = None
    used = {k: v for k, v in counts.items() if k in ("LINE", "ARC", "CIRCLE", "LWPOLYLINE", "POLYLINE")}
    if not used:
        forget(board_path)
        raise ValueError(f"No LINE/ARC/CIRCLE/POLYLINE entities in the DXF (found {counts or 'nothing'}); "
                         "export it as ASCII DXF R12 or later")
    save(b, board_path)
    return {"entities": used, "skipped": {k: v for k, v in counts.items() if k not in used and k not in ("VERTEX", "SEQEND")},
            **(_outline_check(b) if lid == pcbnew.Edge_Cuts else {})}


# ----------------------------------------------------------------------------- graphics
def _uuid(item) -> str:
    return item.m_Uuid.AsString()


def _gfx(b, item) -> dict:
    bb = item.GetBoundingBox()
    d = {"uuid": _uuid(item), "type": item.GetClass(), "layer": b.GetLayerName(item.GetLayer()),
         "bbox_mm": [mm(bb.GetLeft()), mm(bb.GetTop()), mm(bb.GetRight()), mm(bb.GetBottom())]}
    if isinstance(item, pcbnew.PCB_SHAPE):
        d["shape"] = item.ShowShape()
        d["width_mm"] = mm(item.GetWidth())
    if hasattr(item, "GetText"):
        d["text"] = item.GetText()
    return d


@mcp.tool()
def list_graphics(board_path: str, layer: str | None = None) -> list[dict]:
    """Board drawings (lines, arcs, circles, polygons, texts, dimensions...) with uuid, layer and bounds;
    optionally on one layer (e.g. 'Edge.Cuts', 'F.SilkS')."""
    b = load(board_path)
    out = [_gfx(b, d) for d in b.GetDrawings()]
    return [d for d in out if layer is None or d["layer"] == b.GetLayerName(layer_id(b, layer))]


@mcp.tool()
def delete_graphic(board_path: str, uuid: str) -> str:
    """Delete one board drawing by its uuid (from list_graphics)."""
    b = load(board_path)
    for d in list(b.GetDrawings()):
        if _uuid(d) == uuid:
            b.Delete(d)
            save(b, board_path)
            return f"Deleted {uuid}"
    raise KeyError(f"No drawing with uuid {uuid}")


@mcp.tool()
def add_graphic(board_path: str, kind: str, layer: str = "F.SilkS", points_mm: list[list[float]] | None = None,
                x_mm: float | None = None, y_mm: float | None = None, width_mm: float | None = None,
                height_mm: float | None = None, radius_mm: float | None = None, line_width_mm: float = 0.15,
                filled: bool = False) -> dict:
    """Draw on any layer: kind 'line' (points_mm, a polyline), 'arc' (points_mm [start, mid, end]),
    'rect' (x,y,width,height), 'circle' (x,y centre, radius_mm) or 'polygon' (points_mm). filled for
    rect/circle/polygon (e.g. a copper-free mark on a mask layer, a filled silkscreen logo)."""
    b = load(board_path)
    lid = layer_id(b, layer)
    n0 = len(list(b.GetDrawings()))
    if kind == "line":
        if not points_mm or len(points_mm) < 2:
            raise ValueError("line needs points_mm with 2+ points")
        for a, c in zip(points_mm, points_mm[1:]):
            _seg(b, a[:2], c[:2], lid, line_width_mm)
    elif kind == "arc":
        if not points_mm or len(points_mm) != 3:
            raise ValueError("arc needs points_mm [start, mid, end]")
        _arc(b, *[q[:2] for q in points_mm], lid, line_width_mm)
    else:
        p = _shape_params({"rect": "rect", "circle": "circle", "polygon": "polygon"}.get(kind, kind),
                          x_mm, y_mm, width_mm, height_mm, 0, radius_mm, points_mm)
        _draw_shape(b, kind, p, lid, line_width_mm, filled)
    save(b, board_path)
    new = list(b.GetDrawings())[n0:]
    return {"added": len(new), "uuids": [_uuid(d) for d in new]}


@mcp.tool()
def add_dimension(board_path: str, kind: str, points_mm: list[list[float]], layer: str = "Cmts.User",
                  height_mm: float = 3.0, text: str | None = None, precision: int = 2) -> dict:
    """Add a dimension annotation: kind 'aligned' (points [a, b]: measures a-b, drawn height_mm off the
    line), 'orthogonal' (a, b: horizontal or vertical distance), 'radial' (centre, point on the circle),
    'leader' (start, end, with `text`), 'center' (centre mark: centre, a point on the edge)."""
    b = load(board_path)
    if not points_mm or len(points_mm) < 2:
        raise ValueError("points_mm needs two points")
    a, c = pt(*points_mm[0][:2]), pt(*points_mm[1][:2])
    cls = {"aligned": pcbnew.PCB_DIM_ALIGNED, "orthogonal": pcbnew.PCB_DIM_ORTHOGONAL,
           "radial": pcbnew.PCB_DIM_RADIAL, "leader": pcbnew.PCB_DIM_LEADER, "center": pcbnew.PCB_DIM_CENTER}.get(kind)
    if cls is None:
        raise ValueError("kind must be aligned, orthogonal, radial, leader or center")
    d = cls(b)
    d.SetLayer(layer_id(b, layer))
    if hasattr(d, "SetUnitsMode"):
        d.SetUnitsMode(pcbnew.DIM_UNITS_MODE_MM)  # default is inches
    if hasattr(d, "SetUnits"):
        d.SetUnits(pcbnew.EDA_UNITS_MM)
    d.SetStart(a)
    d.SetEnd(c)
    if kind in ("aligned", "orthogonal") and hasattr(d, "SetHeight"):
        d.SetHeight(iu(height_mm, "height"))
    if kind == "leader" and text:
        d.SetOverrideTextEnabled(True)
        d.SetOverrideText(text)
    if hasattr(d, "SetPrecision"):
        try:
            d.SetPrecision(max(0, min(5, int(precision))))
        except TypeError:
            pass
    b.Add(d)
    d.Update()
    save(b, board_path)
    out = {"kind": kind, "uuid": _uuid(d)}
    if hasattr(d, "GetMeasuredValue") and kind != "leader":
        out["measured_mm"] = mm(int(d.GetMeasuredValue()))
    return out


# ----------------------------------------------------------------------------- logos, other formats
def _inside(pt_, poly) -> bool:
    x, y = pt_
    c = False
    for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]):
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            c = not c
    return c


def _svg_polygons(svg_path: str) -> list:
    """Polygons (lists of (x, y) in SVG units, y down) from mixelpixx's SVG parser."""
    import xml.etree.ElementTree as ET
    from ._mixelpixx import svg_import as SV
    try:
        root = ET.parse(svg_path).getroot()
    except ET.ParseError as e:
        raise ValueError(f"Not a readable SVG: {e}") from None
    polys = []
    for poly in SV._extract_polygons_from_element(root, SV._identity()):
        pts = [(float(x), float(y)) for x, y in poly]
        while len(pts) > 1 and math.dist(pts[0], pts[-1]) < 1e-9:
            pts.pop()
        if len(pts) >= 3 and all(map(math.isfinite, (c for q in pts for c in q))):
            polys.append(pts)
    if not polys:
        raise ValueError("No filled shapes found in the SVG")
    return polys


@mcp.tool()
def import_svg_logo(board_path: str, svg_path: str, x_mm: float, y_mm: float, width_mm: float,
                    layer: str = "F.SilkS") -> dict:
    """Put an SVG logo or artwork on the board (silkscreen, copper or mask layer) as filled polygons,
    scaled to width_mm with its top-left corner at (x, y). Paths, rects, circles, polygons and group
    transforms are supported; curves become short straight pieces. A shape inside another is a hole
    (even-odd), so rings, letters like O and A, and cut-out logos keep their holes.
    (SVG parsing is mixelpixx's importer.)"""
    if not Path(svg_path).is_file():
        raise FileNotFoundError(f"No SVG at {svg_path}")
    if not (0.1 <= width_mm <= 1000):
        raise ValueError("width_mm must be between 0.1 and 1000")
    b = load(board_path)
    lid = layer_id(b, layer)
    polys = _svg_polygons(svg_path)
    xs = [x for p in polys for x, _ in p]
    ys = [y for p in polys for _, y in p]
    w = max(xs) - min(xs)
    if w <= 0:
        raise ValueError("The SVG shapes have no width")
    k = width_mm / w
    x0, y0 = min(xs), min(ys)
    polys = [[(x_mm + (x - x0) * k, y_mm + (y - y0) * k) for x, y in p] for p in polys]
    area = [_area(p) for p in polys]
    # nesting depth: how many other shapes contain this one; even depth fills, odd depth is a hole
    parent, depth = [], []
    for i, p in enumerate(polys):
        cont = [j for j, q in enumerate(polys) if j != i and area[j] > area[i] and _inside(p[0], q)]
        depth.append(len(cont))
        parent.append(min(cont, key=lambda j: area[j]) if cont else None)
    ps = pcbnew.SHAPE_POLY_SET()
    index = {}
    for i, p in enumerate(polys):
        if depth[i] % 2 == 0:
            ch = pcbnew.SHAPE_LINE_CHAIN()
            for x, y in p:
                ch.Append(pt(x, y))
            ch.SetClosed(True)
            index[i] = ps.AddOutline(ch)
    for i, p in enumerate(polys):
        if depth[i] % 2 == 1 and parent[i] in index:
            ch = pcbnew.SHAPE_LINE_CHAIN()
            for x, y in p:
                ch.Append(pt(x, y))
            ch.SetClosed(True)
            ps.AddHole(ch, index[parent[i]])
    ps.Simplify()
    ps.Fracture()
    n = 0
    for o in range(ps.OutlineCount()):
        one = pcbnew.SHAPE_POLY_SET()
        one.AddOutline(ps.Outline(o))
        s = _shape(b, pcbnew.SHAPE_T_POLY, lid, 0)
        s.SetPolyShape(one)
        s.SetFilled(True)
        b.Add(s)
        n += 1
    save(b, board_path)
    return {"polygon_count": n, "holes": sum(1 for d in depth if d % 2), "logo_width_mm": round(width_mm, 3),
            "logo_height_mm": round((max(ys) - y0) * k, 3), "layer": b.GetLayerName(lid)}


def _area(p) -> float:
    return abs(sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(p, p[1:] + p[:1]))) / 2


@mcp.tool()
def import_board(source_path: str, output_board: str, fmt: str = "auto") -> dict:
    """Convert a board from another CAD tool to KiCad with KiCad's own importer: fmt auto | altium |
    eagle | pads | cadstar | fabmaster | pcad | solidworks (Cadence Allegro .brd: auto).
    Schematics are not converted (KiCad has no command-line importer for them)."""
    fmts = {"auto", "pads", "altium", "eagle", "cadstar", "fabmaster", "pcad", "solidworks"}
    if fmt not in fmts:
        raise ValueError(f"fmt must be one of {sorted(fmts)}")
    src = Path(source_path)
    if not src.is_file():
        raise FileNotFoundError(f"No file at {src}")
    out = Path(output_board)
    if out.suffix != ".kicad_pcb":
        raise ValueError("output_board must end in .kicad_pcb")
    out.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run([str(KICAD_CLI), "pcb", "import", "--format", fmt, "-o", str(out), str(src)],
                       capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=600)
    if r.returncode != 0 or not out.exists():
        raise RuntimeError(f"Import failed (exit {r.returncode}): {(r.stderr or r.stdout)[-600:]}")
    used = re.search(r"using (\S+) format", r.stdout + r.stderr, re.I)
    b = load(str(out))
    return {"board": str(out), "format": used.group(1) if used else fmt, "footprints": len(b.GetFootprints()),
            "nets": b.GetNetCount(), "tracks": len(b.GetTracks())}
