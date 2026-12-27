"""Advanced vias (through / blind / buried / microvia), arc tracks, rounded track corners and
teardrops, after the feature list of mixelpixx/KiCAD-MCP-Server (MIT). No code was copied: its
clone was not available here, so these are written against pcbnew directly.

pcbnew's Python bindings expose teardrop *settings* on pads, vias and zones, but not KiCad's
TEARDROP_MANAGER that builds the teardrop shapes. kicad-cli's DRC with --refill-zones does run it,
so generate_teardrops goes through that: it writes real teardrop zones into the saved board.
"""
from __future__ import annotations

import math
from pathlib import Path

import pcbnew

from .. import app as _app
from ..answer import first
from ..app import forget, get_or_create_net, iu, layer_id, load, mcp, mm, save

VIA_TYPES = {"through": pcbnew.VIATYPE_THROUGH, "blind": pcbnew.VIATYPE_BLIND,
             "buried": pcbnew.VIATYPE_BURIED, "microvia": pcbnew.VIATYPE_MICROVIA}
_TYPE_NAMES = {v: k for k, v in VIA_TYPES.items()}


# ----------------------------------------------------------------------------- helpers
def _cu_stack(b) -> list[int]:
    """Enabled copper layers, top to bottom."""
    return list(b.GetEnabledLayers().CuStack())


def _cu_layer(b, name: str, stack: list[int] | None = None) -> int:
    """A copper layer that is part of this board's stackup."""
    stack = stack if stack is not None else _cu_stack(b)
    if not isinstance(name, str) or not name.strip():
        raise ValueError(f"Layer must be a copper layer name like F.Cu, got {name!r}")
    lid = layer_id(b, name)
    if lid not in stack:
        raise ValueError(f"{name!r} is not a copper layer of this {len(stack)}-layer board; copper layers: "
                         f"{[b.GetLayerName(l) for l in stack]} (set_copper_layers adds more)")
    return lid


def _set_via_width(v, size: int):
    try:
        v.SetWidth(size)
    except TypeError:
        v.SetWidth(pcbnew.F_Cu, size)


def _via_width(v) -> int:
    try:
        return v.GetWidth(pcbnew.F_Cu)
    except TypeError:
        return v.GetWidth()


