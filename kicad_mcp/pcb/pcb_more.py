"""PCB-layout tools that fill the gaps left against the two MIT reference servers.

Feature list (and some behaviour) after mixelpixx/KiCAD-MCP-Server (MIT): python/commands/board.py
(get_board_origin, get_board_extents, get_layer_list, add_layer, update_graphic, clear_board_outline),
python/commands/component.py (find_component, get_component_properties, get_component_geometry,
set_footprint_type, move_footprint_text, get_ratsnest, check_courtyard_overlaps with virtual
positions), python/commands/routing.py (query_traces, modify_trace, delete_trace, copy_routing_pattern,
set_net_color), python/commands/net_copper.py (summarize_net_copper), python/commands/design_rules.py
(set_layer_constraints, set_voltage_clearance_rules - the working-voltage rule
max(|maxA - minB|, |maxB - minA|) - check_clearance, audit_via_nets, get_drc_violations),
python/kicad_interface.py (edit_footprint_pad); copper-kicad-mcp (MIT): src/copper_kicad/tools/pcb_tools.py
(pcb_edit set_field / lock, pcb_read widths). The code here is written for pcbnew 10 and this server's
conventions; nothing is copied verbatim.

Also: layer rename / type / enable, pad edits on the board, footprint attributes and fields, zone and
text edits, text boxes, tables and reference images (tables and images are spliced into the file as
s-expressions because pcbnew's Python API cannot build table cells or load bitmaps), DRC exclusions
(KiCad matches an exclusion by a marker position the DRC report does not give; candidate keys are
tried and verified with kicad-cli), and finding tracks that short other nets.
"""
from __future__ import annotations

import base64
import json
import math
import os
import re
import shutil
import tempfile
import uuid as _uuidmod
from collections import Counter, defaultdict
from pathlib import Path

import pcbnew

from .. import app
from ..kicad.files import write_bytes
from .courtyard import courtyard_poly as _courtyard, virtual_courtyard as _virtual_courtyard
from ..answer import first
from ..checks.cli_tools import picked, violation_row
from ..app import (check_not_open, cli, find_fp, find_pad, forget, iu, fp_info, known_net, layer_id, load, mcp, mm, pt,
                  save)

_KEEP: list = []  # pcbnew objects detached from the board: kept alive so Python never frees them


# ----------------------------------------------------------------------------- small helpers
def _u(item) -> str:
    return item.m_Uuid.AsString()


def _box(bb) -> list[float]:
    return [mm(bb.GetLeft()), mm(bb.GetTop()), mm(bb.GetRight()), mm(bb.GetBottom())]


def _union(boxes):
    boxes = [b for b in boxes if b]
    if not boxes:
        return None
    return [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)]


def _num(v, what: str, lo: float, hi: float) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise TypeError(f"{what} must be a number, got {v!r}")
    v = float(v)
    if not math.isfinite(v) or not (lo <= v <= hi):
        raise ValueError(f"{what} {v!r} is out of range [{lo:g}, {hi:g}]")
    return v


def _xy(v, what: str) -> tuple[float, float]:
    if not isinstance(v, (list, tuple)) or len(v) != 2:
        raise ValueError(f"{what} must be [x, y] in mm, got {v!r}")
    return _num(v[0], f"{what} x", -app.MAX_MM, app.MAX_MM), _num(v[1], f"{what} y", -app.MAX_MM, app.MAX_MM)


def _rect(v, what="rect_mm") -> tuple[float, float, float, float]:
    if not isinstance(v, (list, tuple)) or len(v) != 4:
        raise ValueError(f"{what} must be [x0, y0, x1, y1] in mm, got {v!r}")
    x0, y0, x1, y1 = (_num(c, what, -app.MAX_MM, app.MAX_MM) for c in v)
    return min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)


def _str(v, what: str) -> str:
    if not isinstance(v, str):
        raise TypeError(f"{what} must be a string, got {v!r}")
    return v


def _in_batch(board_path) -> bool:
    return app._BATCH["key"] == app._ckey(Path(board_path))


# KiCad's file (canonical) layer names, from the display names LayerName() gives
_CANON = {v: k for k, v in {"F.SilkS": "F.Silkscreen", "B.SilkS": "B.Silkscreen", "F.Adhes": "F.Adhesive",
                            "B.Adhes": "B.Adhesive", "F.CrtYd": "F.Courtyard", "B.CrtYd": "B.Courtyard",
                            "Dwgs.User": "User.Drawings", "Cmts.User": "User.Comments", "Eco1.User": "User.Eco1",
                            "Eco2.User": "User.Eco2"}.items()}


def _canon(lid: int) -> str:
    """The name KiCad writes in the .kicad_pcb for a layer id (F.SilkS, not F.Silkscreen)."""
    n = pcbnew.LayerName(lid)
    return _CANON.get(n, n)


def _layer(b, name) -> int:
    return layer_id(b, _str(name, "layer"))


def _copper_ids(b) -> list[int]:
    return list(pcbnew.LSET.AllCuMask(b.GetCopperLayerCount()).CuStack())


_USER_IDS = [getattr(pcbnew, f"User_{i}") for i in range(1, 46) if hasattr(pcbnew, f"User_{i}")]


def _poly_rings(ps) -> list[list[tuple[float, float]]]:
    """SHAPE_POLY_SET -> outer rings in mm."""
    out = []
    for i in range(ps.OutlineCount()):
        o = ps.Outline(i)
        out.append([(o.CPoint(k).x / 1e6, o.CPoint(k).y / 1e6) for k in range(o.PointCount())])
    return out


def _item_poly(item, lid):
    ps = pcbnew.SHAPE_POLY_SET()
    try:
        item.TransformShapeToPolygon(ps, lid, 0, pcbnew.FromMM(0.002), pcbnew.ERROR_INSIDE)
    except Exception:
        bb = item.GetBoundingBox()
        ps.NewOutline()
        for x, y in ((bb.GetLeft(), bb.GetTop()), (bb.GetRight(), bb.GetTop()), (bb.GetRight(), bb.GetBottom()),
                     (bb.GetLeft(), bb.GetBottom())):
            ps.Append(int(x), int(y))
    return ps


# ----------------------------------------------------------------------------- 2D geometry (mm, pure Python)
def _pt_seg(p, a, b):
    ax, ay = a
    dx, dy = b[0] - ax, b[1] - ay
    L = dx * dx + dy * dy
    t = 0.0 if L == 0 else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / L))
    c = (ax + t * dx, ay + t * dy)
    return math.dist(p, c), c


def _seg_x(a, b, c, d):
    """Intersection point of segments ab and cd, or None."""
    r = (b[0] - a[0], b[1] - a[1])
    s = (d[0] - c[0], d[1] - c[1])
    den = r[0] * s[1] - r[1] * s[0]
    if abs(den) < 1e-15:
        return None
    t = ((c[0] - a[0]) * s[1] - (c[1] - a[1]) * s[0]) / den
    u = ((c[0] - a[0]) * r[1] - (c[1] - a[1]) * r[0]) / den
    if -1e-12 <= t <= 1 + 1e-12 and -1e-12 <= u <= 1 + 1e-12:
        return (a[0] + t * r[0], a[1] + t * r[1])
    return None


def _seg_seg(a, b, c, d):
    """(distance, closest point on ab, closest point on cd)."""
    x = _seg_x(a, b, c, d)
    if x:
        return 0.0, x, x
    best = None
    for p, (q0, q1), first in ((a, (c, d), True), (b, (c, d), True), (c, (a, b), False), (d, (a, b), False)):
        dist, cp = _pt_seg(p, q0, q1)
        if best is None or dist < best[0]:
            best = (dist, p, cp) if first else (dist, cp, p)
    return best


def _inside(p, ring) -> bool:
    x, y = p
    hit = False
    n = len(ring)
    for i in range(n):
        x0, y0 = ring[i]
        x1, y1 = ring[(i + 1) % n]
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
            hit = not hit
    return hit


def _edges(ring):
    return [(ring[i], ring[(i + 1) % len(ring)]) for i in range(len(ring))]


def _ring_ring(P, Q):
    """(distance, point on P, point on Q) between two filled polygons; 0 when they overlap."""
    if P and Q:
        if _inside(P[0], Q):
            return 0.0, P[0], P[0]
        if _inside(Q[0], P):
            return 0.0, Q[0], Q[0]
    best = (math.inf, None, None)
    for a, b in _edges(P):
        for c, d in _edges(Q):
            r = _seg_seg(a, b, c, d)
            if r[0] < best[0]:
                best = r
                if r[0] == 0:
                    return best
    return best


def _rings_rings(Ps, Qs):
    best = (math.inf, None, None)
    for P in Ps:
        for Q in Qs:
            r = _ring_ring(P, Q)
            if r[0] < best[0]:
                best = r
    return best


def _arc_points(t, n=16):
    """Polyline of a PCB_ARC in mm."""
    s, m, e = t.GetStart(), t.GetMid(), t.GetEnd()
    (ax, ay), (bx, by), (cx, cy) = (s.x / 1e6, s.y / 1e6), (m.x / 1e6, m.y / 1e6), (e.x / 1e6, e.y / 1e6)
    d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-12:
        return [(ax, ay), (cx, cy)]
    ux = ((ax * ax + ay * ay) * (by - cy) + (bx * bx + by * by) * (cy - ay) + (cx * cx + cy * cy) * (ay - by)) / d
    uy = ((ax * ax + ay * ay) * (cx - bx) + (bx * bx + by * by) * (ax - cx) + (cx * cx + cy * cy) * (bx - ax)) / d
    r = math.dist((ux, uy), (ax, ay))
    a0, a1, am = (math.atan2(p[1] - uy, p[0] - ux) for p in ((ax, ay), (cx, cy), (bx, by)))

    def norm(v):
        return v % (2 * math.pi)
    sweep = norm(a1 - a0)
    if norm(am - a0) > sweep:  # the mid point is on the other way round
        sweep -= 2 * math.pi
    return [(ux + r * math.cos(a0 + sweep * k / n), uy + r * math.sin(a0 + sweep * k / n)) for k in range(n + 1)]


def _track_pts(t):
    if isinstance(t, pcbnew.PCB_ARC):
        return _arc_points(t)
    s, e = t.GetStart(), t.GetEnd()
    return [(s.x / 1e6, s.y / 1e6), (e.x / 1e6, e.y / 1e6)]


# ============================================================================= layers / board
_CU_TYPES = {"signal": pcbnew.LT_SIGNAL, "power": pcbnew.LT_POWER, "mixed": pcbnew.LT_MIXED, "jumper": pcbnew.LT_JUMPER}
_USER_TYPES = {"auxiliary": pcbnew.LT_AUX, "front": pcbnew.LT_FRONT, "back": pcbnew.LT_BACK}
_TYPE_NAMES = {v: k for k, v in {**_CU_TYPES, **_USER_TYPES}.items()}


def _layer_items(b, lid) -> int:
    n = sum(1 for d in b.GetDrawings() if d.IsOnLayer(lid))
    n += sum(1 for t in b.GetTracks() if t.IsOnLayer(lid))
    n += sum(1 for z in b.Zones() if z.GetLayerSet().Contains(lid))
    for fp in b.GetFootprints():
        n += sum(1 for g in fp.GraphicalItems() if g.IsOnLayer(lid))
        n += sum(1 for f in fp.GetFields() if f.GetLayer() == lid)
        n += sum(1 for p in fp.Pads() if p.IsOnLayer(lid))
    return n


@mcp.tool()
def list_layers(board_path: str) -> list[dict]:
    """Enabled board layers: file name ('F.SilkS'), the user's name for it, kind (copper / technical /
    user), type (copper: signal / power / mixed / jumper; User.N: auxiliary / front / back) and how many
    items sit on it."""
    b = load(board_path)
    cu = set(_copper_ids(b))
    out = []
    for lid in b.GetEnabledLayers().Seq():
        kind = "copper" if lid in cu else "user" if lid in _USER_IDS else "technical"
        d = {"layer": _canon(lid), "name": b.GetLayerName(lid), "id": int(lid), "kind": kind,
             "items": _layer_items(b, lid)}
        if kind != "technical":
            d["type"] = _TYPE_NAMES.get(b.GetLayerType(lid), "user")
        out.append(d)
    return out


_NAME_OK = re.compile(r"^[^\"\\\x00-\x1f]{1,60}$")


@mcp.tool()
def configure_layers(board_path: str, enable: list[str] | None = None, disable: list[str] | None = None,
                     rename: dict[str, str] | None = None, types: dict[str, str] | None = None) -> list[dict]:
    """Layer setup (Board Setup > Board Editor Layers): enable technical or user layers (User.1 ...
    User.45, F.Adhes, ...), disable unused ones (refused while anything is on them), rename copper and
    User.N layers (rename={"User.1": "Assembly"}), set copper layer types (signal / power / mixed /
    jumper) or User.N types (auxiliary / front / back). The copper count is set_copper_layers' job.
    All checks run before anything changes. Returns list_layers."""
    b = load(board_path)
    enable, disable = list(enable or []), list(disable or [])
    rename, types = dict(rename or {}), dict(types or {})
    if not (enable or disable or rename or types):
        raise ValueError("Nothing to do: give enable, disable, rename or types")
    cu = set(_copper_ids(b))
    all_cu = set(pcbnew.LSET.AllCuMask().Seq())
    en = [_layer(b, n) for n in enable]
    dis = [_layer(b, n) for n in disable]
    for lid in en:
        if lid in all_cu:
            raise ValueError(f"{_canon(lid)} is a copper layer: use set_copper_layers")
    for lid in dis:
        if lid in all_cu or lid == pcbnew.Edge_Cuts:
            raise ValueError(f"{_canon(lid)} cannot be disabled")
        n = _layer_items(b, lid)
        if n:
            raise ValueError(f"{_canon(lid)} still holds {n} item(s); delete or move them first")
    if set(en) & set(dis):
        raise ValueError("A layer is both enabled and disabled")
    enabled_after = (set(b.GetEnabledLayers().Seq()) | set(en)) - set(dis)
    ren = {}
    for n, new in rename.items():
        lid = _layer(b, n)
        if lid not in cu and lid not in _USER_IDS:
            raise ValueError(f"Only copper and User.N layers can be renamed, not {_canon(lid)}")
        if lid not in enabled_after:
            raise ValueError(f"{_canon(lid)} is not enabled")
        if not isinstance(new, str) or not _NAME_OK.match(new) or new != new.strip():
            raise ValueError(f"Layer name {new!r}: 1-60 characters, no quotes, backslashes or control characters, "
                             "no leading/trailing spaces")
        for other in range(pcbnew.PCB_LAYER_ID_COUNT):
            if other == lid:
                continue
            names = {pcbnew.LayerName(other).lower(), _canon(other).lower()}
            if other in enabled_after:
                names.add(b.GetLayerName(other).lower())
            if new.lower() in names:
                raise ValueError(f"Layer name {new!r} is already used by {_canon(other)}")
        ren[lid] = new
    if len({v.lower() for v in ren.values()}) != len(ren):
        raise ValueError("Two layers would get the same name")
    typ = {}
    for n, t in types.items():
        lid = _layer(b, n)
        table = _CU_TYPES if lid in cu else _USER_TYPES if lid in _USER_IDS else None
        if table is None:
            raise ValueError(f"{_canon(lid)} has no type (only copper and User.N layers do)")
        if t not in table:
            raise ValueError(f"type for {_canon(lid)} must be one of {sorted(table)}, got {t!r}")
        typ[lid] = table[t]
    ls = b.GetEnabledLayers()
    for lid in en:
        ls.AddLayer(lid)
    for lid in dis:
        ls.RemoveLayer(lid)
    # SetEnabledLayers keeps the user-layer count in step itself. Do not call SetUserDefinedLayerCount:
    # it re-enables User.1..User.N in a row, which drops a gap layer like User.7 and revives disabled ones.
    b.SetEnabledLayers(ls)
    for lid, new in ren.items():
        b.SetLayerName(lid, new)
    for lid, t in typ.items():
        b.SetLayerType(lid, t)
    save(b, board_path)
    return list_layers(board_path)


@mcp.tool()
def get_board_origins(board_path: str) -> dict:
    """The drill/place (auxiliary) origin and the grid origin, in mm (set them with set_board_origin)."""
    ds = load(board_path).GetDesignSettings()
    a, g = ds.GetAuxOrigin(), ds.GetGridOrigin()
    return {"drill_mm": [mm(a.x), mm(a.y)], "grid_mm": [mm(g.x), mm(g.y)]}


