"""route_board takes up copper it laid itself when that has walled something in, and lays a crystal's nets before anything.

Why: a flight controller's wide power tracks and ground vias are laid before the signals and stood fixed from then on.
They ran between a crystal and its capacitor and in front of a protection chip's pads, and seven connections could not be
made at all ("no path even with every other connection ripped up"). Taken up and laid again with them, all were.
"""
from __future__ import annotations

from pathlib import Path

import pcbnew

from kicad_mcp.pcb import board as B
from kicad_mcp.pcb import guided_route as G
from kicad_mcp.pcb import routing as R
from conftest import unconnected
from kicad_mcp.app import forget, load, pt, save

R0603 = "Resistor_SMD:R_0603_1608Metric"


def _tracks(path):
    return {t.m_Uuid.AsString(): t for t in load(path).GetTracks()}


def _walled_in(board, dx=3.0, dy=3.0):
    """R1.2 to R2.1 is open, and R1's pads stand inside a ring of net W's track on both layers, dx and dy mm from
    its middle; W joins R3 and R4."""
    for ref, x, y in (("R1", 120, 120), ("R2", 135, 120), ("R3", 110, 110), ("R4", 110, 130)):
        B.place_footprint(board, R0603, ref, "1k", x, y)
    R.assign_net(board, "S", ["R1.2", "R2.1"])
    R.assign_net(board, "W", ["R3.1", "R4.1"])
    b = load(board)
    net, w = b.FindNet("W"), []
    for lid in (pcbnew.F_Cu, pcbnew.B_Cu):
        ring = [(120 - dx, 120 - dy), (120 + dx, 120 - dy), (120 + dx, 120 + dy), (120 - dx, 120 + dy)]
        w += [(lid, p, q) for p, q in zip(ring, ring[1:] + ring[:1])]
    a, c = (b.FindFootprintByReference(r).FindPadByNumber("1").GetPosition() for r in ("R3", "R4"))
    w += [(pcbnew.F_Cu, (a.x / 1e6, a.y / 1e6), (120 - dx, 120 - dy)), (pcbnew.F_Cu, (c.x / 1e6, c.y / 1e6), (120 - dx, 120 + dy))]
    for lid, p, q in w:
        t = pcbnew.PCB_TRACK(b)
        t.SetStart(pt(*p)), t.SetEnd(pt(*q)), t.SetLayer(lid), t.SetWidth(200000), t.SetNet(net)
        b.Add(t)
    via = pcbnew.PCB_VIA(b)
    via.SetPosition(pt(120 + dx, 120 + dy)), via.SetWidth(600000), via.SetDrill(300000), via.SetNet(net)
    b.Add(via)
    save(b, board)
    forget(board)


def test_the_runs_own_copper_gives_way_and_older_copper_does_not(board):
    _walled_in(board)
    failed = {"failed": [{"net": "S", "from": "R1.2", "to": "R2.1", "where": [121, 120]}], "unrouted_after": 1, "total": 2}
    mine = set(_tracks(board))
    assert unconnected(board) == 1
    out = G._give_way(board, mine, None, None, failed)      # every track was there before the run
    assert out == {} and set(_tracks(board)) == mine, out
    out = G._give_way(board, set(), None, None, failed)
    assert out["unrouted_after"] == 0 and out["routed"] == 2 and out["gave_way"][-1]["open_after"] == 0, out
    assert unconnected(board) == 0 and not [v for v in G._drc_json(board)["violations"] if v["severity"] == "error"
                                        and v["type"] in ("clearance", "shorting_items", "tracks_crossing")]


def test_older_copper_that_loses_its_partner_stays_and_only_the_chosen_nets_count(board):
    """A stub from before the run joined only a track that is taken up: it is not cleared away as dangling. With nets=
    given, what other nets leave open neither starts a round nor goes into the count."""
    _walled_in(board)
    b = load(board)
    for ref, x in (("R5", 110), ("R6", 140)):
        B.place_footprint(board, R0603, ref, "1k", x, 137)
    R.assign_net(board, "FAR", ["R5.1", "R6.1"])
    b = load(board)
    stub = pcbnew.PCB_TRACK(b)
    stub.SetStart(pt(123, 119)), stub.SetEnd(pt(125, 119)), stub.SetLayer(pcbnew.F_Cu), stub.SetWidth(300000), stub.SetNet(b.FindNet("W"))
    b.Add(stub)
    old = stub.m_Uuid.AsString()
    save(b, board)
    forget(board)
    assert G._give_way(board, {old}, None, ["W"], {"failed": [], "unrouted_after": 1, "total": 1}) == {}
    out = G._give_way(board, {old}, None, ["S"], {"failed": [{"net": "S", "from": "R1.2", "to": "R2.1"}], "unrouted_after": 1, "total": 1})
    assert out["gave_way"][0]["open_before"] == 1 and out["routed"] == 1 and out["unrouted_after"] == 0, out
    assert old in _tracks(board)


