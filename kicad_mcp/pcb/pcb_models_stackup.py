"""3D model assignment for board footprints, and the board's layer stackup (copper count,
dielectric thickness / material / epsilon_r / loss tangent, copper thickness, finish).

After the 3D-model and board-setup tools of mixelpixx/KiCAD-MCP-Server (MIT); no clone of that
repository was available here, so this is written fresh against KiCad 10.0.

3D models go through pcbnew (FOOTPRINT.Models() / FP_3DMODEL). KiCad 10's pcbnew Python module
does not wrap BOARD_STACKUP (GetStackupDescriptor() hands back a bare SwigPyObject), so the stackup
is edited as text in the board's (setup (stackup ...)) block, in the format KiCad's demos use, and
read back through pcbnew to check it loads. Existing tools kept as they are: set_copper_layers
(routing.py), get_stackup / set_board_thickness (pcb_extra.py); set_stackup also changes the copper
count so the stack and the layer list never disagree.
"""
from __future__ import annotations

import math
import os
import re
from pathlib import Path

import pcbnew

from .. import app
from ..kicad import sexpr as S
from ..kicad.files import write_text
from ..app import KICAD_SHARE, check_not_open, find_fp, load, mcp, save
from ..calc.calculators import stacked_er, sublayers

_CTRL = re.compile(r"[\x00-\x1f\x7f]")


# ----------------------------------------------------------------------------- helpers
def _num(v, what: str, lo: float, hi: float) -> float:
    if isinstance(v, bool):
        raise ValueError(f"{what} must be a number, got {v!r}")
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{what} must be a number, got {v!r}") from None
    if not math.isfinite(f) or not lo <= f <= hi:
        raise ValueError(f"{what} {v!r} out of range [{lo:g}, {hi:g}]")
    return f


def _vec3(v, what: str, lo: float, hi: float) -> list[float]:
    if not isinstance(v, (list, tuple)) or len(v) != 3:
        raise ValueError(f"{what} must be [x, y, z], got {v!r}")
    return [_num(x, what, lo, hi) for x in v]


def _text(v, what: str, max_len: int) -> str:
    if not isinstance(v, str) or not v.strip() or _CTRL.search(v) or len(v) > max_len:
        raise ValueError(f"{what} must be a non-empty single-line string (max {max_len}), got {v!r}")
    return v


def _int(v, what: str) -> int:
    if isinstance(v, bool) or not isinstance(v, int):
        raise ValueError(f"{what} must be an integer, got {v!r}")
    return v


# ----------------------------------------------------------------------------- 3D models
def _model_dict(m) -> dict:
    return {"path": m.m_Filename, "offset_mm": [m.m_Offset.x, m.m_Offset.y, m.m_Offset.z],
            "rotation_deg": [m.m_Rotation.x, m.m_Rotation.y, m.m_Rotation.z],
            "scale": [m.m_Scale.x, m.m_Scale.y, m.m_Scale.z], "show": bool(m.m_Show), "opacity": float(m.m_Opacity)}


def _resolve(path: str, board_path: str) -> str:
    """A model path as KiCad resolves it: the process environment first, then the path variables set
    in KiCad's preferences, then KiCad's own defaults (the 3dmodels folder it ships)."""
    env = {"KIPRJMOD": str(Path(board_path).resolve().parent)}
    for v in ("KICAD10_3DMODEL_DIR", "KICAD9_3DMODEL_DIR", "KICAD8_3DMODEL_DIR", "KICAD7_3DMODEL_DIR"):
        env[v] = str(KICAD_SHARE / "3dmodels")
    env.update(app.kicad_vars())
    out = re.sub(r"\$\{(\w+)\}", lambda m: os.environ.get(m.group(1), env.get(m.group(1), m.group(0))), path)
    p = Path(out)
    if not p.is_absolute() and "${" not in out:
        p = Path(board_path).resolve().parent / p
    return str(p)


