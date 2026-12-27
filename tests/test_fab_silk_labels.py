"""The order package never carries a part label the fab will cut.

Found building the gamepad: two parts added late (R8, C11) kept their labels where the sync left
them, on a fuse pad and on the ESD chip's pads. DRC lists silk on copper as a warning, so
fab_package exported; JLCPCB clips silk off every pad, and the labels came out as fragments. Now
fab_package refuses while a reference or value sits on a pad, on other silk or past the board
edge, and says to run tidy_silkscreen, which moves each label to a free spot beside its part.
"""
from __future__ import annotations

import pcbnew

import kicad_mcp  # noqa: F401
from kicad_mcp.output import fab as F
from kicad_mcp.pcb import layout as L
from kicad_mcp.pcb import rules as RU
from kicad_mcp.app import forget, load_footprint
from kicad_mcp.design.project import create_project


def _call(tool, *a, **k):
    return getattr(tool, "fn", tool)(*a, **k)


def _board(work, label_at):
    """Two 0805 resistors on a 30 x 20 mm board; R2's label put at label_at (mm)."""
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
    for ref, x in (("R1", 20), ("R2", 30)):
        fp = load_footprint("Resistor_SMD:R_0805_2012Metric", work)
        fp.SetReference(ref)
        fp.SetAttributes(fp.GetAttributes() | pcbnew.FP_BOARD_ONLY)   # "not in schematic": there is no symbol for it
        fp.SetPosition(pcbnew.VECTOR2I_MM(x, 20))
        b.Add(fp)
        if ref == "R2":
            fp.Reference().SetPosition(pcbnew.VECTOR2I_MM(*label_at))
    b.Save(pcb)
    forget(pcb)
    return pcb


def _codes(res):
    return [x["code"] for x in res.get("blocked_by", [])]


def test_a_label_on_another_parts_pad_stops_the_order_until_tidied(work):
    pcb = _board(work, (19.05, 20))   # on R1's pad 1
    res = _call(F.fab_package, pcb, assembly=False)
    assert _codes(res) == ["silk_labels"] and "R2" in res["blocked_by"][0]["why"], res
    assert "tidy_silkscreen" in res["blocked_by"][0]["fix"]
    assert not (work / "p" / "fab").exists(), "nothing is written while a blocker stands"
    t = _call(L.tidy_silkscreen, pcb)
    assert not t["hidden"], t
    forget(pcb)
    assert not _call(F.fab_package, pcb, assembly=False).get("blocked_by")


def test_a_label_past_the_edge_stops_the_order_and_can_be_waived(work):
    pcb = _board(work, (30, 10.2))     # on the top edge
    assert _codes(_call(F.fab_package, pcb, assembly=False)) == ["silk_labels"]
    assert not _call(F.fab_package, pcb, assembly=False, waive=["silk_labels"]).get("blocked_by")
    waived_drc = _call(F.fab_package, pcb, assembly=False, waive=["drc", "unrouted", "fab_limits"])
    assert _codes(waived_drc) == ["silk_labels"], waived_drc   # waiving DRC doesn't waive the label check


def test_a_label_clear_of_everything_exports(work):
    pcb = _board(work, (30, 18))       # just above R2
    assert not _call(F.fab_package, pcb, assembly=False).get("blocked_by")


def test_a_parts_own_silk_past_the_edge_stops_the_order_by_name(work):
    """An edge connector's outline often runs past the board edge (the gamepad's USB-C receptacle did):
    no tidy moves it, so the order names the part and says how to trim its footprint."""
    pcb = _board(work, (30, 18))
    b = pcbnew.LoadBoard(pcb)
    fp = b.FindFootprintByReference("R1")
    s = pcbnew.PCB_SHAPE(fp)
    s.SetShape(pcbnew.SHAPE_T_SEGMENT)
    s.SetStart(pcbnew.VECTOR2I_MM(18, 10.05))
    s.SetEnd(pcbnew.VECTOR2I_MM(22, 10.05))
    s.SetLayer(pcbnew.F_SilkS)
    s.SetWidth(pcbnew.FromMM(0.12))
    fp.Add(s)
    b.Save(pcb)
    forget(pcb)
    res = _call(F.fab_package, pcb, assembly=False)
    assert _codes(res) == ["silk_edge"] and "R1" in res["blocked_by"][0]["why"], res
    assert "fp_delete_graphic" in res["blocked_by"][0]["fix"]
    assert not _call(F.fab_package, pcb, assembly=False, waive=["silk_edge"]).get("blocked_by")
