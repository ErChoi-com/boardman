"""auto_place(sides='both') uses the bottom of the board, and what it puts there is legal and stays with its chip.

Why: boardman placed on the top only, so a 158-part flight controller of 36 x 36 mm could not be placed at all: the
parts' courtyards are larger than one side. The faults found while mending that are each kept here: parts of opposite
sides reported as overlapping, a chip kept on top because the vias under its thermal pad looked like leads, a cap held
to a chip on another sheet, a power stage left without room because the small parts went down first, a connector's
courtyard taken as its whole box. Geometry is read back from the saved board with pcbnew, never from the tool's report.
"""
from __future__ import annotations

import random
from pathlib import Path

import pcbnew
import pytest
from test_layout_rules import build, gen_board, measure

from kicad_mcp.pcb import placer as PL
from kicad_mcp.app import forget, load, load_footprint, mm, pt, save
from kicad_mcp.pcb.layout import auto_place, snapshot


def _shapes(path):
    """{ref: (side, courtyard polygons on that side, through pads)} of the saved board."""
    forget(path)
    b, out = pcbnew.LoadBoard(str(path)), {}
    for fp in b.GetFootprints():
        fp.BuildCourtyardCaches()
        side = pcbnew.B_CrtYd if fp.IsFlipped() else pcbnew.F_CrtYd
        out[fp.GetReference()] = ("bottom" if fp.IsFlipped() else "top", fp.GetCourtyard(side),
                                  [p for p in fp.Pads() if p.GetAttribute() in (pcbnew.PAD_ATTRIB_PTH, pcbnew.PAD_ATTRIB_NPTH)])
    return b, out


def _clashes(path) -> list:
    """Pairs of parts whose courtyards meet on one side, or where one's lead comes up inside the other's courtyard."""
    _, sh = _shapes(path)
    bad, refs = [], sorted(sh)
    for i, a in enumerate(refs):
        for c in refs[i + 1:]:
            (sa, pa, ta), (sc, pc, tc) = sh[a], sh[c]
            if sa == sc:
                both = pcbnew.SHAPE_POLY_SET(pa)
                both.BooleanIntersection(pc)
                if both.Area() > 1e6:       # nm2; edges that only touch are no overlap
                    bad.append((a, c))
            elif any(pc.Collide(p.GetPosition()) for p in ta) or any(pa.Collide(p.GetPosition()) for p in tc):
                bad.append((a, c, "lead"))
    return bad


def _small(seed=1, size=(46, 36)):
    """The mixed board of test_layout_rules on an outline its parts can only stand on by using both sides."""
    return gen_board(random.Random(seed), bucks=1, holes=True, size=size)


def test_a_board_too_small_for_one_side_is_placed_on_both(work):
    """On the top alone some part finds no room; with both sides every part does, none meeting another, and each stays
    where the limits want it."""
    case = _small(size=(40, 31))
    assert auto_place(build(work, case, "one"), effort=0.3)["unplaced"], "one side was enough: the test shows nothing"
    pcb = build(work, case, "two")
    res = auto_place(pcb, effort=0.3, sides="both")
    assert res["unplaced"] == [] and res["overlaps_after"] == []
    assert min(res["sides"].values()) > 0 and _clashes(pcb) == []
    m = measure(pcb, case)
    assert m["decap"] <= 4.0 and m["xtal"] <= 8.0, m
    _, sh = _shapes(pcb)
    assert len({sh[r][0] for r in ("U10", "L1", "D1", "C21")}) == 1, "the hot loop crosses the board"
    assert len({sh[r][0] for r in ("Y1", "C10", "C11")}) == 1


def test_one_side_is_the_default_and_flips_nothing(work):
    """Without sides= every part stays on top, and naming the default changes no position."""
    case, seen = _small(2, (90, 70)), []
    for kw in ({}, {"sides": "top"}):
        pcb = build(work, case, "t" + str(len(seen)))
        auto_place(pcb, effort=0.2, **kw)
        b = load(pcb)
        seen.append({f.GetReference(): (f.GetPosition().x, f.GetPosition().y, f.GetOrientationDegrees()) for f in b.GetFootprints()})
        assert not any(f.IsFlipped() for f in b.GetFootprints())
    assert seen[0] == seen[1]


def test_the_side_asked_for_is_the_side_given(work):
    case = _small()
    pcb = build(work, case, "s")
    auto_place(pcb, effort=0.2, sides="both", constraints={"side": {"J2": "bottom", "C3": "bottom", "R1": "top"}})
    b = load(pcb)
    assert [b.FindFootprintByReference(r).IsFlipped() for r in ("J2", "C3", "R1")] == [True, True, False]


