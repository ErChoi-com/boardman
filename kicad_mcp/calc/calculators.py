"""PCB calculators, as in KiCad's own calculator: IPC-2221 trace width for a current and temperature
rise, trace and via resistance / voltage drop / current capacity, and the characteristic impedance
of microstrip, stripline and their differential pairs, with the inverse (width for a target
impedance) by bisection. Pure functions first (usable without a board), MCP tools at the bottom.
A board's stackup can supply height, dielectric constant and copper thickness for a layer.

Formulas:
- IPC-2221 (fig. 6-4 curve fit): I = k * dT^0.44 * A^0.725, A in mil^2, k = 0.048 outer, 0.024 inner.
- Microstrip, method 'wadell' (default): Hammerstad & Jensen (1980) with Wheeler's strip-thickness
  correction as given in Wadell, "Transmission Line Design Handbook" (1991) sec. 3.5; within about
  1% of the field solution (line_field.py) for a strip no thicker than it is wide, 0.01 < w/h < 100, er to 128.
  Method 'ipc2141': 87/sqrt(er+1.41) ln(5.98h/(0.8w+t)), only meant for 0.1 < w/h < 2.
  What lies outside is computed and said (out_of_range): impedance_outside.
- Stripline, 'wadell': Wheeler's (1978) finite-thickness formula (Wadell sec. 3.6), centred strip
  between planes b apart. 'ipc2141': 60/sqrt(er) ln(4b / (0.67 pi (0.8w + t))), for w < 0.35 (b - t). A strip nearer one plane
  (to_plane_mm): the field solution in line_field.py; no 'ipc2141'.
- Differential (edge coupled), 'wadell': 2 Z0 times the field solution's Zodd / Z0 (line_field.py). 'ipc2141':
  the IPC-2141 coupling factors, Zdiff = 2 Z0 (1 - 0.48 e^(-0.96 s/h)) for microstrip and
  2 Z0 (1 - 0.347 e^(-2.9 s/b)) for stripline. Against a field solution those are up to 15 % off at s/h = 0.5
  and 2 to 3 times too high below 0.1, so a gap under 0.5 h is refused there.
"""
from __future__ import annotations

import math
import re
from pathlib import Path

from . import line_field
from ..app import load, mcp

OZ_MM = 0.0347  # 1 oz/ft^2 copper = 34.7 um (1.37 mil)
RHO_CU = 1.724e-8  # ohm*m, annealed copper at 20 C (IACS)
ALPHA_CU = 0.00393  # 1/K
MIL = 0.0254
C0 = 299.792458  # mm/ns


def _pos(v, what: str, lo: float = 0.0, hi: float = 1e9, inclusive: bool = False) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ValueError(f"{what} must be a number, got {v!r}")
    v = float(v)
    if not inclusive and lo == 0:
        lo = 1e-6  # "positive" means a real size: 1e-300 mm underflows the formulas to 0
        inclusive = True
    if not math.isfinite(v) or not (lo <= v if inclusive else lo < v) or v > hi:
        raise ValueError(f"{what} must be {'>=' if inclusive else '>'} {lo:g} and <= {hi:g}, got {v!r}")
    return v


def _k(layer: str) -> float:
    s = str(layer).lower()
    if s in ("external", "outer", "top", "bottom", "f.cu", "b.cu"):
        return 0.048
    if s in ("internal", "inner") or re.fullmatch(r"in\d+\.cu", s):
        return 0.024
    raise ValueError(f"layer must be 'external' or 'internal', got {layer!r}")


# ============================================================================= IPC-2221 current
IPC2221_MAX_A = {0.048: 35.0, 0.024: 17.5}     # by k: outer, inner
IPC2221_MAX_RISE_C, IPC2221_MAX_WIDTH_MIL = 100.0, 400.0


def ipc2221_outside(current_a: float, temp_rise_c: float, layer: str = "external",
                    width_mm: float | None = None) -> str | None:
    """Why the IPC-2221 formula says nothing about this case, or None: its curves end at 35 A outside, 17.5 A
    inside, 100 C and 400 mil (the limits KiCad's calculator states too)."""
    top = IPC2221_MAX_A[_k(layer)]
    out = [f"{v:.4g} {u} is over its {lim:g} {u}" for v, lim, u in (
        (current_a, top, "A"), (temp_rise_c, IPC2221_MAX_RISE_C, "C rise"),
        ((width_mm or 0) / MIL, IPC2221_MAX_WIDTH_MIL, "mil")) if v > lim * (1 + 1e-9)]
    return ("outside the range of the IPC-2221 curves, so not a safe figure: " + ", ".join(out)) if out else None


