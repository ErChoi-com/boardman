"""Schematic graphics, assembly variants, pin electrical types, refreshing embedded library symbols
and bulk field edits.

After the feature list of mixelpixx/KiCAD-MCP-Server (MIT): its schematic drawing tools
(rectangles, circles, arcs, polylines), set-pin-type, update-symbol-from-library and bulk
field / BOM-variant tools. No clone of that repository was available while this was written, so
the code is written fresh here against KiCad 10.0's own file format.

File formats checked against kicad-cli 10.0.8 (`sch upgrade --force` re-saves what it read):

* Graphics are top-level (rectangle (start) (end) ...), (circle (center) (radius) ...),
  (arc (start) (mid) (end) ...) and (polyline (pts (xy ..) ...) ...), each with (stroke (width)
  (type) [(color r g b a)]), (fill (type none|outline|background|color) [(color r g b a)]) and a uuid.
* Assembly variants are native in KiCad 10: each symbol instance (path ...) may hold
  (variant (name "X") (dnp yes) (in_bom no) (on_board no) (in_pos_files no) (exclude_from_sim yes)
  (field (name "Value") (value "22k"))), and `kicad-cli sch export bom --variant X` honours them.
  KiCad lists variants that occur in the instance data; this module keeps a registry (names and
  descriptions) in the .kicad_pro under "kicad_mcp" -> "variants", so a variant with no overrides
  yet still exists. (KiCad's own "schematic.variants" list in the .kicad_pro is left alone: its
  item format is undocumented.)
"""
from __future__ import annotations

import csv
import json
import re
from pathlib import Path

from . import hierarchy as H
from ..kicad import sexpr as S
from ..kicad.files import read_text, write_text
from ..kicad.given import one_line as _text, to_number as _num
from ..app import check_not_open, cli, mcp
from .schematic import Sch, _lib_file, _lib_key, _lib_pins, _prop, _resolve_symbol, _uuid

KINDS = ("rectangle", "circle", "arc", "polyline")
LIST_KINDS = KINDS + ("bezier",)
STROKE_TYPES = ("default", "solid", "dash", "dot", "dash_dot", "dash_dot_dot")
FILL_TYPES = ("none", "outline", "background", "color")
PIN_TYPES = ("input", "output", "bidirectional", "tri_state", "passive", "free", "unspecified", "power_in",
             "power_out", "open_collector", "open_emitter", "no_connect")
LIMIT_MM = 5000.0
_CTRL = re.compile(r"[\x00-\x1f\x7f]")


# ----------------------------------------------------------------------------- validation helpers
def _xy(p, what: str) -> tuple[float, float]:
    if not isinstance(p, (list, tuple)) or len(p) != 2:
        raise ValueError(f"{what} must be [x, y] in mm, got {p!r}")
    return _num(p[0], f"{what} x"), _num(p[1], f"{what} y")


def _color(c, what: str) -> tuple:
    if not isinstance(c, (list, tuple)) or len(c) not in (3, 4):
        raise ValueError(f"{what} must be [r, g, b] or [r, g, b, a] (0-255, alpha 0-1), got {c!r}")
    r, g, b = (int(_num(x, what, 0, 255)) for x in c[:3])
    a = _num(c[3], f"{what} alpha", 0, 1) if len(c) == 4 else 1.0
    return r, g, b, a


def _style(stroke_width_mm, stroke_type, stroke_color, fill, fill_color) -> str:
    w = _num(stroke_width_mm, "stroke_width_mm", 0, 50)
    if stroke_type not in STROKE_TYPES:
        raise ValueError(f"stroke_type must be one of {STROKE_TYPES}")
    if fill not in FILL_TYPES:
        raise ValueError(f"fill must be one of {FILL_TYPES}")
    if fill == "color" and fill_color is None:
        raise ValueError("fill='color' needs fill_color [r, g, b, a]")
    sc = ""
    if stroke_color is not None:
        r, g, b, a = _color(stroke_color, "stroke_color")
        sc = f"\n\t\t\t(color {r} {g} {b} {S.fmt(a)})"
    fc = ""
    if fill_color is not None:
        if fill != "color":
            raise ValueError("fill_color only applies with fill='color'")
        r, g, b, a = _color(fill_color, "fill_color")
        fc = f"\n\t\t\t(color {r} {g} {b} {S.fmt(a)})"
    return (f"\t\t(stroke\n\t\t\t(width {S.fmt(w)})\n\t\t\t(type {stroke_type}){sc}\n\t\t)\n"
            f"\t\t(fill\n\t\t\t(type {fill}){fc}\n\t\t)\n")


def _add_graphic(schematic_path: str, head: str, geometry: str, style: str) -> dict:
    sch = Sch(schematic_path)
    uid = _uuid()
    sch.insert(f"({head}\n{geometry}{style}\t\t(uuid {S.q(uid)})\n\t)")
    sch.save()
    g = next(g for g in list_schematic_graphics(schematic_path) if g["uuid"] == uid)
    return g


