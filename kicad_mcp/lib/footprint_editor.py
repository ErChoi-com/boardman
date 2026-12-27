"""Footprint Editor: edit a library footprint in place. Pads (add / array / delete), graphics on any
layer (line, rect, circle, arc, poly, text), a courtyard regenerated from pads + fab, attributes,
description, keywords and 3D models. New footprints (incl. SOIC / QFP / QFN / header patterns)
come from custom_parts.create_footprint; single-pad edits from pcb_more.edit_library_pad.
Every edit is validated before anything changes, saved through pcbnew and rolled back if KiCad
cannot read the result. KiCad's stock libraries are never edited."""
from __future__ import annotations

import math

import pcbnew

from ..app import check_not_open, iu, layer_id, load_footprint, mcp, mm, resolve_fp_lib
from ..kicad.files import write_bytes
from ..pcb.courtyard import courtyard_bbox_mm
from ..pcb.pcb_more import _PAD_SHAPES, _PAD_SHAPE_NAMES, _num, _plan_pad_edit, _resolve_lib_fp, _str

COURTYARD_GRID_MM = 0.01          # courtyard corners rounded outward to this grid (KiCad's KLC rule)
COURTYARD_DEFAULT_MM = 0.25       # IPC-7351 nominal courtyard excess (KLC F5.3)
COURTYARD_LARGE_MM = 0.5          # ... for parts whose body is larger than COURTYARD_LARGE_BODY_MM
COURTYARD_LARGE_BODY_MM = 10.0
COURTYARD_WIDTH_MM = 0.05         # courtyard line width (KLC)
DEFAULT_LINE_MM = {pcbnew.F_SilkS: 0.12, pcbnew.B_SilkS: 0.12, pcbnew.F_Fab: 0.1, pcbnew.B_Fab: 0.1,
                   pcbnew.F_CrtYd: COURTYARD_WIDTH_MM, pcbnew.B_CrtYd: COURTYARD_WIDTH_MM}  # KLC line widths
DEFAULT_LINE_OTHER_MM = 0.1
TEXT_SIZE_MM = 1.0
TEXT_THICK_RATIO = 0.15           # stroke = this x text size (KLC)
ARRAY_MAX = 1000

_TYPES = {"smd": (pcbnew.PAD_ATTRIB_SMD, pcbnew.PAD.SMDMask), "tht": (pcbnew.PAD_ATTRIB_PTH, pcbnew.PAD.PTHMask),
          "npth": (pcbnew.PAD_ATTRIB_NPTH, pcbnew.PAD.UnplatedHoleMask)}
_TYPE_NAMES = {v[0]: k for k, v in _TYPES.items()}
_KINDS = {"line": pcbnew.SHAPE_T_SEGMENT, "rect": pcbnew.SHAPE_T_RECTANGLE, "circle": pcbnew.SHAPE_T_CIRCLE,
          "arc": pcbnew.SHAPE_T_ARC, "poly": pcbnew.SHAPE_T_POLY}
_KIND_NAMES = {v: k for k, v in _KINDS.items()}
_NPTS = {"line": (2, 2), "rect": (2, 2), "circle": (2, 2), "arc": (3, 3), "poly": (3, 10000), "text": (1, 1)}


def _open(footprint, project):
    p = _resolve_lib_fp(footprint, project)
    check_not_open(p)
    fp = pcbnew.FootprintLoad(str(p.parent), p.stem)
    if fp is None:
        raise ValueError(f"KiCad cannot read {p}")
    return p, fp


def _detach(fp, item) -> None:
    """Delete an item from the footprint. Never Remove: a detached pad or shape that Python then
    frees corrupts pcbnew's SWIG type table, and every later footprint load in the server fails."""
    fp.Delete(item)


def _save(p, fp) -> None:
    old = p.read_bytes()
    fp.SetFPID(pcbnew.LIB_ID(p.parent.stem, p.stem))
    try:
        pcbnew.FootprintSave(str(p.parent), fp)
        if pcbnew.FootprintLoad(str(p.parent), p.stem) is None:
            raise RuntimeError(f"pcbnew cannot read {p} after the edit")
    except Exception:
        write_bytes(p, old)
        raise