def ipc2221_area_mil2(current_a: float, temp_rise_c: float = 10, layer: str = "external") -> float:
    I = _pos(current_a, "current_a", hi=1000)
    dT = _pos(temp_rise_c, "temp_rise_c", hi=200)
    return (I / (_k(layer) * dT ** 0.44)) ** (1 / 0.725)


def ipc2221_current_a(area_mil2: float, temp_rise_c: float = 10, layer: str = "external") -> float:
    A = _pos(area_mil2, "area_mil2", hi=1e9)
    dT = _pos(temp_rise_c, "temp_rise_c", hi=200)
    return _k(layer) * dT ** 0.44 * A ** 0.725


def trace_width_mm(current_a: float, temp_rise_c: float = 10, copper_oz: float = 1.0,
                   layer: str = "external") -> float:
    """Minimum width (mm) to carry current_a with at most temp_rise_c of heating (IPC-2221)."""
    oz = _pos(copper_oz, "copper_oz", hi=20)
    return ipc2221_area_mil2(current_a, temp_rise_c, layer) / (oz * OZ_MM / MIL) * MIL


def trace_current_a(width_mm: float, temp_rise_c: float = 10, copper_oz: float = 1.0,
                    layer: str = "external") -> float:
    """Current (A) a trace of width_mm carries at temp_rise_c (IPC-2221), the inverse of trace_width_mm."""
    w = _pos(width_mm, "width_mm", hi=1000)
    oz = _pos(copper_oz, "copper_oz", hi=20)
    return ipc2221_current_a((w / MIL) * (oz * OZ_MM / MIL), temp_rise_c, layer)


def resistance_ohm(length_mm: float, width_mm: float, thickness_mm: float, temp_c: float = 20) -> float:
    """DC resistance of a rectangular copper conductor, corrected to temp_c."""
    L = _pos(length_mm, "length_mm", lo=0, hi=1e6, inclusive=True)
    w = _pos(width_mm, "width_mm", hi=1000)
    t = _pos(thickness_mm, "thickness_mm", hi=10)
    T = _pos(temp_c, "temp_c", lo=-200, hi=500, inclusive=True)
    return RHO_CU * (1 + ALPHA_CU * (T - 20)) * (L * 1e-3) / (w * 1e-3 * t * 1e-3)


def via_barrel_area_mm2(drill_mm: float, plating_mm: float = 0.025) -> float:
    """Copper cross-section of a via barrel plated plating_mm thick inside a drill_mm hole."""
    d = _pos(drill_mm, "drill_mm", hi=20)
    p = _pos(plating_mm, "plating_mm", hi=d / 2)
    return math.pi / 4 * (d * d - (d - 2 * p) ** 2)


def via_resistance_ohm(drill_mm: float, length_mm: float = 1.6, plating_mm: float = 0.025,
                       temp_c: float = 20) -> float:
    L = _pos(length_mm, "length_mm", hi=100)
    T = _pos(temp_c, "temp_c", lo=-200, hi=500, inclusive=True)
    return RHO_CU * (1 + ALPHA_CU * (T - 20)) * (L * 1e-3) / (via_barrel_area_mm2(drill_mm, plating_mm) * 1e-6)


def via_current_a(drill_mm: float, plating_mm: float = 0.025, temp_rise_c: float = 10) -> float:
    """Current for temp_rise_c in a via barrel, treating its cross-section like an outer trace
    (IPC-2221, the usual calculator convention; KiCad's calculator does the same)."""
    return ipc2221_current_a(via_barrel_area_mm2(drill_mm, plating_mm) / MIL ** 2, temp_rise_c, "external")


# ============================================================================= impedance
def _check_geom(w, h, er, t):
    w = _pos(w, "width_mm", hi=1000)
    h = _pos(h, "height_mm", hi=1000)
    er = _pos(er, "er", lo=1, hi=200, inclusive=True)
    t = _pos(t, "thickness_mm", lo=0, hi=10, inclusive=True)
    return w, h, er, t if t >= 1e-9 else 0.0     # thinner than an atom: flat, and 1e-300 is no number for the formulas


