"""How the balls of a BGA leave it. The two outer rows go out on the top, the second between the balls of the first: no via, so
the way out for the balls further in stays open."""
from __future__ import annotations

from kicad_mcp.pcb import board as B, routing as R, rules
from kicad_mcp._copper.pcb.v2 import fanout
from kicad_mcp.app import load
from kicad_mcp.pcb.guided_route import route_board

BGA = "Package_BGA:BGA-121_9.0x9.0mm_Layout11x11_P0.8mm_Ball0.4mm_Pad0.35mm_NSMD"


def _ring(pads):
    """{pad number: how many rows in from the edge}"""
    xs = sorted({round(p.GetPosition().x / 1e6, 2) for p in pads})
    ys = sorted({round(p.GetPosition().y / 1e6, 2) for p in pads})
    return {p.GetNumber(): min(f(round(v / 1e6, 2)) for v, s in ((p.GetPosition().x, xs), (p.GetPosition().y, ys))
                               for f in (s.index, lambda a, s=s: len(s) - 1 - s.index(a))) for p in pads}


def test_the_outer_two_rows_leave_without_a_via(board, monkeypatch):
    seen, finish = {}, fanout._finish

    def watch(ctx, rep, budget, used0):
        seen.update({e["pad"]: e["kind"] for e in rep.data["escapes"]})
        return finish(ctx, rep, budget, used0)
    monkeypatch.setattr(fanout, "_finish", watch)
    rules.set_design_rules(board, min_clearance_mm=0.09, min_track_width_mm=0.1, min_via_diameter_mm=0.45, min_through_hole_mm=0.2, min_via_annular_width_mm=0.1)
    rules.set_net_class(board, "Default", track_width_mm=0.1, clearance_mm=0.1, via_diameter_mm=0.45, via_drill_mm=0.2)
    B.place_footprint(board, BGA, "U1", "chip", 125, 120)
    B.place_footprint(board, "Connector_PinHeader_1.27mm:PinHeader_1x20_P1.27mm_Vertical", "J1", "conn", 108, 108)
    fp = load(board).FindFootprintByReference("U1")
    ring = _ring(fp.Pads())
    left = sorted((p for p in fp.Pads() if ring[p.GetNumber()] < 3 and p.GetPosition().x < fp.GetPosition().x),
                  key=lambda p: (p.GetPosition().x, p.GetPosition().y))[:33:2]
    for k, p in enumerate(left):
        R.assign_net(board, f"N{k}", [f"U1.{p.GetNumber()}", f"J1.{k + 1}"])
    route_board(board, plan={"global": {"time_budget_s": 5}})
    by_row = [{seen.get(f"U1.{p.GetNumber()}") for p in left if ring[p.GetNumber()] == row} for row in range(3)]
    assert by_row == [{"ring"}, {"ring"}, {"via"}], (by_row, seen)
