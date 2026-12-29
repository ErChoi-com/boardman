"""KiCad's Image Converter (bitmap2component): a bitmap becomes filled polygons in a footprint
(fp_poly on any layer) or a symbol (filled polylines).

Pipeline: threshold to ink/paper (luminance < threshold is ink; pixels with alpha below
ALPHA_CUTOFF are paper; invert swaps) -> exact pixel-edge contours (crack following: every
ink/paper pixel side is an edge, linked into loops; at a diagonal saddle the walk turns toward the
ink, so ink is 4-connected) -> drop loops below min_area_px -> Douglas-Peucker simplification with
a tolerance in pixels (so it scales with the image) -> holes assigned to the smallest outline that
contains them -> each outline and its holes joined into one weakly simple polygon by zero-width
horizontal bridges (keyholes, as KiCad's own SHAPE_POLY_SET::Fracture does), since fp_poly and
symbol polylines have no holes. The image is centred on the origin, width_mm wide, aspect kept.
Footprints are Y down, symbols Y up: the picture is never mirrored.
"""
from __future__ import annotations

import math
import re
import uuid
from pathlib import Path

import numpy as np

from ..kicad import sexpr as S
from ..kicad.files import write_bytes, write_text
from ..app import mcp

DEFAULT_THRESHOLD = 128        # 0..255 luminance: darker than this is ink
ALPHA_CUTOFF = 128             # pixels less opaque than this are paper
DEFAULT_SIMPLIFY_PX = 0.5      # Douglas-Peucker tolerance, pixels (half a pixel removes the staircase)
DEFAULT_MIN_AREA_PX = 4        # loops (islands or holes) smaller than this many pixels are dropped
MIN_WIDTH_MM = 0.01
MAX_WIDTH_MM = 1000.0
MAX_IMAGE_PX = 4096 * 4096     # refuse bigger bitmaps (tracing time grows with the pixel count)
MAX_NAME_LEN = 200
COORD_DECIMALS = 4             # mm, written to the file
SYMBOL_FIELD_SIZE_MM = 1.27
FP_FIELD_SIZE_MM = 1.0
FP_FIELD_THICK_MM = 0.15
_BAD_NAME = re.compile(r'["\\/:\x00-\x1f\x7f]')


# ----------------------------------------------------------------------------- input checks
def _width(v) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise TypeError(f"width_mm must be a number, got {type(v).__name__}")
    v = float(v)
    if not math.isfinite(v) or not MIN_WIDTH_MM <= v <= MAX_WIDTH_MM:
        raise ValueError(f"width_mm must be {MIN_WIDTH_MM:g}..{MAX_WIDTH_MM:g}, got {v!r}")
    return v


def _name(v) -> str:
    if not isinstance(v, str):
        raise TypeError("name must be a string")
    if not v.strip() or v != v.strip() or len(v) > MAX_NAME_LEN or _BAD_NAME.search(v) or v in (".", ".."):
        raise ValueError(f"name {v!r} must be non-empty, without quotes, slashes, colons or control characters")
    return v


def _opts(threshold, simplify_px, min_area_px):
    if isinstance(threshold, bool) or not isinstance(threshold, (int, float)) or not 1 <= threshold <= 255:
        raise ValueError(f"threshold must be 1..255, got {threshold!r}")
    for what, v in (("simplify_px", simplify_px), ("min_area_px", min_area_px)):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0:
            raise ValueError(f"{what} must be a number >= 0, got {v!r}")


def _layer(name: str) -> str:
    import pcbnew
    from ..app import layer_id
    if not isinstance(name, str):
        raise TypeError("layer must be a string")
    return pcbnew.LSET.Name(layer_id(None, name))


# ----------------------------------------------------------------------------- bitmap -> mask
def ink_mask(image_path: str, threshold: float = DEFAULT_THRESHOLD, invert: bool = False) -> np.ndarray:
    """Boolean (rows, cols) array, True for ink."""
    from PIL import Image, UnidentifiedImageError
    if not isinstance(image_path, str):
        raise TypeError("image_path must be a string")
    p = Path(image_path)
    if not p.is_file():
        raise FileNotFoundError(f"no image at {image_path}")
    try:
        with Image.open(p) as im:
            if im.width * im.height > MAX_IMAGE_PX:
                raise ValueError(f"image is {im.width}x{im.height}; at most {MAX_IMAGE_PX} pixels")
            im.load()
            has_alpha = im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info
            rgba = im.convert("RGBA") if has_alpha else None
            lum = np.asarray((rgba.convert("RGB") if has_alpha else im.convert("RGB")).convert("L"))
    except (UnidentifiedImageError, OSError) as e:
        raise ValueError(f"not a readable image: {image_path} ({e})") from e
    ink = lum < threshold
    if rgba is not None:
        ink &= np.asarray(rgba)[:, :, 3] >= ALPHA_CUTOFF
    return ~ink if invert else ink


