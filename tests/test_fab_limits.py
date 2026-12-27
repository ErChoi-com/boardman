"""A custom DRC rule can make DRC pass; it cannot make the fab able to build the board.

Found building the run-1 gamepad: the stock Alps SKRTLAE010 side switch has pads 0.10-0.15 mm
from its own 0.9 mm plastic-peg holes. JLCPCB needs 0.2 mm, so DRC failed; the builder added a
custom rule lowering hole clearance for those two switches, DRC passed, and fab_package exported
a board JLCPCB would trim. Now fab_package also checks the board against the fab's own limits,
which no project rule lowers, and refuses with the spots that pass only by a project rule.
"""
from __future__ import annotations

import re
from pathlib import Path

import pcbnew

import kicad_mcp  # noqa: F401
from kicad_mcp.output import fab as F
from kicad_mcp.pcb import rules as RU
from kicad_mcp.app import forget, iu, load_footprint
from kicad_mcp.design.project import create_project

SWITCH = "Button_Switch_SMD:SW_Push_1P1T-MP_NO_Horizontal_Alps_SKRTLAE010"
LOWER = '(rule "side switch pegs" (condition "A.memberOfFootprint(\'SW1\')") (constraint hole_clearance (min 0.09mm)))'


def _call(tool, *a, **k):
    return getattr(tool, "fn", tool)(*a, **k)


def _board(work: Path) -> str:
    pcb = create_project(str(work / "p"), "p")["board"]
    _call(RU.set_design_rules, pcb, preset="jlcpcb")
    forget(pcb)
    b = pcbnew.LoadBoard(pcb)
    for a, z in (((10, 10), (40, 10)), ((40, 10), (40, 30)), ((40, 30), (10, 30)), ((10, 30), (10, 10))):
        s = pcbnew.PCB_SHAPE(b)
        s.SetShape(pcbnew.SHAPE_T_SEGMENT)
        s.SetStart(pcbnew.VECTOR2I_MM(*a))
        s.SetEnd(pcbnew.VECTOR2I_MM(*z))
        s.SetLayer(pcbnew.Edge_Cuts)
        b.Add(s)
    fp = load_footprint(SWITCH, work)
    fp.SetReference("SW1")
    fp.SetAttributes(fp.GetAttributes() | pcbnew.FP_BOARD_ONLY)   # "not in schematic": there is no symbol for it
    fp.SetPosition(pcbnew.VECTOR2I_MM(25, 20))
    b.Add(fp)
    b.Save(pcb)
    forget(pcb)
    return pcb


def _codes(res):
    return [x["code"] for x in res.get("blocked_by", [])]


def test_a_rule_lowering_a_fab_limit_does_not_pass_the_order(work):
    pcb = _board(work)
    assert "drc" in _codes(_call(F.fab_package, pcb, assembly=False))   # the stock pads are too close
    _call(RU.set_custom_rules, pcb, LOWER)
    forget(pcb)
    res = _call(F.fab_package, pcb, assembly=False)
    assert _codes(res) == ["fab_limits"], res
    why = res["blocked_by"][0]["why"]
    assert "hole" in why and "SW1" in why, why
    assert not (Path(pcb).parent / "fab").exists(), "nothing is written while a blocker stands"
    ok = _call(F.fab_package, pcb, assembly=False, waive=["fab_limits"])
    assert not ok.get("blocked_by"), ok


def test_a_rule_raising_a_limit_is_kept(work):
    """A stricter project rule is the user's own and still checked; only rules below the fab's
    limits are looked past. Mistake: the fab check dropping the project's rules altogether."""
    pcb = _board(work)
    _call(RU.set_custom_rules, pcb, LOWER)
    _call(RU.set_custom_rules, pcb, '(rule "wide" (constraint edge_clearance (min 12mm)))')
    forget(pcb)
    assert "drc" in _codes(_call(F.fab_package, pcb, assembly=False, waive=["fab_limits"]))