def _rebuild(fp, models: list[dict]):
    """Replace a footprint's model list with fresh FP_3DMODELs built from dicts (no references
    into the old vector survive the clear)."""
    vec = fp.Models()
    vec.clear()
    for d in models:
        m = pcbnew.FP_3DMODEL()
        m.m_Filename = d["path"]
        m.m_Offset = pcbnew.VECTOR3D(*d["offset_mm"])
        m.m_Rotation = pcbnew.VECTOR3D(*d["rotation_deg"])
        m.m_Scale = pcbnew.VECTOR3D(*d["scale"])
        m.m_Show = bool(d["show"])
        m.m_Opacity = float(d["opacity"])
        vec.append(m)


def _fp_models(fp, board_path: str) -> list[dict]:
    out = []
    for i, m in enumerate(fp.Models()):
        d = _model_dict(m)
        d["offset_mm"] = [round(x, 6) for x in d["offset_mm"]]
        d["rotation_deg"] = [round(x, 6) for x in d["rotation_deg"]]
        d["scale"] = [round(x, 6) for x in d["scale"]]
        d["opacity"] = round(d["opacity"], 6)
        r = _resolve(d["path"], board_path)
        out.append({"index": i, **d, "resolved": r, "exists": "${" not in r and Path(r).is_file()})
    return out


@mcp.tool()
def list_3d_models(board_path: str, ref: str | None = None) -> list[dict]:
    """3D models of the board's footprints (or one footprint): path, offset_mm, rotation_deg, scale,
    show, opacity, and whether the file resolves on this machine (${KICAD10_3DMODEL_DIR},
    ${KIPRJMOD} are expanded). Footprints without a model are listed with models=[]."""
    b = load(board_path)
    fps = [find_fp(b, ref)] if ref is not None else sorted(b.GetFootprints(), key=lambda f: f.GetReference())
    return [{"ref": f.GetReference(), "footprint": f.GetFPIDAsString(), "models": _fp_models(f, board_path)}
            for f in fps]


@mcp.tool()
def set_3d_model(board_path: str, ref: str, path: str | None = None, index: int | None = None,
                 offset_mm: list[float] | None = None, rotation_deg: list[float] | None = None,
                 scale: list[float] | None = None, show: bool | None = None, opacity: float | None = None,
                 replace: bool = False) -> dict:
    """Assign or adjust a footprint's 3D model (what the 3D viewer and STEP export show).
    - path without index: add a model (replace=True first removes the footprint's other models).
      Use '${KICAD10_3DMODEL_DIR}/<Lib>.3dshapes/<Name>.step' for KiCad's models or
      '${KIPRJMOD}/models/x.step' for project ones.
    - index (from list_3d_models): change that model; arguments left as None keep their value.
    offset_mm [x,y,z] (mm), rotation_deg [x,y,z], scale [x,y,z], show, opacity 0..1."""
    b = load(board_path)
    fp = find_fp(b, ref)
    if path is not None:
        _text(path, "path", 1024)
    if index is None and path is None:
        raise ValueError("give path (add a model) or index (edit one; see list_3d_models)")
    vals = {}
    if offset_mm is not None:
        vals["offset_mm"] = _vec3(offset_mm, "offset_mm", -1000, 1000)
    if rotation_deg is not None:
        vals["rotation_deg"] = _vec3(rotation_deg, "rotation_deg", -3600, 3600)
    if scale is not None:
        vals["scale"] = _vec3(scale, "scale", 1e-4, 1000)
    if show is not None:
        if not isinstance(show, bool):
            raise ValueError("show must be true or false")
        vals["show"] = show
    if opacity is not None:
        vals["opacity"] = _num(opacity, "opacity", 0, 1)
    if path is not None:
        vals["path"] = path
    models = [_model_dict(m) for m in fp.Models()]
    if index is not None:
        _int(index, "index")
        if not 0 <= index < len(models):
            raise ValueError(f"{ref} has {len(models)} model(s); index must be 0..{len(models) - 1}")
        models[index].update(vals)
    else:
        new = {"path": path, "offset_mm": [0.0, 0.0, 0.0], "rotation_deg": [0.0, 0.0, 0.0],
               "scale": [1.0, 1.0, 1.0], "show": True, "opacity": 1.0}
        new.update(vals)
        models = ([] if replace else models) + [new]
    _rebuild(fp, models)
    save(b, board_path)
    return {"ref": ref, "models": _fp_models(fp, board_path)}


