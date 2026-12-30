"""Footprint placement and board-geometry tools (file based, via pcbnew)."""
from __future__ import annotations

import math
from pathlib import Path

import pcbnew

from .pcb_extra import keepout_zone
from ..answer import first
from ..app import (iu, FOOTPRINT_DIR, angle, find_fp, flip, fp_info, layer_id, load, load_footprint, mcp, mm, movable,
                  offset, pt, resolve_fp_lib, save)


@mcp.tool()
def board_info(board_path: str) -> dict:
    """Summary of a .kicad_pcb: outline, layer count, footprint/track/via/zone/net counts, and `extents`: the boxes
    [x0, y0, x1, y1] (mm) round everything on it and round each kind of thing."""
    from .pcb_more import board_extents
    b = load(board_path)
    bbox = b.GetBoardEdgesBoundingBox()
    tracks = list(b.GetTracks())
    vias = [t for t in tracks if isinstance(t, pcbnew.PCB_VIA)]
    return {
        "copper_layers": b.GetCopperLayerCount(),
        "footprints": len(b.GetFootprints()),
        "tracks": len(tracks) - len(vias),
        "vias": len(vias),
        "zones": len(list(b.Zones())),
        "nets": b.GetNetCount() - 1,
        "outline_mm": {"x": mm(bbox.GetX()), "y": mm(bbox.GetY()),
                        "width": mm(bbox.GetWidth()), "height": mm(bbox.GetHeight())},
        "extents": {k: v for k, v in board_extents(board_path).items() if v},
    }


@mcp.tool()
def list_footprints(board_path: str) -> list[dict]:
    """List every footprint on the board with its position (mm), rotation and side."""
    return [fp_info(fp) for fp in load(board_path).GetFootprints()]


@mcp.tool()
def get_pads(board_path: str, ref: str) -> list[dict]:
    """Pads of one footprint: number, absolute position (mm), net, size."""
    fp = find_fp(load(board_path), ref)
    out = []
    for p in fp.Pads():
        pos, size = p.GetPosition(), p.GetSize(pcbnew.F_Cu) if hasattr(p, "GetSize") else None
        out.append({"pad": f"{ref}.{p.GetNumber()}", "x_mm": mm(pos.x), "y_mm": mm(pos.y),
                    "net": p.GetNetname() or None,
                    "size_mm": [mm(size.x), mm(size.y)] if size is not None else None})
    return out


@mcp.tool()
def move_footprint(board_path: str, ref: str, x_mm: float | None = None, y_mm: float | None = None, relative: bool = False,
                   rotation_deg: float | None = None, turn_deg: float | None = None, side: str | None = None) -> dict:
    """Where a footprint stands: its place (x_mm, y_mm; by that much when relative=True), its angle (rotation_deg, or turn_deg more than
    now, counter-clockwise) and its side ('top' | 'bottom'). What is left out stays as it is. Several parts: a list."""
    if side not in (None, "top", "bottom"):
        raise ValueError("side must be 'top' or 'bottom'")
    if all(v is None for v in (x_mm, y_mm, rotation_deg, turn_deg, side)):
        raise ValueError("nothing to change: give x_mm and y_mm, rotation_deg, turn_deg or side")
    if rotation_deg is not None and turn_deg is not None:
        raise ValueError("give rotation_deg (the angle) or turn_deg (by how much), not both")
    b = load(board_path)
    fp = movable(find_fp(b, ref))
    rot = angle(rotation_deg) if rotation_deg is not None else angle(turn_deg, "turn_deg") if turn_deg is not None else None
    at = fp.GetPosition()
    if relative:
        new = offset(at, x_mm or 0.0, y_mm or 0.0)
    else:
        new = pt(mm(at.x) if x_mm is None else x_mm, mm(at.y) if y_mm is None else y_mm)
    if side is not None and (side == "bottom") != fp.IsFlipped():
        flip(fp)
    if x_mm is not None or y_mm is not None:
        fp.SetPosition(new)
    if rot is not None:
        fp.SetOrientationDegrees(rot if turn_deg is None else angle(fp.GetOrientationDegrees() + rot))
    save(b, board_path)
    return fp_info(fp)


@mcp.tool()
def move_footprints(board_path: str, moves: list[dict]) -> list[dict]:
    """Move several footprints in one save. moves: [{"ref": "R1", "x_mm": 10, "y_mm": 5, "rotation_deg": 90?}, ...]"""
    b = load(board_path)
    out = []
    plan = [(movable(find_fp(b, m["ref"])), pt(m["x_mm"], m["y_mm"]),
             angle(m["rotation_deg"]) if m.get("rotation_deg") is not None else None) for m in moves]
    for fp, p, rot in plan:  # everything checked before anything moves
        fp.SetPosition(p)
        if rot is not None:
            fp.SetOrientationDegrees(rot)
        out.append(fp_info(fp))
    save(b, board_path)
    return out


