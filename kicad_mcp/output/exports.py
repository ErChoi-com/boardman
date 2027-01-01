"""Every output kicad-cli 10 can produce, with its options, and a check of what was written.

kicad-cli exits 0 in several failure cases (a missing or unparsable jobset, an unknown footprint
name, a layer that is not enabled), so every tool here checks that the files it promised exist and
are the format they claim, and returns a short summary of what is in them.

Output paths default to <design folder>/outputs/<kind>/. An output that would overwrite a design
file (.kicad_pcb/.kicad_sch/.kicad_pro/..., a library, a lib table, or the input itself) is
refused. Options are validated before kicad-cli runs: unknown names, wrong types, values that look
like command-line flags and control characters are all refused with ValueError/TypeError.
"""
from __future__ import annotations

import csv
import gzip
import io
import json
import math
import os
import re
import shutil
import struct
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pcbnew

from ..app import check_not_open, layer_id, load, mcp, read_board
from ..app import cli as _app_cli
from ..app import run_cli
from ..kicad import older
from ..kicad.files import held_back, read_text, write_bytes, write_text


def cli(*args: str, timeout: int = 300) -> str:
    """app.cli, plus: kicad-cli prints its usage and exits 0 on some argument errors."""
    msg = _app_cli(*args, timeout=timeout)
    if re.search(r"^(Usage: |Unknown argument)", msg, re.M):
        raise RuntimeError(f"kicad-cli rejected the arguments: {msg}")
    return msg

# ----------------------------------------------------------------------------- paths
_DESIGN_SUFFIXES = {".kicad_pcb", ".kicad_sch", ".kicad_pro", ".kicad_prl", ".kicad_sym", ".kicad_mod",
                    ".kicad_dru", ".kicad_wks", ".kicad_jobset", ".lck"}
_DESIGN_NAMES = {"fp-lib-table", "sym-lib-table", "design-block-lib-table"}
_CTRL = re.compile(r"[\x00-\x08\x0a-\x1f\x7f]")  # tab allowed (BOM delimiters)


def _text(v, what: str, *, allow_dash: bool = False, allow_empty: bool = False, max_len: int = 1000) -> str:
    if not isinstance(v, str):
        raise TypeError(f"{what} must be a string, got {type(v).__name__}")
    if not v and not allow_empty:
        raise ValueError(f"{what} must not be empty")
    if _CTRL.search(v) or len(v) > max_len:
        raise ValueError(f"{what} contains control characters or is too long")
    if v.startswith("-") and not allow_dash:
        raise ValueError(f"{what} {v!r} looks like a command-line flag")
    return v


def _input(path, *suffixes: str, is_dir: bool = False) -> Path:
    p = Path(_text(path if isinstance(path, str) else str(path) if isinstance(path, Path) else path, "path"))
    if not p.exists():
        raise FileNotFoundError(f"No such file: {p}")
    if suffixes and p.suffix.lower() not in suffixes:
        raise ValueError(f"{p.name}: expected a {' or '.join(suffixes)} file")
    if is_dir and not p.is_dir():
        raise ValueError(f"{p} is not a folder")
    return p.resolve()


def _is_design(p: Path, protect: list[Path]) -> bool:
    rp = p.resolve()
    if any(rp == q.resolve() for q in protect):
        return True
    if p.suffix.lower() in _DESIGN_SUFFIXES or p.name.lower() in _DESIGN_NAMES:
        return True
    return any(part.lower().endswith(".pretty") for part in rp.parts)


def _ply_supported() -> None:
    """Refuse PLY on a KiCad that can't write it. The PLY writer is OpenCASCADE's, from 7.7 on, and what
    counts is the version KiCad was built with (Ubuntu 24.04's KiCad: 7.6.3), which kicad-cli reports."""
    m = re.search(r"^\s*OCC:\s*((\d+)\.(\d+)\S*)", cli("version", "--format=about"), re.M)
    if m and (int(m.group(2)), int(m.group(3))) < (7, 7):
        raise ValueError(f"this KiCad can't export PLY: it is built with OpenCASCADE {m.group(1)}, and PLY needs "
                         "7.7 or later. Use format 'stl' or 'glb' for a mesh, or a KiCad built with a newer OpenCASCADE")


def _out(src: Path, output, sub: str, default_name: str | None, *, protect: list[Path] | None = None) -> Path:
    """Resolve an output file (default_name given) or folder (default_name None), refusing design files."""
    protect = list(protect or []) + [src]
    if output is None:
        p = src.parent / "outputs" / sub
        p = p / default_name if default_name else p
    else:
        p = Path(_text(str(output) if isinstance(output, Path) else output, "output"))
        if not p.is_absolute():
            p = src.parent / p
        if default_name and (p.is_dir() or (not p.suffix and not p.exists())):
            p = p / default_name
    if _is_design(p, protect):
        raise ValueError(f"refusing to write {p}: it is (or would overwrite) a design file")
    if default_name is None and p.exists() and not p.is_dir():
        raise ValueError(f"{p} is a file; a folder is needed for this export")
    if default_name and p.is_dir():
        raise ValueError(f"{p} is a folder")
    try:
        (p if default_name is None else p.parent).mkdir(parents=True, exist_ok=True)
    except PermissionError:
        raise ValueError(f"cannot write to {p}; pass output= a folder you can write to") from None
    return p


def _snapshot(d: Path) -> dict:
    return {f: f.stat().st_mtime_ns for f in d.rglob("*") if f.is_file()} if d.exists() else {}


def _changed(d: Path, before: dict) -> list[str]:
    return sorted(str(f) for f, t in _snapshot(d).items() if before.get(f) != t)


def _expect_file(p: Path, t0: float, msg: str) -> None:
    if not p.exists() or p.stat().st_size == 0 or p.stat().st_mtime < t0 - 2:
        raise RuntimeError(f"kicad-cli did not write {p}: {msg}")


# ----------------------------------------------------------------------------- options
def _num(v, what, lo, hi, integer=False):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise TypeError(f"{what} must be a number, got {type(v).__name__}")
    if integer and not float(v).is_integer():
        raise ValueError(f"{what} must be a whole number")
    if not math.isfinite(v) or not lo <= v <= hi:
        raise ValueError(f"{what} {v!r} is outside {lo}..{hi}")
    return str(int(v)) if integer else f"{float(v):g}"