@pytest.mark.parametrize("kw", [{"sides": "bottom"}, {"sides": 2}, {"sides": "both", "constraints": {"side": {"C3": "left"}}},
                                {"sides": "both", "constraints": {"side": {"NOPE": "top"}}},
                                {"sides": "both", "constraints": {"side": ["C3"]}},
                                {"sides": "top", "constraints": {"side": {"C3": "bottom"}}}])
def test_a_side_that_makes_no_sense_is_refused_and_the_file_kept(work, kw):
    pcb = build(work, _small(), "h")
    before = Path(pcb).read_bytes()
    with pytest.raises((ValueError, KeyError)):
        auto_place(pcb, effort=0.1, **kw)
    assert Path(pcb).read_bytes() == before


def _board_of(pcb, parts):
    """Footprints set down as given: [(ref, footprint, x, y, flipped)]."""
    b = load(pcb)
    for ref, fpid, x, y, flipped in parts:
        fp = load_footprint(fpid)
        fp.SetReference(ref)
        b.Add(fp)
        fp.SetPosition(pt(x, y))
        if flipped:
            fp.Flip(fp.GetPosition(), pcbnew.FLIP_DIRECTION_TOP_BOTTOM)
    save(b, pcb)
    return snapshot(load(pcb), pcb)


def test_parts_back_to_back_overlap_only_where_a_lead_comes_through(board):
    """Two chips on opposite sides don't meet; a pin header and a chip under its pins do."""
    so, hdr = "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical"
    s = _board_of(board, [("U1", so, 110, 110, False), ("U2", so, 110, 110, True), ("U3", so, 130, 110, False), ("U4", so, 131, 110, False),
                          ("J1", hdr, 110, 125, False), ("U5", so, 110, 128, True)])
    assert sorted(map(sorted, PL.overlaps(s))) == [["J1", "U5"], ["U3", "U4"]]


def test_vias_under_a_thermal_pad_are_no_leads(board):
    """A power chip whose footprint draws vias in its pad may be turned over like any other; a header may not."""
    s = _board_of(board, [("U1", "Package_SO:HTSOP-8-1EP_3.9x4.9mm_P1.27mm_EP2.4x3.2mm_ThermalVias", 110, 110, False),
                          ("J1", "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical", 130, 110, False)])
    by = {d["ref"]: PL.Part(d) for d in s["footprints"]}
    assert by["U1"].through() and not by["U1"].leads() and by["J1"].leads()


@pytest.mark.parametrize("flipped", [False, True])
@pytest.mark.parametrize("rot", [0, 90, 180, 270])
def test_a_part_stands_where_the_placer_thinks(board, flipped, rot):
    """Pads and courtyard as worked out for a side and an angle equal what pcbnew says once it is put there."""
    fpid = "Connector_USB:USB_C_Receptacle_HRO_TYPE-C-31-M-12"
    p = PL.Part(_board_of(board, [("J1", fpid, 110, 110, False)])["footprints"][0])
    b = load(board)
    fp = b.FindFootprintByReference("J1")
    if flipped:
        fp.Flip(fp.GetPosition(), pcbnew.FLIP_DIRECTION_TOP_BOTTOM)
    fp.SetOrientationDegrees(rot)
    fp.SetPosition(pt(120, 118))
    save(b, board)
    side = "bottom" if flipped else "top"
    want = sorted((q.GetNumber(), round(mm(q.GetPosition().x), 2), round(mm(q.GetPosition().y), 2)) for q in fp.Pads())
    got = sorted((q["num"], *(round(v, 2) for v in p.pad_pos(q, 120, 118, rot, side))) for q in p.pads)
    assert got == [w for w in want if w[0] in {g[0] for g in got}]
    q = PL.Part(snapshot(load(board), board)["footprints"][0])
    assert all(abs(a - c) < 0.02 for a, c in zip(p.rect(120, 118, rot, side), q.rect()))


def test_a_small_part_may_stand_in_a_cut_corner(board):
    """A chip's courtyard is a cross: a 0402 in its corner is legal with both sides asked for, and pcbnew agrees."""
    s = _board_of(board, [("U1", "Package_QFP:LQFP-64_10x10mm_P0.5mm", 120, 120, False), ("C1", "Capacitor_SMD:C_0402_1005Metric", 113.9, 113.9, False)])
    by = {d["ref"]: PL.Part(d) for d in s["footprints"]}
    assert by["U1"].cut, "the chip's courtyard is no longer cut into boxes"
    c, u = by["C1"], by["U1"]
    r, q = c.rect(), u.rect()
    assert r[0] < q[2] and r[2] > q[0] and r[1] < q[3] and r[3] > q[1], "not inside its box: the test shows nothing"
    assert not c.meets(u, 0.0, c.x, c.y, 0, "top") and _clashes(board) == []
    assert c.meets(u, 0.0, 115.5, 115.5, 0, "top")