@mcp.tool()
def board_extents(board_path: str) -> dict:
    """Bounding boxes [x0, y0, x1, y1] (mm) of everything on the board and of each kind: outline
    (Edge.Cuts), footprints, tracks/vias, zones, drawings. None for a kind the board has none of."""
    b = load(board_path)
    edges = [d for d in b.GetDrawings() if d.GetLayer() == pcbnew.Edge_Cuts]
    parts = {
        "outline_mm": _box(b.GetBoardEdgesBoundingBox()) if edges else None,
        "footprints_mm": _union([_box(f.GetBoundingBox(True, False)) for f in b.GetFootprints()]),
        "tracks_mm": _union([_box(t.GetBoundingBox()) for t in b.GetTracks()]),
        "zones_mm": _union([_box(z.GetBoundingBox()) for z in b.Zones()]),
        "drawings_mm": _union([_box(d.GetBoundingBox()) for d in b.GetDrawings()]),
    }
    allb = _union(list(parts.values()))
    if allb:
        allb = [round(v, 4) for v in allb]
    return {"all_mm": allb, **parts}


# ============================================================================= footprints
def _side(fp) -> str:
    return "bottom" if fp.IsFlipped() else "top"


def _re(pat, what):
    try:
        return re.compile(_str(pat, what), re.I)
    except re.error as e:
        raise ValueError(f"{what}: bad regular expression {pat!r}: {e}") from None


@mcp.tool()
def find_footprints(board_path: str, ref: str | None = None, value: str | None = None, footprint: str | None = None,
                    side: str | None = None, net: str | None = None, rect_mm: list[float] | None = None,
                    locked: bool | None = None) -> list[dict]:
    """Find footprints by any mix of: ref / value / footprint (case-insensitive regular expressions,
    e.g. ref='^C\\d+$', value='100n', footprint='0603'), side ('top'/'bottom'), net (has a pad on it),
    rect_mm [x0,y0,x1,y1] (position inside), locked. All given filters must match."""
    b = load(board_path)
    rr, rv, rf = (_re(p, w) if p is not None else None for p, w in ((ref, "ref"), (value, "value"), (footprint, "footprint")))
    if side not in (None, "top", "bottom"):
        raise ValueError("side must be 'top' or 'bottom'")
    box = _rect(rect_mm) if rect_mm is not None else None
    if net is not None and b.FindNet(_str(net, "net")) is None:
        raise KeyError(f"No net {net!r}")
    out = []
    for fp in b.GetFootprints():
        if rr and not rr.search(fp.GetReference()):
            continue
        if rv and not rv.search(fp.GetValue()):
            continue
        if rf and not rf.search(fp.GetFPIDAsString()):
            continue
        if side and _side(fp) != side:
            continue
        if net is not None and net not in {p.GetNetname() for p in fp.Pads()}:
            continue
        if locked is not None and fp.IsLocked() != bool(locked):
            continue
        if box:
            p = fp.GetPosition()
            if not (box[0] <= mm(p.x) <= box[2] and box[1] <= mm(p.y) <= box[3]):
                continue
        out.append(fp_info(fp))
    return out


def _mount(fp) -> str:
    a = fp.GetAttributes()
    return "smd" if a & pcbnew.FP_SMD else "through_hole" if a & pcbnew.FP_THROUGH_HOLE else "unspecified"


def _attrs(fp) -> dict:
    return {"mount": _mount(fp), "exclude_from_pos": fp.IsExcludedFromPosFiles(),
            "exclude_from_bom": fp.IsExcludedFromBOM(), "dnp": fp.IsDNP(), "board_only": fp.IsBoardOnly(),
            "allow_missing_courtyard": fp.AllowMissingCourtyard()}


def _field_info(b, f) -> dict:
    p = f.GetPosition()
    return {"name": f.GetName(), "value": f.GetText(), "visible": f.IsVisible(), "x_mm": mm(p.x), "y_mm": mm(p.y),
            "layer": _canon(f.GetLayer()), "size_mm": mm(f.GetTextSize().x),
            "rotation_deg": round(f.GetTextAngleDegrees() % 360, 3)}


@mcp.tool()
def footprint_properties(board_path: str, ref: str) -> dict:
    """Everything about one placed footprint: position, rotation, side, lock, attributes (mount type,
    excluded from pos / BOM, DNP, board-only), every field (value, visibility, position, layer, size),
    pads and their nets, 3D model count, group, and geometry bounding boxes (footprint, pads,
    courtyard, silkscreen, fab), all in mm."""
    b = load(board_path)
    fp = find_fp(b, _str(ref, "ref"))
    d = fp_info(fp)
    d["attributes"] = _attrs(fp)
    d["fields"] = [_field_info(b, f) for f in fp.GetFields()]
    d["pad_nets"] = [{"pad": p.GetNumber(), "net": p.GetNetname()} for p in fp.Pads()]
    d["models_3d"] = len(list(fp.Models()))
    g = fp.GetParentGroup()
    d["group"] = g.GetName() if g else None

    def layer_box(lids):
        return _union([_box(i.GetBoundingBox()) for i in fp.GraphicalItems() if i.GetLayer() in lids])
    cy = []
    for lid in (pcbnew.F_CrtYd, pcbnew.B_CrtYd):
        # The courtyard is the area its outline encloses (what courtyard DRC tests), so the box comes
        # from the polygon's vertices. SHAPE_POLY_SET.BBox() would pad it by the outline's stroke width,
        # which the cached chain still carries, and poke out past the footprint's own bounding box.
        pts = [p for ring in _poly_rings(_courtyard(fp, lid)) for p in ring]
        if pts:
            cy.append([round(min(x for x, _ in pts), 6), round(min(y for _, y in pts), 6),
                       round(max(x for x, _ in pts), 6), round(max(y for _, y in pts), 6)])
    d["geometry"] = {"footprint_bbox_mm": _box(fp.GetBoundingBox(False, False)),
                     "pads_bbox_mm": _union([_box(p.GetBoundingBox()) for p in fp.Pads()]),
                     "courtyard_bbox_mm": _union(cy),
                     "silkscreen_bbox_mm": layer_box({pcbnew.F_SilkS, pcbnew.B_SilkS}),
                     "fab_bbox_mm": layer_box({pcbnew.F_Fab, pcbnew.B_Fab})}
    return d


_BUILTIN_FIELDS = {"reference", "value", "footprint", "datasheet", "description"}


def _find_field(fp, name):
    low = name.lower()
    if low == "reference":
        return fp.Reference()
    if low == "value":
        return fp.Value()
    for f in fp.GetFields():
        if f.GetName() == name or (low in _BUILTIN_FIELDS and f.GetName().lower() == low):
            return f
    return None


@mcp.tool()
def set_footprint_field(board_path: str, ref: str, field: str, value: str | None = None,
                        visible: bool | None = None, remove: bool = False) -> dict:
    """Set, add or remove a footprint field on the board (LCSC, MPN, Manufacturer, any custom field;
    also Value, Reference, Datasheet, Description). A new field is placed on the fab layer at the
    footprint, hidden unless visible=True. remove=True deletes a custom field (built-in ones cannot be
    removed). Note sync_pcb_from_schematic may overwrite fields that also exist in the schematic."""
    b = load(board_path)
    fp = find_fp(b, _str(ref, "ref"))
    field = _str(field, "field")
    if not field.strip() or len(field) > 100 or any(c in field for c in "\n\r\t\"\\"):
        raise ValueError(f"Bad field name {field!r}")
    if value is not None:
        value = _str(value, "value")
        if len(value) > 10000:
            raise ValueError("value is too long")
    f = _find_field(fp, field)
    if remove:
        if field.lower() in _BUILTIN_FIELDS:
            raise ValueError(f"{field} is a built-in field and cannot be removed")
        if f is None:
            raise KeyError(f"{ref} has no field {field!r}")
        fp.Remove(f)
        _KEEP.append(f)
        save(b, board_path)
        return {"ref": ref, "removed": field}
    if value is None and visible is None:
        raise ValueError("Give value and/or visible (or remove=True)")
    low = field.lower()
    if low == "footprint" and value is not None:
        raise ValueError("Use replace_footprint to change the footprint")
    if low == "reference" and value is not None:
        if not value.strip() or any(c.isspace() for c in value):
            raise ValueError("A reference must be non-empty without spaces")
        if any(o.GetReference() == value for o in b.GetFootprints() if o is not fp):
            raise ValueError(f"Reference {value!r} is already used")
    if f is None:
        if value is None:
            raise KeyError(f"{ref} has no field {field!r}; give a value to create it")
        f = pcbnew.PCB_FIELD(fp, pcbnew.FIELD_T_USER, field)
        f.SetText(value)
        f.SetLayer(pcbnew.B_Fab if fp.IsFlipped() else pcbnew.F_Fab)
        f.SetPosition(fp.GetPosition())
        f.SetVisible(bool(visible))
        fp.Add(f)
    else:
        if value is not None:
            if low == "reference":
                fp.SetReference(value)
            elif low == "value":
                fp.SetValue(value)
            else:
                f.SetText(value)
        if visible is not None:
            f.SetVisible(bool(visible))
    save(b, board_path)
    return _field_info(b, _find_field(fp, field))


@mcp.tool()
def move_footprint_text(board_path: str, ref: str, field: str = "Reference", x_mm: float | None = None,
                        y_mm: float | None = None, relative: bool = False, rotation_deg: float | None = None,
                        layer: str | None = None, size_mm: float | None = None, thickness_mm: float | None = None,
                        visible: bool | None = None) -> dict:
    """Move / restyle one footprint text (Reference, Value or a custom field) without moving the
    footprint: position (absolute mm, or an offset from the footprint centre with relative=True),
    rotation (degrees, on the board), layer, text size and stroke thickness, visibility."""
    b = load(board_path)
    fp = find_fp(b, _str(ref, "ref"))
    f = _find_field(fp, _str(field, "field"))
    if f is None:
        raise KeyError(f"{ref} has no field {field!r}")
    if (x_mm is None) != (y_mm is None):
        raise ValueError("Give both x_mm and y_mm")
    if x_mm is not None:
        x, y = _xy([x_mm, y_mm], "position")
        if relative:
            pos = fp.GetPosition()
            x, y = mm(pos.x) + x, mm(pos.y) + y
        p = pt(x, y)
    rot = _num(rotation_deg, "rotation_deg", -3600, 3600) if rotation_deg is not None else None
    lid = _layer(b, layer) if layer is not None else None
    if lid is not None and lid in set(pcbnew.LSET.AllCuMask().Seq()) | {pcbnew.Edge_Cuts}:
        raise ValueError("Footprint text belongs on a silkscreen, fab or user layer")
    size = _num(size_mm, "size_mm", 0.05, 50) if size_mm is not None else None
    th = _num(thickness_mm, "thickness_mm", 0.01, 10) if thickness_mm is not None else None
    if x_mm is not None:
        f.SetPosition(p)
    if rot is not None:
        f.SetTextAngleDegrees(rot % 360)
    if lid is not None:
        f.SetLayer(lid)
    if size is not None:
        f.SetTextSize(pcbnew.VECTOR2I(iu(size), iu(size)))
    if th is not None:
        f.SetTextThickness(iu(th))
    if visible is not None:
        f.SetVisible(bool(visible))
    save(b, board_path)
    return _field_info(b, f)


_MOUNT = {"smd": pcbnew.FP_SMD, "through_hole": pcbnew.FP_THROUGH_HOLE, "unspecified": 0}


@mcp.tool()
def set_footprint_attributes(board_path: str, refs: list[str], mount: str | None = None,
                             exclude_from_pos: bool | None = None, exclude_from_bom: bool | None = None,
                             dnp: bool | None = None, board_only: bool | None = None,
                             allow_missing_courtyard: bool | None = None) -> list[dict]:
    """Footprint attributes on one or more parts: mount type ('smd' / 'through_hole' / 'unspecified',
    which decides what goes into the pick-and-place file), exclude from position files, exclude from
    BOM, do-not-populate, board-only (not in schematic), allow a missing courtyard. Only the given
    attributes change."""
    b = load(board_path)
    if not isinstance(refs, list) or not refs:
        raise ValueError("refs must be a non-empty list of references")
    fps = [find_fp(b, _str(r, "ref")) for r in refs]
    if mount is not None and mount not in _MOUNT:
        raise ValueError(f"mount must be one of {sorted(_MOUNT)}")
    flags = {"exclude_from_pos": exclude_from_pos, "exclude_from_bom": exclude_from_bom, "dnp": dnp,
             "board_only": board_only, "allow_missing_courtyard": allow_missing_courtyard}
    if mount is None and all(v is None for v in flags.values()):
        raise ValueError("Nothing to change")
    for fp in fps:
        if mount is not None:
            fp.SetAttributes((fp.GetAttributes() & ~(pcbnew.FP_SMD | pcbnew.FP_THROUGH_HOLE)) | _MOUNT[mount])
        for k, v in flags.items():
            if v is None:
                continue
            {"exclude_from_pos": fp.SetExcludedFromPosFiles, "exclude_from_bom": fp.SetExcludedFromBOM,
             "dnp": fp.SetDNP, "board_only": fp.SetBoardOnly,
             "allow_missing_courtyard": fp.SetAllowMissingCourtyard}[k](bool(v))
    save(b, board_path)
    return [{"ref": fp.GetReference(), **_attrs(fp)} for fp in fps]


# ============================================================================= pads
_PAD_SHAPES = {"circle": pcbnew.PAD_SHAPE_CIRCLE, "rect": pcbnew.PAD_SHAPE_RECTANGLE, "oval": pcbnew.PAD_SHAPE_OVAL,
               "roundrect": pcbnew.PAD_SHAPE_ROUNDRECT}
_PAD_SHAPE_NAMES = {v: k for k, v in _PAD_SHAPES.items()}
_ZONE_CONN = {"inherit": pcbnew.ZONE_CONNECTION_INHERITED, "none": pcbnew.ZONE_CONNECTION_NONE,
              "thermal": pcbnew.ZONE_CONNECTION_THERMAL, "solid": pcbnew.ZONE_CONNECTION_FULL,
              "tht_thermal": pcbnew.ZONE_CONNECTION_THT_THERMAL}


def _pad_layers(pad) -> list[int]:
    try:
        if pad.Padstack().Mode() != pcbnew.PADSTACK.MODE_NORMAL:
            return [l for l in pad.GetLayerSet().CuStack()] or [pcbnew.F_Cu]
    except Exception:
        pass
    return [pcbnew.F_Cu]