def _layer(name) -> int:
    """'F.SilkS' or 'F.Silkscreen' style names (KiCad 10 reports the long ones)."""
    return layer_id(None, _str(name, "layer"))


def _pt(v, what):
    if not isinstance(v, (list, tuple)) or len(v) != 2:
        raise ValueError(f"{what} must be [x, y] mm")
    return pcbnew.VECTOR2I(iu(_num(v[0], what, -1000, 1000)), iu(_num(v[1], what, -1000, 1000)))


def _line_width(lid: int) -> float:
    return DEFAULT_LINE_MM.get(lid, DEFAULT_LINE_OTHER_MM)


def _bbox(item):
    """Geometry extent in mm; a drawn shape's stroke is not counted (courtyard rules measure
    line centres)."""
    b = item.GetBoundingBox()
    w = item.GetWidth() / 2 if isinstance(item, pcbnew.PCB_SHAPE) and not item.IsSolidFill() else 0
    return [mm(b.GetLeft() + w), mm(b.GetTop() + w), mm(b.GetRight() - w), mm(b.GetBottom() - w)]


def _graphics(fp):
    return [g for g in fp.GraphicalItems() if isinstance(g, (pcbnew.PCB_SHAPE, pcbnew.PCB_TEXT))]


def _describe(fp) -> dict:
    pads = []
    for q in fp.Pads():
        s, d, at = q.GetSize(pcbnew.F_Cu), q.GetDrillSize(), q.GetPosition()
        pads.append({"number": q.GetNumber(), "type": _TYPE_NAMES.get(q.GetAttribute(), "other"),
                     "shape": _PAD_SHAPE_NAMES.get(q.GetShape(pcbnew.F_Cu), "other"),
                     "at_mm": [mm(at.x), mm(at.y)], "size_mm": [mm(s.x), mm(s.y)],
                     "drill_mm": [mm(d.x), mm(d.y)] if d.x else None,
                     "rot": q.GetOrientation().AsDegrees()})
    gr = []
    for i, g in enumerate(_graphics(fp)):
        e = {"index": i, "layer": g.GetLayerName(), "bbox_mm": _bbox(g)}
        if isinstance(g, pcbnew.PCB_TEXT):
            e.update(kind="text", text=g.GetText())
        else:
            e.update(kind=_KIND_NAMES.get(g.GetShape(), "other"), width_mm=mm(g.GetWidth()), fill=g.IsSolidFill())
        gr.append(e)
    a = fp.GetAttributes()
    models = [{"path": m.m_Filename, "offset_mm": [m.m_Offset.x, m.m_Offset.y, m.m_Offset.z],
               "rotate_deg": [m.m_Rotation.x, m.m_Rotation.y, m.m_Rotation.z],
               "scale": [m.m_Scale.x, m.m_Scale.y, m.m_Scale.z]} for m in fp.Models()]
    return {"name": fp.GetFPID().GetLibItemName().wx_str() if fp.GetFPID() else "",
            "description": fp.GetLibDescription(), "keywords": fp.GetKeywords(),
            "attr": "smd" if a & pcbnew.FP_SMD else "tht" if a & pcbnew.FP_THROUGH_HOLE else "other",
            "exclude_from_bom": bool(a & pcbnew.FP_EXCLUDE_FROM_BOM),
            "exclude_from_pos": bool(a & pcbnew.FP_EXCLUDE_FROM_POS_FILES),
            "pads": pads, "graphics": gr, "models": models, "extent_mm": _extent(fp)}


def _extent(fp):
    """Pads + fab / silk-free body extent (no courtyard, no text): what a courtyard must enclose."""
    boxes = [_bbox(q) for q in fp.Pads()]
    boxes += [_bbox(g) for g in _graphics(fp) if isinstance(g, pcbnew.PCB_SHAPE)
              and g.GetLayer() in (pcbnew.F_Fab, pcbnew.B_Fab)]
    if not boxes:
        return None
    return [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)]