@mcp.tool()
def remove_3d_model(board_path: str, ref: str, index: int | None = None) -> dict:
    """Remove one 3D model (index from list_3d_models) from a footprint, or all of them (index=None)."""
    b = load(board_path)
    fp = find_fp(b, ref)
    models = [_model_dict(m) for m in fp.Models()]
    if index is None:
        removed, models = len(models), []
    else:
        _int(index, "index")
        if not 0 <= index < len(models):
            raise ValueError(f"{ref} has {len(models)} model(s); index must be 0..{len(models) - 1}")
        models.pop(index)
        removed = 1
    _rebuild(fp, models)
    save(b, board_path)
    return {"ref": ref, "removed": removed, "models": _fp_models(fp, board_path)}


@mcp.tool()
def check_3d_models(board_path: str) -> dict:
    """Which parts a 3D render or STEP export would draw without a body: a footprint with no 3D
    model, or whose shown models' files don't resolve on this machine (KiCad's 3D model library,
    kicad-packages3d on Linux, not installed, or KICAD10_3DMODEL_DIR pointing elsewhere). Board-only
    footprints, and ones left out of the BOM with no model at all (as KiCad's mounting holes,
    fiducials and logos are), are not counted; a part whose models are all hidden is listed, since a render
    draws it without a body.
    Returns {passed, parts, missing: [{ref, footprint, why}]}."""
    b = load(board_path)
    missing, n = [], 0
    for fp in sorted(b.GetFootprints(), key=lambda f: f.GetReference()):
        if fp.IsBoardOnly() or (fp.IsExcludedFromBOM() and not len(fp.Models())):
            continue
        n += 1
        ms = [m for m in _fp_models(fp, board_path) if m["show"]]
        if any(m["exists"] for m in ms):
            continue
        why = (f"no 3D model file at {', '.join(m['resolved'] for m in ms)}" if ms
               else "its 3D models are hidden" if len(fp.Models()) else "no 3D model")
        missing.append({"ref": fp.GetReference(), "footprint": fp.GetFPIDAsString(), "why": why})
    return {"passed": not missing, "parts": n, "missing": missing}
_COLORS = {"black": (0.08, 0.08, 0.08), "grey": (0.45, 0.45, 0.47), "silver": (0.78, 0.78, 0.8),
           "white": (0.92, 0.92, 0.9), "beige": (0.85, 0.78, 0.62), "red": (0.75, 0.1, 0.1),
           "green": (0.1, 0.55, 0.2), "blue": (0.1, 0.25, 0.75), "yellow": (0.9, 0.75, 0.1),
           "orange": (0.9, 0.45, 0.1), "brown": (0.45, 0.28, 0.15)}
_SIDES = 32   # facets of a cylinder


def _color(c, what: str) -> tuple:
    if isinstance(c, str) and c.lower() in _COLORS:
        return _COLORS[c.lower()]
    if isinstance(c, (list, tuple)) and len(c) == 3:
        return tuple(_num(x, what, 0, 1) for x in c)
    raise ValueError(f"{what} must be one of {sorted(_COLORS)} or [r, g, b] in 0..1")


def _courtyard_mm(fp) -> list[float]:
    """[x0, y0, x1, y1] of the footprint's courtyard (else its pads and outline) in its own frame:
    unrotated, front side, origin at the anchor."""
    f = pcbnew.FOOTPRINT(fp)
    if f.IsFlipped():
        f.Flip(f.GetPosition(), pcbnew.FLIP_DIRECTION_TOP_BOTTOM)
    f.SetOrientationDegrees(0)
    f.SetPosition(pcbnew.VECTOR2I(0, 0))
    boxes = [g.GetBoundingBox() for g in f.GraphicalItems() if g.GetLayer() == pcbnew.F_CrtYd]
    if not boxes:
        boxes = [p.GetBoundingBox() for p in f.Pads()] + [g.GetBoundingBox() for g in f.GraphicalItems()
                                                         if g.GetLayer() == pcbnew.F_Fab]
    if not boxes:
        raise ValueError(f"{fp.GetReference()} has no courtyard, pads or fab outline to size a model from")
    mm = pcbnew.ToMM
    return [mm(min(b.GetLeft() for b in boxes)), mm(min(b.GetTop() for b in boxes)),
            mm(max(b.GetRight() for b in boxes)), mm(max(b.GetBottom() for b in boxes))]