# ----------------------------------------------------------------------------- tracing
def trace(mask: np.ndarray) -> list[list[tuple[int, int]]]:
    """Closed loops on the pixel-corner grid (x right, y down), collinear points removed. Outlines
    have positive shoelace area, holes negative; ink is on the right of each edge."""
    h, w = mask.shape
    m = np.pad(mask.astype(bool), 1)
    ink = m[1:-1, 1:-1]
    W1 = w + 1
    starts, ends = [], []
    for nb, (sx, sy, ex, ey) in (
            (m[:-2, 1:-1], (0, 0, 1, 0)),   # paper above: top side, left -> right
            (m[1:-1, 2:], (1, 0, 1, 1)),    # paper right: right side, down
            (m[2:, 1:-1], (1, 1, 0, 1)),    # paper below: bottom side, right -> left
            (m[1:-1, :-2], (0, 1, 0, 0))):  # paper left: left side, up
        r, c = np.nonzero(ink & ~nb)
        starts.append((r + sy) * W1 + c + sx)
        ends.append((r + ey) * W1 + c + ex)
    if not starts or sum(len(s) for s in starts) == 0:
        return []
    st = np.concatenate(starts).tolist()
    en = np.concatenate(ends).tolist()
    out_edges: dict[int, list[int]] = {}
    for i, s in enumerate(st):
        out_edges.setdefault(s, []).append(i)
    used = [False] * len(st)
    loops = []
    for i0 in range(len(st)):
        if used[i0]:
            continue
        loop = []
        i = i0
        while not used[i]:
            used[i] = True
            loop.append(st[i])
            v = en[i]
            cand = [j for j in out_edges[v] if not used[j]]
            if not cand:
                break
            if len(cand) > 1:  # saddle: turn right (toward the ink)
                dx, dy = v % W1 - st[i] % W1, v // W1 - st[i] // W1
                rx, ry = -dy, dx
                cand = [j for j in cand if (en[j] % W1 - v % W1, en[j] // W1 - v // W1) == (rx, ry)] or cand
            i = cand[0]
        pts = [(p % W1, p // W1) for p in loop]
        loops.append(_drop_collinear(pts))
    return [lp for lp in loops if len(lp) >= 3]


def _drop_collinear(pts):
    n = len(pts)
    out = []
    for k in range(n):
        a, b, c = pts[k - 1], pts[k], pts[(k + 1) % n]
        if (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0]) != 0:
            out.append(b)
    return out


def area(loop) -> float:
    """Signed shoelace area."""
    return sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(loop, loop[1:] + loop[:1])) / 2


def _perimeter(loop) -> float:
    return sum(math.dist(a, b) for a, b in zip(loop, loop[1:] + loop[:1]))


def _dp(pts, tol):
    """Douglas-Peucker on an open polyline, keeping both ends."""
    keep = [False] * len(pts)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        i, j = stack.pop()
        (ax, ay), (bx, by) = pts[i], pts[j]
        L = math.hypot(bx - ax, by - ay)
        best, bk = -1.0, -1
        for k in range(i + 1, j):
            px, py = pts[k]
            d = abs((bx - ax) * (ay - py) - (ax - px) * (by - ay)) / L if L else math.hypot(px - ax, py - ay)
            if d > best:
                best, bk = d, k
        if bk >= 0 and best > tol:
            keep[bk] = True
            stack += [(i, bk), (bk, j)]
    return [p for p, k in zip(pts, keep) if k]


def simplify(loop, tol: float):
    """Douglas-Peucker on a closed loop (split at its first point and the point farthest from it);
    a loop that would collapse below a triangle, or flip orientation, is kept as it was."""
    if tol <= 0 or len(loop) <= 4:
        return list(loop)
    x0, y0 = loop[0]
    far = max(range(len(loop)), key=lambda k: (loop[k][0] - x0) ** 2 + (loop[k][1] - y0) ** 2)
    a = _dp(loop[: far + 1], tol)
    b = _dp(loop[far:] + [loop[0]], tol)
    out = a[:-1] + b[:-1]
    if len(out) < 3 or area(out) * area(loop) <= 0:
        return list(loop)
    return out


def _inside(loop, x, y) -> bool:
    c = False
    for (x0, y0), (x1, y1) in zip(loop, loop[1:] + loop[:1]):
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
            c = not c
    return c


def _hole_point(hole):
    """Centre of a paper pixel just inside the hole (left of its first edge; edges are axis aligned)."""
    (ax, ay), (bx, by) = hole[0], hole[1]
    L = math.hypot(bx - ax, by - ay)
    dx, dy = (bx - ax) / L, (by - ay) / L
    return ax + 0.5 * dx + 0.5 * dy, ay + 0.5 * dy - 0.5 * dx


def group(loops):
    """[(outline, [holes])] with each hole given to the smallest outline around it."""
    outers = [lp for lp in loops if area(lp) > 0]
    holes = [lp for lp in loops if area(lp) < 0]
    boxes = [(min(x for x, _ in o), min(y for _, y in o), max(x for x, _ in o), max(y for _, y in o)) for o in outers]
    kids: list[list] = [[] for _ in outers]
    for hl in holes:
        x, y = _hole_point(hl)
        best, ba = None, math.inf
        for k, (o, bb) in enumerate(zip(outers, boxes)):
            if bb[0] < x < bb[2] and bb[1] < y < bb[3] and area(o) < ba and _inside(o, x, y):
                best, ba = k, area(o)
        if best is not None:
            kids[best].append(hl)
    return list(zip(outers, kids))


# ----------------------------------------------------------------------------- keyholes
def _crossings(loop, y0):
    """(x, edge index) where the horizontal line y0 crosses loop (y0 is never a vertex y)."""
    out = []
    n = len(loop)
    for i in range(n):
        (xa, ya), (xb, yb) = loop[i], loop[(i + 1) % n]
        if (ya < y0) != (yb < y0):
            out.append((xa + (y0 - ya) * (xb - xa) / (yb - ya), i))
    return out


def _splice(a, i, pa, b, j, pb):
    """Loop a with loop b inserted through a zero-width bridge pa (on a's edge i) - pb (on b's edge j)."""
    return a[: i + 1] + [pa, pb] + b[j + 1:] + b[: j + 1] + [pb, pa] + a[i + 1:]


def fracture(outer, holes):
    """One weakly simple loop: outer with every hole bridged in by a horizontal cut to the left."""
    poly = list(outer)
    pending = [list(h) for h in holes]
    while pending:
        hole = pending.pop(0)
        ys = sorted({y for lp in [poly, hole, *pending] for _, y in lp})
        lx, ly = min(hole, key=lambda p: (p[0], p[1]))
        hy0, hy1 = min(y for _, y in hole), max(y for _, y in hole)
        k = ys.index(ly)
        nb = ys[k + 1] if k + 1 < len(ys) and ys[k + 1] <= hy1 else ys[k - 1]
        if not hy0 <= nb <= hy1:
            raise ValueError("degenerate hole")
        y0 = (ly + nb) / 2
        hx, hi = min(_crossings(hole, y0))
        best = None  # (x, which, edge)
        for which, lp in enumerate([poly, *pending]):
            for x, e in _crossings(lp, y0):
                if x < hx and (best is None or x > best[0]):
                    best = (x, which, e)
        if best is None:  # not inside anything: cannot happen for a hole of this outline
            raise ValueError("hole outside its outline")
        x, which, e = best
        pa, pb = (x, y0), (hx, y0)
        if which == 0:
            poly = _splice(poly, e, pa, hole, hi, pb)
        else:
            tgt = pending.pop(which - 1)
            pending.append(_splice(tgt, e, pa, hole, hi, pb))
    return poly


# ----------------------------------------------------------------------------- the conversion
def convert(image_path, width_mm, threshold=DEFAULT_THRESHOLD, invert=False, simplify_px=DEFAULT_SIMPLIFY_PX,
            min_area_px=DEFAULT_MIN_AREA_PX, y_up=False) -> dict:
    """Polygons in mm, centred on the origin, plus counts."""
    w_mm = _width(width_mm)
    _opts(threshold, simplify_px, min_area_px)
    mask = ink_mask(image_path, threshold, bool(invert))
    h, w = mask.shape
    loops = [lp for lp in trace(mask) if abs(area(lp)) >= min_area_px]
    groups = group(loops)
    s = w_mm / w
    polys, n_holes, perim, total = [], 0, 0.0, 0.0
    for outer, holes in groups:
        o = simplify(outer, simplify_px)
        hs = [simplify(hl, simplify_px) for hl in holes]
        n_holes += len(hs)
        perim += (_perimeter(o) + sum(_perimeter(hl) for hl in hs)) * s
        loop = fracture(o, hs)
        sgn = -1 if y_up else 1
        mm_loop = [(round((x - w / 2) * s, COORD_DECIMALS), round(sgn * (y - h / 2) * s, COORD_DECIMALS))
                   for x, y in loop]
        total += abs(area(mm_loop))
        polys.append(mm_loop)
    if not polys:
        raise ValueError("the image has no ink at this threshold (all paper); try invert or another threshold")
    return {"polys": polys, "holes": n_holes, "pts": sum(len(p) for p in polys), "size_mm": [w_mm, round(h * s, 6)],
            "area_mm2": round(total, 6), "perimeter_mm": round(perim, 6), "px": [w, h]}


def _f(v: float) -> str:
    t = f"{v:.{COORD_DECIMALS}f}".rstrip("0").rstrip(".")
    return "0" if t in ("", "-0") else t


def _pts(poly, indent: str) -> str:
    rows, row = [], []
    for x, y in poly:
        row.append(f"(xy {_f(x)} {_f(y)})")
        if len(row) == 6:
            rows.append(" ".join(row))
            row = []
    if row:
        rows.append(" ".join(row))
    return f"{indent}(pts\n" + "".join(f"{indent}\t{r}\n" for r in rows) + f"{indent})\n"


def _summary(r: dict, file: Path) -> dict:
    return {"file": str(file), "polys": len(r["polys"]), "holes": r["holes"], "pts": r["pts"],
            "size_mm": r["size_mm"], "area_mm2": r["area_mm2"], "perimeter_mm": r["perimeter_mm"]}


@mcp.tool()
def image_to_footprint(image_path: str, out_mod_or_lib: str, name: str, width_mm: float, layer: str = "F.SilkS",
                       threshold: int = DEFAULT_THRESHOLD, invert: bool = False,
                       simplify_px: float = DEFAULT_SIMPLIFY_PX, min_area_px: float = DEFAULT_MIN_AREA_PX,
                       overwrite: bool = False) -> dict:
    """Image Converter: a bitmap (PNG/JPG/BMP...) -> footprint of filled polygons (logo, artwork).
    out_mod_or_lib: a .pretty folder (writes <name>.kicad_mod in it) or a .kicad_mod file.
    width_mm: final width (aspect kept, centred on 0,0). layer: F.SilkS, B.SilkS, F.Cu, F.Mask...
    threshold (1..255): luminance below it is ink; transparent pixels are paper; invert swaps.
    simplify_px: outline tolerance in pixels (0 = exact pixel edges). min_area_px: drop specks and
    pinholes smaller than this. Holes are kept (keyhole bridges). The footprint is board-only
    (no BOM, no position file). Returns file, polygon/hole/point counts, size and ink area."""
    nm = _name(name)
    lay = _layer(layer)
    if not isinstance(out_mod_or_lib, str) or not out_mod_or_lib:
        raise TypeError("out_mod_or_lib must be a path string")
    out = Path(out_mod_or_lib)
    if out.suffix == ".kicad_mod":
        file = out
    elif out.suffix == ".pretty" or out.is_dir():
        file = out / f"{nm}.kicad_mod"
    else:
        raise ValueError("out_mod_or_lib must be a .pretty folder or a .kicad_mod file")
    if file.exists() and not overwrite:
        raise FileExistsError(f"{file} exists; pass overwrite=True to replace it")
    r = convert(image_path, width_mm, threshold, invert, simplify_px, min_area_px, y_up=False)
    q = S.q
    half_h = r["size_mm"][1] / 2
    eff = f"(effects (font (size {_f(FP_FIELD_SIZE_MM)} {_f(FP_FIELD_SIZE_MM)}) (thickness {_f(FP_FIELD_THICK_MM)})))"
    body = "".join(f"\t(fp_poly\n{_pts(p, chr(9) * 2)}\t\t(stroke (width 0) (type solid))\n\t\t(fill yes)\n"
                   f"\t\t(layer {q(lay)})\n\t\t(uuid \"{uuid.uuid4()}\")\n\t)\n" for p in r["polys"])
    fld = "F.SilkS" if lay.startswith("F.") or not lay.startswith("B.") else "B.SilkS"
    txt = (f"(footprint {q(nm)}\n\t(version 20241229)\n\t(generator \"kicad_mcp\")\n\t(generator_version \"10.0\")\n"
           f"\t(layer \"F.Cu\")\n\t(descr {q('Converted from ' + Path(image_path).name)})\n"
           f"\t(property \"Reference\" \"G***\" (at 0 {_f(-half_h - FP_FIELD_SIZE_MM)} 0) (layer {q(fld)}) (hide yes)"
           f" (uuid \"{uuid.uuid4()}\") {eff})\n"
           f"\t(property \"Value\" {q(nm)} (at 0 {_f(half_h + FP_FIELD_SIZE_MM)} 0) (layer {q(fld)}) (hide yes)"
           f" (uuid \"{uuid.uuid4()}\") {eff})\n"
           f"\t(attr board_only exclude_from_pos_files exclude_from_bom)\n" + body + "\t(embedded_fonts no)\n)\n")
    S.parse(txt)
    file.parent.mkdir(parents=True, exist_ok=True)
    old = file.read_bytes() if file.exists() else None
    write_text(file, txt)
    import pcbnew
    try:
        fp = pcbnew.FootprintLoad(str(file.parent), file.stem)
        if fp is None:
            raise RuntimeError("FootprintLoad returned None")
    except Exception as e:
        if old is None:
            file.unlink(missing_ok=True)
        else:
            write_bytes(file, old)   # overwrite=True: the footprint that was there comes back
        raise RuntimeError(f"KiCad could not read the generated footprint: {e}") from e
    return _summary(r, file)


@mcp.tool()
def image_to_symbol(image_path: str, lib_path: str, name: str, width_mm: float,
                    threshold: int = DEFAULT_THRESHOLD, invert: bool = False,
                    simplify_px: float = DEFAULT_SIMPLIFY_PX, min_area_px: float = DEFAULT_MIN_AREA_PX,
                    overwrite: bool = False) -> dict:
    """Image Converter: a bitmap -> schematic symbol of filled polylines (logo, artwork), added to
    lib_path (.kicad_sym, created if missing; an existing symbol of that name needs overwrite=True).
    Same options as image_to_footprint. The symbol has hidden fields, no pins, and is excluded
    from BOM, board and simulation."""
    nm = _name(name)
    if not isinstance(lib_path, str) or not lib_path:
        raise TypeError("lib_path must be a path string")
    lib = Path(lib_path)
    if lib.suffix != ".kicad_sym":
        raise ValueError("lib_path must be a .kicad_sym file")
    q = S.q
    text = lib.read_text(encoding="utf-8") if lib.exists() else \
        '(kicad_symbol_lib\n\t(version 20241209)\n\t(generator "kicad_mcp")\n\t(generator_version "10.0")\n)\n'
    if not text.lstrip().startswith("(kicad_symbol_lib"):
        raise ValueError(f"{lib} is not a KiCad symbol library")
    start = text.index("(kicad_symbol_lib")
    for s, e in S.top_level_blocks(text, "symbol", start):
        if text.startswith(f"(symbol {q(nm)}", s):
            if not overwrite:
                raise FileExistsError(f"symbol {nm} exists in {lib}; pass overwrite=True to replace it")
            text = text[:s].rstrip("\t") + text[e:].lstrip("\n")
            break
    r = convert(image_path, width_mm, threshold, invert, simplify_px, min_area_px, y_up=True)
    half_h = r["size_mm"][1] / 2
    fs = _f(SYMBOL_FIELD_SIZE_MM)

    def prop(key, val, y):
        return (f"\t\t(property {q(key)} {q(val)} (at 0 {_f(y)} 0)\n"
                f"\t\t\t(effects (font (size {fs} {fs})) (hide yes))\n\t\t)\n")
    polys = "".join(f"\t\t\t(polyline\n{_pts(p, chr(9) * 4)}\t\t\t\t(stroke (width 0) (type default))\n"
                    f"\t\t\t\t(fill (type outline))\n\t\t\t)\n" for p in r["polys"])
    block = (f"\t(symbol {q(nm)}\n\t\t(exclude_from_sim yes)\n\t\t(in_bom no)\n\t\t(on_board no)\n"
             + prop("Reference", "#G", half_h + SYMBOL_FIELD_SIZE_MM)
             + prop("Value", nm, -half_h - SYMBOL_FIELD_SIZE_MM)
             + prop("Footprint", "", 0) + prop("Datasheet", "", 0)
             + prop("Description", "Converted from " + Path(image_path).name, 0)
             + f"\t\t(symbol {q(nm + '_0_1')}\n" + polys + "\t\t)\n\t\t(embedded_fonts no)\n\t)")
    i = text.rstrip().rfind(")")
    text = text[:i].rstrip("\n") + "\n" + block + "\n" + text[i:]
    S.parse(text)
    lib.parent.mkdir(parents=True, exist_ok=True)
    write_text(lib, text)
    return {**_summary(r, lib), "symbol": nm}