@mcp.tool()
def get_library_footprint(footprint: str, project: str | None = None) -> dict:
    """Footprint Editor: a library footprint in full - pads (number, type, shape, at, size, drill,
    rot), graphics (index, kind, layer, bbox, text), attributes, description, keywords, 3D models and
    the pads + fab extent and the courtyard's size. footprint: a .kicad_mod path, or 'Lib:Name' in KiCad's libraries
    or, with project, the project's."""
    if str(footprint).endswith(".kicad_mod") or project is not None:
        p = _resolve_lib_fp(footprint, project)
    else:
        lib, _, name = str(footprint).partition(":")
        load_footprint(footprint)       # names what is missing
        p = resolve_fp_lib(lib) / f"{name}.kicad_mod"
    fp = pcbnew.FootprintLoad(str(p.parent), p.stem)
    if fp is None:
        raise ValueError(f"KiCad cannot read {p}")
    x0, y0, x1, y1 = courtyard_bbox_mm(fp)[0]
    return {"file": str(p), **_describe(fp), "courtyard_mm": [round(x1 - x0, 6), round(y1 - y0, 6)]}


@mcp.tool()
def fp_add_pad(footprint: str, number: str, type: str, shape: str, at_mm: list[float], size_mm: list[float],
               drill_mm: float | list[float] | None = None, rot: float = 0, roundrect_ratio: float | None = None,
               array: dict | None = None, project: str | None = None) -> dict:
    """Footprint Editor: add a pad (type smd / tht / npth; shape rect / circle / oval / roundrect;
    drill needed for tht / npth). array {"count": n, "pitch_mm": [dx, dy]} adds n pads from at_mm,
    numbers counting up from `number` when it is an integer (else all the same number). An npth
    hole has no number (KiCad saves it blank), so `number` is ignored for it."""
    p, fp = _open(footprint, project)
    t = _str(type, "type")
    if t not in _TYPES:
        raise ValueError(f"type must be one of {sorted(_TYPES)}")
    if shape not in _PAD_SHAPES:
        raise ValueError(f"shape must be one of {sorted(_PAD_SHAPES)}")
    if t != "smd" and drill_mm is None:
        raise ValueError(f"a {t} pad needs drill_mm")
    if t == "smd" and drill_mm is not None:
        raise ValueError("an smd pad has no drill")
    num = "" if t == "npth" else _str(number, "number")
    at = _pt(at_mm, "at_mm")
    n, dx, dy = 1, 0.0, 0.0
    if array is not None:
        if not isinstance(array, dict) or set(array) - {"count", "pitch_mm"}:
            raise ValueError('array must be {"count": n, "pitch_mm": [dx, dy]}')
        n = array.get("count")
        if isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= ARRAY_MAX:
            raise ValueError(f"array count must be an integer 1..{ARRAY_MAX}")
        pv = _pt(array.get("pitch_mm"), "pitch_mm")
        dx, dy = mm(pv.x), mm(pv.y)
    r = _num(rot, "rot", -360, 360)
    plans, pads = [], []
    for i in range(n):
        q = pcbnew.PAD(fp)
        attr, mask = _TYPES[t]
        q.SetAttribute(attr)
        q.SetLayerSet(mask())
        q.SetNumber(str(int(num) + i) if num.isdigit() and n > 1 else num)
        q.SetPosition(pcbnew.VECTOR2I(at.x + iu(i * dx), at.y + iu(i * dy)))
        plans.append(_plan_pad_edit(q, size_mm=size_mm, shape=shape, drill_mm=drill_mm, roundrect_ratio=roundrect_ratio))
        pads.append(q)
    for q, apply in zip(pads, plans):
        apply()
        q.SetOrientation(pcbnew.EDA_ANGLE(r, pcbnew.DEGREES_T))
        fp.Add(q)
    _save(p, fp)
    return {"file": str(p), "number": num, "added": n, "pads": len(list(fp.Pads()))}


@mcp.tool()
def fp_delete_pad(footprint: str, pad: str, at_mm: list[float] | None = None, project: str | None = None) -> dict:
    """Footprint Editor: delete every pad numbered `pad`, or only the one at at_mm."""
    p, fp = _open(footprint, project)
    num = _str(pad, "pad")
    hit = [q for q in fp.Pads() if q.GetNumber() == num]
    if at_mm is not None:
        w = _pt(at_mm, "at_mm")
        tol = iu(COURTYARD_GRID_MM)
        hit = [q for q in hit if abs(q.GetPosition().x - w.x) <= tol and abs(q.GetPosition().y - w.y) <= tol]
    if not hit:
        raise KeyError(f"{p.stem} has no pad {num!r}" + (f" at {at_mm}" if at_mm is not None else "")
                       + f"; pads: {sorted({q.GetNumber() for q in fp.Pads()})}")
    for q in hit:
        _detach(fp, q)
    _save(p, fp)
    return {"file": str(p), "deleted": len(hit), "pads": len(list(fp.Pads()))}


