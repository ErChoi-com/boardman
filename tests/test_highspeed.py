"""A board routed with a differential pair and a length-matched bus comes out connected, DRC-clean,
with the pair coupled at its gap and small skew, and every bus member within the group tolerance.

The pair coupling and serpentine tuning are copper-kicad-mcp's v2 router (vendored); this checks
that route_board's plan reaches it and that net_lengths / add_length_rule measure what KiCad sees.
Routing takes seconds per board, so few seeds.
"""
from __future__ import annotations

from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp.pcb import highspeed as HS
from kicad_mcp.pcb.board import place_footprint, set_board_outline
from kicad_mcp.checks.cli_tools import run_drc
from kicad_mcp.pcb.guided_route import route_board
from kicad_mcp.design.project import create_project
from kicad_mcp.pcb.routing import assign_net

PAIR_FP = "Connector_PinHeader_1.27mm:PinHeader_1x02_P1.27mm_Vertical"
BUS_FP = "Connector_PinHeader_1.27mm:PinHeader_1x04_P1.27mm_Vertical"
BUS = ["D0", "D1", "D2", "D3"]
TOL = 0.5
GAP = 0.2


def _gen_board(rng):
    return {"pair_dy": rng.choice([0, 3, 6]), "bus_rot": rng.choice([0, 90, 270]), "bus_dx": rng.choice([0, 4, 8])}


def test_pair_and_length_group(work):
    n = [0]

    def check(c):
        n[0] += 1
        pr = create_project(str(work / f"b{n[0]}"), "hs")
        pcb = pr["board"]
        set_board_outline(pcb, 100, 100, 60, 45)
        place_footprint(pcb, PAIR_FP, "J1", "USB_A", 108, 108)
        place_footprint(pcb, PAIR_FP, "J2", "USB_B", 148, 108 + c["pair_dy"])
        place_footprint(pcb, BUS_FP, "J3", "BUS_A", 108, 125)
        place_footprint(pcb, BUS_FP, "J4", "BUS_B", 140 + c["bus_dx"], 128, rotation_deg=c["bus_rot"])
        assign_net(pcb, "USB_D+", ["J1.1", "J2.1"])
        assign_net(pcb, "USB_D-", ["J1.2", "J2.2"])
        for i, net in enumerate(BUS):
            assign_net(pcb, net, [f"J3.{i + 1}", f"J4.{i + 1}"])
        HS.add_length_rule(pcb, "BUS_MATCH", BUS, max_skew_mm=TOL)
        r = route_board(pcb, plan={"diff_pairs": [{"p": "USB_D+", "n": "USB_D-", "gap": GAP, "width": 0.2}],
                                   "groups": [{"nets": BUS, "tol": TOL, "name": "BUS"}]})
        assert r.get("routed") == r.get("total"), f"routed {r.get('routed')}/{r.get('total')}: {r.get('failed')}"
        drc = run_drc(pcb, max_items=20)
        errs = [d for d in drc["details"] if d.get("severity") == "error"]
        assert not errs and drc["unconnected"] == 0, f"DRC {[(d['type'], d['description']) for d in errs][:4]}"
        L = HS.net_lengths(pcb)
        pair = next(p for p in L["pairs"] if p["p"] == "USB_D+")
        assert pair["skew_mm"] <= 0.5, f"pair skew {pair}"
        assert pair["coupled_mm"][0] > 0 and pair["gap_mm"] is not None, f"pair not coupled: {pair}"
        lens = [L["nets"][b]["length_mm"] for b in BUS]
        assert max(lens) - min(lens) <= TOL + 0.05, f"bus spread {max(lens) - min(lens):.3f} > {TOL}: {lens}"

    P.for_all(_gen_board, check, seeds=range(3))


def test_length_rule_refuses_hostile_input(board):
    bad = [dict(name="", nets=["A"], max_mm=1), dict(name="ok", nets=[], max_mm=1), dict(name="ok", nets=["A"]),
           dict(name="ok", nets=["it's"], max_mm=1), dict(name="o k", nets=["A"], max_mm=1),
           dict(name="ok", nets=["A"], max_mm=-5), dict(name="ok", nets=["A"], max_skew_mm=1e9)]
    P.never_crashes(lambda kw: HS.add_length_rule(board, **kw), lambda rng: rng.choice(bad),
                    allowed=(ValueError,), seeds=range(20))
