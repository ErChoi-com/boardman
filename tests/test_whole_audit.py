"""Faults found by reading the merged checks together, each on a real schematic or board: a check that judged another
circuit than the one next to it, or a file it had no right to.

- an LED behind a fuse or a bead, or driven by a chip with no model, was judged at 0 A and passed
- a part that is not fitted was still measured
- fab_package deleted whatever stood in out_dir, and stopped with a KeyError at a stackup without copper thickness
"""
from __future__ import annotations

import re
from pathlib import Path

import pcbnew
import pytest
from _validation import HEADER2, outline, schematic

import kicad_mcp  # noqa: F401
from kicad_mcp.checks import design_check as D
from kicad_mcp.output import fab as F
from kicad_mcp.pcb import rules as RU
from kicad_mcp.checks import stress as ST
from kicad_mcp.app import forget
from kicad_mcp.pcb.pcb_models_stackup import set_stackup
from kicad_mcp.design.project import create_project

LED = {"R1": ("Device:R", "330", "Resistor_SMD:R_1206_3216Metric"), "D1": ("Device:LED", "RED"), "J1": HEADER2}


def _unfit(sch, ref):
    p = Path(sch)
    text = p.read_text(encoding="utf-8")
    head = text.rindex("(dnp no)", 0, text.index(f'"Reference" "{ref}"'))
    p.write_text(text[:head] + "(dnp yes)" + text[head + len("(dnp no)"):], encoding="utf-8")


def _led(work, link=None, if_max="5mA"):
    """+5V, through link if there is one, 330 ohm and a red LED to ground: about 9 mA."""
    parts, nets = dict(LED), {"+5V": ["J1.1", "R1.1"], "A": ["R1.2", "D1.2"], "GND": ["D1.1", "J1.2"]}
    if link:
        parts["F1"] = link
        nets |= {"+5V": ["J1.1", "F1.1"], "VF": ["F1.2", "R1.1"]}
    return schematic(work, parts, nets), {"loads": {"+5V": 0.03}, "parts": {"D1": {"if_max": if_max}}}


@pytest.mark.parametrize("link", [None, ("Device:Fuse", "1A"), ("Device:FerriteBead", "600R")], ids=["none", "fuse", "bead"])
def test_an_overloaded_led_fails_behind_a_fuse_or_a_bead_too(work, link):
    sch, it = _led(work, link)
    dc = ST.check_stress(sch, it)["dc_currents"]
    assert dc["checks"]["diode_forward"]["status"] == "failed", dc
    assert 0.006 < abs(dc["currents"]["D1"]) < 0.011, dc["currents"]
    assert dc["checks"]["kcl"]["status"] == "passed", dc["checks"]


def test_a_good_led_behind_a_fuse_passes(work):
    sch, it = _led(work, ("Device:Fuse", "1A"), "20mA")
    assert ST.check_stress(sch, it)["dc_currents"]["checks"]["diode_forward"]["status"] == "passed"


def test_an_led_driven_by_a_chip_without_a_model_is_not_checked(work):
    sch = schematic(work, {**LED, "U1": ("74xGxx:74LVC1G04", "74LVC1G04"), "R1": "100"},
                    {"+3V3": ["J1.1", "U1.5"], "IN": ["U1.2"], "OUT": ["U1.4", "R1.1"], "A": ["R1.2", "D1.2"],
                     "GND": ["D1.1", "J1.2", "U1.3"]})
    it = {"loads": {"+3V3": 0.03}, "parts": {"D1": {"if_max": "5mA"}}}
    dc = ST.check_stress(sch, it)["dc_currents"]
    v = dc["checks"]["diode_forward"]
    assert v["status"] == "not checked" and "D1" in v["why"], v
    assert "D1" not in dc["currents"], dc["currents"]
    said = D.check_board(sch, it)["sections"]["stress"]
    assert any("diode_forward" in w and "D1" in w for w in said["warnings"]), said


def test_a_part_that_is_not_fitted_is_not_judged(work):
    sch, it = _led(work)
    assert ST.check_stress(sch, it)["passed"] is False
    _unfit(sch, "D1")
    res = ST.check_stress(sch, {"loads": it["loads"]})
    assert "D1" not in res["dc_currents"]["currents"] and not [f for f in res["findings"] if f["part"] == "D1"], res
    assert res["dc_currents"]["checks"]["diode_forward"]["status"] == "doesn't apply", res["dc_currents"]


def _board(work) -> str:
    pcb = create_project(str(work / "p"), "p")["board"]
    b = pcbnew.LoadBoard(pcb)
    outline(b)
    pcbnew.SaveBoard(pcb, b)
    forget(pcb)
    return pcb