@mcp.tool()
def fp_add_graphic(footprint: str, kind: str, layer: str, points_mm: list[list[float]], width_mm: float | None = None,
                   fill: bool = False, text: str | None = None, text_size_mm: float = TEXT_SIZE_MM,
                   project: str | None = None) -> dict:
    """Footprint Editor: draw on any layer. kind: line [a, b] / rect [corner, corner] / circle
    [centre, point on rim] / arc [start, mid, end] / poly [p1, p2, p3, ...] / text [at] (text may use
    ${REFERENCE}, ${VALUE}). width_mm defaults by layer (silk 0.12, fab 0.1, courtyard 0.05)."""
    p, fp = _open(footprint, project)
    k = _str(kind, "kind")
    if k not in _NPTS:
        raise ValueError(f"kind must be one of {sorted(_NPTS)}")
    lid = _layer(layer)
    if not isinstance(points_mm, list):
        raise ValueError("points_mm must be a list of [x, y]")
    lo, hi = _NPTS[k]
    if not lo <= len(points_mm) <= hi:
        raise ValueError(f"{k} needs {lo}{'' if lo == hi else '+'} points, got {len(points_mm)}")
    pts = [_pt(v, "point") for v in points_mm]
    w = _line_width(lid) if width_mm is None else _num(width_mm, "width_mm", 0, 100)
    if k == "text":
        s = _num(text_size_mm, "text_size_mm", 0.1, 100)
        g = pcbnew.PCB_TEXT(fp)
        g.SetText(_str(text, "text"))
        g.SetPosition(pts[0])
        g.SetTextSize(pcbnew.VECTOR2I(iu(s), iu(s)))
        g.SetTextThickness(iu(s * TEXT_THICK_RATIO))
    else:
        if text is not None:
            raise ValueError("text is only for kind='text'")
        if k in ("line", "rect", "circle") and pts[0] == pts[1]:
            raise ValueError(f"{k} has zero size")
        g = pcbnew.PCB_SHAPE(fp)
        g.SetShape(_KINDS[k])
        if k == "arc":
            g.SetArcGeometry(*pts)
        elif k == "poly":
            g.SetPolyPoints(pcbnew.VECTOR_VECTOR2I(pts))
        else:
            g.SetStart(pts[0])
            g.SetEnd(pts[1])
        g.SetWidth(iu(w))
        g.SetFilled(bool(fill))
    g.SetLayer(lid)
    fp.Add(g)
    _save(p, fp)
    return {"file": str(p), "kind": k, "layer": g.GetLayerName(), "index": len(_graphics(fp)) - 1}


@mcp.tool()
def fp_delete_graphic(footprint: str, index: int, project: str | None = None) -> dict:
    """Footprint Editor: delete graphic number `index` (as get_library_footprint lists them)."""
    p, fp = _open(footprint, project)
    g = _graphics(fp)
    if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(g):
        raise ValueError(f"index must be 0..{len(g) - 1}")
    _detach(fp, g[index])
    _save(p, fp)
    return {"file": str(p), "graphics": len(g) - 1}


