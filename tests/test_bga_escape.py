"""How the balls of a BGA leave it. The two outer rows go out on the top, the second between the balls of the first, so
the way out for the balls further in stays open."""
from __future__ import annotations

from kicad_mcp.pcb import board as B, routing as R, rules
from kicad_mcp._copper.pcb.v2 import power
from kicad_mcp.app import forget, load
from kicad_mcp.pcb.guided_route import route_board

BGA = "Package_BGA:BGA-121_9.0x9.0mm_Layout11x11_P0.8mm_Ball0.4mm_Pad0.35mm_NSMD"


def _ring(pads):
    """{pad number: how many rows in from the edge}"""
    xs = sorted({round(p.GetPosition().x / 1e6, 2) for p in pads})
    ys = sorted({round(p.GetPosition().y / 1e6, 2) for p in pads})
    return {p.GetNumber(): min(f(round(v / 1e6, 2)) for v, s in ((p.GetPosition().x, xs), (p.GetPosition().y, ys))
                               for f in (s.index, lambda a, s=s: len(s) - 1 - s.index(a))) for p in pads}


def test_the_outer_two_rows_hardly_need_a_via(board):
    """All 17 connections are made, and those from the outer rows leave the chip on the top, but for two at most that cross another."""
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
    out = route_board(board, plan={"global": {"time_budget_s": 20}})
    forget(board)
    b = load(board)
    row = {f"N{k}": ring[p.GetNumber()] for k, p in enumerate(left)}
    under = b.FindFootprintByReference("U1").GetBoundingBox(False)
    vias = [sum(t.GetClass() == "PCB_VIA" and row.get(t.GetNetname()) == r and under.Contains(t.GetPosition()) for t in b.GetTracks()) for r in range(3)]
    assert out["routed"] == out["total"] and sum(vias[:2]) <= 2, (out["routed"], out["total"], vias)


def test_no_ball_gets_a_via_inside_it(board, monkeypatch):
    """The exact check every via is asked of let one stand in a ball of its own net, and a ground ball whose own places were taken got
    its via in the next ground ball. Open, its hole draws the solder of that ball off. Beside a ball, and inside an exposed pad, is fine."""
    seen, run = {}, power.run

    def watch(ctx, budget):
        seen.update({where: ctx.oracle.via_legal(*at, 0.45, 0.2, "GND") for where, at in spots.items()})
        return run(ctx, budget)
    monkeypatch.setattr(power, "run", watch)
    rules.set_design_rules(board, min_clearance_mm=0.09, min_track_width_mm=0.1, min_via_diameter_mm=0.45, min_through_hole_mm=0.2, min_via_annular_width_mm=0.1)
    rules.set_net_class(board, "Default", track_width_mm=0.1, clearance_mm=0.1, via_diameter_mm=0.45, via_drill_mm=0.2)
    B.place_footprint(board, BGA, "U1", "chip", 125, 120)
    B.place_footprint(board, "Package_DFN_QFN:QFN-16-1EP_4x4mm_P0.65mm_EP2.1x2.1mm", "U2", "chip", 140, 120)
    ball = next(p for p in load(board).FindFootprintByReference("U1").Pads() if abs(p.GetPosition().x / 1e6 - 125) < .1 and abs(p.GetPosition().y / 1e6 - 120) < .1)
    R.assign_net(board, "GND", [f"U1.{ball.GetNumber()}", "U2.17", "U2.1"])
    R.assign_net(board, "S", ["U1.A1", "U2.2"])
    spots = {"in the ball": (125, 120), "at its rim": (125.3, 120), "beside it": (125.4, 120.4), "in the exposed pad": (140, 120)}
    route_board(board, plan={"global": {"time_budget_s": 5}})
    assert seen == {"in the ball": False, "at its rim": False, "beside it": True, "in the exposed pad": True}