def _vars(v) -> list[str]:
    if not isinstance(v, dict):
        raise TypeError("define_vars must be a dict {name: value}")
    out = []
    for k, val in v.items():
        if not isinstance(k, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", k):
            raise ValueError(f"bad variable name {k!r}")
        out += ["-D", f"{k}={_text(str(val) if isinstance(val, (int, float)) else val, k, allow_dash=True, allow_empty=True)}"]
    return out


def _layer_names(board, layers, what="layers") -> str:
    """Validate a layer list (str 'F.Cu,B.Cu' or list) against the board (None: any layer); return canonical names."""
    if isinstance(layers, str):
        items = [x.strip() for x in layers.split(",") if x.strip()]
    elif isinstance(layers, (list, tuple)):
        items = list(layers)
    else:
        raise TypeError(f"{what} must be a list of layer names or a comma-separated string")
    if not items:
        raise ValueError(f"{what} is empty")
    out = []
    for name in items:
        _text(name, "layer")
        lid = layer_id(board, name)
        if board is not None and not board.IsLayerEnabled(lid):
            raise ValueError(f"layer {name!r} is not enabled on this board")
        out.append(pcbnew.BOARD.GetStandardLayerName(lid))
    return ",".join(dict.fromkeys(out))


def _build(spec: dict, options: dict | None, ctx: dict) -> list[str]:
    """options {name: value} -> argv, by a spec {name: (flag, kind)}.
    kinds: 'flag', 'str', 'str-' (may start with '-' / be empty), ('int'|'float', lo, hi), tuple of
    choices, 'layers', 'vars', 'in' (existing file), 'out' (output file, guarded)."""
    if options is None:
        return []
    if not isinstance(options, dict):
        raise TypeError("options must be a dict")
    args = []
    for name, val in options.items():
        if name not in spec:
            raise ValueError(f"unknown option {name!r}; options here: {sorted(spec)}")
        flag, kind = spec[name]
        if val is None:
            continue
        if kind == "flag":
            if not isinstance(val, bool):
                raise TypeError(f"{name} must be true/false")
            if val:
                args.append(flag)
        elif kind == "str":
            args.append(f"{flag}={_text(val, name)}")
        elif kind == "str-":
            args.append(f"{flag}={_text(val, name, allow_dash=True, allow_empty=True)}")
        elif kind == "vars":
            args += _vars(val)
        elif kind == "layers":
            args.append(f"{flag}={_layer_names(ctx['board'], val, name)}")
        elif kind == "in":
            args.append(f"{flag}={_input(val)}")
        elif kind == "out":
            args.append(f"{flag}={_out(ctx['src'], val, 'reports', 'report.txt', protect=ctx.get('protect'))}")
        elif isinstance(kind, tuple) and kind and kind[0] in ("int", "float"):
            args.append(f"{flag}={_num(val, name, kind[1], kind[2], kind[0] == 'int')}")
        elif isinstance(kind, tuple):
            choices = {str(c).lower(): c for c in kind}
            key = str(val).lower() if isinstance(val, (str, int)) and not isinstance(val, bool) else None
            if key not in choices:
                raise ValueError(f"{name} must be one of {list(kind)}, got {val!r}")
            args.append(f"{flag}={choices[key]}")
        else:  # pragma: no cover
            raise AssertionError(kind)
    return args


def _variant(v) -> list[str]:
    if v is None:
        return []
    vs = [v] if isinstance(v, str) else v
    if not isinstance(vs, (list, tuple)):
        raise TypeError("variant must be a name or a list of names")
    return [f"--variant={_text(x, 'variant')}" for x in vs]


# ----------------------------------------------------------------------------- 3D
FORMATS_3D = {"step": ".step", "stpz": ".stpz", "brep": ".brep", "xao": ".xao", "glb": ".glb", "ply": ".ply",
              "stl": ".stl", "u3d": ".u3d", "3dpdf": ".pdf", "vrml": ".wrl"}
_3D_FLAGS = {  # name -> (flag, default)
    "board_only": ("--board-only", False), "subst_models": ("--subst-models", False),
    "no_dnp": ("--no-dnp", False), "no_unspecified": ("--no-unspecified", False),
    "include_tracks": ("--include-tracks", False), "include_pads": ("--include-pads", False),
    "include_zones": ("--include-zones", False), "include_inner_copper": ("--include-inner-copper", False),
    "include_silkscreen": ("--include-silkscreen", False), "include_soldermask": ("--include-soldermask", False),
    "fuse_shapes": ("--fuse-shapes", False), "fill_all_vias": ("--fill-all-vias", False),
    "cut_vias_in_body": ("--cut-vias-in-body", False), "no_extra_pad_thickness": ("--no-extra-pad-thickness", False),
}
_VRML_OK = {"no_dnp", "no_unspecified"}


def _f(v):
    return f"{v:.6g}"


def inspect_3d(path: str, fmt: str) -> dict:
    """Read a 3D export back: format magic, and size/bounding box where the format carries geometry
    (mm; GLB converted from metres)."""
    p = Path(path)
    data = p.read_bytes()
    res: dict = {"bytes": len(data), "ok": False}
    if fmt in ("step", "stpz"):
        text = (gzip.decompress(data) if data[:2] == b"\x1f\x8b" else data).decode("utf-8", "replace")
        res["products"] = sorted(set(re.findall(r"PRODUCT\('([^']*)'", text)))
        res["ok"] = text.startswith("ISO-10303-21;") and "END-ISO-10303-21;" in text
    elif fmt == "stl":
        if data[:5] == b"solid" and b"facet" in data[:400]:
            t = data.decode("ascii", "replace")
            res["triangles"] = t.count("facet normal")
            pts = [tuple(map(float, m)) for m in re.findall(r"vertex\s+(\S+)\s+(\S+)\s+(\S+)", t)]
        else:
            n = struct.unpack("<I", data[80:84])[0]
            res["triangles"] = n
            pts = []
            for i in range(n):
                v = struct.unpack("<9f", data[84 + 50 * i + 12:84 + 50 * i + 48])
                pts += [v[0:3], v[3:6], v[6:9]]
        if pts:
            lo = [min(c) for c in zip(*pts)]
            hi = [max(c) for c in zip(*pts)]
            res["size_mm"] = [round(h - l, 4) for l, h in zip(lo, hi)]
        res["ok"] = res["triangles"] > 0
    elif fmt == "glb":
        magic, ver, length = struct.unpack("<4sII", data[:12])
        clen = struct.unpack("<I", data[12:16])[0]
        j = json.loads(data[20:20 + clen])
        acc = [j["accessors"][pr["attributes"]["POSITION"]] for m in j.get("meshes", []) for pr in m["primitives"]
               if "POSITION" in pr.get("attributes", {})]
        if acc:
            lo = [min(a["min"][k] for a in acc) for k in range(3)]
            hi = [max(a["max"][k] for a in acc) for k in range(3)]
            s = [(h - l) * 1000 for l, h in zip(lo, hi)]
            res["size_mm"] = [round(s[0], 4), round(s[2], 4), round(s[1], 4)]  # x, y(board), z(height)
        res["meshes"] = len(j.get("meshes", []))
        res["ok"] = magic == b"glTF" and ver == 2 and length == len(data) and bool(acc)
    elif fmt == "ply":
        head = data.split(b"end_header", 1)[0].decode("ascii", "replace")
        nv = re.search(r"element vertex (\d+)", head)
        nf = re.search(r"element face (\d+)", head)
        res["vertices"], res["faces"] = int(nv.group(1)) if nv else 0, int(nf.group(1)) if nf else 0
        res["ok"] = head.startswith("ply") and res["faces"] > 0
    elif fmt == "vrml":
        t = data[:200000].decode("utf-8", "replace")
        res["shapes"] = data.count(b"Shape {") + data.count(b"Shape{")
        res["ok"] = t.startswith("#VRML V2.0") and b"IndexedFaceSet" in data
    elif fmt == "brep":
        res["ok"] = data.lstrip()[:19] == b"CASCADE Topology V1" and b"TShapes" in data
    elif fmt == "xao":
        root = ET.fromstring(data)
        sh = root.find("./geometry/shape")
        res["ok"] = root.tag == "XAO" and sh is not None and "CASCADE Topology" in (sh.text or "")
    elif fmt == "u3d":
        res["ok"] = data[:4] == b"U3D\x00"
    elif fmt == "3dpdf":
        res["ok"] = data[:5] == b"%PDF-" and b"/U3D" in data
    return res


@mcp.tool()
def export_3d(board_path: str, format: str = "step", output: str | None = None, board_only: bool = False,
              components: bool = True, board_body: bool = True, include_tracks: bool = False,
              include_pads: bool = False, include_zones: bool = False, include_inner_copper: bool = False,
              include_silkscreen: bool = False, include_soldermask: bool = False, subst_models: bool = False,
              no_dnp: bool = False, no_unspecified: bool = False, component_filter: str | None = None,
              net_filter: str | None = None, origin: str = "absolute", user_origin: str | None = None,
              fuse_shapes: bool = False, fill_all_vias: bool = False, cut_vias_in_body: bool = False,
              no_extra_pad_thickness: bool = False, min_distance_mm: float | None = None,
              optimize_step: bool = True, vrml_units: str = "mm", vrml_models_dir: str | None = None,
              vrml_models_relative: bool = False, variant: str | None = None, define_vars: dict | None = None,
              options: dict | None = None) -> dict:
    """3D model of the board. format: step, stpz (gzipped STEP), brep, xao, glb (binary glTF), ply, stl,
    u3d, 3dpdf (PDF with an embedded U3D model), vrml (.wrl). ply needs a KiCad built with OpenCASCADE
    7.7 or later (Ubuntu 24.04's is not) and is refused on others.
    board_only: just the board (no parts); components=False / board_body=False drop parts / the
    board body. include_tracks/pads/zones/inner_copper/silkscreen/soldermask add copper and
    graphics. component_filter 'R*,U1' keeps matching parts; net_filter 'GND' keeps that net's copper.
    subst_models: use STEP/IGES models in place of VRML ones. no_dnp / no_unspecified drop DNP /
    'unspecified'-type parts. origin: absolute | grid | drill, or user_origin '25x30mm'.
    fuse_shapes, fill_all_vias, cut_vias_in_body, no_extra_pad_thickness, min_distance_mm,
    optimize_step (STEP: False keeps parametric curves). VRML takes only no_dnp, no_unspecified,
    user_origin, vrml_units (mm, m, in, tenths), vrml_models_dir, vrml_models_relative.
    options: the same names as a dict. Returns the file and a check read back from it (size in mm
    for stl/glb, products for STEP)."""
    fmt = _text(format, "format").lower()
    if fmt not in FORMATS_3D:
        raise ValueError(f"format must be one of {list(FORMATS_3D)}")
    loc = dict(locals())
    if options is not None:
        if not isinstance(options, dict):
            raise TypeError("options must be a dict")
        allowed = set(_3D_FLAGS) | {"components", "board_body", "component_filter", "net_filter", "origin",
                                    "user_origin", "min_distance_mm", "optimize_step", "vrml_units",
                                    "vrml_models_dir", "vrml_models_relative", "variant", "define_vars"}
        for k, v in options.items():
            if k not in allowed:
                raise ValueError(f"unknown option {k!r}; options: {sorted(allowed)}")
            loc[k] = v
    src = _input(board_path, ".kicad_pcb")
    if fmt == "ply":
        _ply_supported()
    out = _out(src, output, fmt, f"{src.stem}{FORMATS_3D[fmt]}")
    args = ["pcb", "export", fmt, "-f"]
    used = []
    for name, (flag, default) in _3D_FLAGS.items():
        v = loc[name]
        if not isinstance(v, bool):
            raise TypeError(f"{name} must be true/false")
        if v != default:
            args.append(flag)
            used.append(name)
    for name, flag in (("components", "--no-components"), ("board_body", "--no-board-body"),
                       ("optimize_step", "--no-optimize-step")):
        v = loc[name]
        if not isinstance(v, bool):
            raise TypeError(f"{name} must be true/false")
        if not v:
            if name == "optimize_step" and fmt not in ("step", "stpz"):
                raise ValueError("optimize_step applies to step/stpz only")
            args.append(flag)
            used.append(name)
    for name, flag in (("component_filter", "--component-filter"), ("net_filter", "--net-filter")):
        if loc[name] is not None:
            args.append(f"{flag}={_text(loc[name], name)}")
            used.append(name)
    o = _text(loc["origin"], "origin").lower()
    if o not in ("absolute", "grid", "drill"):
        raise ValueError("origin must be absolute, grid or drill (or pass user_origin)")
    if o != "absolute":
        args.append(f"--{o}-origin")
        used.append("origin")
    if loc["user_origin"] is not None:
        uo = _text(loc["user_origin"], "user_origin")
        if not re.fullmatch(r"\d+(\.\d+)?x\d+(\.\d+)?(mm|in|inch)?", uo):
            raise ValueError("user_origin must look like '25x30mm' or '1x1in' (kicad-cli takes no negatives)")
        if o != "absolute":
            raise ValueError("give either origin or user_origin")
        args.append(f"--user-origin={uo}")
    if loc["min_distance_mm"] is not None:
        args.append(f"--min-distance={_num(loc['min_distance_mm'], 'min_distance_mm', 1e-6, 10)}mm")
        used.append("min_distance_mm")
    if fmt == "vrml":
        bad = [u for u in used if u not in _VRML_OK]
        if bad:
            raise ValueError(f"VRML export does not support {bad}")
        u = _text(loc["vrml_units"], "vrml_units")
        if u not in ("mm", "m", "in", "tenths"):
            raise ValueError("vrml_units must be mm, m, in or tenths")
        args.append(f"--units={u}")
        if loc["vrml_models_dir"] is not None:
            md = _text(loc["vrml_models_dir"], "vrml_models_dir")
            if Path(md).is_absolute() or ".." in Path(md).parts:
                raise ValueError("vrml_models_dir is a folder name next to the output")
            args.append(f"--models-dir={md}")
        if not isinstance(loc["vrml_models_relative"], bool):
            raise TypeError("vrml_models_relative must be true/false")
        if loc["vrml_models_relative"]:
            args.append("--models-relative")
    elif loc["vrml_models_dir"] is not None or loc["vrml_models_relative"] or loc["vrml_units"] != "mm":
        raise ValueError("vrml_* options apply to format='vrml' only")
    args += _variant(loc["variant"])
    if loc["define_vars"] is not None:
        args += _vars(loc["define_vars"])
    t0 = time.time()
    msg = cli(*args, "-o", str(out), str(src), timeout=900)
    _expect_file(out, t0, msg)
    chk = inspect_3d(str(out), fmt)
    if not chk["ok"]:
        raise RuntimeError(f"{out.name} is not a valid {fmt} file: {chk}")
    return {"format": fmt, "file": str(out), "check": chk}


# ----------------------------------------------------------------------------- fabrication
_DNP_FAB = {"sketch_pads_on_fab_layers": ("--sketch-pads-on-fab-layers", "flag"),
            "hide_dnp_on_fab_layers": ("--hide-DNP-footprints-on-fab-layers", "flag"),
            "sketch_dnp_on_fab_layers": ("--sketch-DNP-footprints-on-fab-layers", "flag"),
            "crossout_dnp_on_fab_layers": ("--crossout-DNP-footprints-on-fab-layers", "flag")}
_FAB = {
    "gerbers": ({"layers": ("--layers", "layers"), "common_layers": ("--common-layers", "layers"),
                 "drawing_sheet": ("--drawing-sheet", "in"), "define_vars": ("", "vars"),
                 "exclude_refdes": ("--exclude-refdes", "flag"), "exclude_value": ("--exclude-value", "flag"),
                 "include_border_title": ("--include-border-title", "flag"), **_DNP_FAB,
                 "no_x2": ("--no-x2", "flag"), "no_netlist": ("--no-netlist", "flag"),
                 "subtract_soldermask": ("--subtract-soldermask", "flag"),
                 "disable_aperture_macros": ("--disable-aperture-macros", "flag"),
                 "use_drill_file_origin": ("--use-drill-file-origin", "flag"),
                 "precision": ("--precision", ("int", 5, 6)), "no_protel_ext": ("--no-protel-ext", "flag"),
                 "check_zones": ("--check-zones", "flag"), "board_plot_params": ("--board-plot-params", "flag")},
                None),
    "drill": ({"format": ("--format", ("excellon", "gerber")), "drill_origin": ("--drill-origin", ("absolute", "plot")),
               "excellon_zeros_format": ("--excellon-zeros-format", ("decimal", "suppressleading", "suppresstrailing", "keep")),
               "excellon_oval_format": ("--excellon-oval-format", ("route", "alternate")),
               "excellon_units": ("--excellon-units", ("in", "mm")), "excellon_mirror_y": ("--excellon-mirror-y", "flag"),
               "excellon_min_header": ("--excellon-min-header", "flag"),
               "excellon_separate_th": ("--excellon-separate-th", "flag"), "generate_map": ("--generate-map", "flag"),
               "generate_report": ("--generate-report", "flag"), "report_path": ("--report-path", "out"),
               "generate_tenting": ("--generate-tenting", "flag"),
               "map_format": ("--map-format", ("pdf", "gerberx2", "ps", "dxf", "svg")),
               "gerber_precision": ("--gerber-precision", ("int", 5, 6))}, None),
    "pos": ({"side": ("--side", ("front", "back", "both")), "format": ("--format", ("ascii", "csv", "gerber")),
             "units": ("--units", ("in", "mm")), "bottom_negate_x": ("--bottom-negate-x", "flag"),
             "use_drill_file_origin": ("--use-drill-file-origin", "flag"), "smd_only": ("--smd-only", "flag"),
             "exclude_fp_th": ("--exclude-fp-th", "flag"), "exclude_dnp": ("--exclude-dnp", "flag"),
             "gerber_board_edge": ("--gerber-board-edge", "flag")}, ".csv"),
    "ipc2581": ({"drawing_sheet": ("--drawing-sheet", "in"), "define_vars": ("", "vars"),
                 "precision": ("--precision", ("int", 1, 9)), "compress": ("--compress", "flag"),
                 "version": ("--version", ("B", "C")), "units": ("--units", ("mm", "inch")),
                 "bom_col_int_id": ("--bom-col-int-id", "str"), "bom_col_mfg_pn": ("--bom-col-mfg-pn", "str"),
                 "bom_col_mfg": ("--bom-col-mfg", "str"), "bom_col_dist_pn": ("--bom-col-dist-pn", "str"),
                 "bom_col_dist": ("--bom-col-dist", "str"), "bom_rev": ("--bom-rev", "str")}, ".xml"),
    "odb": ({"drawing_sheet": ("--drawing-sheet", "in"), "define_vars": ("", "vars"),
             "precision": ("--precision", ("int", 1, 6)), "compression": ("--compression", ("zip", "tgz", "none")),
             "units": ("--units", ("mm", "inch")), "check_zones": ("--check-zones", "flag")}, ".zip"),
    "ipcd356": ({}, ".d356"),
    "gencad": ({"define_vars": ("", "vars"), "flip_bottom_pads": ("--flip-bottom-pads", "flag"),
                "unique_pins": ("--unique-pins", "flag"), "unique_footprints": ("--unique-footprints", "flag"),
                "use_drill_origin": ("--use-drill-origin", "flag"),
                "store_origin_coord": ("--store-origin-coord", "flag")}, ".cad"),
    "stats": ({"format": ("--format", ("json", "report")), "units": ("--units", ("in", "mm")),
               "exclude_footprints_without_pads": ("--exclude-footprints-without-pads", "flag"),
               "subtract_holes_from_board": ("--subtract-holes-from-board", "flag"),
               "subtract_holes_from_copper": ("--subtract-holes-from-copper", "flag")}, ".json"),
}
_HAS_VARIANT = {"gerbers", "pos", "ipc2581", "odb"}


def _fab_check(fmt: str, files: list[str], opts: dict) -> dict:
    p = Path(files[0]) if files else None
    if fmt == "gerbers":
        bad = [f for f in files if f.endswith((".gbrjob",)) is False and not Path(f).read_text(
            encoding="ascii", errors="replace").rstrip().endswith("M02*")]
        return {"ok": bool(files) and not bad, "layers": sum(not f.endswith(".gbrjob") for f in files), "bad": bad}
    if fmt == "drill":
        drl = [f for f in files if f.endswith((".drl", ".gbr"))]
        holes = 0
        for f in drl:
            t = Path(f).read_text(encoding="ascii", errors="replace")
            holes += len(re.findall(r"^X[-\d.]+Y[-\d.]+", t, re.M))
        return {"ok": bool(drl), "drill_files": len(drl), "holes": holes}
    if fmt == "ipc2581":
        data = p.read_bytes()
        if data[:2] == b"PK":
            with zipfile.ZipFile(p) as z:
                data = z.read(z.namelist()[0])
        root = ET.fromstring(data)
        ns = "{http://webstds.ipc.org/2581}"
        return {"ok": root.tag == f"{ns}IPC-2581", "components": len(list(root.iter(f"{ns}Component"))),
                "nets": len({s.get('net') for s in root.iter(f"{ns}Set") if s.get("net")})}
    if fmt == "odb":
        if p.is_dir():
            names = [str(f.relative_to(p)).replace(os.sep, "/") for f in p.rglob("*")]
        elif p.suffix == ".zip":
            with zipfile.ZipFile(p) as z:
                names = z.namelist()
        else:
            import tarfile
            with tarfile.open(p) as t:
                names = t.getnames()
        return {"ok": any(n.endswith("matrix/matrix") for n in names) and any("steps/" in n for n in names),
                "entries": len(names)}
    if fmt == "ipcd356":
        lines = p.read_text(encoding="ascii", errors="replace").splitlines()
        return {"ok": bool(lines) and lines[-1].startswith("999"),
                "pad_records": sum(ln[:3] in ("317", "327", "367") for ln in lines)}
    if fmt == "gencad":
        t = p.read_text(encoding="utf-8", errors="replace")
        return {"ok": "$COMPONENTS" in t and "$SIGNALS" in t,
                "components": len(re.findall(r'^COMPONENT "', t, re.M))}
    if fmt == "pos":
        t = p.read_text(encoding="utf-8", errors="replace")
        return {"ok": bool(t.strip()), "lines": len(t.splitlines())}
    if fmt == "stats":
        return {"ok": p.stat().st_size > 0}
    return {"ok": True}


@mcp.tool()
def export_fabrication(board_path: str, format: str, output: str | None = None, options: dict | None = None,
                       variant: str | None = None) -> dict:
    """Manufacturing data with every kicad-cli option. format and its options (all optional):
    gerbers (folder): layers 'F.Cu,B.Cu,...', common_layers, precision 5|6, no_x2, no_netlist,
      subtract_soldermask, disable_aperture_macros, use_drill_file_origin, no_protel_ext,
      board_plot_params (use the board's stored plot settings), exclude_refdes, exclude_value,
      include_border_title, sketch_pads_on_fab_layers, hide/sketch/crossout_dnp_on_fab_layers,
      check_zones, drawing_sheet, define_vars.
    drill (folder): format excellon|gerber, drill_origin absolute|plot, excellon_units in|mm,
      excellon_zeros_format, excellon_oval_format route|alternate, excellon_mirror_y,
      excellon_min_header, excellon_separate_th, generate_map + map_format pdf|gerberx2|ps|dxf|svg,
      generate_report (+report_path), generate_tenting, gerber_precision.
    pos: format csv|ascii|gerber (default csv), units mm|in (default mm), side front|back|both,
      smd_only, exclude_fp_th, exclude_dnp, bottom_negate_x, use_drill_file_origin, gerber_board_edge.
    ipc2581: version B|C, units mm|inch, precision, compress (zip), bom_col_int_id / bom_col_mfg_pn /
      bom_col_mfg / bom_col_dist_pn (field names), bom_col_dist (distributor name), bom_rev.
    odb (ODB++): compression zip|tgz|none (folder), units, precision, check_zones.
    ipcd356 (bare-board test netlist), gencad: flip_bottom_pads, unique_pins, unique_footprints,
      use_drill_origin, store_origin_coord.  stats: format json|report, units, exclude_footprints_without_pads,
      subtract_holes_from_board/copper (json is returned parsed as 'data').
    variant: assembly variant (gerbers, pos, ipc2581, odb). For a ready-to-upload fab order use fab_package."""
    fmt = _text(format, "format").lower()
    if fmt not in _FAB:
        raise ValueError(f"format must be one of {list(_FAB)}")
    spec, ext = _FAB[fmt]
    src = _input(board_path, ".kicad_pcb")
    opts = dict(options or {}) if options is None or isinstance(options, dict) else None
    if opts is None:
        raise TypeError("options must be a dict")
    if fmt == "pos":
        opts.setdefault("format", "csv")
        opts.setdefault("units", "mm")
        ext = {"csv": ".csv", "ascii": ".pos", "gerber": ".gbr"}.get(str(opts["format"]).lower(), ".csv")
    if fmt == "stats":
        opts.setdefault("format", "json")
        ext = ".json" if str(opts["format"]).lower() == "json" else ".rpt"
    if fmt == "odb":
        comp = str(opts.get("compression", "zip")).lower()
        ext = {"zip": ".zip", "tgz": ".tgz", "none": None}.get(comp, ".zip")
    if fmt == "ipc2581" and opts.get("compress") is True:
        ext = ".zip"
    board = read_board(str(src)) if any(spec.get(k, ("", ""))[1] == "layers" for k in opts) else None
    ctx = {"board": board, "src": src}
    args = _build(spec, opts, ctx)
    if variant is not None:
        if fmt not in _HAS_VARIANT:
            raise ValueError(f"variant does not apply to {fmt}")
        args += _variant(variant)
    is_dir = ext is None
    out = _out(src, output, fmt, None if is_dir else f"{src.stem}{'-' + fmt if fmt in ('ipc2581', 'odb', 'stats') else ''}{ext}")
    before = _snapshot(out if is_dir else out.parent)
    t0 = time.time()
    msg = cli("pcb", "export", fmt, *args, "-o", str(out) + (os.sep if is_dir else ""), str(src), timeout=900)
    if is_dir:
        files = _changed(out, before)
        if fmt == "odb":
            files = [str(out)] if files else []
        if not files:
            raise RuntimeError(f"kicad-cli wrote nothing to {out}: {msg}")
    else:
        _expect_file(out, t0, msg)
        files = [str(out)]
        extra = [f for f in _changed(out.parent, before) if f != str(out)]
        if fmt == "drill":
            files += extra
    res = {"format": fmt, "file": files[0] if not is_dir or fmt == "odb" else str(out), "files": files}
    if fmt in ("gerbers", "drill"):
        res["dir"] = str(out)
    chk = _fab_check(fmt, files, opts)
    if not chk.pop("ok"):
        raise RuntimeError(f"{fmt} output does not look valid: {chk}")
    res["check"] = chk
    if fmt == "stats" and str(opts["format"]).lower() == "json":
        res["data"] = json.loads(Path(files[0]).read_text(encoding="utf-8"))
    return res


# ----------------------------------------------------------------------------- 2D board plots
_PLOT_COMMON = {"drawing_sheet": ("--drawing-sheet", "in"), "define_vars": ("", "vars"),
                "subtract_soldermask": ("--subtract-soldermask", "flag"), **_DNP_FAB,
                "drill_marks": ("--drill-shape-opt", ("none", "small", "actual")),
                "scale": ("--scale", ("float", 0, 100)), "check_zones": ("--check-zones", "flag")}
_PLOT_COLOR = {"mirror": ("--mirror", "flag"), "negative": ("--negative", "flag"),
               "black_and_white": ("--black-and-white", "flag"), "theme": ("--theme", "str")}
_PLOT_TEXT = {"exclude_refdes": ("--exclude-refdes", "flag"), "exclude_value": ("--exclude-value", "flag"),
              "include_border_title": ("--include-border-title", "flag")}
_PLOT = {
    "pdf": {**_PLOT_COMMON, **_PLOT_COLOR, **_PLOT_TEXT, "bg_color": ("--bg-color", "str"),
            "no_property_popups": ("--no-property-popups", "flag")},
    "svg": {**_PLOT_COMMON, **_PLOT_COLOR, "page_size_mode": ("--page-size-mode", ("int", 0, 2)),
            "fit_page_to_board": ("--fit-page-to-board", "flag"),
            "exclude_drawing_sheet": ("--exclude-drawing-sheet", "flag")},
    "dxf": {**_PLOT_COMMON, **_PLOT_TEXT, "use_contours": ("--use-contours", "flag"),
            "use_drill_origin": ("--use-drill-origin", "flag"), "output_units": ("--output-units", ("mm", "in"))},
    "ps": {**_PLOT_COMMON, **_PLOT_COLOR, **_PLOT_TEXT,
           "track_width_correction": ("--track-width-correction", ("float", -1, 1)),
           "x_scale_factor": ("--x-scale-factor", ("float", 0.5, 2)),
           "y_scale_factor": ("--y-scale-factor", ("float", 0.5, 2)), "force_a4": ("--force-a4", "flag")},
}


@mcp.tool()
def export_board_plot(board_path: str, format: str = "pdf", layers: list[str] | str | None = None,
                      output: str | None = None, mode: str = "single", common_layers: list[str] | str | None = None,
                      options: dict | None = None, variant: str | None = None) -> dict:
    """2D plot of board layers: format pdf, svg, dxf or ps (HPGL was removed in KiCad 10).
    layers: e.g. ['F.Cu','F.Silkscreen','Edge.Cuts'] (default: copper + silkscreen + Edge.Cuts).
    mode: 'single' = all layers in one file; 'separate' = one file per layer (common_layers are added
    to each); 'multipage' (pdf only) = one PDF, one page per layer.
    options (all optional): mirror, negative, black_and_white, theme (pdf/svg/ps), drill_marks
    none|small|actual, scale (0 = fit), subtract_soldermask, exclude_refdes, exclude_value,
    include_border_title (pdf/dxf/ps), sketch_pads_on_fab_layers, hide/sketch/crossout_dnp_on_fab_layers,
    check_zones, drawing_sheet, define_vars; pdf: bg_color '#rrggbb', no_property_popups;
    svg: fit_page_to_board, exclude_drawing_sheet, page_size_mode 0|1|2; dxf: output_units mm|in,
    use_contours, use_drill_origin; ps: track_width_correction, x/y_scale_factor, force_a4."""
    fmt = _text(format, "format").lower()
    if fmt == "hpgl":
        raise ValueError("HPGL plotting was removed in KiCad 10 (kicad-cli: 'no longer supported'); use pdf, svg, dxf or ps")
    if fmt not in _PLOT:
        raise ValueError(f"format must be one of {list(_PLOT)}")
    md = _text(mode, "mode").lower()
    if md not in ("single", "separate", "multipage") or (md == "multipage" and fmt != "pdf"):
        raise ValueError("mode must be single or separate (or multipage for pdf)")
    src = _input(board_path, ".kicad_pcb")
    board = read_board(str(src))
    if layers is None:
        cu = [board.GetStandardLayerName(l) for l in board.GetEnabledLayers().CuStack()]
        layers = cu + ["F.Silkscreen", "B.Silkscreen", "Edge.Cuts"]
    lay = _layer_names(board, layers)
    com = _layer_names(board, common_layers, "common_layers") if common_layers is not None else None
    if md == "single" and com:
        lay = ",".join(dict.fromkeys(lay.split(",") + com.split(",")))
        com = None
    if options is not None and not isinstance(options, dict):
        raise TypeError("options must be a dict")
    opts = dict(options or {})
    if "drill_marks" in opts and opts["drill_marks"] is not None:
        dm = {"none": "0", "small": "1", "actual": "2"}
        if opts["drill_marks"] not in dm:
            raise ValueError("drill_marks must be none, small or actual")
        opts["drill_marks"] = None
        drill = ["--drill-shape-opt", dm[options["drill_marks"]]]
    else:
        drill = []
    if "bg_color" in opts and opts["bg_color"] is not None:
        bc = _text(opts["bg_color"], "bg_color")
        if not re.fullmatch(r"#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?|rgba?\([\d\s.,]+\)", bc):
            raise ValueError("bg_color must be #rrggbb, #rrggbbaa, rgb(r,g,b) or rgba(r,g,b,a)")
    args = _build(_PLOT[fmt], opts, {"board": board, "src": src}) + drill + _variant(variant)
    args += ["--layers", lay] + (["--common-layers", com] if com else [])
    args.append({"single": "--mode-single", "multipage": "--mode-multipage",
                 "separate": "--mode-separate" if fmt == "pdf" else "--mode-multi"}[md])
    is_dir = md == "separate"
    out = _out(src, output, f"plot_{fmt}", None if is_dir else f"{src.stem}.{fmt}")
    before = _snapshot(out if is_dir else out.parent)
    t0 = time.time()
    msg = cli("pcb", "export", fmt, *args, "-o", str(out) + (os.sep if is_dir else ""), str(src), timeout=600)
    if is_dir:
        files = [f for f in _changed(out, before) if f.lower().endswith("." + fmt)]
        if len(files) < len(lay.split(",")):
            raise RuntimeError(f"expected {len(lay.split(','))} {fmt} files, got {files}: {msg}")
    else:
        _expect_file(out, t0, msg)
        files = [str(out)]
    for f in files:
        head = Path(f).read_bytes()[:400].lstrip()
        okh = {"pdf": head.startswith(b"%PDF-"), "ps": head.startswith(b"%!PS"),
               "svg": b"<svg" in Path(f).read_bytes()[:4000], "dxf": head.startswith(b"0")}[fmt]
        if not okh:
            raise RuntimeError(f"{f} is not a {fmt} file")
    res = {"format": fmt, "mode": md, "layers": lay.split(","), "files": files}
    if fmt == "pdf":
        res["pages"] = [_pdf_pages(Path(f)) for f in files]
    return res


def _pdf_pages(p: Path) -> int:
    return len(re.findall(rb"/Type\s*/Page(?![a-zA-Z])", p.read_bytes()))


# ----------------------------------------------------------------------------- schematic
_SCH = {"theme": ("--theme", "str"), "default_font": ("--default-font", "str"),
        "draw_hop_over": ("--draw-hop-over", "flag"), "drawing_sheet_file": ("--drawing-sheet", "in"),
        "define_vars": ("", "vars")}
_SCH_BG = {"no_background_color": ("--no-background-color", "flag")}
_SCH_PDF = {"exclude_pdf_property_popups": ("--exclude-pdf-property-popups", "flag"),
            "exclude_pdf_hierarchical_links": ("--exclude-pdf-hierarchical-links", "flag"),
            "exclude_pdf_metadata": ("--exclude-pdf-metadata", "flag")}
_SCH_FMT = {"pdf": {**_SCH, **_SCH_BG, **_SCH_PDF}, "svg": {**_SCH, **_SCH_BG}, "ps": {**_SCH, **_SCH_BG},
            "dxf": dict(_SCH)}


def _root(schematic_path) -> Path:
    from ..sch.hierarchy import project_root
    src = _input(schematic_path, ".kicad_sch")
    return Path(project_root(str(src))).resolve()


@mcp.tool()
def export_schematic(schematic_path: str, format: str = "pdf", output: str | None = None,
                     pages: list[int] | None = None, black_and_white: bool = False, theme: str | None = None,
                     drawing_sheet: bool = True, options: dict | None = None, variant: str | None = None) -> dict:
    """Plot the whole schematic project (whichever sheet you pass): format pdf (one file, one page per
    sheet), svg / dxf / ps (one file per sheet). HPGL was removed in KiCad 10.
    pages: page numbers to plot, e.g. [1, 3] (default all). black_and_white, theme (colour theme name),
    drawing_sheet=False leaves out the frame and title block.
    options: default_font, draw_hop_over, drawing_sheet_file (.kicad_wks), define_vars,
    no_background_color (pdf/svg/ps), exclude_pdf_property_popups, exclude_pdf_hierarchical_links,
    exclude_pdf_metadata (pdf). Returns the files and, for pdf, the page count."""
    fmt = _text(format, "format").lower()
    if fmt == "hpgl":
        raise ValueError("HPGL plotting was removed in KiCad 10 (kicad-cli: 'no longer supported'); use pdf, svg, dxf or ps")
    if fmt not in _SCH_FMT:
        raise ValueError(f"format must be one of {list(_SCH_FMT)}")
    root = _root(schematic_path)
    if options is not None and not isinstance(options, dict):
        raise TypeError("options must be a dict")
    opts = dict(options or {})
    if theme is not None:
        opts["theme"] = theme
    args = _build(_SCH_FMT[fmt], opts, {"src": root})
    for name, v in (("black_and_white", black_and_white), ("drawing_sheet", drawing_sheet)):
        if not isinstance(v, bool):
            raise TypeError(f"{name} must be true/false")
    if black_and_white:
        args.append("--black-and-white")
    if not drawing_sheet:
        args.append("--exclude-drawing-sheet")
    if pages is not None:
        if not isinstance(pages, (list, tuple)) or not pages:
            raise TypeError("pages must be a non-empty list of page numbers")
        args.append("--pages=" + ",".join(_num(p, "page", 1, 9999, True) for p in pages))
    args += _variant(variant)
    is_dir = fmt != "pdf"
    out = _out(root, output, f"sch_{fmt}", None if is_dir else f"{root.stem}.pdf")
    before = _snapshot(out if is_dir else out.parent)
    t0 = time.time()
    msg = cli("sch", "export", fmt, *args, "-o", str(out) + (os.sep if is_dir else ""), str(root), timeout=600)
    if is_dir:
        files = [f for f in _changed(out, before) if f.lower().endswith("." + fmt)]
        if not files:
            raise ValueError(f"nothing was plotted (no such page?): {msg}")
    else:
        if not out.exists() or out.stat().st_mtime < t0 - 2:
            raise ValueError(f"nothing was plotted (no such page?): {msg}")
        files = [str(out)]
    res = {"format": fmt, "files": files}
    if fmt == "pdf":
        res["pages"] = _pdf_pages(out)
        if not res["pages"]:
            raise RuntimeError(f"{out} has no pages")
    return res


# ----------------------------------------------------------------------------- netlist
NETLIST_FORMATS = {"kicadsexpr": ".net", "kicadxml": ".xml", "cadstar": ".frp", "orcadpcb2": ".net",
                   "spice": ".cir", "spicemodel": ".cir", "pads": ".asc", "allegro": ".txt"}


def _netlist_refs(fmt: str, text: str) -> list[str]:
    if fmt == "kicadsexpr":
        return re.findall(r'\(comp \(ref "([^"]+)"\)', text) or re.findall(r'\(ref "([^"]+)"\)', text)
    if fmt == "kicadxml":
        return [c.get("ref") for c in ET.fromstring(text).iter("comp")]
    if fmt == "cadstar":
        return re.findall(r"^\.ADD_COM\s+(\S+)", text, re.M)
    if fmt == "orcadpcb2":
        return re.findall(r"^ \( \S+ \S+\s+(\S+)", text, re.M)
    if fmt in ("spice", "spicemodel"):
        return [ln.split()[0] for ln in text.splitlines()
                if ln.strip() and not ln.lstrip().startswith((".", "*", "+"))]
    if fmt == "pads":
        part = text.split("*PART*", 1)[-1].split("*NET*", 1)[0]
        return [ln.split()[0] for ln in part.splitlines() if ln.strip()]
    if fmt == "allegro":
        pk = text.split("$PACKAGES", 1)[-1].split("$A_PROPERTIES", 1)[0].split("$NETS", 1)[0]
        refs = []
        for entry in re.split(r"^!", pk, flags=re.M):
            if ";" in entry:
                refs += [r for r in re.split(r"[,\s]+", entry.split(";", 1)[1]) if r]
        return refs
    return []


@mcp.tool()
def export_netlist(schematic_path: str, format: str = "kicadsexpr", output: str | None = None,
                   variant: str | None = None) -> dict:
    """Netlist of the whole schematic project. format: kicadsexpr (KiCad .net), kicadxml, cadstar,
    orcadpcb2, spice, spicemodel (as a .subckt), pads, allegro. Returns the file and the references
    it holds (SPICE leaves out parts excluded from simulation; cadstar/pads leave out one-pin nets)."""
    fmt = _text(format, "format").lower()
    if fmt not in NETLIST_FORMATS:
        raise ValueError(f"format must be one of {list(NETLIST_FORMATS)}")
    root = _root(schematic_path)
    out = _out(root, output, "netlist", f"{root.stem}-{fmt}{NETLIST_FORMATS[fmt]}")
    t0 = time.time()
    msg = cli("sch", "export", "netlist", f"--format={fmt}", *_variant(variant), "-o", str(out), str(root))
    _expect_file(out, t0, msg)
    refs = _netlist_refs(fmt, out.read_text(encoding="utf-8", errors="replace"))
    return {"format": fmt, "file": str(out), "refs": sorted(set(refs))}


# ----------------------------------------------------------------------------- BOM
def _expand_refs(cell: str, ref_delim: str, range_delim: str) -> list[str]:
    out = []
    parts = cell.split(ref_delim) if ref_delim else [cell]
    for part in (p.strip() for p in parts):
        if not part:
            continue
        m = re.fullmatch(rf"([A-Za-z#_]+)(\d+){re.escape(range_delim)}([A-Za-z#_]+)?(\d+)", part) if range_delim else None
        if m:
            out += [f"{m.group(1)}{i}" for i in range(int(m.group(2)), int(m.group(4)) + 1)]
        else:
            out.append(part)
    return out


def _csv_records(text: str, quote: str) -> list[str]:
    """The raw records of a kicad-cli CSV, each with its line ending; a line break inside a quoted
    field (keep_line_breaks) stays inside its record."""
    recs, start, inside = [], 0, False
    for i, ch in enumerate(text):
        if quote and ch == quote:
            inside = not inside
        elif ch == "\n" and not inside:
            recs.append(text[start:i + 1])
            start = i + 1
    if text[start:]:  # an unterminated last record: terminate it so reversal cannot glue two
        recs.append(text[start:] + "\n")
    return recs


@mcp.tool()
def export_bom(schematic_path: str, output: str | None = None, format: str = "csv",
               fields: str | None = None, labels: str | None = None, group_by: str | None = None,
               sort_field: str | None = None, sort_asc: bool = True, filter: str | None = None,
               exclude_dnp: bool = False, field_delimiter: str = ",", string_delimiter: str = '"',
               ref_delimiter: str = ",", ref_range_delimiter: str = "-", preset: str | None = None,
               format_preset: str | None = None, keep_tabs: bool = False, keep_line_breaks: bool = False,
               variant: str | None = None) -> dict:
    """Bill of materials for the whole project. format 'csv' (kicad-cli BOM with every option) or
    'xml' (the legacy python-bom XML used by BOM scripts; the csv options do not apply).
    fields: ordered fields, e.g. 'Reference,Value,Footprint,${QUANTITY},${DNP},MPN' (generated:
    QUANTITY, ITEM_NUMBER, DNP, EXCLUDE_FROM_BOM, EXCLUDE_FROM_BOARD, EXCLUDE_FROM_SIM);
    labels: column headers for them; group_by: 'Value,Footprint' ('' = one row per part);
    sort_field / sort_asc; filter; exclude_dnp; field/string/ref/ref_range delimiters ('' for no
    ranges); preset / format_preset: named presets stored in the schematic; keep_tabs/line_breaks.
    Returns the file, the rows (csv) and every reference in it."""
    fm = _text(format, "format").lower()
    if fm not in ("csv", "xml"):
        raise ValueError("format must be csv or xml")
    root = _root(schematic_path)
    if fm == "xml":
        given = [k for k, v in (("fields", fields), ("labels", labels), ("group_by", group_by),
                                ("sort_field", sort_field), ("filter", filter), ("preset", preset),
                                ("format_preset", format_preset), ("variant", variant)) if v is not None]
        if given:
            raise ValueError(f"{given} apply to format='csv' only")
        out = _out(root, output, "bom", f"{root.stem}-bom.xml")
        t0 = time.time()
        msg = cli("sch", "export", "python-bom", "-o", str(out), str(root))
        _expect_file(out, t0, msg)
        refs = [c.get("ref") for c in ET.parse(out).getroot().iter("comp")]
        return {"format": "xml", "file": str(out), "refs": sorted(set(refs))}
    args = []
    for name, v, flag in (("fields", fields, "--fields"), ("labels", labels, "--labels"),
                          ("group_by", group_by, "--group-by"), ("sort_field", sort_field, "--sort-field"),
                          ("filter", filter, "--filter"), ("preset", preset, "--preset"),
                          ("format_preset", format_preset, "--format-preset")):
        if v is not None:
            args.append(f"{flag}={_text(v, name, allow_empty=name in ('group_by', 'filter'))}")
    if fields is not None and labels is None:
        labs = [re.sub(r"^\$\{(.*)\}$", r"\1", x.strip()) for x in fields.split(",")]
        if labs and labs[0] == "Reference":
            labs[0] = "Refs"
        args.append("--labels=" + ",".join(labs))
    delims = {"field_delimiter": (field_delimiter, ",", False), "string_delimiter": (string_delimiter, '"', True),
              "ref_delimiter": (ref_delimiter, ",", False), "ref_range_delimiter": (ref_range_delimiter, "-", True)}
    for name, (v, default, may_empty) in delims.items():
        _text(v, name, allow_dash=True, allow_empty=may_empty, max_len=4)
        if v == "\t" and name != "field_delimiter":
            raise ValueError(f"{name} cannot be a tab")
        args.append(f"--{name.replace('_', '-')}={v}")
    for name, v, flag in (("sort_asc", sort_asc, None), ("exclude_dnp", exclude_dnp, "--exclude-dnp"),
                          ("keep_tabs", keep_tabs, "--keep-tabs"), ("keep_line_breaks", keep_line_breaks, "--keep-line-breaks")):
        if not isinstance(v, bool):
            raise TypeError(f"{name} must be true/false")
        if flag and v:
            args.append(flag)
    # kicad-cli 10.0 crashes (std::bad_any_cast) for ANY value given to --sort-asc ('false', '0',
    # even 'true'); only its default (ascending) works. So export ascending and reverse the rows.
    args += _variant(variant)
    out = _out(root, output, "bom", f"{root.stem}-bom.csv")
    t0 = time.time()
    msg = cli("sch", "export", "bom", *args, "-o", str(out), str(root))
    _expect_file(out, t0, msg)
    text = out.read_text(encoding="utf-8")
    if not sort_asc:
        recs = _csv_records(text, string_delimiter)
        if len(recs) > 2:
            text = recs[0] + "".join(reversed(recs[1:]))
            out.write_text(text, encoding="utf-8", newline="")
    rows = list(csv.reader(io.StringIO(text), delimiter=field_delimiter,
                           quotechar=string_delimiter or '"', quoting=csv.QUOTE_MINIMAL if string_delimiter else csv.QUOTE_NONE))
    head, body = (rows[0], rows[1:]) if rows else ([], [])
    refs = [r for row in body if row for r in _expand_refs(row[0], ref_delimiter, ref_range_delimiter)]
    return {"format": "csv", "file": str(out), "columns": head, "rows": [dict(zip(head, r)) for r in body],
            "lines": len(body), "refs": sorted(set(refs))}


# ----------------------------------------------------------------------------- libraries
_SYM_SVG = {"theme": ("--theme", "str"), "black_and_white": ("--black-and-white", "flag"),
            "include_hidden_pins": ("--include-hidden-pins", "flag"),
            "include_hidden_fields": ("--include-hidden-fields", "flag")}
_FP_SVG = {"layers": ("--layers", "layers"), "define_vars": ("", "vars"), "theme": ("--theme", "str"),
           "black_and_white": ("--black-and-white", "flag"), **_DNP_FAB}


def _top_symbols(text: str) -> set[str]:
    return set(re.findall(r'^\t\(symbol "([^"]+)"', text, re.M)) or set(re.findall(r'^\s{0,2}\(symbol "([^"]+)"', text, re.M))


@mcp.tool()
def export_library_svg(library_path: str, item: str | None = None, output: str | None = None,
                       options: dict | None = None) -> dict:
    """SVG drawings of library parts. library_path: a symbol library (.kicad_sym), a footprint
    library folder (.pretty) or one footprint file (.kicad_mod). item: one symbol / footprint name
    (default: all). Symbol options: theme, black_and_white, include_hidden_pins, include_hidden_fields
    (multi-unit symbols give one SVG per unit). Footprint options: layers 'F.Cu,F.Silkscreen,...',
    theme, black_and_white, define_vars, sketch_pads_on_fab_layers, hide/sketch/crossout_dnp_on_fab_layers."""
    src = _input(library_path)
    if options is not None and not isinstance(options, dict):
        raise TypeError("options must be a dict")
    if item is not None:
        item = _text(item, "item")
    tmp = None
    try:
        if src.suffix.lower() == ".kicad_sym":
            names = _top_symbols(read_text(src))
            if item is not None and item not in names:
                raise KeyError(f"no symbol {item!r} in {src.name}")
            args = ["sym", "export", "svg", *_build(_SYM_SVG, options, {"src": src})]
            if item:
                args.append(f"--symbol={item}")
            kind = "sym"
        elif src.suffix.lower() in (".pretty", ".kicad_mod"):
            if src.suffix.lower() == ".kicad_mod":
                if item is not None and item != src.stem:
                    raise KeyError(f"{src.name} holds {src.stem!r}, not {item!r}")
                tmp = Path(tempfile.mkdtemp(prefix="fpsvg_")) / "one.pretty"
                tmp.mkdir()
                shutil.copy(src, tmp)
                lib, item = tmp, src.stem
            else:
                if not src.is_dir():
                    raise ValueError(f"{src} is not a footprint library folder")
                lib = src
                if item is not None and not (lib / f"{item}.kicad_mod").exists():
                    raise KeyError(f"no footprint {item!r} in {src.name}")
            ctx = {"src": src, "board": None}   # a footprint can use any layer
            args = ["fp", "export", "svg", *_build(_FP_SVG, options, ctx)]
            if item:
                args.append(f"--footprint={item}")
            kind = "fp"
        else:
            raise ValueError("library_path must be a .kicad_sym, a .pretty folder or a .kicad_mod")
        if output is None and not os.access(src.parent, os.W_OK):  # e.g. KiCad's own libraries
            output = str(Path(tempfile.gettempdir()) / "kicad_mcp_outputs" / f"{kind}_svg" / src.stem)
        out = _out(src, output, f"{kind}_svg", None, protect=[src])
        before = _snapshot(out)
        msg = cli(*args, "-o", str(out) + os.sep, str(lib if kind == "fp" else src), timeout=900)
        files = [f for f in _changed(out, before) if f.endswith(".svg")]
        if not files:
            raise RuntimeError(f"kicad-cli wrote no SVG: {msg}")
        for f in files:
            if not ET.parse(f).getroot().tag.endswith("svg"):
                raise RuntimeError(f"{f} is not an SVG")
        return {"kind": kind, "dir": str(out), "files": files}
    finally:
        if tmp is not None:
            shutil.rmtree(tmp.parent, ignore_errors=True)


# ----------------------------------------------------------------------------- upgrade
def _file_version(p: Path) -> int | None:
    m = re.search(r"\(version\s+(\d+)\)", p.read_text(encoding="utf-8", errors="replace")[:2000])
    return int(m.group(1)) if m else None


def _verify_loads(p: Path, kind: str, expect_fps: int | None) -> None:
    if kind == "pcb":
        b = read_board(str(p))
        if b is None or (expect_fps is not None and len(b.GetFootprints()) != expect_fps):
            raise RuntimeError(f"{p.name} does not load the same after the upgrade")
    elif kind == "sch":
        if not p.read_text(encoding="utf-8")[:200].lstrip().startswith("(kicad_sch"):
            raise RuntimeError(f"{p.name} is not a schematic after the upgrade")
    elif kind == "sym":
        if not p.read_text(encoding="utf-8")[:200].lstrip().startswith("(kicad_symbol_lib"):
            raise RuntimeError(f"{p.name} is not a symbol library after the upgrade")
    else:
        for f in p.glob("*.kicad_mod"):
            if pcbnew.FootprintLoad(str(p), f.stem) is None:
                raise RuntimeError(f"{f.name} does not load after the upgrade")


def _older_schematic(src: Path, target: Path) -> dict:
    """upgrade_files for a schematic that KiCad 6 or 7 wrote. kicad-cli converts one file at a time and loses what the files of a project
    say of each other."""
    was, files = _file_version(src), []
    src = src.resolve()
    sheets = older.whole_project(src)
    if target.resolve() == src:
        for f in sheets:
            check_not_open(f)
        with held_back():
            for f, text in sheets.items():
                write_text(f, text)
                files.append(str(f))
    else:
        write_text(target, sheets[src])
    return {"kind": "sch", "file": str(target), "upgraded": True, "version_before": was, "version_after": _file_version(target),
            "files": files or [str(target)], "backup": str(src.parent / "outputs" / "upgrade_backup" / f"format_{was}") if files else None}


@mcp.tool()
def upgrade_files(path: str, force: bool = False, output: str | None = None, backup: bool = True) -> dict:
    """Upgrade a board (.kicad_pcb), schematic (.kicad_sch), symbol library (.kicad_sym) or footprint
    library (.pretty) to the KiCad 10 file format. Boards and schematics are rewritten in place after
    a backup to <folder>/outputs/upgrade_backup/ (or, with output, a copy is upgraded and the
    original left alone); a schematic from KiCad 6 or 7 with all sheets of its project, since the first sheet of KiCad 6
    holds the references of them all; libraries are written to output when given. force resaves files that are
    already current. Checks the result loads (board: same footprint count) and restores the backup
    if it does not. Returns versions before/after and whether anything changed."""
    src = _input(path)
    if not isinstance(force, bool) or not isinstance(backup, bool):
        raise TypeError("force and backup must be true/false")
    suf = src.suffix.lower()
    kind = {".kicad_pcb": "pcb", ".kicad_sch": "sch", ".kicad_sym": "sym", ".pretty": "fp"}.get(suf)
    if kind is None:
        raise ValueError("path must be a .kicad_pcb, .kicad_sch, .kicad_sym or a .pretty folder")
    if kind == "fp" and not src.is_dir():
        raise ValueError(f"{src} is not a footprint library folder")
    target = src
    if output is not None:
        dst = Path(_text(str(output) if isinstance(output, Path) else output, "output"))
        if not dst.is_absolute():
            dst = src.parent / dst
        if dst.resolve() == src.resolve():
            # output promises "a copy is upgraded and the original left alone": never in place
            raise ValueError("output is the file being upgraded; leave output out to upgrade in place")
        else:
            if dst.exists():
                raise FileExistsError(f"{dst} exists; give a new path")
            if dst.suffix.lower() != suf:
                raise ValueError(f"output must also be a {suf}")
            dst.parent.mkdir(parents=True, exist_ok=True)
        if dst is not None:
            if kind in ("pcb", "sch"):
                shutil.copy2(src, dst)
                target = dst
            else:
                target = dst
    in_place = target == src
    if in_place:
        check_not_open(src)
    if kind == "sch" and older.is_older(src, src.read_text(encoding="utf-8")[:400]):
        return _older_schematic(src, target)
    before_ver = _file_version(src) if kind != "fp" else None
    expect_fps = len(read_board(str(src)).GetFootprints()) if kind == "pcb" else None
    bak = None
    if in_place and backup and kind in ("pcb", "sch", "sym"):
        bdir = src.parent / "outputs" / "upgrade_backup" / time.strftime("%Y%m%d-%H%M%S")
        bdir.mkdir(parents=True, exist_ok=True)
        bak = bdir / src.name
        shutil.copy2(src, bak)
    elif in_place and backup and kind == "fp":
        bak = src.parent / "outputs" / "upgrade_backup" / time.strftime("%Y%m%d-%H%M%S") / src.name
        shutil.copytree(src, bak)
    old_bytes = target.read_bytes() if target.is_file() else None
    old_text = target.read_text(encoding="utf-8") if kind == "sch" else ""
    args = [kind, "upgrade"]
    if force or (not in_place and kind in ("sym", "fp")):
        args.append("--force")
    if kind in ("sym", "fp") and not in_place:
        args += ["-o", str(target)]
        run_on = src
    else:
        run_on = target
    msg = cli(*args, str(run_on), timeout=900)
    try:
        if not target.exists():
            raise RuntimeError(f"kicad-cli did not write {target}: {msg}")
        if old_text and (whole := older.with_aliases(now := target.read_text(encoding="utf-8"), old_text)) != now:
            write_text(target, whole)
        _verify_loads(target, kind, expect_fps)
    except Exception:
        if bak is not None and in_place:
            if kind == "fp":
                shutil.rmtree(src, ignore_errors=True)
                shutil.copytree(bak, src)
            else:
                write_bytes(src, bak.read_bytes())
        raise
    from ..app import forget
    forget()
    changed = (target.read_bytes() != old_bytes) if old_bytes is not None else True
    return {"kind": kind, "file": str(target), "upgraded": changed, "version_before": before_ver,
            "version_after": _file_version(target) if kind != "fp" else None,
            "backup": str(bak) if bak else None, "message": msg}


# ----------------------------------------------------------------------------- jobset
JOB_TYPES = ("pcb_drc", "pcb_export_3d", "pcb_export_drill", "pcb_export_dxf", "pcb_export_gencad",
             "pcb_export_gerbers", "pcb_export_ipc2581", "pcb_export_ipcd356", "pcb_export_odb", "pcb_export_pdf",
             "pcb_export_pos", "pcb_export_ps", "pcb_export_stats", "pcb_export_svg", "pcb_render", "sch_erc",
             "sch_export_bom", "sch_export_netlist", "sch_export_plot_dxf", "sch_export_plot_pdf",
             "sch_export_plot_ps", "sch_export_plot_svg", "special_copyfiles")
_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _check_job(j, i) -> dict:
    if not isinstance(j, dict):
        raise TypeError(f"job {i} must be a dict")
    extra = set(j) - {"type", "settings", "description", "id"}
    if extra:
        raise ValueError(f"job {i}: unknown keys {sorted(extra)}")
    t = j.get("type")
    if t == "special_execute":
        raise ValueError("special_execute jobs (arbitrary commands) are not run by this tool")
    if t not in JOB_TYPES:
        raise ValueError(f"job {i}: type must be one of {list(JOB_TYPES)}, got {t!r}")
    st = j.get("settings", {})
    if not isinstance(st, dict):
        raise TypeError(f"job {i}: settings must be a dict")
    try:
        json.dumps(st, allow_nan=False)
    except (TypeError, ValueError) as e:
        raise ValueError(f"job {i}: settings are not plain JSON: {e}") from None
    desc = j.get("description", t)
    jid = j.get("id") or str(uuid.uuid4())
    _text(desc, "description", allow_dash=True)
    if not re.fullmatch(r"[0-9a-fA-F-]{8,64}", str(jid)):
        raise ValueError(f"job {i}: bad id {jid!r}")
    return {"id": str(jid), "type": t, "description": desc, "settings": st}


@mcp.tool()
def run_jobset(project_path: str, jobs: list[dict] | None = None, jobset_path: str | None = None,
               output_dir: str | None = None, archive: bool = False, stop_on_error: bool = True,
               output_id: str | None = None) -> dict:
    """Run a KiCad jobset: several exports in one kicad-cli call. Either give jobs, a list like
    [{"type": "pcb_export_gerbers"}, {"type": "pcb_export_3d", "settings": {"format": "step"}},
    {"type": "sch_export_plot_pdf"}, {"type": "sch_export_bom"}] (settings optional: kicad-cli
    defaults; types: see JOB_TYPES), which is saved as <output_dir>/<project>.kicad_jobset, or an
    existing jobset_path (.kicad_jobset). output_dir (default <project>/outputs/jobset) replaces the
    jobset's own destinations; archive=True zips the results there instead of copying them.
    output_id runs just one destination of an existing jobset. Returns per-job results and files."""
    pro = _input(project_path)
    if pro.suffix.lower() in (".kicad_pcb", ".kicad_sch"):
        pro = pro.with_suffix(".kicad_pro")
        if not pro.exists():
            raise FileNotFoundError(f"No project file {pro}")
    if pro.suffix.lower() != ".kicad_pro":
        raise ValueError("project_path must be a .kicad_pro (or its board/schematic)")
    for name, v in (("archive", archive), ("stop_on_error", stop_on_error)):
        if not isinstance(v, bool):
            raise TypeError(f"{name} must be true/false")
    if (jobs is None) == (jobset_path is None):
        raise ValueError("give either jobs or jobset_path")
    if jobs is not None:
        if not isinstance(jobs, list) or not jobs:
            raise TypeError("jobs must be a non-empty list of dicts")
        js = {"jobs": [_check_job(j, i) for i, j in enumerate(jobs)], "meta": {"version": 1}, "outputs": []}
        given = None
    else:
        given = _input(jobset_path, ".kicad_jobset")
        try:
            js = json.loads(given.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as e:
            raise ValueError(f"{given.name} is not a valid jobset: {e}") from None
        if not isinstance(js, dict) or not isinstance(js.get("jobs"), list) or not js["jobs"]:
            raise ValueError(f"{given.name} has no jobs")
        js["jobs"] = [_check_job(j, i) for i, j in enumerate(js["jobs"])]
        if not isinstance(js.get("outputs", []), list):
            raise ValueError(f"{given.name}: outputs must be a list")
    if output_dir is not None or jobs is not None or not js.get("outputs"):
        out = _out(pro, output_dir, "jobset", None)
        oid = str(uuid.uuid4())
        if archive:
            dest = {"id": oid, "type": "archive", "description": "archive", "only": [],
                    "settings": {"output_path": str(out / f"{pro.stem}-jobset.zip"), "format": "zip"}}
        else:
            dest = {"id": oid, "type": "folder", "description": "folder", "only": [],
                    "settings": {"output_path": str(out)}}
        js["outputs"] = [dest]
        run_file = out / (f"{pro.stem}.kicad_jobset" if given is None else f"{given.stem}-run.kicad_jobset")
        if given is not None and run_file.resolve() == given:
            raise ValueError("output_dir would overwrite the jobset")
        run_file.write_text(json.dumps(js, indent=2), encoding="utf-8")
        dirs = [out]
    else:
        run_file = given
        out = None
        dirs = []
        for o in js["outputs"]:
            op = Path(str(o.get("settings", {}).get("output_path", "")))
            op = op if op.is_absolute() else pro.parent / op
            dirs.append(op.parent if o.get("type") == "archive" else op)
    if output_id is not None:
        _text(output_id, "output_id")
        if output_id not in {o.get("id") for o in js["outputs"]}:
            raise KeyError(f"no output {output_id!r} in the jobset")
    before = {d: _snapshot(d) for d in dirs}
    args = ["jobset", "run", "-f", str(run_file)]
    if stop_on_error:
        args.append("--stop-on-error")
    if output_id:
        args.append(f"--output={output_id}")
    r = run_cli(*args, str(pro), timeout=1800)
    log = _ANSI.sub("", (r.stdout or "") + (r.stderr or ""))
    results = []
    for m in re.finditer(r"Running job (\d+): (.*?)\n(.*?)(Job successful|Job failed)", log, re.S):
        results.append({"job": int(m.group(1)), "description": m.group(2).strip(),
                        "ok": m.group(4) == "Job successful",
                        "error": None if m.group(4) == "Job successful" else m.group(3).strip()})
    m = re.search(r"(\d+) jobs? succeeded, (\d+) jobs? failed", log)
    ok_n, bad_n = (int(m.group(1)), int(m.group(2))) if m else (0, len(js["jobs"]))
    files = sorted({f for d in dirs for f in _changed(d, before[d]) if not f.endswith(".kicad_jobset")})
    if not m and r.returncode == 0:
        raise RuntimeError(f"kicad-cli ran no jobs: {log}")
    res = {"ok": r.returncode == 0 and bad_n == 0, "succeeded": ok_n, "failed": bad_n, "jobs": results,
           "files": files, "jobset": str(run_file), "returncode": r.returncode}
    if archive and out is not None:
        res["archive"] = str(out / f"{pro.stem}-jobset.zip")
    if not res["ok"]:
        res["log"] = log
    return res


# ----------------------------------------------------------------------------- render, version
_TRIPLE = re.compile(r"-?\d+(\.\d+)?,-?\d+(\.\d+)?,-?\d+(\.\d+)?")


@mcp.tool()
def render_3d(board_path: str, output: str | None = None, side: str = "top", width: int = 1600, height: int = 900,
              quality: str = "basic", background: str = "default", preset: str | None = None,
              use_board_stackup_colors: bool = False, floor: bool = False, perspective: bool = False,
              zoom: float = 1.0, pan: str | None = None, pivot: str | None = None, rotate: str | None = None,
              light_top: str | None = None, light_bottom: str | None = None, light_side: str | None = None,
              light_camera: str | None = None, light_side_elevation: float | None = None,
              variant: str | None = None, define_vars: dict | None = None, show: bool = False):
    """Raytraced 3D picture of the board to PNG or JPEG (by the output's extension) with every
    kicad-cli render option: side top|bottom|left|right|front|back, quality basic|high|user|job_settings,
    background default|transparent|opaque, preset (appearance preset name, e.g. follow_pcb_editor),
    use_board_stackup_colors, floor (shadows), perspective, zoom, pan 'x,y,z', pivot 'x,y,z' (cm),
    rotate 'x,y,z' degrees ('-45,0,45' = isometric), light_top/bottom/side/camera 'r,g,b' or one
    value 0..1, light_side_elevation 0..90. show=True also returns the picture itself so you can look
    at it (PNG output only); otherwise only {file, width, height}, plus missing_3d_models / no_3d_model
    (footprints drawn as bare pads) and a warning when there are any."""
    src = _input(board_path, ".kicad_pcb")
    sd = _text(side, "side").lower()
    if sd not in ("top", "bottom", "left", "right", "front", "back"):
        raise ValueError("side must be top, bottom, left, right, front or back")
    q = _text(quality, "quality").lower()
    if q not in ("basic", "high", "user", "job_settings"):
        raise ValueError("quality must be basic, high, user or job_settings")
    bg = _text(background, "background").lower()
    if bg not in ("default", "transparent", "opaque"):
        raise ValueError("background must be default, transparent or opaque")
    want = (int(_num(width, "width", 16, 8192, True)), int(_num(height, "height", 16, 8192, True)))
    args = ["pcb", "render", f"--side={sd}", f"--quality={q}", f"--zoom={_num(zoom, 'zoom', 0.01, 100)}"]
    if bg != "default":
        args.append(f"--background={bg}")
    if preset is not None:
        args.append(f"--preset={_text(preset, 'preset')}")
    for name, v, flag in (("use_board_stackup_colors", use_board_stackup_colors, "--use-board-stackup-colors"),
                          ("floor", floor, "--floor"), ("perspective", perspective, "--perspective")):
        if not isinstance(v, bool):
            raise TypeError(f"{name} must be true/false")
        if v:
            args.append(flag)
    for name, v in (("pan", pan), ("pivot", pivot), ("rotate", rotate)):
        if v is not None:
            s = _text(v, name, allow_dash=True).replace(" ", "")
            if not _TRIPLE.fullmatch(s):
                raise ValueError(f"{name} must be 'x,y,z'")
            args += [f"--{name}", s]  # '--rotate=-45,...' makes kicad-cli print its usage
    for name, v in (("light_top", light_top), ("light_bottom", light_bottom), ("light_side", light_side),
                    ("light_camera", light_camera)):
        if v is not None:
            s = _text(str(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else v, name).replace(" ", "")
            vals = s.split(",")
            if len(vals) not in (1, 3) or not all(re.fullmatch(r"\d+(\.\d+)?", x) and float(x) <= 1 for x in vals):
                raise ValueError(f"{name} must be 'r,g,b' or one value, each 0..1")
            args.append(f"--{name.replace('_', '-')}={s}")
    if light_side_elevation is not None:
        args.append(f"--light-side-elevation={_num(light_side_elevation, 'light_side_elevation', 0, 90, True)}")
    args += _variant(variant)
    if define_vars is not None:
        args += _vars(define_vars)
    out = _out(src, output, "render", f"{src.stem}-{sd}.png")
    if out.suffix.lower() not in (".png", ".jpg", ".jpeg"):
        raise ValueError("output must end in .png, .jpg or .jpeg")
    if not isinstance(show, bool):
        raise TypeError("show must be true/false")
    if show and out.suffix.lower() != ".png":
        raise ValueError("show=True needs a .png output")
    w, h = _render_exact(args, src, out, want)
    res = {"file": str(out), "width": w, "height": h, **_bare_footprints(src)}
    from ..pcb.pcb_models_stackup import check_3d_models
    bare = check_3d_models(str(src))["missing"]
    if bare:  # drawn as bare pads: named, so a missing model library isn't taken for a bad board
        res["parts_without_3d_model"] = bare
    if show:
        from mcp.server.fastmcp import Image
        return [Image(path=str(out)), res]
    return res


def _bare_footprints(src: Path) -> dict:
    """The footprints a 3D picture shows without a body: a model whose file doesn't resolve on this
    machine (as list_3d_models resolves it), or no model at all (a bare hole, all pads NPTH, needs none)."""
    from ..pcb.pcb_models_stackup import list_3d_models
    missing, none = [], []
    holes = None
    for f in list_3d_models(str(src)):
        if not f["models"]:
            if holes is None:
                holes = {fp.GetReference() for fp in load(str(src)).GetFootprints()
                         if fp.Pads() and all(p.GetAttribute() == pcbnew.PAD_ATTRIB_NPTH for p in fp.Pads())}
            if f["ref"] not in holes:
                none.append(f["ref"])
        missing += [{"ref": f["ref"], "path": m["path"], "resolved": m["resolved"]}
                    for m in f["models"] if m["show"] and not m["exists"]]
    if not missing and not none:
        return {}
    return {"missing_3d_models": missing, "no_3d_model": none,
            "warning": f"{len({m['ref'] for m in missing}) + len(none)} footprint(s) render as bare pads: "
                       "their 3D model file is missing here or they have none (set.3d_model assigns one)"}


_RENDER_PAD = 64     # kicad-cli 10 on Windows returns up to 32 px less than -w/-h asked for
_RENDER_MIN = 128    # and crashes (bad_alloc, 16x16) or hangs (33x17) on tiny windows


def _render_exact(args: list[str], src: Path, out: Path, want: tuple[int, int]) -> tuple[int, int]:
    """Run `kicad-cli pcb render` so the picture is exactly want = (width, height).

    kicad-cli sizes its offscreen *window* to -w/-h, so the picture comes back smaller by the
    window frame and its tile rounding (160x120 gives 144x88, 500x500 gives 480x480), and tiny sizes
    crash or hang. So render with a margin, at least _RENDER_MIN, grow until the picture covers
    want, and crop its centre to want (scale is kept; nothing is stretched)."""
    from PIL import Image
    req = [max(want[0] + _RENDER_PAD, _RENDER_MIN), max(want[1] + _RENDER_PAD, _RENDER_MIN)]
    tmp = Path(tempfile.mkdtemp(prefix="kicad_render_"))
    try:
        raw = tmp / f"raw{out.suffix.lower()}"
        for _ in range(4):
            t0 = time.time()
            msg = cli(*args, "-w", str(req[0]), "-h", str(req[1]), "-o", str(raw), str(src), timeout=900)
            _expect_file(raw, t0, msg)
            head = raw.read_bytes()[:8]
            if head != b"\x89PNG\r\n\x1a\n" and head[:3] != b"\xff\xd8\xff":
                raise RuntimeError(f"kicad-cli wrote {out.name} that is not a PNG or JPEG")
            with Image.open(raw) as im:
                got = im.size
            if got[0] >= want[0] and got[1] >= want[1]:
                break
            req = [r + max(0, n - g) + 16 for r, n, g in zip(req, want, got)]
            if max(req) > 8192 + 4 * _RENDER_PAD:
                break
        if got[0] < want[0] or got[1] < want[1]:
            raise RuntimeError(f"kicad-cli rendered {got[0]}x{got[1]}, smaller than the {want[0]}x{want[1]} asked for")
        with Image.open(raw) as im:
            left, top = (got[0] - want[0]) // 2, (got[1] - want[1]) // 2
            pic = im.crop((left, top, left + want[0], top + want[1]))
            if out.suffix.lower() == ".png":
                pic.save(out, "PNG")
            else:
                pic.convert("RGB").save(out, "JPEG", quality=95)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return want


@mcp.tool()
def kicad_version(format: str = "plain") -> dict:
    """The KiCad version kicad-cli reports. format: plain, commit or about (full build info)."""
    f = _text(format, "format").lower()
    if f not in ("plain", "commit", "about"):
        raise ValueError("format must be plain, commit or about")
    text = cli("version", f"--format={f}")
    m = re.search(r"\d+\.\d+(\.\d+)?", cli("version", "--format=plain"))
    return {"version": m.group(0) if m else text.strip(), "text": text}