def _solid(shape: str, size: list[float], at: list[float]) -> tuple[list, list]:
    """Points (VRML frame: x right, y up = -board y, z up; units of 2.54 mm as KiCad reads VRML) and
    faces of a box or an upright cylinder whose bottom centre is at `at` (board mm)."""
    x, y, z = at
    if shape == "box":
        ring = [(x - size[0] / 2, y - size[1] / 2), (x + size[0] / 2, y - size[1] / 2),
                (x + size[0] / 2, y + size[1] / 2), (x - size[0] / 2, y + size[1] / 2)]
    else:
        ring = [(x + size[0] / 2 * math.cos(2 * math.pi * i / _SIDES),
                 y + size[1] / 2 * math.sin(2 * math.pi * i / _SIDES)) for i in range(_SIDES)]
    ring.reverse()   # counter-clockwise once y is flipped, so every face's normal points outwards
    n = len(ring)
    pts = [(px / 2.54, -py / 2.54, (z + h) / 2.54) for h in (0, size[2]) for px, py in ring]
    faces = [list(range(n - 1, -1, -1)), list(range(n, 2 * n))]
    faces += [[i, (i + 1) % n, n + (i + 1) % n, n + i] for i in range(n)]
    return pts, faces


@mcp.tool()
def create_3d_model(board_path: str, ref: str, height_mm: float = 1.5, color="black",
                    parts: list[dict] | None = None) -> dict:
    """Make a simple 3D body (VRML) for a footprint that has no model, or whose model file isn't on
    this machine, and assign it to every footprint on the board with the same footprint (replacing
    their models), so 3D renders show the part instead of bare pads (and mesh exports: KiCad leaves
    VRML bodies out of STEP and other solid formats).
    Without parts: one box filling the footprint's courtyard, height_mm tall, in color.
    parts: shapes stacked to look like the part, each {"shape": "box"|"cylinder",
    "size_mm": [x, y, height] (cylinder: [diameter_x, diameter_y, height]), "at_mm": [x, y, z] of its
    bottom centre in the footprint's own frame (unrotated, y down, z up from the board; default
    [0, 0, 0]), "color"}. color: black, grey, silver, white, beige, red, green, blue, yellow, orange,
    brown or [r, g, b] 0..1. The file goes to <board folder>/3dmodels/<library>_<footprint>.wrl and the
    footprints point at it through ${KIPRJMOD}; a footprint from one of the project's own libraries gets
    it in the library too, so copies placed later (sync_pcb_from_schematic) have the body. Example (a thumbstick): parts=[{"shape": "box",
    "size_mm": [16, 17, 9], "color": "grey"}, {"shape": "cylinder", "size_mm": [5, 5, 18], "at_mm":
    [0, 0, 9]}, {"shape": "cylinder", "size_mm": [20, 20, 4], "at_mm": [0, 0, 23]}]."""
    b = load(board_path)
    fp = find_fp(b, ref)
    if parts is None:
        x0, y0, x1, y1 = _courtyard_mm(fp)
        parts = [{"shape": "box", "size_mm": [x1 - x0, y1 - y0, _num(height_mm, "height_mm", 0.01, 100)],
                  "at_mm": [(x0 + x1) / 2, (y0 + y1) / 2, 0], "color": color}]
    if not isinstance(parts, list) or not 1 <= len(parts) <= 50:
        raise ValueError("parts must be a list of 1..50 shapes")
    shapes = []
    for i, p in enumerate(parts):
        if not isinstance(p, dict) or p.get("shape") not in ("box", "cylinder"):
            raise ValueError(f"parts[{i}] needs shape 'box' or 'cylinder'")
        extra = set(p) - {"shape", "size_mm", "at_mm", "color"}
        if extra:
            raise ValueError(f"parts[{i}]: unknown key(s) {sorted(extra)}; use shape, size_mm, at_mm, color")
        size = _vec3(p.get("size_mm"), f"parts[{i}].size_mm", 0.01, 500)
        at = _vec3(p.get("at_mm", [0, 0, 0]), f"parts[{i}].at_mm", -500, 500)
        shapes.append((_solid(p["shape"], size, at), _color(p.get("color", color), f"parts[{i}].color")))
    fpid = fp.GetFPID()      # library and name: two libraries' footprints of one name get a body each
    name = "_".join(filter(None, (str(fpid.GetLibNickname()), str(fpid.GetLibItemName()))))
    name = re.sub(r"[^\w.+-]", "_", name) or "part"
    out = Path(board_path).resolve().parent / "3dmodels" / f"{name}.wrl"
    out.parent.mkdir(parents=True, exist_ok=True)
    lines = ["#VRML V2.0 utf8", f"# simple body for {name}, made by create_3d_model"]
    for (pts, faces), rgb in shapes:
        lines += ["Shape {", "  appearance Appearance { material Material {",
                  f"    diffuseColor {rgb[0]:.3f} {rgb[1]:.3f} {rgb[2]:.3f} specularColor 0.2 0.2 0.2 shininess 0.3 }} }}",
                  "  geometry IndexedFaceSet { solid TRUE",
                  "    coord Coordinate { point [ " + ", ".join(f"{a:.5f} {c:.5f} {d:.5f}" for a, c, d in pts) + " ] }",
                  "    coordIndex [ " + " ".join(" ".join(map(str, f)) + " -1" for f in faces) + " ] } }"]
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    fpid, path, done = fp.GetFPIDAsString(), f"${{KIPRJMOD}}/3dmodels/{name}.wrl", []
    model = [{"path": path, "offset_mm": [0.0, 0.0, 0.0], "rotation_deg": [0.0, 0.0, 0.0],
              "scale": [1.0, 1.0, 1.0], "show": True, "opacity": 1.0}]
    for f in b.GetFootprints():
        if f.GetFPIDAsString() == fpid:
            _rebuild(f, model)
            done.append(f.GetReference())
    save(b, board_path)
    res = {"file": str(out), "path": path, "footprints": sorted(done)}
    try:  # a project library's footprint keeps the body too, so the next one placed has it
        from ..lib.footprint_editor import _open, _save
        lib_file, lib_fp = _open(fpid, str(board_path))
    except (ValueError, KeyError, FileNotFoundError):
        return res  # KiCad's stock libraries are never edited
    _rebuild(lib_fp, model)
    _save(lib_file, lib_fp)
    return {**res, "library_footprint": str(lib_file)}


