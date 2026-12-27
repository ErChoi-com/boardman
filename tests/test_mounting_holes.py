"""add_mounting_holes: board-only parts, and an optional keep-out for the screw head.

Why: on the practice gamepad the four corner holes showed up in DRC as "extra footprint" (the schematic
has no symbol for them), and the room a screw head needs had to be drawn by hand as four polygons. These
tests fail if a hole is not board-only, if keepout_mm stops keeping tracks and pour away from the head, or
if a nonsense radius is accepted.
"""
from __future__ import annotations

import math

from kicad_mcp.pcb import board as B, routing as R
from kicad_mcp.app import load
from kicad_mcp.checks.cli_tools import run_drc
from kicad_mcp.pcb.pcb_extra import list_zones


def test_holes_are_board_only_with_a_round_keepout(board):
    holes = B.add_mounting_holes(board, [[105, 105], [145, 135]], keepout_mm=3.5)
    assert [h["ref"] for h in holes] == ["H1", "H2"] and all(h["keepout_mm"] == 3.5 for h in holes)
    assert all(f.IsBoardOnly() for f in load(board).GetFootprints())
    ko = [z for z in list_zones(board) if z["kind"] == "keepout"]
    assert sorted(z["name"] for z in ko) == ["H1 keep-out", "H2 keep-out"]
    x0, y0, x1, y1 = next(z["bbox_mm"] for z in ko if z["name"] == "H1 keep-out")
    assert math.isclose(x1 - x0, 7.0, abs_tol=0.05) and math.isclose(y1 - y0, 7.0, abs_tol=0.05)
    assert math.isclose((x0 + x1) / 2, 105, abs_tol=0.05) and math.isclose((y0 + y1) / 2, 105, abs_tol=0.05)
    # a track through the head's room is a DRC error; the pour stays out of it; no parity warning for holes
    R.add_track(board, [[100.5, 105], [110, 105]], width_mm=0.25, layer="B.Cu", net="SIG")
    d = run_drc(board)
    assert any(v["type"] == "items_not_allowed" for v in d["details"]), d["details"]
    assert d["schematic_parity"] == 0, d["parity_details"]


def test_keepout_radius_is_checked(board):
    for bad in (0, -1, 25, "3", True):
        try:
            B.add_mounting_holes(board, [[110, 110]], keepout_mm=bad)
        except ValueError as e:
            assert "keepout_mm" in str(e)
        else:
            raise AssertionError(f"keepout_mm={bad!r} was accepted")
    assert not list(load(board).GetFootprints())        # nothing placed by a refused call
