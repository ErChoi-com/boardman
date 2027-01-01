"""One placed symbol, and its drawing in the sheet, as plain values: pins, place, fields. No file, no other module of sch/."""
from __future__ import annotations

import math
import re

from ..kicad import sexpr as S


def _lib_pins(block_tree, unit: int) -> list[dict]:
    pins = []
    for sub in S.find(block_tree, "symbol"):
        m = re.search(r"_(\d+)_(\d+)$", sub[1])
        u = int(m.group(1)) if m else 0
        if u not in (0, unit) or (m and int(m.group(2)) > 1):  # body style 2 = De Morgan alternate
            continue
        for p in S.find(sub, "pin"):
            at = S.first(p, "at")
            num = S.first(p, "number")
            nm = S.first(p, "name")
            pins.append({"number": num[1] if num else "", "name": nm[1] if nm else "",
                         "type": str(p[1]), "x": float(at[1]), "y": float(at[2]),
                         "angle": float(at[3]) if len(at) > 3 else 0.0,
                         "hidden": any(c == "hide" or isinstance(c, list) and c[:2] == ["hide", "yes"] for c in p[3:]),
                         "length": float(S.first(p, "length")[1]) if S.first(p, "length") else 0.0})
    return pins


def _xform(lx: float, ly: float, sx: float, sy: float, rot: float, mirror: str | None):
    """Library point (Y up) -> schematic point (Y down) for a symbol at (sx, sy, rot).
    Rotation is applied first, then the mirror, in screen space (mirror before rotation only
    agrees with KiCad at 0/180 degrees)."""
    r = math.radians(rot)
    x = lx * math.cos(r) - ly * math.sin(r)
    y = -(lx * math.sin(r) + ly * math.cos(r))  # to screen, Y down
    if mirror == "x":
        y = -y
    elif mirror == "y":
        x = -x
    return round(sx + x, 4), round(sy + y, 4)


def _prop(tree, name: str):
    for p in S.find(tree, "property"):
        if p[1] == name:
            return p[2]
    return None


def _lib_key(t) -> str:
    """The name a placed symbol's drawing has in the sheet's own lib_symbols: its lib_name, which KiCad writes when the
    drawing is not the library's (the pins of a simulation model, an older version), else its lib_id."""
    return str((S.first(t, "lib_name") or S.first(t, "lib_id"))[1])


def _sym_summary(t) -> dict:
    at = S.first(t, "at")
    mir = S.first(t, "mirror")
    return {"ref": _prop(t, "Reference"), "value": _prop(t, "Value"), "lib_id": S.first(t, "lib_id")[1],
            "footprint": _prop(t, "Footprint") or None, "x_mm": float(at[1]), "y_mm": float(at[2]),
            "rotation_deg": float(at[3]) if len(at) > 3 else 0.0,
            "mirror": str(mir[1]) if mir else None,
            "unit": int(S.first(t, "unit")[1]) if S.first(t, "unit") else 1}


def _pk(x, y):
    """A point as KiCad compares it, in its own unit of 0.0001 mm: rounded to 0.01, a pin at 169.545 and the symbol on it came out as .54 and .55."""
    return (round(float(x), 4), round(float(y), 4))