# ----------------------------------------------------------------------------- stackup
_DIELECTRIC_TYPES = ("core", "prepreg")
_MASK_MM, _CU_MM, _TOTAL_MM = 0.01, 0.035, 1.6
_DI_KEYS = {"index", "thickness_mm", "material", "epsilon_r", "loss_tangent", "type"}


def _f(v: float) -> str:
    s = f"{float(v):.6f}".rstrip("0").rstrip(".")
    return s if s not in ("", "-0") else "0"


def _copper_names(n: int) -> list[str]:
    return ["F.Cu"] + [f"In{i}.Cu" for i in range(1, n - 1)] + ["B.Cu"]


def _default_layers(n: int, cu_mm: float = _CU_MM) -> list[dict]:
    di = round(max(_TOTAL_MM - 2 * _MASK_MM - n * cu_mm, 0.1 * (n - 1)) / (n - 1), 6)
    out = [{"name": "F.SilkS", "type": "Top Silk Screen"}, {"name": "F.Paste", "type": "Top Solder Paste"},
           {"name": "F.Mask", "type": "Top Solder Mask", "thickness_mm": _MASK_MM}]
    for i, cu in enumerate(_copper_names(n)):
        out.append({"name": cu, "type": "copper", "thickness_mm": cu_mm})
        if i < n - 1:
            out.append({"name": f"dielectric {i + 1}", "type": "core" if i % 2 == 0 else "prepreg",
                        "thickness_mm": di, "material": "FR4", "epsilon_r": 4.5, "loss_tangent": 0.02})
    out += [{"name": "B.Mask", "type": "Bottom Solder Mask", "thickness_mm": _MASK_MM},
            {"name": "B.Paste", "type": "Bottom Solder Paste"}, {"name": "B.SilkS", "type": "Bottom Silk Screen"}]
    return out