@pytest.mark.parametrize("turn", [0, 90, 180, 270])
def test_the_copper_a_chip_has_on_the_other_side_keeps_parts_off(board, turn):
    """A buck's thermal pad has a copper area opposite it, joined by vias. A resistor on that side stood 0.13 mm from
    it, less than a fab's gap between two pads, and the order was refused: only the vias counted."""
    snap = _board_of(board, [("U1", "Package_SO:Texas_HSOP-8-1EP_3.9x4.9mm_P1.27mm_ThermalVias", 120, 120, True)])
    b = load(board)
    f = b.FindFootprintByReference("U1")
    f.SetOrientationDegrees(turn)
    save(b, board)
    snap = snapshot(load(board), board)
    box = next(p for p in f.Pads() if p.IsOnLayer(pcbnew.F_Cu) and not p.IsOnLayer(pcbnew.B_Cu)).GetBoundingBox()
    x0, y0, x1, y1 = mm(box.GetLeft()), mm(box.GetTop()), mm(box.GetRight()), mm(box.GetBottom())
    u = next(PL.Part(d) for d in snap["footprints"] if d["ref"] == "U1")
    for gap, hit in ((0.13, True), (0.23, False)):
        for r in ((x1 + gap, y0, x1 + 2, y1), (x0 - 2, y0, x0 - gap, y1), (x0, y1 + gap, x1, y1 + 2), (x0, y0 - 2, x1, y0 - gap)):
            assert u.through_hits(r, 0.2) is hit, (turn, gap, r)


def test_a_power_stage_that_comes_out_torn_is_put_first_and_the_better_board_kept(work, monkeypatch):
    """What goes down first takes the good place: one by one, the second supply of this board comes out torn apart and a
    part of it finds no room. With that supply first every part has one. Of the tries the best is kept, and where all
    parts are also laid out at once (settle.py), the board kept is no worse than the best of those tries."""
    from kicad_mcp.pcb import place_anneal as A
    case = gen_board(random.Random(2), bucks=2, holes=True, size=(50, 40))
    runs, real, off = [], A.ConstrainedPlacer.run, {}

    def run(self, head=()):
        out = real(self, head)
        runs.append((tuple(head), len(self.unplaced_refs), self.missed()[0], {p.ref: (p.x, p.y) for p in self.parts if p.placed}))
        return out
    monkeypatch.setattr(A.ConstrainedPlacer, "run", run)
    for start in ("grown", "best"):
        runs.clear()
        pcb = build(work, case, start)
        res = auto_place(pcb, sides="both", effort=0, rules={"start": start})
        heads = [r[0] for r in runs]        # (a try that leaves a part out is made again with that part first, under the same head)
        assert heads[0] == () and any(heads) and next(filter(None, heads))[0] in ("U10", "U11"), [r[:3] for r in runs]
        best = min(runs, key=lambda r: r[1:3])
        assert best[1:3] < runs[0][1:3], "the first try was the best: the test shows nothing"
        assert best[1] == 0 and res["unplaced"] == [] and _clashes(pcb) == []
        off[start] = sum(w["off_by_mm"] for w in res["principles_report"]["limits_broken"])
        if start == "grown":
            b = load(pcb)
            for ref in ("C20", "C21", "R1"):
                at = b.FindFootprintByReference(ref).GetPosition()
                assert (mm(at.x), mm(at.y)) == pytest.approx(best[3][ref], abs=0.01), ref
    assert off["best"] <= off["grown"] + 0.01, off


def test_the_wishes_together_and_apart_hold_on_a_full_board(work):
    """On a board full on both sides there is little room to bring a battery's parts together or to take a sensor away from
    a coil. The two loose parts that come out farthest from each other without a wish are wished together, and the one
    nearest to the coil 3 mm farther from it than it stood."""
    case, where = _small(2), {}

    def lay(name, **kw):
        pcb = build(work, case, name)
        assert auto_place(pcb, sides="both", effort=0.3, **kw)["unplaced"] == []
        b = load(pcb)
        where[name] = {f.GetReference(): f.GetPosition() for f in b.GetFootprints()}
        return lambda a, c: (where[name][a] - where[name][c]).EuclideanNorm() / 1e6
    off = lay("without")
    loose = [r for r in where["without"] if r.startswith("R")]
    a, c = max(((a, c) for a in loose for c in loose if a < c), key=lambda x: off(*x))
    near = min((r for r in loose if r not in (a, c)), key=lambda r: off(r, "L1"))
    want = off(near, "L1") + 3
    now = lay("with", constraints={"together": [[a, c]], "apart": [{"refs": [near, "L1"], "min_mm": want}]},
              rules={"together_weight": 5, "apart_weight": 20})
    assert now(near, "L1") >= want - 0.1 and now(a, c) < off(a, c) / 2, (a, c, near, off(a, c), now(a, c), off(near, "L1"), now(near, "L1"))