def _plan_pad_edit(pad, size_mm=None, shape=None, drill_mm=None, roundrect_ratio=None, clearance_mm=None,
                   mask_margin_mm=None, paste_margin_mm=None, zone_connection=None, thermal_gap_mm=None,
                   thermal_spoke_mm=None, at_mm=None):
    """Validate an edit against one pad; return a function that applies it (nothing changes before)."""
    acts = []
    cur = pad.GetSize(pcbnew.F_Cu)
    w, h = cur.x / 1e6, cur.y / 1e6
    if size_mm is not None:
        if not isinstance(size_mm, (list, tuple)) or len(size_mm) not in (1, 2):
            raise ValueError("size_mm must be [w, h] (or [d] for a circle)")
        w = _num(size_mm[0], "pad width", 0.01, 100)
        h = _num(size_mm[-1], "pad height", 0.01, 100)
    if shape is not None:
        if shape not in _PAD_SHAPES:
            raise ValueError(f"shape must be one of {sorted(_PAD_SHAPES)}")
    final_shape = shape or _PAD_SHAPE_NAMES.get(pad.GetShape(pcbnew.F_Cu))
    if final_shape == "circle":
        h = w
    if size_mm is not None or shape is not None:
        layers = _pad_layers(pad)
        acts.append(lambda: [pad.SetSize(l, pcbnew.VECTOR2I(iu(w), iu(h))) for l in layers])
        if shape is not None:
            acts.append(lambda: [pad.SetShape(l, _PAD_SHAPES[shape]) for l in layers])
    if roundrect_ratio is not None:
        r = _num(roundrect_ratio, "roundrect_ratio", 0, 0.5)
        acts.append(lambda: [pad.SetRoundRectRadiusRatio(l, r) for l in _pad_layers(pad)])
    attrib = pad.GetAttribute()
    if drill_mm is not None:
        if attrib not in (pcbnew.PAD_ATTRIB_PTH, pcbnew.PAD_ATTRIB_NPTH):
            raise ValueError(f"Pad {pad.GetNumber()} is a surface-mount pad and has no hole")
        dv = list(drill_mm) if isinstance(drill_mm, (list, tuple)) else [drill_mm]
        if len(dv) not in (1, 2):
            raise ValueError("drill_mm must be a number or [w, h] for a slot")
        dw = _num(dv[0], "drill", 0.05, 50)
        dh = _num(dv[-1], "drill", 0.05, 50)
    else:
        ds = pad.GetDrillSize()
        dw, dh = ds.x / 1e6, ds.y / 1e6
    if attrib == pcbnew.PAD_ATTRIB_PTH and (dw >= w or dh >= h):
        raise ValueError(f"Pad {pad.GetNumber()}: drill {dw:g}x{dh:g} mm leaves no copper ring on a {w:g}x{h:g} mm pad")
    if attrib == pcbnew.PAD_ATTRIB_NPTH and (dw > w + 1e-9 or dh > h + 1e-9):
        raise ValueError(f"Pad {pad.GetNumber()}: hole bigger than the pad")
    if drill_mm is not None:
        acts.append(lambda: (pad.SetDrillShape(pcbnew.PAD_DRILL_SHAPE_CIRCLE if abs(dw - dh) < 1e-9
                                               else pcbnew.PAD_DRILL_SHAPE_OBLONG),
                             pad.SetDrillSize(pcbnew.VECTOR2I(iu(dw), iu(dh)))))
    if clearance_mm is not None:
        c = _num(clearance_mm, "clearance_mm", 0, 10)
        acts.append(lambda: pad.SetLocalClearance(iu(c) if c > 0 else None))
    if mask_margin_mm is not None:
        m = _num(mask_margin_mm, "mask_margin_mm", -5, 5)
        acts.append(lambda: pad.SetLocalSolderMaskMargin(iu(m)))
    if paste_margin_mm is not None:
        pm = _num(paste_margin_mm, "paste_margin_mm", -5, 5)
        acts.append(lambda: pad.SetLocalSolderPasteMargin(iu(pm)))
    if zone_connection is not None:
        if zone_connection not in _ZONE_CONN:
            raise ValueError(f"zone_connection must be one of {sorted(_ZONE_CONN)}")
        acts.append(lambda: pad.SetLocalZoneConnection(_ZONE_CONN[zone_connection]))
    if thermal_gap_mm is not None:
        g = _num(thermal_gap_mm, "thermal_gap_mm", 0.01, 10)
        acts.append(lambda: pad.SetThermalGap(iu(g)))  # the optional<int> setter rejects a plain int
    if thermal_spoke_mm is not None:
        s = _num(thermal_spoke_mm, "thermal_spoke_mm", 0.01, 10)
        acts.append(lambda: pad.SetLocalThermalSpokeWidthOverride(iu(s)))
    if at_mm is not None:
        x, y = _xy(at_mm, "at_mm")
        acts.append(lambda: pad.SetPosition(pt(x, y)))
    if not acts:
        raise ValueError("Nothing to change: give size_mm, shape, drill_mm, roundrect_ratio, clearance_mm, "
                         "mask_margin_mm, paste_margin_mm, zone_connection or thermal settings")

    def apply():
        for a in acts:
            a()
    return apply


def _pad_info(pad) -> dict:
    s, d, p = pad.GetSize(pcbnew.F_Cu), pad.GetDrillSize(), pad.GetPosition()
    cl = pad.GetLocalClearance()
    return {"size_mm": [mm(s.x), mm(s.y)], "shape": _PAD_SHAPE_NAMES.get(pad.GetShape(pcbnew.F_Cu), "other"),
            "drill_mm": [mm(d.x), mm(d.y)] if d.x else None, "at_mm": [mm(p.x), mm(p.y)],
            "clearance_mm": mm(cl) if cl is not None else None}


@mcp.tool()
def edit_pad(board_path: str, pads: list[str], size_mm: list[float] | None = None, shape: str | None = None,
             drill_mm: float | list[float] | None = None, roundrect_ratio: float | None = None,
             clearance_mm: float | None = None, mask_margin_mm: float | None = None,
             paste_margin_mm: float | None = None, zone_connection: str | None = None,
             thermal_gap_mm: float | None = None, thermal_spoke_mm: float | None = None) -> list[dict]:
    """Edit pads of placed footprints ('R1.1', or 'U1.*' for every pad of U1; 'U1.9' is every pad
    numbered 9, such as an exposed pad and its thermal via pads): size [w, h] mm,
    shape (circle / rect / oval / roundrect), drill (mm, or [w, h] for a slot; through-hole pads only),
    roundrect corner ratio (0-0.5), local clearance (0 = inherit), solder mask / paste margins,
    zone connection (inherit / solid / thermal / none / tht_thermal), thermal gap and spoke width.
    Every pad is checked first; a refused edit changes nothing."""
    b = load(board_path)
    if not isinstance(pads, list) or not pads:
        raise ValueError("pads must be a non-empty list like ['R1.1', 'U1.*']")
    targets = []
    for p in pads:
        p = _str(p, "pad")
        if p.endswith(".*"):
            targets += list(find_fp(b, p[:-2]).Pads())
        else:  # every pad with that number: an exposed pad is often several (the pad and its via pads)
            first = find_pad(b, p)
            targets += [q for q in first.GetParentFootprint().Pads() if q.GetNumber() == first.GetNumber()]
    plans = [_plan_pad_edit(t, size_mm, shape, drill_mm, roundrect_ratio, clearance_mm, mask_margin_mm,
                            paste_margin_mm, zone_connection, thermal_gap_mm, thermal_spoke_mm) for t in targets]
    for apply in plans:
        apply()
    save(b, board_path)
    return [{"pad": f"{t.GetParentFootprint().GetReference()}.{t.GetNumber()}", **_pad_info(t)} for t in targets]


def _lib_file(footprint_file) -> Path:
    # edit_library_pad hands its own Path back in (via _lib_pad), and Python callers pass Paths too
    p = Path(footprint_file if isinstance(footprint_file, os.PathLike) else _str(footprint_file, "footprint_file"))
    if p.suffix != ".kicad_mod" or p.parent.suffix != ".pretty":
        raise ValueError("footprint_file must be a .kicad_mod inside a .pretty library folder")
    if not p.is_file():
        raise FileNotFoundError(f"No footprint file {p}. A part on a board carries its footprint with it: get.footprint_properties and get.pads read it there")
    return p


def _lib_pad(footprint_file, number) -> dict:
    p = _lib_file(footprint_file)
    fp = pcbnew.FootprintLoad(str(p.parent), p.stem)
    for pad in fp.Pads():
        if pad.GetNumber() == str(number):
            return _pad_info(pad)
    raise KeyError(f"{p.stem} has no pad {number!r}")


def _resolve_lib_fp(footprint, project) -> Path:
    """A .kicad_mod path, or 'Lib:Name' in one of the project's own footprint libraries. KiCad's
    stock libraries are never edited (copy the part into a project library first)."""
    if isinstance(footprint, os.PathLike) or (isinstance(footprint, str) and footprint.endswith(".kicad_mod")):
        p = _lib_file(footprint)
    else:
        ref = _str(footprint, "footprint")
        if ":" not in ref:
            raise ValueError(f"footprint must be a .kicad_mod path or 'Library:Name', got {ref!r}")
        if project is None:
            raise ValueError("footprint 'Library:Name' needs project (the library must be in the project's fp-lib-table)")
        from ..sch.sch_project_more import _item_name, _project_lib
        lib, name = ref.split(":", 1)
        _, d = _project_lib(project, "fp", lib)
        p = _lib_file(d / f"{_item_name(name, 'footprint name')}.kicad_mod")
    from ..app import FOOTPRINT_DIR
    try:
        stock = p.resolve().is_relative_to(Path(FOOTPRINT_DIR).resolve())
    except OSError:
        stock = False
    if stock:
        raise ValueError(f"{p.parent.name} is a KiCad stock library; copy the footprint into a project library "
                         "(copy_library_footprint) and edit that")
    return p


@mcp.tool()
def edit_library_pad(footprint: str, pad: str, project: str | None = None, size_mm: list[float] | None = None,
                     shape: str | None = None, drill_mm: float | list[float] | None = None,
                     at_mm: list[float] | None = None, x_mm: float | None = None, y_mm: float | None = None,
                     rotation_deg: float | None = None, roundrect_ratio: float | None = None,
                     clearance_mm: float | None = None, mask_margin_mm: float | None = None,
                     paste_margin_mm: float | None = None, zone_connection: str | None = None,
                     thermal_gap_mm: float | None = None, thermal_spoke_mm: float | None = None) -> dict:
    """Edit every pad numbered `pad` inside a library footprint without recreating it. footprint: a
    .kicad_mod file in a .pretty folder, or 'MyLib:Name' for a library in the project's fp-lib-table
    (give project). Size [w, h] mm, shape (rect / circle / oval / roundrect), drill (mm, or [w, h]
    for a slot; through-hole pads only), position at_mm [x, y] or x_mm / y_mm (relative to the
    footprint origin), rotation_deg, roundrect corner ratio, clearance, mask / paste margins, zone
    connection, thermal gap / spoke. Unset arguments keep their value; a refused edit changes
    nothing, and the file is put back if pcbnew can't read the result. KiCad's stock libraries are
    refused. Boards keep their copy until the footprint is replaced (replace_footprint)."""
    p = _resolve_lib_fp(footprint, project)
    check_not_open(p)
    fp = pcbnew.FootprintLoad(str(p.parent), p.stem)
    if fp is None:
        raise ValueError(f"KiCad cannot read {p}")
    targets = [q for q in fp.Pads() if q.GetNumber() == _str(pad, "pad")]
    if not targets:
        raise KeyError(f"{p.stem} has no pad {pad!r}; pads: {sorted({q.GetNumber() for q in fp.Pads()})}")
    if at_mm is not None and (x_mm is not None or y_mm is not None):
        raise ValueError("give at_mm or x_mm / y_mm, not both")
    rot = None if rotation_deg is None else _num(rotation_deg, "rotation_deg", -360, 360)
    plans = []
    for t in targets:
        at = at_mm
        if x_mm is not None or y_mm is not None:
            cur = t.GetPosition()
            at = [x_mm if x_mm is not None else mm(cur.x), y_mm if y_mm is not None else mm(cur.y)]
        if rot is not None and not any(v is not None for v in (size_mm, shape, drill_mm, at, roundrect_ratio,
                                                              clearance_mm, mask_margin_mm, paste_margin_mm,
                                                              zone_connection, thermal_gap_mm, thermal_spoke_mm)):
            plans.append(lambda: None)  # rotation only
        else:
            plans.append(_plan_pad_edit(t, size_mm, shape, drill_mm, roundrect_ratio, clearance_mm, mask_margin_mm,
                                        paste_margin_mm, zone_connection, thermal_gap_mm, thermal_spoke_mm, at))
    for apply in plans:
        apply()
    if rot is not None:
        for t in targets:
            t.SetOrientation(pcbnew.EDA_ANGLE(rot, pcbnew.DEGREES_T))
    old = p.read_bytes()
    fp.SetFPID(pcbnew.LIB_ID(p.parent.stem, p.stem))
    pcbnew.FootprintSave(str(p.parent), fp)
    try:
        if pcbnew.FootprintLoad(str(p.parent), p.stem) is None:
            raise RuntimeError(f"pcbnew cannot read {p} after the edit")
    except Exception:
        write_bytes(p, old)
        raise
    return {"file": str(p), "pad": pad, "pads_changed": len(targets), **_lib_pad(p, pad)}


# ============================================================================= nets / ratsnest
def _pad_name(p) -> str:
    return f"{p.GetParentFootprint().GetReference()}.{p.GetNumber()}"


def _clusters(b, net_code, pads):
    """Pads of one net grouped by copper connectivity (KiCad's own)."""
    c = b.GetConnectivity()
    ids = {_u(p): p for p in pads}
    seen, out = set(), []
    for p in pads:
        if _u(p) in seen:
            continue
        group = [p]
        seen.add(_u(p))
        for it in c.GetConnectedItems(p):
            k = _u(it)
            if k in ids and k not in seen:
                seen.add(k)
                group.append(ids[k])
        out.append(group)
    return out


def _mst_airwires(clusters):
    """Prim over clusters, edge = closest pad pair between them."""
    if len(clusters) < 2:
        return []
    pos = [[(p, (mm(p.GetPosition().x), mm(p.GetPosition().y))) for p in g] for g in clusters]

    def link(i, j):
        best = None
        for p, a in pos[i]:
            for q, bq in pos[j]:
                d = math.dist(a, bq)
                if best is None or d < best[0]:
                    best = (d, p, a, q, bq)
        return best
    inside = {0}
    best = {j: (link(0, j), 0) for j in range(1, len(pos))}
    out = []
    while best:
        j = min(best, key=lambda k: best[k][0][0])
        (d, p, a, q, bq), _ = best.pop(j)
        inside.add(j)
        out.append({"from": _pad_name(p), "to": _pad_name(q), "from_mm": list(a), "to_mm": list(bq),
                    "length_mm": round(math.dist(a, bq), 3)})
        for k in list(best):
            cand = link(j, k)
            if cand[0] < best[k][0][0]:
                best[k] = (cand, j)
    return out


def _net_pads(b):
    by = defaultdict(list)
    for fp in b.GetFootprints():
        for p in fp.Pads():
            if p.GetNetCode() > 0:
                by[p.GetNetCode()].append(p)
    return by


@mcp.tool()
def get_ratsnest(board_path: str, nets: list[str] | None = None, max_airwires: int = 500) -> dict:
    """The unrouted connections (ratsnest / airwires) from KiCad's copper connectivity, tracks, vias and
    filled zones included: per net, the pads still to join (a shortest spanning tree between the
    connected groups), with lengths. unrouted is KiCad's unconnected count; total_length_mm the
    airwire length still to route."""
    b = load(board_path)
    b.BuildConnectivity()
    want = None
    if nets is not None:
        if not isinstance(nets, list):
            raise TypeError("nets must be a list of net names")
        want = set()
        for n in nets:
            ni = b.FindNet(_str(n, "net"))
            if ni is None or not n:
                raise KeyError(f"No net {n!r}")
            want.add(ni.GetNetCode())
    by = _net_pads(b)
    airwires, per = [], {}
    for code, pads in sorted(by.items()):
        if want is not None and code not in want:
            continue
        aw = _mst_airwires(_clusters(b, code, pads))
        if aw:
            name = pads[0].GetNetname()
            per[name] = len(aw)
            for a in aw:
                a["net"] = name
            airwires += aw
    n = int(max(0, min(int(max_airwires), 100000)))
    return {"unrouted": len(airwires), "per_net": per, "total_length_mm": round(sum(a["length_mm"] for a in airwires), 3),
            "airwires": first(airwires, n), "truncated": len(airwires) > n}


@mcp.tool()
def net_info(board_path: str, net: str) -> dict:
    """One net's copper without listing every item: pads (with positions), track / arc / via / zone
    counts, routed length, length per width (check power widths), copper layers, bounding box,
    unrouted connections and a shape: empty, tracks_only, vias_only, zones_only or mixed."""
    b = load(board_path)
    ni = b.FindNet(_str(net, "net"))
    if ni is None or not net:
        raise KeyError(f"No net {net!r}. Use list_nets.")
    code = ni.GetNetCode()
    pads = [p for p in _net_pads(b).get(code, [])]
    tracks = [t for t in b.GetTracks() if t.GetNetCode() == code]
    vias = [t for t in tracks if isinstance(t, pcbnew.PCB_VIA)]
    segs = [t for t in tracks if not isinstance(t, pcbnew.PCB_VIA)]
    arcs = [t for t in segs if isinstance(t, pcbnew.PCB_ARC)]
    zones = [z for z in b.Zones() if not z.GetIsRuleArea() and z.GetNetCode() == code]
    widths = defaultdict(float)
    for t in segs:
        widths[f"{mm(t.GetWidth()):g}"] += t.GetLength() / 1e6
    layers = set()
    for t in segs:
        layers.add(t.GetLayer())
    for z in zones:
        layers |= set(z.GetLayerSet().CuStack())
    b.BuildConnectivity()
    unrouted = len(_mst_airwires(_clusters(b, code, pads))) if pads else 0
    nt, nv, nz = len(segs), len(vias), len(zones)
    shape = ("empty" if nt + nv + nz == 0 else "tracks_only" if nt and not nv and not nz else
             "vias_only" if nv and not nt and not nz else "zones_only" if nz and not nt and not nv else "mixed")
    try:
        nc = ni.GetNetClassName()
    except Exception:
        nc = None
    return {"net": net, "net_class": nc, "pads": [{"pad": _pad_name(p), "x_mm": mm(p.GetPosition().x),
                                                    "y_mm": mm(p.GetPosition().y)} for p in pads],
            "tracks": nt, "arcs": len(arcs), "vias": nv, "zones": nz,
            "track_length_mm": round(sum(t.GetLength() for t in segs) / 1e6, 4),
            "widths_mm": {k: round(v, 4) for k, v in widths.items()},
            "layers": [_canon(l) for l in sorted(layers)],
            "bbox_mm": _union([_box(i.GetBoundingBox()) for i in [*pads, *tracks, *zones]]),
            "unrouted": unrouted, "shape": shape}


