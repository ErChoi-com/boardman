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
from kicad_mcp.app import forget, load
from kicad_mcp.checks.cli_tools import run_drc
from kicad_mcp.pcb.guided_route import route_board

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
    assert r["failed"] == [] and r["pour_vias"]["pads_joined"] >= 9, r.get("pour_vias")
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
    assert sum(1 for v in vias if ep.HitTest(v.GetPosition())) >= 4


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
    """The vias go in before the router starts; when the router then fails, they are gone again."""
    from kicad_mcp._copper.pcb.guided import session
    _parts(board)
    before, seen = Path(board).read_bytes(), []

    def broken(*a, **kw):
        seen.append(Path(board).read_bytes() != before)
        raise RuntimeError("the router went away")
    monkeypatch.setattr(session, "route", broken)
    try:
        route_board(board, plan=PLAN)
    except RuntimeError as e:
        assert "went away" in str(e)
    else:
        raise AssertionError("no error")
    assert seen == [True], "the vias were not there yet: the test shows nothing"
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
