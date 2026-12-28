"""Each surface-mount ground pad has its own short way down to a ground pour on the other side.

Why: pads of a poured net used to be strung together by thin tracks, up to 36 mm of them before the first via, so a
chip's ground had the resistance and inductance of that track. route_board now gives each such pad a via first. These
tests fail if a pad goes without, if a via lands where DRC objects, if vias are added where the pour already reaches
the pad on its own layer, or if a run that breaks half way leaves the board changed.
"""
from __future__ import annotations

import math
from pathlib import Path

import pcbnew

from kicad_mcp.pcb import board as B, routing as R
from kicad_mcp.app import forget, load, save
from kicad_mcp.checks.cli_tools import run_drc
from kicad_mcp.pcb.guided_route import route_board
from kicad_mcp.pcb.pour_vias import add_pad_vias, cooling, drop_needless

PLAN = {"global": {"time_budget_s": 20}}
NEAR = 1.5      # mm from a pad's edge to its via, at most


def _parts(brd: str, pour: str = "B.Cu") -> None:
    """A chip with an exposed pad, a fine-pitch chip and four resistors in two rows, all with ground pads, two signals."""
    for ref, x, y in (("R1", 105, 105), ("R2", 143, 105), ("R3", 105, 133), ("R4", 143, 133)):
        B.place_footprint(brd, "Resistor_SMD:R_0603_1608Metric", ref, "1k", x, y)
    B.place_footprint(brd, "Package_SO:HTSSOP-16-1EP_4.4x5mm_P0.65mm_EP3.4x5mm", "U1", "x", 117, 119)
    B.place_footprint(brd, "Package_QFP:LQFP-48_7x7mm_P0.5mm", "U2", "y", 133, 119)
    R.assign_net(brd, "GND", ["R1.2", "R2.2", "R3.1", "R4.1", "U1.8", "U1.17", "U2.8", "U2.23", "U2.35", "U2.47"])
    R.assign_net(brd, "A", ["R1.1", "U1.1", "U2.1"])
    R.assign_net(brd, "B", ["R4.2", "U1.9", "U2.24"])
    R.add_zone(brd, "GND", layer=pour, fill=True)


def _ground(brd: str):
    b = load(brd)
    pads = [p for f in b.GetFootprints() for p in f.Pads() if p.GetNetname() == "GND" and p.GetNumber()]
    vias = [t for t in b.GetTracks() if t.Type() == pcbnew.PCB_VIA_T and t.GetNetname() == "GND"]
    return pads, vias


def _gap(pad, via) -> float:
    box, at = pad.GetBoundingBox(), via.GetPosition()
    dx = max(box.GetLeft() - at.x, 0, at.x - box.GetRight())
    dy = max(box.GetTop() - at.y, 0, at.y - box.GetBottom())
    return math.hypot(dx, dy) / 1e6


def test_every_ground_pad_gets_a_via_beside_it(board):
    """All joined, DRC clean, a via within NEAR of each pad, and hardly any ground track left."""
    _parts(board)
    r = route_board(board, plan=PLAN)
    assert r["failed"] == [] and r["pour_vias"]["pads_joined"], r.get("pour_vias")      # (the chip's exposed pad had its vias before)
    pads, vias = _ground(board)
    far = [(p.GetParentFootprint().GetReference(), p.GetNumber()) for p in pads if min(_gap(p, v) for v in vias) > NEAR]
    assert not far, far
    d = run_drc(board, refill_zones=True)
    assert d["unconnected"] == 0 and not [v for v in d["details"] if v["severity"] == "error"], d["details"][:5]
    forget(board)
    track = sum(t.GetLength() for t in load(board).GetTracks()
                if t.GetNetname() == "GND" and t.Type() != pcbnew.PCB_VIA_T) / 1e6
    assert track < 2.0 * len(pads), track


