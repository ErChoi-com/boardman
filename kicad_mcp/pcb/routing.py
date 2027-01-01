"""Nets, tracks, vias and copper zones (file based, via pcbnew)."""
from __future__ import annotations

import pcbnew

import subprocess
import sys
from pathlib import Path

from ..app import iu, check_not_open, copper_layer, find_pad, get_or_create_net, known_net, layer_id, load, mcp, \
    mm, pt, save, width
from .rules import net_class_widths


def _track_info(t) -> dict:
    if isinstance(t, pcbnew.PCB_VIA):
        p = t.GetPosition()
        return {"type": "via", "x_mm": mm(p.x), "y_mm": mm(p.y), "net": t.GetNetname(),
                "size_mm": mm(t.GetWidth(pcbnew.F_Cu) if _takes_layer(t) else t.GetWidth()),
                "drill_mm": mm(t.GetDrillValue())}
    s, e = t.GetStart(), t.GetEnd()
    return {"type": "track", "start": [mm(s.x), mm(s.y)], "end": [mm(e.x), mm(e.y)],
            "width_mm": mm(t.GetWidth()), "layer": t.GetLayerName(), "net": t.GetNetname()}


def _takes_layer(via) -> bool:
    try:
        via.GetWidth(pcbnew.F_Cu)
        return True
    except TypeError:
        return False


@mcp.tool()
def list_nets(board_path: str) -> list[dict]:
    """Nets on the board with the pads connected to each ('REF.PAD')."""
    b = load(board_path)
    pads: dict[str, list[str]] = {}
    for fp in b.GetFootprints():
        for p in fp.Pads():
            if p.GetNetname():
                pads.setdefault(p.GetNetname(), []).append(f"{fp.GetReference()}.{p.GetNumber()}")
    return [{"net": n, "pads": sorted(v)} for n, v in sorted(pads.items())]


@mcp.tool()
def assign_net(board_path: str, net: str, pads: list[str]) -> dict:
    """Put pads on a net (created if missing). pads like ['R1.1', 'C1.2']."""
    b = load(board_path)
    n = get_or_create_net(b, net)
    for pr in pads:
        find_pad(b, pr).SetNet(n)
    save(b, board_path)
    return {"net": net, "pads": pads}


@mcp.tool()
def add_track(board_path: str, points_mm: list[list[float]], width_mm: float | None = None,
              layer: str = "F.Cu", net: str | None = None) -> list[dict]:
    """Add a track through a polyline [[x,y],[x,y],...] on a copper layer. width_mm defaults to
    the net's net-class track width."""
    if len(points_mm) < 2:
        raise ValueError("Need at least two points")
    b = load(board_path)
    lid = copper_layer(b, layer)
    w = width(width_mm, "width_mm") if width_mm is not None else net_class_widths(b, net)["track"]
    n = get_or_create_net(b, net) if net else None
    out = []
    for a, c in zip(points_mm, points_mm[1:]):
        t = pcbnew.PCB_TRACK(b)
        t.SetStart(pt(*a))
        t.SetEnd(pt(*c))
        t.SetWidth(w)
        t.SetLayer(lid)
        if n:
            t.SetNet(n)
        b.Add(t)
        out.append(_track_info(t))
    save(b, board_path)
    if bad := getattr(b, "touching", None):
        out[-1] = {**out[-1], "short": bad}
    return out


@mcp.tool()
def route_pads(board_path: str, from_pad: str, to_pad: str, width_mm: float | None = None,
               layer: str = "F.Cu", style: str = "l_horizontal_first") -> list[dict]:
    """Draw a simple track between two pads ('R1.2' -> 'C1.1'). style: 'straight',
    'l_horizontal_first' or 'l_vertical_first' (one 90-degree bend). Both pads get the same net
    (the first pad's net, or a new net 'Net-(<from_pad>)' if neither has one). width_mm defaults to
    the net class's track width. This is not an autorouter: check run_drc afterwards, or use
    route_board."""
    b = load(board_path)
    pa, pb = find_pad(b, from_pad), find_pad(b, to_pad)
    one, two = (p.GetNetname() if not p.GetNetname().startswith("unconnected-") else "" for p in (pa, pb))
    if one and two and one != two:
        raise ValueError(f"{from_pad} is on {one} and {to_pad} on {two}: a track between them would be a short. Nothing was drawn; "
                         "set(net=...) puts a pad on another net")
    name = one or two or pa.GetNetname() or pb.GetNetname() or f"Net-({from_pad.replace('.', '-Pad')})"
    n = get_or_create_net(b, name)
    pa.SetNet(n)
    pb.SetNet(n)
    A, B = pa.GetPosition(), pb.GetPosition()
    if style == "straight" or A.x == B.x or A.y == B.y:
        pts = [A, B]
    elif style == "l_vertical_first":
        pts = [A, pcbnew.VECTOR2I(A.x, B.y), B]
    else:
        pts = [A, pcbnew.VECTOR2I(B.x, A.y), B]
    lid = copper_layer(b, layer)
    b.SynchronizeNetsAndNetClasses(False)
    w = width(width_mm, "width_mm") if width_mm is not None else net_class_widths(b, name)["track"]
    out = []
    for s, e in zip(pts, pts[1:]):
        t = pcbnew.PCB_TRACK(b)
        t.SetStart(s)
        t.SetEnd(e)
        t.SetWidth(w)
        t.SetLayer(lid)
        t.SetNet(n)
        b.Add(t)
        out.append(_track_info(t))
    save(b, board_path)
    return out