def test_a_pair_is_not_taken_up_by_halves(board):
    """Half a differential pair laid again is a pair no more. Its tracks stay where they are, however near; when one half
    is open itself both go."""
    _walled_in(board)
    plan = {"diff_pairs": [{"p": "W", "n": "X"}]}
    mine = set(_tracks(board))
    failed = {"failed": [{"net": "S", "from": "R1.2", "to": "R2.1"}], "unrouted_after": 1, "total": 2}
    G._give_way(board, set(), plan, None, failed)
    assert set(_tracks(board)) >= mine
    assert G._delicate(load(board), plan) == {"W": {"W"}} and G._delicate(load(board), {"diff_pairs": 5}) == {}
    assert G._delicate(load(board), {"diff_pairs": [{"p": "W", "n": "S"}]}) == {"W": {"W", "S"}, "S": {"W", "S"}}
    out = G._give_way(board, set(), {"diff_pairs": [{"p": "W", "n": "S"}]}, None, failed)
    assert out["gave_way"][0]["taken_up"] == len(mine) and out["unrouted_after"] == 0, out


def test_a_pair_right_at_a_pad_it_walls_in_goes_in_the_second_round(board):
    """A USB pair laid first ran on both sides of its connector's pads and shut in the one beside them; nothing else round
    there mattered. Whole it goes, and is laid again with the rest."""
    _walled_in(board, 1.7, 1.2)
    B.place_footprint(board, R0603, "R5", "1k", 135, 130)
    R.assign_net(board, "X", ["R2.2", "R5.2"])
    b = load(board)
    end = {r: b.FindFootprintByReference(r).FindPadByNumber(n).GetPosition() for r, n in (("R2", "2"), ("R5", "2"))}
    s = b.FindFootprintByReference("R2").FindPadByNumber("1").GetPosition()     # S's stub: for the first round to take up
    for net, p, q in (("X", end["R2"], end["R5"]), ("S", s, pcbnew.VECTOR2I(s.x, s.y - 2000000))):
        t = pcbnew.PCB_TRACK(b)
        t.SetStart(p), t.SetEnd(q), t.SetLayer(pcbnew.F_Cu), t.SetWidth(200000), t.SetNet(b.FindNet(net))
        b.Add(t)
    save(b, board)
    forget(board)
    mine = {i for i, t in _tracks(board).items() if t.GetNetname() in "WX"}
    failed = {"failed": [{"net": "S", "from": "R1.2", "to": "R2.1"}], "unrouted_after": 1, "total": 3}
    out = G._give_way(board, set(), {"diff_pairs": [{"p": "W", "n": "X"}]}, None, failed)
    assert [r["taken_up"] >= len(mine) for r in out["gave_way"] if "moved" not in r] == [False, True] and out["unrouted_after"] == 0, out


def test_a_round_that_opens_as_much_as_it_closes_is_undone(board, monkeypatch):
    """The search finds nothing the second time: the board is as it was, track by track."""
    from kicad_mcp._copper.pcb.guided import session
    _walled_in(board)
    mine = set(_tracks(board))
    monkeypatch.setattr(session, "route", lambda *a, **kw: {"written": False, "routed": 0, "failed": [], "checkpoint": "x"})
    out = G._give_way(board, set(), None, None, {"failed": [{"from": "R1.2", "to": "R2.1"}], "unrouted_after": 1, "total": 2})
    assert "failed" not in out and all(r["open_after"] >= r["open_before"] for r in out["gave_way"])
    assert 1 <= sum("moved" not in r for r in out["gave_way"]) <= 4 and set(_tracks(board)) == mine       # each distance once, with no gain


def test_a_crystals_nets_go_first_and_nothing_else_with_them(board):
    B.place_footprint(board, "Crystal:Crystal_SMD_3225-4Pin_3.2x2.5mm", "Y1", "16MHz", 120, 120)
    for ref, x, y in (("C1", 115, 120), ("C2", 126, 120), ("R1", 120, 112), ("R2", 120, 128)):
        B.place_footprint(board, R0603, ref, "x", x, y)
    R.assign_net(board, "XI", ["Y1.1", "C1.1"])
    R.assign_net(board, "XO", ["Y1.3", "C2.1"])
    R.assign_net(board, "RAIL", ["R1.1", "R2.1"])
    R.assign_net(board, "GND", ["Y1.2", "Y1.4", "C1.2", "C2.2"])
    assert G._delicate_first(board, None, None)["closed"] == 2
    assert {t.GetNetname() for t in load(board).GetTracks()} == {"XI", "XO"}
    assert G._delicate_first(board, None, ["RAIL"]) == {}