# ----------------------------------------------------------------------------- graphics tools
@mcp.tool()
def add_schematic_graphic(schematic_path: str, kind: str, points_mm: list[list[float]], radius_mm: float | None = None,
                          closed: bool = False, stroke_width_mm: float = 0, stroke_type: str = "default",
                          stroke_color: list[float] | None = None, fill: str = "none",
                          fill_color: list[float] | None = None) -> dict:
    """Draw on a schematic sheet; it connects nothing. kind and its points_mm [[x, y], ...]: 'rectangle' (two corners),
    'circle' (its centre, and radius_mm), 'arc' (start, a point on it, end), 'polyline' (2 or more; closed=True makes a
    polygon). stroke_type: default/solid/dash/dot/dash_dot/dash_dot_dot; stroke_width_mm 0 = default width; fill:
    none/outline/background/color (color needs fill_color [r,g,b,a]); colours are 0-255 with alpha 0-1.
    Returns the shape with its uuid (for delete_schematic_graphics)."""
    need = {"rectangle": 2, "circle": 1, "arc": 3, "polyline": None}
    if kind not in need:
        raise ValueError(f"kind must be one of {', '.join(need)}, got {kind!r}")
    if not isinstance(points_mm, (list, tuple)) or need[kind] not in (None, len(points_mm)):
        raise ValueError(f"a {kind} takes {need[kind] or 'a list of'} point(s) in points_mm, [[x, y], ...]")
    if (kind == "circle") != (radius_mm is not None):
        raise ValueError("a circle needs radius_mm" if kind == "circle" else f"radius_mm is a circle's, not a {kind}'s")
    if closed and kind != "polyline":
        raise ValueError("closed is for a polyline")
    style = (stroke_width_mm, stroke_type, stroke_color, fill, fill_color)
    if kind == "rectangle":
        return add_schematic_rectangle(schematic_path, *points_mm, *style)
    if kind == "circle":
        return add_schematic_circle(schematic_path, points_mm[0], radius_mm, *style)
    if kind == "arc":
        return add_schematic_arc(schematic_path, *points_mm, *style)
    return add_schematic_polyline(schematic_path, points_mm, closed, *style)


@mcp.tool()
def add_schematic_rectangle(schematic_path: str, start_mm: list[float], end_mm: list[float],
                            stroke_width_mm: float = 0, stroke_type: str = "default",
                            stroke_color: list[float] | None = None, fill: str = "none",
                            fill_color: list[float] | None = None) -> dict:
    """Draw a graphic rectangle (not a wire) on a schematic sheet, e.g. to frame a block.
    stroke_type: default/solid/dash/dot/dash_dot/dash_dot_dot; stroke_width_mm 0 = default width;
    fill: none/outline/background/color (color needs fill_color [r,g,b,a]); colours are 0-255 with
    alpha 0-1. Returns the shape with its uuid (for delete_schematic_graphics)."""
    (x0, y0), (x1, y1) = _xy(start_mm, "start_mm"), _xy(end_mm, "end_mm")
    if x0 == x1 or y0 == y1:
        raise ValueError("rectangle has zero width or height")
    style = _style(stroke_width_mm, stroke_type, stroke_color, fill, fill_color)
    geo = f"\t\t(start {S.fmt(x0)} {S.fmt(y0)})\n\t\t(end {S.fmt(x1)} {S.fmt(y1)})\n"
    return _add_graphic(schematic_path, "rectangle", geo, style)


@mcp.tool()
def add_schematic_circle(schematic_path: str, center_mm: list[float], radius_mm: float,
                         stroke_width_mm: float = 0, stroke_type: str = "default",
                         stroke_color: list[float] | None = None, fill: str = "none",
                         fill_color: list[float] | None = None) -> dict:
    """Draw a graphic circle on a schematic sheet (style arguments as add_schematic_rectangle)."""
    cx, cy = _xy(center_mm, "center_mm")
    r = _num(radius_mm, "radius_mm", 0, LIMIT_MM)
    if r <= 0:
        raise ValueError("radius_mm must be > 0")
    style = _style(stroke_width_mm, stroke_type, stroke_color, fill, fill_color)
    geo = f"\t\t(center {S.fmt(cx)} {S.fmt(cy)})\n\t\t(radius {S.fmt(r)})\n"
    return _add_graphic(schematic_path, "circle", geo, style)


@mcp.tool()
def add_schematic_arc(schematic_path: str, start_mm: list[float], mid_mm: list[float], end_mm: list[float],
                      stroke_width_mm: float = 0, stroke_type: str = "default",
                      stroke_color: list[float] | None = None, fill: str = "none",
                      fill_color: list[float] | None = None) -> dict:
    """Draw a graphic arc through three points: start, a point on the arc between them (mid) and end
    (style arguments as add_schematic_rectangle)."""
    s, m, e = _xy(start_mm, "start_mm"), _xy(mid_mm, "mid_mm"), _xy(end_mm, "end_mm")
    cross = (m[0] - s[0]) * (e[1] - s[1]) - (m[1] - s[1]) * (e[0] - s[0])
    if abs(cross) < 1e-6 or s == e:
        raise ValueError("start, mid and end must be three distinct points not on one line")
    style = _style(stroke_width_mm, stroke_type, stroke_color, fill, fill_color)
    geo = "".join(f"\t\t({k} {S.fmt(p[0])} {S.fmt(p[1])})\n" for k, p in (("start", s), ("mid", m), ("end", e)))
    return _add_graphic(schematic_path, "arc", geo, style)