def test_a_board_within_the_fab_limits_exports(work):
    pcb = _board(work)
    forget(pcb)
    b = pcbnew.LoadBoard(pcb)
    for fp in list(b.GetFootprints()):
        b.Remove(fp)
    fp = load_footprint("Resistor_SMD:R_0805_2012Metric", work)
    fp.SetReference("R1")
    fp.SetAttributes(fp.GetAttributes() | pcbnew.FP_BOARD_ONLY)   # "not in schematic": there is no symbol for it
    fp.SetPosition(pcbnew.VECTOR2I_MM(25, 20))
    b.Add(fp)
    b.Save(pcb)
    forget(pcb)
    res = _call(F.fab_package, pcb, assembly=False)
    assert not res.get("blocked_by"), res


def test_a_check_lowered_to_a_warning_does_not_pass_the_order(work):
    """Setting a check's severity to warning hides its errors as surely as a custom rule.
    Mistake: comparing against every DRC item, warnings included, so the spot counted as seen."""
    import json
    pcb = _board(work)
    pro = Path(pcb).with_suffix(".kicad_pro")
    data = json.loads(pro.read_text(encoding="utf-8"))
    data["board"]["design_settings"].setdefault("rule_severities", {})["hole_clearance"] = "warning"
    pro.write_text(json.dumps(data, indent=2), encoding="utf-8")
    forget(pcb)
    res = _call(F.fab_package, pcb, assembly=False)
    assert "fab_limits" in _codes(res), res


def _bare(work, layers=2, copper_mm=None, name="q"):
    """A 60 x 40 mm board with an outline and nothing on it, at the jlcpcb preset; (path, board to add to)."""
    from kicad_mcp.pcb.pcb_models_stackup import set_stackup
    pcb = create_project(str(work / name), name)["board"]
    if layers > 2 or copper_mm:
        _call(set_stackup, pcb, copper_layers=layers if layers > 2 else None, copper_thickness_mm=copper_mm)
    _call(RU.set_design_rules, pcb, preset="jlcpcb", min_track_width_mm=0.09, min_clearance_mm=0.09, min_via_diameter_mm=0.2,
          min_through_hole_mm=0.1, min_via_annular_width_mm=0.03, min_hole_to_hole_mm=0.1, min_hole_clearance_mm=0.1)
    forget(pcb)
    b = pcbnew.LoadBoard(pcb)
    s = pcbnew.PCB_SHAPE(b)
    s.SetShape(pcbnew.SHAPE_T_RECT)
    s.SetStart(pcbnew.VECTOR2I_MM(10, 10))
    s.SetEnd(pcbnew.VECTOR2I_MM(70, 50))
    s.SetLayer(pcbnew.Edge_Cuts)
    b.Add(s)
    return pcb, b


def _at(x, y):
    return pcbnew.VECTOR2I(iu(x), iu(y))        # VECTOR2I_MM cuts 1.36 mm to 1.359999


def _net(b, name):
    n = b.FindNet(name)
    if not n:
        n = pcbnew.NETINFO_ITEM(b, name)
        b.Add(n)
    return n


def _pads(b, ref, x, y, pads):
    """A part with the given (attribute, size, hole, dx, net) pads; a size or hole may be (wide, high)."""
    fp = pcbnew.FOOTPRINT(b)
    fp.SetReference(ref)
    fp.SetAttributes(pcbnew.FP_BOARD_ONLY)
    for i, (attr, size, hole, dx, net) in enumerate(pads, 1):
        p = pcbnew.PAD(fp)
        p.SetNumber(str(i))
        p.SetAttribute(attr)
        p.SetShape(pcbnew.PAD_SHAPE_OVAL if isinstance(size, tuple) else pcbnew.PAD_SHAPE_CIRCLE)
        p.SetSize(_at(*(size if isinstance(size, tuple) else (size, size))))
        if hole:
            p.SetDrillShape(pcbnew.PAD_DRILL_SHAPE_OBLONG if isinstance(hole, tuple) else pcbnew.PAD_DRILL_SHAPE_CIRCLE)
            p.SetDrillSize(_at(*(hole if isinstance(hole, tuple) else (hole, hole))))
        p.SetLayerSet(pcbnew.PAD.PTHMask() if hole else pcbnew.PAD.SMDMask())
        p.SetPosition(_at(dx, 0))
        p.SetNet(_net(b, net))
        fp.Add(p)
    fp.SetPosition(_at(x, y))
    b.Add(fp)
    return fp