def _hj_z01(u: float) -> float:
    f = 6 + (2 * math.pi - 6) * math.exp(-((30.666 / u) ** 0.7528))
    return 59.9585 * math.log(f / u + math.sqrt(1 + 4 / (u * u)))  # eta0/(2 pi) = 59.9585


def _hj_eeff(u: float, er: float) -> float:
    a = 1 + math.log((u ** 4 + (u / 52) ** 2) / (u ** 4 + 0.432)) / 49 + math.log(1 + (u / 18.1) ** 3) / 18.7
    b = 0.564 * ((er - 0.9) / (er + 3)) ** 0.053
    return (er + 1) / 2 + (er - 1) / 2 * (1 + 10 / u) ** (-a * b)


def microstrip(width_mm: float, height_mm: float, er: float = 4.5, thickness_mm: float = 0.035,
               method: str = "wadell") -> dict:
    """Surface microstrip over a plane height_mm below: Z0 (ohm), effective er, delay (ps/mm)."""
    w, h, er, t = _check_geom(width_mm, height_mm, er, thickness_mm)
    if method == "ipc2141":
        arg = 5.98 * h / (0.8 * w + t)
        if arg <= 1:
            raise ValueError("ipc2141 microstrip needs 0.8w + t < 5.98h (it is only for w/h < 2); use method='wadell'")
        z = 87 / math.sqrt(er + 1.41) * math.log(arg)
        eeff = 0.475 * er + 0.67  # IPC-2141 effective dielectric constant
    elif method == "wadell":
        u = w / h
        if t > 0:
            tt = t / h
            dw1 = tt / math.pi * math.log(4 * math.e / math.sqrt(tt ** 2 + (1 / math.pi / (w / t + 1.1)) ** 2))
            dwr = dw1 * (1 + 1 / math.cosh(math.sqrt(er - 1))) / 2
        else:
            dw1 = dwr = 0.0
        u1, ur = u + dw1, u + dwr
        eeff = _hj_eeff(ur, er) * (_hj_z01(u1) / _hj_z01(ur)) ** 2
        z = _hj_z01(ur) / math.sqrt(_hj_eeff(ur, er))
    else:
        raise ValueError("method must be 'wadell' or 'ipc2141'")
    return {"z0_ohm": z, "er_eff": eeff, "delay_ps_per_mm": math.sqrt(eeff) / C0 * 1e3}


def _beside(b: float, t: float, to_plane_mm: float | None) -> float | None:
    """The distance to the nearer plane when the strip is off centre between planes b apart, else None."""
    if t >= b:
        raise ValueError("thickness_mm must be less than the plane spacing height_mm")
    if to_plane_mm is None:
        return None
    a = _pos(to_plane_mm, "to_plane_mm", hi=1000)
    far = b - t - a
    if far <= 0:
        raise ValueError("to_plane_mm + thickness_mm must be less than the plane spacing height_mm")
    return None if abs(a - far) <= 0.01 * (b - t) else min(a, far)


def stripline(width_mm: float, height_mm: float, er: float = 4.5, thickness_mm: float = 0.035,
              method: str = "wadell", to_plane_mm: float | None = None) -> dict:
    """Strip between two planes height_mm (b) apart: centred, or with its near face to_plane_mm from the nearer
    plane."""
    w, b, er, t = _check_geom(width_mm, height_mm, er, thickness_mm)
    near = _beside(b, t, to_plane_mm)
    if near is not None:
        if method != "wadell":
            raise ValueError("method 'ipc2141' is for a strip centred between its planes; use method='wadell'")
        return {"z0_ohm": line_field.impedance(w, near, er, t, b - t - near), "er_eff": er,
                "delay_ps_per_mm": math.sqrt(er) / C0 * 1e3}
    if method == "ipc2141":
        arg = 4 * b / (0.67 * math.pi * (0.8 * w + t))
        if arg <= 1:
            raise ValueError("ipc2141 stripline needs 0.67 pi (0.8w + t) < 4b; use method='wadell'")
        z = 60 / math.sqrt(er) * math.log(arg)
    elif method == "wadell":
        x = t / (b - t)
        wn = w / (b - t)
        if t > 0:
            m = 6 / (3 + 2 * x)
            dwn = x / math.pi * (1 - 0.5 * math.log((x / (2 + x)) ** 2 + (0.0796 * x / (wn + 1.1 * x)) ** m))
        else:
            dwn = 0.0
        wp = wn + dwn
        q = 8 / (math.pi * wp)
        z = 30 / math.sqrt(er) * math.log(1 + 4 / (math.pi * wp) * (q + math.sqrt(q * q + 6.27)))
    else:
        raise ValueError("method must be 'wadell' or 'ipc2141'")
    return {"z0_ohm": z, "er_eff": er, "delay_ps_per_mm": math.sqrt(er) / C0 * 1e3}


