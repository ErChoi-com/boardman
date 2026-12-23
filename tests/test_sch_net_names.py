"""Every name on a net is listed, not only the two KiCad's ERC reports."""
from __future__ import annotations

import itertools
from pathlib import Path

import kicad_mcp  # noqa: F401
from kicad_mcp import hierarchy as H
from kicad_mcp import schematic as SC
from kicad_mcp.cli_tools import run_erc
from kicad_mcp.project import create_project
from kicad_mcp.sch_net_names import names_of_one_kind, net_names

_n = itertools.count()


def _fresh(work):
    return create_project(str(work / f"n{next(_n)}"), "t")["schematic"]


def _net_with(nets, pin):
    return next(n for n in nets if pin in n["pins"])


def test_two_globals_behind_a_local_name_are_both_listed(work):
    """Global GA and GB joined on a net that also has the local label LED_A: KiCad's ERC gives one
    warning naming two of the three; the list has all three and names the two globals as a pair."""
    sch = _fresh(work)
    SC.add_symbol(sch, "Device:R", 50.8, 50.8, ref="R1")
    SC.add_symbol(sch, "Device:R", 101.6, 50.8, ref="R2")
    SC.label_pin(sch, "R1.1", "LED_A")
    SC.label_pin(sch, "R1.1", "GA", kind="global", stub_mm=7.62)
    SC.label_pin(sch, "R1.1", "GB", kind="global", stub_mm=12.7)
    SC.label_pin(sch, "R2.1", "GB", kind="global")
    SC.label_pin(sch, "R1.2", "ALONE")
    SC.label_pin(sch, "R2.2", "ALONE2")

    told = [d for d in run_erc(sch, max_items=1000)["details"] if d["type"] == "multiple_net_names"]
    assert len(told) == 1 and sum(n in str(told[0]) for n in ("GA", "GB", "LED_A")) == 2, told   # KiCad: two of three

    nets = net_names(sch)["nets"]
    n = _net_with(nets, "R1.1")
    assert n["pins"] == ["R1.1", "R2.1"], n
    assert sorted({(e["kind"], e["name"]) for e in n["names"]}) == [("global", "GA"), ("global", "GB"), ("local", "LED_A")]
    assert n["net"] in ("/GA", "GA", "/GB", "GB"), n["net"]
    assert [(e["kind"], e["name"]) for e in _net_with(nets, "R1.2")["names"]] == [("local", "ALONE")]
    assert names_of_one_kind(sch) == [{"net": n["net"], "kind": "global", "names": ["GA", "GB"]}]


def test_power_symbols_sheet_pins_and_a_rail_named_locally(work):
    """Two power symbols on one net are a pair; a rail with one local name is not; a sheet pin and
    the hierarchical label inside are one name, and what hangs on the pin in the parent is on the
    child's net."""
    sch = _fresh(work)
    SC.add_symbol(sch, "Device:R", 50.8, 50.8, ref="R1")
    SC.add_symbol(sch, "Device:R", 101.6, 50.8, ref="R2")
    SC.connect_power(sch, "R1.1", "+3V3")
    SC.label_pin(sch, "R1.1", "VDD", stub_mm=7.62)
    SC.connect_power(sch, "R2.1", "+5V")
    assert names_of_one_kind(sch) == []
    n = _net_with(net_names(sch)["nets"], "R1.1")
    assert sorted((e["kind"], e["name"]) for e in n["names"]) == [("local", "VDD"), ("power", "+3V3")], n

    SC.connect_power(sch, "R2.1", "+1V8")
    assert names_of_one_kind(sch) == [{"net": _net_with(net_names(sch)["nets"], "R2.1")["net"], "kind": "power",
                                       "names": ["+1V8", "+5V"]}]

    child = H.add_sheet(sch, "sub", x_mm=150, y_mm=50)["file"]
    SC.add_symbol(child, "Device:R", 50.8, 50.8, ref="R3")
    SC.label_pin(child, "R3.1", "IN", kind="hierarchical")
    pin = H.add_sheet_pin(sch, "sub", "IN")
    xy = H.sheet_pin_xy(sch, "sub.IN")
    SC.add_wire(sch, [[xy["x_mm"], xy["y_mm"]], [xy["x_mm"] - 5.08, xy["y_mm"]]])
    SC.add_label(sch, "FEED", xy["x_mm"] - 5.08, xy["y_mm"])
    SC.label_pin(sch, "R1.2", "FEED")
    n = _net_with(net_names(sch)["nets"], "R3.1")
    assert n["pins"] == ["R1.2", "R3.1"], (n, pin)
    assert sorted((e["kind"], e["name"]) for e in n["names"]) == [
        ("hierarchical", "IN"), ("local", "FEED"), ("local", "FEED"), ("sheet_pin", "IN")], n
    assert not [p for p in names_of_one_kind(sch) if p["kind"] != "power"]