@mcp.tool()
def rotate_footprint(board_path: str, ref: str, degrees: float, absolute: bool = False) -> dict:
    """Rotate a footprint by degrees (counter-clockwise), or set rotation when absolute=True."""
    b = load(board_path)
    fp = movable(find_fp(b, ref))
    d = angle(degrees, "degrees")
    fp.SetOrientationDegrees(d if absolute else angle(fp.GetOrientationDegrees() + d))
    save(b, board_path)
    return fp_info(fp)


@mcp.tool()
def set_footprint_side(board_path: str, ref: str, side: str) -> dict:
    """Put a footprint on the 'top' or 'bottom' side of the board."""
    if side not in ("top", "bottom"):
        raise ValueError("side must be 'top' or 'bottom'")
    b = load(board_path)
    fp = find_fp(b, ref)
    if (side == "bottom") != fp.IsFlipped():
        flip(fp)
    save(b, board_path)
    return fp_info(fp)


@mcp.tool()
def set_footprint_locked(board_path: str, ref: str, locked: bool) -> dict:
    """Lock or unlock a footprint's position."""
    b = load(board_path)
    fp = find_fp(b, ref)
    fp.SetLocked(locked)
    save(b, board_path)
    return fp_info(fp)


@mcp.tool()
def set_footprint_value(board_path: str, ref: str, value: str | None = None, new_ref: str | None = None) -> dict:
    """Change a footprint's value and/or reference designator."""
    b = load(board_path)
    fp = find_fp(b, ref)
    if value is not None:
        fp.SetValue(value)
    if new_ref is not None:
        new_ref = str(new_ref).strip()
        if not new_ref:
            raise ValueError("new_ref must not be empty")
        if new_ref != ref and any(f.GetReference() == new_ref for f in b.GetFootprints()):
            raise ValueError(f"Reference {new_ref} already used")
        fp.SetReference(new_ref)
    save(b, board_path)
    return fp_info(fp)


@mcp.tool()
def place_footprint(board_path: str, footprint: str, ref: str, value: str,
                    x_mm: float, y_mm: float, rotation_deg: float = 0, side: str = "top") -> dict:
    """Add a footprint, e.g. footprint='Resistor_SMD:R_0805_2012Metric' (see search_footprints)."""
    if side not in ("top", "bottom"):
        raise ValueError(f"side must be 'top' or 'bottom', got {side!r}")
    rot, where = angle(rotation_deg), pt(x_mm, y_mm)
    b = load(board_path)
    if any(f.GetReference() == ref for f in b.GetFootprints()):
        raise ValueError(f"Reference {ref} already used")
    fp = load_footprint(footprint, Path(board_path).parent)
    fp.SetReference(ref)
    fp.SetValue(value)
    b.Add(fp)
    fp.SetPosition(where)
    fp.SetOrientationDegrees(rot)
    if side == "bottom":
        flip(fp)
    save(b, board_path)
    return fp_info(fp)


@mcp.tool()
def delete_footprint(board_path: str, ref: str) -> str:
    """Remove a footprint from the board."""
    b = load(board_path)
    b.Delete(find_fp(b, ref))
    save(b, board_path)
    return f"Deleted {ref}"