def differential(kind: str, width_mm: float, height_mm: float, spacing_mm: float, er: float = 4.5,
                 thickness_mm: float = 0.035, method: str = "wadell", to_plane_mm: float | None = None) -> dict:
    """Edge-coupled pair: kind 'microstrip' or 'stripline'; spacing_mm is the edge-to-edge gap."""
    s = _pos(spacing_mm, "spacing_mm", hi=1000)
    if kind == "microstrip":
        se = microstrip(width_mm, height_mm, er, thickness_mm, method)
        factor, rate = 0.48, 0.96
    elif kind == "stripline":
        se = stripline(width_mm, height_mm, er, thickness_mm, method, to_plane_mm)
        factor, rate = 0.347, 2.9
    else:
        raise ValueError("kind must be 'microstrip' or 'stripline'")
    w, h, er, t = _check_geom(width_mm, height_mm, er, thickness_mm)
    if method == "ipc2141":
        if s < 0.5 * h:
            raise ValueError(f"the ipc2141 pair formula reads far too high for a gap under half of height_mm "
                             f"({s:g} mm here, {0.5 * h:g} needed); use method='wadell'")
        zd = 2 * se["z0_ohm"] * (1 - factor * math.exp(-rate * s / h))
    else:
        shape = (w, h, er, t)
        if kind == "stripline":
            near = _beside(h, t, to_plane_mm) or (h - t) / 2
            shape = (w, near, er, t, h - t - near)
        zd = 2 * se["z0_ohm"] * round(line_field.impedance(*shape, gap=s) / line_field.impedance(*shape), 12)
    return {**se, "zdiff_ohm": zd, "zodd_ohm": zd / 2}


_KINDS = ("microstrip", "stripline", "diff_microstrip", "diff_stripline")


def impedance_outside(kind: str, w: float, h: float, er: float, t: float, method: str = "wadell") -> str | None:
    """Why this geometry is outside what the method's formula was made for (None when it is inside): its answer is then a guess."""
    ratio, why = w / h, []
    if t > w:
        why.append(f"the track is thicker ({t:g} mm) than it is wide ({w:g} mm)" + (": the real impedance is up to a few % higher" if method == "wadell" else ""))
    if kind.endswith("microstrip"):
        lo, hi = (0.1, 2) if method == "ipc2141" else (0.01, 100)
        if not lo * (1 - 1e-9) <= ratio <= hi * (1 + 1e-9):
            why.append(f"width / height is {ratio:.3g}, and method {method!r} is for {lo:g} to {hi:g}")
        if method == "wadell" and er > 128:
            why.append(f"er {er:g} is above the formula's 128")
    elif method == "ipc2141" and w > 0.35 * (h - t):
        why.append(f"width / (height - thickness) is {w / (h - t):.3g}, and method 'ipc2141' is for less than 0.35")
    return "; ".join(why) + ("; use method='wadell'" if method == "ipc2141" else "") if why else None


def impedance(kind: str, width_mm: float, height_mm: float, er: float = 4.5, thickness_mm: float = 0.035,
              spacing_mm: float | None = None, method: str = "wadell", to_plane_mm: float | None = None) -> float:
    """The impedance that matters for kind: Z0 for single lines, Zdiff for pairs."""
    if kind == "microstrip":
        return microstrip(width_mm, height_mm, er, thickness_mm, method)["z0_ohm"]
    if kind == "stripline":
        return stripline(width_mm, height_mm, er, thickness_mm, method, to_plane_mm)["z0_ohm"]
    if kind in ("diff_microstrip", "diff_stripline"):
        if spacing_mm is None:
            raise ValueError(f"{kind} needs spacing_mm (edge-to-edge gap)")
        return differential(kind[5:], width_mm, height_mm, spacing_mm, er, thickness_mm, method, to_plane_mm)["zdiff_ohm"]
    raise ValueError(f"kind must be one of {_KINDS}, got {kind!r}")