def test_an_exposed_pad_is_joined_by_vias_inside_it(board):
    """The pad under the chip carries its heat down: several vias, none of them outside the pad."""
    _parts(board)
    route_board(board, plan=PLAN)
    pads, vias = _ground(board)
    ep = next(p for p in pads if p.GetParentFootprint().GetReference() == "U1" and p.GetNumber() == "17")
    inside = {v.m_Uuid.AsString() for v in vias if ep.HitTest(v.GetPosition())}
    assert len(inside) >= 4 and cooling(load(board), {"GND"}) == inside         # (what a crowded board's clean-up leaves alone)


def test_no_via_where_the_pour_is_on_the_pads_own_layer(board):
    """A pour on the top reaches the pads itself: nothing to add."""
    _parts(board, pour="F.Cu")
    route_board(board, plan=PLAN, nets=["A", "B"])
    assert _ground(board)[1] == []


def test_vias_can_be_turned_off(board):
    _parts(board)
    r = route_board(board, plan=PLAN, pour_vias=False, nets=["A"])
    assert "pour_vias" not in r and _ground(board)[1] == []


def test_a_run_that_breaks_leaves_the_board_as_it_was(board, monkeypatch):
    """A router that stops with half its copper written: the board is what it was before the call."""
    from kicad_mcp._copper.pcb.guided import session
    _parts(board)
    before = Path(board).read_bytes()

    def broken(*a, **kw):
        R.add_via(board, 125, 110, "GND")
        raise RuntimeError("the router went away")
    monkeypatch.setattr(session, "route", broken)
    try:
        route_board(board, plan=PLAN)
    except RuntimeError as e:
        assert "went away" in str(e)
    else:
        raise AssertionError("no error")
    assert Path(board).read_bytes() == before


def test_a_pad_at_the_board_edge_gets_its_via_on_the_inner_side(board):
    """The nearest spot is outside, or on the edge: the via goes where the fab can drill it."""
    for i, (x, y, rot) in enumerate(((101.6, 110, 180), (148.4, 110, 0), (125, 101.6, 90), (125, 138.4, 270))):
        B.place_footprint(board, "Resistor_SMD:R_0603_1608Metric", f"R{i + 1}", "1k", x, y, rotation_deg=rot)
        R.assign_net(board, "GND", [f"R{i + 1}.2"])
        R.assign_net(board, f"S{i}", [f"R{i + 1}.1"])
    R.add_zone(board, "GND", layer="B.Cu", fill=True)
    route_board(board, plan=PLAN)
    pads, vias = _ground(board)
    assert len(vias) >= 4 and all(min(_gap(p, v) for v in vias) < NEAR for p in pads)
    for v in vias:
        x, y, r = v.GetPosition().x / 1e6, v.GetPosition().y / 1e6, v.GetWidth(pcbnew.F_Cu) / 2e6
        assert min(x - 100, 150 - x, y - 100, 140 - y) - r > 0.19, (x, y)


def test_an_inner_plane_stays_whole_between_the_vias_of_a_fine_chip(board):
    """Mistake caught: a pour's 0.3 mm of clearance, meant for an outer layer, cut the ground plane under a chip of 0.8 mm
    pitch into islands: its ground vias reached no ground there. An outer pour keeps its 0.3 mm."""
    R.set_copper_layers(board, 4)
    b = load(board)
    cls = b.GetDesignSettings().m_NetSettings.GetDefaultNetclass()
    cls.SetClearance(pcbnew.FromMM(0.12)); cls.SetTrackWidth(pcbnew.FromMM(0.13))
    b.Save(board)
    forget(board)
    for i in range(6):
        for j in range(6):
            R.add_via(board, 120 + 0.8 * i, 110 + 0.8 * j, "GND" if i in (2, 3) and j in (2, 3) else f"S{i}{j}", 0.45, 0.2)
    made = {n: R.add_zone(board, "GND", layer=n, fill=n == "B.Cu") for n in ("In1.Cu", "B.Cu")}
    assert (made["In1.Cu"]["clearance_mm"], made["B.Cu"]["clearance_mm"]) == (0.12, 0.3), made
    zone = next(z for z in load(board).Zones() if z.IsOnLayer(pcbnew.In1_Cu))
    assert zone.GetFilledPolysList(pcbnew.In1_Cu).Contains(pcbnew.VECTOR2I_MM(120 + 0.8 * 2.5, 110 + 0.8 * 0.5)), "cut to pieces"