def _iu(v, what: str = "coordinate") -> int:
    """app.iu, but a non-number (list, None, text, bool) is a ValueError rather than a TypeError."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ValueError(f"{what} must be a number of mm, got {v!r}")
    return iu(v, what)


def _pt(x_mm, y_mm):
    return pcbnew.VECTOR2I(_iu(x_mm, "x"), _iu(y_mm, "y"))


def _positive_mm(v, what: str) -> int:
    n = _iu(v, what)
    if n <= 0:
        raise ValueError(f"{what} must be > 0 mm, got {v!r}")
    return n


def via_info(b, v) -> dict:
    p = v.GetPosition()
    return {"type": _TYPE_NAMES.get(v.GetViaType(), str(v.GetViaType())), "x_mm": mm(p.x), "y_mm": mm(p.y),
            "start_layer": b.GetLayerName(v.TopLayer()), "end_layer": b.GetLayerName(v.BottomLayer()),
            "diameter_mm": mm(_via_width(v)), "drill_mm": mm(v.GetDrillValue()), "net": v.GetNetname(),
            "teardrops": bool(v.GetTeardropsEnabled())}


def _arc_info(a) -> dict:
    s, m, e, c = a.GetStart(), a.GetMid(), a.GetEnd(), a.GetCenter()
    return {"type": "arc", "start": [mm(s.x), mm(s.y)], "mid": [mm(m.x), mm(m.y)], "end": [mm(e.x), mm(e.y)],
            "center": [mm(c.x), mm(c.y)], "radius_mm": mm(int(a.GetRadius())),
            "angle_deg": round(a.GetAngle().AsDegrees(), 3), "length_mm": mm(int(a.GetLength())),
            "width_mm": mm(a.GetWidth()), "layer": a.GetLayerName(), "net": a.GetNetname()}


# ----------------------------------------------------------------------------- vias
def check_via_span(b, via_type: str, start_layer: str | None, end_layer: str | None) -> tuple[int, int, str]:
    """Validate a via's type and span against the stackup -> (top layer id, bottom layer id, type).
    Raises ValueError for anything KiCad or a fab could not build."""
    t = via_type.strip().lower() if isinstance(via_type, str) else None
    if t not in VIA_TYPES:
        raise ValueError(f"via_type must be one of {list(VIA_TYPES)}, got {via_type!r}")
    stack = _cu_stack(b)
    n = len(stack)
    outer = {stack[0], stack[-1]}
    if t != "through" and n < 4:
        raise ValueError(f"A {t} via needs at least 4 copper layers; this board has {n} "
                         "(set_copper_layers(board, 4) first)")
    defaults = {"through": (stack[0], stack[-1]), "blind": (stack[0], stack[1]),
                "buried": (stack[1], stack[-2]), "microvia": (stack[0], stack[1])}
    a = _cu_layer(b, start_layer, stack) if start_layer is not None else None
    z = _cu_layer(b, end_layer, stack) if end_layer is not None else None
    if a is None and z is None:
        a, z = defaults[t]
    elif a is None or z is None:  # one given: pick a sensible partner
        given = a if a is not None else z
        i = stack.index(given)
        if t == "through":
            if given not in outer:
                raise ValueError(f"A through via spans {b.GetLayerName(stack[0])}-{b.GetLayerName(stack[-1])}; "
                                 f"{b.GetLayerName(given)} is inside: use via_type 'blind' or 'buried'")
            a, z = defaults[t]
        elif t == "microvia" or t == "blind":
            if given in outer:  # from the surface one layer in (microvia) / to the next layer (blind)
                partner = stack[1] if given == stack[0] else stack[-2]
            else:
                partner = stack[0] if i <= (n - 1) / 2 else stack[-1]
                if t == "microvia" and abs(stack.index(partner) - i) != 1:
                    raise ValueError(f"A microvia from {b.GetLayerName(given)} must also end on an "
                                     "adjacent outer layer; give both layers")
            a, z = given, partner
        else:  # buried: to the other inner end
            if given in outer:
                raise ValueError(f"A buried via cannot touch outer layer {b.GetLayerName(given)}")
            partner = stack[-2] if given != stack[-2] else stack[1]
            a, z = given, partner
    ia, iz = stack.index(a), stack.index(z)
    if ia == iz:
        raise ValueError(f"start_layer and end_layer are the same ({b.GetLayerName(a)}); a via must span "
                         "two copper layers")
    if ia > iz:
        a, z, ia, iz = z, a, iz, ia
    name = f"{b.GetLayerName(a)}-{b.GetLayerName(z)}"
    if t == "through":
        if (ia, iz) != (0, n - 1):
            raise ValueError(f"A through via spans {b.GetLayerName(stack[0])}-{b.GetLayerName(stack[-1])}; "
                             f"{name} needs via_type 'blind' or 'buried'")
    elif t == "blind":
        if (ia, iz) == (0, n - 1):
            raise ValueError(f"{name} goes through the whole board: use via_type 'through'")
        if a not in outer and z not in outer:
            raise ValueError(f"A blind via starts on an outer layer; {name} is internal: use 'buried'")
    elif t == "buried":
        if a in outer or z in outer:
            raise ValueError(f"A buried via stays inside the board; {name} reaches an outer layer: use 'blind'")
    elif t == "microvia":
        if iz - ia != 1:
            raise ValueError(f"A microvia spans one layer pair (adjacent layers); {name} spans {iz - ia}")
        if a not in outer and z not in outer:
            raise ValueError(f"A microvia connects an outer layer to the next one in; {name} is internal")
    return a, z, t


@mcp.tool()
def add_via_advanced(board_path: str, x_mm: float, y_mm: float, via_type: str = "through",
                     start_layer: str | None = None, end_layer: str | None = None, net: str | None = None,
                     diameter_mm: float | None = None, drill_mm: float | None = None) -> dict:
    """Add a via of any type: through (F.Cu-B.Cu), blind (an outer layer to an inner one), buried
    (inner to inner) or microvia (an outer layer to the adjacent inner layer, one layer pair).
    start_layer/end_layer default to the obvious span for the type. Blind/buried/micro vias need a
    board with 4+ copper layers (set_copper_layers). Size and drill default to the net class's via
    (microvia: its uVia). Impossible spans are refused."""
    from .rules import _net_settings, net_class_widths
    b = load(board_path)
    top, bot, t = check_via_span(b, via_type, start_layer, end_layer)
    pos = _pt(x_mm, y_mm)
    if t == "microvia":
        ns = _net_settings(b)
        nc = ns.GetEffectiveNetClass(net) if net else ns.GetDefaultNetclass()
        d = ns.GetDefaultNetclass()
        dflt_size = (nc.GetuViaDiameter() if nc.HasuViaDiameter() else d.GetuViaDiameter()) or iu(0.3)
        dflt_drill = (nc.GetuViaDrill() if nc.HasuViaDrill() else d.GetuViaDrill()) or iu(0.1)
    else:
        cw = net_class_widths(b, net)
        dflt_size, dflt_drill = cw["via"], cw["drill"]
    size = _positive_mm(diameter_mm, "diameter_mm") if diameter_mm is not None else dflt_size
    drill = _positive_mm(drill_mm, "drill_mm") if drill_mm is not None else dflt_drill
    if drill >= size:
        raise ValueError(f"drill ({mm(drill)} mm) must be smaller than the via diameter ({mm(size)} mm)")
    v = pcbnew.PCB_VIA(b)
    v.SetPosition(pos)
    v.SetViaType(VIA_TYPES[t])
    v.SetLayerPair(top, bot)
    _set_via_width(v, size)
    v.SetDrill(drill)
    if net:
        v.SetNet(get_or_create_net(b, net))
        v.SetIsFree(True)  # keep the given net when saved (see routing.add_via)
    b.Add(v)
    save(b, board_path)
    return via_info(b, v)


@mcp.tool()
def list_vias_by_type(board_path: str, via_type: str | None = None) -> dict:
    """Vias grouped by type (through/blind/buried/microvia) with their layer spans."""
    b = load(board_path)
    if via_type is not None and (not isinstance(via_type, str) or via_type not in VIA_TYPES):
        raise ValueError(f"via_type must be one of {list(VIA_TYPES)}, got {via_type!r}")
    vias = [via_info(b, t) for t in b.GetTracks() if isinstance(t, pcbnew.PCB_VIA)]
    if via_type:
        vias = [v for v in vias if v["type"] == via_type]
    counts: dict[str, int] = {}
    for v in vias:
        counts[v["type"]] = counts.get(v["type"], 0) + 1
    return {"copper_layers": b.GetCopperLayerCount(), "counts": counts, "vias": vias}


# ----------------------------------------------------------------------------- arcs
def _vec(p) -> tuple[float, float]:
    if not isinstance(p, (list, tuple)) or len(p) != 2:
        raise ValueError(f"A point is [x_mm, y_mm], got {p!r}")
    return p[0], p[1]


@mcp.tool()
def add_arc_track(board_path: str, start_mm: list[float], mid_mm: list[float], end_mm: list[float],
                  layer: str = "F.Cu", width_mm: float | None = None, net: str | None = None) -> dict:
    """Add a curved copper track (an arc through start, mid and end, mm) on a copper layer. Start and
    end connect to other tracks/vias/pads exactly like a straight track's ends. width_mm defaults to
    the net class's track width."""
    from .rules import net_class_widths
    b = load(board_path)
    lid = _cu_layer(b, layer)
    (sx, sy), (mx, my), (ex, ey) = _vec(start_mm), _vec(mid_mm), _vec(end_mm)
    S, M, E = _pt(sx, sy), _pt(mx, my), _pt(ex, ey)
    cross = (M.x - S.x) * (E.y - S.y) - (M.y - S.y) * (E.x - S.x)  # nm^2, exact on the int grid
    chord = math.hypot(E.x - S.x, E.y - S.y)
    if S == E or S == M or M == E:
        raise ValueError("start, mid and end must be three different points")
    # distance of mid from the start-end line must be real (>= 1 um), or it is a straight track
    if abs(cross) / max(chord, 1) < 1000:
        raise ValueError("start, mid and end are (nearly) on one line: use add_track for a straight track")
    w = _positive_mm(width_mm, "width_mm") if width_mm is not None else net_class_widths(b, net)["track"]
    a = pcbnew.PCB_ARC(b)
    a.SetStart(S)
    a.SetMid(M)
    a.SetEnd(E)
    if a.GetRadius() > iu(_app.MAX_MM) or not math.isfinite(a.GetRadius()):
        raise ValueError("Arc radius is out of range; the three points are too close to a straight line")
    a.SetWidth(w)
    a.SetLayer(lid)
    if net:
        a.SetNet(get_or_create_net(b, net))
    b.Add(a)
    save(b, board_path)
    return _arc_info(a)


