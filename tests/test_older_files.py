"""Designs that KiCad 6 and 7 wrote. Of 115 projects by other people, 74 were in their form, and half of the schematic tools stopped at
"has no top-level uuid" or saw nothing on the sheet.

The mistakes worth catching: a part that loses its reference, value or net when its file is brought to today's form, a sheet left behind in
the old one while the root's list of references is gone, and a change of the files that nobody asked for."""
from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path

import pytest

from kicad_mcp import app
from kicad_mcp.design.batch import sch_apply
from kicad_mcp.kicad import older, sexpr as S
from kicad_mcp.design.project import create_project
from kicad_mcp.kicad.files import read_text, write_text
from kicad_mcp.output.exports import upgrade_files
from kicad_mcp.pcb.pcb_models_stackup import get_stackup_layers
from kicad_mcp.sch import netlist, schematic as SC
from kicad_mcp.sch.hierarchy import list_sheets
from kicad_mcp.sch.schematic import list_schematic_symbols, set_symbol_field
from kicad_mcp.sch.schematic_extra import lint_schematic
from kicad_mcp.sch.sch_units_buses import bus_members, list_buses
from kicad_mcp.sch.sheets import symbol_places

KICAD6 = Path(__file__).parent / "data" / "kicad6"      # one sheet drawn twice, a bus with a name, +3V3 with the value "+3.3V"


@pytest.fixture
def two(tmp_path) -> Path:
    shutil.copytree(KICAD6, tmp_path / "p")
    return tmp_path / "p" / "two_channels.kicad_sch"


def connections(sch) -> tuple:
    comps, nets = netlist.read(str(sch))
    return ({c["ref"]: (c["value"], c["footprint"], c["uuid"], c["sheet_names"]) for c in comps},
            {n["name"]: sorted(n["nodes"]) for n in nets})


def formats(folder: Path) -> set[bool]:
    return {older.is_older(f, f.read_text(encoding="utf-8")) for f in folder.glob("*.kicad_sch")}


def call(name, **args):
    return json.loads("".join(b.text for b in asyncio.run(app.mcp.call_tool(name, args))))


def test_what_only_looks_sees_everything_and_changes_nothing(two):
    was = {f: f.read_bytes() for f in two.parent.iterdir()}
    sheets = list_sheets(str(two))
    assert [(Path(s["file"]).name, s["name"]) for s in sheets] == [("two_channels.kicad_sch", "Root"), ("channel.kicad_sch", "left"), ("channel.kicad_sch", "right")]
    assert {"R1", "#PWR01"} == {s["ref"] for s in list_schematic_symbols(str(two))}
    assert set(symbol_places(two)) == {"R1", "R2", "R3"}
    assert lint_schematic(str(two))["sheets"] == 2          # files
    assert [b["members"] for b in list_buses(str(two))["bus_labels"]] == [["A.P", "A.N"], ["B.P", "B.N"]]
    assert {f: f.read_bytes() for f in two.parent.iterdir() if f in was} == was


@pytest.mark.parametrize("first", ["two_channels.kicad_sch", "channel.kicad_sch"])
def test_the_first_edit_brings_every_sheet_forward_and_keeps_every_part(two, first):
    """Whichever sheet it is: KiCad 6 keeps the references of all of them in the root's file."""
    parts, nets = connections(two)
    ref = "R1" if first.startswith("two") else "R2"
    was = {f.name: f.read_bytes() for f in two.parent.glob("*.kicad_sch")}
    got = call("set", symbol_field={"schematic_path": str(two.parent / first), "ref": ref, "field": "MPN", "value": "X1"})
    assert formats(two.parent) == {False}
    assert connections(two) == (parts, nets)
    assert got["brought_forward"]["files"] == ["channel.kicad_sch", "two_channels.kicad_sch"]
    copies = two.parent / "outputs" / "upgrade_backup" / "format_20211123"
    assert {f.name: f.read_bytes() for f in copies.iterdir()} == was
    again = call("set", symbol_field={"schematic_path": str(two.parent / first), "ref": ref, "field": "MPN", "value": "X2"})
    assert "brought_forward" not in again


def test_upgrade_files_takes_the_whole_project(two):
    """kicad-cli alone left the references in the old root: both channels' parts came out as R2."""
    parts, nets = connections(two)
    assert set(parts) == {"R1", "R2", "R3"} and parts["R3"][0] == "4k7" and "+3V3" in nets
    got = upgrade_files(str(two))
    assert got["upgraded"] and len(got["files"]) == 2 and formats(two.parent) == {False}
    assert connections(two) == (parts, nets)
    tree = S.parse(read_text(two))
    assert [S.first(p, "page")[1] for s in S.find(tree, "sheet") for p in S.walk(s, "path")] == ["2", "3"]


@pytest.mark.parametrize("ops, dry", [([{"op": "set_field", "ref": "R1", "field": "MPN", "value": "X"}], True),
                                      ([{"op": "set_field", "ref": "R1", "field": "MPN", "value": "X"}, {"op": "set_field", "ref": "R9", "field": "MPN", "value": "X"}], False),
                                      ([{"op": "sheet", "name": "more", "file": "more.kicad_sch", "at": [150, 50]}], True)])
