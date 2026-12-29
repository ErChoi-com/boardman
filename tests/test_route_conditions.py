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
    assert C.into(plan, [], load(two)) == (plan, []) and "conditions" not in route_board(two, plan=PLAN)


@pytest.fixture
def four(board):
    """Four layers with GND on the second one, and nets with a sheet path, a supply, a pair and three of a bus. -> what the router makes of a plan and conditions."""
    from kicad_mcp._copper.pcb.guided import plan as P, session
    from kicad_mcp._copper.pcb.v2 import classify, constraints
    from kicad_mcp._copper.project import Project
    R.set_copper_layers(board, 4)
    for k, net in enumerate(("/io/A", "/io/PWR_X", "+5V", "USB_DP", "USB_DN", "/D0", "/D1", "/D2", "GND", "/io/X", "/mcu/X")):
        for x, side in ((110, "a"), (140, "b")):
            B.place_footprint(board, "Resistor_SMD:R_0603_1608Metric", f"R{k}{side}", "1k", x, 102 + 3 * k)
        R.assign_net(board, net, [f"R{k}a.2", f"R{k}b.1"])
    R.add_zone(board, "GND", layer="In1.Cu")
    model = session.load_board(Project.from_board(board))[0]

    def of(*entries, plan=None, given=()):
        limited, _ = C.into(plan, C.read(list(entries)), load(board), given)
        cfg = P.resolve(model, limited)
        cons = constraints.resolve(model, cfg, cfg.x)
        width = classify.widths(model, cfg, cfg.x, classify._roles(model, cfg, cfg.x, [])[0])
        return cfg, cons, width
    of.board, of.layers = board, model.layers
    return of


def test_a_lower_width_never_makes_a_track_thinner(four):
    """What the router gives a supply or a pair by itself stays, unless the condition asks for more."""
    _, _, was = four()
    cfg, _, now = four(_on("track width", "*", lower=0.21), plan={"nets": None})
    assert was["+5V"][0] > was["/io/A"][0] and {n: w[0] for n, w in now.items()} == {n: max(w[0], 0.21) for n, w in was.items()}
    assert all(neck >= 0.21 for _w, neck in now.values()) and not cfg.nets["GND"].explicit
    _, _, now = four(_on("track width", "+5V", upper=0.3))
    assert now["+5V"][0] == 0.3


def test_layers_are_taken_from_those_the_net_has(four):
    """The ground plane isn't opened by a condition, nor a layer the plan leaves out; none left is said."""
    names = lambda cfg: [four.layers[l] for l in cfg.nets["/io/A"].layers_ok]      # noqa: E731
    assert "In1.Cu" not in names(four()[0]) and names(four(_on("layer", "/io/A", lower=2))[0]) == names(four()[0])[1:]
    assert names(four(_on("layer", "A", upper=3), plan={"global": {"layers": ["top", "bottom"]}})[0]) == ["F.Cu"]
    with pytest.raises(Exception, match="no copper layer is left for /io/A"):
        four(_on("layer", "A", upper=1), plan={"nets": {"/io/A": {"layers": ["B.Cu"]}}})


@pytest.mark.parametrize("name", ["/io/PWR_*", "PWR_X", "/io/PWR_X"])
def test_a_plan_for_the_same_net_only_gets_narrower(four, name):
    """However the plan names the net."""
    cfg, _, width = four(_on("track width", "PWR_X", lower=0.5), _on("wire length", "PWR_X", upper=60), _on("area", "PWR_X", outside=[5, 5, 6, 6]),
                         plan={"nets": {name: {"width": 1.2, "neck": False, "max_length": 40, "avoid": [[0, 0, 1, 1]]}}})
    nc = cfg.nets["/io/PWR_X"]
    assert (nc.max_length, len(nc.avoid), width["/io/PWR_X"]) == (40, 2, (1.2, 1.2))


def test_a_net_that_is_not_there_is_said(four):
    for name, says in (("+5v3", r"no net is called '\+5v3'; there is \+5V"), ("X", "more than one net is called 'X'; there is /io/X, /mcu/X"), ("Q*", "no net")):
        with pytest.raises(ValueError, match=says):
            four(_on("track width", name, lower=0.5))


