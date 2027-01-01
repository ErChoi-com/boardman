"""Panelization and copper thieving, written for this server with pcbnew alone (KiKit is not used).

panelize builds a new board from rows x cols copies of a source board: every footprint, track, via,
zone and drawing is duplicated (Duplicate + Add, the source is never modified) with an offset, and
each copy's nets are renamed Board_<n>-<net> so DRC sees the copies as separate circuits. The panel
outline is computed, not copied: the union (SHAPE_POLY_SET booleans) of every copy's board outline,
the rails and the tabs, so it is always one closed outline. Tabs are broken by mouse bites (rows of
NPTH holes on the board edge) or, for rectangular boards butted together, by V-score lines drawn on
a user layer. Rails can carry three fiducials and four NPTH tooling holes. Panel-only parts have
references starting with PNL_ and are excluded from BOM and position files.

add_copper_thieving balances copper on outer layers: dots (filled copper circles, no net) or a
hatched no-net zone, only where the board is empty, kept clearance_mm from other copper, holes and
keep-outs and edge_clearance_mm from the board edge. It replaces its own earlier result, so running
it twice is running it once.
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

import pcbnew

from ..kicad.files import save_board, write_bytes, write_text
from ..app import check_not_open, forget, iu, layer_id, load, mcp, mm, read_board, save

MAXERR = pcbnew.FromMM(0.005)
PANEL_PREFIX = "PNL_"
THIEF = "THIEVING"


# ----------------------------------------------------------------------------- small helpers
def _num(v, what, lo, hi, lo_incl=True):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ValueError(f"{what} must be a number, got {v!r}")
    v = float(v)
    if not math.isfinite(v) or not (lo <= v if lo_incl else lo < v) or v > hi:
        raise ValueError(f"{what} must be {'>=' if lo_incl else '>'} {lo:g} and <= {hi:g}, got {v!r}")
    return v


def _int(v, what, lo, hi):
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise ValueError(f"{what} must be a whole number from {lo} to {hi}, got {v!r}")
    return v


def _dup(item):
    """A copy of a board item (new UUID), as its own type. Signatures differ between item types."""
    try:
        d = item.Duplicate(False)
    except TypeError:
        d = item.Duplicate()
    return d.Cast() if hasattr(d, "Cast") else d


def _rect(x0, y0, x1, y1) -> "pcbnew.SHAPE_POLY_SET":
    ps = pcbnew.SHAPE_POLY_SET()
    ps.NewOutline()
    for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)):
        ps.Append(int(x), int(y))
    return ps


def _outline(board) -> "pcbnew.SHAPE_POLY_SET":
    ps = pcbnew.SHAPE_POLY_SET()
    if not board.GetBoardPolygonOutlines(ps, False) or ps.OutlineCount() == 0:
        raise ValueError("The board outline (Edge.Cuts) is missing or not closed; fix it before panelizing")
    return ps


def _npth_fp(board, ref: str, positions, drill: int, value: str):
    """One board-only footprint holding NPTH holes at absolute positions (IU)."""
    fp = pcbnew.FOOTPRINT(board)
    fp.SetReference(ref)
    fp.SetValue(value)
    fp.Reference().SetVisible(False)
    fp.Value().SetVisible(False)
    fp.SetAttributes(pcbnew.FP_BOARD_ONLY | pcbnew.FP_EXCLUDE_FROM_BOM | pcbnew.FP_EXCLUDE_FROM_POS_FILES)
    cx = sum(p[0] for p in positions) // len(positions)
    cy = sum(p[1] for p in positions) // len(positions)
    fp.SetPosition(pcbnew.VECTOR2I(int(cx), int(cy)))
    board.Add(fp)
    for x, y in positions:
        pad = pcbnew.PAD(fp)
        pad.SetAttribute(pcbnew.PAD_ATTRIB_NPTH)
        pad.SetShape(pcbnew.PAD_SHAPE_CIRCLE)
        pad.SetSize(pcbnew.VECTOR2I(drill, drill))
        pad.SetDrillSize(pcbnew.VECTOR2I(drill, drill))
        ls = pcbnew.LSET()
        for lid in (pcbnew.F_Mask, pcbnew.B_Mask):
            ls.AddLayer(lid)
        pad.SetLayerSet(ls)
        pad.SetNumber("")
        fp.Add(pad)
        pad.SetPosition(pcbnew.VECTOR2I(int(x), int(y)))
    return fp


def _fiducial(board, ref: str, x: int, y: int):
    from ..app import load_footprint
    fp = load_footprint("Fiducial:Fiducial_1mm_Mask2mm")
    fp.SetReference(ref)
    fp.SetAttributes(fp.GetAttributes() | pcbnew.FP_BOARD_ONLY | pcbnew.FP_EXCLUDE_FROM_BOM)
    fp.Reference().SetVisible(False)
    board.Add(fp)
    fp.SetPosition(pcbnew.VECTOR2I(int(x), int(y)))
    return fp


def _draw_outline(board, poly):
    """Every outline and hole of poly as Edge.Cuts polygons."""
    n = 0
    w = iu(0.1)
    for i in range(poly.OutlineCount()):
        chains = [poly.Outline(i)] + [poly.Hole(i, h) for h in range(poly.HoleCount(i))]
        for ch in chains:
            s = pcbnew.PCB_SHAPE(board)
            s.SetShape(pcbnew.SHAPE_T_POLY)
            s.SetFilled(False)
            s.SetLayer(pcbnew.Edge_Cuts)
            s.SetWidth(w)
            sp = pcbnew.SHAPE_POLY_SET()
            sp.NewOutline()
            for k in range(ch.PointCount()):
                p = ch.CPoint(k)
                sp.Append(p.x, p.y)
            s.SetPolyShape(sp)
            board.Add(s)
            n += 1
    return n


def _keep_in(zone, cell) -> None:
    """Cut a copied area's outline down to its own copy's part of the panel. Many boards have their pours drawn larger than the board: on a panel
    one copy's ground lay over the next, and took it from that one's pads."""
    o, c = zone.Outline().BBox(), cell.BBox()
    if o.GetLeft() < c.GetLeft() or o.GetRight() > c.GetRight() or o.GetTop() < c.GetTop() or o.GetBottom() > c.GetBottom():
        cut = pcbnew.SHAPE_POLY_SET(zone.Outline())
        cut.BooleanIntersection(cell)
        if cut.OutlineCount():          # in place: an outline made here and handed over is gone with the variable
            zone.Outline().BooleanIntersection(cell)


_NET_IN_RULE = re.compile(r"""((?:NetName\s*[=!]=\s*|inDiffPair\s*\(\s*)')([^']*)'""")