def width_for_impedance(target_ohm: float, kind: str, height_mm: float, er: float = 4.5,
                        thickness_mm: float = 0.035, spacing_mm: float | None = None, method: str = "wadell",
                        w_min_mm: float = 0.01, w_max_mm: float | None = None, tol_ohm: float = 1e-4,
                        to_plane_mm: float | None = None) -> float:
    """Width giving target_ohm (bisection: impedance falls as the trace widens)."""
    target = _pos(target_ohm, "target_ohm", hi=10000)
    h = _pos(height_mm, "height_mm", hi=1000)
    lo = _pos(w_min_mm, "w_min_mm", hi=1000)
    hi = _pos(w_max_mm if w_max_mm is not None else max(30 * h, 10 * lo), "w_max_mm", hi=1000)

    def z(w):
        return impedance(kind, w, h, er, thickness_mm, spacing_mm, method, to_plane_mm)

    try:
        z_lo, z_hi = z(lo), z(hi)
    except ValueError:
        if method == "ipc2141":
            raise ValueError("ipc2141 is only valid for a narrow width range; use method='wadell'") from None
        raise
    if not z_hi <= target <= z_lo:
        raise ValueError(f"{target:g} ohm is out of reach: widths {lo:g}..{hi:g} mm give "
                         f"{z_hi:.1f}..{z_lo:.1f} ohm")
    for _ in range(200):
        mid = (lo + hi) / 2
        zm = z(mid)
        if abs(zm - target) < tol_ohm or hi - lo < 1e-9:
            return mid
        if zm > target:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


# ============================================================================= board stackup
DEFAULT_CU_MM, DEFAULT_DIELECTRIC_MM, DEFAULT_ER = 0.035, 0.1, 4.5   # where the stackup leaves one out


def sublayers(layer: list) -> list[list]:
    """A stackup layer's entries, one list per sheet: KiCad writes a dielectric made of several sheets as one
    layer, their entries one after the other with the bare word addsublayer between (BOARD_STACKUP::
    FormatBoardStackup, pcbnew/board_stackup_manager/board_stackup.cpp)."""
    from ..kicad import sexpr as S
    out = [[]]
    for c in layer[2:]:
        if isinstance(c, S.Sym) and c == "addsublayer":
            out.append([])
        else:
            out[-1].append(c)
    return out


def stacked_er(sheets: list[tuple[float, float]]) -> float:
    """er of dielectric sheets [(thickness, er)] on top of each other: capacitors in series, sum(h) /
    sum(h / er). Exact for a field straight across them, as under a wide track; the impedance of a track a third
    as wide as the dielectric is 7 % off with er 3 against 6 and 0.7 % with 4.2 against 4.6 (field solution)."""
    return sum(h for h, _ in sheets) / sum(h / er for h, er in sheets)


def _stack_from_file(board_path: str) -> list[dict]:
    from ..kicad import sexpr as S
    text = Path(board_path).read_text(encoding="utf-8", errors="replace")
    i = text.find("(stackup")
    if i < 0:
        return []
    tree = S.parse(text[i:S.block_end(text, i)])
    out = []
    for lay in S.find(tree, "layer"):
        typ, name = S.first(lay, "type"), str(lay[1])
        typ = str(typ[1]) if typ else ""
        if typ not in ("copper", "core", "prepreg") and "dielectric" not in name:
            continue
        copper = typ == "copper"
        sheets, assumed = [], []
        parts = sublayers(lay)
        for k, sheet in enumerate(parts, 1):
            th, er = S.first(sheet, "thickness"), S.first(sheet, "epsilon_r")
            which = f"{name}, sheet {k}" if len(parts) > 1 else name
            h = float(th[1]) if th else DEFAULT_CU_MM if copper else DEFAULT_DIELECTRIC_MM
            if not th:
                assumed.append(f"{which}: no thickness in the stackup, {h:g} mm taken")
            if not er and not copper:
                assumed.append(f"{which}: no epsilon_r in the stackup, {DEFAULT_ER:g} taken")
            sheets.append((h, float(er[1]) if er else DEFAULT_ER))
        solid = [x for x in sheets if x[0] > 0]
        out.append({"name": name, "type": "copper" if copper else "dielectric",
                    "thickness_mm": round(sum(h for h, _ in sheets), 6),
                    "er": 1.0 if copper else stacked_er(solid) if len(solid) > 1 else sheets[0][1],
                    **({"sheets": sheets} if len(sheets) > 1 else {}), **({"assumed": assumed} if assumed else {})})
    return out