@mcp.tool()
def add_schematic_polyline(schematic_path: str, points_mm: list[list[float]], closed: bool = False,
                           stroke_width_mm: float = 0, stroke_type: str = "default",
                           stroke_color: list[float] | None = None, fill: str = "none",
                           fill_color: list[float] | None = None) -> dict:
    """Draw graphic lines through [[x,y],...] (2 points = a plain graphic line; closed=True returns to
    the first point, making a polygon that can be filled). Not a wire: it connects nothing."""
    if not isinstance(points_mm, (list, tuple)) or not 2 <= len(points_mm) <= 2000:
        raise ValueError("points_mm must be a list of 2..2000 [x, y] points")
    pts = [_xy(p, f"points_mm[{i}]") for i, p in enumerate(points_mm)]
    if closed:
        pts.append(pts[0])
    if len(set(pts)) < 2:
        raise ValueError("polyline needs at least two different points")
    style = _style(stroke_width_mm, stroke_type, stroke_color, fill, fill_color)
    geo = "\t\t(pts\n\t\t\t" + " ".join(f"(xy {S.fmt(x)} {S.fmt(y)})" for x, y in pts) + "\n\t\t)\n"
    return _add_graphic(schematic_path, "polyline", geo, style)


def _graphic_info(head: str, t) -> dict:
    pt = lambda k: [float(S.first(t, k)[1]), float(S.first(t, k)[2])] if S.first(t, k) else None
    out = {"kind": str(head), "uuid": S.first(t, "uuid")[1] if S.first(t, "uuid") else None}
    if head == "rectangle":
        out.update(start_mm=pt("start"), end_mm=pt("end"))
    elif head == "circle":
        out.update(center_mm=pt("center"), radius_mm=float(S.first(t, "radius")[1]))
    elif head == "arc":
        out.update(start_mm=pt("start"), mid_mm=pt("mid"), end_mm=pt("end"))
    else:
        out["points_mm"] = [[float(xy[1]), float(xy[2])] for xy in S.find(S.first(t, "pts") or [], "xy")]
    st, fl = S.first(t, "stroke") or [], S.first(t, "fill") or []
    col = lambda n: [int(float(c)) for c in S.first(n, "color")[1:4]] + [float(S.first(n, "color")[4])] \
        if S.first(n, "color") else None
    out.update(stroke_width_mm=float(S.first(st, "width")[1]) if S.first(st, "width") else 0.0,
               stroke_type=str(S.first(st, "type")[1]) if S.first(st, "type") else "default",
               stroke_color=col(st),
               fill=str(S.first(fl, "type")[1]) if S.first(fl, "type") else "none",
               fill_color=col(fl))
    return out


def _graphic_blocks(text: str, kind: str | None = None):
    for head in ([kind] if kind else LIST_KINDS):
        for s, e in S.top_level_blocks(text, head):
            yield s, e, head


@mcp.tool()
def list_schematic_graphics(schematic_path: str, kind: str | None = None) -> list[dict]:
    """Graphic shapes drawn on this sheet (rectangle, circle, arc, polyline, bezier; not wires or
    symbol bodies): kind, uuid, geometry in mm, stroke and fill."""
    if kind is not None and kind not in LIST_KINDS:
        raise ValueError(f"kind must be one of {LIST_KINDS}")
    sch = Sch(schematic_path)
    out = [_graphic_info(h, S.parse(sch.text[s:e])) for s, e, h in _graphic_blocks(sch.text, kind)]
    return sorted(out, key=lambda g: sch.text.find(g["uuid"] or "\0"))


def _cut(text: str, s: int, e: int) -> str:
    """Remove text[s:e], plus its own line when it sits alone on it."""
    ls = text.rfind("\n", 0, s) + 1
    if text[ls:s].strip() == "" and text[e:e + 1] == "\n":
        return text[:ls] + text[e + 1:]
    return text[:s] + text[e:]


@mcp.tool()
def delete_schematic_graphics(schematic_path: str, uuids: list[str] | None = None, kind: str | None = None) -> dict:
    """Delete graphic shapes: by uuid (from list_schematic_graphics), or every shape of one kind
    (rectangle/circle/arc/polyline/bezier) when only kind is given. Wires and symbols are never touched."""
    if kind is not None and kind not in LIST_KINDS:
        raise ValueError(f"kind must be one of {LIST_KINDS}")
    if uuids is None and kind is None:
        raise ValueError("give uuids or kind")
    if uuids is not None and (not isinstance(uuids, (list, tuple)) or not uuids
                              or not all(isinstance(u, str) for u in uuids)):
        raise ValueError("uuids must be a non-empty list of uuid strings")
    sch = Sch(schematic_path)
    spans = []
    for s, e, h in _graphic_blocks(sch.text, kind):
        u = S.first(S.parse(sch.text[s:e]), "uuid")
        if uuids is None or (u and u[1] in uuids):
            spans.append((s, e, u[1] if u else None))
    if uuids is not None:
        missing = set(uuids) - {u for _, _, u in spans}
        if missing:
            raise KeyError(f"No graphic shape with uuid {sorted(missing)} (see list_schematic_graphics)")
    for s, e, _ in sorted(spans, reverse=True):
        sch.text = _cut(sch.text, s, e)
    if spans:
        sch.save()
    return {"deleted": len(spans), "uuids": [u for _, _, u in spans]}


# ----------------------------------------------------------------------------- project helpers
def _project_files(schematic_path: str) -> list[Path]:
    p = Path(schematic_path)
    if not p.is_file():
        raise FileNotFoundError(f"No schematic at {p}")
    root = H.project_root(p)
    files = []
    for n in H.tree(root):
        f = Path(n["file"])
        if f.exists() and f not in files:
            files.append(f)
    if p.resolve() not in files:
        files.append(p.resolve())
    return files


