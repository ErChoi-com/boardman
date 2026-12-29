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
from quality import properties as P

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


def test_the_track_out_of_a_pad_stays_when_the_next_one_only_grazes_it(board):
    """A fine-pitch pin with a thin track out of it, then a wide one to the via, whose round end laps the pad by 25 um.
    Mistake caught: the thin track dropped as needless, and an STM32's supply pin left hanging on that sliver
    (examples/NodeX-F407, U1.50). A second way to the pour, needless as a whole, still goes."""
    from kicad_mcp.pcb.pour_vias import drop_needless
    B.place_footprint(board, "Package_QFP:LQFP-48_7x7mm_P0.5mm", "U2", "y", 133, 119)
    R.assign_net(board, "GND", ["U2.8"])
    R.add_zone(board, "GND", layer="B.Cu", fill=True)
    pad = next(p for p in load(board).FindFootprintByReference("U2").Pads() if p.GetNumber() == "8")
    x, y = pad.GetPosition().x / 1e6, pad.GetPosition().y / 1e6
    mid, end = (x - 0.325, y + 0.325), (x - 1.2, y + 0.325)
    neck = R.add_track(board, [[x, y], list(mid)], net="GND", layer="F.Cu", width_mm=0.25)
    R.add_track(board, [list(mid), list(end)], net="GND", layer="F.Cu", width_mm=0.4)
    R.add_via(board, *end, net="GND")
    spare = [[x, y], [x + 1.2, y], [x + 2.4, y]]
    R.add_track(board, spare, net="GND", layer="F.Cu", width_mm=0.25)
    R.add_via(board, *spare[-1], net="GND")
    R.fill_zones(board)
    forget(board)
    drop_needless(board, {"GND"}, {t.m_Uuid.AsString() for t in load(board).GetTracks()}, set())
    forget(board)
    left = [(t.GetWidth(), t.HitTest(pad.GetPosition())) for t in load(board).GetTracks() if t.Type() != pcbnew.PCB_VIA_T]
    assert sorted(left) == [(250000, True), (400000, False)], (left, neck)


def test_the_last_piece_to_a_via_stays_when_the_one_before_only_grazes_it(board):
    """The same at the other end: a thin track whose round end laps the via by 50 um, and a wider piece to its middle.
    Mistake caught: that piece dropped, and check_copper alone said that the pin hangs on nothing (NodeX, U1.28)."""
    from kicad_mcp.pcb.pour_vias import drop_needless
    B.place_footprint(board, "Resistor_SMD:R_0603_1608Metric", "R1", "0", 120, 110)
    B.place_footprint(board, "Connector_PinHeader_2.54mm:PinHeader_1x01_P2.54mm_Vertical", "J1", "pin", 135, 120)
    R.assign_net(board, "GND", ["R1.2", "J1.1"])
    R.add_zone(board, "GND", layer="B.Cu", fill=True)
    R.add_track(board, [[120.825, 110], [122.0, 110]], net="GND", layer="F.Cu", width_mm=0.3)
    R.add_track(board, [[122.0, 110], [122.4, 110]], net="GND", layer="F.Cu", width_mm=0.4)
    R.add_via(board, 122.4, 110, net="GND", size_mm=0.6, drill_mm=0.3)
    R.fill_zones(board)
    forget(board)
    drop_needless(board, {"GND"}, {t.m_Uuid.AsString() for t in load(board).GetTracks()}, set())
    forget(board)
    assert len(list(load(board).GetTracks())) == 3


def test_a_track_between_two_pads_with_their_own_vias_goes_whatever_its_corners(board):
    """Mistake caught: of a spare track in two pieces each one kept because the other goes on from it."""
    from kicad_mcp.pcb.pour_vias import drop_needless
    ways = {}
    for i, corners in enumerate(([], [2], [1, 2], [0.45])):     # the last one's corner lies just outside the pad
        y, (a, z) = 105 + 8 * i, (f"R{2 * i + 1}", f"R{2 * i + 2}")
        for ref, x in ((a, 115), (z, 125)):
            B.place_footprint(board, "Resistor_SMD:R_0603_1608Metric", ref, "0", x, y)
            R.assign_net(board, "GND", [f"{ref}.2"])
            R.add_track(board, [[x + 0.825, y], [x + 0.825, y + 1.5]], net="GND", layer="F.Cu", width_mm=0.25)
            R.add_via(board, x + 0.825, y + 1.5, net="GND")
        had = {t.m_Uuid.AsString() for t in load(board).GetTracks()}
        way = [[115.825, y], *([115.825 + 3 * c, y - (c >= 1)] for c in corners), [125.825, y]]
        R.add_track(board, way, net="GND", layer="F.Cu", width_mm=0.25)
        ways[i] = {t.m_Uuid.AsString() for t in load(board).GetTracks()} - had
    R.add_zone(board, "GND", layer="B.Cu", fill=True)
    forget(board)
    drop_needless(board, {"GND"}, set().union(*ways.values()), set())
    forget(board)
    left = {t.m_Uuid.AsString() for t in load(board).GetTracks()}
    assert [len(w & left) for w in ways.values()] == [0, 0, 0, 0]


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