def board_stackup(board_path: str) -> list[dict]:
    """Copper and dielectric layers top to bottom; KiCad's default stack when the board has none. A dielectric of
    several sheets has their total thickness, stacked_er and the 'sheets' [(mm, er)]; 'assumed' names what the
    file does not say."""
    stack = _stack_from_file(board_path)
    if stack:
        return stack
    import pcbnew
    b = load(board_path)
    n = b.GetCopperLayerCount()
    total = pcbnew.ToMM(b.GetDesignSettings().GetBoardThickness())
    diel = max(total - n * DEFAULT_CU_MM, 0.05) / max(n - 1, 1)
    names = ["F.Cu"] + [f"In{i}.Cu" for i in range(1, n - 1)] + ["B.Cu"]
    said = [f"the board has no stackup: {total:g} mm split evenly, copper {DEFAULT_CU_MM:g} mm, er {DEFAULT_ER:g}"]
    out = []
    for i, nm in enumerate(names):
        out.append({"name": nm, "type": "copper", "thickness_mm": DEFAULT_CU_MM, "er": 1.0, "assumed": said})
        if i < n - 1:
            out.append({"name": f"dielectric {i + 1}", "type": "dielectric", "thickness_mm": diel, "er": DEFAULT_ER,
                        "assumed": said})
    return out


def layer_geometry(board_path: str, layer: str, planes: tuple | None = None) -> dict:
    """For a copper layer: kind (microstrip outside, stripline inside), height_mm, er, thickness_mm, and for a
    stripline to_plane_mm, its distance to the nearer plane.
    planes: the names of the copper layers that are its planes, (above, below), None on a side with none; by
    default the next copper layer on each side. Copper of a layer in between counts as dielectric.
    An inner layer's er is the mean of the two sides weighted by 1 / height: that is how the charge a strip
    between two planes induces divides between them (Green's reciprocity theorem). er_note says when er is
    combined from several dielectrics, assumed lists the figures the stackup does not give."""
    stack = board_stackup(board_path)
    at = {s["name"].lower(): i for i, s in enumerate(stack) if s["type"] == "copper"}
    idx = at.get(str(layer).lower())
    if idx is None:
        raise ValueError(f"No copper layer {layer!r}; stack: {[s['name'] for s in stack if s['type'] == 'copper']}")
    t = stack[idx]["thickness_mm"]
    if planes is None:
        above = max((i for i in at.values() if i < idx), default=None)
        below = min((i for i in at.values() if i > idx), default=None)
    else:
        above, below = (None if p is None else at.get(str(p).lower(), idx) for p in planes)
        if idx in (above, below) or above is not None and above > idx or below is not None and below < idx:
            raise ValueError(f"planes {planes!r} are not copper layers above and below {layer}")

    notes, assumed = [], []

    def diel(a, b):
        between = stack[a + 1:b]
        h = sum(s["thickness_mm"] for s in between)
        d = [x for s in between if s["type"] == "dielectric"
             for x in s.get("sheets", [(s["thickness_mm"], s["er"])]) if x[0] > 0]
        if not d:
            raise ValueError(f"no dielectric between {stack[a]['name']} and {stack[b]['name']} in the stackup")
        if len({er for _, er in d}) > 1:
            notes.append(f"{stack[a]['name']} to {stack[b]['name']}: {stacked_er(d):.4g}, combined from {len(d)} "
                         f"dielectrics {', '.join(f'{x:g} mm er {er:g}' for x, er in d)} as capacitors in series (a "
                         f"narrow track is up to 7 % off with er 3 against 6, under 1 % with 4.2 against 4.6)")
        for s in stack[a:b + 1]:
            if s["type"] == "dielectric" or s is stack[idx]:
                assumed.extend(x for x in s.get("assumed", ()) if x not in assumed)
        return h, stacked_er(d)

    def said():
        return {**({"er_note": "; ".join(notes)} if notes else {}), **({"assumed": assumed} if assumed else {})}

    inner = 0 < idx and any(s["type"] == "copper" for s in stack[:idx]) and any(s["type"] == "copper" for s in stack[idx + 1:])
    if not inner:                              # outer layer: the plane is on the side that has copper
        if above is None and below is None:
            raise ValueError(f"{layer} has no plane")
        h, er = diel(idx, below) if below is not None else diel(above, idx)
        return {"kind": "microstrip", "height_mm": h, "er": er, "thickness_mm": t, **said()}
    if above is None or below is None:
        raise ValueError(f"{layer} is an inner layer with a plane on one side only: no formula here")
    (h1, e1), (h2, e2) = diel(above, idx), diel(idx, below)
    if abs(e1 - e2) > 1e-9:
        notes.append(f"{e1:.4g} above and {e2:.4g} below, weighted by 1 / height")
    return {"kind": "stripline", "height_mm": h1 + h2 + t, "er": (e1 / h1 + e2 / h2) / (1 / h1 + 1 / h2),
            "thickness_mm": t, "to_plane_mm": min(h1, h2), **said()}