# ============================================================================= tracks / vias
def _kind(t) -> str:
    return "via" if isinstance(t, pcbnew.PCB_VIA) else "arc" if isinstance(t, pcbnew.PCB_ARC) else "track"


_VIA_NAMES = {pcbnew.VIATYPE_THROUGH: "through", pcbnew.VIATYPE_BLIND: "blind", pcbnew.VIATYPE_BURIED: "buried", pcbnew.VIATYPE_MICROVIA: "microvia"}


def _titem(t) -> dict:
    d = {"uuid": _u(t), "kind": _kind(t), "net": t.GetNetname(), "locked": t.IsLocked()}
    if d["kind"] == "via":
        p = t.GetPosition()
        top, bot = t.TopLayer(), t.BottomLayer()
        try:
            dia = t.GetWidth(pcbnew.F_Cu)
        except TypeError:
            dia = t.GetWidth()
        d.update({"x_mm": mm(p.x), "y_mm": mm(p.y), "diameter_mm": mm(dia), "drill_mm": mm(t.GetDrillValue()),
                  "type": _VIA_NAMES.get(t.GetViaType(), "?"), "layers": [_canon(top), _canon(bot)]})
    else:
        s, e = t.GetStart(), t.GetEnd()
        d.update({"start_mm": [mm(s.x), mm(s.y)], "end_mm": [mm(e.x), mm(e.y)], "width_mm": mm(t.GetWidth()),
                  "layer": _canon(t.GetLayer()), "length_mm": round(t.GetLength() / 1e6, 4)})
        if d["kind"] == "arc":
            m = t.GetMid()
            d["mid_mm"] = [mm(m.x), mm(m.y)]
    return d


@mcp.tool()
def query_tracks(board_path: str, net: str | list[str] | None = None, layer: str | None = None,
                 rect_mm: list[float] | None = None, kind: str = "all", max_items: int = 1000) -> dict:
    """Tracks, arcs and vias with their uuids (for edit_tracks / delete_items / set_items_locked),
    filtered by net (or several), copper layer (a via matches every layer it spans), rectangle [x0,y0,x1,y1] mm
    (anything touching it) and kind ('all', 'track' = straight and arc, 'arc', 'via')."""
    b = load(board_path)
    if kind not in ("all", "track", "arc", "via"):
        raise ValueError("kind must be all, track, arc or via")
    lid = _layer(b, layer) if layer is not None else None
    box = _rect(rect_mm) if rect_mm is not None else None
    nets = None if net is None else {known_net(b, _str(n, "net")) for n in ([net] if isinstance(net, str) else net)}
    items = []
    for t in b.GetTracks():
        k = _kind(t)
        if kind == "via" and k != "via" or kind == "track" and k == "via" or kind == "arc" and k != "arc":
            continue
        if nets is not None and t.GetNetname() not in nets:
            continue
        if lid is not None and not t.IsOnLayer(lid):
            continue
        if box:
            x0, y0, x1, y1 = _box(t.GetBoundingBox())
            if x1 < box[0] or x0 > box[2] or y1 < box[1] or y0 > box[3]:
                continue
        items.append(_titem(t))
    n = max(0, min(int(max_items), 100000))
    return {"count": len(items), "items": first(items, n), "truncated": len(items) > n}


def _by_uuid(b, uuids, kinds=("tracks", "drawings", "zones", "footprints")):
    want = {}
    for u in uuids:
        u = _str(u, "uuid")
        want[u.lower()] = u
    found = {}
    pools = []
    if "tracks" in kinds:
        pools.append(b.GetTracks())
    if "drawings" in kinds:
        pools.append(b.GetDrawings())
    if "zones" in kinds:
        pools.append(b.Zones())
    if "footprints" in kinds:
        pools.append(b.GetFootprints())
    for pool in pools:
        for it in pool:
            k = _u(it).lower()
            if k in want:
                found[want[k]] = it
    missing = [u for u in want.values() if u not in found]
    if missing:
        raise KeyError(f"No board item with uuid {missing[:5]}")
    return [found[want[k]] for k in want]


@mcp.tool()
def edit_tracks(board_path: str, uuids: list[str] | None = None, width_mm: float | None = None, layer: str | None = None,
                net: str | None = None, start_mm: list[float] | None = None, end_mm: list[float] | None = None,
                via_diameter_mm: float | None = None, via_drill_mm: float | None = None, of_net: str | None = None,
                on_layer: str | None = None, thinner_than_mm: float | None = None) -> list[dict] | dict:
    """Change tracks / arcs / vias: width and copper layer of tracks, net of any of them, via diameter and drill; start_mm / end_mm
    move the ends of one straight track. Which ones: uuids (from query_tracks), or every one of_net, on_layer, thinner_than_mm
    (those given all hold; vias only when a via's size is what changes). Wider or moved tracks can clash: run_drc says."""
    b = load(board_path)
    chosen = [v for v in (of_net, on_layer, thinner_than_mm) if v is not None]
    if chosen and uuids is not None:
        raise ValueError("say which tracks by uuids, or by of_net / on_layer / thinner_than_mm, not both")
    if chosen:
        items = _tracks_that(b, of_net, on_layer, thinner_than_mm, via_diameter_mm is not None or via_drill_mm is not None)
        if not items:
            return {"changed": 0, "note": "no track is of that net, on that layer and that thin"}
    elif not isinstance(uuids, list) or not uuids:
        raise ValueError("say which tracks: uuids, a non-empty list (see query_tracks), or of_net, on_layer, thinner_than_mm")
    else:
        items = _by_uuid(b, uuids, ("tracks",))
    w = _num(width_mm, "width_mm", 0.01, 50) if width_mm is not None else None
    lid = None
    if layer is not None:
        lid = _layer(b, layer)
        if lid not in _copper_ids(b):
            raise ValueError(f"{layer} is not a copper layer of this board")
    ni = None
    if net is not None:
        ni = b.FindNet(_str(net, "net")) if net else b.FindNet("")
        if ni is None:
            raise KeyError(f"No net {net!r}")
    if (start_mm is not None or end_mm is not None) and (len(items) != 1 or _kind(items[0]) != "track"):
        raise ValueError("start_mm / end_mm move the ends of exactly one straight track")
    s = _xy(start_mm, "start_mm") if start_mm is not None else None
    e = _xy(end_mm, "end_mm") if end_mm is not None else None
    vd = _num(via_diameter_mm, "via_diameter_mm", 0.05, 20) if via_diameter_mm is not None else None
    vdr = _num(via_drill_mm, "via_drill_mm", 0.02, 20) if via_drill_mm is not None else None
    if all(v is None for v in (w, lid, ni, s, e, vd, vdr)):
        raise ValueError("Nothing to change")
    for t in items:
        if _kind(t) == "via":
            dia = mm(t.GetWidth(pcbnew.F_Cu)) if vd is None else vd
            dr = mm(t.GetDrillValue()) if vdr is None else vdr
            if dr >= dia:
                raise ValueError(f"via drill {dr} mm must be smaller than its diameter {dia} mm")
        elif s and e and s == e:
            raise ValueError("start and end are the same point")
    for t in items:
        if ni is not None:
            t.SetNet(ni)
        if _kind(t) == "via":
            if vd is not None:
                t.SetWidth(pcbnew.F_Cu, iu(vd))
            if vdr is not None:
                t.SetDrill(iu(vdr))
            continue
        if w is not None:
            t.SetWidth(iu(w))
        if lid is not None:
            t.SetLayer(lid)
        if s:
            t.SetStart(pt(*s))
        if e:
            t.SetEnd(pt(*e))
    save(b, board_path)
    return {"changed": len(items)} if chosen else [_titem(t) for t in items]


def _tracks_that(b, net, layer, thinner_than, vias: bool) -> list:
    """Every track (every via, when a via's size is what changes) of that net, on that layer, below that width."""
    if net is not None and b.FindNet(_str(net, "of_net")) is None:
        raise KeyError(f"No net {net!r}")
    lid = _layer(b, layer) if layer is not None else None
    lim = iu(_num(thinner_than, "thinner_than_mm", 0, 50)) if thinner_than is not None else None
    return [t for t in b.GetTracks() if (_kind(t) == "via") == vias and (net is None or t.GetNetname() == net)
            and (lid is None or t.IsOnLayer(lid)) and (lim is None or vias or t.GetWidth() < lim)]


@mcp.tool()
def delete_items(board_path: str, uuids: list[str]) -> dict:
    """Delete board items by uuid: tracks, arcs, vias, zones, keep-outs, drawings, texts, text boxes,
    tables, images, dimensions or whole footprints. All uuids must exist, or nothing is deleted."""
    b = load(board_path)
    if not isinstance(uuids, list) or not uuids:
        raise ValueError("uuids must be a non-empty list")
    items = _by_uuid(b, uuids)
    kinds = Counter(i.GetClass() for i in items)
    for i in items:
        b.Delete(i)
    save(b, board_path)
    return {"deleted": len(items), "kinds": dict(kinds)}


@mcp.tool()
def delete_track_at(board_path: str, x_mm: float, y_mm: float, layer: str | None = None,
                    max_distance_mm: float = 1.0, include_vias: bool = True) -> dict:
    """Delete the one track, arc (or via) nearest to (x, y), measured to its copper edge, if it is
    within max_distance_mm; optionally only on one layer. Returns what was deleted."""
    b = load(board_path)
    p = _xy([x_mm, y_mm], "point")
    lim = _num(max_distance_mm, "max_distance_mm", 0, 1000)
    lid = _layer(b, layer) if layer is not None else None
    best = None
    for t in b.GetTracks():
        via = isinstance(t, pcbnew.PCB_VIA)
        if via and not include_vias:
            continue
        if lid is not None and not t.IsOnLayer(lid):
            continue
        if via:
            c = t.GetPosition()
            d = math.dist(p, (c.x / 1e6, c.y / 1e6)) - mm(t.GetWidth(pcbnew.F_Cu)) / 2
        else:
            pts = _track_pts(t)
            d = min(_pt_seg(p, a, q)[0] for a, q in zip(pts, pts[1:])) - mm(t.GetWidth()) / 2
        d = max(0.0, d)
        if best is None or d < best[0]:
            best = (d, t)
    if best is None or best[0] > lim:
        raise KeyError(f"No track within {lim} mm of ({p[0]}, {p[1]})")
    info = _titem(best[1])
    b.Delete(best[1])
    save(b, board_path)
    return {"deleted": info, "distance_mm": round(best[0], 4)}


_LOCK_KINDS = ("tracks", "vias", "zones", "drawings", "footprints")


@mcp.tool()
def set_items_locked(board_path: str, locked: bool, uuids: list[str] | None = None, refs: list[str] | None = None,
                     net: str | None = None, kinds: list[str] | None = None) -> dict:
    """Lock or unlock board items so they are not moved by accident (KiCad's lock): by uuid, footprint
    refs, every track / via / zone of a net, or whole kinds ('tracks', 'vias', 'zones', 'drawings',
    'footprints'). Selectors add up."""
    b = load(board_path)
    if not isinstance(locked, bool):
        raise TypeError("locked must be true or false")
    sel = {}
    if uuids:
        for i in _by_uuid(b, uuids):
            sel[_u(i)] = i
    if refs:
        for r in refs:
            fp = find_fp(b, _str(r, "ref"))
            sel[_u(fp)] = fp
    if net is not None:
        ni = b.FindNet(_str(net, "net"))
        if ni is None or not net:
            raise KeyError(f"No net {net!r}")
        for t in b.GetTracks():
            if t.GetNetCode() == ni.GetNetCode():
                sel[_u(t)] = t
        for z in b.Zones():
            if not z.GetIsRuleArea() and z.GetNetCode() == ni.GetNetCode():
                sel[_u(z)] = z
    for k in kinds or []:
        k = f"{k}s" if f"{k}s" in _LOCK_KINDS else k
        if k not in _LOCK_KINDS:
            raise ValueError(f"kinds: one of {_LOCK_KINDS}")
        pool = {"tracks": [t for t in b.GetTracks() if not isinstance(t, pcbnew.PCB_VIA)],
                "vias": [t for t in b.GetTracks() if isinstance(t, pcbnew.PCB_VIA)],
                "zones": list(b.Zones()), "drawings": list(b.GetDrawings()), "footprints": list(b.GetFootprints())}[k]
        for i in pool:
            sel[_u(i)] = i
    if not (uuids or refs or net is not None or kinds):
        raise ValueError("Give uuids, refs, net or kinds")
    changed = 0
    for i in sel.values():
        if i.IsLocked() != locked:
            i.SetLocked(locked)
            changed += 1
    if changed:
        save(b, board_path)
    return {"matched": len(sel), "changed": changed, "locked": locked}


def _rot(p, c, deg):
    a = math.radians(-deg)  # KiCad angles are counter-clockwise on screen, Y down
    x, y = p[0] - c[0], p[1] - c[1]
    return (c[0] + x * math.cos(a) - y * math.sin(a), c[1] + x * math.sin(a) + y * math.cos(a))


@mcp.tool()
def copy_routing_pattern(board_path: str, source_refs: list[str], target_refs: list[str], include_vias: bool = True,
                         margin_mm: float = 1.0) -> dict:
    """Replicate the routing of one circuit block onto an identical block: tracks, arcs (and vias) of
    the source parts' nets are copied, moved and rotated like target_refs[0] relative to source_refs[0],
    and put on the target nets (matched pad by pad: source_refs[i] -> target_refs[i]). A net that only
    connects source parts is copied whole; a net that leaves the block (GND, ...) only where it lies
    within the source parts' area plus margin_mm. Nets that map ambiguously are skipped and reported."""
    b = load(board_path)
    if not isinstance(source_refs, list) or not isinstance(target_refs, list) or not source_refs:
        raise ValueError("source_refs and target_refs must be non-empty lists of the same length")
    if len(source_refs) != len(target_refs):
        raise ValueError("source_refs and target_refs must have the same length")
    if len(set(source_refs) | set(target_refs)) != 2 * len(source_refs):
        raise ValueError("refs must be distinct and the two groups must not share parts")
    src = [find_fp(b, _str(r, "ref")) for r in source_refs]
    dst = [find_fp(b, _str(r, "ref")) for r in target_refs]
    margin = _num(margin_mm, "margin_mm", 0, 100)
    for s, t in zip(src, dst):
        if s.IsFlipped() != t.IsFlipped():
            raise ValueError(f"{s.GetReference()} and {t.GetReference()} are on different sides")
    netmap, bad = {}, set()
    for s, t in zip(src, dst):
        tp = {}
        for p in t.Pads():
            tp.setdefault(p.GetNumber(), p)
        for p in s.Pads():
            q = tp.get(p.GetNumber())
            if p.GetNetCode() <= 0 or q is None:
                continue
            if q.GetNetCode() <= 0:
                bad.add(p.GetNetname())
                continue
            if netmap.get(p.GetNetCode(), q.GetNetCode()) != q.GetNetCode():
                bad.add(p.GetNetname())
            netmap[p.GetNetCode()] = q.GetNetCode()
    for n in list(netmap):
        if b.FindNet(n) is not None and b.FindNet(n).GetNetname() in bad:
            del netmap[n]
    if not netmap:
        raise ValueError("No net of the source block maps onto the target block")
    area = _union([_box(f.GetBoundingBox(False, False)) for f in src])
    area = [area[0] - margin, area[1] - margin, area[2] + margin, area[3] + margin]
    # A net whose every pad is on a source part is the block's own: all its routing is the pattern,
    # however far a fanout via or detour strays from the parts. Nets that leave the block (GND, a bus)
    # are only copied inside the area, or the copy would duplicate their board-wide routing.
    src_ids = {_u(f) for f in src}
    pads_of = defaultdict(set)
    for f in b.GetFootprints():
        for p in f.Pads():
            if p.GetNetCode() > 0:
                pads_of[p.GetNetCode()].add(_u(f))
    internal = {n for n in netmap if pads_of[n] <= src_ids}
    s0, t0 = src[0].GetPosition(), dst[0].GetPosition()
    c = (s0.x / 1e6, s0.y / 1e6)
    d = (t0.x / 1e6 - c[0], t0.y / 1e6 - c[1])
    dang = dst[0].GetOrientationDegrees() - src[0].GetOrientationDegrees()

    def tr(v):
        x, y = _rot((v.x / 1e6, v.y / 1e6), c, dang)
        return pt(x + d[0], y + d[1])
    nets = {code: b.FindNet(code) for code in netmap.values()}
    todo = []
    for t in b.GetTracks():
        if t.GetNetCode() not in netmap:
            continue
        if isinstance(t, pcbnew.PCB_VIA) and not include_vias:
            continue
        x0, y0, x1, y1 = _box(t.GetBoundingBox())
        if t.GetNetCode() in internal or (x0 >= area[0] and y0 >= area[1] and x1 <= area[2] and y1 <= area[3]):
            todo.append(t)
    n_t = n_v = 0
    for t in todo:
        k = _kind(t)
        if k == "via":
            v = pcbnew.PCB_VIA(b)
            v.SetViaType(t.GetViaType())
            v.SetLayerPair(t.TopLayer(), t.BottomLayer())
            v.SetWidth(pcbnew.F_Cu, t.GetWidth(pcbnew.F_Cu))
            v.SetDrill(t.GetDrillValue())
            v.SetPosition(tr(t.GetPosition()))
            v.SetIsFree(t.GetIsFree())
            new = v
            n_v += 1
        else:
            new = pcbnew.PCB_ARC(b) if k == "arc" else pcbnew.PCB_TRACK(b)
            new.SetStart(tr(t.GetStart()))
            new.SetEnd(tr(t.GetEnd()))
            if k == "arc":
                new.SetMid(tr(t.GetMid()))
            new.SetWidth(t.GetWidth())
            new.SetLayer(t.GetLayer())
            n_t += 1
        new.SetNet(nets[netmap[t.GetNetCode()]])
        b.Add(new)
    save(b, board_path)
    return {"tracks": n_t, "vias": n_v, "skipped_nets": sorted(bad),
            "net_map": {b.FindNet(s).GetNetname(): b.FindNet(t).GetNetname() for s, t in netmap.items()},
            "offset_mm": [round(d[0], 4), round(d[1], 4)], "rotation_deg": round(dang, 3)}