def test_length_differences_that_share_a_net_are_one_group_and_a_pair_stays_a_pair(four):
    _, cons, _ = four(_on("length difference", "D0", "D1", upper=1), _on("length difference", "D1", "D2", upper=0.5), _on("length difference", "USB_DP", "USB_DN", upper=0.2),
                      plan={"groups": [{"nets": ["/D2", "/io/A"], "tol": 2}]})
    assert [(set(g.nets), g.tol) for g in cons.groups if g.mode == "tune"] == [({"/D0", "/D1", "/D2", "/io/A"}, 0.5)]
    assert [(p.skew, p.src) for p in cons.pairs] == [(0.2, "plan")]
    with pytest.raises(ValueError, match="between two nets"):
        four(_on("length difference", "D*", "A", upper=1))


def test_a_wish_on_width_is_kept_where_it_fits(four):
    """The net is laid at the wished width and may go down to what must hold, which counts too."""
    entries = _on("track width", "A", lower=0.3), _on("track width", "A", lower=0.8, hard=False)
    assert four(*entries)[2]["/io/A"] == (0.8, 0.3)
    assert four(entries[1], _on("track width", "A", upper=0.4))[2]["/io/A"][0] <= 0.4           # and is gone where it leaves no range


def test_what_the_tracks_reach_is_told_as_it_is(four):
    """A long thin track out of a pad, a track too near another net, one in an area it is to stay out of and a net that isn't finished."""
    R.add_track(four.board, [[110.8, 102], [130, 102]], 0.2, net="/io/A")
    R.add_track(four.board, [[130, 102], [139.2, 102]], 0.8, net="/io/A")
    R.add_track(four.board, [[120, 102.45], [125, 102.45]], 0.2, net="/io/PWR_X")
    entries = [_on("track width", "A", lower=0.8), _on("clearance", "A", lower=0.3), _on("layer", "PWR_X", lower=2), _on("wire length", "PWR_X", upper=30),
               _on("area", "PWR_X", outside=[121, 101, 122, 104]), _on("via size", "A", lower=0.9)]
    b = load(four.board)
    rows = {(r["quantity"], *r["of"]): r for r in C.reached(b, C.into(None, C.read(entries), b)[1], {"/io/PWR_X"})}
    assert [r["ok"] for r in rows.values() if "ok" in r] == [False] * 5
    assert rows["track width", "/io/A"]["value"] == 0.2 and rows["clearance", "/io/A"]["value"] == pytest.approx(0.25, abs=0.002)
    assert rows["layer", "/io/PWR_X"]["value"] == 1 and rows["area", "/io/PWR_X"]["inside"] == 1 and rows["via size", "/io/A"]["why"] == "none laid"


def test_a_pours_vias_keep_to_the_conditions_too(four):
    r = route_board(four.board, nets=["GND"], plan=PLAN, conditions=[_on("via size", "GND", lower=0.9)])
    size = {v.GetWidth(v.TopLayer()) for v in _tracks(four.board, "GND") if v.GetClass() == "PCB_VIA"}
    assert size == {900_000} and r["conditions"][0]["ok"]


def test_a_dry_run_says_what_is_asked(two):
    r = route_board(two, plan=PLAN, dry_run=True, conditions=[_on("track width", "A", lower=0.6)])
    assert r["conditions"][0]["lower"] == 0.6 and "value" not in r["conditions"][0]


def test_a_wish_gives_way_to_what_must_hold():
    got = C.ranges([_on("wire length", "A", upper=10, hard=False), _on("wire length", "A", lower=20)], {"A"})
    assert got["wire length", ("A",)]["lower"] == 20 and "upper" not in got["wire length", ("A",)]


@pytest.mark.parametrize("entry, says", [
    (_on("speed", "A", upper=3), "quantity on nets must be one of track width"), (_on("length difference", "A", upper=3), "measured on 2 net"),
    (_on("track width", "A"), "a lower or an upper bound"), (_on("track width", "A", lower=-1), "0 or more"), (_on("area", "A", outside=[3, 0, 1, 2]), "needs outside")])
def test_a_wrong_entry_is_named_with_what_it_wants(entry, says):
    with pytest.raises(ValueError, match=rf"conditions\[1\].*{says}"):
        C.read([_on("clearance", "A", lower=0.2), entry])