# ============================================================================= tools
def _r(v, n=4):
    return float(f"{v:.{n}g}")


@mcp.tool()
def calc_trace_width(current_a: float, temp_rise_c: float = 10, copper_oz: float = 1.0, layer: str = "external",
                     length_mm: float | None = None, ambient_c: float = 25) -> dict:
    """IPC-2221 trace width for a current: minimum width (mm and mil) so the trace heats at most
    temp_rise_c. layer 'external' (outer) or 'internal' (inner layers carry about half as much).
    With length_mm also gives resistance, voltage drop and power at the raised temperature. The formula holds to
    35 A outside, 17.5 A inside, 100 C and 400 mil: past that, out_of_range says so."""
    w = trace_width_mm(current_a, temp_rise_c, copper_oz, layer)
    out = {"width_mm": _r(w), "width_mil": _r(w / MIL), "area_mil2": _r(ipc2221_area_mil2(current_a, temp_rise_c, layer)),
           "copper_thickness_mm": _r(copper_oz * OZ_MM), "standard": "IPC-2221"}
    if why := ipc2221_outside(current_a, temp_rise_c, layer, w):
        out["out_of_range"] = why
    if length_mm is not None:
        R = resistance_ohm(length_mm, w, copper_oz * OZ_MM, _pos(ambient_c, "ambient_c", lo=-100, hi=200,
                                                                   inclusive=True) + temp_rise_c)
        out.update(resistance_ohm=_r(R), voltage_drop_v=_r(R * current_a), power_w=_r(R * current_a ** 2))
    return out


@mcp.tool()
def calc_trace_resistance(width_mm: float, length_mm: float, copper_oz: float = 1.0, current_a: float = 0.0,
                          temp_c: float = 25, layer: str = "external", temp_rise_c: float = 10) -> dict:
    """Resistance, voltage drop and power of a trace, plus the current it may carry for temp_rise_c
    (IPC-2221; out_of_range when that is past the formula's range)."""
    R = resistance_ohm(length_mm, width_mm, _pos(copper_oz, "copper_oz", hi=20) * OZ_MM, temp_c)
    I = _pos(current_a, "current_a", lo=0, hi=1000, inclusive=True)
    imax = trace_current_a(width_mm, temp_rise_c, copper_oz, layer)
    why = ipc2221_outside(imax, temp_rise_c, layer, width_mm)
    return {"resistance_ohm": _r(R), "voltage_drop_v": _r(R * I), "power_w": _r(R * I * I),
            "max_current_a": _r(imax), **({"out_of_range": why} if why else {})}


@mcp.tool()
def calc_via(drill_mm: float = 0.3, length_mm: float = 1.6, plating_mm: float = 0.025, temp_rise_c: float = 10,
             current_a: float = 0.0) -> dict:
    """Via barrel: resistance, current for temp_rise_c (IPC-2221), voltage drop at current_a, and
    how many vias in parallel that current needs."""
    R = via_resistance_ohm(drill_mm, length_mm, plating_mm)
    Imax = via_current_a(drill_mm, plating_mm, temp_rise_c)
    I = _pos(current_a, "current_a", lo=0, hi=1000, inclusive=True)
    return {"resistance_ohm": _r(R), "max_current_a": _r(Imax), "barrel_area_mm2": _r(via_barrel_area_mm2(drill_mm, plating_mm)),
            "voltage_drop_v": _r(R * I), "vias_needed": max(1, math.ceil(I / Imax)) if I else 1,
            **({"out_of_range": why} if (why := ipc2221_outside(Imax, temp_rise_c)) else {})}