# ----------------------------------------------------------------------------- net colours
_HEX = re.compile(r"^#([0-9a-fA-F]{6})([0-9a-fA-F]{2})?$")
_RGB = re.compile(r"^rgba?\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*(?:,\s*([01](?:\.\d+)?)\s*)?\)$")


def _css(color) -> str:
    color = _str(color, "color").strip()
    m = _HEX.match(color)
    if m:
        r, g, bl = (int(m.group(1)[i:i + 2], 16) for i in (0, 2, 4))
        a = int(m.group(2), 16) / 255 if m.group(2) else 1.0
    else:
        m = _RGB.match(color)
        if not m:
            raise ValueError(f"color must be '#RRGGBB', '#RRGGBBAA', 'rgb(r, g, b)' or 'rgba(r, g, b, a)', got {color!r}")
        r, g, bl = (int(m.group(i)) for i in (1, 2, 3))
        a = float(m.group(4)) if m.group(4) is not None else 1.0
        if max(r, g, bl) > 255 or a > 1:
            raise ValueError(f"color out of range: {color!r}")
    if a >= 1:
        return f"rgb({r}, {g}, {bl})"
    return f"rgba({r}, {g}, {bl}, {round(a, 3):g})"


def _pro(board_path) -> Path:
    p = Path(board_path).with_suffix(".kicad_pro")
    if not p.exists():
        raise FileNotFoundError(f"No project file {p}")
    return p


def _write_pro(board_path, d):
    check_not_open(board_path)
    p = _pro(board_path)
    check_not_open(p)
    write_bytes(p, (json.dumps(d, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))


@mcp.tool()
def set_net_color(board_path: str, net: str, color: str | None = None, clear: bool = False) -> dict:
    """Set a net's display colour in the PCB editor ('#FF7D00', '#10203080' with alpha, 'rgb(1, 2, 3)'),
    or clear=True to go back to the default. Kept in the project file (net_settings.net_colors); it
    changes nothing electrical."""
    b = load(board_path)
    if b.FindNet(_str(net, "net")) is None or not net:
        raise KeyError(f"No net {net!r}")
    if not clear and color is None:
        raise ValueError("Give color, or clear=True")
    css = None if clear else _css(color)
    d = json.loads(_pro(board_path).read_text(encoding="utf-8"))
    ns = d.setdefault("net_settings", {})
    nc = ns.get("net_colors") or {}
    if clear:
        nc.pop(net, None)
    else:
        nc[net] = css
    ns["net_colors"] = nc
    _write_pro(board_path, d)
    return {"net": net, "color": css}


@mcp.tool()
def get_net_colors(board_path: str) -> dict:
    """Net display colours set in the project ({net: 'rgb(...)'})."""
    load(board_path)
    d = json.loads(_pro(board_path).read_text(encoding="utf-8"))
    return dict((d.get("net_settings") or {}).get("net_colors") or {})


# ============================================================================= checks
def _copper_items(b, layer_ids):
    """Per copper layer: shapes {kind, net, id, rings (mm), half_width, segs}."""
    per = defaultdict(list)
    for t in b.GetTracks():
        if isinstance(t, pcbnew.PCB_VIA):
            c = t.GetPosition()
            for lid in layer_ids:
                if t.IsOnLayer(lid):
                    per[lid].append({"kind": "via", "net": t.GetNetCode(), "name": t.GetNetname(), "id": _u(t),
                                     "segs": [((c.x / 1e6, c.y / 1e6), (c.x / 1e6, c.y / 1e6))],
                                     "hw": mm(t.GetWidth(pcbnew.F_Cu)) / 2, "rings": None})
        else:
            if t.GetLayer() not in layer_ids:
                continue
            pts = _track_pts(t)
            per[t.GetLayer()].append({"kind": "track", "net": t.GetNetCode(), "name": t.GetNetname(), "id": _u(t),
                                      "segs": list(zip(pts, pts[1:])), "hw": mm(t.GetWidth()) / 2, "rings": None})
    for fp in b.GetFootprints():
        for p in fp.Pads():
            for lid in layer_ids:
                if p.IsOnLayer(lid):
                    rings = _poly_rings(_item_poly(p, lid))
                    if rings:
                        per[lid].append({"kind": "pad", "net": p.GetNetCode(), "name": p.GetNetname(),
                                         "id": _pad_name(p), "segs": None, "hw": 0.0, "rings": rings})
    for lid, items in per.items():
        for it in items:
            xs, ys = [], []
            for s in it["segs"] or []:
                for q in s:
                    xs.append(q[0])
                    ys.append(q[1])
            for r in it["rings"] or []:
                for q in r:
                    xs.append(q[0])
                    ys.append(q[1])
            h = it["hw"]
            it["bb"] = (min(xs) - h, min(ys) - h, max(xs) + h, max(ys) + h)
    return per


def _gap(a, b):
    """(gap mm, point) between two copper items (negative = overlap depth for strokes)."""
    if a["segs"] is not None and b["segs"] is not None:
        best = (math.inf, None)
        for s in a["segs"]:
            for t in b["segs"]:
                d, p, q = _seg_seg(s[0], s[1], t[0], t[1])
                if d < best[0]:
                    best = (d, ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2))
        return best[0] - a["hw"] - b["hw"], best[1]
    if a["segs"] is None:
        a, b = b, a
    # a is a stroke, b a polygon
    best = (math.inf, None)
    for s in a["segs"]:
        for ring in b["rings"]:
            if _inside(s[0], ring):
                return -a["hw"], s[0]
            for e in _edges(ring):
                d, p, q = _seg_seg(s[0], s[1], e[0], e[1])
                if d < best[0]:
                    best = (d, p)
    return best[0] - a["hw"], best[1]


@mcp.tool()
def find_track_crossings(board_path: str, net: str | None = None, layer: str | None = None,
                         min_gap_mm: float = 0.0, max_items: int = 200) -> dict:
    """Find copper of different nets that touches or crosses on the same layer: track-track,
    track-via, track-pad, via-via, via-pad (pad-pad is left to the courtyard / DRC checks). With
    min_gap_mm > 0, also pairs closer than that. Fast, no kicad-cli; optionally only one net or
    layer. Each finding gives both items (pads as REF.PAD, others by uuid), nets, layer and where."""
    b = load(board_path)
    gap_lim = _num(min_gap_mm, "min_gap_mm", 0, 100)
    lids = _copper_ids(b)
    if layer is not None:
        lid = _layer(b, layer)
        if lid not in lids:
            raise ValueError(f"{layer} is not a copper layer of this board")
        lids = [lid]
    code = None
    if net is not None:
        ni = b.FindNet(_str(net, "net"))
        if ni is None or not net:
            raise KeyError(f"No net {net!r}")
        code = ni.GetNetCode()
    per = _copper_items(b, lids)
    out = []
    cell = 5.0
    for lid, items in per.items():
        grid = defaultdict(list)
        for i, it in enumerate(items):
            x0, y0, x1, y1 = it["bb"]
            for gx in range(int(math.floor((x0 - gap_lim) / cell)), int(math.floor((x1 + gap_lim) / cell)) + 1):
                for gy in range(int(math.floor((y0 - gap_lim) / cell)), int(math.floor((y1 + gap_lim) / cell)) + 1):
                    grid[(gx, gy)].append(i)
        seen = set()
        for bucket in grid.values():
            for ii in range(len(bucket)):
                for jj in range(ii + 1, len(bucket)):
                    i, j = bucket[ii], bucket[jj]
                    if (i, j) in seen:
                        continue
                    seen.add((i, j))
                    a, c = items[i], items[j]
                    if a["kind"] == "pad" and c["kind"] == "pad":
                        continue
                    if a["net"] == c["net"] and a["net"] > 0 or (a["net"] == 0 and c["net"] == 0):
                        continue
                    if code is not None and code not in (a["net"], c["net"]):
                        continue
                    ab, cb = a["bb"], c["bb"]
                    if ab[2] + gap_lim < cb[0] or cb[2] + gap_lim < ab[0] or ab[3] + gap_lim < cb[1] or cb[3] + gap_lim < ab[1]:
                        continue
                    g, at = _gap(a, c)
                    if g < gap_lim + 1e-6 and at is not None:
                        k1, k2 = sorted((a["kind"], c["kind"]), key=["track", "via", "pad"].index)
                        out.append({"kind": f"{k1}-{k2}", "layer": _canon(lid), "nets": [a["name"], c["name"]],
                                    "items": [a["id"], c["id"]], "gap_mm": round(max(g, -999), 4),
                                    "at_mm": [round(at[0], 4), round(at[1], 4)]})
    out.sort(key=lambda d: d["gap_mm"])
    n = max(0, min(int(max_items), 100000))
    return {"count": len(out), "crossings": first(out, n), "truncated": len(out) > n}


def _resolve(b, key):
    key = _str(key, "item").strip()
    if not key:
        raise ValueError("Empty item")
    if "." in key:
        ref = key.rsplit(".", 1)[0]
        if any(f.GetReference() == ref for f in b.GetFootprints()):
            return find_pad(b, key), key
    if any(f.GetReference() == key for f in b.GetFootprints()):
        return find_fp(b, key), key
    return _by_uuid(b, [key])[0], key


def _item_rings(item, lid):
    if isinstance(item, pcbnew.FOOTPRINT):
        rings = []
        for p in item.Pads():
            if p.IsOnLayer(lid):
                rings += _poly_rings(_item_poly(p, lid))
        return rings
    if isinstance(item, pcbnew.ZONE):
        try:
            if item.IsFilled():
                return _poly_rings(item.GetFilledPolysList(lid))
        except Exception:
            pass
        return _poly_rings(item.Outline())
    return _poly_rings(_item_poly(item, lid))


def _item_layers(item) -> set:
    if isinstance(item, pcbnew.FOOTPRINT):
        s = set()
        for p in item.Pads():
            s |= set(p.GetLayerSet().Seq())
        return s
    return set(item.GetLayerSet().Seq())


@mcp.tool()
def measure_clearance(board_path: str, item1: str, item2: str, layer: str | None = None) -> dict:
    """Actual edge-to-edge distance (mm) between two items on their common copper layers: each item is
    a pad 'R1.2', a footprint 'U1' (its pads) or a uuid (track, via, zone, drawing). Also the clearance
    the rules ask between them (net classes / board minimum) and whether it is met."""
    b = load(board_path)
    a, ka = _resolve(b, item1)
    c, kc = _resolve(b, item2)
    if a is c:
        raise ValueError("item1 and item2 are the same item")
    common = _item_layers(a) & _item_layers(c)
    cu = set(pcbnew.LSET.AllCuMask().Seq())
    lids = sorted(common & cu) or sorted(common)
    if layer is not None:
        lid = _layer(b, layer)
        if lid not in common:
            raise ValueError(f"The items do not share {layer}")
        lids = [lid]
    if not lids:
        raise ValueError("The two items share no layer")
    best = None
    for lid in lids:
        d, p, q = _rings_rings(_item_rings(a, lid), _item_rings(c, lid))
        if best is None or d < best[0]:
            best = (d, lid, p, q)
    if best is None or best[2] is None:
        raise ValueError("Nothing to measure on the shared layers")
    d, lid, p, q = best
    ds = b.GetDesignSettings()
    req = ds.m_MinClearance
    nets = []
    for it in (a, c):
        if isinstance(it, pcbnew.BOARD_CONNECTED_ITEM):
            nets.append(it.GetNetCode())
            try:
                req = max(req, it.GetOwnClearance(lid))
            except Exception:
                pass
        else:
            nets.append(None)
    same = nets[0] is not None and nets[0] == nets[1] and nets[0] > 0
    return {"item1": ka, "item2": kc, "distance_mm": round(d, 4), "layer": _canon(lid),
            "between_mm": [[round(p[0], 4), round(p[1], 4)], [round(q[0], 4), round(q[1], 4)]],
            "same_net": same, "required_mm": None if same else mm(req), "ok": True if same else d + 1e-6 >= mm(req)}


@mcp.tool()
def audit_via_nets(board_path: str, reference_board: str, tolerance_mm: float = 0.01) -> dict:
    """Compare every via with a known-good copy of the board (a .kicad_pcb file): vias whose net
    changed, moved, were added or removed. Vias are matched by uuid, then by position. KiCad can move a
    via onto another net on save (a zone's net, an autorouter import) and DRC stays silent because the
    board is self-consistent - run this after autorouting / importing a session."""
    b = load(board_path)
    ref = Path(_str(reference_board, "reference_board"))
    if ref.suffix != ".kicad_pcb":
        raise ValueError("reference_board must be a .kicad_pcb file")
    try:
        found = ref.is_file()
    except OSError:   # a name too long for the file system raises on Linux
        found = False
    if not found:
        raise FileNotFoundError(f"No reference board {ref}")
    tol = _num(tolerance_mm, "tolerance_mm", 0, 10)
    rb = pcbnew.LoadBoard(str(ref))

    def vias(bd):
        return {_u(v): (round(mm(v.GetPosition().x), 4), round(mm(v.GetPosition().y), 4), v.GetNetname())
                for v in bd.GetTracks() if isinstance(v, pcbnew.PCB_VIA)}
    now, was = vias(b), vias(rb)
    out = {"net_changed": [], "moved": [], "added": [], "removed": []}
    only_now = {k: v for k, v in now.items() if k not in was}
    only_was = {k: v for k, v in was.items() if k not in now}
    pairs = [(k, was[k], now[k]) for k in now if k in was]
    for k, w in list(only_was.items()):  # match the rest by position
        for k2, n in list(only_now.items()):
            if math.dist(w[:2], n[:2]) <= tol:
                pairs.append((k2, w, n))
                del only_was[k], only_now[k2]
                break
    for k, w, n in pairs:
        if w[2] != n[2]:
            out["net_changed"].append({"uuid": k, "at_mm": list(n[:2]), "was": w[2], "now": n[2]})
        if math.dist(w[:2], n[:2]) > tol:
            out["moved"].append({"uuid": k, "from_mm": list(w[:2]), "to_mm": list(n[:2]), "net": n[2]})
    out["added"] = [{"uuid": k, "at_mm": list(v[:2]), "net": v[2]} for k, v in only_now.items()]
    out["removed"] = [{"uuid": k, "at_mm": list(v[:2]), "net": v[2]} for k, v in only_was.items()]
    out["vias"] = len(now)
    out["reference_vias"] = len(was)
    return out