def _corner_geometry(C, P, Q, r: int):
    """Corner C between segments C-P and C-Q -> (t1, t2, mid, radius) or None if it can't be rounded."""
    ux, uy = P.x - C.x, P.y - C.y
    wx, wy = Q.x - C.x, Q.y - C.y
    lu, lw = math.hypot(ux, uy), math.hypot(wx, wy)
    if lu == 0 or lw == 0:
        return None
    ux, uy, wx, wy = ux / lu, uy / lu, wx / lw, wy / lw
    phi = math.acos(max(-1.0, min(1.0, ux * wx + uy * wy)))  # interior angle
    if phi > math.radians(179) or phi < math.radians(1):
        return None  # straight on, or folded back on itself
    t = r / math.tan(phi / 2)
    t = min(t, 0.45 * lu, 0.45 * lw)  # leave room for a rounded corner at the other end too
    rr = t * math.tan(phi / 2)
    if t < 2000 or rr < 2000:  # under 2 um: nothing to round
        return None
    bx, by = ux + wx, uy + wy
    bl = math.hypot(bx, by)
    bx, by = bx / bl, by / bl
    dc = rr / math.sin(phi / 2)
    cx, cy = C.x + bx * dc, C.y + by * dc
    T1 = pcbnew.VECTOR2I(round(C.x + ux * t), round(C.y + uy * t))
    T2 = pcbnew.VECTOR2I(round(C.x + wx * t), round(C.y + wy * t))
    Mi = pcbnew.VECTOR2I(round(cx - bx * rr), round(cy - by * rr))
    return T1, T2, Mi, rr