def test_a_pair_that_goes_first_leaves_the_pads_beside_it_room_for_a_via(board, monkeypatch):
    """A drone's USB pair went first and ran 0.15 mm past pins of the GPS chip: they had nowhere to put a via, and three nets stayed open whatever
    came after. It goes round them now, where there is a way round."""
    B.place_footprint(board, R0603, "R1", "x", 110, 120, rotation_deg=90)
    B.place_footprint(board, R0603, "R2", "x", 140, 120, rotation_deg=90)
    for k in range(4):
        B.place_footprint(board, R0603, f"C{k}", "x", 119 + 4 * k, 121.2, rotation_deg=90)
        R.assign_net(board, f"S{k}", [f"C{k}.1"])
        R.assign_net(board, f"T{k}", [f"C{k}.2"])
    R.assign_net(board, "DP", ["R1.1", "R2.1"])
    R.assign_net(board, "DN", ["R1.2", "R2.2"])
    plan = {"diff_pairs": [{"p": "DP", "n": "DN", "gap": 0.2, "width": 0.2}]}
    was = Path(board).read_bytes()

    def beside():       # how near the pair comes to another net's pad, mm
        Path(board).write_bytes(was)
        forget(board)
        assert G._delicate_first(board, plan, None)["closed"] == 2
        b = load(board)
        return min(t.GetEffectiveShape(t.GetLayer()).GetClearance(p.GetEffectiveShape(pcbnew.F_Cu)) for t in b.GetTracks() for p in b.GetPads()
                   if p.GetNetname()[:1] in "ST") / 1e6
    of = load(board).GetDesignSettings().m_NetSettings.GetEffectiveNetClass("S0")
    via = (of.GetViaDiameter() + of.GetClearance()) / 1e6
    far = beside()
    monkeypatch.setattr(G, "ASIDE", 1)
    near = beside()
    assert near < via - 0.3 <= far, (near, far)        # (its middle line keeps the whole of it: 0.3 mm from there to a track's edge)


