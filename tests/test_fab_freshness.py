"""An order package can only ship the board as it is now, and only footprints taken from a drawing.

Found building the run-1 gamepad: its JLCPCB zip came from the board before it was widened from
140 to 160 mm, and its thumbstick footprint was guessed ("VERIFY against datasheet"), yet
check_board passed and fab_package exported it. Now fab_package records the board's hash and
check_board flags a package made from another version of the board, and both refuse a footprint
from the project's own library that names no datasheet.
"""
from __future__ import annotations

import json
from pathlib import Path

import pcbnew

import kicad_mcp  # noqa: F401
from kicad_mcp import custom_parts as CP
from kicad_mcp import design_check as DC
from kicad_mcp import fab as F
from kicad_mcp.app import load, load_footprint

PADS = [{"number": "1", "x_mm": -1.27, "y_mm": 0, "w_mm": 1.6, "h_mm": 1.6, "type": "tht", "drill_mm": 0.9},
        {"number": "2", "x_mm": 1.27, "y_mm": 0, "w_mm": 1.6, "h_mm": 1.6, "type": "tht", "drill_mm": 0.9}]
SCH = ('(kicad_sch (version 20250114) (generator "eeschema") (uuid "0b6f4a43-6a4c-4d5e-9c39-2f3a1e5b7c11") '
       '(paper "A4") (lib_symbols) (sheet_instances (path "/" (page "1"))))\n')


def _call(tool, *a, **k):
    return getattr(tool, "fn", tool)(*a, **k)


def _project(work: Path, datasheet: str) -> Path:
    (work / "p.kicad_pro").write_text("{}\n", encoding="utf-8")
    (work / "p.kicad_sch").write_text(SCH, encoding="utf-8")
    _call(CP.create_footprint, str(work), "Part2", pads=PADS, datasheet=datasheet)
    b = pcbnew.BOARD()
    for a, z in (((10, 10), (40, 10)), ((40, 10), (40, 30)), ((40, 30), (10, 30)), ((10, 30), (10, 10))):
        s = pcbnew.PCB_SHAPE(b)
        s.SetShape(pcbnew.SHAPE_T_SEGMENT)
        s.SetStart(pcbnew.VECTOR2I_MM(*a))
        s.SetEnd(pcbnew.VECTOR2I_MM(*z))
        s.SetLayer(pcbnew.Edge_Cuts)
        b.Add(s)
    fp = load_footprint("p_lib:Part2", work)
    fp.SetReference("J1")
    fp.SetAttributes(fp.GetAttributes() | pcbnew.FP_BOARD_ONLY)   # "not in schematic": there is no symbol for it
    fp.SetPosition(pcbnew.VECTOR2I_MM(25, 20))
    b.Add(fp)
    pcb = work / "p.kicad_pcb"
    b.Save(str(pcb))
    return pcb


def _pcb_failures(work: Path) -> list[str]:
    others = [s for s in DC._SECTIONS if s != "pcb"]
    return DC.check_board(str(work), intent={}, skip=others)["sections"]["pcb"]["failures"]


def test_a_footprint_with_no_datasheet_stops_the_order_and_the_check(work):
    pcb = _project(work, datasheet="")
    assert F.unsourced_footprints(load(str(pcb)), work) == {"p_lib:Part2": ["J1"]}
    res = _call(F.fab_package, str(pcb))
    assert res["ok"] is False and [b["code"] for b in res["blocked_by"]] == ["unsourced"]
    assert not (work / "fab").exists(), "nothing may be exported while a guessed footprint is on the board"
    assert any("p_lib:Part2 (J1)" in f and "no datasheet" in f for f in _pcb_failures(work))
    assert _call(F.fab_package, str(pcb), waive=["unsourced"])["ok"] is True  # the user's own call


def test_a_tilde_datasheet_counts_as_none(work):
    pcb = _project(work, datasheet="~")
    assert F.unsourced_footprints(load(str(pcb)), work) == {"p_lib:Part2": ["J1"]}