def _track(b, a, z, wide, net, layer=pcbnew.F_Cu):
    t = pcbnew.PCB_TRACK(b)
    t.SetStart(_at(*a))
    t.SetEnd(_at(*z))
    t.SetWidth(iu(wide))
    t.SetLayer(layer)
    t.SetNet(_net(b, net))
    b.Add(t)


def _via(b, x, y, wide, hole, net):
    v = pcbnew.PCB_VIA(b)
    v.SetPosition(_at(x, y))
    v.SetWidth(iu(wide))
    v.SetDrill(iu(hole))
    v.SetNet(_net(b, net))
    b.Add(v)


def _below(pcb, b):
    b.Save(pcb)
    forget(pcb)
    return sorted((d["type"], " ".join(d["items"])) for d in F.below_fab_limits(pcb, "jlcpcb"))


PTH, SMD = pcbnew.PAD_ATTRIB_PTH, pcbnew.PAD_ATTRIB_SMD


def test_a_part_holes_ring_is_not_a_vias(work):
    """JLCPCB: at least 0.18 mm on 2 layers, 0.15 on 4, 0.254 on 2 oz. Catches: part holes held to the via's 0.075,
    an oval hole's narrow side not looked at, and a via or a thermal via held to the part hole's."""
    for layers, copper, rings, bad in ((2, None, (0.10, 0.17, 0.18, 0.25), 2), (4, None, (0.10, 0.14, 0.15, 0.25), 2),
                                       (2, 0.07, (0.18, 0.25, 0.254, 0.3), 2), (4, 0.07, (0.15, 0.25, 0.254, 0.3), 2)):
        pcb, b = _bare(work, layers, copper, f"r{layers}{bool(copper):d}")
        for i, ring in enumerate(rings):
            _pads(b, f"J{i}", 15 + 5 * i, 20, [(PTH, 1 + 2 * ring, 1.0, 0, f"N{i}")])
        _pads(b, "K1", 40, 20, [(PTH, (1.0, 2.6), (0.8, 1.8), 0, "K1")])          # 0.1 beside the slot, 0.4 at its ends
        _via(b, 50, 20, 0.45, 0.25, "V")
        ep = _pads(b, "U1", 60, 20, [(SMD, 3.0, 0, 0, "EP"), (PTH, 0.45, 0.35, 0, "EP")])   # a thermal via nobody marked
        for p in ep.Pads():
            p.SetNumber("1")
        tab = _pads(b, "T0", 20, 40, [(PTH, 1.2, 1.0, 0, "TAB")])
        next(iter(tab.Pads())).SetProperty(pcbnew.PAD_PROP_HEATSINK)       # too wide for a thermal via, whatever it's marked as
        _pads(b, "S1", 60, 40, [(PTH, 0.5, 0.3, 0, "S")])       # a stitching via drawn as a part
        got = _below(pcb, b)
        assert [t for t, _ in got] == ["annular_width"] * (bad + 2), (layers, copper, got)
        assert all(re.search(r"min annular width (0\.1800|0\.1500|0\.2540|0\.18|0\.15|0\.254) mm", d["description"]) for d in F.below_fab_limits(pcb, "jlcpcb"))
        assert all(any(f"of {ref}" in i for _, i in got) for ref in ("J0", "J1", "K1", "T0")), (layers, copper, got)


def test_the_copper_weight_decides_the_track_and_the_gap(work):
    """Catches: 2 oz copper held to 1 oz values, and a weight that is not on record passed as if it were 1 oz."""
    for layers, copper, wide, ok in ((2, None, 0.13, True), (2, 0.07, 0.15, False), (2, 0.07, 0.16, True), (4, None, 0.09, True),
                                     (4, None, 0.08, False), (4, 0.07, 0.14, False), (4, 0.07, 0.15, True), (6, None, 0.09, True)):
        pcb, b = _bare(work, layers, copper, f"w{layers}{copper or 0}{wide}".replace(".", "_"))
        _track(b, (20, 20), (30, 20), wide, "A")
        _track(b, (20, 20 + 2 * wide), (30, 20 + 2 * wide), wide, "B")        # as far apart as they are wide
        got = {t for t, _ in _below(pcb, b)}
        assert got == (set() if ok else {"track_width", "clearance"}), (layers, copper, wide, got)
    for layers, copper in ((2, 0.0875), (4, 0.105), (2, 0.0525)):
        pcb, b = _bare(work, layers, copper, f"n{layers}{copper}".replace(".", "_"))
        _track(b, (20, 20), (30, 20), 0.3, "A")
        b.Save(pcb)
        forget(pcb)
        check = _call(F.fab_package, pcb, assembly=False, waive=["all"])["checks"]["fab_limits"]
        assert check["passed"] is None and "oz" in check["why"] and "on record" in check["why"], check


