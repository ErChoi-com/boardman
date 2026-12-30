"""The helpers that several modules share: what a caller gave (kicad/given.py) and points in the plane (calc/plane.py).

Each stood in up to three modules before, so a change for one caller would now reach the others: the kinds of error and
the edges are held here.
"""
from __future__ import annotations

import math

import pytest

from kicad_mcp.calc import plane
from kicad_mcp.kicad import given


@pytest.mark.parametrize("check, wrong_kind", [(given.number, TypeError), (given.to_number, ValueError), (given.within, ValueError)])
def test_a_number_is_held_to_its_range(check, wrong_kind):
    assert check(2, "x", 0, 5) == 2.0 and isinstance(check(2, "x", 0, 5), float)
    assert check(0, "x", 0, 5) == 0.0 and check(5, "x", 0, 5) == 5.0        # both ends belong to it
    for v in (-0.001, 5.001, math.nan, math.inf):
        with pytest.raises(ValueError, match="x"):
            check(v, "x", 0, 5)
    for v in (True, None, [1], "one"):
        with pytest.raises(wrong_kind, match="x must be a number"):
            check(v, "x", 0, 5)


def test_what_sets_the_number_checks_apart():
    assert given.to_number("1.5", "x", 0, 5) == 1.5
    with pytest.raises(TypeError):
        given.number("1.5", "x", 0, 5)
    with pytest.raises(ValueError, match=r"\(0, 5\]"):
        given.within(0, "x", 0, 5, lo_open=True)
    assert given.finite(-1e9, "x") == -1e9
    for v in (True, "1", math.nan):
        with pytest.raises(ValueError, match="x must be a finite number"):
            given.finite(v, "x")


def test_texts():
    assert given.text("a b", "x") == "a b" and given.text("", "x", empty=True) == ""
    assert given.text("a\n\tb", "x", lines=True) == "a\n\tb" and given.one_line("a b", "x") == "a b"
    for v, kw in ((" ", {}), ("a\nb", {}), ("a\x07", {"lines": True}), ("abc", {"max_len": 2})):
        with pytest.raises(ValueError, match="Bad x"):
            given.text(v, "x", **kw)
    with pytest.raises(TypeError):
        given.text(3, "x")
    for v in (3, " ", "a\nb"):
        with pytest.raises(ValueError, match="x must be a non-empty single-line string"):
            given.one_line(v, "x")


def test_points_in_the_plane():
    a, b = (0, 0), (10, 5)
    assert plane.on_segment((4, 2), a, b) and plane.on_segment(a, a, b) and not plane.on_segment((4, 2.1), a, b)
    assert not plane.on_segment((12, 6), a, b)                              # on its line, past its end
    notch = [(0, 0), (10, 0), (10, 10), (5, 2), (0, 10)]                    # a square with a notch cut in from the top
    assert plane.inside((1, 1), notch) and plane.inside((9, 5), tuple(notch))
    assert not plane.inside((5, 5), notch) and not plane.inside((11, 5), notch)
