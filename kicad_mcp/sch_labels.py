"""Two label names on one point: found, and refused.

KiCad joins nets by label name, so labels of two different names on the same point join both nets: a
short that ERC only warns about (multiple_net_names) and that looks like one label on the drawing.
Tools that draw a label ask refuse_label_on_label first; tools that move, snap or rename labels
compare the sheet before and after with refuse_new_pairs; the drawing check uses
labels_sharing_a_point. (Not covered here: move_schematic_symbol dragging a stub's label, and
hierarchy's sheet pins; one comparison in the schematic write would cover every path.) Standard library only, so schematic.py and everything above it can import it.
"""
from __future__ import annotations

import re


def _pt(x, y) -> tuple:
    return (round(float(x), 2), round(float(y), 2))


_LABEL_AT = re.compile(
    r'\((label|global_label|hierarchical_label)\s+"((?:[^"\\]|\\.)*)"(?:(?!\n\t\((?:label|global_label|hierarchical_label|wire|'
    r'symbol|junction|no_connect|sheet|text)\b).)*?\(at\s+([-\d.]+)\s+([-\d.]+)', re.S)


def labels_sharing_a_point(text: str) -> list[tuple]:
    """[((x, y), [names])] for every point of a sheet's text where labels of two or more different
    names sit. KiCad joins nets by label name, and two names on one point join both nets: a short
    that ERC only warns about (multiple_net_names) and that looks like one label on the drawing."""
    at: dict = {}
    for m in _LABEL_AT.finditer(text):
        at.setdefault(_pt(m.group(3), m.group(4)), set()).add(m.group(2))
    return sorted((pt, sorted(names)) for pt, names in at.items() if len(names) > 1)


def refuse_label_on_label(sheet_text: str, name: str, x: float, y: float) -> None:
    """Raise ValueError naming both when a label of another name already sits at (x, y): every tool
    that draws a label calls this first, so none can short two nets by putting their names on one
    point."""
    pt = _pt(x, y)
    others = sorted({m.group(2) for m in _LABEL_AT.finditer(sheet_text)
                     if _pt(m.group(3), m.group(4)) == pt and m.group(2) != name})
    if others:
        raise ValueError(f"a label {name!r} at {pt} would sit on the label {others[0]!r} already there: two names on "
                         f"one point join the two nets ({name} and {', '.join(others)}). Put it on another point of "
                         f"its own net (a longer or shorter stub), or move the other label first")


def new_pairs(before: str, after: str) -> list:
    """The points of `after` whose two or more label names were not together on a point of
    `before`: [((x, y), [names])]. A pair the sheet came with may move, and may lose a name."""
    had = [set(names) for _, names in labels_sharing_a_point(before)]
    out = []
    # the largest sets first, each taking the smallest old set that holds it, so that {A,B,C} and {A,B}
    # changing places are both found again
    for pt, names in sorted(labels_sharing_a_point(after), key=lambda c: -len(c[1])):
        old = min((h for h in had if set(names) <= h), key=len, default=None)
        if old is None:
            out.append((pt, names))
        else:
            had.remove(old)
    return sorted(out)


def refuse_new_pairs(before: str, after: str, what: str = "this edit") -> None:
    """Raise ValueError when `after` (a sheet's text about to be written) has a point with two label
    names that were not together on a point of `before`: for tools that move, snap or rename labels
    rather than draw one. Pairs already on the sheet stay editable, so a sheet that has them can be
    put right."""
    new = new_pairs(before, after)
    if new:
        pt, names = new[0]
        raise ValueError(f"{what} would put the labels {', '.join(repr(n) for n in names)} on one point {pt}: two "
                         "names on one point join the two nets. Nothing was written; move one of them elsewhere "
                         "on its own net first")