def test_a_track_beside_a_part_hole_and_pads_side_by_side(work):
    """JLCPCB: 0.28 mm from a part's plated hole to a track, 0.2 from a via's; 0.15 between surface-mount pads. On 4 layers
    0.3 from a part's hole to inner copper. Catches: the hole held to the via's 0.2, the pads to the track's 0.127."""
    pcb, b = _bare(work)
    for i, gap in enumerate((0.14, 0.15)):
        _pads(b, f"R{i}", 20 + 10 * i, 35, [(SMD, 0.5, 0, 0, "A"), (SMD, 0.5, 0, 0.5 + gap, "B")])
    _pads(b, "P1", 40, 35, [(pcbnew.PAD_ATTRIB_CONN, 0.5, 0, 0, "A"), (pcbnew.PAD_ATTRIB_CONN, 0.5, 0, 0.64, "B")])     # an edge connector's
    got = _below(pcb, b)
    assert [t for t, _ in got] == ["clearance"] * 2 and all(any(f"of {ref}" in i for _, i in got) for ref in ("R0", "P1")), got

    # on 2 layers the ring and the gap beside it already make 0.28; on 4 they may be 0.15 and 0.09
    pcb, b = _bare(work, 4, name="outer")
    for i, gap in enumerate((0.26, 0.29)):       # from the hole's edge, 0.5 from its middle
        _pads(b, f"J{i}", 20 + 10 * i, 20, [(PTH, 1.3, 1.0, 0, f"N{i}")])
        _track(b, (17 + 10 * i, 20.5 + gap + 0.1), (23 + 10 * i, 20.5 + gap + 0.1), 0.2, "T")
    _via(b, 50, 20, 0.45, 0.25, "V")
    _track(b, (47, 20.125 + 0.21 + 0.1), (53, 20.125 + 0.21 + 0.1), 0.2, "T")
    got = _below(pcb, b)
    assert len(got) == 1 and got[0][0] == "hole_clearance" and "of J0" in got[0][1], got

    pcb, b = _bare(work, 4, name="inner")
    for i, gap in enumerate((0.29, 0.31)):
        _pads(b, f"J{i}", 20 + 10 * i, 20, [(PTH, 1.3, 1.0, 0, f"N{i}")])
        _track(b, (17 + 10 * i, 20.5 + gap + 0.1), (23 + 10 * i, 20.5 + gap + 0.1), 0.2, "T", pcbnew.In1_Cu)
    got = _below(pcb, b)
    assert len(got) == 1 and got[0][0] == "hole_clearance" and "of J0" in got[0][1], got


def test_a_vias_own_hole_beside_a_part_is_held_to_the_vias_limit(work):
    """0.42 mm from the lead's hole to the via's copper is room enough; KiCad's rule also held the 0.27 from the via's
    hole to the pad's copper to the lead's 0.3, and an order was refused. A via 0.29 from the lead's hole still is."""
    pcb, b = _bare(work, 4)
    _pads(b, "J0", 20, 20, [(PTH, 1.5, 1.0, 0, "N0")])
    _via(b, 20 + 0.5 + 0.42 + 0.2, 20, 0.4, 0.2, "V")
    assert _below(pcb, b) == []
    _pads(b, "J1", 40, 20, [(PTH, 1.3, 1.0, 0, "N1")])
    _via(b, 40 + 0.5 + 0.29 + 0.2, 20, 0.4, 0.2, "V")
    got = _below(pcb, b)
    assert len(got) == 1 and got[0][0] == "hole_clearance" and "of J1" in got[0][1], got
    assert "actual 0.29" in F.below_fab_limits(pcb, "jlcpcb")[0]["description"]