def _rules_copy(src: Path, out: Path) -> None:
    """The source's own rules (.kicad_dru), with the nets that they name as they are called on the panel."""
    dru = src.with_suffix(".kicad_dru")
    if dru.is_file():
        write_text(out.with_suffix(".kicad_dru"), _NET_IN_RULE.sub(lambda m: f"{m[1]}Board_*-{m[2]}'" if m[2] else m[0], dru.read_text(encoding="utf-8")))


def _project_copy(src: Path, out: Path, copies: int):
    """Copy the source .kicad_pro (rules, net classes) and extend each net-class pattern to the
    renamed copies (Board_*-<pattern>)."""
    pro = src.with_suffix(".kicad_pro")
    dst = out.with_suffix(".kicad_pro")
    if not pro.exists():
        return
    try:
        data = json.loads(pro.read_text(encoding="utf-8"))
        ns = data.get("net_settings", {})
        pats = ns.get("netclass_patterns") or []
        ns["netclass_patterns"] = pats + [{**p, "pattern": f"Board_*-{p.get('pattern', '')}"} for p in pats]
        assign = ns.get("netclass_assignments")
        if isinstance(assign, dict):
            ns["netclass_assignments"] = {f"Board_{k + 1}-{n}": c for k in range(copies) for n, c in assign.items()}
        if "meta" in data and isinstance(data["meta"], dict):
            data["meta"]["filename"] = dst.name
        write_text(dst, json.dumps(data, indent=2))
    except (ValueError, OSError):
        write_bytes(dst, pro.read_bytes())


# ----------------------------------------------------------------------------- panelize
def _yards(b) -> list[tuple]:
    """(reference, side, courtyard) of each part of a board that has one."""
    out = []
    for fp in b.GetFootprints():
        for side in (pcbnew.F_CrtYd, pcbnew.B_CrtYd):
            if (yard := fp.GetCourtyard(side)).OutlineCount():
                out.append((fp.GetReference(), side, yard))
    return out