@mcp.tool()
def add_via(board_path: str, x_mm: float, y_mm: float, net: str | None = None,
            size_mm: float | None = None, drill_mm: float | None = None) -> dict:
    """Add a through via. Size and drill default to the net class's via."""
    b = load(board_path)
    cw = net_class_widths(b, net)
    size = iu(size_mm) if size_mm else cw["via"]
    drill = iu(drill_mm) if drill_mm else cw["drill"]
    v = pcbnew.PCB_VIA(b)
    v.SetPosition(pt(x_mm, y_mm))
    v.SetViaType(pcbnew.VIATYPE_THROUGH)
    v.SetLayerPair(pcbnew.F_Cu, pcbnew.B_Cu)
    try:
        v.SetWidth(size)
    except TypeError:
        v.SetWidth(pcbnew.F_Cu, size)
    v.SetDrill(drill)
    if net:
        v.SetNet(get_or_create_net(b, net))
        # free, like a via KiCad's own via tool places: else saving re-nets it from whatever copper it
        # touches, and a GND via dropped on a VIN track turns from a short into a 'dangling VIN via'
        v.SetIsFree(True)
    b.Add(v)
    save(b, board_path)
    short = getattr(b, "touching", None)
    return {**_track_info(v), **({"short": short} if short else {})}


@mcp.tool()
def list_tracks(board_path: str, net: str | None = None) -> list[dict]:
    """List tracks and vias, optionally only those on one net."""
    b = load(board_path)
    net = known_net(b, net)
    return [_track_info(t) for t in b.GetTracks() if net is None or t.GetNetname() == net]


@mcp.tool()
def delete_tracks(board_path: str, net: str | list[str] | None = None, layer: str | None = None,
                  include_vias: bool = True, rect_mm: list[float] | None = None) -> str:
    """Delete tracks (and vias) - all of them, or only those on a net (or several) and/or layer, and wholly inside rect_mm [x0, y0, x1, y1]."""
    b = load(board_path)
    nets, lid = None if net is None else {known_net(b, n) for n in ([net] if isinstance(net, str) else net)}, layer_id(b, layer) if layer else None
    inside = None
    if rect_mm is not None:
        x0, y0, x1, y1 = rect_mm
        inside = pcbnew.BOX2I(pt(min(x0, x1), min(y0, y1)), pcbnew.VECTOR2L(iu(abs(x1 - x0)), iu(abs(y1 - y0))))
    n = 0
    for t in list(b.GetTracks()):
        if isinstance(t, pcbnew.PCB_VIA) and not include_vias:
            continue
        if nets is not None and t.GetNetname() not in nets:
            continue
        if lid is not None and not isinstance(t, pcbnew.PCB_VIA) and t.GetLayer() != lid:
            continue
        if inside is not None and not inside.Contains(t.GetBoundingBox()):
            continue
        b.Delete(t)
        n += 1
    save(b, board_path)
    return f"Deleted {n} tracks/vias"


def _thermal_vias(b, net: str) -> list:
    """The through pads of net that sit in a surface pad of the same number: they are there to lead heat into the planes, and
    nobody solders them by hand, which is what a pour's thermal spokes are for."""
    out = []
    for f in b.GetFootprints():
        pads = [p for p in f.Pads() if p.GetNetname() == net]
        flat = [p for p in pads if p.GetAttribute() == pcbnew.PAD_ATTRIB_SMD]
        out += [p for p in pads if p.GetAttribute() == pcbnew.PAD_ATTRIB_PTH and any(
            q.GetNumber() == p.GetNumber() and q.HitTest(p.GetPosition()) for q in flat)]
    return out