# ----------------------------------------------------------------------------- courtyards
@mcp.tool()
def check_courtyard_overlaps(board_path: str, positions: dict[str, list[float]] | None = None,
                             refs: list[str] | None = None, check_outline: bool = True) -> dict:
    """Courtyard overlaps between footprints (same side), with the overlap area and box, and
    courtyards sticking out of the board outline. positions {ref: [x, y] or [x, y, rotation]} checks
    hypothetical placements without moving anything - validate a move before making it. refs limits
    the report to pairs involving those parts. Footprints without a courtyard are listed."""
    b = load(board_path)
    pos = {}
    for r, v in (positions or {}).items():
        find_fp(b, _str(r, "ref"))
        if not isinstance(v, (list, tuple)) or len(v) not in (2, 3):
            raise ValueError(f"positions[{r}] must be [x, y] or [x, y, rotation_deg]")
        x, y = _xy(v[:2], f"positions[{r}]")
        pos[r] = (x, y) + ((_num(v[2], "rotation", -3600, 3600),) if len(v) == 3 else ())
    only = set(find_fp(b, _str(r, "ref")).GetReference() for r in refs) if refs else None
    cys, missing = [], []
    for fp in b.GetFootprints():
        ref = fp.GetReference()
        got = False
        for lid in (pcbnew.F_CrtYd, pcbnew.B_CrtYd):
            ps = _virtual_courtyard(fp, lid, pos.get(ref))
            if ps.OutlineCount():
                cys.append((ref, lid, ps))
                got = True
        if not got:
            missing.append(ref)
    overlaps = []
    for i in range(len(cys)):
        for j in range(i + 1, len(cys)):
            (ra, la, pa), (rb, lb, pb) = cys[i], cys[j]
            if la != lb or ra == rb or (only and ra not in only and rb not in only):
                continue
            ba, bb = pa.BBox(), pb.BBox()
            if not ba.Intersects(bb):
                continue
            inter = pcbnew.SHAPE_POLY_SET(pa)
            inter.BooleanIntersection(pb)
            area = inter.Area() / 1e12 if inter.OutlineCount() else 0.0
            if area > 1e-6:
                overlaps.append({"a": ra, "b": rb, "side": "top" if la == pcbnew.F_CrtYd else "bottom",
                                 "area_mm2": round(area, 4), "overlap_bbox_mm": _box(inter.BBox())})
    outside = []
    if check_outline:
        ol = pcbnew.SHAPE_POLY_SET()
        if any(d.GetLayer() == pcbnew.Edge_Cuts for d in b.GetDrawings()) and b.GetBoardPolygonOutlines(ol, False):
            for ref, lid, ps in cys:
                if only and ref not in only:
                    continue
                rest = pcbnew.SHAPE_POLY_SET(ps)
                rest.BooleanSubtract(ol)
                if rest.OutlineCount() and rest.Area() / 1e12 > 1e-6 and ref not in outside:
                    outside.append(ref)
    return {"overlaps": overlaps, "outside_outline": sorted(outside), "no_courtyard": sorted(missing),
            "virtual": sorted(pos)}


# ============================================================================= zones
_PAD_CONN = {"solid": pcbnew.ZONE_CONNECTION_FULL, "thermal": pcbnew.ZONE_CONNECTION_THERMAL,
             "none": pcbnew.ZONE_CONNECTION_NONE, "tht_thermal": pcbnew.ZONE_CONNECTION_THT_THERMAL}
_PAD_CONN_NAMES = {v: k for k, v in _PAD_CONN.items()}
_ISLANDS = {"always": pcbnew.ISLAND_REMOVAL_MODE_ALWAYS, "never": pcbnew.ISLAND_REMOVAL_MODE_NEVER,
            "below_area": pcbnew.ISLAND_REMOVAL_MODE_AREA}


def _zinfo(b, z) -> dict:
    cl = z.GetLocalClearance()
    cu = _copper_ids(b)
    d = {"uuid": _u(z), "kind": "keepout" if z.GetIsRuleArea() else "zone", "name": z.GetZoneName(),
         "net": z.GetNetname(), "layers": [_canon(l) for l in sorted(z.GetLayerSet().Seq(), key=lambda l: (
             cu.index(l) if l in cu else 999, l))],
         "priority": z.GetAssignedPriority(), "bbox_mm": _box(z.GetBoundingBox()), "locked": z.IsLocked()}
    if not z.GetIsRuleArea():
        d.update({"clearance_mm": mm(cl) if cl is not None else None, "min_width_mm": mm(z.GetMinThickness()),
                  "thermal_gap_mm": mm(z.GetThermalReliefGap()), "thermal_spoke_mm": mm(z.GetThermalReliefSpokeWidth()),
                  "pad_connection": _PAD_CONN_NAMES.get(z.GetPadConnection(), "other"),
                  "fill_mode": "hatch" if z.GetFillMode() == pcbnew.ZONE_FILL_MODE_HATCH_PATTERN else "solid",
                  "filled": z.IsFilled()})
    return d


@mcp.tool()
def edit_zone(board_path: str, uuid: str | None = None, net: str | None = None, layer: str | None = None,
              name: str | None = None, all_matching: bool = False, keepouts: bool = False,
              set_net: str | None = None, layers: list[str] | None = None, priority: int | None = None,
              clearance_mm: float | None = None, min_width_mm: float | None = None,
              thermal_gap_mm: float | None = None, thermal_spoke_mm: float | None = None,
              pad_connection: str | None = None, fill_mode: str | None = None, hatch_gap_mm: float | None = None,
              hatch_width_mm: float | None = None, remove_islands: str | None = None,
              new_name: str | None = None) -> dict:
    """Show or change copper zones. Pick zones by uuid, or by net / layer / name (keepouts=True for
    rule areas). With no settings it only lists the matches (with uuids). Settings: set_net (or `net`
    together with uuid), layers, priority, clearance, minimum width, thermal gap / spoke, pad_connection
    (solid / thermal / none / tht_thermal), fill_mode (solid / hatch, with hatch gap / width),
    remove_islands (always / never / below_area), new_name (or `name` with uuid). Changing more than one
    zone needs all_matching=True. Changed zones are unfilled: run fill_zones (or run_drc refill_zones)."""
    b = load(board_path)
    if uuid is not None:  # selecting by uuid: net / name mean the new values
        zones = [z for z in _by_uuid(b, [uuid], ("zones",))]
        if net is not None and set_net is None:
            set_net, net = net, None
        if name is not None and new_name is None:
            new_name, name = name, None
    else:
        lid = _layer(b, layer) if layer is not None else None
        zones = [z for z in b.Zones() if z.GetIsRuleArea() == bool(keepouts)
                 and (net is None or z.GetNetname() == _str(net, "net"))
                 and (lid is None or z.GetLayerSet().Contains(lid))
                 and (name is None or z.GetZoneName() == _str(name, "name"))]
    if not zones:
        raise KeyError("No zone matches")
    acts = []
    if set_net is not None:
        ni = b.FindNet(_str(set_net, "net"))
        if ni is None or not set_net:
            raise KeyError(f"No net {set_net!r}")
        acts.append(lambda z: z.SetNet(ni))
    if layers is not None:
        if not isinstance(layers, list) or not layers:
            raise ValueError("layers must be a non-empty list of copper layers")
        ls = pcbnew.LSET()
        for n in layers:
            l = _layer(b, n)
            if l not in _copper_ids(b):
                raise ValueError(f"{n} is not a copper layer of this board")
            ls.AddLayer(l)
        acts.append(lambda z: z.SetLayerSet(ls))
    if priority is not None:
        pr = int(_num(priority, "priority", 0, 10000))
        acts.append(lambda z: z.SetAssignedPriority(pr))
    if clearance_mm is not None:
        c = _num(clearance_mm, "clearance_mm", 0, 20)
        acts.append(lambda z: z.SetLocalClearance(iu(c)))
    if min_width_mm is not None:
        w = _num(min_width_mm, "min_width_mm", 0.01, 20)
        acts.append(lambda z: z.SetMinThickness(iu(w)))
    if thermal_gap_mm is not None:
        g = _num(thermal_gap_mm, "thermal_gap_mm", 0.01, 20)
        acts.append(lambda z: z.SetThermalReliefGap(iu(g)))
    if thermal_spoke_mm is not None:
        s = _num(thermal_spoke_mm, "thermal_spoke_mm", 0.01, 20)
        acts.append(lambda z: z.SetThermalReliefSpokeWidth(iu(s)))
    if pad_connection is not None:
        if pad_connection not in _PAD_CONN:
            raise ValueError(f"pad_connection must be one of {sorted(_PAD_CONN)}")
        acts.append(lambda z: z.SetPadConnection(_PAD_CONN[pad_connection]))
    if fill_mode is not None:
        if fill_mode not in ("solid", "hatch"):
            raise ValueError("fill_mode must be solid or hatch")
        acts.append(lambda z: z.SetFillMode(pcbnew.ZONE_FILL_MODE_HATCH_PATTERN if fill_mode == "hatch"
                                            else pcbnew.ZONE_FILL_MODE_POLYGONS))
    if hatch_gap_mm is not None:
        hg = _num(hatch_gap_mm, "hatch_gap_mm", 0.05, 100)
        acts.append(lambda z: z.SetHatchGap(iu(hg)))
    if hatch_width_mm is not None:
        hw = _num(hatch_width_mm, "hatch_width_mm", 0.05, 100)
        acts.append(lambda z: z.SetHatchThickness(iu(hw)))
    if remove_islands is not None:
        if remove_islands not in _ISLANDS:
            raise ValueError(f"remove_islands must be one of {sorted(_ISLANDS)}")
        acts.append(lambda z: z.SetIslandRemovalMode(_ISLANDS[remove_islands]))
    if new_name is not None:
        nn = _str(new_name, "name")
        if len(nn) > 100 or any(ch in nn for ch in "\"\\\n\r"):
            raise ValueError("name: up to 100 characters, no quotes / backslashes / newlines")
        acts.append(lambda z: z.SetZoneName(nn))
    if not acts:
        return {"changed": 0, "zones": [_zinfo(b, z) for z in zones]}
    if len(zones) > 1 and not all_matching:
        raise ValueError(f"{len(zones)} zones match; pass uuid, narrow the filters or set all_matching=True")
    for z in zones:
        for a in acts:
            a(z)
        if not z.GetIsRuleArea():
            z.UnFill()
    save(b, board_path)
    return {"changed": len(zones), "zones": [_zinfo(b, z) for z in zones], "refill": "run fill_zones"}


# ============================================================================= text / graphics
_HJ = {"left": pcbnew.GR_TEXT_H_ALIGN_LEFT, "center": pcbnew.GR_TEXT_H_ALIGN_CENTER,
       "right": pcbnew.GR_TEXT_H_ALIGN_RIGHT}
_HJ_NAMES = {v: k for k, v in _HJ.items()}


def _text_item(b, uid):
    own = next((t for f in b.GetFootprints() for t in (f.Reference(), f.Value(), *f.GraphicalItems())
                if _u(t).lower() == str(uid).lower() and t.GetClass() in ("PCB_FIELD", "PCB_TEXT")), None)       # a label that belongs to a part
    if own:
        return own
    it = _by_uuid(b, [uid], ("drawings",))[0]
    if it.GetClass() not in ("PCB_TEXT", "PCB_TEXTBOX"):
        raise ValueError(f"{uid} is a {it.GetClass()}, not a text or text box")
    return it


def _text_state(board_path, uid) -> dict:
    b = load(board_path)
    t = _text_item(b, uid)
    p = t.GetStart() if t.GetClass() == "PCB_TEXTBOX" else t.GetPosition()
    return {"uuid": uid, "class": t.GetClass(), "text": t.GetText(), "x_mm": mm(p.x), "y_mm": mm(p.y),
            "size_mm": mm(t.GetTextSize().x), "thickness_mm": mm(t.GetTextThickness()),
            "rotation_deg": round(t.GetTextAngleDegrees() % 360, 3), "bold": t.IsBold(), "italic": t.IsItalic(),
            "mirrored": t.IsMirrored(), "knockout": t.IsKnockout(), "justify": _HJ_NAMES.get(t.GetHorizJustify()),
            "layer": _canon(t.GetLayer())}


def _check_text(text):
    text = _str(text, "text")
    if not text.strip() or len(text) > 10000:
        raise ValueError("text must be 1-10000 characters, not only spaces")
    return text


@mcp.tool()
def edit_text(board_path: str, uuid: str, text: str | None = None, x_mm: float | None = None,
              y_mm: float | None = None, rotation_deg: float | None = None, size_mm: float | None = None,
              thickness_mm: float | None = None, layer: str | None = None, bold: bool | None = None,
              italic: bool | None = None, mirrored: bool | None = None, knockout: bool | None = None,
              justify: str | None = None) -> dict:
    """Edit a board text or text box by uuid (list_graphics): content, position (a text box's top-left
    corner), rotation, size, stroke thickness, layer, bold, italic, mirrored (normal on the bottom side),
    knockout (copper / silk cut out around the letters), justify (left / center / right)."""
    b = load(board_path)
    t = _text_item(b, uuid)
    acts = []
    if text is not None:
        txt = _check_text(text)
        acts.append(lambda: t.SetText(txt))
    if (x_mm is None) != (y_mm is None):
        raise ValueError("Give both x_mm and y_mm")
    if x_mm is not None:
        x, y = _xy([x_mm, y_mm], "position")
        if t.GetClass() != "PCB_TEXTBOX":
            acts.append(lambda: t.SetPosition(pt(x, y)))
        else:
            acts.append(lambda: t.Move(pcbnew.VECTOR2I(iu(x) - t.GetStart().x, iu(y) - t.GetStart().y)))
    if rotation_deg is not None:
        r = _num(rotation_deg, "rotation_deg", -3600, 3600) % 360
        acts.append(lambda: t.SetTextAngleDegrees(r))
    if size_mm is not None:
        s = _num(size_mm, "size_mm", 0.05, 100)
        acts.append(lambda: t.SetTextSize(pcbnew.VECTOR2I(iu(s), iu(s))))
    if thickness_mm is not None:
        th = _num(thickness_mm, "thickness_mm", 0.01, 20)
        acts.append(lambda: t.SetTextThickness(iu(th)))
    if layer is not None:
        lid = _layer(b, layer)
        if lid == pcbnew.Edge_Cuts:
            raise ValueError("No text on Edge.Cuts")
        acts.append(lambda: t.SetLayer(lid))
    for flag, setter in ((bold, t.SetBold), (italic, t.SetItalic), (mirrored, t.SetMirrored),
                         (knockout, t.SetIsKnockout)):
        if flag is not None:
            if not isinstance(flag, bool):
                raise TypeError("bold / italic / mirrored / knockout must be true or false")
            acts.append(lambda s=setter, f=flag: s(f))
    if justify is not None:
        if justify not in _HJ:
            raise ValueError("justify must be left, center or right")
        acts.append(lambda: t.SetHorizJustify(_HJ[justify]))
    if not acts:
        raise ValueError("Nothing to change")
    for a in acts:
        a()
    save(b, board_path)
    return _text_state(board_path, uuid)


def _check_pos_layer(b, layer):
    lid = _layer(b, layer)
    if lid == pcbnew.Edge_Cuts:
        raise ValueError("Not on Edge.Cuts")
    if not b.IsLayerEnabled(lid):
        raise ValueError(f"{layer} is not enabled on this board (configure_layers enable=[...])")
    return lid


@mcp.tool()
def add_textbox(board_path: str, text: str, x_mm: float, y_mm: float, width_mm: float, height_mm: float,
                layer: str = "F.SilkS", size_mm: float = 1.0, thickness_mm: float | None = None, border: bool = True,
                border_width_mm: float = 0.1, justify: str = "left", knockout: bool = False) -> dict:
    """Add a text box (text wrapped in a rectangle, optional border) with its top-left corner at (x, y)
    mm - for fab notes, revision blocks, assembly instructions. Returns its uuid (edit_text edits it)."""
    b = load(board_path)
    txt = _check_text(text)
    x, y = _xy([x_mm, y_mm], "position")
    w = _num(width_mm, "width_mm", 0.5, 1000)
    h = _num(height_mm, "height_mm", 0.5, 1000)
    _xy([x + w, y + h], "far corner")
    lid = _check_pos_layer(b, layer)
    s = _num(size_mm, "size_mm", 0.1, 100)
    th = _num(thickness_mm, "thickness_mm", 0.01, 20) if thickness_mm is not None else s * 0.15
    bw = _num(border_width_mm, "border_width_mm", 0.01, 10)
    if justify not in _HJ:
        raise ValueError("justify must be left, center or right")
    tb = pcbnew.PCB_TEXTBOX(b)
    tb.SetText(txt)
    tb.SetLayer(lid)
    tb.SetStart(pt(x, y))
    tb.SetEnd(pt(x + w, y + h))
    tb.SetTextSize(pcbnew.VECTOR2I(iu(s), iu(s)))
    tb.SetTextThickness(iu(th))
    tb.SetBorderEnabled(bool(border))
    tb.SetBorderWidth(iu(bw))
    tb.SetHorizJustify(_HJ[justify])
    tb.SetIsKnockout(bool(knockout))
    b.Add(tb)
    save(b, board_path)
    return {"uuid": _u(tb), "bbox_mm": _box(tb.GetBoundingBox()), "layer": _canon(lid)}


