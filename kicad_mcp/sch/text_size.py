"""How much room text takes on a sheet, letter by letter, as KiCad's own stroke font draws it, and where labels, names,
values and pin numbers lie. Boxes are (left, top, right, bottom) in mm.

Every tool that keeps text clear of something (the layout, the router, the drawing check) measures it here. A flat
share of the size per letter was up to a quarter short for capitals (CURR_ADC, ESC_VBAT), so text judged clear was
printed over the part beside it.
"""
from __future__ import annotations

from ..kicad import sexpr as S

SIZE = 1.27          # mm: the size of a sheet's text unless it says otherwise

# a letter's step to the next one, as a share of the text's size (measured on KiCad 10's font)
_STEP = {
    0.381: "`", 0.476: "!',.:;Iij", 0.524: "l", 0.571: "^ft", 0.619: "r", 0.667: "()[]{}\\", 0.714: "~",
    0.762: ' "*JT_vy', 0.81: "LksxzS", 0.857: "?AFVYce", 0.905: "Eabdghnopqu", 0.952: "$0123456789XZ|",
    1.0: "#BCDGKPR", 1.048: "/HNOQUw", 1.143: "%MW", 1.238: "&+-<=>", 1.286: "@", 1.333: "m"}
_ADVANCE = {c: step for step, chars in _STEP.items() for c in chars} | {"S": 0.952}
_WIDEST = max(_ADVANCE.values())
TEXT_LIFT = 0.3      # mm a net label's or a pin number's foot stands off its wire (KiCad's 15 % of the size and the line)
STROKE = 0.16        # mm past the letters' own lines at each side, a line's half width and a hair


def shown(text: str) -> str:
    """The letters drawn: ~{X} is X with a bar over it, {slash} a slash."""
    for k, v in (("{slash}", "/"), ("{space}", " "), ("~{", "")):
        text = text.replace(k, v)
    return text.replace("}", "")


def width(text: str, size: float = SIZE) -> float:
    """mm across, for text drawn level; a letter not in the table counts as the widest one."""
    return sum(_ADVANCE.get(c, _WIDEST) for c in shown(text)) * size


def height(size: float = SIZE) -> float:
    """mm from the foot of a letter to its head, lines' width included ('_' and ',' reach a little lower)."""
    return size + STROKE


def label_box(head: str, text: str, x: float, y: float, ang: int, size: float = SIZE) -> tuple:
    """The box of a label drawn at (x, y): a net label's text stands on its wire, a sheet or global label's flag
    starts at its point."""
    w, h = width(text, size), height(size)
    if head == "label":
        lo, hi, a, b = TEXT_LIFT + h, -TEXT_LIFT, 0.1, w + 0.1
    elif head == "global_label":
        half = size / 2 + 0.375 * size      # the flag: a margin round the text and a point at each end
        lo, hi, a, b = half + 0.1, half + 0.1, 0.0, w + 0.75 * size + 2 * half
    else:
        half = size / 2 + 0.1
        lo, hi, a, b = half, half, 0.0, w + 1.35 * size
    ang = round(ang) % 360
    if ang == 0:
        return (x + a, y - lo, x + b, y + hi)
    if ang == 180:
        return (x - b, y - lo, x - a, y + hi)
    if ang == 90:
        return (x - lo, y - b, x + hi, y - a)
    return (x - lo, y + a, x + hi, y + b)


def field_box(text: str, x: float, y: float, upright: bool = False, just=(), size: float = SIZE) -> tuple:
    """The box of a Reference or Value centred on (x, y) unless justified; upright: it reads bottom to top."""
    w, h = width(text, size), height(size)
    if upright:
        return (x - h / 2, y - w / 2, x + h / 2, y + w / 2)
    x0 = x if "left" in just else x - w if "right" in just else x - w / 2
    y0 = y - h if "bottom" in just else y if "top" in just else y - h / 2
    return (x0, y0, x0 + w, y0 + h)


def hidden(prop) -> bool:
    eff = S.first(prop, "effects")
    h = S.first(eff, "hide") if eff else None
    return bool(h and (len(h) == 1 or str(h[1]) == "yes")) or bool(S.first(prop, "hide"))


def font_size(prop) -> float:
    eff = S.first(prop, "effects")
    f = S.first(eff, "font") if eff else None
    size = S.first(f, "size") if f else None
    return float(size[1]) if size else SIZE


def fields(sym) -> list[tuple]:
    """[(Reference or Value, its text, box)] of a placed symbol, those shown."""
    at = S.first(sym, "at")
    rot = round(float(at[3]) if len(at) > 3 else 0) % 360
    out = []
    for p in S.find(sym, "property"):
        if p[1] not in ("Reference", "Value") or hidden(p) or not str(p[2]):
            continue
        pat = S.first(p, "at")
        ang = round(float(pat[3]) if len(pat) > 3 else 0) % 180
        if rot in (90, 270):
            ang = 90 - ang
        eff = S.first(p, "effects")
        just = {str(t) for j in (S.find(eff, "justify") if eff else []) for t in j[1:]}
        out.append((p[1], str(p[2]), field_box(str(p[2]), float(pat[1]), float(pat[2]), ang != 0, just, font_size(p))))
    return out


def _shown(lib, head: str) -> bool:
    n = S.first(lib, head)
    return n is None or not any(c == "hide" or isinstance(c, list) and c[:1] == ["hide"] and (len(c) == 1 or c[1] == "yes")
                                for c in n[1:])


def lead(p: dict, q: dict) -> tuple | None:
    """A pin's line ((end), (at the body)) from its place on the sheet `p` and its library entry `q`; None when it has
    no length or isn't drawn."""
    if q.get("hidden") or not q.get("length"):
        return None
    ox, oy = p["outward"]
    return (p["x_mm"], p["y_mm"]), (p["x_mm"] - ox * q["length"], p["y_mm"] - oy * q["length"])


def pin_texts(lib, line, number: str, name: str) -> list[tuple]:
    """What a symbol prints along a pin's line, as [(what, box)]: the number over a level pin's middle (left of an upright
    one's), or, where the symbol has its pins' names out there too, the name over it and the number under it."""
    names = S.first(lib, "pin_names")
    offset = S.first(names, "offset") if names else None
    outside = offset is not None and float(offset[1]) == 0 and _shown(lib, "pin_names") and name not in ("", "~")
    rows = ([("name", name, -1)] if outside else []) + (
        [("number", number, 1 if outside else -1)] if number and _shown(lib, "pin_numbers") else [])
    (x1, y1), (x2, y2) = line
    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
    out = []
    for what, text, side in rows:
        w, lo = width(text), TEXT_LIFT + height() / 2
        if abs(y1 - y2) < 0.01:
            out.append((what, field_box(text, cx, cy + side * lo)))
        else:
            out.append((what, (cx + side * lo - height() / 2, cy - w / 2, cx + side * lo + height() / 2, cy + w / 2)))
    return out