@mcp.tool()
def round_track_corners(board_path: str, radius_mm: float, net: str | None = None,
                        layer: str | None = None) -> dict:
    """Replace sharp corners between two straight tracks (same layer and net, sharing an endpoint,
    nothing else there: no via, pad or third track) with a tangent arc of radius_mm. The radius
    shrinks where a segment is too short (each segment gives at most half its length to a corner).
    Connectivity is kept: the shortened segments end exactly where the arc starts and ends."""
    b = load(board_path)
    r = _positive_mm(radius_mm, "radius_mm")
    lid = _cu_layer(b, layer) if layer is not None else None
    if net is not None and b.FindNet(net) is None:
        raise KeyError(f"No net {net!r} on the board")
    ends: dict[tuple, list] = {}
    blockers: set[tuple] = set()
    for t in b.GetTracks():
        if isinstance(t, pcbnew.PCB_VIA):
            p = t.GetPosition()
            for l in _cu_stack(b):
                if t.IsOnLayer(l):
                    blockers.add((l, p.x, p.y))
            continue
        for end, p in (("start", t.GetStart()), ("end", t.GetEnd())):
            ends.setdefault((t.GetLayer(), t.GetNetCode(), p.x, p.y), []).append((t, end))
    pads = list(b.GetPads())
    done, skipped, radii = [], {"too_sharp_or_straight": 0, "pad_or_via": 0, "arc_or_branch": 0}, []
    edits = []
    for (l, code, x, y), items in ends.items():
        if len(items) != 2:
            if len(items) > 2:
                skipped["arc_or_branch"] += 1
            continue
        (t1, e1), (t2, e2) = items
        if lid is not None and l != lid:
            continue
        if net is not None and t1.GetNetname() != net:
            continue
        if type(t1) is not pcbnew.PCB_TRACK or type(t2) is not pcbnew.PCB_TRACK or t1.Type() != t2.Type() \
                or isinstance(t1, pcbnew.PCB_ARC) or isinstance(t2, pcbnew.PCB_ARC) \
                or t1.Type() != pcbnew.PCB_TRACE_T:
            skipped["arc_or_branch"] += 1
            continue
        C = pcbnew.VECTOR2I(x, y)
        if (l, x, y) in blockers or any(p.IsOnLayer(l) and p.HitTest(C) for p in pads):
            skipped["pad_or_via"] += 1
            continue
        P = t1.GetEnd() if e1 == "start" else t1.GetStart()
        Q = t2.GetEnd() if e2 == "start" else t2.GetStart()
        g = _corner_geometry(C, P, Q, r)
        if g is None:
            skipped["too_sharp_or_straight"] += 1
            continue
        edits.append((t1, e1, t2, e2, l, g, C))
    for t1, e1, t2, e2, l, (T1, T2, Mi, rr), C in edits:
        (t1.SetStart if e1 == "start" else t1.SetEnd)(T1)
        (t2.SetStart if e2 == "start" else t2.SetEnd)(T2)
        a = pcbnew.PCB_ARC(b)
        a.SetStart(T1)
        a.SetMid(Mi)
        a.SetEnd(T2)
        a.SetWidth(min(t1.GetWidth(), t2.GetWidth()))
        a.SetLayer(l)
        a.SetNet(t1.GetNet())
        b.Add(a)
        radii.append(rr)
        done.append({"corner": [mm(C.x), mm(C.y)], "layer": b.GetLayerName(l), "net": t1.GetNetname(),
                     "radius_mm": round(rr / 1e6, 4)})
    save(b, board_path)
    return {"rounded": len(done), "skipped": skipped, "corners": first(done, 50),
            "smallest_radius_mm": round(min(radii) / 1e6, 4) if radii else None}


