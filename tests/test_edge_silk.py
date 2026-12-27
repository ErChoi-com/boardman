"""tidy_silkscreen cuts a part's own silk at the board edge, where the fab would cut it, and nothing else.

Why: KiCad's own USB-C footprint draws its outline past the edge it is meant to hang over, so fab_package refused every
board with one until someone edited the footprint. The danger is silk that goes missing from a part that is fine.
"""
from __future__ import annotations

import pcbnew

from kicad_mcp.pcb import board as B
from kicad_mcp.app import load, save
from kicad_mcp.checks.cli_tools import run_drc
from kicad_mcp.pcb.edge_silk import _runs, trim_edge_silk
from kicad_mcp.pcb.layout import tidy_silkscreen


def _lines(brd, ref) -> list:
    f = load(brd).FindFootprintByReference(ref)
    return sorted((g.GetStart().x, g.GetStart().y, g.GetEnd().x, g.GetEnd().y, g.GetShape())
                  for g in f.GraphicalItems() if g.GetClass() == "PCB_SHAPE" and g.GetLayer() == pcbnew.F_SilkS)


def test_an_edge_socket_loses_only_what_hangs_over(board):
    """The socket's lines end at the edge and DRC is quiet; a chip in the middle keeps every line."""
    B.place_footprint(board, "Connector_USB:USB_C_Receptacle_HRO_TYPE-C-31-M-12", "J1", "USB", 125, 137)
    B.place_footprint(board, "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", "U1", "x", 125, 118)
    was = {r: _lines(board, r) for r in ("J1", "U1")}
    assert any(max(y0, y1) > 140e6 for _, y0, _, y1, _ in was["J1"]), "nothing hangs over the edge: the test shows nothing"
    r = tidy_silkscreen(board)
    now = {r_: _lines(board, r_) for r_ in ("J1", "U1")}
    assert r["cut_at_edge"] == ["J1"] and now["U1"] == was["U1"]
    assert now["J1"] and all(max(y0, y1) <= 140e6 for _, y0, _, y1, _ in now["J1"])
    kept = [ln for ln in was["J1"] if max(ln[1], ln[3]) < 139.8e6]
    assert set(kept) <= set(now["J1"])
    assert not [d for d in run_drc(board)["details"] if d["type"] == "silk_edge_clearance"]
    assert "cut_at_edge" not in tidy_silkscreen(board)        # a second time there is nothing left to cut


def test_shapes_wholly_off_the_board_go_and_crossing_curves_stay(board):
    """A circle outside is dropped; one across the edge can't be cut and is left for a person."""
    B.place_footprint(board, "Resistor_SMD:R_0603_1608Metric", "R1", "1k", 125, 138)
    b = load(board)
    f = b.FindFootprintByReference("R1")
    for y in (142, 140):
        c = pcbnew.PCB_SHAPE(f, pcbnew.SHAPE_T_CIRCLE)
        c.SetLayer(pcbnew.F_SilkS)
        c.SetCenter(pcbnew.VECTOR2I(125000000, y * 1000000))
        c.SetEnd(pcbnew.VECTOR2I(125500000, y * 1000000))
        f.Add(c)
    save(b, board)
    assert trim_edge_silk(b) == ["R1"]
    left = [g.GetCenter().y for g in f.GraphicalItems() if g.GetClass() == "PCB_SHAPE" and g.GetShape() == pcbnew.SHAPE_T_CIRCLE]
    assert left == [140000000]


def test_every_piece_on_the_board_is_kept(board):
    """A line across a slot keeps both sides of it."""
    assert _runs([False, True, True, False, True]) == [(1, 2), (4, 4)] and _runs([False]) == []
    B.place_footprint(board, "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", "U1", "x", 125, 118)
    b = load(board)
    f = b.FindFootprintByReference("U1")
    s = pcbnew.PCB_SHAPE(f, pcbnew.SHAPE_T_SEGMENT)
    s.SetLayer(pcbnew.F_SilkS)
    s.SetWidth(120000)
    s.SetStart(pcbnew.VECTOR2I(115000000, 125000000))
    s.SetEnd(pcbnew.VECTOR2I(135000000, 125000000))
    f.Add(s)
    slot = [(120, 122), (123, 122), (123, 128), (120, 128)]
    for p, q in zip(slot, slot[1:] + slot[:1]):
        e = pcbnew.PCB_SHAPE(b, pcbnew.SHAPE_T_SEGMENT)
        e.SetLayer(pcbnew.Edge_Cuts)
        e.SetWidth(100000)
        e.SetStart(pcbnew.VECTOR2I(*(int(v * 1e6) for v in p)))
        e.SetEnd(pcbnew.VECTOR2I(*(int(v * 1e6) for v in q)))
        b.Add(e)
    save(b, board)
    trim_edge_silk(b)
    save(b, board)
    got = [(round(a / 1e6), round(c / 1e6)) for a, y, c, y2, _ in _lines(board, "U1") if y == y2 == 125000000]
    assert sorted(got) == [(115, 120), (123, 135)]


def test_a_part_parked_beside_the_board_keeps_its_silk(board):
    """It is on its way to a place: cut now, it would come back without an outline."""
    B.place_footprint(board, "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", "U1", "x", 170, 118)
    was = _lines(board, "U1")
    assert "cut_at_edge" not in tidy_silkscreen(board) and was and _lines(board, "U1") == was