def _setup_span(text: str):
    s = text.find("\n\t(setup")
    if s < 0:
        raise ValueError("board file has no (setup ...) section")
    s += 2  # skip "\n\t": s is the '(' of (setup
    return s, S.block_end(text, s)


def _read_stackup(text: str):
    """(layers, copper_finish, (start, end) or None) from the board text."""
    ss, _ = _setup_span(text)
    for s, e in S.top_level_blocks(text, "stackup", ss):
        t = S.parse(text[s:e])
        layers = []
        for l in S.find(t, "layer"):
            d = {"name": l[1], "type": S.first(l, "type")[1] if S.first(l, "type") else ""}
            th = [float(x[1]) for x in S.find(l, "thickness")]
            if th:
                d["thickness_mm"] = round(sum(th), 6)
            for k, key in (("material", "material"), ("epsilon_r", "epsilon_r"), ("loss_tangent", "loss_tangent"),
                           ("color", "color")):
                v = S.first(l, key)
                if v:
                    d[k] = v[1] if k in ("material", "color") else float(v[1])
            sheets = sublayers(l)
            if len(sheets) > 1:                # several sheets in one: each, and what they make together
                keys = (("thickness", "thickness_mm"), ("material", "material"), ("epsilon_r", "epsilon_r"),
                        ("loss_tangent", "loss_tangent"))
                d["sublayers"] = [{name: v[1] if name == "material" else float(v[1]) for head, name in keys
                                   if (v := S.first(sh, head))} for sh in sheets]
                subs = d["sublayers"]
                if all(x.get("epsilon_r", 0) > 0 and x.get("thickness_mm", 0) > 0 for x in subs):
                    d["epsilon_r"] = round(stacked_er([(x["thickness_mm"], x["epsilon_r"]) for x in subs]), 6)
                    share = [x["thickness_mm"] / x["epsilon_r"] for x in subs]
                    d["loss_tangent"] = round(sum(s_ * x.get("loss_tangent", 0) for s_, x in zip(share, subs)) / sum(share), 6)
                else:
                    d.pop("epsilon_r", None)
                if names := list(dict.fromkeys(x["material"] for x in subs if "material" in x)):
                    d["material"] = " + ".join(names)
            lb = next(b for b in S.top_level_blocks(text, "layer", s) if text.startswith(f"(layer {S.q(l[1])}", b[0]))
            d["_raw"] = text[lb[0]:lb[1]]
            layers.append(d)
        cf = S.first(t, "copper_finish")
        return layers, (cf[1] if cf else "None"), (s, e), t
    return None, "None", None, None


def _layer_text(d: dict) -> str:
    i = "\n\t\t\t\t"
    out = f"(layer {S.q(d['name'])}{i}(type {S.q(d['type'])})"
    if d.get("color"):
        out += f"{i}(color {S.q(d['color'])})"
    if d.get("thickness_mm") is not None:
        out += f"{i}(thickness {_f(d['thickness_mm'])})"
    if d.get("material"):
        out += f"{i}(material {S.q(d['material'])})"
    if d.get("epsilon_r") is not None:
        out += f"{i}(epsilon_r {_f(d['epsilon_r'])})"
    if d.get("loss_tangent") is not None:
        out += f"{i}(loss_tangent {_f(d['loss_tangent'])})"
    return out + "\n\t\t\t)"


def _public(layers: list[dict]) -> list[dict]:
    return [{k: v for k, v in d.items() if not k.startswith("_")} for d in layers]


def _copper_count_from_text(text: str) -> int:
    ls = text.find("\n\t(layers")
    e = S.block_end(text, ls + 1)
    return len(re.findall(r'\(\d+\s+"(?:F|B|In\d+)\.Cu"', text[ls:e]))


