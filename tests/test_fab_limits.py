"""A custom DRC rule can make DRC pass; it cannot make the fab able to build the board.

Found building the run-1 gamepad: the stock Alps SKRTLAE010 side switch has pads 0.10-0.15 mm
from its own 0.9 mm plastic-peg holes. JLCPCB needs 0.2 mm, so DRC failed; the builder added a
custom rule lowering hole clearance for those two switches, DRC passed, and fab_package exported
a board JLCPCB would trim. Now fab_package also checks the board against the fab's own limits,
which no project rule lowers, and refuses with the spots that pass only by a project rule.
"""
from __future__ import annotations

from pathlib import Path

import pcbnew

import kicad_mcp  # noqa: F401
from kicad_mcp import fab as F
from kicad_mcp import rules as RU
from kicad_mcp.app import forget, load_footprint
from kicad_mcp.project import create_project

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