@mcp.tool()
def arrange_grid(board_path: str, refs: list[str], origin_x_mm: float, origin_y_mm: float,
                 pitch_x_mm: float, pitch_y_mm: float, columns: int) -> list[dict]:
    """Lay out the given footprints in a grid, row by row, starting at the origin."""
    b = load(board_path)
    if int(columns) < 1:
        raise ValueError("columns must be at least 1")
    out = []
    plan = [(movable(find_fp(b, ref)), pt(origin_x_mm + (i % columns) * pitch_x_mm,
                                          origin_y_mm + (i // columns) * pitch_y_mm)) for i, ref in enumerate(refs)]
    for fp, p in plan:
        fp.SetPosition(p)
        out.append(fp_info(fp))
    save(b, board_path)
    return out


@mcp.tool()
def align_footprints(board_path: str, refs: list[str], axis: str, to: str = "first") -> list[dict]:
    """Align footprints on one axis. axis='x' lines them up vertically (same X), 'y' horizontally (same Y).
    to: 'first' (match refs[0]), 'min', 'max', 'center', or a number in mm."""
    if axis not in ("x", "y"):
        raise ValueError("axis must be 'x' or 'y'")
    b = load(board_path)
    fps = [movable(find_fp(b, r)) for r in refs]
    coord = lambda f: f.GetPosition().x if axis == "x" else f.GetPosition().y
    vals = [coord(f) for f in fps]
    target = {"first": vals[0], "min": min(vals), "max": max(vals),
              "center": (min(vals) + max(vals)) // 2}.get(to)
    if target is None:
        target = iu(float(to))
    for f in fps:
        p = f.GetPosition()
        f.SetPosition(pcbnew.VECTOR2I(target, p.y) if axis == "x" else pcbnew.VECTOR2I(p.x, target))
    save(b, board_path)
    return [fp_info(f) for f in fps]


@mcp.tool()
def distribute_footprints(board_path: str, refs: list[str], axis: str,
                          start_mm: float | None = None, end_mm: float | None = None) -> list[dict]:
    """Space footprints evenly along axis 'x' or 'y' between start_mm and end_mm
    (default: their current extremes), in the order given."""
    b = load(board_path)
    fps = [movable(find_fp(b, r)) for r in refs]
    if len(fps) < 2:
        raise ValueError("Need at least two footprints")
    get = lambda f: mm(f.GetPosition().x if axis == "x" else f.GetPosition().y)
    s = start_mm if start_mm is not None else min(map(get, fps))
    e = end_mm if end_mm is not None else max(map(get, fps))
    step = (e - s) / (len(fps) - 1)
    for i, f in enumerate(fps):
        p = f.GetPosition()
        v = iu(s + i * step)
        f.SetPosition(pcbnew.VECTOR2I(v, p.y) if axis == "x" else pcbnew.VECTOR2I(p.x, v))
    save(b, board_path)
    return [fp_info(f) for f in fps]


@mcp.tool()
def set_board_outline(board_path: str, x_mm: float, y_mm: float, width_mm: float, height_mm: float,
                      corner_radius_mm: float = 0, replace_existing: bool = True) -> dict:
    """Draw a rectangular board outline on Edge.Cuts (optionally with rounded corners)."""
    b = load(board_path)
    draw_outline(b, x_mm, y_mm, width_mm, height_mm, corner_radius_mm, replace_existing)
    save(b, board_path)
    return {"x_mm": x_mm, "y_mm": y_mm, "width_mm": width_mm, "height_mm": height_mm,
            "corner_radius_mm": corner_radius_mm}


def draw_outline(b, x_mm, y_mm, width_mm, height_mm, corner_radius_mm=0.0, replace_existing=True):
    """The outline drawing of set_board_outline, on a loaded board (nothing saved)."""
    if replace_existing:
        for d in list(b.GetDrawings()):
            if d.GetLayer() == pcbnew.Edge_Cuts:
                b.Delete(d)
    w = iu(0.1)

    def add(shape):
        shape.SetLayer(pcbnew.Edge_Cuts)
        shape.SetWidth(w)
        b.Add(shape)

    r = corner_radius_mm
    if r <= 0:
        s = pcbnew.PCB_SHAPE(b)
        s.SetShape(pcbnew.SHAPE_T_RECT)
        s.SetStart(pt(x_mm, y_mm))
        s.SetEnd(pt(x_mm + width_mm, y_mm + height_mm))
        add(s)
    else:
        x0, y0, x1, y1 = x_mm, y_mm, x_mm + width_mm, y_mm + height_mm
        for a, c in [((x0 + r, y0), (x1 - r, y0)), ((x1, y0 + r), (x1, y1 - r)),
                     ((x1 - r, y1), (x0 + r, y1)), ((x0, y1 - r), (x0, y0 + r))]:
            s = pcbnew.PCB_SHAPE(b)
            s.SetShape(pcbnew.SHAPE_T_SEGMENT)
            s.SetStart(pt(*a))
            s.SetEnd(pt(*c))
            add(s)
        # arcs: center, start point, swept 90 deg (KiCad arcs sweep clockwise on screen with +angle)
        for cx, cy, sx, sy in [(x0 + r, y0 + r, x0, y0 + r), (x1 - r, y0 + r, x1 - r, y0),
                               (x1 - r, y1 - r, x1, y1 - r), (x0 + r, y1 - r, x0 + r, y1)]:
            s = pcbnew.PCB_SHAPE(b)
            s.SetShape(pcbnew.SHAPE_T_ARC)
            s.SetCenter(pt(cx, cy))
            s.SetStart(pt(sx, sy))
            s.SetArcAngleAndEnd(pcbnew.EDA_ANGLE(90, pcbnew.DEGREES_T), True)
            add(s)


@mcp.tool()
def add_text(board_path: str, text: str, x_mm: float, y_mm: float, layer: str = "F.SilkS",
             size_mm: float = 1.0, rotation_deg: float = 0) -> str:
    """Add free text to the board (silkscreen by default)."""
    b = load(board_path)
    t = pcbnew.PCB_TEXT(b)
    t.SetText(text)
    t.SetPosition(pt(x_mm, y_mm))
    t.SetLayer(layer_id(b, layer))
    t.SetTextSize(pcbnew.VECTOR2I(iu(size_mm), iu(size_mm)))
    t.SetTextThickness(iu(size_mm * 0.15))
    t.SetTextAngleDegrees(rotation_deg)
    if layer.startswith("B."):
        t.SetMirrored(True)
    b.Add(t)
    save(b, board_path)
    return f"Added text {text!r} on {layer}"


@mcp.tool()
def add_mounting_holes(board_path: str, positions_mm: list[list[float]],
                       footprint: str = "MountingHole:MountingHole_3.2mm_M3",
                       keepout_mm: float | None = None) -> list[dict]:
    """Place mounting holes at each [x, y]. References are H1, H2, ... (continuing existing numbering); they are
    board-only parts (no schematic symbol, so the schematic parity check does not list them).
    keepout_mm: radius of a keep-out round each hole on every copper layer (no tracks, vias or pour), the
    room a screw head or standoff needs: about 3.5 for M3, 2.5 for M2. It keeps pour out too, so leave it off for
    a plated hole meant to join a ground pour. None: the footprint's own clearance only."""
    if keepout_mm is not None and (isinstance(keepout_mm, bool) or not isinstance(keepout_mm, (int, float))
                                   or not 0 < keepout_mm <= 20):
        raise ValueError("keepout_mm must be a radius in mm, above 0 and at most 20")
    b = load(board_path)
    used = {f.GetReference() for f in b.GetFootprints()}
    n, out = 1, []
    for x, y in positions_mm:
        while f"H{n}" in used:
            n += 1
        fp = load_footprint(footprint, Path(board_path).parent)
        fp.SetReference(f"H{n}")
        fp.SetValue(footprint.split(":")[1])
        fp.Reference().SetVisible(False)  # holes sit near edges; a visible ref gets clipped
        fp.SetBoardOnly(True)             # not a schematic part: no "extra footprint" in the parity check
        b.Add(fp)
        fp.SetPosition(pt(x, y))
        used.add(f"H{n}")
        h = fp_info(fp)
        if keepout_mm:
            ring = [[round(x + keepout_mm * math.cos(a * math.pi / 12), 4),
                     round(y + keepout_mm * math.sin(a * math.pi / 12), 4)] for a in range(24)]
            keepout_zone(b, ring, ["*.Cu"], name=f"{h['ref']} keep-out")
            h["keepout_mm"] = keepout_mm
        out.append(h)
    save(b, board_path)                   # holes and keep-outs in one write
    return out


@mcp.tool()
def search_footprints(query: str, library: str | None = None, limit: int = 50) -> list[str]:
    """Search KiCad's footprint libraries by name (case-insensitive; all words must match).
    Returns 'Library:Footprint' strings usable with place_footprint."""
    words = query.lower().split()
    from ..sch.schematic import _rank, installed_libs
    libs = [resolve_fp_lib(library)] if library else installed_libs(FOOTPRINT_DIR, "*.pretty", "footprint")
    hits = []
    for lib in libs:
        for f in lib.glob("*.kicad_mod"):
            name = f"{lib.stem}:{f.stem}".lower()
            if all(w in name for w in words):
                hits.append(f"{lib.stem}:{f.stem}")
    if not hits and words:
        near = near_footprints(query.split(":", 1)[-1], library)
        raise ValueError(f"no footprint matches {query!r}"
                         + (f"; nearest names: {', '.join(near)}" if near else
                            "; try fewer words, or make one with create_footprint"))
    return first(sorted(hits, key=lambda h: _rank(h, words)), limit)


def near_footprints(name: str, library: str | None = None, limit: int = 4) -> list[str]:
    """'Lib:Name' of the installed footprints whose names are most like name, those in library first."""
    from ..sch.schematic import installed_libs, near_names
    by_name = {}
    for lib in installed_libs(FOOTPRINT_DIR, "*.pretty", "footprint"):
        for f in lib.glob("*.kicad_mod"):
            by_name.setdefault(f.stem, []).append(f"{lib.stem}:{f.stem}")
    near = [i for n in near_names(name, by_name, 4 * limit) for i in by_name[n]]
    return sorted(near, key=lambda i: not i.startswith(f"{library}:"))[:limit]


@mcp.tool()
def list_footprint_libraries() -> list[str]:
    """List the installed footprint library nicknames."""
    from ..sch.schematic import installed_libs
    return [p.stem for p in installed_libs(FOOTPRINT_DIR, "*.pretty", "footprint")]