def test_the_vias_keep_every_rule_the_board_has(board):
    """Vias put beside pads on a board with rules drawn at random, among holes with and without copper and flat pads of
    other nets: judged by KiCad's DRC, before the tool's own look at it takes a wrong one back and leaves the pad without. Each
    via is as large as its net class says and has the ring the rules ask for.
    Catches: a ring counted on one side only, another net's copper too near the via's hole, another net's hole or a hole without copper too near the via, a hole's
    clearance taken for the copper's."""
    from kicad_mcp.pcb import rules as RU
    from kicad_mcp.pcb.pour_vias import add_pad_vias
    B.place_footprint(board, "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", "U1", "x", 125, 120)
    R.assign_net(board, "GND", ["U1.4", "U1.1", "U1.6"])
    R.assign_net(board, "SIG", ["U1.2", "U1.3", "U1.5", "U1.7", "U1.8"])
    R.add_zone(board, "GND", layer="B.Cu", fill=True)
    clean = Path(board).read_bytes()
    placed = [0]

    def gen(rng):
        # half the time wide hole clearances among small rings, so that these and not the copper's decide
        thin = {"clear": 0.1, "hole_clear": 0.5, "ring": 0.05, "h2h": 0.25, "via": rng.choice([0.5, 0.8]), "drill": 0.3, "min_via": 0.45, "min_hole": 0.2}
        kinds = ["TestPoint:TestPoint_Pad_D1.0mm", "via"] if (hard := rng.random() < 0.5) else \
            ["MountingHole:MountingHole_2.2mm_M2", "TestPoint:TestPoint_THTPad_D1.0mm_Drill0.5mm", "TestPoint:TestPoint_Pad_D1.0mm", "via"]
        return {"clear": rng.choice([0.1, 0.2]), "hole_clear": rng.choice([0.2, 0.35, 0.5]), "ring": rng.choice([0.05, 0.15, 0.25]),
                "h2h": rng.choice([0.25, 0.5]), "via": rng.choice([0.5, 0.6]), "drill": rng.choice([0.2, 0.3]),
                "min_via": rng.choice([0.45, 0.7]), "min_hole": rng.choice([0.2, 0.35]), **(thin if hard else {}),
                # both sides of each pad, about where a via beside it would go
                "holes": [(rng.choice(kinds), pad, side * rng.uniform(2.0, 2.8), rng.uniform(-0.5, 0.5)) for pad in (4, 6, 1) for side in (1, -1)]}

    def check(c):
        Path(board).write_bytes(clean)
        forget(board)
        RU.set_design_rules(board, min_clearance_mm=c["clear"], min_track_width_mm=0.1, min_via_diameter_mm=c["min_via"],
                            min_via_annular_width_mm=c["ring"], min_through_hole_mm=c["min_hole"], min_hole_clearance_mm=c["hole_clear"],
                            min_hole_to_hole_mm=c["h2h"])
        RU.set_net_class(board, "Default", clearance_mm=c["clear"], track_width_mm=0.2, via_diameter_mm=c["via"], via_drill_mm=c["drill"])
        at = {p.GetNumber(): p.GetPosition() for p in next(iter(load(board).GetFootprints())).Pads()}
        for i, (fp, pad, dx, dy) in enumerate(c["holes"]):
            if fp == "via":         # a thin ring: the new via's copper comes nearer to this hole than this copper to its hole
                R.add_via(board, at[str(pad)].x / 1e6 + dx * 0.8, at[str(pad)].y / 1e6 + dy, net="SIG", size_mm=0.4, drill_mm=0.3)
                continue
            B.place_footprint(board, fp, f"H{i}", "h", at[str(pad)].x / 1e6 + dx, at[str(pad)].y / 1e6 + dy)
            if "TestPoint" in fp:
                R.assign_net(board, f"T{i}", [f"H{i}.1"])
        before = {t.m_Uuid.AsString() for t in load(board).GetTracks()}
        out = add_pad_vias(board, {"GND"})
        forget(board)
        vias = [t for t in load(board).GetTracks() if t.Type() == pcbnew.PCB_VIA_T and t.m_Uuid.AsString() not in before]
        placed[0] += len(vias)
        assert out["pads"] + len(out["no_room"]) == 3, out
        hole = max(c["drill"], c["min_hole"])
        for v in vias:
            assert v.GetDrillValue() == round(hole * 1e6), v.GetDrillValue()
            assert v.GetWidth(pcbnew.F_Cu) / 1e6 >= max(c["via"], c["min_via"], hole + 2 * c["ring"]) - 1e-6, v.GetWidth(pcbnew.F_Cu)
        errors = [(d["type"], d["description"]) for d in run_drc(board, severity="error", max_items=200)["details"]
                  if {i["uuid"] for i in d["items"]} & out["uuids"]]
        assert not errors, errors
    P.for_all(gen, check, seeds=range(16))
    assert placed[0] >= 18, f"only {placed[0]} vias found room: the test shows little"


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
    from kicad_mcp._copper.pcb.v2 import power
    seen, run = {}, power.run

    def watch(ctx, budget):
        seen.update({where: ctx.oracle.via_legal(x, y, 0.45, 0.2, "GND") for where, (x, y) in spots.items()})
        return run(ctx, budget)
    monkeypatch.setattr(power, "run", watch)
    B.place_footprint(board, "Connector_USB:USB_C_Receptacle_HRO_TYPE-C-31-M-12", "J1", "usb", 120, 119)
    B.place_footprint(board, "Resistor_SMD:R_0603_1608Metric", "R1", "1k", 135, 119)
    R.assign_net(board, "GND", ["J1.SH", "R1.1"])
    R.assign_net(board, "A", ["J1.A5", "R1.2"])
    p = max((p for p in load(board).FindFootprintByReference("J1").Pads() if p.GetNumber() == "SH"), key=lambda p: p.GetSize(0).y)
    x, y, end = p.GetPosition().x / 1e6, p.GetPosition().y / 1e6, p.GetBoundingBox().GetHeight() / 2e6
    spots = {"in its end": (x, y + end - 0.05), "clear of it": (x, y + end + 0.6)}
    route_board(board)
    assert seen == {"in its end": False, "clear of it": True}