def _q(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "") + '"'


def _f(v: float) -> str:
    return f"{round(float(v), 6):g}"


def _splice(board_path, blocks: list[str], verify_uuid: str):
    """Insert s-expression blocks at the end of the board file, then reload to make sure KiCad reads
    them; restore the file if not."""
    if _in_batch(board_path):
        raise ValueError("This tool edits the file directly and cannot run inside pcb_apply")
    check_not_open(board_path)
    p = Path(board_path)
    old = p.read_bytes()
    text = old.decode("utf-8")
    end = text.rstrip().rfind(")")
    if end < 0:
        raise ValueError("Board file is not an s-expression")
    new = text[:end] + "".join("\t" + blk + "\n" for blk in blocks) + text[end:]
    write_bytes(p, new.encode("utf-8"))
    forget(board_path)
    try:
        b = load(board_path)
        if not any(_u(d) == verify_uuid for d in b.GetDrawings()):
            raise ValueError("KiCad dropped the new item")
        return b
    except Exception as e:
        write_bytes(p, old)
        forget(board_path)
        raise ValueError(f"KiCad could not read the new item ({e}); the board is unchanged") from None


@mcp.tool()
def add_table(board_path: str, cells: list[list[str]], x_mm: float, y_mm: float,
              column_widths_mm: float | list[float] = 15.0, row_height_mm: float | list[float] = 4.0,
              layer: str = "F.SilkS", text_size_mm: float = 1.0, border: bool = True, header: bool = True,
              separators: bool = True, line_width_mm: float = 0.1) -> dict:
    """Add a table (KiCad 8+ PCB table) with its top-left corner at (x, y): cells is a list of rows of
    text, e.g. [["Net", "Width"], ["GND", "0.5 mm"]]. Column widths / row heights in mm (one number for
    all, or one per column / row); header draws a line under the first row."""
    b = load(board_path)
    if not isinstance(cells, list) or not cells or not all(isinstance(r, list) and r for r in cells):
        raise ValueError("cells must be a non-empty list of non-empty rows")
    ncol = len(cells[0])
    if any(len(r) != ncol for r in cells):
        raise ValueError("Every row needs the same number of cells")
    if len(cells) > 200 or ncol > 50:
        raise ValueError("At most 200 rows and 50 columns")
    texts = []
    for r in cells:
        row = []
        for c in r:
            if isinstance(c, bool) or not isinstance(c, (str, int, float)):
                raise TypeError(f"cell {c!r} must be text or a number")
            c = str(c)
            if len(c) > 1000:
                raise ValueError("cell text too long")
            row.append(c)
        texts.append(row)

    def sizes(v, n, what):
        vals = v if isinstance(v, list) else [v] * n
        if len(vals) != n:
            raise ValueError(f"{what} needs {n} values")
        return [_num(x, what, 0.5, 500) for x in vals]
    cw = sizes(column_widths_mm, ncol, "column_widths_mm")
    rh = sizes(row_height_mm, len(texts), "row_height_mm")
    x, y = _xy([x_mm, y_mm], "position")
    _xy([x + sum(cw), y + sum(rh)], "far corner")
    lid = _check_pos_layer(b, layer)
    ln = _canon(lid)
    ts = _num(text_size_mm, "text_size_mm", 0.1, 50)
    lw = _num(line_width_mm, "line_width_mm", 0.01, 5)
    yn = {True: "yes", False: "no"}
    cell_txt = []
    yy = y
    for ri, row in enumerate(texts):
        xx = x
        for ci, c in enumerate(row):
            cell_txt.append(
                f'(table_cell {_q(c)} (start {_f(xx)} {_f(yy)}) (end {_f(xx + cw[ci])} {_f(yy + rh[ri])}) '
                f'(margins {_f(ts * 0.3)} {_f(ts * 0.3)} {_f(ts * 0.3)} {_f(ts * 0.3)}) (span 1 1) (layer {_q(ln)}) '
                f'(uuid "{_uuidmod.uuid4()}") (effects (font (size {_f(ts)} {_f(ts)}) (thickness {_f(ts * 0.15)})) '
                f'(justify left top)))')
            xx += cw[ci]
        yy += rh[ri]
    tid = str(_uuidmod.uuid4())
    stroke = f"(stroke (width {_f(lw)}) (type solid))"
    blk = (f'(table (column_count {ncol}) (uuid "{tid}") (layer {_q(ln)}) '
           f'(border (external {yn[bool(border)]}) (header {yn[bool(header)]}) {stroke}) '
           f'(separators (rows {yn[bool(separators)]}) (cols {yn[bool(separators)]}) {stroke}) '
           f'(column_widths {" ".join(_f(v) for v in cw)}) (row_heights {" ".join(_f(v) for v in rh)}) '
           f'(cells {" ".join(cell_txt)}))')
    b = _splice(board_path, [blk], tid)
    t = [d for d in b.GetDrawings() if _u(d) == tid][0]
    return {"uuid": tid, "rows": len(texts), "columns": ncol, "bbox_mm": _box(t.GetBoundingBox()), "layer": ln}


def _image_kind(data: bytes) -> str:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if data[:2] == b"BM":
        return "bmp"
    raise ValueError("The image must be a PNG, JPEG or BMP file")


@mcp.tool()
def add_reference_image(board_path: str, image_path: str, x_mm: float, y_mm: float, width_mm: float | None = None,
                        layer: str = "Dwgs.User") -> dict:
    """Place a reference image (PNG / JPEG / BMP: a mechanical drawing, an old board's photo to trace
    over) centred at (x, y) on a drawing or user layer; width_mm scales it (aspect kept). It is a
    drawing aid: it is not plotted to Gerbers. The image is embedded in the board file."""
    b = load(board_path)
    ip = Path(_str(image_path, "image_path"))
    try:
        there = ip.is_file()
    except OSError as e:        # a name longer than the disk allows
        raise FileNotFoundError(f"No image {str(ip)[:200]}: {e.strerror}") from None
    if not there:
        raise FileNotFoundError(f"No image {ip}")
    data = ip.read_bytes()
    if len(data) > 20 * 1024 * 1024:
        raise ValueError("Image larger than 20 MB")
    _image_kind(data)
    x, y = _xy([x_mm, y_mm], "position")
    w = _num(width_mm, "width_mm", 0.1, 2000) if width_mm is not None else None
    lid = _check_pos_layer(b, layer)
    ln = _canon(lid)
    b64 = base64.b64encode(data).decode("ascii")
    chunks = " ".join(f'"{b64[i:i + 76]}"' for i in range(0, len(b64), 76))
    iid = str(_uuidmod.uuid4())

    def blk(scale):
        return f'(image (at {_f(x)} {_f(y)}) (layer {_q(ln)}) (scale {scale:.8g}) (uuid "{iid}") (data {chunks}))'
    p = Path(board_path)
    before = p.read_bytes()
    b = _splice(board_path, [blk(1.0)], iid)
    im = [d for d in b.GetDrawings() if _u(d) == iid][0]
    native = mm(im.GetBoundingBox().GetWidth())
    if w is not None and native > 0 and abs(native - w) > 1e-4:
        write_bytes(p, before)
        forget(board_path)
        b = _splice(board_path, [blk(w / native)], iid)
        im = [d for d in b.GetDrawings() if _u(d) == iid][0]
    return {"uuid": iid, "bbox_mm": _box(im.GetBoundingBox()), "layer": ln}


_SHAPE_KIND = {pcbnew.SHAPE_T_SEGMENT: "segment", pcbnew.SHAPE_T_RECTANGLE: "rect", pcbnew.SHAPE_T_ARC: "arc",
               pcbnew.SHAPE_T_CIRCLE: "circle", pcbnew.SHAPE_T_POLY: "polygon", pcbnew.SHAPE_T_BEZIER: "bezier"}
_CLASS_KIND = {"PCB_TEXT": "text", "PCB_TEXTBOX": "textbox", "PCB_TABLE": "table", "PCB_REFERENCE_IMAGE": "image"}


def _gkind(d) -> str:
    if isinstance(d, pcbnew.PCB_SHAPE) and d.GetClass() == "PCB_SHAPE":
        return _SHAPE_KIND.get(d.GetShape(), "other")
    c = d.GetClass()
    if c.startswith("PCB_DIM"):
        return "dimension"
    return _CLASS_KIND.get(c, c.lower())


@mcp.tool()
def edit_graphic(board_path: str, uuid: str, layer: str | None = None, line_width_mm: float | None = None,
                 start_mm: list[float] | None = None, end_mm: list[float] | None = None,
                 center_mm: list[float] | None = None, radius_mm: float | None = None, filled: bool | None = None,
                 move_mm: list[float] | None = None) -> dict:
    """Edit a board drawing by uuid (list_graphics): layer, line width, end points of a line or a
    rectangle's corners (start_mm / end_mm), a circle's centre / radius, filled (rect / circle /
    polygon), or move_mm [dx, dy] for any drawing (texts, tables and images too)."""
    b = load(board_path)
    d = _by_uuid(b, [uuid], ("drawings",))[0]
    k = _gkind(d)
    acts = []
    if layer is not None:
        lid = _layer(b, layer)
        acts.append(lambda: d.SetLayer(lid))
    shape = isinstance(d, pcbnew.PCB_SHAPE) and d.GetClass() == "PCB_SHAPE"
    if (line_width_mm, start_mm, end_mm, center_mm, radius_mm, filled) != (None,) * 6 and not shape:
        raise ValueError(f"{uuid} is a {k}: only layer and move_mm apply")
    if line_width_mm is not None:
        w = _num(line_width_mm, "line_width_mm", 0, 50)
        acts.append(lambda: d.SetWidth(iu(w)))
    if start_mm is not None or end_mm is not None:
        if k not in ("segment", "rect"):
            raise ValueError(f"start_mm / end_mm apply to lines and rectangles, not a {k}")
        s = _xy(start_mm, "start_mm") if start_mm is not None else None
        e = _xy(end_mm, "end_mm") if end_mm is not None else None
        if s:
            acts.append(lambda: d.SetStart(pt(*s)))
        if e:
            acts.append(lambda: d.SetEnd(pt(*e)))
    if center_mm is not None or radius_mm is not None:
        if k != "circle":
            raise ValueError(f"center_mm / radius_mm apply to circles, not a {k}")
        c = d.GetCenter()
        cx, cy = _xy(center_mm, "center_mm") if center_mm is not None else (mm(c.x), mm(c.y))
        r = _num(radius_mm, "radius_mm", 0.001, 1000) if radius_mm is not None else mm(d.GetRadius())
        _xy([cx + r, cy], "circle edge")
        acts.append(lambda: (d.SetStart(pt(cx, cy)), d.SetEnd(pt(cx + r, cy))))
    if filled is not None:
        if k not in ("rect", "circle", "polygon"):
            raise ValueError(f"Only rectangles, circles and polygons can be filled, not a {k}")
        acts.append(lambda: d.SetFilled(bool(filled)))
    if move_mm is not None:
        dx, dy = _xy(move_mm, "move_mm")
        bb = _box(d.GetBoundingBox())
        _xy([bb[0] + dx, bb[1] + dy], "moved drawing")
        _xy([bb[2] + dx, bb[3] + dy], "moved drawing")
        acts.append(lambda: d.Move(pcbnew.VECTOR2I(iu(dx), iu(dy))))
    if not acts:
        raise ValueError("Nothing to change")
    for a in acts:
        a()
    save(b, board_path)
    out = {"uuid": uuid, "kind": k, "layer": _canon(d.GetLayer()), "bbox_mm": _box(d.GetBoundingBox())}
    if shape:
        out["line_width_mm"] = mm(d.GetWidth())
    return out


_GKINDS = ("segment", "rect", "arc", "circle", "polygon", "bezier", "text", "textbox", "dimension", "table", "image")


@mcp.tool()
def delete_graphics(board_path: str, layer: str | None = None, kinds: list[str] | None = None,
                    rect_mm: list[float] | None = None) -> dict:
    """Delete board drawings in bulk: all on a layer (layer='Edge.Cuts' clears the outline), of some
    kinds (segment, rect, arc, circle, polygon, bezier, text, textbox, dimension, table, image) and/or
    lying entirely inside rect_mm [x0,y0,x1,y1]. At least one filter is required; footprint graphics are
    never touched."""
    b = load(board_path)
    if layer is None and not kinds and rect_mm is None:
        raise ValueError("Give layer, kinds and/or rect_mm (refusing to delete every drawing)")
    lid = _layer(b, layer) if layer is not None else None
    if kinds is not None:
        if not isinstance(kinds, list) or any(k not in _GKINDS for k in kinds):
            raise ValueError(f"kinds: a list of {_GKINDS}")
    box = _rect(rect_mm) if rect_mm is not None else None
    gone = []
    for d in list(b.GetDrawings()):
        if lid is not None and d.GetLayer() != lid:
            continue
        if kinds and _gkind(d) not in kinds:
            continue
        if box:
            x0, y0, x1, y1 = _box(d.GetBoundingBox())
            if not (x0 >= box[0] and y0 >= box[1] and x1 <= box[2] and y1 <= box[3]):
                continue
        gone.append(_u(d))
        b.Delete(d)
    if gone:
        save(b, board_path)
    return {"deleted": gone}


# ============================================================================= design rules
def _dru(board_path) -> Path:
    load(board_path)
    return Path(board_path).with_suffix(".kicad_dru")


def _without_rules(text: str, pred) -> str:
    """text minus every top-level (rule "name" ...) block whose name pred() accepts."""
    out, i = [], 0
    for m in re.finditer(r'\(rule\s+"?([^"\s)]+)"?', text):
        if m.start() < i:
            continue
        from ..kicad.sexpr import block_end
        end = block_end(text, m.start())
        if pred(m.group(1)):
            out.append(text[i:m.start()].rstrip(" \t"))
            i = end
            while i < len(text) and text[i] in "\r\n":
                i += 1
    out.append(text[i:])
    return "".join(out)


def _write_dru(board_path, body_old: str, new_block: str) -> Path:
    check_not_open(board_path)
    dru = _dru(board_path)
    lines = [l for l in body_old.splitlines() if not l.strip().startswith("(version")]
    rest = "\n".join(lines).strip()
    text = "(version 1)\n" + (rest + "\n" if rest else "") + (new_block.strip() + "\n" if new_block else "")
    from ..kicad.sexpr import parse
    parse("(" + "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#")) + ")")
    write_bytes(dru, text.encode("utf-8"))
    return dru


@mcp.tool()
def add_layer_rule(board_path: str, layer: str, min_track_width_mm: float | None = None,
                   min_clearance_mm: float | None = None, min_via_diameter_mm: float | None = None,
                   min_via_drill_mm: float | None = None, min_annular_width_mm: float | None = None) -> dict:
    """Per-layer design rule (KiCad custom rule with a layer clause): minimum track width, clearance,
    via diameter, via / hole drill and annular ring on one copper layer, e.g. coarser outer layers.
    Running it again for the same layer replaces that layer's rule; DRC checks it on the next run."""
    b = load(board_path)
    lid = _layer(b, layer)
    if lid not in _copper_ids(b):
        raise ValueError(f"{layer} is not a copper layer of this board")
    cons = []
    for v, kw, what in ((min_track_width_mm, "track_width", "min_track_width_mm"),
                        (min_clearance_mm, "clearance", "min_clearance_mm"),
                        (min_via_diameter_mm, "via_diameter", "min_via_diameter_mm"),
                        (min_via_drill_mm, "hole_size", "min_via_drill_mm"),
                        (min_annular_width_mm, "annular_width", "min_annular_width_mm")):
        if v is not None:
            cons.append(f"\t(constraint {kw} (min {_f(_num(v, what, 0, 50))}mm))")
    if not cons:
        raise ValueError("Give at least one minimum")
    name = f"kmcp_layer_{_canon(lid).replace('.', '_')}"
    rule = f'(rule "{name}"\n\t(layer "{_canon(lid)}")\n' + "\n".join(cons) + ")"
    dru = _dru(board_path)
    old = dru.read_text(encoding="utf-8") if dru.exists() else ""
    path = _write_dru(board_path, _without_rules(old, lambda n: n == name), rule)
    return {"rule": name, "file": str(path), "constraints": [c.strip() for c in cons]}


def _vrange(v, what):
    if isinstance(v, (list, tuple)):
        if len(v) != 2:
            raise ValueError(f"{what}: a voltage or [min, max]")
        lo, hi = (_num(x, what, -1e6, 1e6) for x in v)
        return (min(lo, hi), max(lo, hi))
    x = _num(v, what, -1e6, 1e6)
    return (x, x)