def test_a_batch_that_is_taken_back_leaves_every_sheet_as_it_was(two, ops, dry):
    was = {f: f.read_bytes() for f in two.parent.glob("*.kicad_sch")}
    if dry:
        sch_apply(str(two), ops, dry_run=True)
    else:
        with pytest.raises(RuntimeError, match="R9"):
            sch_apply(str(two), ops)
    assert {f: f.read_bytes() for f in two.parent.glob("*.kicad_sch")} == was


def test_an_older_board_is_read_too(tmp_path):
    board = tmp_path / "b.kicad_pcb"
    board.write_text('(kicad_pcb (version 20211014) (generator pcbnew)\n\n  (general\n    (thickness 1.2)\n  )\n\n  (paper "A4")\n  (layers\n    (0 "F.Cu" signal)\n'
                     '    (31 "B.Cu" signal)\n    (44 "Edge.Cuts" user)\n  )\n\n  (setup\n    (pad_to_mask_clearance 0)\n  )\n\n  (net 0 "")\n)\n', encoding="utf-8")
    was = board.read_bytes()
    got = get_stackup_layers(str(board))
    assert (got["copper_layers"], got["board_thickness_mm"], board.read_bytes() == was) == (2, 1.2, True)


@pytest.mark.parametrize("label, members", [("D[2..0]+", ["D2+", "D1+", "D0+"]), ("X{PAIR Q}", ["X.P", "X.N", "X.Q"]), ("{~{INT} CLK}", ["~{INT}", "CLK"]),
                                            ("HDMI{D+[0..1],CK+}", ["HDMI.D+0", "HDMI.D+1", "HDMI.CK+"])])
def test_bus_names_as_people_write_them(label, members):
    assert bus_members(label, {"PAIR": ["P", "N"]}) == members


@pytest.mark.parametrize("net", ["~{RESET}", "ESP0{slash}STAT", "D[0..3]_N"])
def test_what_is_no_bus_to_kicad(net):
    with pytest.raises(ValueError):
        bus_members(net)


@pytest.mark.parametrize("name, args", [("list", {"schematic_symbols": {"schematic_path": "old.sch"}}), ("get", {"netlist": {"schematic_path": "old.sch"}}),
                                        ("check", {"lint": {"schematic_path": "old.sch"}}), ("check", {"board": {"path": ""}})])
def test_a_kicad_5_schematic_is_named_not_read_as_empty(tmp_path, name, args):
    """It came back as a sheet with no parts and a netlist with no nets."""
    (tmp_path / "old.sch").write_text("EESchema Schematic File Version 4\nEELAYER 30 0\nEELAYER END\n$Descr A4 11693 8268\n$EndDescr\n$EndSCHEMATC\n", encoding="utf-8")
    (kind, inner), = args.items()
    (arg, file), = inner.items()
    with pytest.raises(Exception, match="KiCad 5"):
        call(name, **{kind: {arg: str(tmp_path / file)}})


def test_a_kicad_5_library_is_read_and_not_written(work):
    """A project brought forward from KiCad 5 still names its .lib files: reading one said that it was a schematic, and broke off the
    refresh of every symbol."""
    from kicad_mcp.sch.sch_graphics_variants import update_symbol_from_library
    p = create_project(str(work / "five"), "five")
    root = Path(p["project"]).parent
    (root / "old.lib").write_text("EESchema-LIBRARY Version 2.4\n#encoding utf-8\n#\n# THING\n#\nDEF THING U 0 40 Y Y 1 F N\nF0 \"U\" 0 150 50 H V C CNN\n"
                                  "F1 \"THING\" 0 -150 50 H V C CNN\nF2 \"\" 0 0 50 H I C CNN\nF3 \"\" 0 0 50 H I C CNN\nDRAW\n"
                                  "S -100 100 100 -100 0 1 0 f\nX IN 1 -200 0 100 R 50 50 1 1 I\nX OUT 2 200 0 100 L 50 50 1 1 O\nENDDRAW\nENDDEF\n#\n#End Library\n",
                                  encoding="utf-8")
    (root / "sym-lib-table").write_text('(sym_lib_table\n  (lib (name "old")(type "Legacy")(uri "${KIPRJMOD}/old.lib")(options "")(descr ""))\n)\n', encoding="utf-8")
    ref = SC.add_symbol(p["schematic"], "old:THING", 101.6, 101.6)["ref"]
    assert {(q["name"], q["type"]) for q in SC.get_symbol_pins(p["schematic"], ref)} == {("IN", "input"), ("OUT", "output")}
    assert update_symbol_from_library(p["schematic"])["missing"] == []
    was = (root / "old.lib").read_bytes()
    with pytest.raises(ValueError, match="KiCad 5 symbol library"):
        write_text(root / "old.lib", "(kicad_symbol_lib)")
    assert (root / "old.lib").read_bytes() == was


def test_a_board_of_todays_form_is_not_called_brought_forward(work):
    """A board that KiCad 10 had written was copied away as an older one at its first edit, and the answer said so."""
    from kicad_mcp.kicad import older
    from kicad_mcp.pcb.board import set_board_outline
    p = create_project(str(work / "new"), "new")
    set_board_outline(p["board"], 100, 100, 30, 20)
    told = older.TOLD.set([])
    try:
        set_board_outline(p["board"], 100, 100, 40, 20)
        assert older.TOLD.get() == []
    finally:
        older.TOLD.reset(told)
    assert not (Path(p["project"]).parent / "outputs").exists()