# ----------------------------------------------------------------------------- teardrops
def _teardrop_targets(b, vias: bool, pads: bool, nets, refs):
    if nets is not None and not isinstance(nets, (list, tuple)):
        raise ValueError(f"nets must be a list of net names, got {nets!r}")
    if refs is not None and not isinstance(refs, (list, tuple)):
        raise ValueError(f"refs must be a list of references or REF.PAD, got {refs!r}")
    netset = set(nets) if nets else None
    if netset:
        missing = [n for n in netset if b.FindNet(n) is None]
        if missing:
            raise KeyError(f"No net(s) {missing} on the board")
    out = []
    if vias and not refs:
        out += [t for t in b.GetTracks() if isinstance(t, pcbnew.PCB_VIA)
                and (netset is None or t.GetNetname() in netset)]
    if pads:
        want_fp, want_pad = set(), set()
        for r in refs or []:
            (want_pad if "." in r else want_fp).add(r)
        refs_on_board = {fp.GetReference() for fp in b.GetFootprints()}
        unknown = [r for r in want_fp | {p.rsplit(".", 1)[0] for p in want_pad} if r not in refs_on_board]
        if unknown:
            raise KeyError(f"No footprint(s) {sorted(unknown)} on the board")
        for fp in b.GetFootprints():
            for p in fp.Pads():
                if refs and fp.GetReference() not in want_fp and f"{fp.GetReference()}.{p.GetNumber()}" not in want_pad:
                    continue
                if netset is not None and p.GetNetname() not in netset:
                    continue
                if p.GetAttribute() == pcbnew.PAD_ATTRIB_NPTH:
                    continue
                out.append(p)
    return out


def _ratio(v, what: str, hi: float) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ValueError(f"{what} must be a number, got {v!r}")
    f = float(v)
    if not math.isfinite(f) or f <= 0 or f > hi:
        raise ValueError(f"{what} must be in (0, {hi:g}], got {v!r}")
    return f