def test_fab_package_leaves_other_peoples_files_alone(work):
    """Catches: out_dir replaced whatever is in it. A package made here is still replaced, with an old note in it too."""
    pcb, out = _board(work), work / "Documents"
    out.mkdir()
    (out / "thesis.txt").write_text("years of work")
    with pytest.raises(ValueError, match="thesis.txt"):
        F.fab_package(pcb, out_dir=str(out), waive=["all"])
    assert (out / "thesis.txt").read_text() == "years of work"
    own = work / "order"
    for _ in range(2):
        assert F.fab_package(pcb, out_dir=str(own), waive=["all"])["ok"]
    (own / F.OLD_NOTE).write_text("old")
    assert F.fab_package(pcb, out_dir=str(own), waive=["all"])["ok"]
    (own / "my-notes.md").write_text("mine")
    with pytest.raises(ValueError, match="my-notes.md"):
        F.fab_package(pcb, out_dir=str(own), waive=["all"])
    assert (own / "my-notes.md").read_text() == "mine"


def test_a_stackup_without_copper_thickness_is_not_checked(work):
    pcb = _board(work)
    set_stackup(pcb, copper_layers=2)
    p = Path(pcb)
    text = p.read_text(encoding="utf-8")
    new, n = re.subn(r'(\(layer "[FB]\.Cu"\s*\(type "copper"\))\s*\(thickness [\d.]+\)', r"\1", text)
    assert n == 2, n
    p.write_text(new, encoding="utf-8")
    forget(pcb)
    limits, why = RU.fab_limits(pcb, "jlcpcb")
    assert limits is None and "thickness" in why, (limits, why)
    assert F.fab_package(pcb, waive=["all"])["ok"]
    res = F.fab_package(pcb, waive=[c for c in F.CHECKS if c != "fab_limits"])
    assert any("thickness" in n for n in res["not_checked"]), res["not_checked"]
    RU.set_design_rules(pcb, preset="jlcpcb")       # last: saving lets KiCad write the thickness back in


def test_a_package_a_file_manager_showed_is_still_replaced(work):
    pcb, out = _board(work), work / "p" / "fab" / "jlcpcb"
    for name in (".DS_Store", "Thumbs.db", "desktop.ini"):
        assert F.fab_package(pcb, waive=["all"])["ok"]
        (out / name).write_text("x")
        (out / "gerbers" / name).write_text("x")
    assert F.fab_package(pcb, waive=["all"])["ok"]
    assert not list(out.rglob("Thumbs.db"))


def test_a_gerbers_folder_is_no_proof_that_a_package_is_ours(work):
    pcb, mine = _board(work), work / "mine"
    for name in ("gerbers/README.txt", "gerbers/src/rev1.gbr", "gerbers/rev1.gbr", "panel-ORDER.zip"):
        (mine / name).parent.mkdir(parents=True, exist_ok=True)
        (mine / name).write_text("mine")
        with pytest.raises(ValueError, match="did not put there"):
            F.fab_package(pcb, out_dir=str(mine), waive=["all"])
        assert (mine / name).read_text() == "mine"


def test_a_file_put_into_our_gerbers_is_kept_and_an_older_package_is_replaced(work):
    pcb, out = _board(work), work / "p" / "fab" / "jlcpcb"
    assert F.fab_package(pcb, waive=["all"])["ok"]
    (out / "gerbers" / "note.gbr").write_text("mine")
    with pytest.raises(ValueError, match="note.gbr"):
        F.fab_package(pcb, waive=["all"])
    (out / F.MANIFEST).unlink()                     # as made before the manifest
    with pytest.raises(ValueError, match="note.gbr"):
        F.fab_package(pcb, waive=["all"])
    (out / "gerbers" / "note.gbr").unlink()
    assert F.fab_package(pcb, waive=["all"])["ok"]


def test_a_load_that_is_not_fitted_is_left_out_and_the_copper_is_still_checked(work):
    """Catches: the whole copper check stopped with 'loads names J3, which has no pin on +5V'."""
    from test_copper import _hdr, _intent, _proj

    from kicad_mcp.checks.copper_check import check_copper
    sch, _ = _proj(work, [_hdr("J1"), _hdr("J2"), _hdr("J3")], {"J1": (105, 85), "J2": (125, 85), "J3": (145, 85)})
    it = _intent({}, {"+5V": {"J2": 0.1, "J3": 0.2}}, feeds={"+5V": "J1"})
    _unfit(sch, "J3")
    res = check_copper(sch, it)
    assert any("J3 is not fitted" in str(w) for w in res["warnings"]), res["warnings"]
    assert res["findings"], res
    st = ST.check_stress(sch, it)
    assert st["power"]["rails"]["+5V"]["i_a"] == 0.1 and "J3" in st["not_drawn"][0], st["power"]
    said = D.check_board(sch, it)["sections"]
    assert not any("could not run" in f for f in said["copper"]["failures"]), said["copper"]
    assert any("J3 is not fitted" in str(w) for w in said["stress"]["warnings"]), said["stress"]
    _unfit(sch, "J1")
    feed = [f["formula"] for f in check_copper(sch, it)["findings"] if "(feed)" in f["item"]]
    assert feed and all("J1 is not fitted" in f for f in feed), feed
