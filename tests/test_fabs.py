"""The fabs are data: a second one from its own published limits works through the same tools, a project can bring its
own, and what an entry lacks is said, never filled in from another fab."""
from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pcbnew
import pytest

import kicad_mcp  # noqa: F401
from kicad_mcp.pcb import fabs as FB, rules as RU
from kicad_mcp.explore import finish as F
from kicad_mcp.app import load
from kicad_mcp.output.fab import fab_package
from kicad_mcp.design.netlist_design import design_from_netlist

NET = """R1 R 1k 0805
C1 C 100n 0805
J1 Connector_Generic:Conn_01x02 IN Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical

IN: J1.1 R1.1
OUT: R1.2 C1.1
GND: C1.2 J1.2"""


def test_each_entry_says_where_its_numbers_come_from():
    """At least two fabs that really differ, each with limits read from its own pages; one without says so."""
    every = FB.fabs()
    known = {n: e for n, e in every.items() if e.get("limits")}
    assert len(known) >= 2 and FB.DEFAULT in known
    for name, e in known.items():
        assert e["source"].startswith("https://") and "read on 20" in e["source"], name
        for row in e["limits"]:
            assert row["min_via_diameter_mm"] >= row["min_through_hole_mm"] + 2 * row["min_via_annular_width_mm"] - 1e-9, name
    two = [next(r for r in e["limits"] if r["layers"] == 2 and r["oz"] == 1) for e in known.values()]
    assert len({r["min_track_width_mm"] for r in two}) > 1
    assert all("limits" in e or "limits" in e["notes"] for e in every.values())


def _thinnest(pcb) -> int:
    """The thinnest track; a via has a width for each layer, and asking for one without a layer is an error in KiCad."""
    return min(t.GetWidth() for t in load(str(pcb)).GetTracks() if t.Type() == pcbnew.PCB_TRACE_T)


def test_a_board_is_finished_and_ordered_at_another_fab(work):
    """One word changes the fab: its rules, its track width and its files, with no order papers it doesn't take."""
    design_from_netlist(str(work / "b"), "b", NET)
    pcb = work / "b" / "b.kicad_pcb"
    r = F.finish_board(str(pcb), fab="OSHPark", tries=1, order_files=True)
    assert r["ok"] and r["fab"] == "oshpark" and r["order"]["ok"], r
    least = FB.fab("oshpark")["limits"][0]
    ds = load(str(pcb)).GetDesignSettings()
    assert ds.m_TrackMinWidth >= least["min_track_width_mm"] * 1e6 - 1 and ds.m_CopperEdgeClearance >= 0.381e6 - 1
    assert _thinnest(pcb) >= least["min_track_width_mm"] * 1e6 - 1
    assert any("assembly" in n for n in r["order"]["notes"]) and not list((pcb.parent / "fab").rglob("*bom*"))
    with zipfile.ZipFile(next((pcb.parent / "fab").rglob("*.zip"))) as z:
        assert any(n.endswith((".drl", ".gtl", ".gbr")) for n in z.namelist())


def test_a_project_brings_its_own_fab(work):
    """boardman_fabs.json beside the board adds one and changes one name by name, for finish_board's copies too."""
    design_from_netlist(str(work / "b"), "b", NET)
    pcb = str(work / "b" / "b.kicad_pcb")
    own = work / "b" / FB.OWN
    own.write_text(json.dumps({
        "Mill": {"source": "measured", "preset": {"min_track_width_mm": 0.4, "min_clearance_mm": 0.3},
                 "limits": [{"layers": 2, "oz": 1, "min_track_width_mm": 0.4}], "order": {"assembly": False}},
        "jlcpcb": {"silk": {"text_mm": 2.0}, "preset": {"min_track_width_mm": 0.25}}}), encoding="utf-8")
    jlc, was = FB.fab("jlcpcb", pcb), FB.fab("jlcpcb")
    assert jlc["silk"] == {**was["silk"], "text_mm": 2.0} and jlc["limits"] == was["limits"]
    assert jlc["preset"] == {**was["preset"], "min_track_width_mm": 0.25}
    r = F.finish_board(pcb, fab="mill", tries=1, order_files=True)
    assert r["ok"] and r["order"]["ok"] and any("Mill has no assembly" in n for n in r["order"]["notes"]), r
    assert _thinnest(pcb) >= 0.4e6


def test_a_slip_in_an_own_fab_is_told(board):
    """A name nothing reads would pass for a check that was made."""
    own = Path(board).parent / FB.OWN
    for bad, say in (('{"mill": {"tracks": 1}}', "'mill' must be an object with some of"), ("{", "not valid JSON"), ("[]", "must be"),
                     ('{"mill": {"limits": [{"layers": 2, "oz": 1, "min_track_mm": 0.8}]}}', "mill.limits has ..min_track_mm"),
                     ('{"mill": {"limits": [{"layers": 2}]}}', "needs layers and oz"), ('{"mill": {"silk": 1}}', "silk must be an object")):
        own.write_text(bad, encoding="utf-8")
        with pytest.raises(ValueError, match=say):
            FB.fab("mill", board)


def test_what_a_fab_lacks_is_said(board):
    """An unknown fab, one with no rules to give, and more copper layers than it makes."""
    with pytest.raises(ValueError, match="unknown fab 'acme'.*oshpark"):
        FB.fab("acme", board)
    with pytest.raises(ValueError, match="'generic' has no preset"):
        FB.fab("generic", board, needs="preset")
    b = load(board)
    b.SetCopperLayerCount(8)
    b.Save(board)
    lim, why = RU.fab_limits(board, "oshpark")
    assert lim is None and "up to 6 copper layers, this board has 8" in why
    assert not fab_package(board, fab="oshpark")["ok"]


def test_no_limits_are_borrowed_from_another_board_kind(board):
    """OSH Park makes four layers in 1 oz only: its 2 oz two-layer row is not what a 2 oz four-layer board is held to."""
    from kicad_mcp.pcb.pcb_models_stackup import set_stackup
    set_stackup(board, copper_layers=4, copper_thickness_mm=0.07)
    lim, why = RU.fab_limits(board, "oshpark")
    assert lim is None and "no limits on record for oshpark with 4 copper layers, 2 oz" in why