@mcp.tool()
def set_teardrops(board_path: str, enabled: bool = True, vias: bool = True, pads: bool = True,
                  nets: list[str] | None = None, refs: list[str] | None = None,
                  max_length_mm: float | None = None, max_width_mm: float | None = None,
                  length_ratio: float | None = None, width_ratio: float | None = None,
                  max_track_width_ratio: float | None = None, curved: bool | None = None,
                  prefer_zone_connections: bool | None = None, allow_two_tracks: bool | None = None,
                  generate: bool = True) -> dict:
    """Turn teardrops on (or off) for vias and/or pads, optionally only on some nets or footprints
    (refs: 'U1' or 'U1.3'), and set their shape: max_length_mm / max_width_mm caps,
    length_ratio / width_ratio (of the pad or via size, KiCad's 'best length/width'),
    max_track_width_ratio (only tracks narrower than this fraction of the pad get one), curved
    edges, prefer_zone_connections, allow_two_tracks. generate=True then builds the teardrops (and
    refills all zones) through kicad-cli and reports what was created; turning them off removes
    them the same way."""
    b = load(board_path)
    targets = _teardrop_targets(b, vias, pads, nets, refs)
    setters = []
    if max_length_mm is not None:
        v = _positive_mm(max_length_mm, "max_length_mm")
        setters.append(lambda it, v=v: it.SetTeardropMaxLength(v))
    if max_width_mm is not None:
        v = _positive_mm(max_width_mm, "max_width_mm")
        setters.append(lambda it, v=v: it.SetTeardropMaxWidth(v))
    if length_ratio is not None:
        v = _ratio(length_ratio, "length_ratio", 5.0)
        setters.append(lambda it, v=v: it.SetTeardropBestLengthRatio(v))
    if width_ratio is not None:
        v = _ratio(width_ratio, "width_ratio", 1.0)
        setters.append(lambda it, v=v: it.SetTeardropBestWidthRatio(v))
    if max_track_width_ratio is not None:
        v = _ratio(max_track_width_ratio, "max_track_width_ratio", 1.0)
        setters.append(lambda it, v=v: it.SetTeardropMaxTrackWidth(v))
    for flag, fn in ((curved, "SetTeardropCurved"), (prefer_zone_connections, "SetTeardropPreferZoneConnections"),
                     (allow_two_tracks, "SetTeardropAllowSpanTwoTracks")):
        if flag is not None:
            setters.append(lambda it, f=bool(flag), fn=fn: getattr(it, fn)(f))
    for it in targets:
        it.SetTeardropsEnabled(bool(enabled))
        for s in setters:
            s(it)
    save(b, board_path)
    out = {"enabled": bool(enabled), "vias": sum(isinstance(t, pcbnew.PCB_VIA) for t in targets),
           "pads": sum(isinstance(t, pcbnew.PAD) for t in targets)}
    if generate:
        out["generated"] = generate_teardrops(board_path)
    return out


def _teardrop_zones(b) -> list:
    return [z for z in b.Zones() if z.IsTeardropArea()]


@mcp.tool()
def generate_teardrops(board_path: str) -> dict:
    """(Re)build every teardrop from the pad/via teardrop settings and refill all zones, saving the
    board (kicad-cli DRC with --refill-zones does this). Returns the teardrop zones now on the
    board, per net and layer, and the DRC counts of that run."""
    from ..checks.cli_tools import run_drc
    if _app._BATCH["key"] is not None:
        raise RuntimeError("generate_teardrops can't run inside pcb_apply; call it afterwards")
    drc = run_drc(board_path, max_items=10, refill_zones=True)
    forget(board_path)
    rep = Path(drc.get("report", ""))
    if rep.suffix == ".json" and rep.exists():
        rep.unlink()
    return {**list_teardrops(board_path), "drc_violations": drc["violations"], "drc_unconnected": drc["unconnected"]}


@mcp.tool()
def list_teardrops(board_path: str) -> dict:
    """Teardrop zones on the board (count, per net/layer) and how many pads/vias have teardrops on."""
    b = load(board_path)
    zs = _teardrop_zones(b)
    per: dict[str, int] = {}
    for z in zs:
        for l in z.GetLayerSet().Seq():
            k = f"{z.GetNetname() or '(no net)'} {b.GetLayerName(l)}"
            per[k] = per.get(k, 0) + 1
    vias_on = sum(1 for t in b.GetTracks() if isinstance(t, pcbnew.PCB_VIA) and t.GetTeardropsEnabled())
    pads_on = sum(1 for p in b.GetPads() if p.GetTeardropsEnabled())
    area = 0.0
    for z in zs:
        try:
            area += z.CalculateOutlineArea() / 1e12
        except Exception:
            pass
    return {"teardrops": len(zs), "per_net_layer": per, "vias_enabled": vias_on, "pads_enabled": pads_on,
            "outline_area_mm2": round(area, 4)}