def _in_the_way(yards: list, bw: int, bh: int, gap: float, rows: int, cols: int, bites: list) -> list[str]:
    """Parts that reach past their board's edge onto a part of the next copy, with the spacing that clears them, and parts that stand over the
    mouse bites: both get past everything that is checked on the one board. gap and the spacing in mm, bites in the first copy's place."""
    def meet(step_x, step_y):
        by = pcbnew.VECTOR2I(int(step_x), int(step_y))
        for ref, side, yard in yards:
            box = yard.BBox()
            for other, side2, yard2 in yards:
                if side != side2:
                    continue
                there = pcbnew.SHAPE_POLY_SET(yard2)
                there.Move(by)
                if box.Intersects(there.BBox()):
                    there.BooleanIntersection(yard)
                    if there.Area() > 0:
                        yield ref, other
    notes = []
    for way, across, n in (("beside", 1, cols), ("below", 0, rows)):
        step = lambda g: (bw + iu(g), 0) if across else (0, bh + iu(g))  # noqa: E731, B023
        if n < 2 or not (pairs := sorted(set(meet(*step(gap))))):
            continue
        free = next((g for g in (gap + i / 2 for i in range(1, 121)) if not any(meet(*step(g)))), None)
        notes.append(f"{', '.join(f'{a} over {b}' for a, b in pairs[:4])}{' and more' if len(pairs) > 4 else ''}: parts reach past the edge onto the copy {way} it"
                     + (f"; spacing_mm {math.ceil(free * 2) / 2:g} clears them that way" if free else ""))
    under = sorted({ref for ref, _, yard in yards if any(yard.Contains(pcbnew.VECTOR2I(int(x), int(y))) for x, y in bites)})
    if under:
        notes.append(f"{', '.join(under)} over the mouse bites: they can't be broken cleanly there; move the tabs (tabs_per_edge) or the part")
    return notes