def _check_spacing(spacing):
    if not isinstance(spacing, list) or not spacing:
        raise ValueError("spacing must be a list of [working_voltage, clearance_mm] or [V, clearance_mm, creepage_mm]")
    rows = []
    for r in spacing:
        if not isinstance(r, (list, tuple)) or len(r) not in (2, 3):
            raise ValueError(f"spacing row {r!r}: [V, clearance_mm] or [V, clearance_mm, creepage_mm]")
        v = _num(r[0], "spacing voltage", 0, 1e6)
        c = _num(r[1], "spacing clearance_mm", 0.001, 100)
        cr = _num(r[2], "spacing creepage_mm", 0.001, 200) if len(r) == 3 and r[2] is not None else None
        rows.append((v, c, cr))
    rows.sort()
    if len({r[0] for r in rows}) != len(rows):
        raise ValueError("Two spacing rows have the same voltage")
    seen_creep = False
    for v, c, cr in rows:
        if cr is None and seen_creep:
            raise ValueError("Once a row gives a creepage, every higher row must too")
        seen_creep = seen_creep or cr is not None
    return rows


def _voltage_pairs(classes, spacing, other_v=0.0, pairs=None):
    """{(classA, classB or '*'): (working voltage, clearance, creepage)}; '*' = every other net."""
    if not isinstance(classes, dict) or not classes:
        raise ValueError("classes must be {net_class: voltage or [min, max]}")
    rows = _check_spacing(spacing)
    rng = {}
    for n, v in classes.items():
        if not isinstance(n, str) or not re.match(r"^[A-Za-z0-9_.+\-/]{1,64}$", n):
            raise ValueError(f"Net class name {n!r}: letters, digits and _ . + - / only")
        rng[n] = _vrange(v, f"classes[{n}]")
    o = _vrange(other_v, "other_nets_voltage")
    over = {}
    for p in pairs or []:
        if not isinstance(p, dict) or {"a", "b", "voltage"} - set(p):
            raise ValueError('pairs: [{"a": class, "b": class, "voltage": V}]')
        if p["a"] not in rng or p["b"] not in rng:
            raise KeyError(f"pairs names a class not in classes: {p}")
        over[tuple(sorted((p["a"], p["b"])))] = _num(p["voltage"], "pair voltage", 0, 1e6)

    def need(w):
        for v, c, cr in rows:
            if v >= w - 1e-9:
                return c, cr
        raise ValueError(f"Working voltage {w:g} V is above the spacing table's last row {rows[-1][0]:g} V")
    names = sorted(rng)
    out = {}
    for i, a in enumerate(names):
        for bn in names[i + 1:]:
            ra, rb = rng[a], rng[bn]
            w = over.get((a, bn), max(abs(ra[1] - rb[0]), abs(rb[1] - ra[0])))
            out[(a, bn)] = (w, *need(w))
        w = max(abs(rng[a][1] - o[0]), abs(o[1] - rng[a][0]))
        out[(a, "*")] = (w, *need(w))
    return out


_VBEGIN = "# BEGIN kicad_mcp voltage clearance - managed by set_voltage_clearance_rules"
_VEND = "# END kicad_mcp voltage clearance"


@mcp.tool()
def set_voltage_clearance_rules(board_path: str, classes: dict, spacing: list, pairs: list[dict] | None = None,
                                other_nets_voltage: float | list[float] = 0.0) -> dict:
    """Clearance (and creepage) rules graded by the working voltage between net classes, written as a
    managed block in <board>.kicad_dru. classes: {class: volts, or [min, max] for a node that swings,
    e.g. a switch node [0, 400]}, all against one reference. Working voltage between two classes =
    max(|maxA - minB|, |maxB - minA|). spacing: [[V, clearance_mm(, creepage_mm)], ...] from your
    standard (IPC-2221, IEC 60664 ...) - the first row at or above the working voltage applies. pairs
    [{"a","b","voltage"}] set a pair directly (isolation barriers). One rule per pair plus one per class
    against all other nets (at other_nets_voltage). Re-running replaces the block. Note a custom rule
    overrides the net class clearance for those pairs."""
    load(board_path)
    table = _voltage_pairs(classes, spacing, other_nets_voltage, pairs)
    names = sorted(classes)
    rules = []
    for (a, bn), (w, c, cr) in sorted(table.items()):
        if bn == "*":
            others = " && ".join(f"!B.hasNetclass('{n}')" for n in names)
            cond = f"A.hasNetclass('{a}') && {others}"
            rname = f"kmcp_v_{a}_other"
        else:
            cond = f"(A.hasNetclass('{a}') && B.hasNetclass('{bn}')) || (A.hasNetclass('{bn}') && B.hasNetclass('{a}'))"
            rname = f"kmcp_v_{a}_{bn}"
        cons = f"\t(constraint clearance (min {_f(c)}mm))"
        if cr is not None:
            cons += f"\n\t(constraint creepage (min {_f(cr)}mm))"
        rules.append(f'# working voltage {_f(w)} V\n(rule "{rname}"\n\t(condition "{cond}")\n{cons})')
    block = _VBEGIN + "\n" + "\n".join(rules) + "\n" + _VEND
    dru = _dru(board_path)
    old = dru.read_text(encoding="utf-8") if dru.exists() else ""
    if _VBEGIN in old and _VEND in old:
        i, j = old.index(_VBEGIN), old.index(_VEND) + len(_VEND)
        old = old[:i] + old[j:]
    path = _write_dru(board_path, old, block)
    warn = []
    try:
        known = {c.get("name") for c in json.loads(_pro(board_path).read_text(encoding="utf-8"))
                 .get("net_settings", {}).get("classes", [])}
        warn = [f"net class {n!r} is not defined in the project" for n in names if n not in known]
    except (OSError, ValueError):
        pass
    return {"file": str(path), "rules": len(rules), "warnings": warn,
            "pairs": [{"a": a, "b": bn if bn != "*" else "other nets", "working_v": w, "clearance_mm": c,
                       "creepage_mm": cr} for (a, bn), (w, c, cr) in sorted(table.items())]}


# ============================================================================= DRC report / exclusions
def _drc_json(board_path, refill=False) -> dict:
    load(board_path)
    tmp = Path(tempfile.mkdtemp(prefix="kmcp_drc_"))
    try:
        out = tmp / "drc.json"
        extra = ["--refill-zones", "--save-board"] if refill else []
        if refill:
            check_not_open(board_path)
        cli("pcb", "drc", "--format", "json", "--severity-all", "--units", "mm", *extra, "-o", str(out),
            str(board_path))
        return json.loads(out.read_text(encoding="utf-8"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        if refill:
            forget(board_path)


@mcp.tool()
def drc_violations(board_path: str, severity: str = "all", types: list[str] | None = None, max_items: int = 50,
                   refill_zones: bool = False) -> dict:
    """DRC violations with their type, severity, item uuids and positions, filtered by severity
    ('error', 'warning', 'excluded' or 'all') and type (e.g. ['clearance', 'courtyards_overlap']).
    count leaves excluded ones out (excluded counts them); index is the position in the full report
    (exclude_drc_violations takes it)."""
    rep = _drc_json(board_path, refill_zones)
    rows = [violation_row(i, v) for i, v in picked(rep.get("violations", []), severity, types)]
    n = max(0, min(int(max_items), 10000))
    live = [r for r in rows if not r["excluded"]]
    return {"count": len(live), "excluded": len(rows) - len(live), "by_type": dict(Counter(r["type"] for r in live)),
            "unconnected": len(rep.get("unconnected_items", [])), "violations": first(rows, n), "truncated": len(rows) > n}


_NIL = "00000000-0000-0000-0000-000000000000"


def _uuid_map(b) -> dict:
    m = {}
    for t in b.GetTracks():
        m[_u(t)] = t
    for d in b.GetDrawings():
        m[_u(d)] = d
    for z in b.Zones():
        m[_u(z)] = z
    for fp in b.GetFootprints():
        m[_u(fp)] = fp
        for p in fp.Pads():
            m[_u(p)] = p
        for f in fp.GetFields():
            m[_u(f)] = f
        for g in fp.GraphicalItems():
            m[_u(g)] = g
        for z in fp.Zones():
            m[_u(z)] = z
    return m


def _shapes_for(it, vtype):
    """{layer: SHAPE_POLY_SET} of an item as the DRC check sees it."""
    out = {}
    if isinstance(it, pcbnew.FOOTPRINT):
        for lid in (pcbnew.F_CrtYd, pcbnew.B_CrtYd):
            ps = _courtyard(it, lid)
            if ps.OutlineCount():
                out[lid] = ps
        if out and "courtyard" in (vtype or ""):
            return out
        for p in it.Pads():
            for lid in p.GetLayerSet().Seq():
                out.setdefault(lid, pcbnew.SHAPE_POLY_SET()).Append(_item_poly(p, lid))
        return out
    try:
        lids = list(it.GetLayerSet().Seq())
    except Exception:
        lids = [it.GetLayer()]
    for lid in lids[:8]:
        out[lid] = _item_poly(it, lid)
    return out


def _candidates(b, umap, v, cap):
    """Possible marker positions (nm) for a DRC violation, most likely first."""
    items = [umap.get(i.get("uuid")) for i in v.get("items", [])]
    uids = [i.get("uuid") or _NIL for i in v.get("items", [])]
    pts = []

    def add(x, y):
        pts.append((int(round(x)), int(round(y))))
    for i in v.get("items", []):
        if "pos" in i:
            add(i["pos"]["x"] * 1e6, i["pos"]["y"] * 1e6)
    shapes = [_shapes_for(it, v.get("type")) if it is not None else {} for it in items]
    if len(shapes) >= 2:
        common = set(shapes[0]) & set(shapes[1])
        for lid in common:
            inter = pcbnew.SHAPE_POLY_SET(shapes[0][lid])
            inter.BooleanIntersection(shapes[1][lid])
            if inter.OutlineCount():
                bb = inter.BBox()
                for x, y in ((bb.GetRight(), bb.GetTop()), (bb.GetLeft(), bb.GetTop()), (bb.GetRight(), bb.GetBottom()),
                             (bb.GetLeft(), bb.GetBottom()), (bb.Centre().x, bb.Centre().y)):
                    add(x, y)
                for ring in _poly_rings(inter):
                    for x, y in ring:
                        add(x * 1e6, y * 1e6)
            d, p, q = _rings_rings(_poly_rings(shapes[0][lid]), _poly_rings(shapes[1][lid]))
            if p is not None:
                add(p[0] * 1e6, p[1] * 1e6)
                add(q[0] * 1e6, q[1] * 1e6)
                add((p[0] + q[0]) * 5e5, (p[1] + q[1]) * 5e5)
    for it in items:
        if it is None:
            continue
        for meth in ("GetPosition", "GetStart", "GetEnd", "GetCenter"):
            try:
                p = getattr(it, meth)()
                add(p.x, p.y)
            except Exception:
                pass
        bb = it.GetBoundingBox()
        add(bb.Centre().x, bb.Centre().y)
    seen, uniq = set(), []
    for p in pts:
        if p not in seen:
            seen.add(p)
            uniq.append(p)
    orders = [(uids[0], uids[1] if len(uids) > 1 else _NIL)]
    if len(uids) > 1:
        orders.append((uids[1], uids[0]))
    keys = [f"{v.get('type')}|{x}|{y}|{a}|{c}" for (x, y) in uniq for a, c in orders]
    return keys[:cap]


def _exclusions(d) -> list:
    return list(((d.get("board") or {}).get("design_settings") or {}).get("drc_exclusions") or [])


def _set_exclusions(board_path, d, rows):
    d.setdefault("board", {}).setdefault("design_settings", {})["drc_exclusions"] = rows
    _write_pro(board_path, d)


@mcp.tool()
def exclude_drc_violations(board_path: str, types: list[str] | None = None, indices: list[int] | None = None,
                           comment: str = "", max_candidates: int = 300) -> dict:
    """Mark DRC violations as excluded (KiCad's 'Exclude this violation', stored in the project with a
    comment): pick them by type and/or index (from drc_violations). KiCad matches an exclusion by the
    violation marker's exact position, which its report does not give, so candidate positions are
    tried and the ones KiCad accepts are kept (one extra DRC run); violations that cannot be matched
    are listed in unmatched and nothing is stored for them."""
    if types is None and indices is None:
        raise ValueError("Give types and/or indices (see drc_violations)")
    if types is not None and (not isinstance(types, list) or not all(isinstance(t, str) for t in types)):
        raise TypeError("types must be a list of violation types")
    if indices is not None and (not isinstance(indices, list) or not all(isinstance(i, int) and not isinstance(i, bool)
                                                                          for i in indices)):
        raise TypeError("indices must be a list of integers")
    comment = _str(comment, "comment")
    if len(comment) > 500 or "\n" in comment:
        raise ValueError("comment: one line, up to 500 characters")
    cap = int(_num(max_candidates, "max_candidates", 1, 5000))
    b = load(board_path)
    rep = _drc_json(board_path)
    vs = rep.get("violations", [])
    pick = [i for i, v in enumerate(vs) if not v.get("excluded")
            and (types is None or v.get("type") in types) and (indices is None or i in indices)]
    if not pick:
        raise KeyError("No (non-excluded) violation matches")
    umap = _uuid_map(b)
    pro = _pro(board_path)
    original = pro.read_bytes()
    d = json.loads(original.decode("utf-8"))
    existing = _exclusions(d)
    cands = []
    for i in pick:
        for j, k in enumerate(_candidates(b, umap, vs[i], cap)):
            cands.append([k, f"kmcp-candidate {i} {j}"])
    try:
        _set_exclusions(board_path, d, existing + cands)
        rep2 = _drc_json(board_path)
        won = {}
        for v in rep2.get("violations", []):
            c = v.get("comment") or ""
            if v.get("excluded") and c.startswith("kmcp-candidate "):
                vi, cj = (int(x) for x in c.split()[1:3])
                won.setdefault(vi, cands[[k for k, cc in enumerate(cands) if cc[1] == c][0]][0])
        d = json.loads(original.decode("utf-8"))
        keep = [[won[i], comment] for i in pick if i in won]
        _set_exclusions(board_path, d, _exclusions(d) + keep)
    except BaseException:
        write_bytes(pro, original)
        forget(board_path)
        raise
    return {"excluded": len(keep), "keys": [k for k, _ in keep],
            "unmatched": [violation_row(i, vs[i]) for i in pick if i not in won]}


@mcp.tool()
def list_drc_exclusions(board_path: str) -> list[dict]:
    """DRC exclusions stored in the project: violation type, marker position, the items' uuids (and
    whether they still exist on the board), comment."""
    b = load(board_path)
    umap = None
    out = []
    for i, e in enumerate(_exclusions(json.loads(_pro(board_path).read_text(encoding="utf-8")))):
        key, com = (e[0], e[1] if len(e) > 1 else "") if isinstance(e, list) else (str(e), "")
        parts = key.split("|")
        row = {"index": i, "key": key, "comment": com, "type": parts[0]}
        if len(parts) >= 5:
            if umap is None:
                umap = _uuid_map(b)
            try:
                row["at_mm"] = [int(parts[1]) / 1e6, int(parts[2]) / 1e6]
            except ValueError:
                pass
            uu = [u for u in parts[3:5] if u and u != _NIL]
            row["uuids"] = uu
            row["items_exist"] = all(u in umap for u in uu)
        out.append(row)
    return out


@mcp.tool()
def remove_drc_exclusions(board_path: str, indices: list[int] | None = None, types: list[str] | None = None,
                          all: bool = False) -> dict:
    """Remove DRC exclusions (so those violations are reported again): by index (list_drc_exclusions),
    by violation type, or all=True."""
    load(board_path)
    d = json.loads(_pro(board_path).read_text(encoding="utf-8"))
    ex = _exclusions(d)
    if not all and indices is None and types is None:
        raise ValueError("Give indices, types or all=True")
    if indices is not None:
        if not isinstance(indices, list) or not __builtins__ and False:
            raise TypeError("indices must be a list of integers")
        for i in indices:
            if isinstance(i, bool) or not isinstance(i, int):
                raise TypeError("indices must be a list of integers")
            if not 0 <= i < len(ex):
                raise KeyError(f"No exclusion {i} (there are {len(ex)})")
    if types is not None and (not isinstance(types, list) or not all_str(types)):
        raise TypeError("types must be a list of violation types")

    def key(e):
        return e[0] if isinstance(e, list) else str(e)
    keep = [e for i, e in enumerate(ex)
            if not (all or (indices is not None and i in indices) or (types and key(e).split("|")[0] in types))]
    _set_exclusions(board_path, d, keep)
    return {"removed": len(ex) - len(keep), "remaining": len(keep)}


def all_str(xs) -> bool:
    return all(isinstance(x, str) for x in xs)