@mcp.tool()
def get_stackup_layers(board_path: str) -> dict:
    """The board's physical stackup, read from the file: each layer top to bottom (name, type
    copper/core/prepreg/mask..., thickness_mm, material, epsilon_r, loss_tangent), the copper finish
    (a dielectric made of several sheets has 'sublayers', each sheet's own figures; its thickness_mm is their
    total and its epsilon_r the combined one, as capacitors in series),
    and the board thickness. has_stackup=False means the board has no explicit stackup yet and
    KiCad's default for its copper count is shown."""
    p = Path(board_path)
    if not p.is_file():
        raise FileNotFoundError(f"No board at {p}")
    text = p.read_text(encoding="utf-8")
    n = _copper_count_from_text(text)
    layers, finish, span, _ = _read_stackup(text)
    m = re.search(r"\(general\s*\(thickness\s+([-\d.eE]+)", text)
    return {"copper_layers": n, "has_stackup": span is not None,
            "layers": _public(layers if layers is not None else _default_layers(n)),
            "copper_finish": finish, "board_thickness_mm": round(float(m.group(1)), 6) if m else None}


@mcp.tool()
def set_stackup(board_path: str, copper_layers: int | None = None, dielectrics: list[dict] | None = None,
                copper_thickness_mm: float | list[float] | None = None, copper_finish: str | None = None) -> dict:
    """Set the physical layer stack. copper_layers (2, 4, ... 32) changes the copper count and lays
    out a fresh 1.6 mm FR4 stack. dielectrics edits the layers between copper, numbered from the top
    (1 = between F.Cu and the next copper): [{"index": 1, "thickness_mm": 0.2, "material": "FR4",
    "epsilon_r": 4.3, "loss_tangent": 0.02, "type": "prepreg"}]. copper_thickness_mm sets every
    copper layer (0.035 = 1 oz), or, as a list, each from the top: multilayer boards usually have thinner copper
    inside ([0.035, 0.0152, 0.0152, 0.035]). copper_finish e.g. "ENIG", "HAL lead-free". The board thickness is
    set to the sum of the stack. Returns the resulting stackup."""
    path = Path(board_path)
    if not path.is_file():
        raise FileNotFoundError(f"No board at {path}")
    if app._BATCH["key"] == app._ckey(path):
        raise ValueError("set_stackup edits the file directly; call it outside pcb_apply")
    if copper_layers is not None:
        _int(copper_layers, "copper_layers")
        if not 2 <= copper_layers <= 32 or copper_layers % 2:
            raise ValueError("copper_layers must be an even number from 2 to 32")
    if dielectrics is not None and (not isinstance(dielectrics, (list, tuple)) or
                                    not all(isinstance(d, dict) for d in dielectrics)):
        raise ValueError("dielectrics must be a list of {index, thickness_mm, material, epsilon_r, loss_tangent, type}")
    each = copper_thickness_mm if isinstance(copper_thickness_mm, (list, tuple)) else None
    cu_mm = None if copper_thickness_mm is None or each is not None else \
        _num(copper_thickness_mm, "copper_thickness_mm", 0.005, 0.5)
    if copper_finish is not None:
        _text(copper_finish, "copper_finish", 60)
    if copper_layers is None and not dielectrics and copper_thickness_mm is None and copper_finish is None:
        raise ValueError("nothing to set: give copper_layers, dielectrics, copper_thickness_mm or copper_finish")
    b = load(board_path)
    current = b.GetCopperLayerCount()
    n = copper_layers or current
    if each is not None and len(each) != n:
        raise ValueError(f"copper_thickness_mm lists {len(each)} layers, the board has {n}")
    cu = [_num(v, f"copper_thickness_mm[{i}]", 0.005, 0.5) for i, v in enumerate(each)] if each is not None else [cu_mm] * n
    edits = {}
    for d in dielectrics or []:
        bad = set(d) - _DI_KEYS
        if bad:
            raise ValueError(f"unknown dielectric keys {sorted(bad)}; allowed {sorted(_DI_KEYS)}")
        i = _int(d.get("index"), "dielectric index")
        if not 1 <= i <= n - 1:
            raise ValueError(f"dielectric index must be 1..{n - 1} for {n} copper layers")
        e = {}
        if "thickness_mm" in d:
            e["thickness_mm"] = _num(d["thickness_mm"], "thickness_mm", 0.01, 5)
        if "material" in d:
            e["material"] = _text(d["material"], "material", 60)
        if "epsilon_r" in d:
            e["epsilon_r"] = _num(d["epsilon_r"], "epsilon_r", 1, 20)
        if "loss_tangent" in d:
            e["loss_tangent"] = _num(d["loss_tangent"], "loss_tangent", 0, 1)
        if "type" in d:
            if d["type"] not in _DIELECTRIC_TYPES:
                raise ValueError(f"dielectric type must be one of {_DIELECTRIC_TYPES}")
            e["type"] = d["type"]
        edits.setdefault(i, {}).update(e)
    check_not_open(board_path)
    if n != current:
        keep = {app.layer_id(b, nm) for nm in _copper_names(n)}
        stray = [t for t in b.GetTracks() if t.Type() != pcbnew.PCB_VIA_T and t.IsOnCopperLayer()
                 and t.GetLayer() not in keep]
        stray += [z for z in b.Zones() if any(z.IsOnLayer(l) for l in range(pcbnew.PCB_LAYER_ID_COUNT)
                                              if pcbnew.IsCopperLayer(l) and l not in keep)]
        if stray:
            raise ValueError(f"{len(stray)} track(s)/zone(s) sit on copper layers a {n}-layer board drops; "
                             "move or delete them first")
        b.SetCopperLayerCount(n)
        save(b, board_path)
    text = path.read_text(encoding="utf-8")
    old, finish, span, _ = _read_stackup(text)
    old_cu = [l for l in (old or []) if l["type"] == "copper"]
    if old is None or len(old_cu) != n:
        layers = _default_layers(n, cu_mm or (old_cu[0]["thickness_mm"] if old_cu and "thickness_mm" in old_cu[0]
                                              else _CU_MM))
    else:
        layers = old
    di = [l for l in layers if l["type"] in _DIELECTRIC_TYPES or l["name"].startswith("dielectric")]
    for i, e in edits.items():
        d = di[i - 1]
        d.update(e)
        d.pop("_raw", None)
        d.pop("sublayers", None)
    for l, mm_ in zip([l for l in layers if l["type"] == "copper"], cu):
        if mm_ is not None and l.get("thickness_mm") != mm_:
            l["thickness_mm"] = mm_
            l.pop("_raw", None)
    if copper_finish is not None:
        finish = copper_finish
    rest = ""
    if span is not None:  # keep the stackup's other settings (edge plating, castellation...)
        st_s, st_e = span
        tail = [text[s:e] for head in ("dielectric_constraints", "edge_connector", "castellated_pads",
                                       "edge_plating") for s, e in S.top_level_blocks(text, head, st_s)]
        rest = "".join("\n\t\t\t" + t for t in tail)
    if "dielectric_constraints" not in rest:
        rest += "\n\t\t\t(dielectric_constraints no)"
    body = "".join("\n\t\t\t" + (l.get("_raw") or _layer_text(l)) for l in layers)
    block = f"(stackup{body}\n\t\t\t(copper_finish {S.q(finish)}){rest}\n\t\t)"
    if span is not None:
        text = text[:span[0]] + block + text[span[1]:]
    else:
        ss, _ = _setup_span(text)
        at = ss + len("(setup")
        text = text[:at] + "\n\t\t" + block + text[at:]
    total = round(sum(l.get("thickness_mm") or 0 for l in layers), 6)
    text, k = re.subn(r"(\(general\s*\(thickness\s+)[-\d.eE]+", lambda m: m.group(1) + _f(total), text, count=1)
    if not k:
        raise ValueError("board file has no (general (thickness ...)) entry")
    check_not_open(board_path)
    write_text(path, text)
    app.forget(board_path)
    b2 = load(board_path)  # pcbnew must read it back
    if b2.GetCopperLayerCount() != n:
        raise RuntimeError(f"pcbnew reads {b2.GetCopperLayerCount()} copper layers after the edit, wanted {n}")
    return get_stackup_layers(board_path)
