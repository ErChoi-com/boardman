"""More board tools, after the feature list of mixelpixx/KiCAD-MCP-Server (MIT): keep-out areas,
stitching vias, point / region queries, via report, track edits, duplicate / array / replace
footprints, groups, origins, stackup, library footprint info."""
from __future__ import annotations

import math
from pathlib import Path

import pcbnew

from .courtyard import courtyard_bbox_mm
from ..answer import first
from ..app import (copper_layer, find_fp, iu, fp_info, get_or_create_net, known_net, layer_id, load, load_footprint, mcp, mm,
                  offset, pt, save, width)


def _bbox(item) -> list[float]:
    bb = item.GetBoundingBox()
    return [mm(bb.GetLeft()), mm(bb.GetTop()), mm(bb.GetRight()), mm(bb.GetBottom())]


def _rect_poly(x0, y0, x1, y1):
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


# ----------------------------------------------------------------------------- keep-outs
def keepout_zone(b, polygon_mm, layers=None, no_tracks=True, no_vias=True, no_pads=False, no_copper_pour=True,
                 no_footprints=False, name="") -> list[str]:
    """Add one keep-out rule area to the loaded board ``b`` (not saved); returns its layer names."""
    if not polygon_mm or len(polygon_mm) < 3:
        raise ValueError("Give polygon_mm with at least 3 corners, or rect_mm [x0,y0,x1,y1]")
    z = pcbnew.ZONE(b)
    z.SetIsRuleArea(True)
    ls = pcbnew.LSET()
    names = layers or ["F.Cu", "B.Cu"]
    if names == ["*.Cu"]:
        ls = pcbnew.LSET.AllCuMask(b.GetCopperLayerCount())
    else:
        for n in names:
            ls.AddLayer(layer_id(b, n))
    z.SetLayerSet(ls)
    z.SetDoNotAllowTracks(no_tracks)
    z.SetDoNotAllowVias(no_vias)
    z.SetDoNotAllowPads(no_pads)
    z.SetDoNotAllowZoneFills(no_copper_pour)
    z.SetDoNotAllowFootprints(no_footprints)
    if name:
        z.SetZoneName(name)
    ol = z.Outline()
    ol.NewOutline()
    for x, y in polygon_mm:
        ol.Append(iu(x), iu(y))
    b.Add(z)
    return names


@mcp.tool()
def add_keepout(board_path: str, polygon_mm: list[list[float]] | None = None, rect_mm: list[float] | None = None,
                layers: list[str] | None = None, no_tracks: bool = True, no_vias: bool = True,
                no_pads: bool = False, no_copper_pour: bool = True, no_footprints: bool = False,
                name: str = "") -> dict:
    """Add a keep-out (rule area): copper of the chosen kinds may not go inside it. Give polygon_mm
    [[x,y],...] or rect_mm [x0,y0,x1,y1]. layers default to F.Cu + B.Cu ("*.Cu" for all copper).
    Typical uses: under an antenna, around a mounting hole, between isolated sections. The router and
    DRC both respect it."""
    b = load(board_path)
    if rect_mm:
        polygon_mm = _rect_poly(*rect_mm)
    names = keepout_zone(b, polygon_mm, layers, no_tracks, no_vias, no_pads, no_copper_pour, no_footprints, name)
    save(b, board_path)
    return {"keepout": name or "(unnamed)", "layers": names, "corners": len(polygon_mm),
            "forbids": [k for k, v in (("tracks", no_tracks), ("vias", no_vias), ("pads", no_pads),
                                       ("copper_pour", no_copper_pour), ("footprints", no_footprints)) if v]}


@mcp.tool()
def list_zones(board_path: str) -> list[dict]:
    """Copper zones and keep-out areas: net, layers, priority, bounds, filled area (mm²)."""
    b = load(board_path)
    out = []
    for z in b.Zones():
        d = {"kind": "keepout" if z.GetIsRuleArea() else "zone", "name": z.GetZoneName(),
             "net": z.GetNetname(), "layers": [b.GetLayerName(l) for l in z.GetLayerSet().Seq()],
             "priority": z.GetAssignedPriority(), "bbox_mm": _bbox(z)}
        if not z.GetIsRuleArea():
            try:
                d["filled_area_mm2"] = round(z.GetFilledArea() / 1e12, 2)
            except Exception:
                pass
        out.append(d)
    return out