def test_a_clock_line_does_not_shut_in_the_pins_it_passes(board, monkeypatch):
    """A processor's crystal stood round the corner, and its line, which goes first, ran close along the row of pins on the way there: 22 of the 25
    connections an FPGA board ended without were those pins'."""
    B.place_footprint(board, "Package_QFP:LQFP-48_7x7mm_P0.5mm", "U1", "cpu", 125, 120)
    B.place_footprint(board, "Crystal:Crystal_SMD_3225-4Pin_3.2x2.5mm", "Y1", "16MHz", 140, 112)
    R.assign_net(board, "XI", ["U1.13", "Y1.1"])
    R.assign_net(board, "XO", ["U1.14", "Y1.3"])
    row = [str(k) for k in range(15, 37)]
    for k in row:
        R.assign_net(board, f"S{k}", [f"U1.{k}"])
    was = Path(board).read_bytes()

    def shut_in():          # pins with no place for a via straight out of the row, one track's room from the pad
        Path(board).write_bytes(was)
        forget(board)
        assert G._delicate_first(board, None, None)["closed"] == 2
        b = load(board)
        u, tracks = b.FindFootprintByReference("U1"), list(b.GetTracks())
        of = b.GetDesignSettings().m_NetSettings.GetEffectiveNetClass("S15")
        n = 0
        for k in row:
            p = u.FindPadByNumber(k)
            d, out = p.GetPosition() - u.GetPosition(), of.GetViaDiameter() // 2 + of.GetClearance()
            flat = abs(d.x) > abs(d.y)
            size = p.GetBoundingBox()
            at = p.GetPosition() + (pcbnew.VECTOR2I(int((size.GetWidth() // 2 + out) * (1 if d.x > 0 else -1)), 0) if flat else
                                    pcbnew.VECTOR2I(0, int((size.GetHeight() // 2 + out) * (1 if d.y > 0 else -1))))
            n += any(t.HitTest(at, out) for t in tracks)
        return n
    assert shut_in() == 0
    monkeypatch.setattr(G, "ASIDE", 1)
    assert shut_in() >= 3


def test_an_oscillators_supply_is_no_delicate_net_and_a_pair_is(board):
    """The oscillator's footprint has "crystal" kin in its name; its supply runs to many parts and waits its turn."""
    B.place_footprint(board, "Oscillator:Oscillator_SMD_Abracon_ASE-4Pin_3.2x2.5mm", "Y1", "25MHz", 120, 120)
    for k in range(5):
        B.place_footprint(board, R0603, f"R{k}", "x", 105 + 8 * k, 132)
    R.assign_net(board, "+3V3", ["Y1.4", *(f"R{k}.1" for k in range(5))])
    R.assign_net(board, "D+", ["R0.2", "Y1.3"])
    R.assign_net(board, "D-", ["R1.2", "Y1.1"])
    b = load(board)
    assert "+3V3" not in G._delicate(b, None)
    assert G._delicate(b, {"diff_pairs": [{"p": "D+", "n": "D-", "gap": 0.2, "width": 0.2}]}) == {"D+": {"D+", "D-"}, "D-": {"D+", "D-"}}


def _shut(board, layers):
    """R1.2 to R2.1 with a wall of net W between them on each of the layers, over the whole height of the board."""
    b = load(board)
    for ref, x in (("R1", 110), ("R2", 140)):
        B.place_footprint(board, R0603, ref, "1k", x, 120)
    R.assign_net(board, "S", ["R1.2", "R2.1"])
    R.assign_net(board, "W", ["R1.1", "R2.2"])
    b = load(board)
    for name in layers:
        t = pcbnew.PCB_TRACK(b)
        t.SetStart(pt(125, 100.6)), t.SetEnd(pt(125, 139.4)), t.SetLayer(b.GetLayerID(name)), t.SetWidth(300000), t.SetNet(b.FindNet("W"))
        b.Add(t)
    save(b, board)
    forget(board)


def test_a_plane_is_cut_only_when_nothing_else_is_a_way_and_a_supplys_before_grounds(board):
    """Four layers, ground on In1 and +3V3 on In2, both outer layers walled off: the way is across the supply, and the
    answer says so. With one outer layer open neither is touched."""
    b = load(board)
    b.SetCopperLayerCount(4)
    save(b, board)
    forget(board)
    _shut(board, ["F.Cu", "B.Cu"])
    B.place_footprint(board, R0603, "R9", "1k", 110, 135)
    R.assign_net(board, "GND", ["R9.1"])
    R.assign_net(board, "+3V3", ["R9.2"])
    R.add_zone(board, "GND", layer="In1.Cu", fill=False)
    R.add_zone(board, "+3V3", layer="In2.Cu", fill=True)
    with open(board, "rb") as f:
        was = f.read()
    r = G.route_board(board, nets=["S"], plan={"global": {"time_budget_s": 10}})
    assert not r["failed"] and list(r["crosses_planes"]) == ["In2.Cu"], r
    assert list(r["crosses_planes"]["In2.Cu"]) == ["S"] and r["checkpoint"]
    assert r["crosses_planes"]["In2.Cu"]["S"] < 5           # under the wall and up again, not the whole way
    assert r["percent"] == 100 and r["added"]["tracks"] >= 3 and r["nets"]["S"][0] > 25 and "[S]" not in str(r["drc"]), r
    with open(board, "wb") as f:
        f.write(was)
    forget(board)
    b = load(board)
    b.Delete(next(t for t in b.GetTracks() if t.GetLayer() == pcbnew.B_Cu))
    save(b, board)
    forget(board)
    r = G.route_board(board, nets=["S"], plan={"global": {"time_budget_s": 10}})
    assert not r["failed"] and "crosses_planes" not in r, r


def test_the_runs_copper_gives_way_again_with_the_supplys_layer_open_before_ground_is_cut(board):
    """The run's own ring stands on the supply's layer too, so opening that layer is not enough by itself: the ring is
    taken up, and ground stays whole. (A flight controller stopped five connections short for want of this.)"""
    b = load(board)
    b.SetCopperLayerCount(4)
    save(b, board)
    forget(board)
    _walled_in(board)
    b = load(board)
    for t in [t for t in b.GetTracks() if t.GetLayer() == pcbnew.B_Cu and t.Type() != pcbnew.PCB_VIA_T]:
        t2 = pcbnew.PCB_TRACK(b)
        t2.SetStart(t.GetStart()), t2.SetEnd(t.GetEnd()), t2.SetLayer(b.GetLayerID("In2.Cu"))
        t2.SetWidth(t.GetWidth()), t2.SetNet(t.GetNet())
        b.Add(t2)
    save(b, board)
    forget(board)
    B.place_footprint(board, R0603, "R9", "1k", 110, 145)
    R.assign_net(board, "GND", ["R9.1"])
    R.assign_net(board, "+3V3", ["R9.2"])
    R.add_zone(board, "GND", layer="In1.Cu", fill=False)
    R.add_zone(board, "+3V3", layer="In2.Cu", fill=True)
    failed = {"failed": [{"net": "S", "from": "R1.2", "to": "R2.1", "where": [121, 120]}], "unrouted_after": 1, "total": 2}
    out = G._across_planes(board, set(), {"global": {"time_budget_s": 10}}, ["S", "W"], failed)
    assert out["unrouted_after"] == 0 and out["gave_way"][-1]["open_after"] == 0, out
    assert "In1.Cu" not in G._crossings(board, set()) and unconnected(board) == 0


def test_a_run_that_routes_nothing_writes_nothing(board):
    """Walled off on every layer: the answer says nothing was written and there is no snapshot, so the file must be the
    same (looking for what is open fills the pours, which was saved)."""
    b = load(board)
    b.SetCopperLayerCount(4)
    save(b, board)
    forget(board)
    _shut(board, ["F.Cu", "B.Cu", "In1.Cu", "In2.Cu"])
    B.place_footprint(board, R0603, "R9", "1k", 110, 135)
    R.assign_net(board, "GND", ["R9.1"])
    R.add_zone(board, "GND", layer="In1.Cu", fill=False)
    with open(board, "rb") as f:
        was = f.read()
    r = G.route_board(board, nets=["S"], plan={"global": {"time_budget_s": 5}})
    with open(board, "rb") as f:
        assert r["failed"] and not r["written"] and f.read() == was, r


def test_a_routed_board_is_gone_on_from_with_its_copper_movable(board):
    """ripup='move': a net walled in by older copper gets out, the one that stood in its way is laid another way, and a board that has
    nothing to gain, or a pair's and a locked track, stays as it is. (An FPGA board: from 5 open to 1 in 90 s where new runs ended at 5 to 7.)"""
    _walled_in(board)
    plan = {"global": {"time_budget_s": 10}}
    out = G.route_board(board, plan=plan)
    assert unconnected(board) == 1 and "gave_way" not in out, out
    b = load(board)
    for t in b.GetTracks():
        t.SetLocked(True)
    save(b, board), forget(board)
    G.route_board(board, ripup="move", plan=plan)
    assert unconnected(board) == 1
    b = load(board)
    for t in b.GetTracks():
        t.SetLocked(False)
    save(b, board), forget(board)
    out = G.route_board(board, ripup="move", plan=plan)
    assert out["written"] and unconnected(board) == 0 and {t.GetNetname() for t in load(board).GetTracks()} == {"S", "W"}, out
    done = {(t.GetStart().x, t.GetStart().y, t.GetEnd().x, t.GetEnd().y, t.GetLayer()) for t in load(board).GetTracks()}
    G.route_board(board, ripup="move", plan=plan)
    assert unconnected(board) == 0 and done == {(t.GetStart().x, t.GetStart().y, t.GetEnd().x, t.GetEnd().y, t.GetLayer()) for t in load(board).GetTracks()}


def test_a_supply_pads_via_gives_way_when_a_routed_board_is_gone_on_from(board):
    """S has one way, a lane on the front, and the via of a ground pad beside it stands in the middle. It used to stay there: what was poured
    was left out of what may move, and on an FPGA board seven balls stayed shut in between such vias."""
    from kicad_mcp._copper.pcb.guided import session
    for ref, x, y, turn in (("R1", 120, 118.0, 90), ("R2", 108, 120, 0), ("R3", 132, 120, 0)):
        B.place_footprint(board, R0603, ref, "1k", x, y, rotation_deg=turn)
    at = {f.GetReference(): {p.GetNumber(): p.GetPosition() for p in f.Pads()} for f in load(board).GetFootprints()}
    near = "1" if at["R1"]["1"].y > at["R1"]["2"].y else "2"
    R.assign_net(board, "S", ["R2.2", "R3.1"])
    R.assign_net(board, "GND", [f"R1.{near}", "R2.1"])
    R.add_zone(board, "GND", layer="B.Cu", fill=False)
    b, pad = load(board), at["R1"][near]
    y = pad.y / 1e6
    for lid, corners in ((pcbnew.F_Cu, [(112, 99), (128, 99), (128, 119.6), (122.4, 119.6), (122.4, y - 0.7), (117.6, y - 0.7), (117.6, 119.6), (112, 119.6)]),
                         (pcbnew.F_Cu, [(112, 120.4), (128, 120.4), (128, 141), (112, 141)]), (pcbnew.B_Cu, [(112, 99), (128, 99), (128, 141), (112, 141)])):
        z = pcbnew.ZONE(b)
        z.SetIsRuleArea(True), z.SetLayer(lid), z.SetDoNotAllowTracks(True), z.SetDoNotAllowVias(False), z.SetDoNotAllowPads(False)
        z.SetDoNotAllowFootprints(False), z.SetDoNotAllowZoneFills(False)
        z.AddPolygon(pcbnew.VECTOR_VECTOR2I([pt(*c) for c in corners]))
        b.Add(z)
    gnd, stub, via = b.FindNet("GND"), pcbnew.PCB_TRACK(b), pcbnew.PCB_VIA(b)
    stub.SetStart(pad), stub.SetEnd(pcbnew.VECTOR2I(pad.x, pt(0, 120).y)), stub.SetLayer(pcbnew.F_Cu), stub.SetWidth(300000), stub.SetNet(gnd)
    via.SetPosition(pcbnew.VECTOR2I(pad.x, pt(0, 120).y)), via.SetWidth(600000), via.SetDrill(300000), via.SetNet(gnd)
    b.Add(stub), b.Add(via)
    save(b, board), forget(board)
    assert unconnected(board) == 2
    out = session.route(G._pr(board), ripup="move", nets=["S", "GND"], plan={"global": {"time_budget_s": 10}})
    forget(board)
    vias = [t.GetPosition() for t in load(board).GetTracks() if t.Type() == pcbnew.PCB_VIA_T and t.GetNetname() == "GND"]
    assert unconnected(board) == 0 and vias and all(abs(v.y - pt(0, 120).y) > 200000 for v in vias), (out["failed"], vias)


def test_a_board_a_few_short_is_laid_afresh_from_another_start_and_the_best_stands(board):
    """Of four runs of a drone, with the search's allowance a few per cent apart, two ended one and two connections short, after twelve minutes of taking
    up what stood round them. Another start got there in three."""
    _walled_in(board)
    b = load(board)
    had, asked, shut = {t.m_Uuid.AsString() for t in b.GetTracks()}, [], Path(board).read_bytes()
    for t in [t for t in b.GetTracks() if t.GetLayer() == pcbnew.B_Cu]:
        b.Delete(t)
    save(b, board), forget(board)
    G.route_board(board, nets=["S"], plan={"global": {"time_budget_s": 5}})
    whole = Path(board).read_bytes()
    Path(board).write_bytes(shut)

    def afresh(start):
        asked.append(start)
        Path(board).write_bytes(whole if start == 2 else shut)
        forget(board)
        return {"written": True, "failed": []}
    forget(board)
    failed = {"failed": [{"net": "S", "from": "R1.2", "to": "R2.1", "where": [121, 120]}], "unrouted_after": 1, "total": 2}
    assert G._give_way(board, had, None, None, failed, afresh=afresh) == {} and not asked        # one of two connections is not a few
    out = G._give_way(board, had, None, None, {**failed, "total": 100}, afresh=afresh)
    assert asked == [1, 2] and out["unrouted_after"] == 0 and unconnected(board) == 0, out
    assert [g["open_after"] for g in out["gave_way"] if "start" in g] == [1, 0]


def test_every_distance_is_tried_before_it_stops(board, monkeypatch):
    """The search used to end once as much work as the run itself had gained nothing: one round, on a full board. An interface card kept three
    connections open that way. Then it ended after two rounds: a USB hub's last ground pin and one of a rover's two came with the ones after."""
    from kicad_mcp._copper.pcb.guided import session
    _walled_in(board)
    ways = []
    monkeypatch.setattr(session, "route", lambda pr, ripup, **_: ways.append(ripup) or {"written": False, "failed": [], "passes": [{"work": 10**12}]})
    failed = {"failed": [{"net": "S", "from": "R1.2", "to": "R2.1", "where": [121, 120]}], "unrouted_after": 1, "total": 2, "passes": [{"work": 1}]}
    before = _tracks(board)
    assert "unrouted_after" not in G._give_way(board, set(), None, None, failed)
    assert ways.count("none") == len(G.GIVE_WAY) and _tracks(board) == before


def test_a_supply_that_gives_way_keeps_its_width(board, monkeypatch):
    """Up to three millimetres round an open end was taken up, wide supply tracks with it, and what came back was thin: a
    battery's 1.5 A over 0.13 mm. A net with a stated current may move, but comes back as wide as the plan holds it."""
    _walled_in(board, 1.7, 1.2)
    B.place_footprint(board, R0603, "R5", "1k", 112, 117)
    B.place_footprint(board, R0603, "R6", "1k", 130, 117)
    R.assign_net(board, "P", ["R5.2", "R6.1"])
    b = load(board)
    p, q = (b.FindFootprintByReference(r).FindPadByNumber(n).GetPosition() for r, n in (("R5", "2"), ("R6", "1")))
    t = pcbnew.PCB_TRACK(b)
    t.SetStart(p), t.SetEnd(q), t.SetLayer(pcbnew.F_Cu), t.SetWidth(1000000), t.SetNet(b.FindNet("P"))
    b.Add(t)
    uid = t.m_Uuid.AsString()
    save(b, board)
    forget(board)
    with open(board, "rb") as f:
        was = f.read()
    failed = {"failed": [{"net": "S", "from": "R1.2", "to": "R2.1"}], "unrouted_after": 1, "total": 3}
    for wide in ({"P": {"amps": 2, "width_mm": 1.0}}, None):
        plan = {"global": {"time_budget_s": 10}, "nets": {"P": {"width": 1.0, **({"neck": False, "neck_at_pins": True} if wide else {})}}}
        with open(board, "wb") as f:
            f.write(was)
        forget(board)
        steps, G.GIVE_WAY = G.GIVE_WAY, (3.0 / G._lane(load(board)),)
        try:
            out = G._give_way(board, set(), plan, None, failed, wide)
        finally:
            G.GIVE_WAY = steps
        assert out["unrouted_after"] == 0, out
        thin = [t.GetWidth() for t in load(board).GetTracks() if t.GetNetname() == "P" and t.Type() != pcbnew.PCB_VIA_T and t.GetWidth() < 1000000]
        assert wide is None or not thin, thin
        assert wide or uid not in _tracks(board)
    # and it moves before anything is taken up
    with open(board, "wb") as f:
        f.write(was)
    forget(board)
    from kicad_mcp._copper.pcb.guided import session
    seen, route = [], session.route
    monkeypatch.setattr(session, "route", lambda pr, **k: seen.append(k) or route(pr, **k))
    G._give_way(board, set(), {**plan, "nets": {"P": {"width": 1.0, "neck": False, "neck_at_pins": True}}}, None, failed, {"P": {"amps": 2, "width_mm": 1.0}})
    assert seen[0]["ripup"] == "move" and "P" in seen[0]["nets"]


def test_what_crosses_a_plane_without_need_is_brought_back(board):
    """Laid across the supply while the way outside was shut, and open again since: S goes back to the signal layers."""
    b = load(board)
    b.SetCopperLayerCount(4)
    save(b, board)
    forget(board)
    for ref, x, y in (("R1", 110, 120), ("R2", 140, 120), ("R9", 110, 135)):
        B.place_footprint(board, R0603, ref, "1k", x, y)
    R.assign_net(board, "S", ["R1.2", "R2.1"])
    R.assign_net(board, "GND", ["R9.1"])
    R.assign_net(board, "+3V3", ["R9.2"])
    R.add_zone(board, "GND", layer="In1.Cu", fill=False)
    b = load(board)
    p, q = (b.FindFootprintByReference(r).FindPadByNumber(n).GetPosition() for r, n in (("R1", "2"), ("R2", "1")))
    for at in (p, q):
        v = pcbnew.PCB_VIA(b)
        v.SetPosition(at), v.SetWidth(600000), v.SetDrill(300000), v.SetNet(b.FindNet("S"))
        b.Add(v)
    t = pcbnew.PCB_TRACK(b)
    t.SetStart(p), t.SetEnd(q), t.SetLayer(b.GetLayerID("In2.Cu")), t.SetWidth(200000), t.SetNet(b.FindNet("S"))
    b.Add(t)
    save(b, board)
    forget(board)
    R.add_zone(board, "+3V3", layer="In2.Cu", fill=True)
    given = {"global": {"time_budget_s": 10}}
    whole = G._kept_whole(load(board), given)
    uid = {t.m_Uuid.AsString() for t in load(board).GetTracks()}
    assert G._crossings(board, set()) and not G._back_from_planes(board, uid, whole, given, None, {})     # copper from before the run
    assert G._back_from_planes(board, set(), whole, given, None, {}) and unconnected(board) == 0
    assert not G._crossings(board, set())


def test_what_can_come_back_from_a_plane_does_though_another_net_cannot(board):
    """S and T cross the supply's plane, and T's pad stands in a ring of older copper on both outsides: all or nothing left both
    there. S comes back, T stays, and nothing is open."""
    b = load(board)
    b.SetCopperLayerCount(4)
    save(b, board)
    forget(board)
    for ref, x, y in (("R1", 110, 120), ("R2", 140, 120), ("R3", 110, 128), ("R4", 140, 128), ("R9", 110, 140)):
        B.place_footprint(board, R0603, ref, "1k", x, y)
    for net, pads in (("S", ["R1.2", "R2.1"]), ("T", ["R3.2", "R4.1"]), ("GND", ["R9.1"]), ("+3V3", ["R9.2"]), ("W", ["R3.1"])):
        R.assign_net(board, net, pads)
    ring = [[107, 125], [113, 125], [113, 131], [107, 131], [107, 125]]
    for layer in ("F.Cu", "B.Cu"):
        R.add_track(board, ring, layer=layer, width_mm=0.2, net="W")
    R.add_track(board, [[108, 128], [107, 128]], width_mm=0.2, net="W")
    R.add_via(board, 107, 125, net="W")
    old = {t.m_Uuid.AsString() for t in load(board).GetTracks()}
    R.add_zone(board, "GND", layer="In1.Cu", fill=False)
    b = load(board)
    for net, one, two in (("S", "R1", "R2"), ("T", "R3", "R4")):
        p, q = (b.FindFootprintByReference(r).FindPadByNumber(n).GetPosition() for r, n in ((one, "2"), (two, "1")))
        for at in (p, q):
            v = pcbnew.PCB_VIA(b)
            v.SetPosition(at), v.SetWidth(600000), v.SetDrill(300000), v.SetNet(b.FindNet(net))
            b.Add(v)
        t = pcbnew.PCB_TRACK(b)
        t.SetStart(p), t.SetEnd(q), t.SetLayer(b.GetLayerID("In2.Cu")), t.SetWidth(200000), t.SetNet(b.FindNet(net))
        b.Add(t)
    save(b, board)
    forget(board)
    R.add_zone(board, "+3V3", layer="In2.Cu", fill=True)
    given = {"global": {"time_budget_s": 10}}
    was = unconnected(board)
    assert set(G._crossings(board, old)["In2.Cu"]) == {"S", "T"}
    assert G._back_from_planes(board, old, G._kept_whole(load(board), given), given, None, {})
    assert set(G._crossings(board, old)["In2.Cu"]) == {"T"} and unconnected(board) <= was


def test_no_track_goes_under_a_screws_head(board):
    """A track passed an M3 hole at 0.3 mm, under the screw's head: it goes round the hole's courtyard now, on both outsides. A
    region of the plan that covers the hole says itself what may be there."""
    B.place_footprint(board, "MountingHole:MountingHole_3.2mm_M3", "H1", "M3", 120, 120)
    for ref, x in (("R1", 112), ("R2", 128)):
        B.place_footprint(board, R0603, ref, "1k", x, 122)
    R.assign_net(board, "S", ["R1.2", "R2.1"])

    def nearest():
        c = pcbnew.SHAPE_CIRCLE(pt(120, 120), 1)
        return min(t.GetEffectiveShape(t.GetLayer()).GetClearance(c) for t in load(board).GetTracks()) / 1e6
    own = {"regions": [{"rect": [116, 116, 124, 124], "cost": 1.0}]}
    before = Path(board).read_bytes()
    out = G.route_board(board, plan=own)
    assert out["routed"] == 1 and nearest() < 2.5, nearest()
    Path(board).write_bytes(before)
    forget(board)
    out = G.route_board(board)
    assert out["routed"] == 1 and nearest() > 3.2, (nearest(), out["failed"])


def test_a_bus_line_not_whole_yet_is_open_and_no_error_besides(board):
    """The line that is still open is shorter than the rest of its bus, which KiCad's rule for the bus calls an error: a round that left one
    connection open in place of three was taken back for it."""
    from kicad_mcp.pcb import highspeed
    for ref, x in (("R1", 110), ("R2", 140)):
        for k in range(2):
            B.place_footprint(board, R0603, f"{ref}{k}", "1k", x, 115 + 6 * k)
    for k in range(2):
        R.assign_net(board, f"D{k}", [f"R1{k}.2", f"R2{k}.1"])
    highspeed.add_length_rule(board, "bus", ["D0", "D1"], max_mm=60, max_skew_mm=5)
    at = lambda r, n: [c / 1e6 for c in load(board).FindFootprintByReference(r).FindPadByNumber(n).GetPosition()]  # noqa: E731
    R.add_track(board, [at("R10", "2"), at("R20", "1")], width_mm=0.2, net="D0")
    said = [v["type"] for v in G._drc_json(board)["violations"] if v["severity"] == "error"]
    assert "skew_out_of_range" in said, said
    opens, errors = G._look(board, None, {})
    assert len(opens) == 1 and errors == len(said) - said.count("skew_out_of_range"), (opens, errors, said)


def test_a_track_that_goes_round_half_the_board_is_named(board):
    """One connection routed on a finished board, a track of the user's between its ends: it went all the way round, and the answer said 100 %."""
    for ref, x in (("R1", 110), ("R2", 120), ("R3", 125), ("R4", 135)):
        B.place_footprint(board, R0603, ref, "1k", x, 120)
    for net, pads in (("S", ["R1.2", "R2.1"]), ("T", ["R3.2", "R4.1"]), ("W", ["R1.1"])):
        R.assign_net(board, net, pads)
    bb = load(board).GetBoardEdgesBoundingBox()
    R.add_track(board, [[115, bb.GetTop() / 1e6 + 0.6], [115, bb.GetBottom() / 1e6 - 3]], width_mm=0.3, net="W")
    out = G.route_board(board, nets=["S", "T"], plan={"global": {"time_budget_s": 10, "layers": ["F.Cu"]}})
    assert not out["failed"] and [x["net"] for x in out["long_way_round"]] == ["S"], out
    assert out["long_way_round"][0]["track_mm"] > 35 and out["long_way_round"][0]["direct_mm"] < 10, out["long_way_round"]
