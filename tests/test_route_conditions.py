"""The board's conditions reach the router as ranges (pcb/route_conditions.py), and the answer says what was reached.

The list is the one the layout reads (kicad_mcp_conditions.json): a quantity, what it is measured on, a lower and an upper bound."""
from __future__ import annotations

import json
from pathlib import Path

import pcbnew
import pytest

from kicad_mcp.app import load
from kicad_mcp.pcb import board as B, pcb_extra, routing as R
from kicad_mcp.pcb import route_conditions as C
from kicad_mcp.pcb.guided_route import route_board

PLAN = {"global": {"time_budget_s": 5}}


def _on(quantity, *nets, **f):
    return {"quantity": quantity, "of": ["net:" + n for n in nets], **f}


@pytest.fixture
def two(board):
    """Two resistors, two nets between them."""
    B.place_footprint(board, "Resistor_SMD:R_0603_1608Metric", "R1", "1k", 110, 110)
    B.place_footprint(board, "Resistor_SMD:R_0603_1608Metric", "R2", "1k", 140, 125)
    R.assign_net(board, "A", ["R1.1", "R2.2"])
    R.assign_net(board, "B", ["R1.2", "R2.1"])
    return board


def _tracks(brd, net):
    return [t for t in load(brd).GetTracks() if t.GetNetname() == net]


def test_each_quantity_is_kept_and_reported(two):
    r = route_board(two, plan=PLAN, conditions=[_on("track width", "A", lower=0.6, upper=0.8, why="heater"), _on("wire length", "A", upper=60), _on("layer", "A", upper=1),
                                                _on("clearance", "B", lower=0.4), _on("area", "B", outside=[120, 100, 130, 118])])
    assert r["failed"] == []
    rows = {(c["quantity"], *c["of"]): c for c in r["conditions"]}
    assert all(c.get("ok", True) for c in rows.values()), rows
    assert rows["track width", "A"]["value"] >= 0.6 and "heater" in rows["track width", "A"]["set_by"][0]
    assert {t.GetLayerName() for t in _tracks(two, "A")} == {"F.Cu"} and 0 < rows["wire length", "A"]["value"] <= 60
    box = pcbnew.BOX2I(pcbnew.VECTOR2I_MM(120, 100), pcbnew.VECTOR2I_MM(10, 18))
    assert not any(t.HitTest(box, False) for t in _tracks(two, "B"))


def test_a_net_gets_the_bigger_vias_it_asks_for(two):
    pcb_extra.add_keepout(two, [[124, 99], [126, 99], [126, 151], [124, 151]], layers=["F.Cu"])       # a wall: both have to change layer
    r = route_board(two, plan=PLAN, conditions=[_on("via size", "B", lower=1.1)])
    size = {n: {v.GetWidth(v.TopLayer()) for v in _tracks(two, n) if v.GetClass() == "PCB_VIA"} for n in "AB"}
    assert r["failed"] == [] and size["B"] == {1_100_000} and max(size["A"]) < 1_100_000 and r["conditions"][0]["ok"]


def test_the_list_beside_the_board_counts_and_only_narrows(two):
    """The project's file and the call's list hold together: the highest lower bound and the lowest upper one."""
    Path(two).with_name(C.FILE).write_text(json.dumps({"version": 1, "conditions": [
        _on("track width", "A", lower=0.5), {"quantity": "gap", "of": ["R1", "R2"], "lower": 3}]}))
    r = route_board(two, plan=PLAN, conditions=[_on("track width", "*", lower=0.3)])
    row = {c["of"][0]: c for c in r["conditions"]}
    assert (row["A"]["lower"], row["B"]["lower"]) == (0.5, 0.3) and all(c["ok"] for c in r["conditions"])
    before = Path(two).read_bytes()
    with pytest.raises(ValueError, match=r"can't hold together: track width of A at least 0.5 .* at most 0.4 .*thin"):
        route_board(two, plan=PLAN, ripup="all", conditions=[_on("track width", "A", upper=0.4, why="thin")])
    assert Path(two).read_bytes() == before


def test_no_conditions_change_nothing(two):
    plan = {"nets": {"A": {"width": 0.4}}}
    assert C.into(plan, [], load(two)) == (plan, {}) and "conditions" not in route_board(two, plan=PLAN)


def test_a_wish_gives_way_to_what_must_hold():
    got = C.ranges([_on("wire length", "A", upper=10, hard=False), _on("wire length", "A", lower=20)], {"A"})
    assert got["wire length", ("A",)]["lower"] == 20 and "upper" not in got["wire length", ("A",)]


@pytest.mark.parametrize("entry, says", [
    (_on("speed", "A", upper=3), "quantity on nets must be one of track width"), (_on("length difference", "A", upper=3), "measured on 2 net"),
    (_on("track width", "A"), "a lower or an upper bound"), (_on("track width", "A", lower=-1), "0 or more"), (_on("area", "A", outside=[3, 0, 1, 2]), "needs outside")])
def test_a_wrong_entry_is_named_with_what_it_wants(entry, says):
    with pytest.raises(ValueError, match=rf"conditions\[1\].*{says}"):
        C.read([_on("clearance", "A", lower=0.2), entry])