def test_a_large_pad_keeps_as_many_vias_as_its_size_asks_for(board):
    """A battery's solder pad takes the whole board's current. One via joins it as far as KiCad is concerned, so the
    others were taken away again as needless and 1.8 A went through one 0.2 mm hole."""
    B.place_footprint(board, "TestPoint:TestPoint_Pad_3.0x3.0mm", "TP1", "GND", 110, 115)
    B.place_footprint(board, "Resistor_SMD:R_0603_1608Metric", "R1", "1k", 135, 115)
    R.assign_net(board, "GND", ["TP1.1", "R1.2"])
    R.add_zone(board, "GND", layer="B.Cu", fill=True)
    route_board(board, plan=PLAN)
    pads, vias = _ground(board)
    near = {p.GetParentFootprint().GetReference(): sum(_gap(p, v) < NEAR for v in vias) for p in pads}
    assert near == {"TP1": 3, "R1": 1}


def test_stitching_twice_puts_no_hole_on_a_hole(board):
    from kicad_mcp.pcb import routing as R
    from kicad_mcp.pcb.board import set_board_outline
    from kicad_mcp.pcb.pcb_extra import add_stitching_vias
    set_board_outline(board, 100, 100, 30, 20)
    for layer in ("F.Cu", "B.Cu"):
        R.add_zone(board, "GND", layer=layer)
    assert add_stitching_vias(board, "GND", pitch_mm=4)["vias_added"] > 10
    assert add_stitching_vias(board, "GND", pitch_mm=4)["vias_added"] == 0


def test_a_chips_thermal_vias_join_the_plane_solidly(board):
    """Thermal vias stood on four thin spokes in the planes, which holds back the heat they are there for. A plug's pin of the same
    net keeps its spokes: somebody has to solder it."""
    B.place_footprint(board, "Package_SO:HTSSOP-16-1EP_4.4x5mm_P0.65mm_EP3.4x5mm_Mask2.46x2.31mm_ThermalVias", "U1", "x", 117, 119)
    B.place_footprint(board, "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical", "J1", "p", 135, 119)
    R.assign_net(board, "GND", ["U1.17", "J1.1"])
    b = load(board)
    for p in b.FindFootprintByReference("U1").Pads():
        if p.GetNumber() == "17":
            p.SetNet(b.FindNet("GND"))
    save(b, board)
    forget(board)
    R.add_zone(board, "GND", layer="B.Cu")
    b = load(board)
    kinds = lambda ref: {p.GetLocalZoneConnection() for p in b.FindFootprintByReference(ref).Pads()        # noqa: E731
                         if p.GetNetname() == "GND" and p.GetAttribute() == pcbnew.PAD_ATTRIB_PTH}
    assert kinds("U1") == {pcbnew.ZONE_CONNECTION_FULL} and kinds("J1") == {pcbnew.ZONE_CONNECTION_INHERITED}


def test_an_exposed_pad_whose_grid_is_taken_gets_its_vias_beside_it(board):
    """Tracks on another layer ran under the middle of each row of the fixed grid of vias, and the chip was left with one via at the
    end of a thin track. There is room beside the tracks."""
    from kicad_mcp.pcb.pour_vias import add_pad_vias
    B.place_footprint(board, "Package_DFN_QFN:QFN-24-1EP_4x4mm_P0.5mm_EP2.6x2.6mm", "U1", "x", 120, 119)
    R.assign_net(board, "GND", ["U1.25"])
    R.assign_net(board, "A", ["U1.1"])
    R.add_zone(board, "GND", layer="B.Cu")
    for dy in (-0.6, 0.6):
        R.add_track(board, [[116, 119 + dy], [124, 119 + dy]], layer="B.Cu", width_mm=0.15, net="A")
    R.fill_zones(board)
    assert add_pad_vias(board, {"GND"})["no_room"] == []
    pads, vias = _ground(board)
    assert sum(1 for v in vias if pads[0].HitTest(v.GetPosition())) >= 2
    forget(board)
    n = len(vias)
    add_pad_vias(board, {"GND"})
    assert len(_ground(board)[1]) == n