def _instance_paths(text: str, project: str):
    """(sym_start, sym_end, path_start, path_end, reference) for every symbol instance path."""
    for ss, se in S.top_level_blocks(text, "symbol"):
        for is_, ie in S.top_level_blocks(text, "instances", ss):
            projects = list(S.top_level_blocks(text, "project", is_))
            named = [(a, b) for a, b in projects
                     if (m := re.match(r'\(project\s+"((?:[^"\\]|\\.)*)"', text[a:b])) and m.group(1) == project]
            for ps, pe in (named or projects):
                for as_, ae in S.top_level_blocks(text, "path", ps):
                    m = re.search(r'\(reference\s+"((?:[^"\\]|\\.)*)"\)', text[as_:ae])
                    yield ss, se, as_, ae, (m.group(1) if m else "")


# ----------------------------------------------------------------------------- variants
_FLAGS = ("dnp", "in_bom", "on_board", "in_pos_files", "exclude_from_sim")


def _check_variant(name) -> str:
    _text(name, "variant name", 64)
    if name.strip() != name:
        raise ValueError("variant name must not start or end with spaces")
    if name.lower() == "default":
        raise ValueError("'Default' is KiCad's reserved name for the base design; pick another name")
    return name


def _pro(schematic_path: str) -> Path:
    return H.project_root(schematic_path).with_suffix(".kicad_pro")


def _registry(schematic_path: str) -> dict:
    pro = _pro(schematic_path)
    if not pro.exists():
        return {}
    try:
        d = json.loads(pro.read_text(encoding="utf-8"))
    except ValueError:
        return {}
    v = (d.get("kicad_mcp") or {}).get("variants") or {}
    return {str(k): str(x or "") for k, x in v.items()} if isinstance(v, dict) else {}


def _write_registry(schematic_path: str, reg: dict):
    pro = _pro(schematic_path)
    if not pro.exists():
        return
    d = json.loads(pro.read_text(encoding="utf-8"))
    if (d.get("kicad_mcp") or {}).get("variants") == reg:
        return
    d.setdefault("kicad_mcp", {})["variants"] = reg
    check_not_open(pro)
    write_text(pro, json.dumps(d, indent=2) + "\n")


def _variant_blocks(text: str, path_start: int):
    """(start, end, name, flags, fields) for each (variant ...) in a path block."""
    for vs, ve in S.top_level_blocks(text, "variant", path_start):
        t = S.parse(text[vs:ve])
        name = S.first(t, "name")
        flags = {f: str(S.first(t, f)[1]) == "yes" for f in _FLAGS if S.first(t, f)}
        fields = {}
        for fl in S.find(t, "field"):
            n, v = S.first(fl, "name"), S.first(fl, "value")
            if n:
                fields[n[1]] = v[1] if v else ""
        yield vs, ve, (name[1] if name else ""), flags, fields


def _variant_text(name: str, flags: dict, fields: dict, ind: str) -> str:
    i1 = ind + "\t"
    lines = [f"(variant", f"{i1}(name {S.q(name)})"]
    lines += [f"{i1}({f} {'yes' if flags[f] else 'no'})" for f in _FLAGS if f in flags]
    for k in sorted(fields):
        lines += [f"{i1}(field", f"{i1}\t(name {S.q(k)})", f"{i1}\t(value {S.q(fields[k])})", f"{i1})"]
    return ("\n" + ind).join(lines) + "\n" + ind + ")"


def _all_variant_data(schematic_path: str) -> dict:
    """variant -> ref -> {"flags", "fields"} from the instance data of every sheet."""
    project = H.project_root(schematic_path).stem
    out: dict = {}
    for f in _project_files(schematic_path):
        text = read_text(f)
        for _, _, ps, _, ref in _instance_paths(text, project):
            for _, _, name, flags, fields in _variant_blocks(text, ps):
                out.setdefault(name, {})[ref] = {"flags": flags, "fields": fields}
    return out


@mcp.tool()
def create_variant(schematic_path: str, name: str, description: str = "") -> dict:
    """Create (or re-describe) an assembly variant, e.g. 'Lite' or 'NoWiFi'. KiCad 10 variants are
    per-symbol overrides of the base design: use set_variant_dnp / set_variant_symbol to fill it,
    export_variant_bom to get its BOM."""
    _check_variant(name)
    if not isinstance(description, str) or _CTRL.sub("", description) != description.replace("\n", ""):
        raise ValueError("description must be a string")
    _project_files(schematic_path)
    reg = _registry(schematic_path)
    reg[name] = description
    _write_registry(schematic_path, reg)
    return {"variant": name, "description": description, "variants": sorted(reg)}


@mcp.tool()
def list_variants(schematic_path: str) -> dict:
    """Assembly variants of the project: name, description, which parts are DNP in it and every
    per-part override (dnp/in_bom/on_board/in_pos_files/exclude_from_sim flags, field values)."""
    reg = _registry(schematic_path)
    data = _all_variant_data(schematic_path)
    out = []
    for name in sorted(set(reg) | set(data)):
        ov = data.get(name, {})
        out.append({"name": name, "description": reg.get(name, ""), "registered": name in reg,
                    "dnp": sorted((r for r, o in ov.items() if o["flags"].get("dnp")), key=_natkey),
                    "overrides": {r: ov[r] for r in sorted(ov, key=_natkey)}})
    return {"variants": out, "note": "Export one with export_variant_bom (kicad-cli --variant)."}


def _natkey(ref: str):
    return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", ref)]