@mcp.tool()
def delete_zones(board_path: str, net: str | None = None, layer: str | None = None, keepouts: bool = False,
                 name: str | None = None) -> dict:
    """Delete copper zones by net and/or layer (or keep-out areas with keepouts=True, optionally by name)."""
    b = load(board_path)
    net, gone = known_net(b, net), []
    for z in list(b.Zones()):
        if z.GetIsRuleArea() != keepouts:
            continue
        if net is not None and z.GetNetname() != net:
            continue
        if layer is not None and layer_id(b, layer) not in list(z.GetLayerSet().Seq()):
            continue
        if name is not None and z.GetZoneName() != name:
            continue
        gone.append(z.GetNetname() or z.GetZoneName() or "keepout")
        b.Delete(z)
    save(b, board_path)
    return {"deleted": len(gone), "items": gone}


# ----------------------------------------------------------------------------- stitching vias
@mcp.tool()
def add_stitching_vias(board_path: str, net: str = "GND", pitch_mm: float = 5.0, margin_mm: float = 1.5,
                       via_mm: float | None = None, drill_mm: float | None = None,
                       clearance_mm: float | None = None, region_mm: list[float] | None = None,
                       around_edge_only: bool = False) -> dict:
    """Stitch ground (or any) pours on different layers together with a grid of vias every pitch_mm,
    inside the outline (or region_mm [x0,y0,x1,y1]), keeping clear of pads, tracks, other vias,
    footprint courtyards and keep-outs. around_edge_only puts them in a ring along the board edge.
    Via size defaults to the net class. Refill zones and run DRC afterwards."""
    from .rules import net_class_widths
    from .routing import _fill
    b = load(board_path)
    n = b.FindNet(net)
    if n is None:
        raise KeyError(f"No net {net!r} on the board")
    pour_layers = {l for z in b.Zones() if not z.GetIsRuleArea() and z.GetNetname() == net
                   for l in z.GetLayerSet().Seq()}
    if len(pour_layers) < 2:
        return {"net": net, "vias_added": 0,
                "why": f"{net} has a pour on {len(pour_layers)} copper layer(s); stitching needs pours on at "
                       "least two (add_zone on another layer first), or the vias would connect nothing."}
    _fill(board_path)
    b = load(board_path)
    n = b.FindNet(net)
    pours = [(l, z.GetFilledPolysList(l)) for z in b.Zones() if not z.GetIsRuleArea() and z.GetNetname() == net
             for l in z.GetLayerSet().Seq()]
    bb = b.GetBoardEdgesBoundingBox()
    if bb.GetWidth() <= 0:
        raise ValueError("Board has no outline")
    ow = [mm(bb.GetLeft()), mm(bb.GetTop()), mm(bb.GetRight()), mm(bb.GetBottom())]
    x0, y0, x1, y1 = region_mm or ow
    w = net_class_widths(b, net)
    size = iu(via_mm) if via_mm else w["via"]
    drill = iu(drill_mm) if drill_mm else w["drill"]
    clr = iu(clearance_mm) if clearance_mm is not None else b.GetDesignSettings().m_MinClearance
    clr = max(clr, iu(0.2))
    edge = iu(margin_mm)
    ps = pcbnew.SHAPE_POLY_SET()
    has_poly = b.GetBoardPolygonOutlines(ps, False) and ps.OutlineCount() > 0

    # obstacles: (bbox inflated, net) for pads, tracks, vias, courtyards; keep-outs forbidding vias. Copper of the net
    # itself is none, but a via of it is: two holes too close break the web between them
    webs = b.GetDesignSettings().m_HoleToHoleMin
    obst = []
    for fp in b.GetFootprints():
        l, t, r, btm = (iu(v) for v in courtyard_bbox_mm(fp)[0])
        obst.append((l, t, r, btm, -1))
        for p in fp.Pads():
            pb = p.GetBoundingBox()
            obst.append((pb.GetLeft(), pb.GetTop(), pb.GetRight(), pb.GetBottom(), -2))
    for t in b.GetTracks():
        tb, code = t.GetBoundingBox(), t.GetNetCode()
        if t.Type() == pcbnew.PCB_VIA_T:
            code = -5
            tb.Inflate(max(0, webs - clr - (tb.GetWidth() - t.GetDrillValue() + size - drill) // 2))
        obst.append((tb.GetLeft(), tb.GetTop(), tb.GetRight(), tb.GetBottom(), code))
    silk = {pcbnew.F_SilkS, pcbnew.B_SilkS}
    for fp in b.GetFootprints():
        for it in [fp.Reference(), fp.Value(), *fp.GraphicalItems()]:
            if it.GetLayer() in silk and getattr(it, "IsVisible", lambda: True)():
                ib = it.GetBoundingBox()
                obst.append((ib.GetLeft(), ib.GetTop(), ib.GetRight(), ib.GetBottom(), -4))
    for d in b.GetDrawings():
        if d.GetLayer() in silk:
            ib = d.GetBoundingBox()
            obst.append((ib.GetLeft(), ib.GetTop(), ib.GetRight(), ib.GetBottom(), -4))
    keepouts = [z for z in b.Zones() if z.GetIsRuleArea() and z.GetDoNotAllowVias()]
    pitch = iu(pitch_mm)
    half = size // 2 + clr
    pts = []
    X0, Y0, X1, Y1 = (iu(v) for v in (x0, y0, x1, y1))
    gx = X0 + edge
    while gx <= X1 - edge:
        gy = Y0 + edge
        while gy <= Y1 - edge:
            ring = min(gx - X0, X1 - gx, gy - Y0, Y1 - gy) <= edge + pitch * 0.6
            if around_edge_only and not ring:
                gy += pitch
                continue
            p = pcbnew.VECTOR2I(int(gx), int(gy))
            ok = not has_poly or ps.Contains(p, -1, edge)
            if ok:
                for (l, t, r, bt, code) in obst:
                    if l - half <= gx <= r + half and t - half <= gy <= bt + half and code != n.GetNetCode():
                        ok = False
                        break
            if ok and any(z.Outline().Contains(p) for z in keepouts):
                ok = False
            if ok:
                r = size // 2
                ring_pts = [p] + [pcbnew.VECTOR2I(int(gx + dx), int(gy + dy))
                                  for dx, dy in ((r, 0), (-r, 0), (0, r), (0, -r))]
                covered = {l for l, poly in pours if all(poly.Contains(q) for q in ring_pts)}
                ok = len(covered) >= 2
            if ok:
                pts.append(p)
                obst.append((gx - size // 2, gy - size // 2, gx + size // 2, gy + size // 2, -3))
            gy += pitch
        gx += pitch
    for p in pts:
        v = pcbnew.PCB_VIA(b)
        v.SetPosition(p)
        v.SetWidth(size)
        v.SetDrill(drill)
        v.SetNet(n)
        v.SetIsFree(True)  # keep the given net when saved (see routing.add_via)
        b.Add(v)
    save(b, board_path)
    return {"net": net, "vias_added": len(pts), "via_mm": mm(size), "drill_mm": mm(drill),
            "pour_layers": sorted(b.GetLayerName(l) for l in pour_layers),
            "note": "Placed only where the filled pour covers the via on 2+ layers. Run fill_zones then run_drc."}


# ----------------------------------------------------------------------------- queries
def _items_at(b, x: float, y: float, layer: str | None):
    p = pt(x, y)
    lid = layer_id(b, layer) if layer else None
    hits = []
    for fp in b.GetFootprints():
        for pad in fp.Pads():
            if pad.HitTest(p) and (lid is None or pad.IsOnLayer(lid)):
                hits.append({"kind": "pad", "pad": f"{fp.GetReference()}.{pad.GetNumber()}", "net": pad.GetNetname()})
    for t in b.GetTracks():
        if t.HitTest(p) and (lid is None or t.IsOnLayer(lid)):
            hits.append({"kind": "via" if isinstance(t, pcbnew.PCB_VIA) else "track", "net": t.GetNetname(),
                         "layer": b.GetLayerName(t.GetLayer()), "width_mm": mm(t.GetWidth())})
    for z in b.Zones():
        layers = [l for l in z.GetLayerSet().Seq() if lid is None or l == lid]
        for l in layers:
            inside = z.GetFilledPolysList(l).Contains(p) if not z.GetIsRuleArea() and z.IsFilled() else z.Outline().Contains(p)
            if inside:
                hits.append({"kind": "keepout" if z.GetIsRuleArea() else "zone", "net": z.GetNetname(),
                             "layer": b.GetLayerName(l)})
    return hits


@mcp.tool()
def get_net_at_point(board_path: str, x_mm: float, y_mm: float, layer: str | None = None) -> dict:
    """What copper is at (x, y): pads, tracks, vias and filled zones (optionally on one layer), with nets."""
    b = load(board_path)
    hits = _items_at(b, x_mm, y_mm, layer)
    nets = sorted({h["net"] for h in hits if h.get("net")})
    return {"at": [x_mm, y_mm], "nets": nets, "items": hits}


@mcp.tool()
def items_in_region(board_path: str, x0_mm: float, y0_mm: float, x1_mm: float, y1_mm: float) -> dict:
    """Everything whose bounding box touches the rectangle: footprints, tracks/vias (counted per net),
    zones, and drawings."""
    b = load(board_path)
    r = pcbnew.BOX2I(pt(min(x0_mm, x1_mm), min(y0_mm, y1_mm)),
                     pcbnew.VECTOR2L(iu(abs(x1_mm - x0_mm)), iu(abs(y1_mm - y0_mm))))
    fps = [fp_info(f) for f in b.GetFootprints() if f.GetBoundingBox(False, False).Intersects(r)]
    tracks, vias = {}, {}
    for t in b.GetTracks():
        if t.GetBoundingBox().Intersects(r):
            d = vias if isinstance(t, pcbnew.PCB_VIA) else tracks
            d[t.GetNetname()] = d.get(t.GetNetname(), 0) + 1
    zones = [{"net": z.GetNetname(), "keepout": z.GetIsRuleArea()} for z in b.Zones() if z.GetBoundingBox().Intersects(r)]
    draws = [{"type": d.GetClass(), "layer": b.GetLayerName(d.GetLayer())} for d in b.GetDrawings()
             if d.GetBoundingBox().Intersects(r)]
    return {"footprints": fps, "tracks_by_net": tracks, "vias_by_net": vias, "zones": zones, "drawings": draws}


@mcp.tool()
def via_report(board_path: str) -> dict:
    """Vias per net with sizes, plus vias with no net and vias that touch nothing else on their net
    (dangling candidates)."""
    b = load(board_path)
    per, sizes, nonet, lonely = {}, {}, [], []
    tracks = [t for t in b.GetTracks() if not isinstance(t, pcbnew.PCB_VIA)]
    pads = [p for fp in b.GetFootprints() for p in fp.Pads()]
    zones = [z for z in b.Zones() if not z.GetIsRuleArea()]
    for v in b.GetTracks():
        if not isinstance(v, pcbnew.PCB_VIA):
            continue
        net = v.GetNetname()
        per[net] = per.get(net, 0) + 1
        key = f"{mm(v.GetWidth(pcbnew.F_Cu) if hasattr(v, 'GetWidth') else v.GetWidth())}/{mm(v.GetDrillValue())}"
        sizes[key] = sizes.get(key, 0) + 1
        pos = v.GetPosition()
        if not net:
            nonet.append([mm(pos.x), mm(pos.y)])
            continue
        touch = any(t.GetNetCode() == v.GetNetCode() and (t.GetStart() == pos or t.GetEnd() == pos) for t in tracks)
        touch = touch or any(p.GetNetCode() == v.GetNetCode() and p.HitTest(pos) for p in pads)
        touch = touch or any(z.GetNetCode() == v.GetNetCode() for z in zones)
        if not touch:
            lonely.append({"net": net, "at": [mm(pos.x), mm(pos.y)]})
    return {"total": sum(per.values()), "per_net": per, "sizes_mm(dia/drill)": sizes, "no_net": nonet,
            "unconnected": first(lonely, 50)}


@mcp.tool()
def modify_tracks(board_path: str, net: str | None = None, layer: str | None = None, width_mm: float | None = None,
                  new_layer: str | None = None, min_width_mm: float | None = None) -> dict:
    """Change existing tracks in bulk: set width_mm (e.g. widen a power net) and/or move them to
    new_layer, for tracks matching net / layer (and narrower than min_width_mm if given)."""
    b = load(board_path)
    net = known_net(b, net)
    lid = layer_id(b, layer) if layer else None
    nl = copper_layer(b, new_layer) if new_layer else None
    w_new = width(width_mm, "width_mm") if width_mm is not None else None
    n = 0
    for t in b.GetTracks():
        if isinstance(t, pcbnew.PCB_VIA):
            continue
        if net is not None and t.GetNetname() != net:
            continue
        if lid is not None and t.GetLayer() != lid:
            continue
        if min_width_mm is not None and t.GetWidth() >= iu(min_width_mm):
            continue
        if w_new is not None:
            t.SetWidth(w_new)
        if nl is not None:
            t.SetLayer(nl)
        n += 1
    save(b, board_path)
    return {"changed": n, "note": "Run run_drc: wider or moved tracks can now clash."}


# ----------------------------------------------------------------------------- footprint copies
def _clone_fp(b, src, ref: str):
    fp = pcbnew.FOOTPRINT(src)
    fp.SetReference(ref)
    try:
        fp.ResetUuid() if hasattr(fp, "ResetUuid") else None
    except Exception:
        pass
    for p in fp.Pads():
        p.SetNetCode(0)
    b.Add(fp)
    return fp


@mcp.tool()
def duplicate_footprint(board_path: str, ref: str, new_ref: str, dx_mm: float = 5.0, dy_mm: float = 0.0) -> dict:
    """Copy a footprint (same footprint, value, rotation, side) to new_ref, offset by (dx, dy). Pads
    start with no net: add the part to the schematic and sync, or assign_net."""
    b = load(board_path)
    if any(f.GetReference() == new_ref for f in b.GetFootprints()):
        raise ValueError(f"{new_ref} already exists")
    src = find_fp(b, ref)
    fp = _clone_fp(b, src, new_ref)
    pos = src.GetPosition()
    fp.SetPosition(offset(pos, dx_mm, dy_mm))
    save(b, board_path)
    return fp_info(fp)


@mcp.tool()
def place_footprint_array(board_path: str, footprint: str, ref_prefix: str, start_index: int, rows: int, cols: int,
                          x_mm: float, y_mm: float, pitch_x_mm: float, pitch_y_mm: float, value: str = "",
                          rotation_deg: float = 0) -> dict:
    """Place rows x cols copies of a library footprint ('LED_SMD:LED_0805_2012Metric') on a grid,
    numbered ref_prefix+start_index upward row by row (e.g. D1..D16 for a 4x4 LED matrix)."""
    if rows < 1 or cols < 1 or rows * cols > 1000:
        raise ValueError("rows and cols must be >= 1 and rows*cols <= 1000")
    b = load(board_path)
    have = {f.GetReference() for f in b.GetFootprints()}
    refs = [f"{ref_prefix}{start_index + i}" for i in range(rows * cols)]
    clash = [r for r in refs if r in have]
    if clash:
        raise ValueError(f"References already used: {', '.join(clash)}")
    proto = load_footprint(footprint, Path(board_path).parent)
    for i, r in enumerate(refs):
        fp = _clone_fp(b, proto, r)
        fp.SetValue(value or proto.GetValue())
        fp.SetPosition(pt(x_mm + (i % cols) * pitch_x_mm, y_mm + (i // cols) * pitch_y_mm))
        fp.SetOrientationDegrees(rotation_deg)
    save(b, board_path)
    return {"placed": refs, "footprint": footprint}


@mcp.tool()
def replace_footprint(board_path: str, ref: str, footprint: str) -> dict:
    """Swap a placed part's footprint (e.g. 0805 -> 0603) keeping position, rotation, side, reference,
    value, fields and each pad's net (matched by pad number). Change the symbol's Footprint field too,
    or the next sync puts the old one back."""
    from ..app import flip
    b = load(board_path)
    old = find_fp(b, ref)
    nets = {p.GetNumber(): p.GetNetname() for p in old.Pads()}
    new = load_footprint(footprint, Path(board_path).parent)
    new.SetReference(ref)
    new.SetValue(old.GetValue())
    for f in old.GetFields():
        if f.GetName() not in ("Reference", "Value", "Footprint") and f.GetText():
            new.SetField(f.GetName(), f.GetText())
    try:
        new.SetPath(old.GetPath())
    except Exception:
        pass
    b.Add(new)
    new.SetPosition(old.GetPosition())
    if old.IsFlipped():
        flip(new)
    new.SetOrientationDegrees(old.GetOrientationDegrees())  # after the flip, which changes the angle
    new.SetLocked(old.IsLocked())
    b.Delete(old)
    lost = []
    for p in new.Pads():
        n = nets.get(p.GetNumber())
        if n:
            p.SetNet(get_or_create_net(b, n))
    lost = [k for k, v in nets.items() if v and k not in {p.GetNumber() for p in new.Pads()}]
    save(b, board_path)
    return {**fp_info(new), "pads_without_match": lost}


@mcp.tool()
def group_footprints(board_path: str, refs: list[str], name: str) -> dict:
    """Group footprints so they move together in KiCad (a PCB group named `name`)."""
    b = load(board_path)
    g = pcbnew.PCB_GROUP(b)
    g.SetName(name)
    b.Add(g)
    for r in refs:
        g.AddItem(find_fp(b, r))
    save(b, board_path)
    return {"group": name, "members": refs}


@mcp.tool()
def set_board_origin(board_path: str, x_mm: float, y_mm: float, which: str = "drill") -> dict:
    """Set the drill/place (auxiliary) origin or the grid origin. which: 'drill' or 'grid'. Fabs and
    pick-and-place files can use the drill origin as 0,0 (e.g. the board's lower-left corner)."""
    b = load(board_path)
    ds = b.GetDesignSettings()
    if which == "drill":
        ds.SetAuxOrigin(pt(x_mm, y_mm))
    elif which == "grid":
        ds.SetGridOrigin(pt(x_mm, y_mm))
    else:
        raise ValueError("which must be 'drill' or 'grid'")
    save(b, board_path)
    return {"origin": which, "at": [x_mm, y_mm]}


@mcp.tool()
def get_stackup(board_path: str) -> dict:
    """Board thickness and the layer stack (copper/dielectric layers with thickness and material).
    Same data as get_stackup_layers (KiCad 10's Python API can't read the stackup; the file can)."""
    from .pcb_models_stackup import get_stackup_layers
    b = load(board_path)
    st = get_stackup_layers(board_path)
    return {"copper_layers": b.GetCopperLayerCount(), "thickness_mm": mm(b.GetDesignSettings().GetBoardThickness()),
            "layers": st["layers"], **{k: v for k, v in st.items() if k not in ("layers", "copper_layers")}}


@mcp.tool()
def set_board_thickness(board_path: str, thickness_mm: float) -> dict:
    """Set the finished board thickness (1.6 mm is standard; 0.8 / 1.0 / 1.2 for thin boards)."""
    if not 0.2 <= thickness_mm <= 5:
        raise ValueError("thickness_mm must be between 0.2 and 5")
    b = load(board_path)
    b.GetDesignSettings().SetBoardThickness(iu(thickness_mm))
    save(b, board_path)
    return {"thickness_mm": thickness_mm}


@mcp.tool()
def footprint_info(footprint: str) -> dict:
    """Read a library footprint without placing it: pads (number, type, position, size, drill),
    courtyard size, attributes, description and 3D models."""
    fp = load_footprint(footprint)
    fp.SetPosition(pcbnew.VECTOR2I(0, 0))
    pads = []
    for p in fp.Pads():
        pos, sz = p.GetPosition(), p.GetSize(pcbnew.F_Cu)
        d = {"num": p.GetNumber(), "type": {pcbnew.PAD_ATTRIB_SMD: "smd", pcbnew.PAD_ATTRIB_PTH: "tht",
                                             pcbnew.PAD_ATTRIB_NPTH: "npth"}.get(p.GetAttribute(), "other"),
             "x_mm": mm(pos.x), "y_mm": mm(pos.y), "w_mm": mm(sz.x), "h_mm": mm(sz.y)}
        if p.GetAttribute() in (pcbnew.PAD_ATTRIB_PTH, pcbnew.PAD_ATTRIB_NPTH):
            d["drill_mm"] = mm(p.GetDrillSize().x)
        pads.append(d)
    cl, ct, cr, cb = courtyard_bbox_mm(fp)[0]
    return {"footprint": footprint, "description": fp.GetLibDescription(), "keywords": fp.GetKeywords(),
            "pads": pads, "courtyard_mm": [round(cr - cl, 6), round(cb - ct, 6)],
            "through_hole": bool(fp.GetAttributes() & pcbnew.FP_THROUGH_HOLE),
            "models": [m.m_Filename for m in fp.Models()]}