def test_a_via_too_many_does_not_cost_an_exposed_pad_the_others(board):
    """The clean-up kept the vias of a pad only up to the number it is to have: with a tenth in it, all but one went."""
    _parts(board)
    add_pad_vias(board, {"GND"}, exposed=True)
    b = load(board)
    ep = next(p for p in b.FindFootprintByReference("U1").Pads() if p.GetNumber() == "17")
    v = pcbnew.PCB_VIA(b)
    v.SetPosition(ep.GetPosition() + pcbnew.VECTOR2I(600000, 600000))
    v.SetWidth(450000)
    v.SetDrill(200000)
    v.SetNet(ep.GetNet())
    b.Add(v)
    save(b, board)
    forget(board)
    n = len(cooling(load(board), {"GND"}))
    drop_needless(board, {"GND"}, {t.m_Uuid.AsString() for t in load(board).GetTracks()}, set())
    forget(board)
    assert len(cooling(load(board), {"GND"})) == n - 1 >= 9


def test_the_vias_under_an_exposed_pad_come_before_any_track(board, monkeypatch):
    """A track on another layer can go round the places where a chip's heat goes down; after the tracks, the drone's regulators had four of nine."""
    from kicad_mcp._copper.pcb.guided import session
    _parts(board)
    real, seen = session.route, []

    def cooling() -> int:
        pads, vias = _ground(board)
        ep = next(p for p in pads if p.GetParentFootprint().GetReference() == "U1" and p.GetNumber() == "17")
        return sum(ep.HitTest(v.GetPosition()) for v in vias)
    monkeypatch.setattr(session, "route", lambda *a, **k: (forget(board), seen.append(cooling()), forget(board), real(*a, **k))[-1])
    r = route_board(board, plan=PLAN)
    forget(board)
    assert seen[0] == cooling() >= 9 and r["failed"] == [] and r["routed"] == r["total"], (seen, r["routed"], r["total"])


def test_no_via_in_the_shell_pad_of_a_plug(board, monkeypatch):
    """A ground via stood in the end of a USB-C shell's plated slot, 0.18 mm from the slot itself: KiCad's rule check compares round
    holes only, and the router asked of surface-mount pads alone whether its via comes into one."""
    from kicad_mcp._copper.pcb.v2 import fanout
    seen, finish = {}, fanout._finish

    def watch(ctx, rep, budget, used0):
        seen.update({where: ctx.oracle.via_legal(x, y, 0.45, 0.2, "GND") for where, (x, y) in spots.items()})
        return finish(ctx, rep, budget, used0)
    monkeypatch.setattr(fanout, "_finish", watch)
    B.place_footprint(board, "Connector_USB:USB_C_Receptacle_HRO_TYPE-C-31-M-12", "J1", "usb", 120, 119)
    B.place_footprint(board, "Resistor_SMD:R_0603_1608Metric", "R1", "1k", 135, 119)
    R.assign_net(board, "GND", ["J1.SH", "R1.1"])
    R.assign_net(board, "A", ["J1.A5", "R1.2"])
    p = max((p for p in load(board).FindFootprintByReference("J1").Pads() if p.GetNumber() == "SH"), key=lambda p: p.GetSize(0).y)
    x, y, end = p.GetPosition().x / 1e6, p.GetPosition().y / 1e6, p.GetBoundingBox().GetHeight() / 2e6
    spots = {"in its end": (x, y + end - 0.05), "clear of it": (x, y + end + 0.6)}
    route_board(board)
    assert seen == {"in its end": False, "clear of it": True}