def test_ports_of_two_sheets_wired_together_and_one_name_spelt_two_ways_are_no_pair(work):
    """Found on KiCad's demo projects: a port VOUT of one sheet wired to VIN of another is ordinary
    (ERC says nothing), and VPP/MCLR is the same name as VPP{slash}MCLR. A local label and a global
    label of one text are one net in KiCad, and one name here."""
    sch = _fresh(work)
    for name, x, port in (("a", 100, "VOUT"), ("b", 180, "VIN")):
        child = H.add_sheet(sch, name, x_mm=x, y_mm=50)["file"]
        SC.add_symbol(child, "Device:R", 50.8, 50.8, ref=f"R{1 if name == 'a' else 2}")
        SC.label_pin(child, f"R{1 if name == 'a' else 2}.1", port, kind="hierarchical")
        H.add_sheet_pin(sch, name, port, side="right" if name == "a" else "left")
    a, b = H.sheet_pin_xy(sch, "a.VOUT"), H.sheet_pin_xy(sch, "b.VIN")
    SC.add_wire(sch, [[a["x_mm"], a["y_mm"]], [b["x_mm"], a["y_mm"]], [b["x_mm"], b["y_mm"]]])
    n = _net_with(net_names(sch)["nets"], "R1.1")
    assert n["pins"] == ["R1.1", "R2.1"], n
    assert sorted((e["kind"], e["name"]) for e in n["names"]) == [
        ("hierarchical", "VIN"), ("hierarchical", "VOUT"), ("sheet_pin", "VIN"), ("sheet_pin", "VOUT")], n
    assert names_of_one_kind(sch) == []

    sch = _fresh(work)
    SC.add_symbol(sch, "Device:R", 50.8, 50.8, ref="R1")
    SC.add_symbol(sch, "Device:R", 101.6, 50.8, ref="R2")
    SC.label_pin(sch, "R1.1", "VPP/MCLR")
    SC.label_pin(sch, "R1.1", "VPP{slash}MCLR", stub_mm=7.62)
    SC.label_pin(sch, "R1.2", "X")
    SC.label_pin(sch, "R2.2", "X", kind="global")
    assert names_of_one_kind(sch) == []
    assert _net_with(net_names(sch)["nets"], "R1.2")["pins"] == ["R1.2", "R2.2"]   # KiCad joins local X with global X


def test_a_loose_local_label_does_not_take_the_net_of_its_namesake_on_another_sheet(work):
    """Local labels of one text on two sheets are two nets. A label Q on a wire that reaches no pin
    in a sub-sheet must not be filed on the root's Q (and bring a second name of its wire along)."""
    sch = _fresh(work)
    SC.add_symbol(sch, "Device:R", 50.8, 50.8, ref="R1")
    SC.label_pin(sch, "R1.1", "Q")
    child = H.add_sheet(sch, "sub", x_mm=150, y_mm=50)["file"]
    SC.add_symbol(child, "Device:R", 50.8, 50.8, ref="R2")
    SC.label_pin(child, "R2.1", "KEEP")
    SC.add_wire(child, [[101.6, 101.6], [127.0, 101.6]])          # a loose wire with two names
    SC.add_label(child, "Q", 104.14, 101.6)
    SC.add_label(child, "OTHER", 116.84, 101.6)
    out = net_names(sch)
    root_q = _net_with(out["nets"], "R1.1")
    assert [(e["kind"], e["name"], e["sheet"]) for e in root_q["names"]] == [("local", "Q", Path(sch).name)], root_q
    assert sorted((u["name"], u["why"]) for u in out["unplaced"]) == [("OTHER", "it reaches no pin"),
                                                                     ("Q", "it reaches no pin")], out["unplaced"]
    assert names_of_one_kind(sch) == []
