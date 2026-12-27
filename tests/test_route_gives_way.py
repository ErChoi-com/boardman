"""route_board takes up copper it laid itself when that has walled something in, and lays a crystal's nets before anything.

Why: a flight controller's wide power tracks and ground vias are laid before the signals and stood fixed from then on.
They ran between a crystal and its capacitor and in front of a protection chip's pads, and seven connections could not be
made at all ("no path even with every other connection ripped up"). Taken up and laid again with them, all were.
"""
from __future__ import annotations

import pcbnew

from kicad_mcp import board as B
from kicad_mcp import guided_route as G
from kicad_mcp import routing as R
from kicad_mcp.app import forget, load, pt, save

R0603 = "Resistor_SMD:R_0603_1608Metric"


def _tracks(path):
    return {t.m_Uuid.AsString(): t for t in load(path).GetTracks()}


def _walled_in(board):
    """R1.2 to R2.1 is open, and R1's pads stand inside a ring of net W's track on both layers; W joins R3 and R4."""
    for ref, x, y in (("R1", 120, 120), ("R2", 135, 120), ("R3", 110, 110), ("R4", 110, 130)):
        B.place_footprint(board, R0603, ref, "1k", x, y)
    R.assign_net(board, "S", ["R1.2", "R2.1"])
    R.assign_net(board, "W", ["R3.1", "R4.1"])
    b = load(board)
    net, w = b.FindNet("W"), []
    for lid in (pcbnew.F_Cu, pcbnew.B_Cu):
        ring = [(117, 117), (123, 117), (123, 123), (117, 123)]
        w += [(lid, p, q) for p, q in zip(ring, ring[1:] + ring[:1])]
    a, c = (b.FindFootprintByReference(r).FindPadByNumber("1").GetPosition() for r in ("R3", "R4"))
    w += [(pcbnew.F_Cu, (a.x / 1e6, a.y / 1e6), (117, 117)), (pcbnew.F_Cu, (c.x / 1e6, c.y / 1e6), (117, 123))]
    for lid, p, q in w:
        t = pcbnew.PCB_TRACK(b)
        t.SetStart(pt(*p)), t.SetEnd(pt(*q)), t.SetLayer(lid), t.SetWidth(200000), t.SetNet(net)
        b.Add(t)
    via = pcbnew.PCB_VIA(b)
    via.SetPosition(pt(123, 123)), via.SetWidth(600000), via.SetDrill(300000), via.SetNet(net)
    b.Add(via)
    save(b, board)
    forget(board)


def test_the_runs_own_copper_gives_way_and_older_copper_does_not(board):
    _walled_in(board)
    failed = {"failed": [{"net": "S", "from": "R1.2", "to": "R2.1", "where": [121, 120]}], "unrouted_after": 1, "total": 2}
    mine = set(_tracks(board))
    assert G._open(board) == 1
    out = G._give_way(board, mine, None, None, failed)      # every track was there before the run
    assert out == {} and set(_tracks(board)) == mine, out
    out = G._give_way(board, set(), None, None, failed)
    assert out["unrouted_after"] == 0 and out["routed"] == 2 and out["gave_way"][-1]["open_after"] == 0, out
    assert G._open(board) == 0 and not [v for v in G._drc_json(board)["violations"] if v["severity"] == "error"
                                        and v["type"] in ("clearance", "shorting_items", "tracks_crossing")]


def test_a_round_that_opens_as_much_as_it_closes_is_undone(board, monkeypatch):
    """The search finds nothing the second time: the board is as it was, track by track."""
    from kicad_mcp._copper.pcb.guided import session
    _walled_in(board)
    mine = set(_tracks(board))
    monkeypatch.setattr(session, "route", lambda *a, **kw: {"written": False, "routed": 0, "failed": [], "checkpoint": "x"})
    out = G._give_way(board, set(), None, None, {"failed": [{"from": "R1.2", "to": "R2.1"}], "unrouted_after": 1, "total": 2})
    assert "failed" not in out and all(r["open_after"] >= r["open_before"] for r in out["gave_way"]) and out["gave_way"]
    assert set(_tracks(board)) == mine


def test_a_crystals_nets_go_first_and_nothing_else_with_them(board):
    B.place_footprint(board, "Crystal:Crystal_SMD_3225-4Pin_3.2x2.5mm", "Y1", "16MHz", 120, 120)
    for ref, x, y in (("C1", 115, 120), ("C2", 126, 120), ("R1", 120, 112), ("R2", 120, 128)):
        B.place_footprint(board, R0603, ref, "x", x, y)
    R.assign_net(board, "XI", ["Y1.1", "C1.1"])
    R.assign_net(board, "XO", ["Y1.3", "C2.1"])
    R.assign_net(board, "RAIL", ["R1.1", "R2.1"])
    R.assign_net(board, "GND", ["Y1.2", "Y1.4", "C1.2", "C2.2"])
    assert G._crystals_first(board, None, None)["closed"] == 2
    assert {t.GetNetname() for t in load(board).GetTracks()} == {"XI", "XO"}
    assert G._crystals_first(board, None, ["RAIL"]) == {}
