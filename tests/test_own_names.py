"""A part's name is the one it has in this design. Its text holds a Reference, left there by the last save, and under (instances) the
reference it has in each design and place; KiCad goes by the second. On one design in six of 60 by other people the two differ: the
tools called another part R4 than KiCad did, and an edit of R4 went to it.

Fails if a tool finds or changes a part by the name left on it, or gives it a number that is not free."""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.design.project import create_project
from kicad_mcp.design.redraw import redraw_schematic
from kicad_mcp.design.sync import get_netlist
from kicad_mcp.sch import schematic as SC
from kicad_mcp.sch.hierarchy import add_sheet
from kicad_mcp.sch.schematic_extra import annotate_schematic


def _design(work):
    """Sheet `psu` with R1 at (50.8, 50.8) and R2 at (101.6, 50.8), whose text calls them R2 and R?, as another design left it."""
    root = create_project(str(work / "d"), "d")["schematic"]
    add_sheet(root, "psu")
    psu = str(Path(root).with_name("psu.kicad_sch"))
    for ref, x in (("R1", 50.8), ("R2", 101.6)):
        SC.add_symbol(psu, "Device:R", x, 50.8, ref=ref, value="1k")
    SC.label_pin(psu, "R1.1", "ONE"), SC.label_pin(psu, "R2.1", "TWO")
    text = Path(psu).read_text(encoding="utf-8")
    text = text.replace('"Reference" "R2"', '"Reference" "R?"').replace('"Reference" "R1"', '"Reference" "R2"')
    other = '(instances (project "older" (path "/aaaaaaaa-1111-4111-8111-111111111111" (reference "R9") (unit 1)))'
    Path(psu).write_text(text.replace("(instances", other, 1), encoding="utf-8")
    return root, psu


def _nets(root):
    return {n["name"]: n["pins"] for n in get_netlist(root)["nets"] if not n["name"].startswith("unconnected")}


def test_the_part_that_kicad_calls_r2_is_changed(work):
    root, psu = _design(work)
    assert _nets(root) == {"/psu/ONE": ["R1.1"], "/psu/TWO": ["R2.1"]}
    SC.set_symbol_field(psu, "R2", "Value", "47k")
    SC.label_pin(psu, "R2.2", "MORE")
    assert _nets(root) == {"/psu/ONE": ["R1.1"], "/psu/TWO": ["R2.1"], "/psu/MORE": ["R2.2"]}
    placed = {SC._prop(t, "Reference"): (SC._prop(t, "Value"), SC._sym_summary(t)["x_mm"]) for _, _, t in SC.Sch(psu).placed()}
    assert placed == {"R1": ("1k", 50.8), "R2": ("47k", 101.6)}, placed


def test_numbering_leaves_numbered_parts_alone(work):
    root, psu = _design(work)
    assert annotate_schematic(root)["renamed"] == 0 and set(_nets(root)) == {"/psu/ONE", "/psu/TWO"}
    assert SC.add_symbol(psu, "Device:R", 152.4, 50.8)["ref"] == "R3"


def test_a_redraw_leaves_a_sheet_of_several_projects_whose_names_differ(work):
    """A sheet in a folder that five keyboards draw from: the redraw ended in "KeyError: 'J2.T'", a name of the last save."""
    root, psu = _design(work)
    shared = work / "shared" / "psu.kicad_sch"
    shared.parent.mkdir()
    Path(psu).rename(shared)
    Path(root).write_text(Path(root).read_text(encoding="utf-8").replace('"psu.kicad_sch"', '"../shared/psu.kicad_sch"'), encoding="utf-8")
    assert _nets(root) == {"/psu/ONE": ["R1.1"], "/psu/TWO": ["R2.1"]}
    before = shared.read_bytes()
    with pytest.raises(ValueError, match="psu.kicad_sch: .*another name in this design"):
        redraw_schematic(root)
    assert shared.read_bytes() == before