@mcp.tool()
def set_variant_symbol(schematic_path: str, variant: str, refs: list[str], dnp: bool | None = None,
                       in_bom: bool | None = None, on_board: bool | None = None, in_pos_files: bool | None = None,
                       exclude_from_sim: bool | None = None, fields: dict | None = None) -> dict:
    """Override parts in one assembly variant (KiCad 10 native, stored per symbol instance): dnp,
    in_bom, on_board, in_pos_files, exclude_from_sim (None = leave as is) and field values, e.g.
    fields={"Value": "22k", "MPN": "RC0603FR-0722KL"} (a value of None removes that override).
    The variant is created if new. Works across every sheet of the project."""
    _check_variant(variant)
    if not isinstance(refs, (list, tuple)) or not refs or not all(isinstance(r, str) and r for r in refs):
        raise ValueError("refs must be a non-empty list of references like ['R1', 'C3']")
    set_flags = {k: v for k, v in (("dnp", dnp), ("in_bom", in_bom), ("on_board", on_board),
                                   ("in_pos_files", in_pos_files), ("exclude_from_sim", exclude_from_sim))
                 if v is not None}
    for k, v in set_flags.items():
        if not isinstance(v, bool):
            raise ValueError(f"{k} must be true, false or null")
    if fields is not None:
        if not isinstance(fields, dict):
            raise ValueError("fields must be an object {field: value}")
        for k, v in fields.items():
            _text(k, "field name", 100)
            if k == "Reference":
                raise ValueError("a variant cannot change the Reference")
            if v is not None and (not isinstance(v, str) or _CTRL.search(v)):
                raise ValueError(f"field {k}: value must be a single-line string or null")
    if not set_flags and not fields:
        raise ValueError("nothing to set: give dnp/in_bom/on_board/in_pos_files/exclude_from_sim or fields")
    project = H.project_root(schematic_path).stem
    want = set(refs)
    found, plans = set(), []
    for f in _project_files(schematic_path):
        text = read_text(f)
        edits = []
        for _, _, ps, pe, ref in _instance_paths(text, project):
            if ref not in want:
                continue
            found.add(ref)
            blocks = [b for b in _variant_blocks(text, ps) if b[2] == variant]
            flags, flds = (dict(blocks[0][3]), dict(blocks[0][4])) if blocks else ({}, {})
            flags.update(set_flags)
            for k, v in (fields or {}).items():
                if v is None:
                    flds.pop(k, None)
                else:
                    flds[k] = v
            line = text.rfind("\n", 0, ps) + 1
            ind = text[line:ps] + "\t" if text[line:ps].strip() == "" else "\t\t\t\t\t"
            new = _variant_text(variant, flags, flds, ind) if (flags or flds) else None
            if blocks:
                vs, ve = blocks[0][0], blocks[0][1]
                edits.append((vs, ve, new))
                for b in blocks[1:]:  # a duplicate block for the same variant: drop it
                    edits.append((b[0], b[1], None))
            elif new:
                j = pe - 1
                while text[j - 1] in " \t\n\r":
                    j -= 1
                edits.append((j, j, "\n" + ind + new))
        if edits:
            plans.append((f, text, edits))
    missing = want - found
    if missing:
        raise KeyError(f"No symbol {sorted(missing, key=_natkey)} in this project (list_schematic_symbols)")
    for f, _, _ in plans:
        check_not_open(f)
    changed = 0
    for f, text, edits in plans:
        new_text = text
        for s, e, new in sorted(edits, key=lambda x: x[0], reverse=True):
            if new is None:
                ws = s
                while new_text[ws - 1] in " \t\n\r":
                    ws -= 1
                new_text = new_text[:ws] + new_text[e:]
            else:
                new_text = new_text[:s] + new + new_text[e:]
        if new_text != text:
            write_text(f, new_text)
            changed += 1
    reg = _registry(schematic_path)
    if variant not in reg:
        reg[variant] = ""
        _write_registry(schematic_path, reg)
    return {"variant": variant, "refs": sorted(want, key=_natkey), "set": set_flags,
            "fields": fields or {}, "files_changed": changed}


@mcp.tool()
def set_variant_dnp(schematic_path: str, variant: str, refs: list[str], dnp: bool = True) -> dict:
    """Mark parts Do-Not-Populate (dnp=True) or populated (dnp=False) in one assembly variant only;
    the base design and other variants keep their own setting."""
    if not isinstance(dnp, bool):
        raise ValueError("dnp must be true or false")
    return set_variant_symbol(schematic_path, variant, refs, dnp=dnp)


@mcp.tool()
def delete_variant(schematic_path: str, name: str) -> dict:
    """Delete an assembly variant and every per-part override it holds."""
    if not isinstance(name, str):
        raise ValueError("name must be a string")
    reg = _registry(schematic_path)
    project = H.project_root(schematic_path).stem
    plans = []
    for f in _project_files(schematic_path):
        text = read_text(f)
        spans = [(vs, ve) for _, _, ps, _, _ in _instance_paths(text, project)
                 for vs, ve, n, _, _ in _variant_blocks(text, ps) if n == name]
        if spans:
            plans.append((f, text, spans))
    if name not in reg and not plans:
        raise KeyError(f"No variant {name!r}; variants: {[v['name'] for v in list_variants(schematic_path)['variants']]}")
    for f, _, _ in plans:
        check_not_open(f)
    removed = 0
    for f, text, spans in plans:
        for s, e in sorted(spans, reverse=True):
            ws = s
            while text[ws - 1] in " \t\n\r":
                ws -= 1
            text = text[:ws] + text[e:]
            removed += 1
        write_text(f, text)
    if name in reg:
        del reg[name]
        _write_registry(schematic_path, reg)
    return {"deleted": name, "overrides_removed": removed}


