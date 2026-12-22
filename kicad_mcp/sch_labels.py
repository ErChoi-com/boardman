"""Two label names on one point: found, and refused.

KiCad joins nets by label name, so labels of two different names on the same point join both nets: a
short that ERC only warns about (multiple_net_names) and that looks like one label on the drawing.
Every tool that draws a label asks refuse_label_on_label first; the drawing check uses
labels_sharing_a_point. Standard library only, so schematic.py and everything above it can import it.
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