def test_a_ground_via_leaves_its_neighbours_a_way_out(board):
    """A plug on the board's edge, ground pads on top and signals between them on the bottom, as a D-sub has: a wide
    via beside each ground pad would close every signal in, so none stands in front of one, and all get wired."""
    from kicad_mcp.app import save
    from kicad_mcp.pcb.rules import set_net_class
    set_net_class(board, "Default", track_width_mm=0.635, clearance_mm=0.254, via_diameter_mm=1.65, via_drill_mm=0.635)
    b = load(board)
    box = b.GetBoardEdgesBoundingBox()
    edge, top = box.GetRight() / 1e6, box.GetCenter().y / 1e6 - 5.5
    names = ["S1", "GND", "S2", "GND", "S3", "GND", "S4", "GND", "S5"]
    for ref, x, step, hole in (("J1", edge - 2.2, 1.385, 0), ("J2", edge - 14, 2.54, 1.0)):
        fp = pcbnew.FOOTPRINT(b)
        fp.SetReference(ref)
        for i, net in enumerate(names if not hole else [n for n in names if n != "GND"] + ["GND"]):
            p = pcbnew.PAD(fp)
            p.SetNumber(str(i + 1))
            p.SetAttribute(pcbnew.PAD_ATTRIB_PTH if hole else pcbnew.PAD_ATTRIB_SMD)
            p.SetSize(pcbnew.VECTOR2I_MM(1.7, 1.7) if hole else pcbnew.VECTOR2I_MM(3.48, 1.85))
            p.SetShape(pcbnew.PAD_SHAPE_CIRCLE if hole else pcbnew.PAD_SHAPE_RECT)
            if hole:
                p.SetDrillSize(pcbnew.VECTOR2I_MM(hole, hole))
            layer = pcbnew.F_Cu if net == "GND" else pcbnew.B_Cu
            only = pcbnew.LSET()
            only.AddLayer(layer)
            p.SetLayerSet(pcbnew.PAD.PTHMask() if hole else only)
            p.SetPosition(pcbnew.VECTOR2I_MM(0, i * step))
            fp.Add(p)
        b.Add(fp)
        fp.SetPosition(pcbnew.VECTOR2I_MM(x, top))
    save(b, board)
    forget(board)
    for ref, nets in (("J1", names), ("J2", [n for n in names if n != "GND"] + ["GND"])):
        for net in set(nets):
            R.assign_net(board, net, [f"{ref}.{i + 1}" for i, n in enumerate(nets) if n == net])
    R.add_zone(board, "GND", layer="B.Cu", fill=True)
    r = route_board(board, plan=PLAN)
    assert r["failed"] == [], [(f["net"], f["reason"]) for f in r["failed"]]
    assert run_drc(board, refill_zones=True)["unconnected"] == 0