def _geom(board_path, layer, kind, height_mm, er, thickness_mm, to_plane_mm=None):
    said = {}
    if board_path:
        g = layer_geometry(board_path, layer or "F.Cu")
        diff = kind is not None and kind.startswith("diff")
        kind = ("diff_" if diff else "") + g["kind"]
        if height_mm is None:
            height_mm = g["height_mm"]
            to_plane_mm = g.get("to_plane_mm") if to_plane_mm is None else to_plane_mm
        said = {"assumed": g["assumed"]} if "assumed" in g else {}
        if er is None:
            er = g["er"]
            said.update({"er_note": g["er_note"]} if "er_note" in g else {})
        thickness_mm = g["thickness_mm"] if thickness_mm is None else thickness_mm
    if height_mm is None:
        raise ValueError("Give height_mm (dielectric height; plane spacing b for stripline) or board_path + layer")
    kind = kind or "microstrip"
    if to_plane_mm is not None and not str(kind).endswith("stripline"):
        raise ValueError("to_plane_mm is for a stripline; a microstrip's plane is height_mm below it")
    return kind, height_mm, 4.5 if er is None else er, 0.035 if thickness_mm is None else thickness_mm, to_plane_mm, said


@mcp.tool()
def calc_impedance(width_mm: float, kind: str = "microstrip", height_mm: float | None = None, er: float | None = None,
                   thickness_mm: float | None = None, spacing_mm: float | None = None, method: str = "wadell",
                   board_path: str | None = None, layer: str | None = None, to_plane_mm: float | None = None) -> dict:
    """Characteristic impedance of a trace. kind: microstrip (outer layer over a plane height_mm
    below), stripline (inner layer between planes height_mm apart: centred, or to_plane_mm from the nearer),
    diff_microstrip /
    diff_stripline (edge-coupled pair, spacing_mm gap). method 'wadell' (Hammerstad-Jensen /
    Wheeler, accurate) or 'ipc2141' (the classic rough formulas). With board_path + layer, height,
    er, copper thickness and microstrip-vs-stripline come from the board's stackup ('diff' kept); er_note says
    how a combined er was made, assumed what the stackup leaves out, out_of_range where the formula wasn't made for this shape."""
    kind, h, e, t, near, said = _geom(board_path, layer, kind, height_mm, er, thickness_mm, to_plane_mm)
    if kind.startswith("diff_"):
        if spacing_mm is None:
            raise ValueError(f"{kind} needs spacing_mm")
        r = differential(kind[5:], width_mm, h, spacing_mm, e, t, method, near)
    elif kind == "microstrip":
        r = microstrip(width_mm, h, e, t, method)
    elif kind == "stripline":
        r = stripline(width_mm, h, e, t, method, near)
    else:
        raise ValueError(f"kind must be one of {_KINDS}")
    return {"kind": kind, "method": method, "width_mm": width_mm, "height_mm": _r(h), "er": _r(e),
            "thickness_mm": _r(t), **({"to_plane_mm": _r(near)} if near is not None else {}),
            **({"spacing_mm": spacing_mm} if spacing_mm is not None else {}),
            **{k: _r(v) for k, v in r.items()}, **({"out_of_range": why} if (why := impedance_outside(kind, width_mm, h, e, t, method)) else {}), **said}


@mcp.tool()
def calc_width_for_impedance(target_ohm: float, kind: str = "microstrip", height_mm: float | None = None,
                             er: float | None = None, thickness_mm: float | None = None,
                             spacing_mm: float | None = None, method: str = "wadell",
                             board_path: str | None = None, layer: str | None = None,
                             to_plane_mm: float | None = None) -> dict:
    """Trace width for a target impedance (Z0, or Zdiff for diff_* kinds with spacing_mm), found by
    bisection on calc_impedance's formulas. Same geometry arguments as calc_impedance."""
    kind, h, e, t, near, said = _geom(board_path, layer, kind, height_mm, er, thickness_mm, to_plane_mm)
    w = width_for_impedance(target_ohm, kind, h, e, t, spacing_mm, method, to_plane_mm=near)
    return {"width_mm": _r(w, 5), "width_mil": _r(w / MIL), "kind": kind, "height_mm": _r(h), "er": _r(e),
            "thickness_mm": _r(t), **({"to_plane_mm": _r(near)} if near is not None else {}),
            "impedance_ohm": _r(impedance(kind, w, h, e, t, spacing_mm, method, near)),
            **({"out_of_range": why} if (why := impedance_outside(kind, w, h, e, t, method)) else {}), **said}