@mcp.tool()
def add_zone(board_path: str, net: str, layer: str = "B.Cu", polygon_mm: list[list[float]] | None = None,
             clearance_mm: float | None = None, min_width_mm: float | None = None, priority: int = 0,
             fill: bool = True) -> dict:
    """Add a copper pour (e.g. a GND plane). polygon_mm defaults to the board outline's bounding box.
    clearance_mm, min_width_mm: 0.3 and 0.25 on an outer layer; on an inner one, where nothing is soldered, the default
    net class's clearance and at most its track width, so that a plane isn't cut to pieces between the vias of a fine chip.
    A chip's thermal vias (through pads under its exposed pad) join the net's pours solidly, not by thermal
    spokes, unless the footprint says otherwise. Fills all zones afterwards when fill=True."""
    b = load(board_path)
    cls = b.GetDesignSettings().m_NetSettings.GetDefaultNetclass()
    inner = b.GetCopperLayerCount() > 2 and layer_id(b, layer) not in (pcbnew.F_Cu, pcbnew.B_Cu)
    if clearance_mm is None:
        clearance_mm = min(0.3, mm(cls.GetClearance())) if inner else 0.3
    if min_width_mm is None:
        min_width_mm = min(0.25, mm(cls.GetTrackWidth())) if inner else 0.25
    if polygon_mm is None:
        bb = b.GetBoardEdgesBoundingBox()
        if bb.GetWidth() == 0:
            raise ValueError("No board outline; pass polygon_mm or call set_board_outline first")
        x0, y0, x1, y1 = mm(bb.GetX()), mm(bb.GetY()), mm(bb.GetRight()), mm(bb.GetBottom())
        polygon_mm = [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]
    if len(polygon_mm) < 3:
        raise ValueError(f"A zone needs at least 3 corners, got {len(polygon_mm)}")
    z = pcbnew.ZONE(b)
    z.SetLayer(layer_id(b, layer))
    z.SetNet(get_or_create_net(b, net))
    z.SetLocalClearance(iu(clearance_mm))
    z.SetMinThickness(iu(min_width_mm))
    z.SetAssignedPriority(priority)
    z.SetPadConnection(pcbnew.ZONE_CONNECTION_THERMAL)
    ol = z.Outline()
    ol.NewOutline()
    for x, y in polygon_mm:
        ol.Append(iu(x), iu(y))
    b.Add(z)
    for p in _thermal_vias(b, net):
        if p.GetLocalZoneConnection() == pcbnew.ZONE_CONNECTION_INHERITED:
            p.SetLocalZoneConnection(pcbnew.ZONE_CONNECTION_FULL)
    save(b, board_path)
    if fill:
        _fill(board_path)
    return {"net": net, "layer": layer, "corners": len(polygon_mm), "clearance_mm": clearance_mm, "min_width_mm": min_width_mm,
            "filled": fill}


@mcp.tool()
def fill_zones(board_path: str) -> str:
    """Refill every copper zone (do this after moving parts or tracks)."""
    return _fill(board_path)


def _fill(board_path: str) -> str:
    """Fill zones in a child process: pcbnew's ZONE_FILLER can crash the interpreter (seen by
    mixelpixx/KiCAD-MCP-Server), which would take the whole MCP server down with it."""
    check_not_open(board_path)
    if not Path(board_path).is_file():                  # on Windows KiCad may wait for ever over a name like "Device:"
        raise FileNotFoundError(f"No board at {board_path}")
    worker = Path(__file__).parents[1] / "kicad" / "_fill_worker.py"
    r = subprocess.run([sys.executable, str(worker), str(board_path)], capture_output=True, text=True,
                       stdin=subprocess.DEVNULL, timeout=600)
    last = [l for l in r.stdout.splitlines() if l.startswith("FILLED ")]
    if r.returncode != 0 or not last:
        raise RuntimeError(f"Zone fill failed (exit {r.returncode}): {(r.stderr or r.stdout)[-800:]}")
    return f"Filled {last[-1].split()[1]} zones"


@mcp.tool()
def set_copper_layers(board_path: str, count: int) -> str:
    """Set the number of copper layers (2, 4, 6, ...)."""
    if count < 2 or count % 2:
        raise ValueError("count must be an even number >= 2")
    b = load(board_path)
    b.SetCopperLayerCount(count)
    save(b, board_path)
    return f"Board now has {count} copper layers"