def test_how_the_ground_vias_are_made_can_be_changed(board):
    """pour_vias takes the values it goes by: a larger pad's second via, a longer reach; a slip is refused by name."""
    import pytest
    _parts(board)
    was = Path(board).read_bytes()
    with pytest.raises(ValueError, match="pour_vias wants an object with some of"):
        route_board(board, plan=PLAN, pour_vias={"reach": 3})
    with pytest.raises(ValueError, match="pour_vias.gap_mm wants a number"):
        route_board(board, plan=PLAN, pour_vias={"gap_mm": -1})
    assert Path(board).read_bytes() == was
    route_board(board, plan=PLAN, pour_vias={"two_from_mm2": 0.2, "centre_most": 1})
    pads, vias = _ground(board)
    ep = next(p for p in pads if p.GetParentFootprint().GetReference() == "U1" and p.GetNumber() == "17")
    r1 = next(p for p in pads if p.GetParentFootprint().GetReference() == "R1")
    assert sum(ep.HitTest(v.GetPosition()) for v in vias) == 1 and sum(_gap(r1, v) <= NEAR for v in vias) == 2


def test_a_wire_is_not_given_up_for_a_pads_thermal_relief(board, monkeypatch):
    """The router takes a wire out where it leaves a ground pin's relief a spoke short. A pin with a hole is joined to
    the pour solidly instead, and the wire routed again; a surface-mount pad keeps its relief and the wire is told."""
    from kicad_mcp._copper.pcb.guided import session
    for ref, fp, x in (("J1", "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical", 110),
                       ("J2", "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical", 130),
                       ("R1", "Resistor_SMD:R_0603_1608Metric", 120)):
        B.place_footprint(board, fp, ref, "x", x, 110)
    for net, pads in (("GND", ["J1.1", "J2.1", "R1.1"]), ("A", ["J1.2", "J2.2"]), ("B", ["J1.3", "J2.3"])):
        R.assign_net(board, net, pads)
    R.add_zone(board, "GND", layer="B.Cu", fill=True)
    at = {f"{f.GetReference()}.{p.GetNumber()}": (p.GetPosition().x / 1e6, p.GetPosition().y / 1e6)
          for f in load(board).GetFootprints() for p in f.Pads()}
    real, asked = session.route, []

    def route(pr, **kw):
        asked.append(kw)
        out = real(pr, **kw)
        if len(asked) == 1:
            why = "routed, then removed: KiCad DRC starved_thermal: Thermal relief connection to zone incomplete"
            out["failed"] = [{"net": "A", "reason": why, "where": at["J1.1"]}, {"net": "B", "reason": why, "where": at["R1.1"]}]
            out["routed"] -= 2
        return out
    monkeypatch.setattr(session, "route", route)
    r = route_board(board, plan=PLAN, pour_vias=False)
    assert r["solid_pads"] == ["J1.1"] and asked[1]["nets"] == ["A", "B"] and asked[1]["ripup"] == "none"
    assert r["failed"] == [] and r["routed"] == r["total"], r
    joined = {f"{f.GetReference()}.{p.GetNumber()}" for f in load(board).GetFootprints() for p in f.Pads()
              if p.GetLocalZoneConnection() == pcbnew.ZONE_CONNECTION_FULL}
    assert joined == {"J1.1"}