def test_a_package_from_an_older_board_is_flagged(work):
    pcb = _project(work, datasheet="Vendor drawing rev B, page 3")
    assert F.unsourced_footprints(load(str(pcb)), work) == {}
    res = _call(F.fab_package, str(pcb))
    assert res["ok"] is True, res
    man = json.loads((work / "fab" / "jlcpcb" / F.MANIFEST).read_text(encoding="utf-8"))
    assert man["board"] == "p.kicad_pcb" and len(man["board_sha256"]) == 64
    assert F.stale_packages(pcb) == []
    assert not [f for f in _pcb_failures(work) if "fab/" in f or "datasheet" in f]

    b = load(str(pcb))  # the board moves on after the export, as run 1's did
    b.FindFootprintByReference("J1").SetPosition(pcbnew.VECTOR2I_MM(20, 20))
    b.Save(str(pcb))
    assert F.stale_packages(pcb) == ["fab/jlcpcb was made from an older version of the board: run fab_package again"]
    assert "fab/jlcpcb was made from an older version of the board: run fab_package again" in _pcb_failures(work)

    (work / "fab" / "old").mkdir()  # a package from before the record existed
    assert any(m.startswith("fab/old has no record") for m in F.stale_packages(pcb))

    assert _call(F.fab_package, str(pcb))["ok"] is True
    assert [m[:22] for m in F.stale_packages(pcb)] == ["fab/old has no record "]


def test_stock_parts_copied_into_the_project_say_where_they_came_from(work):
    from kicad_mcp import sch_project_more as SPM
    pcb = _project(work, datasheet="")
    stock = "Resistor_SMD:R_0603_1608Metric"
    res = _call(SPM.copy_library_footprint, stock, str(work), "p_lib", new_name="R_local")
    text = Path(res["path"]).read_text(encoding="utf-8")
    assert F.datasheet_of(text) == f"copied from {stock}"
    # a copy of the project's own guessed footprint stays guessed
    _call(SPM.copy_library_footprint, "p_lib:Part2", str(work), "p_lib", new_name="Part2_copy")
    assert F.datasheet_of((work / "p_lib.pretty" / "Part2_copy.kicad_mod").read_text(encoding="utf-8")) == ""

    b = load(str(pcb))
    for ref, fpid, x in (("R1", "p_lib:R_local", 15), ("R2", "Part2_copy", 35)):
        fp = load_footprint(fpid if ":" in fpid else f"p_lib:{fpid}", work)
        fp.SetReference(ref)
        fp.SetPosition(pcbnew.VECTOR2I_MM(x, 15))
        b.Add(fp)
    b.Save(str(pcb))
    assert F.unsourced_footprints(load(str(pcb)), work) == {"p_lib:Part2": ["J1"], "p_lib:Part2_copy": ["R2"]}

    (work / "p_lib.pretty" / "Part2_copy.kicad_mod").unlink()
    assert "p_lib:Part2_copy (library file missing)" in F.unsourced_footprints(load(str(pcb)), work)


def test_a_project_table_entry_for_a_stock_library_is_not_a_project_footprint(work):
    from kicad_mcp.app import FOOTPRINT_DIR
    pcb = _project(work, datasheet="")
    table = work / "fp-lib-table"
    table.write_text(table.read_text(encoding="utf-8").replace(
        "\n)", f'\n\t(lib (name "Resistor_SMD") (type "KiCad") (uri "{(FOOTPRINT_DIR / "Resistor_SMD.pretty").as_posix()}") '
        '(options "") (descr ""))\n)'), encoding="utf-8")
    b = load(str(pcb))
    fp = load_footprint("Resistor_SMD:R_0603_1608Metric", work)
    fp.SetReference("R1")
    fp.SetPosition(pcbnew.VECTOR2I_MM(15, 15))
    b.Add(fp)
    b.Save(str(pcb))
    assert F.unsourced_footprints(load(str(pcb)), work) == {"p_lib:Part2": ["J1"]}


def test_an_unreadable_record_counts_as_none(work):
    pcb = _project(work, datasheet="drawing")
    (work / "fab" / "jlcpcb").mkdir(parents=True)
    (work / "fab" / "jlcpcb" / F.MANIFEST).write_text("{not json", encoding="utf-8")
    assert F.stale_packages(pcb) == ["fab/jlcpcb has no record of the board it was made from: run fab_package "
                                     "again, or delete the folder if it is not an order package"]