def test_two_leads_side_by_side_are_both_measured(work):
    """J0's hole is 0.28 mm from the big pad of J1 on an inner layer, J1's own hole well clear of J0's: a real one,
    whichever of the two is asked first."""
    for k, refs in enumerate((("J0", "J1"), ("J1", "J0"))):
        pcb, b = _bare(work, 4, name=f"two{k}")
        for ref in refs:
            at, size = (20, 1.36) if ref == "J0" else (21.78, 2.0)
            _pads(b, ref, at, 20, [(PTH, size, 1.0, 0, ref)])
        _below(pcb, b)
        assert any(d["type"] == "hole_clearance" and "actual 0.28" in d["description"] for d in F.below_fab_limits(pcb, "jlcpcb")), refs


def test_the_smallest_via(work):
    """Catches: a 0.2 mm via hole refused, which JLCPCB makes at no extra cost; a via it can't make passed."""
    for layers, good, bad in ((2, (0.45, 0.2), (0.45, 0.15)), (4, (0.25, 0.15), (0.2, 0.1))):
        pcb, b = _bare(work, layers, name=f"v{layers}")
        _via(b, 20, 20, *good, "A")
        b.Save(pcb)
        forget(pcb)
        res = _call(F.fab_package, pcb, waive=[c for c in F.CHECKS if c != "fab_limits"])
        assert res["ok"] and res["checks"]["fab_limits"]["passed"], res
        assert "jlcpcb.com" in res["board"]["fab_limits"]["source"] and f"{layers} copper" in res["board"]["fab_limits"]["held_to"], res["board"]
        _via(b, 50, 20, *bad, "E")
        assert "drill_out_of_range" in {t for t, _ in _below(pcb, b)}, layers


def test_the_preset_fits_the_copper_and_says_what_was_never_compared(work):
    pcb = create_project(str(work / "s"), "s")["board"]
    r = _call(RU.set_design_rules, pcb, preset="jlcpcb")
    assert r["min_track_width_mm"] == 0.127 and "jlcpcb.com" in r["preset_source"], r
    from kicad_mcp.pcb.pcb_models_stackup import set_stackup
    _call(set_stackup, pcb, copper_thickness_mm=0.07)
    r = _call(RU.set_design_rules, pcb, preset="jlcpcb")
    assert r["min_track_width_mm"] == r["min_clearance_mm"] == 0.16, r
    assert "never compared" in _call(RU.set_design_rules, pcb, preset="oshpark")["preset_source"]


def test_a_net_classes_wider_gap_is_not_the_fabs(work):
    """Catches: a gap the project's own rule allows, wide enough for the fab, refused as below what the fab can make."""
    pcb, b = _bare(work)            # the default class asks for 0.2 mm
    far = _pads(b, "H1", 50, 30, [(PTH, 3.0, 2.0, 0, "H")])
    next(iter(far.Pads())).SetLocalClearance(iu(2))         # and this pad for 2 mm around it
    _track(b, (50, 32), (55, 32), 0.2, "A")
    for i, net in enumerate("AB"):
        _track(b, (20, 20 + 0.35 * i), (30, 20 + 0.35 * i), 0.2, net)       # 0.15 mm apart
    assert _below(pcb, b) == []


