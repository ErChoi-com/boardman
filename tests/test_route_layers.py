"""route_board keeps to the layers its plan names. A connection that finds no way there is reported open; it is not laid
through a ground plane, which is a decision about every fast signal over that plane."""
from __future__ import annotations

import pcbnew

from kicad_mcp.pcb import board as B, routing as R
from kicad_mcp.app import load
from kicad_mcp.pcb.guided_route import route_board


def _inner(board, **plan):
    """R1 to R2, with another net's copper from edge to edge between them on both outer layers and a ground plane inside."""
    out = route_board(board, plan={"global": {"time_budget_s": 10, **plan}})
    return out, [t.GetNetname() for t in load(board).GetTracks()
                 if t.Type() == pcbnew.PCB_TRACE_T and t.GetLayer() in (pcbnew.In1_Cu, pcbnew.In2_Cu)]


def test_a_plan_that_names_its_layers_leaves_the_planes_whole(board):
    R.set_copper_layers(board, 4)
    B.place_footprint(board, "Resistor_SMD:R_0805_2012Metric", "R1", "1k", 110, 115)
    B.place_footprint(board, "Resistor_SMD:R_0805_2012Metric", "R2", "1k", 140, 115)
    R.assign_net(board, "A", ["R1.2", "R2.1"])
    box = load(board).GetBoardEdgesBoundingBox()
    top, bottom = pcbnew.ToMM(box.GetTop()) + 0.4, pcbnew.ToMM(box.GetBottom()) - 0.4
    for layer in ("F.Cu", "B.Cu"):
        R.add_track(board, [[125, top], [125, bottom]], width_mm=0.3, net="WALL", layer=layer)
    for layer in ("In1.Cu", "In2.Cu"):
        R.add_zone(board, "GND", layer)
    out, inner = _inner(board, layers=["F.Cu", "B.Cu"])
    assert not inner and [f["net"] for f in out["failed"]] == ["A"], out
    out, inner = _inner(board)              # nothing said about layers: the plane may be crossed, as before
    assert set(inner) == {"A"} and not out["failed"], out