@mcp.tool()
def panelize(board_path: str, out_path: str, rows: int = 2, cols: int = 2, spacing_mm: float = 2.0,
             rails_mm: float = 5.0, rail_sides: str = "tb", tabs: str = "mousebites", tab_width_mm: float = 3.0,
             tabs_per_edge: int | None = None, mousebite_drill_mm: float = 0.5, mousebite_pitch_mm: float = 0.8,
             mousebite_offset_mm: float = 0.0, fiducials: bool = True, tooling_holes: bool = True,
             tooling_hole_mm: float = 2.0, vscore_layer: str = "User.Comments", refill_zones: bool = True,
             overwrite: bool = False) -> dict:
    """Make a manufacturing panel: rows x cols copies of board_path written to out_path (a new
    .kicad_pcb; the source is not changed). spacing_mm is the milled gap between copies, rails_mm
    the width of the break-off rails (rail_sides 'tb' top+bottom, 'lr' or 'all'; 0 = none).
    tabs 'mousebites': tab_width_mm bridges across every gap (tabs_per_edge, default 1 per 40 mm
    of edge) with rows of NPTH holes (mousebite_drill_mm every mousebite_pitch_mm, centred
    mousebite_offset_mm inside the board edge). tabs 'vscore': copies butt together (spacing 0) and
    V-score lines go on vscore_layer; only for rectangular boards. fiducials puts 3 fiducials and
    tooling_holes 4 NPTH holes on the rails. Each copy's nets become Board_<n>-<net>; references
    are kept. Zones are refilled. Returns counts, and in notes parts that reach onto the next copy or stand over
    the mouse bites; check with run_drc(out_path)."""
    src = Path(board_path)
    out = Path(out_path)
    if not src.exists():
        raise FileNotFoundError(f"No board at {src}")
    if out.suffix != ".kicad_pcb":
        raise ValueError("out_path must end in .kicad_pcb")
    if out.resolve() == src.resolve():
        raise ValueError("out_path must differ from board_path: the panel is a new board")
    if out.exists() and not overwrite:
        raise FileExistsError(f"{out} exists; pass overwrite=True to replace it")
    rows, cols = _int(rows, "rows", 1, 30), _int(cols, "cols", 1, 30)
    if rows * cols > 200:
        raise ValueError("at most 200 copies per panel")
    if tabs not in ("mousebites", "vscore"):
        raise ValueError("tabs must be 'mousebites' or 'vscore'")
    if rail_sides not in ("tb", "lr", "all"):
        raise ValueError("rail_sides must be 'tb', 'lr' or 'all'")
    rails = _num(rails_mm, "rails_mm", 0, 100)
    if 0 < rails < 3:
        raise ValueError("rails_mm must be 0 (no rails) or at least 3")
    tw = _num(tab_width_mm, "tab_width_mm", 0.5, 50)
    drill = _num(mousebite_drill_mm, "mousebite_drill_mm", 0.2, 2.0)
    pitch = _num(mousebite_pitch_mm, "mousebite_pitch_mm", drill + 0.25, 10)
    off = _num(mousebite_offset_mm, "mousebite_offset_mm", -2, 2)
    th = _num(tooling_hole_mm, "tooling_hole_mm", 0.5, 6)
    if tabs_per_edge is not None:
        tabs_per_edge = _int(tabs_per_edge, "tabs_per_edge", 1, 20)
    if tabs == "vscore":
        gap = 0.0
    else:
        gap = _num(spacing_mm, "spacing_mm", 0.5, 100)
        if gap < drill:
            raise ValueError("spacing_mm must be at least the mouse-bite drill")
    for v, n in ((fiducials, "fiducials"), (tooling_holes, "tooling_holes"), (refill_zones, "refill_zones"),
                 (overwrite, "overwrite")):
        if not isinstance(v, bool):
            raise ValueError(f"{n} must be true or false")
    check_not_open(out)

    sb = read_board(str(src))  # private copies: the cached source board is never touched
    pb = read_board(str(src))
    so = _outline(sb)
    bb = so.BBox()
    bx0, by0, bw, bh = bb.GetLeft(), bb.GetTop(), bb.GetWidth(), bb.GetHeight()
    if tabs == "vscore" and abs(so.Area() - bw * bh) > 0.005 * bw * bh:
        raise ValueError("V-score needs a rectangular board; use tabs='mousebites'")
    if tw >= min(bw, bh) / 1e6:
        raise ValueError("tab_width_mm must be smaller than the board")
    vs_layer = layer_id(pb, vscore_layer) if tabs == "vscore" else None
    G = iu(gap)
    dx, dy = bw + G, bh + G
    if (cols * dx) / 1e6 > 1500 or (rows * dy) / 1e6 > 1500:
        raise ValueError("panel would be over 1.5 m; KiCad cannot hold it")

    # empty the panel board (it keeps the source's settings, stackup and layers)
    for fp in list(pb.GetFootprints()):
        pb.Delete(fp)
    for t in list(pb.GetTracks()):
        pb.Delete(t)
    for z in list(pb.Zones()):
        pb.Delete(z)
    for d in list(pb.GetDrawings()):
        pb.Delete(d)
    for g in list(pb.Groups()):
        pb.Delete(g)

    nets: dict[tuple[int, str], object] = {}

    def net_for(k, item):
        name = item.GetNetname()
        if not name:
            return None
        key = (k, name)
        if key not in nets:
            n = pcbnew.NETINFO_ITEM(pb, f"Board_{k + 1}-{name}")
            pb.Add(n)
            nets[key] = n
        return nets[key]

    copies = []
    substrate = pcbnew.SHAPE_POLY_SET()
    for r in range(rows):
        for c in range(cols):
            k = r * cols + c
            mv = pcbnew.VECTOR2I(int(c * dx), int(r * dy))
            for fp in sb.GetFootprints():
                n = _dup(fp)
                pb.Add(n)
                n.Move(mv)
                for pad in n.Pads():
                    ni = net_for(k, pad)
                    if ni is not None:
                        pad.SetNet(ni)
                    else:
                        pad.SetNetCode(0)
            for t in sb.GetTracks():
                n = _dup(t)
                pb.Add(n)
                n.Move(mv)
                ni = net_for(k, t)
                n.SetNet(ni) if ni is not None else n.SetNetCode(0)
            for z in sb.Zones():
                n = _dup(z)
                pb.Add(n)
                n.Move(mv)
                _keep_in(n, _rect(bx0 + c * dx - G // 2, by0 + r * dy - G // 2, bx0 + c * dx + bw + G // 2, by0 + r * dy + bh + G // 2))
                if not z.GetIsRuleArea():
                    ni = net_for(k, z)
                    n.SetNet(ni) if ni is not None else n.SetNetCode(0)
            for d in sb.GetDrawings():
                if d.GetLayer() == pcbnew.Edge_Cuts:
                    continue
                n = _dup(d)
                pb.Add(n)
                n.Move(mv)
            o = pcbnew.SHAPE_POLY_SET(so)
            o.Move(mv)
            substrate.BooleanAdd(o)
            copies.append((r, c, bx0 + c * dx, by0 + r * dy))

    X0, Y0 = bx0, by0
    X1, Y1 = bx0 + cols * dx - G, by0 + rows * dy - G
    R = iu(rails)
    rail_rects = []
    if R:
        top = "tb" in rail_sides or rail_sides == "all"
        left = rail_sides in ("lr", "all")
        ox0, ox1 = (X0 - G - R, X1 + G + R) if left else (X0, X1)
        oy0, oy1 = (Y0 - G - R, Y1 + G + R) if top else (Y0, Y1)
        if top:
            rail_rects += [("top", (ox0, oy0, ox1, Y0 - G)), ("bottom", (ox0, Y1 + G, ox1, oy1))]
        if left:
            rail_rects += [("left", (ox0, oy0, X0 - G, oy1)), ("right", (X1 + G, oy0, ox1, oy1))]
        for _, rc in rail_rects:
            substrate.BooleanAdd(_rect(*rc))

    # tabs across every gap: between neighbours, and between edge copies and rails
    holes_rows = []  # (positions)
    TW = iu(tw)
    tab_count = 0

    def spots(length):
        n = tabs_per_edge or max(1, int(length / 1e6 // 40) + (1 if length / 1e6 % 40 > 20 else 0))
        return [(i + 0.5) / n for i in range(n)]

    def inside(x, y):
        return so.Contains(pcbnew.VECTOR2I(int(x), int(y)))

    def reach(x, y, ux, uy, k_from):
        """Distance from the bbox edge point (x, y), in source-board coordinates, inward (ux, uy)
        until the board outline is reached (for shapes that do not fill their bounding box)."""
        step = iu(0.05)
        for i in range(0, 400):
            if inside(x + ux * i * step, y + uy * i * step):
                return i * step
        return 0

    def add_tab(x0, y0, x1, y1):
        substrate.BooleanAdd(_rect(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)))

    def bites(xs, ys, horizontal_line):
        """A row of holes along a line: horizontal_line means the edge runs along x."""
        n = int(tw // pitch) + 1
        span = (n - 1) * pitch
        pts = []
        for i in range(n):
            o = iu(-span / 2 + i * pitch)
            pts.append((xs + o, ys) if horizontal_line else (xs, ys + o))
        holes_rows.append(pts)

    if tabs == "mousebites":
        O = iu(off)
        for (r, c, cx0, cy0) in copies:
            # right neighbour or right rail; bottom neighbour or bottom rail; plus first row/col rails
            jobs = []
            if c < cols - 1 or any(n == "right" for n, _ in rail_rects):
                jobs.append(("x", +1, c < cols - 1))
            if c == 0 and any(n == "left" for n, _ in rail_rects):
                jobs.append(("x", -1, False))
            if r < rows - 1 or any(n == "bottom" for n, _ in rail_rects):
                jobs.append(("y", +1, r < rows - 1))
            if r == 0 and any(n == "top" for n, _ in rail_rects):
                jobs.append(("y", -1, False))
            for axis, sgn, to_board in jobs:
                for f in spots(bh if axis == "x" else bw):
                    if axis == "x":
                        yy = by0 + f * bh  # source coords
                        ex = bx0 + bw if sgn > 0 else bx0
                        d0 = reach(ex, yy, -sgn, 0, None)
                        y_abs = cy0 + (yy - by0)
                        edge_a = cx0 + (ex - bx0) - sgn * d0  # this board's edge
                        if to_board:
                            d1 = reach(bx0, yy, 1, 0, None)
                            edge_b = cx0 + dx + d1
                        else:
                            edge_b = edge_a + sgn * (G + d0 + iu(0.5))
                        a, b_ = edge_a - sgn * iu(0.3), edge_b + sgn * iu(0.3) if to_board else edge_b
                        add_tab(a, y_abs - TW // 2, b_, y_abs + TW // 2)
                        bites(edge_a - sgn * O, y_abs, False)
                        if to_board:
                            bites(edge_b + sgn * O, y_abs, False)
                    else:
                        xx = bx0 + f * bw
                        ey = by0 + bh if sgn > 0 else by0
                        d0 = reach(xx, ey, 0, -sgn, None)
                        x_abs = cx0 + (xx - bx0)
                        edge_a = cy0 + (ey - by0) - sgn * d0
                        if to_board:
                            d1 = reach(xx, by0, 0, 1, None)
                            edge_b = cy0 + dy + d1
                        else:
                            edge_b = edge_a + sgn * (G + d0 + iu(0.5))
                        a, b_ = edge_a - sgn * iu(0.3), edge_b + sgn * iu(0.3) if to_board else edge_b
                        add_tab(x_abs - TW // 2, a, x_abs + TW // 2, b_)
                        bites(x_abs, edge_a - sgn * O, True)
                        if to_board:
                            bites(x_abs, edge_b + sgn * O, True)
                    tab_count += 1

    substrate.Simplify()
    if substrate.OutlineCount() != 1:
        raise ValueError(f"The panel falls apart into {substrate.OutlineCount()} pieces; use wider tabs or "
                         "more tabs_per_edge for this board shape")
    edges = _draw_outline(pb, substrate)

    D = iu(drill)
    nb = 0
    for i, pts in enumerate(holes_rows):
        _npth_fp(pb, f"{PANEL_PREFIX}MB{i + 1}", pts, D, "mousebites")
        nb += len(pts)

    vlines = 0
    if tabs == "vscore":
        allx0 = min([X0] + [rc[0] for _, rc in rail_rects])
        allx1 = max([X1] + [rc[2] for _, rc in rail_rects])
        ally0 = min([Y0] + [rc[1] for _, rc in rail_rects])
        ally1 = max([Y1] + [rc[3] for _, rc in rail_rects])
        ys = [Y0 + r * dy for r in range(1, rows)] + ([Y0, Y1] if any(n in ("top",) for n, _ in rail_rects) else [])
        xs = [X0 + c * dx for c in range(1, cols)] + ([X0, X1] if any(n == "left" for n, _ in rail_rects) else [])
        ext = iu(2)
        for y in ys:
            _line(pb, vs_layer, allx0 - ext, y, allx1 + ext, y)
            vlines += 1
        for x in xs:
            _line(pb, vs_layer, x, ally0 - ext, x, ally1 + ext)
            vlines += 1
        if vlines:
            t = pcbnew.PCB_TEXT(pb)
            t.SetText("V-SCORE lines on this layer")
            t.SetLayer(vs_layer)
            t.SetPosition(pcbnew.VECTOR2I(int(allx0), int(ally0 - iu(4))))
            pb.Add(t)

    fids = tools = 0
    notes = []
    if R and (fiducials or tooling_holes):
        long_rails = [rc for n, rc in rail_rects if n in ("top", "bottom")] or [rc for _, rc in rail_rects]
        horiz = any(n in ("top", "bottom") for n, _ in rail_rects)
        a, b2 = long_rails[0], long_rails[1]

        def along(rc, t_mm, from_start=True):
            x0, y0, x1, y1 = rc
            if horiz:
                return ((x0 + iu(t_mm)) if from_start else (x1 - iu(t_mm)), (y0 + y1) // 2)
            return ((x0 + x1) // 2, (y0 + iu(t_mm)) if from_start else (y1 - iu(t_mm)))

        length = (a[2] - a[0]) if horiz else (a[3] - a[1])
        if tooling_holes:
            if rails < th + 1.0 or length / 1e6 < 4 * (th + 2):
                notes.append("rails too small for tooling holes")
            else:
                t = th / 2 + 1.5
                pts = [along(a, t), along(a, t, False), along(b2, t), along(b2, t, False)]
                for i, (x, y) in enumerate(pts):
                    _npth_fp(pb, f"{PANEL_PREFIX}TH{i + 1}", [(x, y)], iu(th), "tooling")
                tools = 4
        if fiducials:
            t = th + 4.5 if tooling_holes else 3.5
            if rails < 3 or length / 1e6 < 2 * t + 5:
                notes.append("rails too small for fiducials")
            else:
                for i, (x, y) in enumerate([along(a, t), along(a, t, False), along(b2, t)]):
                    _fiducial(pb, f"{PANEL_PREFIX}FID{i + 1}", x, y)
                fids = 3
    elif not R and (fiducials or tooling_holes):
        notes.append("no rails (rails_mm=0): fiducials and tooling holes skipped")

    first = [(x, y) for pts in holes_rows for x, y in pts]      # of every copy, each brought back to the first one's place
    notes += _in_the_way(_yards(sb), bw, bh, gap, rows, cols, [(x - c * dx, y - r * dy) for x, y in first for r in range(rows) for c in range(cols)])
    out.parent.mkdir(parents=True, exist_ok=True)
    save_board(pb, out, skip_settings=True)  # skip settings: the source project must not be rewritten
    _project_copy(src, out, rows * cols)
    _rules_copy(src, out)
    forget(str(out))
    has_zones = any(not z.GetIsRuleArea() for z in pb.Zones())
    if refill_zones and has_zones:
        from .routing import _fill
        _fill(str(out))
        forget(str(out))
    pbb = substrate.BBox()
    return {"panel": str(out), "copies": rows * cols, "rows": rows, "cols": cols,
            "footprints": len(list(pb.GetFootprints())) - len(holes_rows) - tools - fids,
            "nets": len(nets), "size_mm": [mm(pbb.GetWidth()), mm(pbb.GetHeight())],
            "outline_segments": edges, "tabs": tab_count, "mousebite_holes": nb, "vscore_lines": vlines,
            "fiducials": fids, "tooling_holes": tools, "notes": notes}


def _line(board, layer, x0, y0, x1, y1):
    s = pcbnew.PCB_SHAPE(board)
    s.SetShape(pcbnew.SHAPE_T_SEGMENT)
    s.SetLayer(layer)
    s.SetWidth(iu(0.15))
    s.SetStart(pcbnew.VECTOR2I(int(x0), int(y0)))
    s.SetEnd(pcbnew.VECTOR2I(int(x1), int(y1)))
    board.Add(s)


# ----------------------------------------------------------------------------- copper thieving
def _blocked(b, lid: int, clearance: int) -> "pcbnew.SHAPE_POLY_SET":
    """Everything on a copper layer (pads, tracks, vias, zones, copper drawings and text) plus every
    hole and copper-pour keep-out, grown by clearance."""
    ps = pcbnew.SHAPE_POLY_SET()
    for fp in b.GetFootprints():
        for pad in fp.Pads():
            if pad.IsOnLayer(lid):
                pad.TransformShapeToPolygon(ps, lid, clearance, MAXERR, pcbnew.ERROR_OUTSIDE)
            if pad.HasHole():
                pad.TransformHoleToPolygon(ps, clearance, MAXERR, pcbnew.ERROR_OUTSIDE)
        for it in fp.GraphicalItems():
            if it.IsOnLayer(lid):
                it.TransformShapeToPolygon(ps, lid, clearance, MAXERR, pcbnew.ERROR_OUTSIDE)
        for z in fp.Zones():
            if z.IsOnLayer(lid):
                o = pcbnew.SHAPE_POLY_SET(z.Outline())
                o.Inflate(clearance, pcbnew.CORNER_STRATEGY_ROUND_ALL_CORNERS, MAXERR)
                ps.BooleanAdd(o)
    for t in b.GetTracks():
        if t.IsOnLayer(lid):
            t.TransformShapeToPolygon(ps, lid, clearance, MAXERR, pcbnew.ERROR_OUTSIDE)
    for d in b.GetDrawings():  # earlier thieving is deleted before this runs
        if d.IsOnLayer(lid):
            d.TransformShapeToPolygon(ps, lid, clearance, MAXERR, pcbnew.ERROR_OUTSIDE)
    for z in b.Zones():
        if z.GetZoneName() == THIEF or not z.IsOnLayer(lid):
            continue
        if z.GetIsRuleArea() and not (z.GetDoNotAllowZoneFills() or z.GetDoNotAllowTracks()):
            continue
        o = pcbnew.SHAPE_POLY_SET(z.Outline())
        o.Inflate(clearance, pcbnew.CORNER_STRATEGY_ROUND_ALL_CORNERS, MAXERR)
        ps.BooleanAdd(o)
    ps.Simplify()
    return ps


def _remove_thieving(b) -> int:
    n = 0
    for z in list(b.Zones()):
        if z.GetZoneName() == THIEF:
            b.Delete(z)
            n += 1
    for g in list(b.Groups()):
        if g.GetName() == THIEF:
            for it in list(g.GetItems()):
                b.Delete(it)
                n += 1
            b.Delete(g)
    return n


@mcp.tool()
def add_copper_thieving(board_path: str, layers: list[str] | None = None, pattern: str = "dots",
                        clearance_mm: float = 1.0, edge_clearance_mm: float = 1.0, dot_mm: float = 1.0,
                        pitch_mm: float = 2.0) -> dict:
    """Copper thieving: fill empty areas of outer layers with unconnected copper so plating is even.
    pattern 'dots' places filled copper dots dot_mm wide every pitch_mm (staggered rows); 'hatch'
    adds no-net zones with a hatch of dot_mm lines and pitch_mm pitch, then fills zones. Copper keeps
    clearance_mm from all other copper, holes and keep-outs, and edge_clearance_mm from the board
    edge; existing pours count as occupied. Replaces earlier thieving (calling it twice = once).
    layers default to F.Cu and B.Cu."""
    if pattern not in ("dots", "hatch"):
        raise ValueError("pattern must be 'dots' or 'hatch'")
    cl = _num(clearance_mm, "clearance_mm", 0.1, 20)
    ecl = _num(edge_clearance_mm, "edge_clearance_mm", 0.1, 20)
    dot = _num(dot_mm, "dot_mm", 0.2, 10)
    pitch = _num(pitch_mm, "pitch_mm", dot + 0.2, 50)
    if layers is None:
        layers = ["F.Cu", "B.Cu"]
    if not isinstance(layers, list) or not layers or not all(isinstance(x, str) for x in layers):
        raise ValueError("layers must be a non-empty list like ['F.Cu', 'B.Cu']")
    b = load(board_path)
    lids = []
    for name in layers:
        lid = layer_id(b, name)
        if not pcbnew.IsCopperLayer(lid):
            raise ValueError(f"{name} is not a copper layer")
        lids.append(lid)
    ds = b.GetDesignSettings()
    clear = max(iu(cl), ds.m_MinClearance, ds.m_HoleClearance)
    eclear = max(iu(ecl), ds.m_CopperEdgeClearance)
    outline = _outline(b)
    removed = _remove_thieving(b)
    area = outline.Area()
    if area > 1e6 * 1e12:
        raise ValueError("board too large to thieve")

    usable = pcbnew.SHAPE_POLY_SET(outline)
    usable.Deflate(eclear, pcbnew.CORNER_STRATEGY_ROUND_ALL_CORNERS, MAXERR)
    per_layer = {}
    items = 0
    group = None
    D, P = iu(dot), iu(pitch)
    zones_added = []
    for lid in lids:
        free = pcbnew.SHAPE_POLY_SET(usable)
        free.BooleanSubtract(_blocked(b, lid, clear))
        free.Simplify()
        lname = b.GetLayerName(lid)
        if pattern == "dots":
            cand = pcbnew.SHAPE_POLY_SET(free)
            cand.Deflate(D // 2 + iu(0.01), pcbnew.CORNER_STRATEGY_ROUND_ALL_CORNERS, MAXERR)
            n = 0
            if cand.OutlineCount():
                bb = cand.BBox()
                y, row = bb.GetTop(), 0
                while y <= bb.GetBottom():
                    x = bb.GetLeft() + (P // 2 if row % 2 else 0)
                    while x <= bb.GetRight():
                        if cand.Contains(pcbnew.VECTOR2I(int(x), int(y))):
                            if group is None:
                                group = pcbnew.PCB_GROUP(b)
                                group.SetName(THIEF)
                                b.Add(group)
                            s = pcbnew.PCB_SHAPE(b)
                            s.SetShape(pcbnew.SHAPE_T_CIRCLE)
                            s.SetFilled(True)
                            s.SetLayer(lid)
                            s.SetWidth(0)
                            s.SetCenter(pcbnew.VECTOR2I(int(x), int(y)))
                            s.SetEnd(pcbnew.VECTOR2I(int(x + D // 2), int(y)))
                            b.Add(s)
                            group.AddItem(s)
                            n += 1
                            if items + n > 50000:
                                raise ValueError("over 50000 dots; use a larger pitch_mm")
                        x += P
                    y += int(P * math.sqrt(3) / 2)
                    row += 1
            items += n
            per_layer[lname] = {"dots": n, "copper_area_mm2": round(n * math.pi * (dot / 2) ** 2, 2)}
        else:
            nz = 0
            for i in range(free.OutlineCount()):
                piece = pcbnew.SHAPE_POLY_SET()
                piece.AddOutline(free.Outline(i))
                for h in range(free.HoleCount(i)):
                    piece.AddHole(free.Hole(i, h))
                if piece.Area() < (2 * P) ** 2:
                    continue
                z = pcbnew.ZONE(b)
                z.SetLayer(lid)
                z.SetZoneName(THIEF)
                z.SetNetCode(0)
                ol = z.Outline()  # fill the zone's own outline: SetOutline would take ownership
                ol.AddOutline(free.Outline(i))
                for h in range(free.HoleCount(i)):
                    ol.AddHole(free.Hole(i, h))
                z.SetFillMode(pcbnew.ZONE_FILL_MODE_HATCH_PATTERN)
                z.SetHatchThickness(D)
                z.SetHatchGap(P - D)
                z.SetHatchOrientation(pcbnew.EDA_ANGLE(45, pcbnew.DEGREES_T))
                z.SetLocalClearance(clear)
                z.SetMinThickness(min(D, iu(0.25)))
                z.SetIslandRemovalMode(pcbnew.ISLAND_REMOVAL_MODE_NEVER)
                z.SetAssignedPriority(0)
                b.Add(z)
                zones_added.append((lname, z))
                nz += 1
            items += nz
            per_layer[lname] = {"zones": nz}
    save(b, board_path)
    total = sum(v.get("copper_area_mm2", 0) for v in per_layer.values())
    if pattern == "hatch" and zones_added:
        from .routing import _fill
        _fill(board_path)
        forget(board_path)
        b2 = load(board_path)
        total = 0.0
        for lname in per_layer:
            a = sum(z.GetFilledArea() for z in b2.Zones() if z.GetZoneName() == THIEF
                    and b2.GetLayerName(z.GetLayer()) == lname) / 1e12
            per_layer[lname]["copper_area_mm2"] = round(a, 2)
            total += a
    return {"pattern": pattern, "layers": per_layer, "items": items, "replaced_items": removed,
            "copper_area_mm2": round(total, 2), "clearance_mm": mm(clear), "edge_clearance_mm": mm(eclear)}