def test_a_stock_footprint_below_the_limit_is_explained_and_accepted_by_part(work):
    """KiCad's own TO-92 has 0.15 mm beside its holes. Catches: a refusal that doesn't say which part, what size would do
    and whether there's room for it, told once per pad; accepting one part's pads letting other faults through."""
    pcb, b = _bare(work)

    def put(lib, ref, x):
        fp = load_footprint(lib, work)
        fp.SetReference(ref)
        fp.SetAttributes(fp.GetAttributes() | pcbnew.FP_BOARD_ONLY)
        fp.SetPosition(_at(x, 20))
        for p in fp.Pads():
            p.SetNet(_net(b, f"{ref}_{p.GetNumber()}"))
        b.Add(fp)
    for i, ref in enumerate(("Q1", "Q2")):
        put("Package_TO_SOT_THT:TO-92_Inline", ref, 15 + 10 * i)
    put("Connector_PinHeader_1.27mm:PinHeader_1x04_P1.27mm_Vertical", "J1", 40)
    _pads(b, "K1", 50, 20, [(PTH, (1.0, 2.0), 0.8, 0, "A"), (PTH, (1.0, 2.0), 0.8, 1.2, "B")])      # no room for wider pads
    b.Save(pcb)
    forget(pcb)
    others = [c for c in F.CHECKS if c != "fab_limits"]

    def order(*parts):
        res = _call(F.fab_package, pcb, assembly=False, waive=[*others, *(f"fab_limits:{p}" for p in parts)])
        return res, next((x["why"] for x in res.get("blocked_by", [])), "")
    res, why = order()
    assert not res["ok"] and why.count("TO-92_Inline") == 1 and "Q1, Q2 (TO-92_Inline)" in why, why
    assert "is 0.15 mm, 0.18 is needed" in why and "pads of 1.11 x 1.5 mm for the 0.75 mm hole would do" in why, why
    assert "keep 0.16 mm between them, enough (0.127 needed)" in why and "is 0.175 mm, 0.18 is needed" in why, why
    assert "only 0.04 mm apart" in why and "published" in why and "not a finding that the board will fail" in why, why
    assert "fab_limits:Q1" in res["blocked_by"][0]["fix"], res["blocked_by"]
    res, why = order("Q1", "J1")
    assert not res["ok"] and "Q2 (TO-92_Inline)" in why and "Q1" not in why and "J1" not in why and "K1 (no footprint name)" in why, why
    res, _ = order("Q1", "Q2", "J1", "K1")
    said = next(x for x in res["accepted"] if x["code"] == "fab_limits")
    assert res["ok"] and said["parts"] == ["J1", "K1", "Q1", "Q2"], res
    assert "accepted by you for J1, K1, Q1, Q2 only" in said["why"] and "is 0.15 mm, 0.18 is needed" in said["why"], said
    b = pcbnew.LoadBoard(pcb)
    _via(b, 60, 40, 0.45, 0.1, "V")
    b.Save(pcb)
    forget(pcb)
    res, why = order("Q1", "Q2", "J1", "K1")
    assert not res["ok"] and "drill_out_of_range" in why and "TO-92" not in why, why


def test_a_ring_is_told_as_measured_and_a_shared_reference_accepts_nothing(work):
    """Catches: a hole off the middle of its pad told with the ring it would have in the middle, and a size that would
    not do; the worse of two parts with one reference hidden behind the other, and accepted with it."""
    others = [c for c in F.CHECKS if c != "fab_limits"]

    def order(pcb, *more):
        return _call(F.fab_package, pcb, assembly=False, waive=[*others, *more])
    pcb, b = _bare(work, name="off")
    off = _pads(b, "J1", 20, 20, [(PTH, 1.3, 1.0, 0, "A"), (PTH, 1.3, 1.0, 5, "B")])      # the second is in the middle, 0.15
    next(iter(off.Pads())).SetOffset(_at(0.1, 0))
    b.Save(pcb)
    forget(pcb)
    why = order(pcb)["blocked_by"][0]["why"]
    rings = sorted(float(x) for x in re.findall(r"actual ([\d.]+) mm", why))       # KiCad measures along a polygon: 0.0469 of 0.05
    assert len(rings) == 2 and abs(rings[0] - 0.05) < 0.005 and abs(rings[1] - 0.15) < 0.001 and "would do" not in why, why
    said = order(pcb, "fab_limits:J1")["accepted"]
    assert any(x["code"] == "fab_limits" and f"actual {rings[0]:.4f}" in x["why"] for x in said), said

    pcb, b = _bare(work, name="twins")
    for i, ring in enumerate((0.06, 0.15)):
        _pads(b, "Q1", 20 + 10 * i, 20, [(PTH, 1 + 2 * ring, 1.0, 0, f"N{i}")])
    b.Save(pcb)
    forget(pcb)
    res = order(pcb, "fab_limits:Q1")
    assert not res["ok"] and "actual 0.06" in res["blocked_by"][0]["why"] and "actual 0.15" in res["blocked_by"][0]["why"], res