@mcp.tool()
def fp_regenerate_courtyard(footprint: str, clearance_mm: float | None = None, project: str | None = None) -> dict:
    """Footprint Editor: replace the F.CrtYd lines with one rectangle round the pads and fab
    outline plus clearance_mm (default 0.25, or 0.5 for bodies over 10 mm), corners on 0.01 mm."""
    p, fp = _open(footprint, project)
    ex = _extent(fp)
    if ex is None:
        raise ValueError(f"{p.stem} has no pads or fab lines to put a courtyard round")
    if clearance_mm is None:
        big = max(ex[2] - ex[0], ex[3] - ex[1]) > COURTYARD_LARGE_BODY_MM
        cl = COURTYARD_LARGE_MM if big else COURTYARD_DEFAULT_MM
    else:
        cl = _num(clearance_mm, "clearance_mm", 0, 100)
    g_ = COURTYARD_GRID_MM
    box = [math.floor(round((ex[0] - cl) / g_, 6)) * g_, math.floor(round((ex[1] - cl) / g_, 6)) * g_,
           math.ceil(round((ex[2] + cl) / g_, 6)) * g_, math.ceil(round((ex[3] + cl) / g_, 6)) * g_]
    old = [g for g in _graphics(fp) if g.GetLayer() == pcbnew.F_CrtYd]
    for g in old:
        _detach(fp, g)
    s = pcbnew.PCB_SHAPE(fp)
    s.SetShape(pcbnew.SHAPE_T_RECTANGLE)
    s.SetStart(pcbnew.VECTOR2I(iu(box[0]), iu(box[1])))
    s.SetEnd(pcbnew.VECTOR2I(iu(box[2]), iu(box[3])))
    s.SetWidth(iu(COURTYARD_WIDTH_MM))
    s.SetLayer(pcbnew.F_CrtYd)
    fp.Add(s)
    _save(p, fp)
    return {"file": str(p), "clearance_mm": cl, "removed": len(old), "bbox_mm": _bbox(s)}


@mcp.tool()
def fp_set_properties(footprint: str, attr: str | None = None, exclude_from_bom: bool | None = None,
                      exclude_from_pos: bool | None = None, description: str | None = None,
                      keywords: str | None = None, model: dict | None = None, clear_models: bool = False,
                      project: str | None = None) -> dict:
    """Footprint Editor: attributes (attr smd / tht / other, exclude_from_bom, exclude_from_pos),
    description, keywords, and a 3D model {"path", "offset_mm": [x,y,z], "rotate_deg": [x,y,z],
    "scale": [x,y,z]} added (clear_models=True removes the existing ones first)."""
    p, fp = _open(footprint, project)
    a = fp.GetAttributes()
    if attr is not None:
        if attr not in ("smd", "tht", "other"):
            raise ValueError("attr must be smd, tht or other")
        a &= ~(pcbnew.FP_SMD | pcbnew.FP_THROUGH_HOLE)
        a |= {"smd": pcbnew.FP_SMD, "tht": pcbnew.FP_THROUGH_HOLE, "other": 0}[attr]
    for flag, bit in ((exclude_from_bom, pcbnew.FP_EXCLUDE_FROM_BOM), (exclude_from_pos, pcbnew.FP_EXCLUDE_FROM_POS_FILES)):
        if flag is not None:
            if not isinstance(flag, bool):
                raise ValueError("exclude flags must be true / false")
            a = (a | bit) if flag else (a & ~bit)
    m3 = None
    if model is not None:
        if not isinstance(model, dict) or set(model) - {"path", "offset_mm", "rotate_deg", "scale"}:
            raise ValueError('model must be {"path", "offset_mm", "rotate_deg", "scale"}')
        m3 = pcbnew.FP_3DMODEL()
        m3.m_Filename = _str(model.get("path"), "model path")
        for key, attr_, dflt in (("offset_mm", "m_Offset", 0.0), ("rotate_deg", "m_Rotation", 0.0), ("scale", "m_Scale", 1.0)):
            v = model.get(key, [dflt] * 3)
            if not isinstance(v, (list, tuple)) or len(v) != 3:
                raise ValueError(f"model {key} must be [x, y, z]")
            setattr(m3, attr_, pcbnew.VECTOR3D(*[_num(x, f"model {key}", -1e4, 1e4) for x in v]))
    fp.SetAttributes(a)
    if description is not None:
        fp.SetLibDescription(_str(description, "description") if description else "")
    if keywords is not None:
        fp.SetKeywords(keywords)
    if clear_models:
        fp.Models().clear()
    if m3 is not None:
        fp.Add3DModel(m3)
    _save(p, fp)
    return {"file": str(p), **{k: v for k, v in _describe(fp).items() if k in ("attr", "exclude_from_bom",
                                                                               "exclude_from_pos", "models")}}
