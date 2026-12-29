"""Everything drawn on a sheet, with the room each thing really takes: part bodies, pins with their numbers, names and
values, power symbols, labels and wires. One list, so the layout, the router and the drawing check see the same sheet.

Boxes are (left, top, right, bottom) in mm, text measured letter by letter (text_size).
"""
from __future__ import annotations

from dataclasses import dataclass

from . import schematic as SC
from ..kicad import sexpr as S
from . import text_size as T


@dataclass(frozen=True)
class Thing:
    kind: str            # part, pin, number, field, label
    owner: str           # the part's reference, or the label's kind and name
    what: str            # how to name it to a reader
    box: tuple
    at: tuple = ()       # a label's or pin's connection point
    power: bool = False  # belongs to a power symbol
    flat: bool = True    # a label that reads level, not upwards (one letter is taller than it is wide)


def pin_things(s, sym, lib, ref: str, power: bool = False) -> list[Thing]:
    """A placed symbol's pin lines, and the numbers and names it prints along them."""
    out = []
    entry = {q["number"]: q for q in SC._lib_pins(lib, SC._sym_summary(sym)["unit"])}
    for p in SC._pin_positions(s, sym):
        num = p["pin"].rsplit(".", 1)[1]
        line = T.lead(p, entry.get(num, {}))
        if line is None:
            continue
        (x1, y1), (x2, y2) = line
        at = (p["x_mm"], p["y_mm"])
        out.append(Thing("pin", ref, f"pin {p['pin']}", (min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)), at, power))
        if not power:
            out += [Thing("number", ref, f"{p['pin']}'s {what}", box, at) for what, box in T.pin_texts(lib, line, num, p["name"])]
    return out


def things(s: SC.Sch, bodies: dict) -> list[Thing]:
    """Everything drawn on the sheet but the wires. bodies: sch_router.body_boxes of it."""
    out = []
    for ref, bs in bodies.items():
        out += [Thing("part", ref, ref, tuple(b), (), ref.startswith("#")) for b in bs]
    for _, _, t in s.placed():
        info = SC._sym_summary(t)
        ref, power = str(info.get("ref", "?")), str(info.get("ref", "?")).startswith("#")
        for name, text, box in T.fields(t):
            what = f"the name {text}" if power else f"{ref}'s value {text}" if name == "Value" else f"{ref}'s name"
            out.append(Thing("field", ref, what, box, (), power))
        try:
            lib = s.lib_symbol_tree(SC._lib_key(t))
        except KeyError:
            continue
        out += pin_things(s, t, lib, ref, power)
    for head in ("label", "global_label", "hierarchical_label"):
        for lb in S.find(s.tree, head):
            at = S.first(lb, "at")
            x, y = float(at[1]), float(at[2])
            text = str(lb[1])
            turn = round(float(at[3]) if len(at) > 3 else 0)
            out.append(Thing("label", f"{head} {text}", f"label {text}",
                             T.label_box(head, text, x, y, turn, T.font_size(lb)), (x, y), flat=turn % 180 == 0))
    return out