@mcp.tool()
def export_variant_bom(schematic_path: str, variant: str | None = None, output: str | None = None,
                       fields: str = "Reference,Value,Footprint,${QUANTITY},${DNP}", labels: str | None = None,
                       group_by: str = "Value,Footprint", exclude_dnp: bool = False) -> dict:
    """BOM (CSV) for one assembly variant through kicad-cli (variant=None: the base design). Values,
    DNP and in_bom follow the variant's overrides; exclude_dnp=True leaves DNP parts out. fields is
    kicad-cli's ordered field list (MPN, LCSC, Manufacturer ... work too). Returns the file and rows."""
    if variant is not None:
        _check_variant(variant)
        known = set(_registry(schematic_path)) | set(_all_variant_data(schematic_path))
        if variant not in known:
            raise KeyError(f"No variant {variant!r}; variants: {sorted(known)}")
    for v, what in ((fields, "fields"), (group_by, "group_by")):
        if not isinstance(v, str) or _CTRL.search(v):
            raise ValueError(f"{what} must be a comma-separated string")
    if labels is None:
        labels = ",".join(re.sub(r"^\$\{(.*)\}$", r"\1", x.strip()) for x in fields.split(","))
        labels = labels.replace("Reference", "Refs", 1) if fields.split(",")[0].strip() == "Reference" else labels
    root = H.project_root(schematic_path)
    _project_files(schematic_path)
    out = Path(output) if output else root.parent / "export" / f"{root.stem}-{variant or 'default'}-bom.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    args = ["sch", "export", "bom", "--fields", fields, "--labels", labels, "--group-by", group_by,
            "--ref-range-delimiter", "", "-o", str(out)]
    if variant:
        args += ["--variant", variant]
    if exclude_dnp:
        args.append("--exclude-dnp")
    cli(*args, str(root))
    with open(out, encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    return {"variant": variant or "default", "file": str(out), "rows": rows, "lines": len(rows)}


# ----------------------------------------------------------------------------- pin types, library refresh
def _embedded_span(text: str, lib_id: str):
    ls = text.find("(lib_symbols")
    if ls < 0:
        return None
    for s, e in S.top_level_blocks(text, "symbol", ls):
        if text.startswith(f"(symbol {S.q(lib_id)}", s):
            return s, e
    return None


def _set_pin_type_in(text: str, s: int, pin: str, ptype: str) -> tuple[str, int]:
    """Change the electrical type of pins numbered (or else named) `pin` in the symbol block at s."""
    hits = []
    for us, ue in S.top_level_blocks(text, "symbol", s):
        for ps, pe in S.top_level_blocks(text, "pin", us):
            t = S.parse(text[ps:pe])
            num, nm = S.first(t, "number"), S.first(t, "name")
            hits.append((ps, pe, num[1] if num else None, nm[1] if nm else None))
    sel = [h for h in hits if h[2] == pin] or [h for h in hits if h[3] == pin]
    for ps, pe, _, _ in sorted(sel, reverse=True):
        block = re.sub(r"^\(pin\s+\S+", "(pin " + ptype, text[ps:pe], count=1)
        text = text[:ps] + block + text[pe:]
    return text, len(sel)


@mcp.tool()
def set_symbol_pin_type(schematic_path: str, symbol: str, pin: str, electrical_type: str,
                        update_library: bool = False) -> dict:
    """Change a pin's electrical type (input, output, bidirectional, tri_state, passive, free,
    unspecified, power_in, power_out, open_collector, open_emitter, no_connect), which is what ERC
    checks. symbol: a reference ('U1') or lib_id ('MyLib:Part'); pin: number, or name. Edits the
    copy embedded in the schematic, so every placed symbol of that lib_id changes. update_library
    also edits a project library's .kicad_sym (stock KiCad libraries are refused)."""
    if electrical_type not in PIN_TYPES:
        raise ValueError(f"electrical_type must be one of {PIN_TYPES}")
    if not isinstance(pin, (str, int)) or isinstance(pin, bool) or not str(pin).strip():
        raise ValueError("pin must be a pin number or name")
    pin = str(pin)
    _text(symbol, "symbol")
    sch = Sch(schematic_path)
    lib_id = drawing = symbol
    if not _embedded_span(sch.text, symbol):
        _, _, t = sch.find_symbol(symbol)
        lib_id, drawing = S.first(t, "lib_id")[1], _lib_key(t)
    span = _embedded_span(sch.text, drawing)
    if not span:
        raise KeyError(f"{lib_id} is not embedded in {sch.path.name}")
    text, n = _set_pin_type_in(sch.text, span[0], pin, electrical_type)
    if not n:
        raise KeyError(f"{lib_id} has no pin numbered or named {pin!r}")
    lib_done = None
    if update_library:
        lib, name = lib_id.split(":", 1)
        lf = _lib_file(lib, sch.path.parent).resolve()
        if sch.path.parent.resolve() not in lf.parents:
            raise ValueError(f"{lib} is not a project library ({lf}); copy the symbol into one first")
        lt = read_text(lf)
        for s, e in S.top_level_blocks(lt, "symbol"):
            if lt.startswith(f"(symbol {S.q(name)}", s):
                lt2, m = _set_pin_type_in(lt, s, pin, electrical_type)
                if not m:
                    raise KeyError(f"{name} in {lf.name} has no pin {pin!r} (derived symbol? edit its parent)")
                break
        else:
            raise KeyError(f"No symbol {name!r} in {lf.name}")
        check_not_open(lf)
        write_text(lf, lt2)
        lib_done = str(lf)
    sch.text = text
    sch.save()
    users = sorted({_prop(t, "Reference") for _, _, t in sch.placed() if _lib_key(t) == drawing},
                   key=_natkey)
    return {"lib_id": lib_id, "pin": pin, "type": electrical_type, "pins_changed": n,
            "symbols_affected": users, "library_file": lib_done}


def _sync_pins(text: str, lib_id: str, lib_tree) -> str:
    """Give every placed symbol of lib_id exactly one (pin "N" (uuid)) per pin of its unit."""
    for ss, se in reversed(list(S.top_level_blocks(text, "symbol"))):
        t = S.parse(text[ss:se])
        if not S.first(t, "lib_id") or _lib_key(t) != lib_id:
            continue
        unit = int(S.first(t, "unit")[1]) if S.first(t, "unit") else 1
        want = []
        for p in _lib_pins(lib_tree, unit):
            if p["number"] not in want:
                want.append(p["number"])
        have = {}
        for ps, pe in S.top_level_blocks(text, "pin", ss):
            have.setdefault(S.parse(text[ps:pe])[1], []).append((ps, pe))
        block = text[ss:se]
        edits = [(ps - ss, pe - ss, None) for n, sp in have.items() for i, (ps, pe) in enumerate(sp)
                 if n not in want or i > 0]
        add = [n for n in want if n not in have]
        if add:
            anchor = next(iter(S.top_level_blocks(text, "instances", ss)), (se - 1, se - 1))[0] - ss
            new = "".join(f"(pin {S.q(n)}\n\t\t\t(uuid {S.q(_uuid())})\n\t\t)\n\t\t" for n in add)
            edits.append((anchor, anchor, new))
        for s, e, new in sorted(edits, key=lambda x: x[0], reverse=True):
            if new is None:
                ws = s
                while block[ws - 1] in " \t\n\r":
                    ws -= 1
                block = block[:ws] + block[e:]
            else:
                block = block[:s] + new + block[e:]
        text = text[:ss] + block + text[se:]
    return text


@mcp.tool()
def update_symbol_from_library(schematic_path: str, lib_id: str | None = None) -> dict:
    """Refresh symbols embedded in the schematic from their library files, like KiCad's 'Update
    Symbols from Library' (graphics, pins, pin types; placed symbols keep their own field values,
    and their pin list follows the new symbol). lib_id=None refreshes every embedded symbol whose
    library can be found, but for those whose pins stand elsewhere now, so that a wire would end beside
    them: these stay as they are and are listed in would_rewire with the first connection each would change.
    One named by lib_id is refreshed all the same, and nets_changed says what to wire again.
    Returns updated / unchanged / missing lib_ids; own_drawing: those with a drawing of their own in this schematic (edited here, or kept from an
    older library) and whose symbol each is. They are not refreshed: replace_symbol puts the library's in."""
    from . import schematic as sc
    from .nets_kept import joins, unlike
    sch = Sch(schematic_path)
    ls = sch.text.find("(lib_symbols")
    embedded = [S.parse(sch.text[s:e])[1] for s, e in S.top_level_blocks(sch.text, "symbol", ls)] if ls >= 0 else []
    if lib_id is not None:
        _text(lib_id, "lib_id")
        if lib_id not in embedded:
            raise KeyError(f"{lib_id} is not used in {sch.path.name}; embedded: {embedded}")
        todo = [lib_id]
    else:
        todo = embedded
    fresh, unchanged, missing = {}, [], []
    for lid in todo:
        if ":" not in lid:
            missing.append(lid)
            continue
        try:
            new = _resolve_symbol(lid, sch.path.parent)
        except (FileNotFoundError, KeyError):
            if lib_id is not None:
                raise
            missing.append(lid)
            continue
        s, e = _embedded_span(sch.text, lid)
        if S.parse(sch.text[s:e]) == S.parse(new):
            unchanged.append(lid)
        else:
            fresh[lid] = new

    def put(text, lids):
        for lid in lids:
            s, e = _embedded_span(text, lid)
            text = _sync_pins(text[:s] + fresh[lid].replace("\n", "\n\t") + text[e:], lid, S.parse(fresh[lid]))
        return text

    was, before, rewired = sch.text, joins(sch) if fresh else None, {}
    sch.text = put(was, fresh)
    if fresh and (said := unlike(before, joins(sch))) != ("", {}):
        if lib_id is not None:
            rewired[lib_id] = said[0] or f"connect {', '.join(said[1])}"
        else:
            text = was
            for lid in fresh:
                sch.text = put(text, [lid])
                what, more = unlike(before, joins(sch))
                if what or more:
                    rewired[lid] = what or f"connect {', '.join(more)}"
                else:
                    text = sch.text
            sch.text = text
    updated = [lid for lid in fresh if lid not in rewired or lib_id is not None]
    if updated:
        sch.save()
    own: dict = {}
    for _, _, t in sch.placed():
        if S.first(t, "lib_name") and (name := str(S.first(t, "lib_name")[1])) in missing:
            own.setdefault(name, (str(S.first(t, "lib_id")[1]), []))[1].append(sc._prop(t, "Reference"))
    return {"updated": updated, "unchanged": unchanged, "missing": [m for m in missing if ":" in m],
            **({"own_drawing": {n: f"{lid} ({', '.join(sorted(refs))})" for n, (lid, refs) in own.items()}} if own else {}),
            **({"nets_changed" if lib_id is not None else "would_rewire": rewired} if rewired else {})}


def _set_prop(block: str, field: str, value: str, visible: bool) -> tuple[str, bool]:
    """Set (or add) a property of a placed-symbol block; returns (new block, changed?)."""
    for ps, pe in S.top_level_blocks(block, "property"):
        t = S.parse(block[ps:pe])
        if t[1] == field:
            if t[2] == value:
                return block, False
            head = re.match(r'\(property\s+"(?:[^"\\]|\\.)*"\s+"(?:[^"\\]|\\.)*"', block[ps:pe])
            return block[:ps] + f"(property {S.q(field)} {S.q(value)}" + block[ps + head.end():], True
    t = S.parse(block)
    at = S.first(t, "at")
    hide = "" if visible else "\n\t\t\t\t(hide yes)"
    new = (f"(property {S.q(field)} {S.q(value)}\n\t\t\t(at {at[1]} {at[2]} 0)\n\t\t\t(effects\n\t\t\t\t(font\n"
           f"\t\t\t\t\t(size 1.27 1.27)\n\t\t\t\t){hide}\n\t\t\t)\n\t\t)\n\t\t")
    anchors = [s for head in ("pin", "instances") for s, _ in S.top_level_blocks(block, head)]
    i = min(anchors) if anchors else block.rstrip().rfind(")")
    return block[:i] + new + block[i:], True


@mcp.tool()
def set_fields_bulk(schematic_path: str, field: str, value: str, refs: list[str] | None = None,
                    ref_regex: str | None = None, value_equals: str | None = None, value_regex: str | None = None,
                    lib_id_regex: str | None = None, footprint_regex: str | None = None,
                    visible: bool = False, dry_run: bool = False) -> dict:
    """Set one field (MPN, LCSC, Manufacturer, Value, Footprint, Datasheet, any custom field) on many
    symbols in one call, across every sheet of the project. Pick symbols by refs (list), ref_regex,
    value_equals, value_regex, lib_id_regex or footprint_regex (regexes match the whole text; several
    selectors must all match). New fields are hidden unless visible=True. Power symbols (#PWR...)
    are skipped unless listed in refs. dry_run reports without writing."""
    _text(field, "field", 100)
    if field == "Reference":
        raise ValueError("use annotate_schematic or set_symbol_field to change references")
    if field.startswith("ki_"):
        raise ValueError("ki_* fields belong to the library symbol")
    if not isinstance(value, str) or _CTRL.search(value):
        raise ValueError("value must be a single-line string")
    if refs is not None and (not isinstance(refs, (list, tuple)) or not refs
                             or not all(isinstance(r, str) and r for r in refs)):
        raise ValueError("refs must be a non-empty list of references")
    pats = {}
    for k, v in (("ref", ref_regex), ("value", value_regex), ("lib_id", lib_id_regex), ("footprint", footprint_regex)):
        if v is not None:
            if not isinstance(v, str):
                raise ValueError(f"{k}_regex must be a string")
            try:
                pats[k] = re.compile(v)
            except re.error as e:
                raise ValueError(f"bad {k}_regex {v!r}: {e}") from None
    if value_equals is not None and not isinstance(value_equals, str):
        raise ValueError("value_equals must be a string")
    if refs is None and not pats and value_equals is None:
        raise ValueError("give at least one selector: refs, ref_regex, value_equals, value_regex, lib_id_regex "
                         "or footprint_regex")
    want = set(refs or [])
    changed, unchanged, seen, plans = [], [], set(), []
    for f in _project_files(schematic_path):
        text = read_text(f)
        edits = []
        for ss, se in S.top_level_blocks(text, "symbol"):
            t = S.parse(text[ss:se])
            ref = _prop(t, "Reference") or ""
            inst = {S.first(p, "reference")[1] for p in S.walk(t, "path") if S.first(p, "reference")} | {ref}
            seen |= inst
            if refs is not None and not inst & want:
                continue
            if refs is None and ref.startswith("#"):
                continue
            vals = {"ref": ref, "value": _prop(t, "Value") or "", "footprint": _prop(t, "Footprint") or "",
                    "lib_id": S.first(t, "lib_id")[1] if S.first(t, "lib_id") else ""}
            if any(not p.fullmatch(vals[k]) for k, p in pats.items()):
                continue
            if value_equals is not None and vals["value"] != value_equals:
                continue
            block, did = _set_prop(text[ss:se], field, value, visible)
            (changed if did else unchanged).append(ref)
            if did:
                edits.append((ss, se, block))
        if edits:
            plans.append((f, text, edits))
    if not dry_run:
        for f, _, _ in plans:
            check_not_open(f)
        for f, text, edits in plans:
            for s, e, block in sorted(edits, reverse=True):
                text = text[:s] + block + text[e:]
            write_text(f, text)
    return {"field": field, "value": value, "changed": sorted(changed, key=_natkey),
            "unchanged": sorted(unchanged, key=_natkey),
            "not_found": sorted(want - seen, key=_natkey), "dry_run": dry_run}
